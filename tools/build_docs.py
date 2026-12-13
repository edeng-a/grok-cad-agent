#!/usr/bin/env python3
"""tools/build_docs.py — the Korean manual + part catalog (A4 portrait), the design portfolio
(A4 landscape) and a web version of the portfolio, built from the repository itself.

Every number in them comes from code in this repo, at build time:

* parts.py             — prompts, materials, notes and the hand ("closed-form") volumes,
* verify.py            — fingerprints of the reference parts, and GRADER_CASES below: deliberately
                         wrong variants of the references, built and graded on every run,
* bench/references/    — the no-API benchmark run (python bench.py --references),
* bench/<run>/         — live runs (python bench.py --provider anthropic ...), when present,
* docs/media/          — renders, drawings and screenshots made by the tools/ scripts,
* docs/data/tests.json — the last pytest result, written by --run-tests.

    python tools/build_docs.py                 # docs/manual_catalog.html, portfolio.html, index.html
    python tools/build_docs.py --run-tests     # also run pytest and record the result
    python tools/build_docs.py --pdf           # also print both PDFs (Node + Playwright)

Personal details for the portfolio live in docs/profile.json (keys: PROFILE_DEFAULTS); until
they are filled in, the portfolio shows highlighted [placeholders].
"""

from __future__ import annotations

import argparse
import datetime as dt
import html
import json
import statistics
import math
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from parts import BY_KEY, DENSITY, PARTS  # noqa: E402

DOCS = ROOT / "docs"
DATA = DOCS / "data"
esc = html.escape

PROFILE_DEFAULTS = {
    "name": "[이름]",
    "role": "[희망 직무 — 예: 기계설계 / 설계 자동화]",
    "school": "[학교 · 학과 · 졸업(예정)]",
    "email": "[이메일]",
    "phone": "[전화]",
    "my_part": "[본인이 한 일을 사실대로 적으세요 — 예: 부품 사양과 치수 결정, 손계산 검토, "
               "판정 기준 설계, 결과 해석]",
    "ai_note": "개발에는 AI 코딩 도구를 활용했습니다. [사양·치수·손계산·판정 기준을 직접 "
               "검토했다면 그렇게 적고, 아니라면 이 문장을 고치세요.]",
}

FACE_KO = {"plane": "평면", "cylinder": "원통", "cone": "원뿔", "torus": "토러스",
           "sphere": "구", "bspline": "자유곡면", "other": "기타"}
VERDICT_KO = {"match": "일치", "near": "근접", "differs": "불일치"}
PROVIDER_KO = {"anthropic": "Claude", "xai": "Grok"}

# Deliberately wrong (and deliberately "same part, built differently") variants of the
# references, graded with verify.compare on every build. The last field is the verdict the
# grader should give; the documents show what it actually gives.
GRADER_CASES = [
    ("l_bracket", "같은 브래킷을 다른 위치·방향으로 모델링", "move", None, "match"),
    ("flange", "볼트 구멍 배치를 45° 돌려 모델링 (같은 부품)", "replace",
     ("bolt_angles = (45.0, 135.0, 225.0, 315.0)", "bolt_angles = (0.0, 90.0, 180.0, 270.0)"),
     "match"),
    ("l_bracket", "다리 윗면 C1 모따기 누락", "replace",
     ('result = result.edges(">Z").chamfer(chamfer)', ""), "near"),
    ("motor_mount", "수직 모서리 R2 대신 R3", "replace", ("corner_r = 2.0", "corner_r = 3.0"),
     "near"),
    ("bearing_block", "베어링 시트 깊이 7 mm 대신 8 mm", "replace",
     ("seat_d, seat_depth = 22.0, 7.0", "seat_d, seat_depth = 22.0, 8.0"), "near"),
    ("flange", "볼트 구멍 PCD 90 대신 92", "replace", ("bolt_pcd = 90.0", "bolt_pcd = 92.0"),
     "differs"),
    ("motor_mount", "고정 구멍 Ø4.5 대신 Ø3.4", "replace", (".hole(mount_hole_d)", ".hole(3.4)"),
     "differs"),
    ("pipe_clamp", "볼트 구멍 Ø6.6 대신 Ø5 (탭 드릴 지름과 혼동)", "replace",
     ("bolt_d, bolt_r = 6.6, 45.0", "bolt_d, bolt_r = 5.0, 45.0"), "differs"),
    ("l_bracket", "떨어진 덩어리가 하나 더 생김 (솔리드 2개)", "extra", None, "differs"),
]


# ======================================================================================
# data
# ======================================================================================
def git(*args: str) -> str:
    try:
        return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True,
                              check=True).stdout.strip()
    except Exception:  # noqa: BLE001 - not a checkout
        return ""


def repo_url() -> str:
    m = re.search(r"([^/:]+)/([^/]+?)(?:\.git)?$", git("remote", "get-url", "origin"))
    return f"https://github.com/{m.group(1)}/{m.group(2)}" if m else ""


def load_profile() -> Dict[str, str]:
    prof = dict(PROFILE_DEFAULTS)
    path = DOCS / "profile.json"
    if path.exists():
        prof.update({k: v for k, v in json.loads(path.read_text(encoding="utf-8")).items() if v})
    return prof


def run_tests() -> Dict[str, Any]:
    """Run the whole pytest suite and keep the counts (docs/data/tests.json)."""
    with tempfile.TemporaryDirectory() as tmp:
        xml_path = Path(tmp) / "junit.xml"
        subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
                        f"--junitxml={xml_path}"], cwd=ROOT)
        suite = ET.parse(xml_path).getroot()
        suite = suite if suite.tag == "testsuite" else suite.find("testsuite")
        total = int(suite.get("tests", 0))
        failed = int(suite.get("failures", 0)) + int(suite.get("errors", 0))
        skipped = int(suite.get("skipped", 0))
        rec = {"date": dt.date.today().isoformat(), "total": total, "failed": failed,
               "skipped": skipped, "passed": total - failed - skipped,
               "seconds": round(float(suite.get("time", 0)), 1)}
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "tests.json").write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec


