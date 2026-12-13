# CAD Agent — describe a part, get a CAD file

[![CI](https://github.com/edeng-a/grok-cad-agent/actions/workflows/ci.yml/badge.svg)](https://github.com/edeng-a/grok-cad-agent/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**Text or a hand sketch → CadQuery → STL / STEP, with a self-correction loop and a grader that
checks the part against the spec, not just that it builds.** Runs on Claude (default) or Grok.

Built by a mechanical engineering student who got tired of re-typing the same bracket
parameters.

**Status:** everything that can be checked without an API key is checked: ten reference parts
whose volumes are verified by hand (closed-form, to 10⁻⁸ mm³ of the CAD kernel), a spec grader
tested on nine deliberately wrong parts, a drawing generator, 122 pytest tests and CI on every
push. In a live run with Claude (`claude-opus-5-5`, effort `high`) it built all ten parts from
their text descriptions, all ten matched the specification, nine on the first attempt, for
$0.41 in total (see [Results — live runs](#results--live-runs)). Grok has not been run live.

![L-bracket turntable](assets/turntable.gif)

*`examples/l_bracket.py`, executed by this repo and rendered by `tools/render_preview.py`. No chat screenshots — every artifact here came out of the code here.*

**Try it without a key** (real CadQuery run, no API call, no account):

```bash
pip install -r requirements.txt && python agent.py --demo flange
```

**Documents** (Korean, generated from this repo by `tools/build_docs.py`):
[manual + part catalog (PDF, 24 pages)](docs/manual_catalog.pdf) ·
[design portfolio (PDF, 18 slides, 16:9)](docs/portfolio.pdf) ·
web version: [`docs/index.html`](docs/index.html) (serve `docs/` with GitHub Pages to view it)

---

## What it does

1. **Reads** a part description — or a photo of a dimensioned hand sketch.
2. **Writes** a parametric CadQuery script and calls the client-side tool `execute_cadquery`.
3. **Runs** that script locally in a fresh subprocess. If OpenCASCADE throws, the model gets the
   error type, the failing line, a repair hint for that error and the traceback tail, and
   repairs the script — up to **3 rounds** by default, each one shown in the UI with a diff.
4. **Validates** the result: bounding box (with min/max corners), volume, surface area, solid
   count, BRep validity, plus an independent `trimesh` check (watertight? does the mesh volume
   match the BRep volume?). A part that builds but comes out as two solids or an invalid BRep
   goes back for repair instead of being reported as a success. After the first success the
   model gets one chance to compare the bounding box with what it intended.
5. **Hands back** `STL` + `STEP` + the script, so the part stays editable instead of frozen
   in a mesh. `tools/drawing.py` turns the STEP into a third-angle drawing.

The point is the loop, not the prompt: a CAD model either builds or it does not, so the model
gets a signal it cannot hallucinate past. The benchmark then asks the harder question — is it
the *right* part? — by comparing the result with a hand-checked reference.

This is what the model receives when a fillet is too large (real runner output, traceback cut
to its last line):

```json
{"ok": false, "attempt": "1/4", "error_type": "StdFail_NotDone", "error": "BRep_API: command not done",
 "failing_line": {"line": 8, "code": ".edges(\"|Z\").fillet(corner_r)"},
 "hint": "The kernel could not build a fillet, chamfer, shell or boolean. The radius/length is usually >= the smallest face or wall next to the edge: halve it, select fewer edges ('|Z', '>Z', '%CIRCLE' instead of .edges()), and apply fillets/chamfers last.",
 "traceback": "… OCP.OCP.StdFail.StdFail_NotDone: BRep_API: command not done", "attempts_left": 3}
```

## Providers

| | Claude (default) | Grok |
|---|---|---|
| Default model | `claude-opus-5-5` (`claude-sonnet-5-5`, `claude-haiku-5-5` also priced) | `grok-4.7` |
| API | Messages API, `anthropic` SDK, streamed | OpenAI-compatible `https://api.x.ai/v1`, `openai` SDK |
| Thinking | adaptive, summaries shown in the UI and CLI; `effort` low … max (default `high`) | `reasoning_effort` (optional) |
| Tool call | strict JSON schema, one script per turn | client-side tool call |
| Caching | prompt cache on the system prompt, tool schema and conversation tail | `x-grok-conv-id` on an append-only history |
| Refusals | server-side fallback model (`fallbacks: "default"`) on Opus and Sonnet, logged when used | — |
| Credentials | `ant auth login`, or `ANTHROPIC_API_KEY` | `XAI_API_KEY` |

The provider is picked by `--provider` / the UI first, then `CAD_PROVIDER`, then the model name
(`claude-…` / `grok-…`), then whichever key is set. Both providers run the same loop, the same
tool and the same repair hints; one adapter (`claude_backend.py`) translates the request and
response shapes, and the tests drive both through fake API endpoints.

## Quickstart

```bash
git clone https://github.com/edeng-a/grok-cad-agent && cd grok-cad-agent
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt                         # Python 3.11+ (CadQuery 2.8)
```

Credentials, for Claude:

```bash
ant auth login            # browser sign-in to a Claude Console account; no key to copy
```

or `cp .env.example .env` and set `ANTHROPIC_API_KEY` (Claude) or `XAI_API_KEY` (Grok). Then:

```bash
streamlit run app.py      # http://localhost:8501
```

`app.py`, `agent.py` and `bench.py` all read `.env`; real environment variables win. A key
from `.env` stays on the server: the browser never receives it, and the subprocess that runs
model-written code gets an environment with every key and token removed.

> If you use Claude Code on the same machine: when it warns that its own `/login` is expiring
> or has ended, run `/login` first. Otherwise Claude Code can switch to the `ant auth login`
> sign-in without asking, which sends the conversation so far to that Console organization and
> bills it there.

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
python agent.py --provider anthropic --model claude-sonnet-5-5 --reasoning-effort medium "..."
python agent.py "flange per this sketch" --image sketch.jpg --out outputs
python tools/drawing.py outputs/part.step -o part.svg --title "Flange" --material SS275 --png part.png
```

Every run writes `part.stl`, `part.step` and the script that made them, prints the geometry
report and, for a live run, each failed attempt with its failing line and repair hint, the
model's thinking summary (Claude), token usage and the cost estimate.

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
  │    system prompt + tool schema ──► Claude Messages API     │
  │                                    or Grok chat completions│
  │    ◄── tool call: execute_cadquery(code, rationale)        │
  │    ◄── error · failing line · hint → repair, ≤ 3 rounds    │
  │    cad_exec.py — AST guard, subprocess without secrets,    │
  │    restricted builtins, rlimits, 90 s timeout              │
  │    exec(script) → result ──► STL + STEP                    │
  │    BRep: bbox · volume · area · solids · isValid()         │
  │    mesh: trimesh watertight · Δvolume vs BRep              │
  └────────────────────────────────────────────────────────────┘
              │
     geometry report back — "built" or "here is what broke"
              │
  bench.py + verify.py: is it the *right* part? (fingerprint vs. reference)
```

Why a subprocess instead of `exec` in-process: a bad `fillet()` does not raise a Python
exception, it can take the whole interpreter down inside OpenCASCADE. Isolating the run means
a crash is a *result* the model can fix, and the 90-second timeout means a runaway boolean
does not hang the UI.

```
agent.py              the loop: prompt → tool call → repair, event stream, CLI, demo mode
claude_backend.py     Claude adapter: Messages API ↔ the loop's request/response shapes
cad_exec.py           runs one script out-of-process: guard, limits, geometry checks, repair hints
app.py                Streamlit UI (BYOK or .env key, live log, repair diff, 3D viewer, downloads)
parts.py              the ten benchmark parts: prompt, material, notes, hand-calculated volume terms
examples/*.py         ten hand-written reference scripts (three of them are demo mode's scripts)
verify.py             position- and axis-independent fingerprints, match / near / differs grading
bench.py              10-part benchmark → bench/<provider>-<model>-<effort>/results.md + .json
tools/drawing.py      STEP or script → third-angle drawing (SVG/PNG): hidden lines, hole table
tools/export_mesh.py, tools/render3d/   renders and turntable videos (three.js, headless Chromium)
tools/capture_ui.js   screenshots and a screen recording of the web app
tools/build_docs.py   the Korean manual + catalog, the portfolio deck (PDF) and docs/index.html
tests/                pytest: parts, grader, drawings, guard bypasses, agent loop vs. fake APIs
```

## Reference parts — verified output of this repo

Ten parts, each with a prompt (`parts.py`), a hand-written CadQuery reference (`examples/`) and
a hand calculation of its volume written as labelled terms (`parts.py`). The hand volume and the
exact BRep volume of the reference agree to floating-point noise:

| # | part | reference | envelope (mm) | volume, by hand (mm³) | \|CAD − hand\| (mm³) | material · mass |
|---|---|---|---|---|---|---|
| 1 | L-bracket | `examples/l_bracket.py` | 80 × 54 × 50 | 37,772.78 | 2e-10 | SS275 · 296.5 g |
| 2 | Stepped shaft collar | `examples/shaft_collar.py` | 30 × 30 × 20 | 9,214.37 | 6e-10 | S45C · 72.3 g |
| 3 | 4-hole flange | `examples/flange.py` | 120 × 120 × 20 | 133,545.13 | 8e-09 | SS275 · 1,048.3 g |
| 4 | NEMA 17 motor mount plate | `examples/motor_mount.py` | 100 × 70 × 8 | 52,132.00 | 6e-11 | A6061-T6 · 140.8 g |
| 5 | Bearing block (608) | `examples/bearing_block.py` | 60 × 30 × 20 | 29,321.18 | 4e-11 | A6061-T6 · 79.2 g |
| 6 | V-belt pulley (simplified) | `examples/vbelt_pulley.py` | 80 × 80 × 20 | 87,989.57 | 4e-09 | A6061-T6 · 237.6 g |
| 7 | Pipe clamp half | `examples/pipe_clamp.py` | 110 × 40 × 35 | 43,613.81 | 4e-09 | SS275 · 342.4 g |
| 8 | Gear blank | `examples/gear_blank.py` | 60 × 60 × 12 | 21,361.35 | 8e-10 | S45C · 167.7 g |
| 9 | Hinge leaf | `examples/hinge_leaf.py` | 60 × 33 × 6 | 5,438.25 | 2e-10 | STS304 · 43.1 g |
| 10 | Enclosure lid | `examples/enclosure_lid.py` | 120 × 80 × 19 | 56,548.38 | 6e-10 | ABS · 58.8 g |

| | | | | |
|---|---|---|---|---|
| ![L-bracket](docs/media/parts/l_bracket.png) | ![Collar](docs/media/parts/shaft_collar.png) | ![Flange](docs/media/parts/flange.png) | ![Motor mount](docs/media/parts/motor_mount.png) | ![Bearing block](docs/media/parts/bearing_block.png) |
| ![Pulley](docs/media/parts/vbelt_pulley.png) | ![Pipe clamp](docs/media/parts/pipe_clamp.png) | ![Gear blank](docs/media/parts/gear_blank.png) | ![Hinge leaf](docs/media/parts/hinge_leaf.png) | ![Enclosure lid](docs/media/parts/enclosure_lid.png) |

The hand calculations use cylinders and prisms, Pappus's theorem for chamfer and fillet rings
(a 45° chamfer c on an outer edge of radius r removes 2π (r − c/3) · ½c²), the circular-segment
integral for keyways and ears, and the frustum formula for countersinks. Three worked by hand:

* L-bracket → 80·50·6 + 6·50·54 − 6·50·6 = 38 400 mm³, minus 6 × Ø4.5 × 6 mm holes
  (572.6 mm³) and the 1 mm chamfer on the leg top (112 mm × 0.5 mm² − 4 corners × ⅓ mm³ =
  54.7 mm³) = 37 772.8 mm³. ✅
* Collar → π(15² − 6²)·12 + π(11² − 6²)·8 = 9 261.4 mm³; five 0.6 mm chamfers remove 59.7 mm³,
  the one in the inside corner of the step adds 12.7 mm³ → 9 214.4 mm³. ✅
* Flange → π·60²·12 + π·35²·8 − π·20²·20 − 4·π·7²·12 = 133 982.6 mm³; the 0.8 mm chamfers on
  the circular edges remove 508.4 mm³, the one at the hub root adds 70.9 mm³ → 133 545.1 mm³. ✅

Dimensions follow standards where one applies: ISO 273 medium clearance holes (M3 → Ø3.4,
M4 → Ø4.5, M6 → Ø6.6), KS B 1311 keyways (4×4 key: 6 + 1.8 = 7.8; 6×6 key: 10 + 2.8 = 12.8),
the NEMA 17 pilot (Ø22) and 31 mm screw square, and a 608 bearing seat (Ø22 × 7). The design
reasoning for each part is in the catalog.

Reproduce:

```bash
pytest -q tests/test_parts.py          # hand volume vs. BRep volume, all ten parts
python bench.py --references           # run the references through the benchmark path, grade them
```

## Is it the right part? Spec grading

`verify.py` fingerprints a solid without regard to where it sits or which axis it was built
along: exact volume and area, sorted bounding-box extents, sorted principal moments of inertia,
holes (internal cylinders of ≥ 270°, grouped by axis) as {diameter: count} with each hole's
distance from the centroid, every cylinder/fillet radius and cone angle, and the face count by
surface type. Verdicts:

* **match** — volume, area and inertia within 0.01 %, extents within 0.02 mm, same holes in the
  same places, same feature sizes and faces;
* **near** — same envelope (±0.5 mm), holes and layout, volume within 2 %: a detail differs, a
  person should look;
* **differs** — anything else.

The grader is itself tested by changing one line of a reference — mistakes a model plausibly
makes — and grading the result (`tools/build_docs.py` re-runs these on every build):

| part | variant | verdict |
|---|---|---|
| L-bracket | same part, moved and rotated | match |
| 4-hole flange | bolt pattern rotated 45° (same part) | match |
| L-bracket | C1 chamfer on the leg top missing | near (faces, +0.14 % volume) |
| motor mount | R3 instead of R2 on the vertical edges | near (fillet radius) |
| bearing block | bearing seat 8 mm deep instead of 7 | near (−0.61 % volume) |
| 4-hole flange | bolt circle PCD 92 instead of 90 | differs (hole layout) |
| motor mount | Ø3.4 instead of Ø4.5 mounting holes | differs (holes) |
| pipe clamp | Ø5 (tap drill) instead of Ø6.6 bolt holes | differs (holes) |
| L-bracket | a stray second body (2 solids) | differs (solids) |

`python verify.py my_part.step flange` grades any STEP against a reference.

## Drawings

`tools/drawing.py` projects the BRep with hidden-line removal into an A3 third-angle sheet:
front, top and right views plus an isometric, hidden lines dashed, centre lines, overall
dimensions, a hole table (through, depth ↧, counterbore ⌴, countersink ⌵, PCD for equally
spaced patterns only), notes and a title block with the general tolerance (KS B ISO 2768-m).

```bash
python tools/drawing.py --all docs/media/drawings      # the ten reference parts
```

![Bearing block drawing](docs/media/drawings/bearing_block.png)

What it does not do: hole position dimensions, chamfer/fillet/thread callouts, sections, GD&T.

## Results — live runs

The tables above are the *harness* being correct. This one is the *model*. With a key, one
command reproduces it:

```bash
python bench.py --provider anthropic             # Claude, claude-opus-5-5, effort high
python bench.py --provider anthropic --model claude-haiku-5-5 --only flange
python bench.py --provider xai                   # Grok, grok-4.7
python tools/build_docs.py --pdf                 # refill the "live" columns of the documents
```

A free model-list call checks the key before any tokens are spent.

| # | part | built | spec | first ok at | attempts | wall time | tokens (out) | cost |
|---|---|---|---|---|---|---|---|---|
| 1 | L-bracket | ✅ | ✅ match | 1 | 1/4 | 18.7 s | 6,752 (1,342) | $0.044 |
| 2 | Stepped shaft collar | ✅ | ✅ match | 1 | 1/4 | 16.3 s | 6,709 (1,355) | $0.036 |
| 3 | 4-hole flange | ✅ | ✅ match | 1 | 1/4 | 19.7 s | 6,515 (1,304) | $0.034 |
| 4 | NEMA 17 motor mount plate | ✅ | ✅ match | 1 | 1/4 | 12.9 s | 5,788 (905) | $0.024 |
| 5 | Bearing block (608) | ✅ | ✅ match | 1 | 1/4 | 18.2 s | 7,006 (1,467) | $0.038 |
| 6 | V-belt pulley (simplified) | ✅ | ✅ match | 1 | 1/4 | 17.6 s | 6,544 (1,229) | $0.033 |
| 7 | Pipe clamp half | ✅ | ✅ match | 1 | 1/4 | 17.4 s | 6,956 (1,505) | $0.039 |
| 8 | Gear blank | ✅ | ✅ match | 2 | 2/4 | 31.4 s | 13,616 (2,871) | $0.075 |
| 9 | Hinge leaf | ✅ | ✅ match | 1 | 1/4 | 19.9 s | 7,580 (1,744) | $0.045 |
| 10 | Enclosure lid | ✅ | ✅ match | 1 | 1/4 | 19.5 s | 7,750 (1,778) | $0.046 |

Claude `claude-opus-5-5`, effort `high`, up to 3 repair rounds, run 2026-12-13: **10/10 built,
10/10 match the specification, 9/10 on the first attempt**, median 18.4 s per part, 75,216 tokens
and **$0.41 for all ten** (estimate from list prices). This is one run; run-to-run spread has not
been measured yet.

**The one repair.** On the gear blank, attempt 1 filleted the hub-to-web edge with
`NearestToPointSelector((hub_d / 2, 0, web_t))`. The point sits on the hub cylinder's seam line
as much as on the circle, the selector picked the seam, and OCC raised
`Standard_Failure: There are no suitable edges for chamfer or fillet`. The model read the
failing line, selected the hub-base circle with a `BoxSelector` at the web face instead, and
attempt 2 matched the reference. The run also showed that this error got a generic kernel hint
rather than the selector hint; `cad_exec.py` now maps it to the selector hint.

`bench.py` writes the filled table, the spec verdict of every part, how many parts were solved
by attempt 1, 2, 3 and 4, the median wall time and the total cost to
`bench/<provider>-<model>-<effort>/results.md`, and every attempt (script, error, failing line,
hint, traceback) to `results.json` beside it. That file is the interesting one for anyone
judging whether a self-correction loop is worth its tokens.

## Tests

```bash
pip install -r requirements-dev.txt
pytest -q        # ~80 s, 122 tests: reference parts and hand volumes, the grader, drawings,
                 # guard bypasses, geometry checks, and the agent loop driven through the real
                 # openai and anthropic SDKs against fake API endpoints (no key)
```

CI runs the same suite and the three demos on every push.

## Limitations

**Safety.** `execute_cadquery` runs model-written Python. Before a process starts, an AST check
allows only `cadquery`, `math` and `numpy` imports and rejects dunder access, `open` / `eval` /
`exec` / `getattr`, CadQuery exporters/importers and numpy file I/O. The script then runs in a
fresh subprocess with restricted builtins and the same import allow-list, an environment with
every key and token removed, its own process group, a timeout (90 s, `CAD_TIMEOUT_S`), on
Linux memory / file-size / CPU caps, and on Windows a Job Object that caps memory, forbids child
processes and kills the job on timeout. Imports must be exactly `cadquery`, `math` or `numpy`
(no submodules such as `cadquery.cqgi`), and `match` statements and strings containing `__` are
rejected: a security review found escapes through all three, and each is now a regression test.
The Streamlit app listens on `localhost` only. That is defence in depth, **not a sandbox**.
To let other people use it, read [SECURITY.md](SECURITY.md): `CAD_PUBLIC=1` runs every script
without network in its own user namespace, accepts only visitors' own keys, and rate-limits. A public
deployment must still run it in a container: non-root, no network, read-only filesystem.
I would not expose this to the open internet as-is.

**Geometry.** Prismatic, single-solid parts with clean features. It will still fail on: thin
walls, fillets tangent to another face, swept/lofted organic shapes, thread modelling, sheet
metal (needs `cq.Sketch` + bends), and anything where "make it look right" is the spec.
In the agent loop a build is validated as *a valid solid*; whether it is *the part you
wanted* is only graded in the benchmark, where a reference exists.

**Engineering scope.** Nominal dimensions only: no tolerances or GD&T in the model (drawings
carry a general tolerance), no strength or stiffness analysis (mass is volume × density), no
assemblies. STEP is a dumb solid — to edit the part you edit the CadQuery script, which the
agent does keep.

**Sketch input.** Qualitative, and not yet tried against a live model. Put the dimensions in
the prompt: they win over the drawing. The model is instructed to take layout and proportions
from the image and to fill gaps from legible numbers on it, so check the bounding box in the
report.

**Cost per part** measured $0.024–0.075 with `claude-opus-5-5` at effort `high` ($0.041 on
average over the ten parts; the one part that needed a repair cost the most). A repair loop multiplies input tokens: each
attempt resends the conversation (cached input is billed at a fraction of the input price), and
thinking tokens are billed as output. The cost the agent shows is an estimate from list
prices. `--max-repairs 1` caps the loop; `--reasoning-effort` trades cost and latency against
first-try success, which `bench.py` can measure.

## Notes for the Grok team

Design notes from building the client side of the tool-call loop. Grok itself has not been run
live yet, so there are no Grok benchmark claims:

1. **Streaming tool arguments would change the UX.** A tool call carries a whole 60-line
   script as a single JSON string; the UI shows nothing until it is complete. Partial-JSON
   streaming would let an app render the model *writing* the part, which is the demo.
2. **Tool-result shape is the contract.** This agent relies on a stable
   `{ok, error_type, error, failing_line, hint, traceback, geometry}` payload going back to the
   model as a plain `tool` message. Please keep that path boring.
3. **The interesting failure mode is a *wrong but valid* model.** The kernel says ok, the
   volume is plausible, and the bracket is mirrored. No amount of traceback helps; only the
   user does. Any first-class "critique my artifact" tool (screenshot or mass-properties
   feedback inside the loop) would close that gap. (`verify.py` closes it offline, for parts
   with a reference.)
4. **Model name is one line.** `XAI_MODEL` in `.env`; when the default moves on, this repo
   moves with an env var, not a refactor.
5. **What this repo will measure** (`bench.py`): parts solved by attempt 1/2/3/4, the spec
   verdict, median wall time, tokens and cost per part, across ten public mechanical parts.
   The numbers go into the results table once the benchmark has run against the live API,
   with every failing attempt kept in `results.json`.

## 한국어 요약

기계 부품을 **글이나 손스케치 사진으로 설명하면 AI 모델(Claude 기본, Grok 선택)이 CadQuery 코드를
쓰고, 직접 실행해 보고, 실패하면 에러 종류·실패한 줄·수정 힌트를 받아 스스로 고치는**(기본 3회)
CAD 에이전트입니다. 형상 커널은 로컬에 두고, 결과는 STL/STEP·스크립트와 바운딩박스·체적·단일
솔리드·BRep 유효성·수밀성 검증 리포트로 돌려줍니다. 기준 부품 10종은 프롬프트, 손으로 쓴 레퍼런스,
손계산 체적(Pappus 정리 등, CAD 커널과 10⁻⁸ mm³ 미만 차이)이 서로 맞고, 판정기(`verify.py`)는
위치·축 방향과 무관한 지문으로 ‘빌드된 것’이 아니라 ‘맞는 부품’인지 채점합니다. 일부러 틀린 부품
9건으로 판정기를 점검했고, STEP에서 3각법 도면(은선, 구멍표, 표제란)도 만듭니다. 설명서·부품
카탈로그와 포트폴리오는 `docs/`에 있습니다(PDF, 웹). 실제 Claude API(Opus 5.5, effort high)로
10종을 돌린 결과 10종 모두 빌드·사양 일치, 첫 시도 성공 9/10, 총 비용 약 $0.41였습니다(1회 실행).
기어 블랭크는 1회차의 필렛 선택자 오류를 2회차에 스스로 고쳤습니다. 예시는 모두 공개 가능한 일반 기계 부품입니다. MIT 라이선스.

## License

MIT — see [LICENSE](LICENSE). © 2026 Kim Jeoung Jung
