# Grok CAD Agent — describe a part, get a CAD file

**Text or a hand sketch → CadQuery → STL / STEP, with a self-correction loop.**

A small, honest agent built on the xAI Grok API (`grok-4.7`) by a mechanical engineering
student who got tired of re-typing the same bracket parameters.

![L-bracket turntable](assets/turntable.gif)

*`examples/l_bracket.py`, executed by this repo and rendered by `tools/render_preview.py`. No chat screenshots — every artifact here came out of the code here.*

---

## What it does

1. **Reads** a part description — or a photo of a dimensioned hand sketch.
2. **Writes** a parametric CadQuery script and calls the client-side tool `execute_cadquery`.
3. **Runs** that script locally in a subprocess. If OpenCASCADE throws, the real traceback goes
   back to Grok, which repairs it — up to **3 rounds**, each one shown in the UI.
4. **Validates** the result: bounding box, volume, surface area, solid count, plus an
   independent `trimesh` check (watertight? does the mesh volume match the BRep volume?).
5. **Hands back** `STL` + `STEP` + the script, so the part stays editable instead of frozen
   in a mesh.

The point is the loop, not the prompt: a CAD model either builds or it does not, so the model
gets a signal it cannot hallucinate past.

## Why Grok

| | |
|---|---|
| **Client-side tool calling** | Grok stops mid-answer and hands me `execute_cadquery(code)`. The geometry kernel stays on my machine and every artifact is verifiable — the model never *claims* a part built, it gets told whether it did. |
| **Image input** | A photo of a sketch is a first-class prompt, so the "napkin drawing → STEP" demo needs no OCR layer. |
| **OpenAI-compatible endpoint** | `https://api.x.ai/v1` + the `openai` SDK: the agent is one file, no bespoke plumbing. |
| **Price for an agent loop** | Each attempt re-sends the script; at $2 / $6 per million tokens a three-attempt part costs cents. This matters when a failed build is the normal case, not the exception. |

## Quickstart

```bash
git clone https://github.com/edeng-a/grok-cad-agent && cd grok-cad-agent
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt

cp .env.example .env      # then paste your key from https://console.x.ai
streamlit run app.py      # http://localhost:8501
```

No key yet? The pipeline still runs end to end:

```bash
python agent.py --demo l_bracket        # real CadQuery execution, no API call
python agent.py --demo flange --out outputs
```

Command line, with a key:

```bash
python agent.py "stepped shaft collar, 20 mm long, Ø30 for 12 mm, Ø22 for 8 mm, Ø12 bore"
python agent.py "flange per this sketch" --image sketch.jpg --out outputs
```

Every run writes `part.stl`, `part.step` and the script that made them, and prints the
geometry report:

