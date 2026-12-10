# Grok CAD Agent — describe a part, get a CAD file

[![CI](https://github.com/edeng-a/grok-cad-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/edeng-a/grok-cad-agent/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**Text or a hand sketch → CadQuery → STL / STEP, with a self-correction loop.**

A small, honest agent built for the xAI Grok API (`grok-4.7`) by a mechanical engineering
student who got tired of re-typing the same bracket parameters.

**Status:** the harness is verified without an API key (three hand-checked reference parts,
a pytest suite, CI on every push). It has **not been run against the live Grok API yet**, so
the live-results table below is empty on purpose.

![L-bracket turntable](assets/turntable.gif)

*`examples/l_bracket.py`, executed by this repo and rendered by `tools/render_preview.py`. No chat screenshots — every artifact here came out of the code here.*

**Try it without a key** (real CadQuery run, no API call, no account):

```bash
pip install -r requirements.txt && python agent.py --demo flange
```

---

## What it does

1. **Reads** a part description — or a photo of a dimensioned hand sketch.
2. **Writes** a parametric CadQuery script and calls the client-side tool `execute_cadquery`.
3. **Runs** that script locally in a fresh subprocess. If OpenCASCADE throws, Grok gets the
   error type, the failing line, a repair hint for that error and the traceback tail, and
   repairs the script — up to **3 rounds**, each one shown in the UI with a diff.
4. **Validates** the result: bounding box (with min/max corners), volume, surface area, solid
   count, BRep validity, plus an independent `trimesh` check (watertight? does the mesh volume
   match the BRep volume?). A part that builds but comes out as two solids or an invalid BRep
   goes back for repair instead of being reported as a success.
5. **Hands back** `STL` + `STEP` + the script, so the part stays editable instead of frozen
   in a mesh.

The point is the loop, not the prompt: a CAD model either builds or it does not, so the model
gets a signal it cannot hallucinate past.

## Why Grok

| | |
|---|---|
| **Client-side tool calling** | Grok replies with a call to `execute_cadquery(code)` instead of an answer. The geometry kernel stays on my machine and every artifact is verifiable — the model never *claims* a part built, it gets told whether it did. |
| **Image input** | A photo of a sketch goes into the same request as the text, so sketch input needs no OCR layer (wired up and unit-tested; not yet tried against the live model). |
| **OpenAI-compatible endpoint** | `https://api.x.ai/v1` + the `openai` SDK: the agent is one file, no bespoke plumbing. |
| **Price for an agent loop** | `grok-4.7` lists $2 input, $0.50 cached input and $6 output per million tokens. A repair round re-sends the conversation, so the history stays append-only and every request carries `x-grok-conv-id` to stay on the prompt cache. The UI shows an estimated cost for each run, reasoning tokens included. |

## Quickstart

```bash
git clone https://github.com/edeng-a/grok-cad-agent && cd grok-cad-agent
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt                         # Python 3.11+ (CadQuery 2.8)

cp .env.example .env      # then paste your key from https://console.x.ai
streamlit run app.py      # http://localhost:8501
```

`app.py`, `agent.py` and `bench.py` all read `.env`; real environment variables win. A key
from `.env` stays on the server: the browser never receives it.

No key yet? The pipeline still runs end to end, and the UI starts in demo mode:

```bash
python agent.py --demo l_bracket        # real CadQuery execution, no API call
python agent.py --demo flange --out outputs
```

```
$ python agent.py --demo l_bracket
...
[tool] execute_cadquery (attempt 1) 46 lines
[ok] 2.53s  bbox 80.003x50.0x54.003 mm  volume 37772.78 mm^3  solids 1  valid True  watertight True

=== SUCCESS in 2.53s, 1 attempt(s) ===
```

Command line, with a key:

```bash
python agent.py "stepped shaft collar, 20 mm long, Ø30 for 12 mm, Ø22 for 8 mm, Ø12 bore"
python agent.py "flange per this sketch" --image sketch.jpg --out outputs
```

Every run writes `part.stl`, `part.step` and the script that made them, prints the geometry
report and, for a live run, each failed attempt with its failing line and repair hint, plus
token usage and the cost estimate.

> CadQuery drags in the OCP kernel (≈68 MB) and VTK. If `pip install` is slow, that is why.
> Nothing else in the stack is heavy.

## How it works

```
        prompt  ·  sketch.jpg
              │
  ┌──────────────────────────────▼─────────────────────────────┐
  │ app.py  (or agent.py)                                      │
  │ Streamlit: prompt box, live attempt log, Plotly viewer,    │
  │ STL / STEP / script download                               │
  └────────────────────────────────────────────────────────────┘
              │  run_agent()  — events as they happen
  ┌──────────────────────────────▼─────────────────────────────┐
  │ agent.py                                                   │
  │    system prompt + tool schema ──► /v1/chat/completions    │
  │    ◄── tool_call: execute_cadquery(code, rationale)        │
  │    ◄── error · failing line · hint → repair, ≤ 3 rounds    │
  │    cad_exec.py — AST guard, subprocess without secrets,    │
  │    restricted builtins, rlimits, 90 s timeout              │
  │    exec(script) → result ──► STL + STEP                    │
  │    BRep: bbox · volume · area · solids · isValid()         │
  │    mesh: trimesh watertight · Δvolume vs BRep              │
  └────────────────────────────────────────────────────────────┘
              │
     geometry report back — "built" or "here is what broke"
```

Why a subprocess instead of `exec` in-process: a bad `fillet()` does not raise a Python
exception, it can take the whole interpreter down inside OpenCASCADE. Isolating the run means
a crash is a *result* the model can fix, and the 90-second timeout means a runaway boolean
does not hang the UI.

```
agent.py            the loop: prompt → tool call → repair, event stream, CLI, demo mode
cad_exec.py         runs one script out-of-process: guard, limits, geometry checks, repair hints
app.py              Streamlit UI (BYOK or .env key, live log, repair diff, 3D viewer, downloads)
examples/*.py       three hand-verified reference parts (also demo mode's scripts)
tools/render_preview.py   STL → PNG/GIF without a GPU (numpy z-buffer, no pyrender)
bench.py            10-part benchmark harness → bench/results.md + results.json
tests/              pytest: reference parts, guard bypasses, agent loop vs. a fake xAI endpoint
```

## Reference parts — verified output of this repo

These three ship with the repository, build in demo mode, and are checked analytically:

| part | file | bbox (mm) | volume (mm³) | BRep | mesh Δ | build |
|---|---|---|---|---|---|---|
| L-bracket, 4× M4 + 2× M4 | `examples/l_bracket.py` | 80.0 × 50.0 × 54.0 | 37 772.78 | valid, 1 solid | +0.003 % | 2.5 s |
| Stepped collar Ø30/Ø22, Ø12 bore | `examples/shaft_collar.py` | 30.0 × 30.0 × 20.0 | 9 214.37 | valid, 1 solid | −0.166 % | 2.4 s |
| 4-hole flange, PCD 90, Ø40 bore | `examples/flange.py` | 120.1 × 120.1 × 20.1 | 133 545.13 | valid, 1 solid | −0.166 % | 2.3 s |

| | | |
|---|---|---|
| ![L-bracket](assets/l_bracket.png) | ![Collar](assets/shaft_collar.png) | ![Flange](assets/flange.png) |

Cross-check, by hand (chamfer rings by Pappus: ½c² × 2π × centroid radius):
* L-bracket → 80·50·6 + 6·50·54 − 6·50·6 = 38 400 mm³, minus 6 × Ø4.5 × 6 mm holes
  (572.6 mm³) and the 1 mm chamfer on the leg top (112 mm × 0.5 mm² − 4 corners × ⅓ mm³ =
  54.7 mm³) = 37 772.8 mm³. ✅
* Collar → π(15² − 6²)·12 + π(11² − 6²)·8 = 9 261.4 mm³; five 0.6 mm chamfers remove 59.7 mm³,
  the one in the inside corner of the step adds 12.7 mm³ → 9 214.4 mm³. ✅
* Flange → π·60²·12 + π·35²·8 − π·20²·20 − 4·π·7²·12 = 133 982.6 mm³; the 0.8 mm chamfers on
  the circular edges remove 508.4 mm³, the one at the hub root adds 70.9 mm³ → 133 545.1 mm³. ✅

All three export watertight meshes and a single valid solid. The OCP bounding box carries a
small tolerance margin (0.003–0.12 mm above nominal here); volumes are exact BRep values.
Collar and flange both show −0.166 % because every outline in them is a circle and the STL
exporter splits every circle into the same 63 segments, which shrinks every area by
1 − (63/2π)·sin(2π/63) = 0.166 %. Build times are wall time per part on a 4-vCPU Linux box
with Python 3.13; every build is a fresh subprocess, so each includes the ~1.8 s
OpenCASCADE import.

Reproduce with:

```bash
python agent.py --demo l_bracket --out examples/out
python agent.py --demo shaft_collar --out examples/out
python agent.py --demo flange --out examples/out
python tools/render_preview.py examples/out/flange.stl --png assets/flange.png
```

## Results — live Grok runs

The table above is the *harness* being correct. This one is the *model*, and it is empty
because I have not run the benchmark against the live API yet. I would rather ship a blank
column than an invented one. With a key, one command fills it:

```bash
export XAI_API_KEY=...        # or put it in .env
python bench.py               # 10 parts, up to 3 repair rounds each → bench/results.md
```

| # | part | result | first ok at | attempts | wall time | tokens (out) | cost |
|---|---|---|---|---|---|---|---|
| 1 | L-bracket | — | — | — | — | — | — |
| 2 | stepped collar | — | — | — | — | — | — |
| 3 | 4-hole flange | — | — | — | — | — | — |
| 4 | motor mount plate | — | — | — | — | — | — |
| 5 | bearing block | — | — | — | — | — | — |
| 6 | V-belt pulley (simplified) | — | — | — | — | — | — |
| 7 | pipe clamp half | — | — | — | — | — | — |
| 8 | gear blank | — | — | — | — | — | — |
| 9 | hinge leaf | — | — | — | — | — | — |
| 10 | enclosure lid | — | — | — | — | — | — |

`bench.py` writes the filled table, how many parts were solved by attempt 1, 2, 3 and 4, the
median wall time and the total cost to `bench/results.md`, and every attempt (script, error,
failing line, hint, traceback) to `bench/results.json`. That file is the interesting one for
anyone judging whether a self-correction loop is worth its tokens.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q        # ~35 s: reference parts, guard bypasses, geometry checks, and the agent loop
                 # driven through the real openai SDK against a fake xAI endpoint (no key)
```

CI runs the same suite and the three demos on every push.

## Limitations

**Safety.** `execute_cadquery` runs model-written Python. Before a process starts, an AST check
allows only `cadquery`, `math` and `numpy` imports and rejects dunder access, `open` / `eval` /
`exec` / `getattr`, CadQuery exporters/importers and numpy file I/O. The script then runs in a
fresh subprocess with restricted builtins and the same import allow-list, an environment with
every key and token removed, its own process group, a timeout (90 s, `CAD_TIMEOUT_S`) and, on
Linux, memory / file-size / CPU caps. That is defence in depth, **not a sandbox**. A public
deployment must still run it in a container: non-root, no network, read-only filesystem.
I would not expose this to the open internet as-is.

**Geometry.** Prismatic, single-solid parts with clean features. It will still fail on: thin
walls, fillets tangent to another face, swept/lofted organic shapes, thread modelling, sheet
metal (needs `cq.Sketch` + bends), and anything where "make it look right" is the spec.
A build is validated as *a valid solid*, not as *the part you wanted*: the bounding-box
self-check is meant to catch gross size errors, not a boss on the wrong side.

**Engineering scope.** Nominal dimensions only: no tolerances, no GD&T, no material choice,
no mass properties beyond volume, no drawings, no assemblies. STEP is a dumb solid — to edit
the part you edit the CadQuery script, which the agent does keep.

**Sketch input.** Qualitative, and not yet tried against the live model. Put the dimensions in
the prompt: they win over the drawing. The model is instructed to take layout and proportions
from the image and to fill gaps from legible numbers on it, so check the bounding box in the
report.

**Cost per part** has not been measured yet. A repair loop multiplies input tokens: each
attempt resends the conversation (cached input is billed at a quarter of the input price), and
reasoning tokens are billed as output. The cost the agent shows is an estimate from list
prices; the API's own `usage.cost_in_usd_ticks` (the exact billed amount) is not read yet.
`--max-repairs 1` caps the loop; `--reasoning-effort` trades cost and latency against
first-try success, which `bench.py` can measure.

## Notes for the Grok team

Design notes from building the client side of the tool-call loop. They were written before any
live run, so there are no benchmark claims:

1. **Streaming tool arguments would change the UX.** A tool call carries a whole 60-line
   script as a single JSON string; the UI shows nothing until it is complete. Partial-JSON
   streaming would let an app render the model *writing* the part, which is the demo.
2. **Tool-result shape is the contract.** This agent relies on a stable
   `{ok, error_type, error, failing_line, hint, traceback, geometry}` payload going back to the
   model as a plain `tool` message. Please keep that path boring.
3. **The interesting failure mode is a *wrong but valid* model.** The kernel says ok, the
   volume is plausible, and the bracket is mirrored. No amount of traceback helps; only the
   user does. Any first-class "critique my artifact" tool (screenshot or mass-properties
   feedback inside the loop) would close that gap.
4. **Model name is one line.** `XAI_MODEL` in `.env`; when the default moves on, this repo
   moves with an env var, not a refactor.
5. **What this repo will measure** (`bench.py`): parts solved by attempt 1/2/3/4, median wall
   time, tokens and cost per part, across ten public mechanical parts. The numbers go into the
   results table once the benchmark has run against the live API, with every failing attempt
   kept in `bench/results.json`.

## 한국어 요약

기계 부품을 **글이나 손스케치 사진으로 설명하면 CadQuery 코드를 쓰고, 직접 실행해 보고,
실패하면 에러 종류·실패한 줄·수정 힌트를 받아 스스로 고치는**(최대 3회) CAD 에이전트입니다.
Grok의 클라이언트 툴 호출을 써서 형상 커널은 로컬에 두고, 결과는 STL/STEP과 바운딩박스·체적·단일
솔리드·BRep 유효성·수밀성 검증 리포트로 돌려줍니다. 만들어지긴 했지만 솔리드가 두 개로
나뉘었거나 BRep이 깨진 형상은 성공으로 치지 않고 다시 고치게 합니다. API 사용 비용 추정치(추론
토큰 포함)도 화면에 표시합니다. API 키가 없어도 `--demo`로 예제 3종(L브래킷·스텝 칼라·4홀
플랜지)이 그대로 실행되고, `pytest`로 실행기·보안 가드·에이전트 루프를 키 없이 검증할 수
있습니다. 실제 Grok API로는 아직 실행해 보지 않았기 때문에 라이브 결과 표는 비어 있습니다.
예시는 모두 공개 가능한 일반 기계 부품입니다. MIT 라이선스.

## License

MIT — see [LICENSE](LICENSE). © 2026 Kim Jeoung Jung