def grader_cases(refs: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
    import cadquery as cq

    import verify

    out = []
    for key, what, kind, change, expected in GRADER_CASES:
        code = BY_KEY[key].script.read_text(encoding="utf-8")
        if kind == "replace":
            assert change[0] in code, (key, change[0])
            code = code.replace(change[0], change[1])
        namespace: Dict[str, Any] = {}
        exec(compile(code, f"{key}.py", "exec"), namespace)  # trusted file from examples/
        shape = namespace["result"]
        if kind == "move":
            shape = (shape.rotate((0, 0, 0), (1, 0, 0), 90).rotate((0, 0, 0), (0, 0, 1), 180)
                     .translate((5, -7, 3)))
        elif kind == "extra":
            shape = shape.union(cq.Workplane("XY").box(5, 5, 5).translate((200, 0, 0)))
        report = verify.compare(verify.fingerprint(shape), refs[key])
        out.append({"key": key, "what": what, "expected": expected, **report})
    return out


FAIL_DEMO_CODE = """import cadquery as cq

w, d, t = 40.0, 30.0, 5.0
corner_r = 16.0

result = (
    cq.Workplane("XY").box(w, d, t)
    .edges("|Z").fillet(corner_r)
    .faces(">Z").workplane().hole(6.0)
)
"""


def failure_demo() -> Dict[str, Any]:
    """Run a deliberately broken script through the real runner; keep what the model is sent."""
    import agent
    import cad_exec

    with tempfile.TemporaryDirectory() as tmp:
        result = cad_exec.execute_cadquery_code(FAIL_DEMO_CODE, out_dir=tmp, stem="try1")
    return {"code": FAIL_DEMO_CODE, "payload": json.loads(agent._tool_result_for_model(result, 1, 4, True))}


def failure_json(payload: Dict[str, Any]) -> str:
    shown = dict(payload)
    tb = (shown.pop("traceback", "") or "").strip().splitlines()
    shown["traceback"] = "… " + (tb[-1].strip() if tb else "")
    return json.dumps(shown, indent=1, ensure_ascii=False)


def reason_ko(case: Dict[str, Any]) -> str:
    """One short Korean reason for a grader verdict."""
    if case["verdict"] == "match":
        return "체적·면적·관성·외형·구멍 배치·특징 치수가 모두 같음"
    dv = f"체적 {case['volume_delta_pct']:+.2f} %".replace("-", "−")
    if any("solids" in r for r in case["reasons"]):
        return f"솔리드가 1개가 아님, {dv}"
    parts = []
    if not case["holes_match"]:
        parts.append("구멍 지름·개수가 다름")
    elif not case["layout_match"]:
        parts.append("구멍 위치가 다름")
    elif not case["features_match"]:
        parts.append("필렛·원통 반지름이 다름")
    elif not case["faces_match"]:
        parts.append("면 구성이 다름")
    if abs(case["volume_delta_pct"]) >= 0.01:
        parts.append(dv)
    return ", ".join(parts) or "세부 치수가 다름"


def live_runs() -> List[Dict[str, Any]]:
    runs = []
    for path in sorted((ROOT / "bench").glob("*/results.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        meta = data.get("meta", {})
        if meta.get("provider") in (None, "references"):
            continue
        rows = {r["key"]: r for r in data.get("rows", []) if r.get("key")}
        label = (f"{PROVIDER_KO.get(meta['provider'], meta['provider'])} "
                 f"{meta.get('model', '')}" + (f" · {meta['effort']}" if meta.get("effort") else ""))
        runs.append({"dir": path.parent.name, "meta": meta, "rows": rows, "label": label})
    runs.sort(key=lambda r: (r["meta"].get("date", ""), r["dir"]))
    return runs


def summarize_run(run: Dict[str, Any]) -> Dict[str, Any]:
    rows = list(run["rows"].values())
    verdicts = [(r.get("spec") or {}).get("verdict") for r in rows]
    return {
        "n": len(rows),
        "built": sum(1 for r in rows if r.get("ok")),
        "match": verdicts.count("match"),
        "near": verdicts.count("near"),
        "differs": verdicts.count("differs"),
        "first_try": sum(1 for r in rows if r.get("first_ok_attempt") == 1),
        "cost": sum(r.get("cost_usd") or 0 for r in rows),
        "seconds": sum(r.get("wall_s") or 0 for r in rows),
        "out_tokens": sum(r.get("output_tokens") or 0 for r in rows),
    }


def repair_cases(run: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Parts a live run built only after a repair: what failed, and what the model changed."""
    out = []
    for key, row in run["rows"].items():
        log = row.get("attempts_log") or []
        if not row.get("ok") or (row.get("first_ok_attempt") or 1) <= 1 or not log:
            continue
        bad = next(a for a in log if not a.get("ok"))
        good = next((a for a in log if a.get("ok")), {})
        out.append({"key": key, "name_ko": BY_KEY[key].name_ko if key in BY_KEY else key,
                    "attempt": row["first_ok_attempt"], "error_type": bad.get("error_type") or "",
                    "error": bad.get("error") or "", "line": (bad.get("failing_line") or {}).get("code", ""),
                    "fix": good.get("rationale") or ""})
    return out


def live_summary(d: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not d["runs"]:
        return None
    run = d["runs"][-1]
    s = summarize_run(run)
    walls = sorted(r["wall_s"] for r in run["rows"].values() if r.get("ok") and r.get("wall_s"))
    s.update(label=run["label"], date=run["meta"].get("date", ""), repairs=repair_cases(run),
             median_s=statistics.median(walls) if walls else 0)
    return s


def live_status(d: Dict[str, Any]) -> str:
    s = d["live"]
    if not s:
        return ("실제 Claude API로 10종을 생성한 결과는 아직 없습니다. 키를 설정하면 명령 한 줄로 측정되고, "
                "이 문서를 다시 만들면 표가 채워집니다.")
    fixed = ", ".join(f"{c['name_ko']}({c['attempt']}회차)" for c in s["repairs"])
    return (f"실제 {s['label']}로 10종을 생성했습니다({s['date']}): 빌드 {s['built']}/{s['n']}, 사양 일치 "
            f"{s['match']}/{s['n']}, 첫 시도 성공 {s['first_try']}/{s['n']}, 총 ${s['cost']:.2f}, 부품당 중앙값 "
            f"{s['median_s']:.1f} s." + (f" 첫 시도에 실패한 부품은 오류 근거를 받아 스스로 고쳤습니다: {fixed}." if fixed else "")
            + " 한 번의 실행 결과이며, 반복 실행 편차는 아직 재지 않았습니다.")


def repair_case_html(d: Dict[str, Any], cls: str = "note") -> str:
    s = d["live"]
    if not s or not s["repairs"]:
        return ""
    c = s["repairs"][0]
    return (f'<div class="{cls}"><p><b>실제 실행에서 본 자기 수정: {esc(c["name_ko"])}</b></p>'
            f'<pre class="mini"><span class="c"># 1회차에서 실패한 줄</span>\n{esc(c["line"])}\n'
            f'<span class="c"># → {esc(c["error_type"])}: {esc(c["error"])}</span></pre>'
            f'<p>오류 근거를 받은 모델의 {c["attempt"]}회차 설명: “{esc(c["fix"])}” — 그 뒤 사양과 일치했습니다.</p></div>')


def collect(do_tests: bool = False) -> Dict[str, Any]:
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps

    import verify

    cache = ROOT / "bench" / ".reference"
    refs = verify.reference_fingerprints(cache)   # builds the reference STEP files if missing

    def exact_volume(key: str) -> float:
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(verify.load_shape(cache / f"{key}.step"), props)
        return props.Mass()

    ref_rows = {}
    ref_path = ROOT / "bench" / "references" / "results.json"
    if ref_path.exists():
        ref_rows = {r["key"]: r for r in json.loads(ref_path.read_text(encoding="utf-8"))["rows"]}
    runs = live_runs()
    parts = []
    for n, p in enumerate(PARTS, 1):
        parts.append({
            "n": n, "p": p, "fp": refs[p.key], "hand": p.volume, "cad": exact_volume(p.key),
            "terms": p.terms, "ref": ref_rows.get(p.key, {}),
            "live": [(run["label"], run["rows"].get(p.key)) for run in runs],
        })
    tests = run_tests() if do_tests else (
        json.loads((DATA / "tests.json").read_text()) if (DATA / "tests.json").exists() else None)
    cases = grader_cases(refs)
    d = {
        "fail_demo": failure_demo(),
        "parts": parts, "refs": refs, "runs": runs, "tests": tests,
        "ref_summary": {"n": len(ref_rows), "match": sum(
            1 for r in ref_rows.values() if (r.get("spec") or {}).get("verdict") == "match")},
        "cases": cases, "cases_ok": sum(c["verdict"] == c["expected"] for c in cases),
        "rev": git("rev-parse", "--short", "HEAD") or "-",
        "date": dt.date.today().isoformat(), "repo": repo_url(), "profile": load_profile(),
        "max_dv": max(abs(x["cad"] - x["hand"]) for x in parts),
    }
    d["live"] = live_summary(d)
    return d


# ======================================================================================
# formatting helpers
# ======================================================================================
SUP = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")


def num(v: float, nd: int = 2) -> str:
    if round(v, nd) == 0:
        v = 0.0
    s = f"{abs(v):,.{nd}f}"
    return ("−" if v < 0 else "") + s


def sci(x: float) -> str:
    """1.6e-10 → '1.6 × 10⁻¹⁰'."""
    if x == 0:
        return "0"
    mant, exp = f"{abs(x):.1e}".split("e")
    return f"{mant} × 10{str(int(exp)).translate(SUP)}"


def pow10_above(x: float) -> str:
    """The power of ten just above x: 7.8e-9 → '10⁻⁸'."""
    n = math.floor(math.log10(x)) + 1 if x > 0 else -12
    return "10" + str(n).translate(SUP)


def chip(verdict: Optional[str], text: Optional[str] = None) -> str:
    cls = verdict if verdict in ("match", "near", "differs") else "wait"
    label = text or (f"{verdict} · {VERDICT_KO[verdict]}" if verdict in VERDICT_KO else "대기")
    return f'<span class="chip {cls}">{esc(label)}</span>'


def holes_text(fp: Dict[str, Any]) -> str:
    items = [f"{d} × {n}" if n > 1 else d for d, n in fp["holes"].items()]
    return ", ".join(items) or "없음"


def faces_text(fp: Dict[str, Any]) -> str:
    order = ["plane", "cylinder", "cone", "torus", "sphere", "bspline", "other"]
    return " · ".join(f"{FACE_KO.get(k, k)} {fp['faces'][k]}" for k in order
                      if fp["faces"].get(k))


def extents_text(fp: Dict[str, Any]) -> str:
    return " × ".join(f"{round(e, 2):g}" for e in fp["extents_mm"]) + " mm"


def short_material(p) -> str:
    return p.material.split(" (")[0]


def media(rel: str) -> bool:
    return (DOCS / rel).exists()


def img(rel: str, alt: str, cls: str = "", style: str = "") -> str:
    if not media(rel):
        return f'<div class="missing {cls}">{esc(rel)} 없음</div>'
    st = f' style="{style}"' if style else ""
    return f'<img src="{rel}" alt="{esc(alt)}" class="{cls}"{st}>'


def render(key: str, alt: str, zoom: float = 1.0) -> str:
    """A part render; zoom > 1 crops the white margin around the part."""
    style = f"transform:scale({zoom})" if zoom != 1.0 else ""
    return f'<div class="rnd">{img(f"media/parts/{key}.png", alt, style=style)}</div>'


def drawing(key: str, alt: str, cls: str = "dwg", prefer: str = "svg") -> str:
    order = (".svg", ".png") if prefer == "svg" else (".png", ".svg")
    for ext in order:
        rel = f"media/drawings/{key}{ext}"
        if media(rel):
            return img(rel, alt, cls)
    return f'<div class="missing {cls}">도면 없음 — python tools/drawing.py --all docs/media/drawings</div>'


def live_cell(row: Optional[Dict[str, Any]]) -> str:
    if not row:
        return chip(None, "실행 전")
    if not row.get("ok"):
        return chip("differs", "빌드 실패")
    return chip((row.get("spec") or {}).get("verdict"))


def live_line(label: str, row: Optional[Dict[str, Any]]) -> str:
    if not row:
        return f"{esc(label)}: {chip(None, '실행 전')}"
    first = row.get("first_ok_attempt")
    bits = (["첫 시도 성공"] if first == 1 else
            [f"{first}회차 성공"] if first else [f"{row.get('attempts', '-')}회 시도"])
    if row.get("wall_s") is not None:
        bits.append(f"{row['wall_s']:.0f} s")
    if row.get("output_tokens"):
        bits.append(f"출력 {row['output_tokens']:,} 토큰")
    if row.get("cost_usd") is not None:
        bits.append(f"${row['cost_usd']:.3f}")
    return (f"{live_cell(row)} {esc(label)}<br><span class='small'>" + esc(" · ".join(bits))
            + "</span>")


def tests_text(d: Dict[str, Any]) -> str:
    t = d["tests"]
    if not t:
        return "pytest 테스트 스위트"
    if t["failed"]:
        return f"pytest {t['total']}개 중 {t['failed']}개 실패 ({t['date']})"
    return f"pytest {t['passed']}개 통과 ({t['date']})"


# ======================================================================================
# shared pieces
# ======================================================================================
CSS = r"""
:root{--graphite:#1c1e21;--on-dark:#f2f2ef;--on-dark-m:#a3a8af;--orange:#eb5a10;--orange-ink:#b84300;
--paper:#fafaf8;--paper2:#f0f0ec;--ink:#16181b;--ink2:#3a3e44;--ink3:#595e65;--rule:#c8cbcf;--rule2:#dcdedf;
--tint:#f0f0ec;--accent:#b84300;--accent-t:#f0f0ec;--ok:#16181b;--ok-t:#f0f0ec;--near:#16181b;--near-t:#f0f0ec;
--disp:"Pretendard","Pretendard Variable","Apple SD Gothic Neo","Noto Sans KR","Malgun Gothic",sans-serif;
--bad:#b42318;--bad-t:#fbe8e6;--wait:#5d6975;--wait-t:#edf0f3;
--sans:"Pretendard","Pretendard Variable",-apple-system,"Apple SD Gothic Neo","Noto Sans KR","Malgun Gothic",sans-serif;
--mono:"JetBrains Mono","Pretendard",Consolas,monospace}
*{box-sizing:border-box}
html{-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{margin:0;font-family:var(--sans);color:var(--ink);font-size:9.3pt;line-height:1.56;
word-break:keep-all;overflow-wrap:break-word;background:#d9dde1}
.page{position:relative;width:210mm;height:297mm;margin:8mm auto;background:var(--paper);overflow:hidden;
padding:17mm 14mm 14mm;box-shadow:0 1px 3px rgba(0,0,0,.18)}
.landscape .page{width:297mm;height:210mm;padding:15mm 16mm 13mm}
@media print{body{background:none}.page{margin:0;box-shadow:none;break-after:page}
.page:last-child{break-after:auto}}
.secbar{position:absolute;left:0;right:0;top:0;display:flex;gap:.8mm;height:2.4mm}
.secbar i{flex:1;background:var(--graphite)}.secbar i.on{background:var(--orange)}
.seclabel{position:absolute;left:14mm;top:8.6mm;font-size:8pt;font-weight:700;color:var(--ink3)}
.seclabel b{font:500 8pt var(--mono);letter-spacing:.04em;color:var(--orange-ink);margin-right:2.4mm}
.run-foot{position:absolute;left:14mm;right:14mm;bottom:6mm;display:flex;justify-content:space-between;
align-items:baseline;font-size:7.3pt;color:var(--ink3);border-top:.3mm solid var(--rule);padding-top:1.4mm}
.run-foot span:last-child{font:500 7.6pt var(--mono);letter-spacing:.04em}
.landscape .seclabel{left:16mm}
.landscape .run-foot{left:16mm;right:16mm}
h1{font-size:20pt;line-height:1.25;font-weight:700;letter-spacing:-.01em;margin:0 0 3mm}
h2{font-size:11.6pt;line-height:1.35;font-weight:700;margin:5.5mm 0 2mm}
h3{font-size:9.6pt;font-weight:700;margin:3.5mm 0 1.2mm}
p{margin:0 0 2.2mm}
p,li,figcaption,td,.t,.lead,.small{text-wrap:pretty}
h1,h2,h3{text-wrap:balance}
ul,ol{margin:0 0 2.5mm;padding-left:5mm}
li{margin:0 0 1.2mm}
.lead{font-size:10.6pt;color:var(--ink2);line-height:1.62;margin:0 0 5mm}
.small{font-size:7.9pt;color:var(--ink3);line-height:1.5}
b,strong{font-weight:700}
code{font-family:var(--mono);font-size:.86em;background:var(--paper2);padding:.1mm .9mm}
pre{font-family:var(--mono);font-size:7.7pt;line-height:1.6;background:var(--paper2);color:var(--ink);padding:2.6mm 3.4mm;
margin:0 0 3mm;white-space:pre-wrap;overflow-wrap:anywhere;word-break:normal}
pre .c{color:var(--ink3)}
pre.mini{font-size:6.8pt;line-height:1.5;padding:1.8mm 2.4mm;margin:1.2mm 0 1.6mm}
table{border-collapse:collapse;width:100%;font-size:8.2pt;line-height:1.45;margin:0 0 3mm}
th{font-weight:700;color:var(--ink);text-align:left;background:var(--paper2);border-bottom:.3mm solid var(--rule);
padding:1.2mm 1.8mm 1mm;font-size:7.6pt;white-space:nowrap}
td{border-bottom:.4pt solid var(--rule2);padding:1.15mm 1.8mm;vertical-align:top}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.nw{white-space:nowrap}
tr.total td{background:var(--paper2);border-bottom:none;font-weight:700}
tr.sub td{border-bottom:none;color:var(--ink3);padding-top:.4mm;padding-bottom:.4mm}
td.k{color:var(--ink3);white-space:nowrap;width:1%}
.chip{display:inline-block;font-size:7.2pt;font-weight:700;line-height:1.5;padding:0 1.5mm;border-radius:2px;
border:.3mm solid var(--ink);white-space:nowrap;vertical-align:.2mm}
.chip.match{background:var(--ink)!important;color:var(--on-dark)!important}
.chip.near{background:transparent;color:var(--ink)!important}
.chip.differs{border-color:var(--orange-ink);color:var(--orange-ink)!important;background:transparent!important}
.chip.wait{border-color:var(--rule);color:var(--ink3)!important;background:transparent!important}
figure{margin:0 0 3.5mm}
figcaption{font-size:7.6pt;color:var(--ink3);margin-top:1.4mm;line-height:1.45}
.shot{display:block;width:100%;border:.4pt solid var(--rule)}
.crop{overflow:hidden;border:.4pt solid var(--rule)}
.crop img{display:block;width:100%}
.rnd{overflow:hidden;display:flex;align-items:center;justify-content:center;background:var(--paper2)}
.rnd img{display:block;max-width:100%;max-height:100%;mix-blend-mode:multiply}
.note{border-top:.3mm solid var(--rule);border-bottom:.3mm solid var(--rule);padding:2.6mm 0;margin:0 0 3mm}
.note p:last-child,.note ul:last-child{margin-bottom:0}
.ph{text-decoration:underline dashed .3mm;text-underline-offset:1mm;text-decoration-color:var(--orange-ink)}
.missing{display:flex;align-items:center;justify-content:center;border:.5pt dashed var(--rule);
color:var(--ink3);font-size:8pt;min-height:30mm}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:7mm}
.steps{list-style:none;padding:0;counter-reset:s}
.steps>li{counter-increment:s;position:relative;padding-left:6.5mm;margin-bottom:2.2mm}
.steps>li:before{content:counter(s);position:absolute;left:0;top:.15mm;width:4.4mm;height:4.4mm;
border-radius:50%;background:var(--ink);color:var(--on-dark);font:500 6.6pt var(--mono);display:flex;
align-items:center;justify-content:center}
.toc{width:100%;font-size:10pt}
.toc td{border-bottom:.4pt dotted var(--rule);padding:1.9mm 0}
.toc td.num{width:12mm}
svg.fig{width:100%;height:auto;display:block;color:var(--ink)}
.tblock{position:absolute;right:8mm;bottom:8mm;border-collapse:collapse;font-size:7.8pt;margin:0}
.tblock{background:var(--paper)}
.tblock td{border:.35mm solid var(--ink);padding:1.3mm 2mm;vertical-align:top}
.tblock .k{display:block;font-size:6.3pt;color:var(--ink3);margin-bottom:.4mm}
.tblock .big{font-size:11pt;font-weight:700}
.sheet{position:absolute;inset:0;width:100%;height:100%;color:#4a4e55}
"""

SHEET_SVG = """<svg class="sheet" viewBox="0 0 {w} {h}" preserveAspectRatio="none" aria-hidden="true">
<rect x="8" y="8" width="{iw}" height="{ih}" fill="none" stroke="currentColor" stroke-width="0.35"/>
<g stroke="currentColor" stroke-width="0.35">
<line x1="{cx}" y1="0" x2="{cx}" y2="13"/><line x1="{cx}" y1="{hb}" x2="{cx}" y2="{h}"/>
<line x1="0" y1="{cy}" x2="13" y2="{cy}"/><line x1="{wb}" y1="{cy}" x2="{w}" y2="{cy}"/></g></svg>"""


def sheet(w: int, h: int) -> str:
    """A drawing-sheet frame with centring marks, for the covers."""
    return SHEET_SVG.format(w=w, h=h, iw=w - 16, ih=h - 16, cx=w / 2, cy=h / 2, hb=h - 13,
                            wb=w - 13)


def flow_svg() -> str:
    """The agent loop (top) and the benchmark grader (bottom)."""
    W, bw, gap, y0, bh = 1000, 150, 52.5, 52, 84
    xs = [20 + i * (bw + gap) for i in range(5)]
    boxes = [
        ("부품 설명", ["문장 또는", "치수 적힌 스케치 사진"]),
        ("AI 모델", ["Claude · Grok", "CadQuery 코드 작성"]),
        ("로컬 실행기", ["AST 검사 · 별도 프로세스", "시간 · 메모리 제한"]),
        ("형상 검사", ["솔리드 1개 · BRep 유효", "메쉬 수밀 · 체적 일치"]),
        ("결과 파일", ["STEP · STL", "CadQuery .py"]),
    ]
    out = [f'<svg class="fig" viewBox="0 0 {W} 300" role="img" aria-label="부품 설명이 AI 모델, '
           '로컬 실행기, 형상 검사를 거쳐 결과 파일이 되고, 실패하면 오류 근거와 함께 모델로 되돌아가며, '
           '결과는 손계산으로 검증한 레퍼런스와 지문으로 비교되어 판정된다">',
           '<defs><marker id="ah" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" '
           'markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" '
           'fill="currentColor"/></marker><marker id="aha" viewBox="0 0 10 10" refX="9" refY="5" '
           'markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L10,5 '
           'L0,10 z" fill="#b84300"/></marker></defs>',
           '<g font-family="Pretendard, sans-serif" fill="currentColor">']
    for (title, lines), x in zip(boxes, xs):
        out.append(f'<rect x="{x}" y="{y0}" width="{bw}" height="{bh}" fill="#fff" '
                   'stroke="currentColor" stroke-width="1.4"/>')
        out.append(f'<text x="{x + bw / 2}" y="{y0 + 30}" font-size="15" font-weight="700" '
                   f'text-anchor="middle">{title}</text>')
        for j, line in enumerate(lines):
            out.append(f'<text x="{x + bw / 2}" y="{y0 + 52 + j * 17}" font-size="12" '
                       f'text-anchor="middle" fill="#3a3e44">{line}</text>')
    for i, label in enumerate(["요청", "코드", "형상", "통과"]):
        x1, x2, yy = xs[i] + bw, xs[i + 1], y0 + bh / 2
        out.append(f'<line x1="{x1 + 2}" y1="{yy}" x2="{x2 - 3}" y2="{yy}" stroke="currentColor" '
                   'stroke-width="1.4" marker-end="url(#ah)"/>')
        out.append(f'<text x="{(x1 + x2) / 2}" y="{yy - 7}" font-size="11.5" text-anchor="middle" '
                   f'fill="#595e65">{label}</text>')
    yb, xm, xr, xc = y0 + bh, xs[1] + bw / 2, xs[2] + bw / 2, xs[3] + bw / 2
    out.append(f'<path d="M{xr} {yb + 2} V{yb + 26} M{xc} {yb + 2} V{yb + 26} H{xm} V{yb + 4}" '
               'fill="none" stroke="#b84300" stroke-width="1.8" marker-end="url(#aha)"/>')
    out.append(f'<text x="{(xm + xc) / 2}" y="{yb + 44}" font-size="12.5" text-anchor="middle" '
               'fill="#b84300" font-weight="600">실패: 오류 유형 · 실패한 줄 · 수정 힌트를 돌려보냄 '
               '(기본 3회)</text>')
    out.append(f'<path d="M{xc} {y0 - 2} V{y0 - 24} H{xm} V{y0 - 4}" fill="none" '
               'stroke="currentColor" stroke-width="1.2" stroke-dasharray="5 4" marker-end="url(#ah)"/>')
    out.append(f'<text x="{(xm + xc) / 2}" y="{y0 - 30}" font-size="12" text-anchor="middle" '
               'fill="#3a3e44">성공 후 1회: 바운딩 박스를 의도한 치수와 비교</text>')
    yl = 212
    lane = [(xs[2], "레퍼런스 10종", ["손계산 = CAD 체적"]),
            (xs[3], "지문 비교", ["체적 · 면적 · 관성 · 외형", "구멍 · 배치 · 특징 치수"]),
            (xs[4], "판정", ["match · near · differs"])]
    for x, title, lines in lane:
        out.append(f'<rect x="{x}" y="{yl}" width="{bw}" height="72" fill="#f0f0ec" '
                   'stroke="currentColor" stroke-width="1"/>')
        out.append(f'<text x="{x + bw / 2}" y="{yl + 26}" font-size="14" font-weight="700" '
                   f'text-anchor="middle">{title}</text>')
        for j, line in enumerate(lines):
            out.append(f'<text x="{x + bw / 2}" y="{yl + 46 + j * 16}" font-size="11.5" '
                       f'text-anchor="middle" fill="#3a3e44">{line}</text>')
    yy = yl + 36
    for a, b in ((xs[2], xs[3]), (xs[3], xs[4])):
        out.append(f'<line x1="{a + bw + 2}" y1="{yy}" x2="{b - 3}" y2="{yy}" '
                   'stroke="currentColor" stroke-width="1.2" marker-end="url(#ah)"/>')
    xo = xs[4] + bw / 2
    out.append(f'<path d="M{xo} {yb + 2} V{yl - 22} H{xs[3] + bw / 2} V{yl - 3}" fill="none" '
               'stroke="currentColor" stroke-width="1.2" marker-end="url(#ah)"/>')
    out.append(f'<text x="{xo - 8}" y="{yl - 28}" font-size="11.5" text-anchor="end" '
               'fill="#595e65">모델이 만든 STEP</text>')
    out.append(f'<text x="{xs[0]}" y="{yl + 22}" font-size="13" font-weight="700">벤치마크 채점</text>')
    out.append(f'<text x="{xs[0]}" y="{yl + 42}" font-size="11.5" fill="#3a3e44">bench.py · verify.py</text>')
    out.append(f'<text x="{xs[0]}" y="{yl + 60}" font-size="11.5" fill="#3a3e44">10개 프롬프트, 위치·축 방향 무관</text>')
    out.append("</g></svg>")
    return "\n".join(out)


def pappus_svg() -> str:
    """Why a chamfer ring is 2π (r − c/3) · ½c²: the removed triangle and its centroid."""
    return """<svg class="fig" viewBox="0 0 560 232" role="img" aria-label="바깥 모서리 모따기로 깎인
삼각형 단면의 도심은 회전축에서 r − c/3 떨어져 있어, 깎인 링의 체적은 2π (r − c/3) 곱하기 ½c²이다">
<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
<line x1="0" y1="0" x2="0" y2="6" stroke="#b84300" stroke-width="1.3"/></pattern>
<marker id="pa" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6"
orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="currentColor"/></marker>
<marker id="pb" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6"
orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#b84300"/></marker></defs>
<g font-family="Pretendard, sans-serif" fill="currentColor" font-size="13">
<line x1="20" y1="200" x2="540" y2="200" stroke="currentColor" stroke-width="1" stroke-dasharray="16 4 2 4"/>
<text x="24" y="220" fill="#595e65">회전축</text>
<path d="M60 200 V50 H370 L420 100 V200" fill="#f0f0ec" stroke="currentColor" stroke-width="1.6"/>
<path d="M370 50 H420 V100 Z" fill="url(#hatch)" stroke="#b84300" stroke-width="1.4"/>
<circle cx="403.3" cy="66.7" r="3.6" fill="#b84300"/>
<text x="395" y="41" text-anchor="middle">c</text>
<text x="428" y="80">c</text>
<line x1="100" y1="198" x2="100" y2="52" stroke="currentColor" stroke-width="1" marker-start="url(#pa)" marker-end="url(#pa)"/>
<text x="108" y="132">r</text>
<line x1="407" y1="66.7" x2="492" y2="66.7" stroke="#b84300" stroke-width=".8" stroke-dasharray="3 3"/>
<line x1="485" y1="198" x2="485" y2="69" stroke="#b84300" stroke-width="1.2" marker-start="url(#pb)" marker-end="url(#pb)"/>
<text x="492" y="138" fill="#b84300" font-weight="600">r − c/3</text>
<text x="150" y="98" font-weight="700">깎인 단면  A = ½ c²</text>
<text x="150" y="122">도심이 한 바퀴 도는 길이 = 2π (r − c/3)</text>
<text x="150" y="154" font-weight="700" fill="#b84300">V = 2π (r − c/3) · ½ c²</text>
</g></svg>"""


def verification_table(d: Dict[str, Any]) -> str:
    rows = "".join(
        f"<tr><td>{x['p'].name_ko}</td><td class='num'>{num(x['hand'], 3)}</td>"
        f"<td class='num'>{num(x['cad'], 3)}</td><td class='num'>{sci(abs(x['cad'] - x['hand']))}</td>"
        f"<td class='num'>{len(x['terms'])}</td></tr>" for x in d["parts"])
    return ("<table><thead><tr><th>부품</th><th class='num'>손계산 mm³</th>"
            "<th class='num'>CAD 커널 (BRep) mm³</th><th class='num'>|차이| mm³</th>"
            "<th class='num'>항 수</th></tr></thead><tbody>" + rows + "</tbody></table>")


def criteria_table() -> str:
    return (f"""<table><thead><tr><th>판정</th><th>조건</th></tr></thead><tbody>
<tr><td>{chip('match')}</td><td>체적·표면적·주관성모멘트가 0.01 % 이내, 외형이 0.02 mm 이내, 구멍의 지름·개수·배치, 필렛·원통 반지름·원뿔 각,
면 구성이 모두 같음</td></tr>
<tr><td>{chip('near')}</td><td>외형(±0.5 mm), 구멍과 배치가 같고 체적 차이 2 % 이내 — 모따기·필렛·깊이 같은 세부가 다름. 사람이 확인할 대상</td></tr>
<tr><td>{chip('differs')}</td><td>그 밖의 모든 경우 — 구멍 누락·이동·크기 오류, 외형 오류, 솔리드 2개 이상</td></tr></tbody></table>""")


def grader_table(d: Dict[str, Any]) -> str:
    rows = "".join(
        f"<tr><td class='nw'>{esc(BY_KEY[c['key']].name_ko)}</td><td>{esc(c['what'])}</td>"
        f"<td>{chip(c['verdict'])}</td><td style='color:var(--ink3)'>{esc(reason_ko(c))}</td></tr>"
        for c in d["cases"])
    return ("<table><thead><tr><th>부품</th><th>모델이 낼 법한 결과</th><th>판정</th>"
            "<th>판정 근거</th></tr></thead><tbody>" + rows + "</tbody></table>")


def terms_table(x: Dict[str, Any]) -> str:
    rows = "".join(f"<tr><td>{esc(t)}</td><td class='num'>{num(v)}</td></tr>"
                   for t, v in x["terms"])
    return (f"<table class='terms'><thead><tr><th>손계산 항</th><th class='num'>mm³</th></tr></thead>"
            f"<tbody>{rows}<tr class='total'><td>합계 (손계산)</td><td class='num'>{num(x['hand'], 3)}</td></tr>"
            f"<tr class='sub'><td>CAD 커널 (BRep)</td><td class='num'>{num(x['cad'], 3)}</td></tr>"
            f"<tr class='sub'><td>|차이|</td><td class='num'>{sci(abs(x['cad'] - x['hand']))}</td></tr>"
            "</tbody></table>")


def run_summary_table(d: Dict[str, Any]) -> str:
    rs = d["ref_summary"]
    rows = [f"<tr><td>손으로 쓴 레퍼런스 (도구 점검)</td><td class='num'>{rs['n']}/{rs['n']}</td>"
            f"<td class='num'>{rs['match']}/{rs['n']}</td><td class='num'>-</td>"
            "<td class='num'>$0</td></tr>"]
    for run in d["runs"]:
        s = summarize_run(run)
        rows.append(f"<tr><td>{esc(run['label'])} <span class='small'>({run['meta'].get('date', '')})</span></td>"
                    f"<td class='num'>{s['built']}/{s['n']}</td>"
                    f"<td class='num'>{s['match']}/{s['n']} <span class='small'>(근접 {s['near']})</span></td>"
                    f"<td class='num'>{s['first_try']}/{s['n']}</td><td class='num'>${s['cost']:.2f}</td></tr>")
    if not d["runs"]:
        rows.append("<tr><td>Claude claude-opus-5-5 · high</td><td class='num' colspan='4'>"
                    f"{chip(None, '실행 전')} <span class='small'>API 키 설정 후 "
                    "<code>python bench.py --provider anthropic</code></span></td></tr>")
    return ("<table><thead><tr><th>실행</th><th class='num'>빌드 성공</th><th class='num'>사양 일치</th>"
            "<th class='num'>첫 시도 성공</th><th class='num'>비용</th></tr></thead><tbody>"
            + "".join(rows) + "</tbody></table>")


def run_summary_compact(d: Dict[str, Any]) -> str:
    rs = d["ref_summary"]
    rows = [f"<tr><td>손으로 쓴 레퍼런스<br><span class='small'>도구 점검, API 없음</span></td>"
            f"<td>빌드 {rs['n']}/{rs['n']} · 일치 {rs['match']}/{rs['n']} · $0</td></tr>"]
    for run in d["runs"]:
        s = summarize_run(run)
        rows.append(f"<tr><td>{esc(run['label'])}<br><span class='small'>{run['meta'].get('date', '')}</span></td>"
                    f"<td>빌드 {s['built']}/{s['n']} · 일치 {s['match']}/{s['n']} (근접 {s['near']})<br>"
                    f"첫 시도 성공 {s['first_try']}/{s['n']} · ${s['cost']:.2f}</td></tr>")
    if not d["runs"]:
        rows.append(f"<tr><td>Claude claude-opus-5-5 · high</td><td>{chip(None, '실행 전')} "
                    "<span class='small'>API 키 설정 후 측정</span></td></tr>")
    return "<table><tbody>" + "".join(rows) + "</tbody></table>"


class Doc:
    """Pages with a running header/footer and page numbers; {{P:section}} and {{PAGES}} are
    filled in at the end."""

    def __init__(self, title: str, rev: str, landscape: bool = False):
        self.title, self.rev, self.landscape = title, rev, landscape
        self.pages: List[tuple] = []

    def add(self, body: str, section: str = "", bare: bool = False, cls: str = "") -> None:
        self.pages.append((section, body, bare, cls))

    def first_page(self, section: str) -> int:
        return next(i + 1 for i, (s, *_r) in enumerate(self.pages) if s == section)

    def render(self, head_extra: str = "") -> str:
        out = []
        sections = list(dict.fromkeys(sec for sec, _b, bare, _c in self.pages if not bare and sec))
        total = len(self.pages)
        for i, (section, body, bare, cls) in enumerate(self.pages, 1):
            n = sections.index(section) + 1 if section in sections else 0
            bar = "".join(f'<i class="{"on" if k == n else ""}"></i>' for k in range(1, len(sections) + 1))
            chrome = "" if bare else (
                f'<div class="secbar" aria-hidden="true">{bar}</div>'
                f'<div class="seclabel"><b>{n:02d}</b>{esc(section)}</div>'
                f'<div class="run-foot"><span>{esc(self.title)} · rev {esc(self.rev)}</span>'
                f'<span>{i:02d} / {total:02d}</span></div>')
            out.append(f'<section class="page {cls}{" bare" if bare else ""}">{chrome}{body}</section>')
        body_html = "\n".join(out).replace("{{PAGES}}", str(len(self.pages)))
        for m in set(re.findall(r"\{\{P:([^}]+)\}\}", body_html)):
            body_html = body_html.replace("{{P:%s}}" % m, str(self.first_page(m)))
        size = "A4 landscape" if self.landscape else "A4"
        return (f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>{esc(self.title)}'
                f'</title><link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;600&display=swap">'
                f'<style>@page{{size:{size};margin:0}}{CSS}{head_extra}</style></head>'
                f'<body class="{"landscape" if self.landscape else ""}">{body_html}</body></html>')


# ======================================================================================
# manual + catalog (A4 portrait)
# ======================================================================================
CATALOG_CSS = r"""
.cover{padding:0;background:var(--graphite);color:var(--on-dark)}
.cover .sheet{color:#4a4e55}
.cover .in{position:absolute;left:20mm;right:20mm;top:26mm}
.cover .in:before{content:"";display:block;width:20mm;height:2.4mm;background:var(--orange);margin-bottom:7mm}
.cover h1{font-size:46pt;line-height:1.1;font-weight:800;letter-spacing:-.02em;margin:0}
.cover .sub{font-size:17pt;font-weight:500;margin:2.5mm 0 8mm;color:var(--on-dark-m)}
.cover .lead{max-width:150mm;color:var(--on-dark)}
.cover .hero{position:absolute;left:8mm;right:8mm;top:112mm;height:122mm;background:var(--paper2)}
.cover .hero img{width:100%;height:100%;object-fit:contain;transform:scale(.96);mix-blend-mode:multiply}
.cover .facts{position:absolute;left:20mm;bottom:18mm;width:92mm;font-size:8.4pt;margin:0;padding-left:4mm;color:var(--on-dark-m)}
.cover .facts li{margin-bottom:1.3mm}
.cover .tblock{width:84mm;background:var(--graphite);color:var(--on-dark)}
.cover .tblock td{border-color:#4a4e55}.cover .tblock .k{color:var(--on-dark-m)}
.part .top{display:flex;justify-content:space-between;align-items:flex-end;margin-bottom:3mm}
.part .top h1{margin:0;font-size:19pt}
.part .top .no{font:500 8.5pt var(--mono);letter-spacing:.04em;color:var(--orange-ink);margin-bottom:.5mm}
.part .top .en{font:500 8.4pt var(--sans);letter-spacing:0;color:var(--ink3);margin-left:2.4mm}
.part .chips{display:flex;gap:1.4mm;flex-wrap:nowrap;flex-shrink:0}
.part .rowa{display:grid;grid-template-columns:76mm 1fr;gap:6mm;height:54mm;margin-bottom:2mm}
.part .rowa .rnd{height:54mm}
.part .rowa table{font-size:7.9pt;margin:0}
.part .rowa td{padding:.85mm 1.6mm}
.part .dwg{display:block;width:100%;height:auto}
.part .rowc{display:grid;grid-template-columns:1fr 1fr;gap:6mm;margin-top:2.5mm}
.part .terms{font-size:7.7pt;margin:0}
.part .terms td{padding:.8mm 1.4mm}
.part .prompt{font-size:7.4pt;line-height:1.5;color:var(--ink2);background:var(--paper2);padding:2mm 2.6mm;margin:0}
.part .notes{font-size:8pt;line-height:1.55;margin:0 0 2mm}
.part h3{margin:0 0 1mm;font-size:8.4pt}
.ovw td{vertical-align:middle}
.ovw .rnd{width:26mm;height:19.5mm}
.ui2{display:grid;grid-template-columns:50mm 1fr;gap:7mm;align-items:start}
"""


def manual_pages(doc: Doc, d: Dict[str, Any]) -> None:
    rs = d["ref_summary"]
    bound = pow10_above(d["max_dv"])

    # cover ------------------------------------------------------------------------------
    doc.add(f"""{sheet(210, 297)}
<div class="in"><h1>CAD Agent</h1><div class="sub">설명서 · 부품 카탈로그</div>
<p class="lead">문장이나 손스케치로 부품을 설명하면 AI 모델이 CadQuery 코드를 쓰고, 그 코드를 이 컴퓨터에서
직접 실행해 형상을 검사하고, 실패하면 오류를 근거로 스스로 고칩니다. 결과는 편집 가능한 STEP·STL과
치수를 바꿔 다시 돌릴 수 있는 파이썬 스크립트입니다.</p></div>
<div class="hero">{img("media/parts/flange.png", "4공 플랜지 렌더링")}</div>
<ul class="facts">
<li>기준 부품 {len(d['parts'])}종: 손계산 = CAD 체적 (차이 {bound} mm³ 미만)</li>
<li>레퍼런스 판정 {rs['match']}/{rs['n']} 일치, 틀린 부품 {d['cases_ok']}/{len(d['cases'])}건 의도대로 판정</li>
<li>AI 공급자 Claude(기본)·Grok — {('실제 API 결과 수록' if d['runs'] else '실제 API 결과는 키 설정 후 측정')}</li>
<li>{tests_text(d)}</li></ul>
<table class="tblock"><tr><td colspan="2"><span class="k">문서</span><span class="big">CAD Agent 설명서 · 부품 카탈로그</span></td></tr>
<tr><td><span class="k">버전</span>rev {d['rev']}</td><td><span class="k">작성일</span>{d['date']}</td></tr>
<tr><td><span class="k">쪽수</span>{{{{PAGES}}}}</td><td><span class="k">저장소</span>{esc(d['repo'].replace('https://', ''))}</td></tr></table>
""", bare=True, cls="cover")

    # contents ---------------------------------------------------------------------------
    sections = [("개요", "무엇을 하는 프로그램인가"), ("설치", "설치와 첫 실행"),
                ("API 키", "API 키와 모델 설정"), ("웹 앱", "웹 앱 사용법"),
                ("명령줄", "명령줄 사용법"), ("벤치마크", "벤치마크와 사양 판정"),
                ("비용·데이터·안전", "비용, 데이터, 안전"), ("문제 해결", "문제 해결"),
                ("카탈로그", "부품 카탈로그 (10종)"), ("부록", "부록: 손계산 방법 · 참고 규격 · 문서 재생성")]
    toc = "".join(f"<tr><td>{t}</td><td class='num'>{{{{P:{s}}}}}</td></tr>" for s, t in sections)
    live_note = ("이 문서의 벤치마크 쪽과 각 부품 쪽에 있습니다." if d["runs"] else
                 "아직 없습니다. <b>‘실행 전’</b>으로 표시된 칸은 키를 설정하고 "
                 "<code>python bench.py --provider anthropic</code>을 실행한 뒤 이 문서를 다시 만들면 채워집니다.")
    doc.add(f"""<h1>차례</h1>
<table class="toc">{toc}</table>
<h2>이 문서에 대하여</h2>
<p>이 문서의 그림, 영상, 표, 수치는 모두 저장소의 코드가 만든 것입니다. 렌더링은 기준 부품의 STEP을
three.js로, 도면은 같은 BRep에서 은선 제거 투영으로, 화면은 실제 웹 앱을 브라우저로 띄워 얻었습니다.
<code>python tools/build_docs.py</code>를 다시 실행하면 최신 결과로 다시 만들어집니다.</p>
<div class="note"><p><b>현재 상태.</b> API 키 없이 확인할 수 있는 부분(실행기, 자기 수정 루프, 형상 검사, Claude 연동
형식, 기준 부품 10종, 사양 판정기, 도면 생성기, 웹 앱)은 자동 테스트로 확인했습니다. 실제 Claude·Grok API로 10종을 생성한
결과는 {live_note}</p></div>
""", section="차례")

    # overview ---------------------------------------------------------------------------
    doc.add(f"""<h1>무엇을 하는 프로그램인가</h1>
<p class="lead">CAD Agent는 부품 설명을 받아 AI 모델에게 CadQuery 스크립트를 쓰게 하고, 그 스크립트를 실제로 실행해
나온 형상을 검사합니다. 모델은 “만들었다”고 주장할 수 없고, 실행 결과를 통보받을 뿐입니다.</p>
<figure>{flow_svg()}<figcaption>그림 1. 위: 에이전트 루프. 모델이 쓴 코드는 로컬에서 실행되고, 실패하거나 형상 검사에
걸리면 오류 근거와 함께 모델에게 돌아갑니다. 아래: 벤치마크는 결과 STEP을 손계산으로 검증한 레퍼런스와 비교해 판정합니다.</figcaption></figure>
<h2>단계별 동작</h2>
<ol class="steps">
<li><b>입력</b> — 문장, 또는 치수가 적힌 손스케치 사진(PNG·JPG·WEBP)과 보충 설명.</li>
<li><b>코드 작성</b> — 모델이 치수를 변수로 둔 CadQuery 스크립트를 쓰고 <code>execute_cadquery</code> 도구를 호출합니다.</li>
<li><b>실행</b> — 스크립트는 정적 검사(AST: import는 cadquery·math·numpy만, 파일·OS·프로세스 접근 차단)를 통과해야 하고,
새 하위 프로세스에서 시간 90 s·메모리 4 GB 제한을 걸고 실행됩니다.</li>
<li><b>형상 검사</b> — 바운딩 박스, 체적, 표면적, 솔리드 개수, BRep 유효성, 그리고 trimesh로 메쉬 수밀성과 메쉬·BRep 체적
차이를 확인합니다. 솔리드가 2개 이상이거나 BRep이 무효면 성공으로 치지 않습니다.</li>
<li><b>자기 수정</b> — 실패하면 오류 유형, 실패한 줄, 오류별 수정 힌트, traceback 끝부분을 모델에게 돌려보냅니다(기본 3회).</li>
<li><b>자체 점검</b> — 첫 성공 뒤 한 번, 모델이 바운딩 박스를 의도한 크기·위치와 비교해 고칠 기회를 가집니다.</li>
<li><b>출력</b> — STEP(편집 가능한 B-rep), STL(미리보기·3D 프린팅), 스크립트(.py: 치수만 바꿔 다시 실행).</li></ol>
<h2>함께 있는 도구</h2>
<table><tbody>
<tr><td class="k"><code>bench.py</code> · <code>verify.py</code></td><td>10종 벤치마크와 사양 판정 (위치·축 방향과 무관한 지문 비교)</td></tr>
<tr><td class="k"><code>tools/drawing.py</code></td><td>STEP·스크립트에서 3각법 도면(SVG·PNG): 은선, 중심선, 구멍표, 표제란</td></tr>
<tr><td class="k"><code>tools/render3d/</code></td><td>three.js 렌더링과 회전 영상(MP4)</td></tr>
<tr><td class="k"><code>tools/build_docs.py</code></td><td>이 설명서·카탈로그와 포트폴리오를 저장소 데이터로 다시 생성</td></tr></tbody></table>
""", section="개요")

    # install ----------------------------------------------------------------------------
    doc.add(f"""<h1>설치와 첫 실행</h1>
<p class="lead">Python 3.11 이상이 필요합니다(3.13에서 테스트). CadQuery(OpenCASCADE)는 큰 패키지라 처음 설치에 몇 분 걸릴 수 있습니다.</p>
<h2>설치</h2>
<pre>git clone {esc(d['repo'])}.git
cd {esc(d['repo'].rsplit('/', 1)[-1])}
python -m venv .venv
source .venv/bin/activate          <span class="c"># Windows: .venv\\Scripts\\activate</span>
pip install -r requirements.txt</pre>
<h2>키 없이 동작 확인</h2>
<pre>python agent.py --demo flange      <span class="c"># 예제 스크립트를 실제 CadQuery 실행기로 재생, API 호출 없음</span>
pytest -q                          <span class="c"># 자동 테스트 전체 (몇 분)</span>
python bench.py --references       <span class="c"># 기준 부품 10종 실행 + 사양 판정 (API 없음)</span></pre>
<p><code>--demo</code>는 <code>outputs/</code>에 <code>flange.step</code>, <code>flange.stl</code>, <code>flange.py</code>를 씁니다.
데모는 <code>l_bracket</code>, <code>shaft_collar</code>, <code>flange</code> 세 가지입니다.</p>
<h2>설치되는 것</h2>
<table><thead><tr><th>패키지</th><th>용도</th></tr></thead><tbody>
<tr><td>cadquery 2.8 (OCP 7.9)</td><td>형상 모델링 커널, STEP·STL 출력</td></tr>
<tr><td>trimesh</td><td>메쉬 수밀성·체적 독립 검사</td></tr>
<tr><td>anthropic · openai</td><td>Claude API · Grok API(OpenAI 호환) 클라이언트</td></tr>
<tr><td>streamlit · plotly</td><td>웹 앱과 3D 뷰어</td></tr>
<tr><td>python-dotenv · pillow · numpy</td><td><code>.env</code> 읽기, 스케치 이미지 처리, 수치 계산</td></tr></tbody></table>
<h2>선택: 그림과 문서를 다시 만들 때</h2>
<p>렌더링·화면 캡처·PDF는 Node.js 18 이상과 Playwright(Chromium)가 필요합니다. 부품 설계나 에이전트 실행에는 필요 없습니다.
명령은 부록의 ‘문서 다시 만들기’에 있습니다.</p>
""", section="설치")

    # keys -------------------------------------------------------------------------------
    doc.add("""<h1>API 키와 모델 설정</h1>
<p class="lead">기본 공급자는 Claude입니다. Grok도 같은 방식으로 쓸 수 있고, 키가 없으면 데모 모드로만 동작합니다.</p>
<h2>Claude</h2>
<ol class="steps">
<li><b>권장: <code>ant auth login</code></b> — Anthropic CLI로 브라우저에서 Claude Console 계정에 로그인합니다. 복사할 키가 없고,
SDK가 로그인 정보를 자동으로 찾습니다. <span class="small">설치: macOS <code>brew install anthropics/tap/ant</code>, Go가 있으면
<code>go install github.com/anthropics/anthropic-cli/v2/cmd/ant@latest</code></span></li>
<li><b>또는 API 키</b> — Claude Console에서 키를 만들고 <code>cp .env.example .env</code> 후 <code>ANTHROPIC_API_KEY=</code>에 넣습니다.
<code>.env</code>는 커밋되지 않습니다. 웹 앱 입력란에 넣은 키는 그 브라우저 세션에만 남습니다.</li></ol>
<table><thead><tr><th>모델</th><th>쓰임</th><th class="num">입력 / 출력 (USD, 100만 토큰당)</th></tr></thead><tbody>
<tr><td><code>claude-opus-5-5</code> (기본)</td><td>가장 정확함, 복잡한 부품</td><td class="num">$4 / $20</td></tr>
<tr><td><code>claude-sonnet-5-5</code></td><td>속도와 비용의 균형</td><td class="num">$2 / $10</td></tr>
<tr><td><code>claude-haiku-5-5</code></td><td>저비용, 단순한 부품</td><td class="num">$0.10 / $0.50</td></tr></tbody></table>
<p><b>Effort</b>(low · medium · <b>high</b>(기본) · xhigh · max)는 모델이 코드를 쓰기 전에 얼마나 생각할지를 정합니다. 높을수록 느리고
토큰을 더 쓰지만 어려운 부품에서 수정 횟수가 줄 수 있습니다. 생각 과정의 요약은 웹 앱 타임라인과 명령줄에 💭로 표시됩니다.</p>
<div class="note"><p><b>서버 측 대체 모델(fallback).</b> Opus·Sonnet에서 안전 분류기가 요청을 거절하면 API가 대체 모델로 다시 답하도록
켜 두었습니다. 대체 모델이 답한 경우 실행 로그에 표시됩니다. Haiku에는 이 기능이 없어 거절 사유만 표시됩니다.</p></div>
<h2>Grok</h2>
<p>console.x.ai에서 키를 만들어 <code>XAI_API_KEY</code>에 넣습니다. 기본 모델은 <code>grok-4.7</code>, Reasoning effort는 선택 사항입니다.</p>
<h2>공급자 선택 순서와 주요 환경 변수</h2>
<p>명령줄 <code>--provider</code>와 웹 앱 선택이 가장 우선이고, 그다음 <code>CAD_PROVIDER</code>, 모델 이름(<code>claude-…</code>/<code>grok-…</code>), 설정된 키 순서입니다.</p>
<table><thead><tr><th>변수</th><th>기본값</th><th>뜻</th></tr></thead><tbody>
<tr><td><code>CAD_PROVIDER</code></td><td>-</td><td><code>anthropic</code> 또는 <code>xai</code></td></tr>
<tr><td><code>CAD_CLAUDE_MODEL</code> · <code>CAD_CLAUDE_EFFORT</code></td><td>claude-opus-5-5 · high</td><td>Claude 기본 모델과 effort</td></tr>
<tr><td><code>CAD_CLAUDE_MAX_TOKENS</code></td><td>32000</td><td>응답 하나의 최대 토큰(생각 포함)</td></tr>
<tr><td><code>CAD_MAX_REPAIRS</code></td><td>3</td><td>첫 시도 뒤 자기 수정 횟수 (0~6)</td></tr>
<tr><td><code>CAD_SELF_CHECK</code></td><td>1</td><td>0이면 성공 후 바운딩 박스 자체 점검 생략</td></tr>
<tr><td><code>CAD_TIMEOUT_S</code> · <code>CAD_MEMORY_MB</code></td><td>90 · 4096</td><td>스크립트 1회 실행의 시간·메모리 한도</td></tr>
<tr><td><code>CAD_CLAUDE_PRICE_*</code> · <code>XAI_PRICE_*</code></td><td>표준 단가</td><td>비용 추정 표시용 단가 (USD/100만 토큰)</td></tr></tbody></table>
""", section="API 키")

    # web app ----------------------------------------------------------------------------
    doc.add(f"""<h1>웹 앱 사용법</h1>
<p class="lead"><code>streamlit run app.py</code>를 실행하고 브라우저에서 <code>http://localhost:8501</code>을 엽니다.
키가 없으면 데모 모드로 시작합니다.</p>
<figure><div class="crop" style="height:66mm">{img("media/ui/demo-01-start.png", "웹 앱 첫 화면")}</div>
<figcaption>그림 2. 첫 화면. 왼쪽 사이드바에서 모드와 모델을, 가운데에서 부품 설명과 스케치를 넣습니다.</figcaption></figure>
<div class="ui2"><figure><div class="crop" style="height:88mm">{img("media/ui/demo-02-provider.png", "사이드바의 모델 설정", style="margin-top:-35mm")}</div>
<figcaption>그림 3. 데모 모드를 끈 사이드바.</figcaption></figure>
<div><ol class="steps">
<li><b>데모 모드</b> — 예제 버튼을 누르면 <code>examples/</code>의 스크립트가 실제 실행기로 재생됩니다. 토큰을 쓰지 않습니다.</li>
<li><b>모델 설정</b> — 데모 모드를 끄면 공급자(Claude/Grok), API 키, 모델, 자기 수정 횟수(0~5), Effort가 나타납니다.</li>
<li><b>Check connection</b> — 토큰을 쓰지 않고, 이 키로 쓸 수 있는 모델 목록을 받아 선택한 모델이 있는지 확인합니다.</li>
<li><b>부품 설명</b> — 치수는 한 번씩, 기준(원점·면)을 분명히 씁니다. 스케치 사진은 ‘Hand sketch’에 올립니다(10 MB, PNG·JPG·WEBP).</li>
<li><b>Generate part</b> — 시도마다 상태가 갱신되고, 실패하면 오류와 되돌려 보낸 힌트가 타임라인에 남습니다.</li></ol>
<h3>좋은 설명을 쓰는 법</h3>
<ul class="small"><li>모든 치수를 mm로 한 번씩만 씁니다. 전체 높이와 부분 높이를 둘 다 쓰면 어느 쪽이 기준인지 밝힙니다.</li>
<li>구멍은 ‘개수 × 지름’, 위치는 기준 모서리나 중심에서의 거리로, 관통인지 깊이인지 씁니다.</li>
<li>모따기·필렛은 어느 모서리인지 씁니다(예: “네 수직 모서리에 R2”).</li>
<li>부품 카탈로그의 각 쪽에 실제로 쓴 설명이 예시로 있습니다.</li></ul></div></div>
""", section="웹 앱")
    doc.add(f"""<h2 style="margin-top:0">결과 화면</h2>
<figure>{img("media/ui/demo-03-result.png", "결과 화면", "shot")}
<figcaption>그림 4. 시도 수, 걸린 시간, API 비용 추정, 체적. 3D 뷰어는 드래그로 회전, 휠로 확대합니다. 오른쪽 ‘Geometry check’ 표는
바운딩 박스, 체적, 표면적, 솔리드 수, BRep 유효성, 메쉬 수밀성, 메쉬·BRep 체적 차이입니다. 아래 버튼으로 STL·STEP·스크립트를 받습니다.</figcaption></figure>
<figure>{img("media/ui/demo-05-log.png", "자기 수정 타임라인과 실행 로그", "shot")}
<figcaption>그림 5. ‘Self-correction timeline’은 시도마다 모델의 설명, 실패한 줄, 되돌려 보낸 힌트를, ‘Run log’는 도구 호출과
실행 결과를 순서대로 보여 줍니다. 데모 화면이라 한 번에 성공한 기록입니다. 화면 녹화: <code>docs/media/ui/demo-walkthrough.mp4</code></figcaption></figure>
""", section="웹 앱")

    # CLI --------------------------------------------------------------------------------
    doc.add("""<h1>명령줄 사용법</h1>
<p class="lead">웹 앱과 같은 루프를 터미널에서 돌립니다. 결과는 <code>outputs/</code>(또는 <code>--out</code>)에
<code>part.step</code>, <code>part.stl</code>, <code>part.py</code>로 저장되고, 수정한 시도는 <code>part_try2.*</code>처럼 남습니다.</p>
<pre>python agent.py "Round flange: Ø120 x 12 mm plate with a raised hub Ø70 x 8 mm ..."
python agent.py --provider anthropic --model claude-sonnet-5-5 --reasoning-effort medium "..."
python agent.py --image sketch.jpg "Plate from the sketch, all sizes in mm"
python agent.py --demo flange --json      <span class="c"># 키 없이, 마지막 결과를 JSON으로</span></pre>
<table><thead><tr><th>옵션</th><th>뜻</th></tr></thead><tbody>
<tr><td><code>--provider anthropic|claude|xai|grok</code></td><td>공급자. 생략하면 CAD_PROVIDER → 모델 이름 → 설정된 키</td></tr>
<tr><td><code>--model</code></td><td>모델 ID (기본: claude-opus-5-5 / grok-4.7)</td></tr>
<tr><td><code>--reasoning-effort low|medium|high|xhigh|max</code></td><td>생각의 깊이 (max는 Claude만)</td></tr>
<tr><td><code>--max-repairs N</code></td><td>첫 시도 뒤 자기 수정 횟수 (기본 3)</td></tr>
<tr><td><code>--no-self-check</code></td><td>성공 후 바운딩 박스 자체 점검 생략</td></tr>
<tr><td><code>--image 파일</code></td><td>손스케치 사진 (jpg·png·webp)</td></tr>
<tr><td><code>--out 폴더</code> · <code>--json</code></td><td>출력 폴더 · 마지막 이벤트를 JSON으로 출력</td></tr>
<tr><td><code>--api-key</code></td><td>키 직접 지정 (보통은 <code>.env</code>나 <code>ant auth login</code>을 씀)</td></tr></tbody></table>
<p>종료 코드는 성공 0, 실패 1, 사용법 오류 2입니다. 실행 중에는 시도마다 모델의 설명, 💭 생각 요약, 실행 결과(바운딩 박스·체적·솔리드 수)가 출력됩니다.</p>
<h2>출력 파일을 쓰는 법</h2>
<ul><li><b>STEP</b> — SolidWorks, CATIA, NX, Fusion, FreeCAD에서 열어 이어서 설계합니다(면·모서리가 살아 있는 B-rep).</li>
<li><b>STL</b> — 3D 프린팅 슬라이서와 미리보기용 메쉬.</li>
<li><b>스크립트(.py)</b> — 맨 위 치수 변수만 바꿔 다시 실행하면 같은 부품의 크기 변형(패밀리)이 나옵니다.</li>
<li><b>도면</b> — <code>python tools/drawing.py part.step -o part.svg --title "브래킷" --material SS275 --png part.png</code>로 3각법 도면을 만듭니다.
치수는 외형만 자동으로 넣고, 구멍은 구멍표로 정리합니다.</li></ul>
""", section="명령줄")

    # bench ------------------------------------------------------------------------------
    doc.add(f"""<h1>벤치마크와 사양 판정</h1>
<p class="lead">‘빌드된다’와 ‘맞는 부품이다’는 다릅니다. 벤치마크는 10개 부품 설명을 모델에게 주고, 나온 STEP을 손계산으로 검증한
레퍼런스와 비교해 판정합니다. 비교는 위치와 축 방향에 무관한 지문(fingerprint)으로 합니다.</p>
<pre>python bench.py --references                    <span class="c"># API 없이: 레퍼런스 10종으로 도구 점검</span>
python bench.py --provider anthropic            <span class="c"># Claude (기본 claude-opus-5-5, effort high)</span>
python bench.py --provider anthropic --model claude-haiku-5-5 --only flange
python verify.py my_part.step flange            <span class="c"># 아무 STEP이나 레퍼런스와 비교</span></pre>
<p>토큰을 쓰기 전에 무료 모델 목록 호출로 키를 확인합니다. 결과는 <code>bench/&lt;공급자&gt;-&lt;모델&gt;-&lt;effort&gt;/results.md·json</code>에
저장되고, <code>--only</code>는 부품 이름이나 키의 일부로 거릅니다.</p>
<h2>판정 기준</h2>
{criteria_table()}
<h2>판정기 점검: 일부러 틀린 부품</h2>
<p>레퍼런스 스크립트의 한 줄을 바꿔 ‘모델이 낼 법한 실수’를 만들고 채점했습니다. 아래 판정은 이 문서를 만들 때 실제로 계산한 값입니다
({d['cases_ok']}/{len(d['cases'])}건 의도한 판정).</p>
{grader_table(d)}
<h2>벤치마크 결과</h2>
{run_summary_table(d)}
<p class="small">‘첫 시도 성공’은 자기 수정 없이 처음 실행한 스크립트가 빌드된 부품 수, 비용은 응답의 토큰 사용량과 표준 단가로 계산한 추정치입니다.</p>
""", section="벤치마크")

    lv = d["live"]
    measured = (f'<div class="note"><p><b>실측 ({esc(lv["label"])}, {lv["date"]}).</b> 10종 전체 ${lv["cost"]:.2f}, '
                f'부품당 평균 ${lv["cost"] / lv["n"]:.3f}, 부품당 시간 중앙값 {lv["median_s"]:.1f} s, 출력 토큰 합계 {lv["out_tokens"]:,}. '
                '위 추정보다 쌌습니다. 대부분 첫 시도에 성공해 수정 라운드가 거의 없었기 때문입니다.</p></div>' if lv else "")
    doc.add("""<h1>비용, 데이터, 안전</h1>
<h2 style="margin-top:2mm">비용 (추정)</h2>
<p>비용의 대부분은 출력 토큰(생각 포함)입니다. 시도 한 번은 입력 약 1,500~4,000 토큰(시스템 프롬프트, 도구 정의, 설명, 이전 시도)과
출력 수천 토큰(생각, 코드 약 600~1,000 토큰)입니다. 시스템 프롬프트와 도구 정의는 프롬프트 캐시로 다시 읽어 입력 비용을 줄입니다.</p>
<table><thead><tr><th>모델 · effort</th><th class="num">부품 하나 (추정)</th><th class="num">10종 벤치마크 (추정)</th></tr></thead><tbody>
<tr><td>claude-opus-5-5 · high</td><td class="num">$0.1 ~ 0.5</td><td class="num">$1 ~ 5</td></tr>
<tr><td>claude-sonnet-5-5 · high</td><td class="num">약 절반</td><td class="num">$0.5 ~ 2.5</td></tr>
<tr><td>claude-haiku-5-5 · high</td><td class="num">약 1/40</td><td class="num">$0.1 이하</td></tr></tbody></table>
<p class="small">추정치입니다. 실제 값은 웹 앱의 ‘API cost’, 명령줄 출력, 벤치마크 결과 표에 기록됩니다.</p>""" + measured + """
<h2>API로 보내는 데이터와 키 관리</h2>
<ul><li>보내는 것: 시스템 프롬프트, 부품 설명과 스케치 이미지, 모델이 쓴 코드의 실행 결과(형상 수치, 오류 메시지와 traceback 끝부분).
컴퓨터의 다른 파일은 보내지 않습니다.</li>
<li>키는 <code>.env</code>(커밋 제외) 또는 <code>ant auth login</code> 프로필에 두고, 모델이 쓴 코드를 실행하는 하위 프로세스의 환경에서는 API 키를 뺍니다.</li>
<li>웹 앱 입력란의 키는 브라우저 세션에만 남고 디스크에 쓰지 않습니다.</li></ul>
<h2>안전</h2>
<p>모델이 쓴 코드는 이 컴퓨터에서 실행됩니다. 보호 장치: AST 정적 검사(허용 import는 cadquery·math·numpy, <code>open</code>·<code>exec</code>·OS·네트워크·파일 입출력 이름 차단),
별도 하위 프로세스, 실행 시간(90 s)·메모리(4 GB)·파일 크기(512 MB)·CPU 시간 제한(Linux·macOS), Windows에서는 Job Object로 메모리 제한과 하위 프로세스 생성 금지.
import는 정확히 cadquery·math·numpy만 되고(하위 모듈 불가), <code>match</code> 문과 <code>__</code>가 든 문자열은 거부합니다. 보안 점검에서 찾은 우회 경로 세 가지를 막고 회귀 테스트로 남겼습니다.
웹 앱은 이 컴퓨터(localhost)에서만 열립니다. <b>컨테이너 수준의 격리는 아닙니다.</b></p>
<p>다른 사람이 쓰도록 공개할 때는 <code>CAD_PUBLIC=1</code>을 켭니다. 서버에 API 키가 있으면 시작하지 않고(방문자가 자기 키 입력),
모든 스크립트를 네트워크가 없는 별도 사용자 네임스페이스에서 실행하며, 접근 코드·동시 실행·시간당 실행 제한을 겁니다.
전용 계정이나 VM, HTTPS 리버스 프록시 뒤에서 운영하고, 자세한 절차와 남는 위험은 저장소의 <code>SECURITY.md</code>를 보세요.</p>
""", section="비용·데이터·안전")

    # troubleshooting --------------------------------------------------------------------
    doc.add("""<h1>문제 해결</h1>
<table><thead><tr><th style="width:36%">증상</th><th>원인과 조치</th></tr></thead><tbody>
<tr><td>“Cannot reach Claude … authentication”</td><td>로그인·키가 없습니다. <code>ant auth login</code>을 하거나 <code>.env</code>의 <code>ANTHROPIC_API_KEY</code>를 확인합니다.
벤치마크는 이 단계에서 멈추고 토큰을 쓰지 않습니다.</td></tr>
<tr><td>401 · 403</td><td>키 오타, 만료, 권한 문제. 웹 앱의 Check connection으로 확인합니다.</td></tr>
<tr><td>모델을 찾을 수 없음 (404)</td><td>모델 ID 오타이거나 이 키로 쓸 수 없는 모델입니다. Check connection이 쓸 수 있는 목록을 보여 줍니다.</td></tr>
<tr><td>“Could not build the part” (수정 횟수 소진)</td><td>설명이 모호하거나 치수가 서로 맞지 않을 가능성이 큽니다. 치수를 한 번씩, 기준을 분명히 다시 쓰거나,
자기 수정 횟수·effort를 올립니다. 타임라인의 실패한 줄과 힌트가 단서입니다.</td></tr>
<tr><td>“Built, but the geometry check failed”</td><td>솔리드가 여러 개이거나 BRep이 무효, 메쉬가 수밀하지 않습니다. 떨어진 덩어리나 0 두께 면이 생기는 설명인지 확인합니다.</td></tr>
<tr><td>실행 시간 초과</td><td>복잡한 불리언·패턴. <code>CAD_TIMEOUT_S</code>를 늘리거나 형상을 단순하게 설명합니다.</td></tr>
<tr><td>응답이 잘림 (max_tokens)</td><td>생각이 길어 응답 한도에 닿았습니다. <code>CAD_CLAUDE_MAX_TOKENS</code>를 늘리거나 effort를 낮춥니다.</td></tr>
<tr><td>거절(refusal) 알림</td><td>안전 분류기가 요청을 거절했습니다. Opus·Sonnet은 대체 모델이 답했는지 로그에 표시됩니다. 기계 부품 설명으로 다시 씁니다.</td></tr>
<tr><td>비용이 $0으로 표시</td><td>단가를 모르는 모델입니다. <code>CAD_CLAUDE_PRICE_*</code>로 단가를 넣습니다.</td></tr>
<tr><td>CadQuery 설치 실패</td><td>Python 3.11 이상인지 확인하고, 새 가상환경에서 <code>pip install -r requirements.txt</code>를 다시 실행합니다.</td></tr>
</tbody></table>
<h2>Claude Code를 함께 쓰는 경우</h2>
<p>Claude Code가 자신의 <code>/login</code>이 곧 만료되거나 만료되었다고 알리면, 계속하기 전에 <code>/login</code>을 먼저 하세요. 그러지 않으면
Claude Code가 묻지 않고 <code>ant auth login</code> 로그인으로 전환해, 그때까지의 대화를 Console 조직으로 보내고 그 조직에 요금이 청구될 수 있습니다.</p>
""", section="문제 해결")


def catalog_pages(doc: Doc, d: Dict[str, Any]) -> None:
    rows = []
    for x in d["parts"]:
        p, fp = x["p"], x["fp"]
        live = live_cell(x["live"][-1][1]) if x["live"] else chip(None, "실행 전")
        rows.append(
            f"<tr><td>{render(p.key, p.name_ko, 1.22)}</td>"
            f"<td><b>{p.name_ko}</b><br><span class='small'>{esc(p.name)} · <code>{p.key}</code></span></td>"
            f"<td class='small nw'>{esc(short_material(p))}</td>"
            f"<td class='num'>{p.mass_g:,.1f} g</td><td class='num small'>{extents_text(fp)}</td>"
            f"<td class='small'>{esc(holes_text(fp))}</td>"
            f"<td>{chip((x['ref'].get('spec') or {}).get('verdict'))}</td><td>{live}</td></tr>")
    doc.add(f"""<h1>부품 카탈로그</h1>
<p class="lead">벤치마크에 쓰는 기준 부품 10종입니다. 각 부품은 설명(프롬프트), 손으로 쓴 CadQuery 레퍼런스, 손계산 체적
세 가지가 서로 맞아야 기준으로 인정됩니다. 질량은 손계산 체적 × 밀도입니다.</p>
<table class="ovw"><thead><tr><th></th><th>부품</th><th>재질</th><th class="num">질량</th><th class="num">외형</th>
<th>구멍</th><th>레퍼런스</th><th>라이브</th></tr></thead><tbody>{''.join(rows)}</tbody></table>
<p class="small">‘레퍼런스’는 레퍼런스 스크립트를 벤치마크 경로로 실행해 스스로와 비교한 결과(도구 점검), ‘라이브’는 실제 AI 모델이 만든 부품의 판정입니다.</p>
""", section="카탈로그")

    for x in d["parts"]:
        p, fp = x["p"], x["fp"]
        ref_v = (x["ref"].get("spec") or {}).get("verdict")
        lives = "".join(f"<tr><td class='k'>라이브</td><td>{live_line(lbl, row)}</td></tr>"
                        for lbl, row in x["live"]) or (
            f"<tr><td class='k'>라이브</td><td>{chip(None, '실행 전')} <span class='small'>API 키 설정 후</span><br>"
            f"<code class='nw'>python bench.py --provider anthropic --only {p.key}</code></td></tr>")
        top_live = live_cell(x["live"][-1][1]) if x["live"] else chip(None, "라이브 실행 전")
        doc.add(f"""<div class="top"><div><div class="no">No. {x['n']:02d}<span class="en">{esc(p.name)}</span></div><h1>{p.name_ko}</h1></div>
<div class="chips">{chip('match', '손계산 = CAD')}{chip(ref_v, '레퍼런스 ' + (ref_v or '-'))}{top_live}</div></div>
<div class="rowa">{render(p.key, p.name_ko + " 렌더링", 1.12)}
<table><tbody>
<tr><td class="k">재질</td><td>{esc(p.material)}</td></tr>
<tr><td class="k">가공</td><td>{esc(p.process)}</td></tr>
<tr><td class="k">질량</td><td>{p.mass_g:,.1f} g <span class="small">(밀도 {DENSITY[p.material]} g/cm³)</span></td></tr>
<tr><td class="k">체적 · 표면적</td><td>{num(x['cad'], 2)} mm³ · {num(fp['area_mm2'], 1)} mm²</td></tr>
<tr><td class="k">외형</td><td>{extents_text(fp)}</td></tr>
<tr><td class="k">구멍</td><td>{esc(holes_text(fp))}</td></tr>
<tr><td class="k">면 구성</td><td>{faces_text(fp)}</td></tr>
{lives}</tbody></table></div>
{drawing(p.key, p.name_ko + " 도면")}
<div class="rowc"><div>{terms_table(x)}</div>
<div><h3>설계 메모</h3><p class="notes">{esc(p.notes_ko)}</p>
<h3>모델에게 준 설명 (프롬프트)</h3><p class="prompt">{esc(p.prompt)}</p></div></div>
""", section="카탈로그", cls="part")


def appendix_pages(doc: Doc, d: Dict[str, Any]) -> None:
    fl = next(x for x in d["parts"] if x["p"].key == "flange")
    doc.add(f"""<h1>부록: 손계산 방법</h1>
<p class="lead">레퍼런스가 맞는지는 CAD 커널과 독립적인 손계산으로 확인합니다. 모든 체적은 아래 식의 합이고 <code>parts.py</code>에
항별로 적혀 있습니다. 10종 모두 CAD 커널(BRep)이 적분한 체적과 {pow10_above(d['max_dv'])} mm³ 미만으로, 즉 부동소수점 오차 수준에서 일치합니다.</p>
<table><thead><tr><th style="width:32%">형상 요소</th><th>식</th></tr></thead><tbody>
<tr><td>원기둥 · 구멍</td><td>V = π r² h</td></tr>
<tr><td>45° 모따기 링 (바깥 모서리)</td><td>Pappus 정리: 단면 ½c², 도심 반지름 r − c/3 → V = 2π (r − c/3) · ½c²</td></tr>
<tr><td>45° 모따기 링 (구멍 입구)</td><td>V = 2π (r + c/3) · ½c²</td></tr>
<tr><td>오목 필렛 링 (허브 뿌리)</td><td>단면 (1 − π/4) f², 각 벽에서 도심까지 f (10 − 3π) / (12 − 3π) → V = 2π (r + 도심 거리) · 단면</td></tr>
<tr><td>원의 띠 (−a ≤ t ≤ a)</td><td>∫ √(r² − t²) dt = a √(r² − a²) + r² asin(a / r)</td></tr>
<tr><td>키홈 (폭 b, 바닥이 축에서 t)</td><td>V = (b · t − 원의 띠 면적) · L</td></tr>
<tr><td>둥근 모서리 사각형</td><td>A = L · W − (4 − π) R²</td></tr>
<tr><td>사다리꼴 홈 (풀리)</td><td>A = (b₁ + b₂) h / 2, 도심 r₀ + h (b₁ + 2b₂) / (3 (b₁ + b₂)), V = 2π · 도심 · A</td></tr>
<tr><td>90° 접시 구멍</td><td>원뿔대 V = π h / 3 · (R² + R r + r²)</td></tr></tbody></table>
<figure style="width:130mm;margin:1mm auto 3mm">{pappus_svg()}<figcaption>그림 6. Pappus 제2정리: 회전체의 체적 = 단면적 × 단면의 도심이 한 바퀴 도는 길이.
바깥 모서리 모따기로 깎인 삼각형의 도심은 축에서 r − c/3에 있습니다.</figcaption></figure>
<h2>예: 4공 플랜지</h2>
<div class="cols"><div>{terms_table(fl)}</div>
<div><p>판, 허브, 구멍은 원기둥 식으로, 0.8 mm 모따기는 위치에 따라 바깥 모서리(살 제거), 구멍 입구(살 제거),
허브 뿌리의 안쪽 모서리(살 추가) 식을 씁니다. 허브 뿌리의 모따기는 모서리를 깎는 것이 아니라 오목한 구석을 채우므로 +입니다.</p>
<p>항별로 맞춘 덕분에, 레퍼런스 스크립트에서 모따기 하나가 빠지거나 반지름이 틀리면 체적 비교에서 바로 드러납니다
(<code>tests/test_parts.py</code>, 허용 오차 0.02 mm³).</p></div></div>
""", section="부록")
    doc.add("""<h2 style="margin-top:0">참고 규격과 치수 근거</h2>
<table><thead><tr><th style="width:34%">항목</th><th>쓰인 곳과 값</th></tr></thead><tbody>
<tr><td>ISO 273 관통 구멍 (중급, medium)</td><td>M3 → Ø3.4, M4 → Ø4.5, M6 → Ø6.6 (모터 마운트, L 브래킷, 베어링 블록, 파이프 클램프)</td></tr>
<tr><td>KS B 1311 평행 키·키홈</td><td>4×4 키(축 Ø10~12): 보스 쪽 깊이 t₂ = 1.8 → 6 + 1.8 = 7.8 (풀리).
6×6 키(축 Ø17~22): t₂ = 2.8 → 10 + 2.8 = 12.8 (기어 블랭크)</td></tr>
<tr><td>NEMA 17 스테핑 모터</td><td>파일럿 보스 Ø22, 체결 피치 31 mm 정사각, M3 나사</td></tr>
<tr><td>608 깊은 홈 볼 베어링</td><td>8 × 22 × 7. 실제 도면이라면 시트 Ø22에 H7(또는 J7) 공차와 표면 거칠기를 지정</td></tr>
<tr><td>도면 일반 공차</td><td>KS B ISO 2768-1 m (도면 표제란)</td></tr>
<tr><td>재질 밀도 (g/cm³)</td><td>SS275·S45C 7.85, STS304 7.93, A6061-T6 2.70, ABS 1.04</td></tr></tbody></table>
<p class="small">V벨트 풀리의 홈은 단순화한 사다리꼴입니다. 실제 V벨트 홈은 벨트 형식과 피치 지름에 따라 34~38°의 홈 각도를 씁니다.</p>
<h2>도면 생성기가 하는 일과 하지 않는 일</h2>
<ul><li>한다: 3각법 정면·평면·우측면도와 등각도, 은선(파선), 중심선, 외형 치수, 구멍표(관통·깊이 ↧·카운터보어 ⌴·접시 ⌵·PCD), 주기, 표제란.</li>
<li>하지 않는다: 구멍 위치 치수, 모따기·필렛·나사 지시, 단면도·상세도, 기하 공차. 이런 것은 주기에 적거나 상용 CAD에서 마무리합니다.</li></ul>
<h2>문서 다시 만들기</h2>
<pre><span class="c"># 1) (선택) 실제 API로 벤치마크 — 결과가 이 문서의 ‘라이브’ 칸을 채움</span>
python bench.py --provider anthropic
<span class="c"># 2) 메쉬 → 렌더링·회전 영상 (Node 18+, 처음 한 번 cd tools/render3d &amp;&amp; npm install)</span>
python tools/export_mesh.py --all media/build
node tools/render3d/render.js --meshes media/build --out docs/media/parts
<span class="c"># 3) 도면 (3각법, 은선, 구멍표)</span>
python tools/drawing.py --all docs/media/drawings
<span class="c"># 4) 웹 앱 화면 (앱을 띄운 뒤)</span>
streamlit run app.py --server.port 8501 &amp;
node tools/capture_ui.js --url http://localhost:8501 --out docs/media/ui
<span class="c"># 5) 이 문서와 포트폴리오, PDF</span>
python tools/build_docs.py --run-tests --pdf</pre>
""", section="부록")


def build_catalog(d: Dict[str, Any]) -> str:
    doc = Doc("CAD Agent 설명서 · 부품 카탈로그", d["rev"])
    manual_pages(doc, d)
    catalog_pages(doc, d)
    appendix_pages(doc, d)
    return doc.render(CATALOG_CSS)


# ======================================================================================
# portfolio (A4 landscape)
# ======================================================================================
PORTFOLIO_CSS = r"""
body{font-size:10pt}
.landscape h1{font-size:23pt;margin-bottom:3mm}
.landscape .lead{font-size:11.2pt}
.pcover{padding:0;background:var(--graphite);color:var(--on-dark)}
.pcover .l{position:absolute;left:22mm;top:30mm;width:104mm;z-index:2}
.pcover .l:before{content:"";display:block;width:20mm;height:2.4mm;background:var(--orange);margin-bottom:7mm}
.pcover .kicker{font-size:10pt;color:var(--on-dark-m);font-weight:600;margin-bottom:4mm}
.pcover h1{font-size:31pt;line-height:1.2;font-weight:800;letter-spacing:-.02em;margin:0 0 7mm}
.pcover .lead{font-size:11pt;color:var(--on-dark)}
.pcover .r{position:absolute;left:148.5mm;right:8mm;top:8mm;height:142mm;background:var(--paper2)}
.pcover .r img{width:100%;height:100%;object-fit:contain;transform:scale(.92);mix-blend-mode:multiply}
.pcover .cap{position:absolute;right:14mm;top:143mm;font-size:7.6pt;color:var(--ink3);text-align:right;z-index:2}
.pcover .who{position:absolute;left:22mm;bottom:13mm;font-size:10pt;line-height:1.7;color:var(--on-dark-m);z-index:2}
.pcover .who b{color:var(--on-dark)}
.pcover .who b{font-size:14pt}
.pcover .tblock{width:104mm;background:var(--graphite);color:var(--on-dark)}
.pcover .tblock td{border-color:#4a4e55}.pcover .tblock .k{color:var(--on-dark-m)}
.nums{display:grid;grid-template-columns:repeat(3,1fr);gap:5mm 7mm;margin-top:1mm}
.nums .n{font:600 24pt/1.05 var(--mono);letter-spacing:-.03em;color:var(--ink);font-variant-numeric:tabular-nums}
.nums>div:last-child .n{color:var(--orange-ink)}
.nums .t{font-size:8.4pt;color:var(--ink2);margin-top:1mm;line-height:1.45}
.nums .t .d{display:block;font-size:7.6pt;color:var(--ink3);margin-top:.5mm}
.nums .t .d.m{font:500 7.2pt var(--mono);letter-spacing:.02em}
.pgrid{display:grid;grid-template-columns:1.05fr 1fr;gap:12mm}
.strip{display:grid;grid-template-columns:1.2fr 5mm 1.05fr 5mm 1fr 5mm 1.15fr;align-items:start;gap:2mm;
margin-top:5mm;border-top:.4pt solid var(--rule);padding-top:4mm}
.strip .ar{text-align:center;color:var(--ink3);font-size:12pt;line-height:1;padding-top:24.5mm}
.strip h3{margin:0 0 1.6mm;font-size:8.4pt;height:4.4mm;white-space:nowrap}
.strip .box{height:42mm;overflow:hidden}
.strip .prompt{font-size:7pt;line-height:1.5;background:var(--paper2);padding:2.4mm 2.6mm;margin:0;color:var(--ink2)}
.strip pre{font-size:6.6pt;margin:0;padding:2.4mm 2.6mm;line-height:1.5}
.strip .rnd{height:42mm}
.strip .dwgbox{background:#fff;border:.4pt solid var(--rule);display:flex;align-items:center;justify-content:center}
.strip .dwgs{display:block;max-width:100%;max-height:100%}
.gal{display:grid;grid-template-columns:repeat(5,1fr);gap:5mm 6mm}
.gal figure{margin:0}
.gal .rnd{height:48mm}
.gal figcaption{margin-top:.8mm;font-size:7.8pt;line-height:1.45}
.gal figcaption b{color:var(--ink);font-size:8.6pt}
.dwgpage{display:grid;grid-template-columns:1fr 62mm;gap:8mm;align-items:start}
.dwgpage .main{display:block;width:100%;border:.4pt solid var(--rule)}
.dwgpage .thumb{display:block;width:100%;border:.4pt solid var(--rule);margin-bottom:1mm}
.dwgpage ul{font-size:8.4pt;padding-left:4mm}
.notes6{display:grid;grid-template-columns:repeat(3,1fr);gap:6mm 9mm}
.notes6 .rnd{height:36mm;margin-bottom:2mm}
.notes6 h3{margin:0 0 1mm;font-size:10pt}
.notes6 p{font-size:8.6pt;line-height:1.55;margin:0}
.arch{display:grid;grid-template-columns:.82fr 1.75fr;gap:9mm;margin-top:1mm}
.arch .dec h3{margin:0 0 .8mm}
.arch .dec p{font-size:8.2pt;line-height:1.5;margin:0 0 2.6mm;color:var(--ink2)}
.arch .fail{display:grid;grid-template-columns:.62fr 1fr;gap:3mm}
.arch .fail>div{display:flex;flex-direction:column}.arch .fail pre{flex:1}
.arch pre{font-size:6.5pt;line-height:1.45;margin:0;padding:2mm 2.6mm}
.arch .fail .k{font-size:7.2pt;color:var(--ink3);margin-bottom:.8mm}
.fp li{margin-bottom:.9mm}
.pap{margin-top:4mm;border-top:.4pt solid var(--rule);padding-top:3.5mm;align-items:start}
.pap figure{margin:0}.pap svg{max-height:50mm;width:auto;max-width:100%}
.eqs td:nth-child(2){white-space:nowrap}
.eqs td:last-child{color:var(--ink3);white-space:nowrap;text-align:right}
.cols3{display:grid;grid-template-columns:1.05fr 1fr 1fr;gap:9mm;font-size:9pt}
.cols3 ul.small{font-size:inherit;color:inherit}
.cols3 .note p{font-size:8.2pt;line-height:1.55}
.stack{display:flex;flex-wrap:wrap;gap:1.6mm;margin-bottom:2mm}
.stack span{font-size:8.2pt;border:.3mm solid var(--rule);padding:.4mm 1.8mm}
"""

DESIGN_NOTES = [
    ("motor_mount", "관통 구멍은 규격에서", "M3·M4 체결 구멍을 ISO 273 중급(Ø3.4·Ø4.5)으로 잡았습니다. 탭 드릴 지름(M3 → Ø2.5)과 "
     "혼동하면 판정기가 ‘구멍 지름·개수가 다름’으로 잡습니다."),
    ("gear_blank", "키홈 깊이는 KS B 1311", "Ø20 보어에 6×6 키: 보스 쪽 깊이 t₂ = 2.8 → 키홈 바닥이 축에서 12.8 mm. "
     "풀리도 같은 방식으로 4×4 키, 7.8 mm입니다."),
    ("bearing_block", "베어링 시트와 릴리프", "608 외륜 Ø22 × 7 시트 아래를 Ø16으로 뚫어, 단에는 외륜만 닿고 내륜(약 Ø12)은 "
     "자유롭게 돌게 했습니다. 실제 도면에서는 Ø22 H7과 표면 거칠기를 지정합니다."),
    ("enclosure_lid", "사출품의 균일한 두께", "바깥 R4 − 벽 3 = 안쪽 R1로 모서리까지 벽 두께를 맞추고, 보스를 벽에서 1.5 mm 띄워 "
     "두꺼운 살(싱크 마크)을 피했습니다."),
    ("hinge_leaf", "움직이는 부품의 간극", "상대 리프의 Ø6 너클이 돌 수 있게 틈 구간을 축에서 R3.5까지 잘라 반경 0.5 mm 간극을 "
     "두었습니다. 접시 구멍은 M3 접시머리용 90°, Ø6.4."),
    ("pipe_clamp", "체결부 배치", "M6 볼트(Ø6.6) 중심을 파이프 축에서 45 mm, 셸 바깥면에서 10 mm 떨어뜨려 볼트 머리와 "
     "와셔가 셸과 간섭하지 않게 했습니다."),
]


def flange_code_excerpt() -> str:
    lines = BY_KEY["flange"].script.read_text(encoding="utf-8").splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("plate_od"))
    return "\n".join(lines[start:start + 5] + ["...", "", "plate = (cq.Workplane(\"XY\")",
                                                "    .circle(plate_od / 2)", "    .extrude(plate_thk))", "..."])


def build_portfolio(d: Dict[str, Any]) -> str:
    prof, rs = d["profile"], d["ref_summary"]
    doc = Doc("CAD Agent · 설계 자동화 포트폴리오", d["rev"], landscape=True)
    bound = pow10_above(d["max_dv"])

    def ph(v: str) -> str:
        return re.sub(r"\[[^\]]+\]", lambda m: f'<span class="ph">{m.group(0)}</span>', esc(v))

    flange = BY_KEY["flange"]
    doc.add(f"""{sheet(297, 210)}
<div class="l"><div class="kicker">기계설계 × 설계 자동화 프로젝트</div>
<h1>문장으로 설계하고,<br>계산으로 확인하는<br>CAD 에이전트</h1>
<p class="lead">자연어나 손스케치를 CadQuery 코드로 바꿔 STEP·STL을 만들고, 만든 형상을 직접 실행해 검사하며,
손계산으로 검증한 기준 부품 10종과 비교해 채점합니다.</p></div>
<div class="r">{img("media/parts/flange.png", "4공 플랜지")}</div>
<div class="cap">{flange.name_ko} · {esc(short_material(flange))} · {flange.mass_g:,.0f} g · 렌더링: 저장소 코드</div>
<div class="who"><b>{ph(prof['name'])}</b><br>{ph(prof['role'])}<br>{ph(prof['school'])}<br>
{ph(prof['email'])} · {ph(prof['phone'])}<br>{esc(d['repo'].replace('https://', ''))}</div>
<table class="tblock"><tr><td colspan="3"><span class="k">문서</span><span class="big">설계 자동화 포트폴리오 — CAD Agent</span></td></tr>
<tr><td><span class="k">작성일</span>{d['date']}</td><td><span class="k">버전</span>rev {d['rev']}</td><td><span class="k">쪽수</span>{{{{PAGES}}}}</td></tr></table>
""", bare=True, cls="pcover")

    t = d["tests"]
    n_tests = f"{t['passed']}" if t and not t["failed"] else "-"
    counts = {v: sum(c["expected"] == v for c in d["cases"]) for v in ("match", "near", "differs")}
    status = live_status(d)
    lv = d["live"]
    last_tile = (f'<div><div class="n">{lv["match"]}/{lv["n"]}</div><div class="t">실제 Claude가 만든 부품의 사양 일치'
                 f'<span class="d">첫 시도 {lv["first_try"]}/{lv["n"]} · 총 ${lv["cost"]:.2f} · Opus 5.5</span></div></div>' if lv else
                 '<div><div class="n">2</div><div class="t">AI 공급자 (Claude · Grok), 같은 루프</div></div>')
    doc.add(f"""<h1>한눈에 보기</h1>
<div class="pgrid"><div>
<h2 style="margin-top:0">문제</h2><p>브래킷, 플랜지, 마운트처럼 반복되는 부품도 CAD에서는 매번 같은 치수를 다시 입력해야 합니다.
LLM에게 CAD 코드를 쓰게 하면 빠르지만, 그럴듯한 코드도 구멍 위치나 모따기 같은 세부가 틀리기 쉽고, 그걸 사람이 일일이 확인해야 합니다.</p>
<h2>접근</h2><p>모델이 결과를 주장하는 대신 <b>코드를 실제로 실행해 형상을 검사</b>하고, 실패하면 오류 근거를 돌려줘 스스로 고치게 했습니다.
‘빌드된다’와 ‘맞는 부품이다’를 구분하려고 <b>손계산으로 검증한 기준 부품</b>과 위치·축 방향에 무관한 지문으로 비교하는 판정기를 만들었습니다.</p>
<div class="note"><p><b>{'실측 결과' if lv else '정직한 현황'}.</b> {status}</p></div>
</div><div>
<div class="nums">
<div><div class="n">10</div><div class="t">기준 부품<span class="d">프롬프트·레퍼런스 코드·손계산이 서로 맞음</span></div></div>
<div><div class="n">&lt;&#8202;{bound}</div><div class="t">손계산과 CAD 체적의 최대 차이<span class="d">단위 mm³, 10종 전체</span></div></div>
<div><div class="n">{rs['match']}/{rs['n']}</div><div class="t">레퍼런스 자기 판정 일치<span class="d">판정 도구 점검</span></div></div>
<div><div class="n">{d['cases_ok']}/{len(d['cases'])}</div><div class="t">일부러 틀린 부품을 의도대로 판정<span class="d">일치 {counts['match']} · 근접 {counts['near']} · 불일치 {counts['differs']}</span></div></div>
<div><div class="n">{n_tests}</div><div class="t">자동 테스트 통과{('<span class="d m">' + t['date'] + '</span>') if t else ''}</div></div>
{last_tile}</div>
<h2>내 역할</h2><p>{ph(prof['my_part'])}</p>
</div></div>
<div class="strip">
<div><h3>① 입력: 부품 설명</h3><p class="prompt box">{esc(flange.prompt)}</p></div><div class="ar">→</div>
<div><h3>② CadQuery 스크립트 (발췌)</h3><pre class="box">{esc(flange_code_excerpt())}</pre></div><div class="ar">→</div>
<div><h3>③ 형상 (STEP)</h3>{render("flange", "플랜지", 1.15)}</div><div class="ar">→</div>
<div><h3>④ 도면 (자동 생성)</h3><div class="box dwgbox">{drawing("flange", "플랜지 도면", "dwgs", prefer="png")}</div></div></div>
<p class="small" style="margin-top:2mm">예: 4공 플랜지. 스크립트는 벤치마크 채점용으로 손으로 쓴 레퍼런스입니다. 모델이 쓴 스크립트도 같은 경로로 실행·검사·채점됩니다.</p>
""", section="개요")

    fd = d["fail_demo"]
    doc.add(f"""<h1>구조와 설계 결정</h1>
<figure style="margin:0 0 3mm"><div style="width:90%;margin:0 auto">{flow_svg()}</div><figcaption>에이전트 루프(위)와 벤치마크 채점(아래). 주황색 경로가 핵심: 실패는 근거와 함께 모델에게 돌아갑니다.</figcaption></figure>
<div class="arch"><div class="dec">
<h3>코드로 만드는 CAD</h3><p>메쉬가 아니라 CadQuery 스크립트를 생성합니다. 치수가 변수로 남아 수정·재사용이 쉽고, STEP(B-rep)으로 상용 CAD에서 이어 작업합니다.</p>
<h3>실행해서 확인</h3><p>스크립트는 별도 프로세스에서 실행됩니다. 커널 예외, 솔리드 2개, 무효 BRep은 모두 실패로 처리해 모델에게 돌려줍니다.</p>
<h3>오류별 힌트</h3><p>오류 유형마다 원인과 고치는 방법을 정리해 실패한 줄과 함께 보냅니다. 같은 실수를 반복하지 않게 합니다.</p>
<h3>공급자 독립</h3><p>Grok(OpenAI 호환)과 Claude(Messages API)를 같은 루프로 씁니다. 형식 차이는 어댑터 하나가 맡고, 가짜 API 서버로 테스트합니다.</p></div>
<div><h3 style="margin-top:0">실패하면 모델이 돌려받는 것 (실제 출력)</h3>
<div class="fail"><div><div class="k">모델이 쓴 코드 (예)</div><pre>{esc(fd['code'].strip())}</pre></div>
<div><div class="k">실행기가 돌려보내는 결과</div><pre>{esc(failure_json(fd['payload']))}</pre></div></div>
<p class="small" style="margin-top:1.6mm">모서리 반지름 16이 판 폭 30의 절반보다 커서 커널이 필렛을 만들지 못한 경우입니다. 실행기는 오류 유형, 실패한 줄, 오류별 힌트,
traceback 끝부분(여기서는 마지막 줄만 표시)을 돌려보내고, 모델은 그 줄을 고쳐 다시 실행합니다. 이 문서를 만들 때 실제 실행기로 돌린 결과입니다.</p></div></div>
""", section="구조")

    fl = next(x for x in d["parts"] if x["p"].key == "flange")
    doc.add(f"""<h1>검증 ① 손계산 = CAD</h1>
<p class="lead">기준 부품이 틀리면 채점도 틀립니다. 그래서 레퍼런스마다 CAD 커널과 독립적인 손계산을 붙였습니다.
모따기·필렛 링은 Pappus 정리로, 키홈과 귀(ear)는 원의 띠 적분으로 계산합니다. 10종 모두 부동소수점 오차 수준에서 일치합니다.</p>
<div class="pgrid"><div><h3 style="margin-top:0">10종 전체: 손계산과 CAD 커널</h3>{verification_table(d)}</div>
<div><h3 style="margin-top:0">예: 4공 플랜지의 항별 계산</h3>{terms_table(fl)}
<p class="small">허브 뿌리의 모따기는 오목한 구석을 채우므로 체적이 늘어납니다(+). 항 하나가 빠지거나 부호가 틀리면 테스트(허용 0.02 mm³)가 실패합니다.</p></div></div>
<div class="pgrid pap"><figure>{pappus_svg()}<figcaption>Pappus 제2정리: 회전체의 체적 = 단면적 × 도심이 한 바퀴 도는 길이.</figcaption></figure>
<div><h3 style="margin-top:0">곡면 세부는 식 네 개로 닫힙니다</h3><table class="eqs"><tbody>
<tr><td>바깥 모서리 모따기 c</td><td>2π (r − c/3) · ½c²</td><td>제거</td></tr>
<tr><td>구멍 입구 모따기 c</td><td>2π (r + c/3) · ½c²</td><td>제거</td></tr>
<tr><td>축 뿌리 필렛 f</td><td>2π (r + 0.2234 f) · (1 − π/4) f²</td><td>추가</td></tr>
<tr><td>키홈 · 귀 (원 조각)</td><td>∫ √(r² − t²) dt (닫힌 식)</td><td>제거·추가</td></tr></tbody></table>
<p class="small">필렛 단면의 도심은 각 벽에서 f (10 − 3π) / (12 − 3π) ≈ 0.2234 f 떨어져 있습니다. 식은 <code>parts.py</code>에 그대로 있고,
테스트가 10종 모두 CAD 커널 체적과 맞춰 봅니다.</p></div></div>
""", section="검증")

    doc.add(f"""<h1>검증 ② 빌드되는 것 ≠ 맞는 것</h1>
<p class="lead">판정기는 체적·표면적·주관성모멘트·외형, 구멍의 지름과 배치, 필렛·원통 반지름, 면 구성을 비교합니다. 모두 위치와 축 방향에
무관해서, 모델이 부품을 다른 축으로 세워 만들어도 같은 부품이면 일치로 봅니다. 아래는 레퍼런스를 일부러 바꿔 채점한 실제 결과입니다.</p>
{grader_table(d)}
<p class="small">‘근접’은 사람이 확인할 대상입니다. 예를 들어 베어링 시트 깊이 1 mm 오류는 외형과 구멍 배치가 같아 근접으로 남습니다 — 판정기의 한계를 그대로 표시합니다.</p>
<div class="pgrid" style="margin-top:4mm"><div><h2 style="margin-top:0">판정 기준</h2>{criteria_table()}</div>
<div><h2 style="margin-top:0">지문(fingerprint)에 들어가는 것</h2><ul class="fp">
<li>체적과 표면적: BRep 정밀값</li>
<li>바운딩 박스 외형: 크기순으로 정렬해 비교 (다른 축으로 세워도 같음)</li>
<li>도심에 대한 주관성모멘트: 정렬해 비교</li>
<li>구멍: 270° 이상 감싼 안쪽 원통을 축별로 묶어 {{지름: 개수}}, 배치는 각 구멍 축과 도심의 거리</li>
<li>특징 치수: 모든 원통 반지름, 필렛(토러스) 반지름, 원뿔 각</li>
<li>면 구성: 같은 곡면 위의 면을 합친 뒤 종류별 개수, 그리고 솔리드 개수</li></ul></div></div>
""", section="검증")

    gal = "".join(
        f"<figure>{render(x['p'].key, x['p'].name_ko, 1.22)}<figcaption><b>{x['p'].name_ko}</b><br>"
        f"{esc(short_material(x['p']))} · {x['p'].mass_g:,.0f} g<br>{esc(x['p'].process)}</figcaption></figure>"
        for x in d["parts"])
    doc.add(f"""<h1>기준 부품 10종</h1>
<p class="lead" style="margin-bottom:5mm">판금, 선반, 밀링, 사출 성형, 주조 부품을 고루 넣어 홈, 키홈, 카운터보어, 접시 구멍, 얇은 셸, 보스 같은 특징을 다룹니다.
각 부품의 회전 영상은 <code>docs/media/parts/*.mp4</code>에 있습니다.</p>
<div class="gal">{gal}</div>""", section="부품")

    doc.add(f"""<h1>자동 생성 3각법 도면</h1>
<div class="dwgpage"><div>{drawing('bearing_block', '608 베어링 블록 도면', 'main')}</div>
<div><p class="lead" style="font-size:10pt;margin-bottom:3mm">같은 BRep에서 은선 제거 투영으로 만든 3각법 도면입니다.</p>
<ul><li>정면·평면·우측면도 + 등각도, 숨은선은 파선</li>
<li>구멍을 찾아 구멍표로: 관통, 깊이 ↧, 카운터보어 ⌴, 접시 ⌵, PCD</li>
<li>예: 베어링 시트 <b>Ø16 THRU ⌴Ø22 ↧7</b> — 깊이는 입구 모따기를 포함해 표면부터</li>
<li>재질·척도·일반 공차(KS B ISO 2768-m)·주기·표제란</li>
<li>한계: 구멍 위치 치수, 모따기·나사 지시, 기하 공차는 없음</li></ul>
{drawing('motor_mount', 'NEMA 17 모터 마운트 도면', 'thumb', prefer='png')}
{drawing('hinge_leaf', '힌지 리프 도면', 'thumb', prefer='png')}
<p class="small">모터 마운트(사각 배치 구멍과 PCD 구분), 힌지 리프(접시 구멍)</p></div></div>
""", section="도면")

    notes = "".join(
        f"<div>{render(k, BY_KEY[k].name_ko, 1.2)}<h3>{esc(t)}</h3><p>{esc(s)}</p></div>"
        for k, t, s in DESIGN_NOTES)
    doc.add(f"""<h1>설계 판단 메모</h1>
<p class="lead">치수는 임의로 정하지 않았습니다. 체결, 끼워맞춤, 가공, 성형을 고려한 근거를 부품마다 남겼습니다.</p>
<div class="notes6">{notes}</div>""", section="설계 판단")

    doc.add(f"""<h1>결과, 한계, 배운 것</h1>
<div class="cols3"><div><h2 style="margin-top:0">벤치마크</h2>{run_summary_compact(d)}{repair_case_html(d, "note small")}
<h2>테스트와 재현성</h2><p>{tests_text(d)}. GitHub Actions가 push마다 같은 테스트를 돌립니다. 이 포트폴리오의 그림·표·수치는
<code>python tools/build_docs.py</code>가 저장소에서 다시 만듭니다.</p>
<h2>자료</h2><ul class="small"><li>저장소: {esc(d['repo'])}</li>
<li>설명서·부품 카탈로그: <code>docs/manual_catalog.pdf</code></li>
<li>회전 영상·웹 버전: <code>docs/media/parts/*.mp4</code>, <code>docs/index.html</code></li></ul></div>
<div><h2 style="margin-top:0">한계</h2><ul>
<li>공차·표면 거칠기·기하 공차(GD&amp;T)는 모델에 없습니다. 도면에는 일반 공차만 있습니다.</li>
<li>판정기의 ‘근접’은 깊이·모따기 같은 세부 오류를 사람에게 넘깁니다.</li>
<li>강도·강성 해석(FEA)은 하지 않았습니다. 질량은 체적 × 밀도입니다.</li>
<li>스케치 입력은 기능만 있고, 정량 평가는 아직 없습니다.</li>
<li>모델이 쓴 코드는 정적 검사와 프로세스 제한 안에서 돌지만 컨테이너 격리는 아닙니다.</li></ul>
<h2>다음 단계</h2><ul><li>{'모델·effort별 비교(Sonnet·Haiku, low·medium)와 반복 실행으로 편차 측정' if lv else '실제 API 벤치마크(모델·effort별) 측정과 실패 사례 분석'}</li>
<li>도면에 끼워맞춤 공차(예: Ø22 H7)와 기하 공차 표기</li>
<li>L 브래킷·모터 마운트의 하중 조건 FEA로 두께 결정 근거 보강</li></ul></div>
<div><h2 style="margin-top:0">기술 스택</h2>
<div class="stack"><span>Python 3.13</span><span>CadQuery 2.8 / OpenCASCADE 7.9</span><span>trimesh</span>
<span>Claude API (도구 사용, 프롬프트 캐시)</span><span>Grok API (OpenAI 호환)</span><span>Streamlit · Plotly</span>
<span>three.js</span><span>Playwright</span><span>pytest · GitHub Actions</span></div>
<h2>배운 것</h2><ul>
<li>형상 검증은 ‘체적이 같다’로 끝나지 않습니다. 구멍 배치·특징 치수를 함께 봐야 같은 체적의 다른 부품을 가려냅니다.</li>
<li>손계산은 CAD의 검증 수단입니다. Pappus 정리 하나로 모따기·필렛 링 체적을 닫힌 식으로 확인했습니다.</li>
<li>규격(관통 구멍, 키홈, 베어링)을 프롬프트와 판정 기준에 넣으면 사람과 모델이 같은 기준으로 일합니다.</li></ul>
<h2>작업 방식과 AI 활용</h2><p>{ph(prof['ai_note'])}</p></div></div>
""", section="결과")
    return doc.render(PORTFOLIO_CSS)


# ======================================================================================
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run-tests", action="store_true", help="run pytest and record the result")
    ap.add_argument("--pdf", action="store_true", help="print the PDFs with tools/html_to_pdf.js")
    args = ap.parse_args()

    d = collect(do_tests=args.run_tests)
    outputs = {"manual_catalog": build_catalog(d), "portfolio": build_portfolio(d)}
    try:
        from web_page import build_web  # tools/web_page.py
        outputs["index"] = build_web(d)
    except ImportError:
        pass
    for name, text in outputs.items():
        (DOCS / f"{name}.html").write_text(text, encoding="utf-8")
        print("wrote", (DOCS / f"{name}.html").relative_to(ROOT))
    if args.pdf:
        for name in ("manual_catalog", "portfolio"):
            subprocess.run(["node", str(ROOT / "tools" / "html_to_pdf.js"), str(DOCS / f"{name}.html"),
                            str(DOCS / f"{name}.pdf")], check=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