```
[tool] execute_cadquery (attempt 1) 46 lines
[ok] 6.64s  bbox 80.003x50.0x54.003 mm  volume 37772.78 mm^3  solids 1  watertight True
```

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
  │    ◄── traceback → repair, ≤ 3 rounds → re-prompt          │
  │    cad_exec.py — subprocess, 90 s timeout, guard           │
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
cad_exec.py         runs one script out-of-process, returns traceback + geometry report
app.py              Streamlit UI (BYOK or .env key, live log, 3D viewer, downloads)
examples/*.py       three hand-verified reference parts (also demo mode's scripts)
tools/render_preview.py   STL → PNG/GIF without a GPU (numpy z-buffer, no pyrender)
bench.py            N-part benchmark harness → bench/results.md
```

## Reference parts — verified output of this repo

These three ship with the repository, build in demo mode, and are checked analytically:

| part | file | bbox (mm) | volume (mm³) | BRep | mesh Δ | build |
|---|---|---|---|---|---|---|
| L-bracket, 4× M4 + 2× M4 | `examples/l_bracket.py` | 80.0 × 50.0 × 54.0 | 37 772.78 | valid, 1 solid | +0.003 % | 6.6 s |
| Stepped collar Ø30/Ø22, Ø12 bore | `examples/shaft_collar.py` | 30.0 × 30.0 × 20.0 | 9 214.37 | valid, 1 solid | −0.166 % | 4.2 s |
| 4-hole flange, PCD 90, Ø40 bore | `examples/flange.py` | 120.1 × 120.1 × 20.1 | 133 545.13 | valid, 1 solid | −0.166 % | 4.5 s |

| | | |
|---|---|---|
| ![L-bracket](assets/l_bracket.png) | ![Collar](assets/shaft_collar.png) | ![Flange](assets/flange.png) |

Cross-check, by hand:
* L-bracket → 80·50·6 + 6·50·54 − 6·50·6 = 38 400 mm³, minus 6 × M4 holes (386 mm³) and the
  1 mm chamfer (≈56 mm³) ≈ 37 772 mm³. ✅
* Collar → π(15² − 6²)·12 + π(11² − 6²)·8 = 9 262 mm³, minus six 0.6 mm chamfers = 9 214 mm³. ✅
* Flange → π·60²·12 + π·35²·8 − π·20²·20 − 4·π·7²·12 ≈ 133 983 mm³ minus chamfers = 133 545 mm³. ✅

All three export watertight meshes and a single valid solid. The OCP bounding box carries a
small tolerance margin (0.003–0.12 mm above nominal here); volumes are exact BRep values.
The first execution in a session also pays the OpenCASCADE import (~2 s); later parts in the
same process start in ~4 s.

Reproduce with:

```bash
python agent.py --demo l_bracket --out examples/out
python agent.py --demo shaft_collar --out examples/out
python agent.py --demo flange --out examples/out
python tools/render_preview.py examples/out/flange.stl --png assets/flange.png
```

## Results — live Grok runs

The table above is the *harness* being correct. This one is the *model*, and it stays empty
until you run it with your own key — I would rather ship a blank column than an invented one.

```bash
export XAI_API_KEY=...        # or put it in .env
python bench.py               # 10 parts × 3 repair rounds → bench/results.md
```

| # | prompt | built | attempts | wall time | tokens | cost |
|---|---|---|---|---|---|---|
| 1 | L-bracket, 4× M4 | — | — | — | — | — |
| 2 | stepped collar | — | — | — | — | — |
| 3 | 4-hole flange | — | — | — | — | — |
| 4 | motor mount plate | — | — | — | — | — |
| 5 | bearing block | — | — | — | — | — |
| 6 | V-belt pulley | — | — | — | — | — |
| 7 | pipe clamp | — | — | — | — | — |
| 8 | gear blank | — | — | — | — | — |
| 9 | hinge leaf | — | — | — | — | — |
| 10 | enclosure lid | — | — | — | — | — |

`bench.py` writes the filled table (plus per-part JSON, including the traceback of every failed
attempt) to `bench/results.md`. That file is the interesting one for anyone judging whether a
self-correction loop is worth its tokens.

## Limitations

**Safety.** `execute_cadquery` runs model-written Python. The runner uses a subprocess, a
90-second timeout, and an import allow-list (`cadquery`, `math`, `numpy`) — that is a speed
bump, **not a sandbox**. A public deployment must run it in a container: non-root, no network,
read-only filesystem, memory cap. I would not expose this to the open internet as-is.

**Geometry.** Prismatic, single-solid parts with clean features. It will still fail on: thin
walls, fillets tangent to another face, swept/lofted organic shapes, thread modelling, sheet
metal (needs `cq.Sketch` + bends), and anything where "make it look right" is the spec.
A build is validated as *a valid solid*, not as *the part you wanted* — the volume check
catches gross errors, not a boss on the wrong side.

**Engineering scope.** Nominal dimensions only: no tolerances, no GD&T, no material choice,
no mass properties beyond volume, no drawings, no assemblies. STEP is a dumb solid — to edit
the part you edit the CadQuery script, which the agent does keep.

**Sketch input.** Qualitative. Dimensions must appear in the prompt; the model reads proportion
and feature layout from the image, not numbers off the drawing.

**Cost per part** is small in absolute terms but a repair loop multiplies input tokens: each
attempt resends the whole script and the accumulated tracebacks. `--max-repairs 1` is a
perfectly reasonable production setting.

## Notes for the Grok team

Written from the builder's side of the tool-call boundary, no benchmark claims:

1. **Streaming tool arguments would change the UX.** A tool call carries a whole 60-line
   script as a single JSON string; the UI shows nothing until it is complete. Partial-JSON
   streaming would let an app render the model *writing* the part, which is the demo.
2. **Tool-result shape is the contract.** This agent relies on a stable
   `{ok, error_type, traceback, geometry}` payload coming back as a plain `tool` message.
   It works well; please keep it boring.
3. **The interesting failure mode is a *wrong but valid* model.** The kernel says ok, the
   volume is plausible, and the bracket is mirrored. No amount of traceback helps; only the
   user does. Any first-class "critique my artifact" tool (screenshot or mass-properties
   feedback inside the loop) would close that gap.
4. **Model name is one line.** `XAI_MODEL` in `.env`; when the default moves on, this repo
   moves with an env var, not a refactor.
5. **What this repo will measure** (`bench.py`): success at attempts 1/2/3, median repair
   time, tokens and cost per part, across ten mechanical parts. Numbers posted as they come,
   with the failing tracebacks kept in `bench/`.

## 한국어 요약

기계 부품을 **말이나 손스케치로 설명하면 CadQuery 코드를 쓰고, 직접 실행해 보고, 에러가
나면 traceback을 받아 스스로 고치는**(최대 3회) CAD 에이전트입니다. Grok의 클라이언트 툴
호출을 써서 형상 커널은 로컬에 두고, 결과는 STL/STEP과 바운딩박스·체적·수밀성 검증
리포트로 돌려줍니다. API 키가 없어도 `--demo`로 예제 3종(L브래킷·스텝 칼라·4홀 플랜지)이
그대로 실행됩니다. 산학·졸업작품 데이터는 쓰지 않고, 공개 가능한 일반 기계 부품만
예시로 넣었습니다. MIT 라이선스.

## License

MIT — see [LICENSE](LICENSE). © 2026 Kim Jeoung Jung
