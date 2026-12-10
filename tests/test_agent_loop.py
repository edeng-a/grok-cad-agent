"""Agent-loop tests: the real openai SDK against a scripted, OpenAI-compatible fake of
api.x.ai (httpx.MockTransport). No network, no key, and fast: the CAD runner is replaced by a
stub except in the end-to-end test at the bottom."""
import copy
import json

import pytest
from openai import OpenAI

try:  # openai >= 3 ships on httpx2, older releases on httpx
    import httpx2 as httpx
except ImportError:
    import httpx

import agent
from agent import AgentConfig, api_error_text, estimate_cost_usd, run_agent

GOOD = "import cadquery as cq\nresult = cq.Workplane('XY').box(40, 30, 6).edges('|Z').fillet(4)\n"
BAD = "import cadquery as cq\nresult = cq.Workplane('XY').box(40, 30, 6).edges('|Z').fillet(20)\n"


class FakeXAI:
    """Replays scripted turns, records every request and enforces tool-call pairing."""

    def __init__(self, turns, reject=()):
        self.turns, self.reject, self.requests = list(turns), set(reject), []

    def handler(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.requests.append({"body": copy.deepcopy(body), "headers": dict(request.headers)})
        for name in self.reject:
            if name in body:  # xAI's error shape: {"code": ..., "error": "<reason>"}
                return httpx.Response(400, json={
                    "code": "Client specified an invalid argument",
                    "error": f"Model {body['model']} does not support parameter {name}."})
        pending = []
        for m in body["messages"]:
            if pending and m["role"] != "tool":
                return httpx.Response(400, json={"error": f"Missing tool responses {pending}"})
            if m["role"] == "assistant" and m.get("tool_calls"):
                pending = [c["id"] for c in m["tool_calls"]]
            elif m["role"] == "tool":
                pending.remove(m["tool_call_id"])
        if pending:
            return httpx.Response(400, json={"error": f"Missing tool responses {pending}"})

        turn = self.turns.pop(0) if self.turns else {"text": "(no more turns)"}
        if "status" in turn:
            return httpx.Response(turn["status"], json={"error": "rate limited"})
        n = len(self.requests)
        message = {"role": "assistant", "content": turn.get("text")}
        if "tool" in turn or "raw" in turn:
            raws = turn.get("raw") or [json.dumps({"code": c, "rationale": f"r{n}"})
                                      for c in turn["tool"]]
            message["tool_calls"] = [
                {"id": f"call_{n}_{j}", "type": "function",
                 "function": {"name": "execute_cadquery", "arguments": raw}}
                for j, raw in enumerate(raws)]
        return httpx.Response(200, json={
            "id": f"r{n}", "object": "chat.completion", "created": 0, "model": body["model"],
            "choices": [{"index": 0, "message": message,
                         "finish_reason": "tool_calls" if "tool_calls" in message else "stop"}],
            # xAI convention: reasoning tokens outside completion_tokens, inside total_tokens
            "usage": {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1600,
                      "prompt_tokens_details": {"cached_tokens": 0},
                      "completion_tokens_details": {"reasoning_tokens": 500}},
        })

    def client(self) -> OpenAI:
        return OpenAI(api_key="test", base_url="https://api.x.ai/v1", max_retries=0,
                      http_client=httpx.Client(transport=httpx.MockTransport(self.handler)))

    def tool_messages(self, i=-1):
        return [json.loads(m["content"]) for m in self.requests[i]["body"]["messages"]
                if m["role"] == "tool"]


def fake_runner(calls):
    def run(code, *, out_dir, stem, timeout_s=None):
        calls.append(code)
        ok = "fillet(20)" not in code
        geometry = {"bounding_box_mm": {"x": 40.0, "y": 30.0, "z": 6.0}, "volume_mm3": 7186.3,
                    "solid_count": 1, "is_valid": True}
        return {"ok": ok, "built": ok, "error_type": None if ok else "StdFail_NotDone",
                "error": None if ok else "BRep_API: command not done",
                "failing_line": None if ok else {"line": 2, "code": code.splitlines()[1]},
                "hint": None if ok else "halve the radius", "problems": [], "warnings": [],
                "traceback": None if ok else "Traceback ...\nStdFail_NotDone",
                "code": code, "files": {"stl": f"{stem}.stl", "step": f"{stem}.step"} if ok else {},
                "geometry": geometry if ok else None, "duration_s": 0.1}
    return run


@pytest.fixture
def runner(monkeypatch):
    calls = []
    monkeypatch.setattr(agent, "execute_cadquery_code", fake_runner(calls))
    return calls


def run(fake, **cfg):
    cfg.setdefault("max_repairs", 3)
    events = list(run_agent("40 x 30 x 6 plate, R4 corners", client=fake.client(),
                            config=AgentConfig(api_key="test", **cfg)))
    return events, events[-1]


def test_repair_loop_sends_hint_and_builds(runner):
    fake = FakeXAI([{"tool": [BAD]}, {"tool": [GOOD]}, {"text": "40 x 30 x 6 plate, R4."}])
    events, final = run(fake, self_check=False)
    assert final["ok"] and final["attempts"] == 2 and final["text"] == "40 x 30 x 6 plate, R4."
    report = fake.tool_messages(1)[0]
    assert report["ok"] is False and report["hint"] == "halve the radius"
    assert report["failing_line"]["line"] == 2 and report["attempts_left"] == 3
    assert [h["ok"] for h in final["history"]] == [False, True]
    assert any(e["type"] == "repair" for e in events)
    bodies = [r["body"] for r in fake.requests]
    assert all(b["parallel_tool_calls"] is False for b in bodies)
    assert bodies[-1]["tool_choice"] == "none"
    assert "temperature" not in bodies[0]  # unset: the model's default
    conv_ids = {r["headers"]["x-grok-conv-id"] for r in fake.requests}
    assert len(conv_ids) == 1  # one cache key per run


def test_self_check_allows_one_revision(runner):
    fake = FakeXAI([{"tool": [GOOD]}, {"tool": [GOOD.replace("40", "42")]}, {"text": "done"}])
    _, final = run(fake)
    assert final["ok"] and final["attempts"] == 2
    assert [r["body"]["tool_choice"] for r in fake.requests] == ["auto", "auto", "none"]


def test_failed_summary_call_keeps_the_built_part(runner):
    fake = FakeXAI([{"tool": [GOOD]}, {"status": 429}])
    events, final = run(fake, self_check=False)
    assert final["ok"] and final["files"]["stl"] == "part.stl"
    assert "Built on attempt 1" in final["text"]
    assert any(e["type"] == "notice" and "429" in e["text"] for e in events)


def test_parallel_tool_calls_all_get_answers(runner):
    fake = FakeXAI([{"tool": [GOOD, BAD, BAD]}, {"text": "done"}])
    _, final = run(fake, max_repairs=0)
    assert final["ok"] and len(runner) == 1
    replies = fake.tool_messages(-1)
    assert len(replies) == 3 and "one script per turn" in replies[1]["error"]


def test_question_instead_of_tool_call_is_nudged(runner):
    fake = FakeXAI([{"text": "Which material?"}, {"tool": [GOOD]}, {"text": "done"}])
    events, final = run(fake, self_check=False)
    assert final["ok"]
    assert fake.requests[1]["body"]["tool_choice"] == "required"
    assert fake.requests[1]["body"]["messages"][-1]["content"] == agent.NUDGE


def test_text_only_answer_is_reported_not_hidden(runner):
    fake = FakeXAI([{"text": "Which material?"}, {"text": "Still need the material."}])
    _, final = run(fake)
    assert not final["ok"] and "Still need the material" in final["text"]


def test_rejected_parameter_is_dropped_and_reported(runner):
    fake = FakeXAI([{"tool": [GOOD]}, {"text": "done"}], reject={"temperature"})
    events, final = run(fake, temperature=0.2, self_check=False)
    assert final["ok"]
    assert any(e["type"] == "notice" and "temperature" in e["text"] for e in events)
    assert "temperature" not in fake.requests[-1]["body"]


def test_api_error_shows_the_xai_reason(runner):
    fake = FakeXAI([], reject={"model"})  # every request fails
    _, final = run(fake)
    assert not final["ok"] and "HTTP 400" in final["text"]
    assert "does not support parameter model" in final["text"]


def test_truncated_arguments_and_duplicates_do_not_waste_runs(runner):
    fake = FakeXAI([{"raw": ['{"code": "import cadquery as cq\\nresult = cq.Wo']},
                    {"tool": [BAD]}, {"tool": [BAD]}, {"tool": [GOOD]}, {"text": "done"}])
    _, final = run(fake, self_check=False)
    assert final["ok"]
    assert fake.tool_messages(1)[0]["error_type"] == "InvalidArguments"
    assert fake.tool_messages(3)[-1]["error_type"] == "DuplicateScript"
    assert runner == [BAD.strip(), GOOD.strip()]  # the duplicate was not run again


def test_budget_is_respected(runner):
    fake = FakeXAI([{"tool": [BAD]}] * 10)
    _, final = run(fake, max_repairs=2)
    assert not final["ok"] and final["attempts"] == 3 and len(runner) == 1  # duplicates


def test_usage_counts_reasoning_as_output(runner):
    fake = FakeXAI([{"tool": [GOOD]}, {"text": "done"}])
    _, final = run(fake, self_check=False)
    u = final["usage"]
    assert u["output_tokens"] == 2 * 600 and u["reasoning_tokens"] == 2 * 500
    assert final["cost_usd"] == estimate_cost_usd(u) == pytest.approx(
        (2000 * 2.0 + 1200 * 6.0) / 1e6, abs=1e-4)


def test_api_error_text_unwraps_sdk_errors():
    fake = FakeXAI([], reject={"temperature"})
    with pytest.raises(Exception) as info:
        fake.client().chat.completions.create(model="grok-4.7", temperature=0.2,
                                              messages=[{"role": "user", "content": "hi"}])
    text = api_error_text(info.value)
    assert text.startswith("BadRequestError (HTTP 400)") and "temperature" in text


def test_missing_key_fails_cleanly():
    events = list(run_agent("plate", config=AgentConfig(api_key=None)))
    assert events[-1]["type"] == "final" and "XAI_API_KEY" in events[-1]["text"]


def test_sketch_is_sent_upright_on_white(tmp_path):
    from PIL import Image
    img = Image.new("RGBA", (300, 100), (0, 0, 0, 0))  # transparent, landscape
    exif = Image.Exif()
    exif[0x0112] = 6  # stored sideways, like many phone photos
    path = tmp_path / "sketch.png"
    img.save(path, exif=exif)
    msg = agent.build_user_message("", path)
    part = msg["content"][1]["image_url"]
    assert part["detail"] == "high" and part["url"].startswith("data:image/jpeg;base64,")
    import base64, io
    decoded = Image.open(io.BytesIO(base64.b64decode(part["url"].split(",", 1)[1])))
    assert decoded.size == (100, 300)  # rotated by EXIF
    assert decoded.getpixel((50, 150))[0] > 240  # transparency became white, not black
    assert msg["content"][0]["text"]  # default instruction when the prompt is empty


def test_end_to_end_with_the_real_runner(tmp_path):
    fake = FakeXAI([{"tool": [BAD]}, {"tool": [GOOD]}, {"text": "done"}])
    events = list(run_agent("plate", client=fake.client(),
                            config=AgentConfig(api_key="test", self_check=False,
                                               out_dir=tmp_path)))
    final = events[-1]
    assert final["ok"] and final["attempts"] == 2
    assert final["geometry"]["solid_count"] == 1
    assert final["files"]["stl"].endswith("part_try2.stl")
    assert "StdFail" in fake.tool_messages(1)[0]["error_type"]
