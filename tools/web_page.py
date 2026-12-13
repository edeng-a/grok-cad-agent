"""tools/web_page.py — the web version of the portfolio: docs/index.html.

Built by tools/build_docs.py from the same data as the PDFs. Media is referenced by relative path
(media/...), so docs/ can be served as it is (for example with GitHub Pages) or published together
with its media files. Turntable posters (media/parts/<key>-poster.jpg, the first frame of each
video) are made with ffmpeg when missing.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from typing import Any, Dict, List

import build_docs as B

FONT_CSS = ("https://cdn.jsdelivr.net/npm/pretendard@1.3.9/dist/web/variable/"
            "pretendardvariable-dynamic-subset.min.css")
MONO_CSS = "https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@400;500;600&display=swap"

CSS = r"""
:root{color-scheme:light dark;--bg:light-dark(#fafaf8,#1c1e21);--ink:light-dark(#16181b,#f2f2ef);
--ink2:light-dark(#3a3e44,#c9ccd0);--ink3:light-dark(#595e65,#a3a8af);--rule:light-dark(#c8cbcf,#3a3e44);
--tint:light-dark(#f0f0ec,#26292d);--accent:light-dark(#b84300,#eb5a10);--graphite:#1c1e21;--orange:#eb5a10;
--paper2:#f0f0ec;

--sans:"Pretendard Variable",Pretendard,-apple-system,"Apple SD Gothic Neo","Noto Sans KR","Malgun Gothic",sans-serif;
--mono:"JetBrains Mono",Pretendard,Consolas,monospace}
:root[data-theme=light]{color-scheme:light}:root[data-theme=dark]{color-scheme:dark}
*{box-sizing:border-box;min-width:0}
html{scroll-padding-top:72px}
body{margin:0;background:var(--bg);color:var(--ink);font:16.5px/1.65 var(--sans);word-break:keep-all;
overflow-wrap:break-word;overflow-x:clip}
a{color:inherit;text-decoration-color:var(--accent);text-underline-offset:3px}
.w{max-width:1240px;margin:0 auto;padding:0 20px}
header{background:var(--graphite);color:#f2f2ef;border-bottom:1px solid #3a3e44}
header .w{display:flex;align-items:center;gap:18px;min-height:58px}
header b{font-weight:800;font-size:17px;flex:none}
.scroll{display:flex;gap:2px;overflow-x:auto;scrollbar-width:none}
.scroll a{flex:none;text-decoration:none;color:#a3a8af;font-size:15px;padding:9px 11px}
.scroll a:hover,.scroll a:focus-visible{color:#f2f2ef;box-shadow:inset 0 -3px 0 var(--orange)}
@media(min-width:900px){header{position:sticky;top:0;z-index:5}}
section{padding:72px 0}
section.t{background:var(--tint)}
h1{font-size:clamp(33px,5vw,52px);line-height:1.2;letter-spacing:-.02em;margin:0 0 22px;font-weight:800}
h2{font-size:clamp(26px,3.2vw,36px);line-height:1.25;letter-spacing:-.01em;margin:0 0 14px;font-weight:700}
h3{font-size:18.5px;line-height:1.35;margin:0 0 6px;letter-spacing:-.01em}
p{margin:0 0 14px}
.lead{font-size:18.5px;color:var(--ink2);max-width:64ch}
.small{font-size:14px;color:var(--ink3);line-height:1.55}
code,pre{font-family:var(--mono)}
code{font-size:.86em;background:var(--tint);padding:1px 5px;overflow-wrap:anywhere}
section.t code{background:var(--bg)}
pre{font-size:13px;line-height:1.55;background:var(--tint);color:var(--ink);padding:14px 16px;margin:0;
overflow-x:auto;white-space:pre-wrap;overflow-wrap:anywhere;word-break:normal}
section.t pre{background:var(--bg)}
pre .c{color:var(--ink3)}pre.mini{font-size:12.5px;padding:10px 12px;margin:8px 0 10px}
p,li,figcaption,td,.lead,.small,.figs span{text-wrap:pretty}h1,h2,h3{text-wrap:balance}
.paper{background:#fff;color:#14181d;box-shadow:0 0 0 1px var(--rule);overflow:hidden}
.paper svg{display:block;width:100%;height:auto;color:#14181d}
.paper svg *{font-family:var(--sans)}
.paper img,.paper video{display:block;width:100%;height:auto}
.heroband{background:var(--graphite);color:#f2f2ef}
.heroband h1:before{content:"";display:block;width:64px;height:8px;background:var(--orange);margin-bottom:28px}
.heroband .lead{color:#c9ccd0}.heroband .who{color:#a3a8af}
.heroband .paper{box-shadow:none}
.hero .paper,.gal .paper,.steps .rp{background:var(--paper2)}
.hero .paper video,.gal .paper video,.steps .rp img{mix-blend-mode:multiply}
.heroband .btn{background:transparent;color:#f2f2ef;border-color:#5b6068}
.heroband .btn.main{background:#f2f2ef;color:#16181b;border-color:#f2f2ef}
.hero{display:grid;grid-template-columns:minmax(0,.95fr) minmax(0,1.15fr);gap:44px;align-items:center;padding:56px 20px 64px}
.hero .paper{aspect-ratio:16/9}
.hero video,.hero .paper img{width:100%;height:100%;object-fit:cover}
.links{display:flex;flex-wrap:wrap;gap:10px;margin-top:22px}
.btn{display:inline-flex;align-items:center;min-height:44px;padding:0 18px;font-weight:600;
text-decoration:none;border:1px solid var(--rule);color:var(--ink);background:var(--bg)}
.btn.main{background:var(--ink);color:var(--bg);border-color:var(--ink)}
.btn:focus-visible,button:focus-visible,figure[tabindex]:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
.heroband .btn:focus-visible{outline-color:#fff}
.who{margin-top:22px;font-size:15px;color:var(--ink2)}
.figs{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,160px),1fr));gap:26px 28px;padding:44px 20px}
.figs b{display:block;font:600 clamp(34px,4vw,48px)/1 var(--mono);letter-spacing:-.03em;
font-variant-numeric:tabular-nums}
.figs .key b{color:var(--accent)}
.figs span{display:block;margin-top:10px;font-size:14.5px;color:var(--ink2);line-height:1.5}
.figs i{display:block;font-style:normal;font-size:13px;color:var(--ink3);margin-top:3px}
.figs i.m{font:500 12.5px var(--mono)}
.cols{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,400px),1fr));gap:34px 44px;align-items:start}
.steps{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,230px),1fr));gap:18px;margin-top:30px}
.steps h3{font-size:15.5px;color:var(--ink2);margin-bottom:8px}
.steps .card{background:var(--bg);padding:14px;box-shadow:0 0 0 1px var(--rule);height:100%}
.steps pre{font-size:12px;padding:10px 12px}
.steps .paper{box-shadow:none}
.prompt{font-size:14px;line-height:1.55;color:var(--ink2);margin:0}
.dec{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,250px),1fr));gap:22px 30px;margin:34px 0 40px}
.dec p{color:var(--ink2);font-size:15.5px;margin:0}
.fail{display:grid;grid-template-columns:minmax(0,.8fr) minmax(0,1.2fr);gap:14px}
.k{font-size:14px;color:var(--ink3);margin:0 0 6px;display:flex;justify-content:space-between;align-items:center}
button.copy{font:600 13px var(--sans);color:var(--ink2);background:var(--bg);border:1px solid var(--rule);
min-height:32px;padding:0 10px;cursor:pointer}
table{border-collapse:collapse;width:100%;font-size:15px;line-height:1.5}
th{font-weight:700;color:var(--ink);text-align:left;background:var(--tint);border-bottom:1px solid var(--rule);padding:8px 10px;
font-size:13.5px;white-space:nowrap}
td{border-bottom:1px solid var(--rule);padding:9px 10px;vertical-align:top}
td.num,th.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
td.k{display:table-cell;color:var(--ink3);white-space:nowrap}
tr.total td{background:var(--tint);border-bottom:none;font-weight:700}
tr.sub td{border-bottom:none;color:var(--ink3);padding-top:3px;padding-bottom:3px}
.nw{white-space:nowrap}
.tbl{overflow-x:auto}
.chip{display:inline-block;font-size:12.5px;font-weight:700;line-height:1.6;padding:0 7px;border:1px solid var(--ink);border-radius:2px;white-space:nowrap}
.chip.match{background:var(--ink);color:var(--bg)}
.chip.differs{border-color:var(--accent);color:var(--accent)}.chip.wait{border-color:var(--rule);color:var(--ink3)}
.pairs{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,420px),1fr));gap:24px 44px;margin:16px 0 8px}
.pairs .two{display:grid;grid-template-columns:1fr 1fr;gap:12px}.pairs figure{margin:0}
.pairs .paper{aspect-ratio:4/3;background:var(--paper2);box-shadow:none}
.pairs .paper img{width:100%;height:100%;object-fit:contain;mix-blend-mode:multiply}
.pairs figcaption{font-size:14px;color:var(--ink3);margin-top:8px}.pairs figcaption b{color:var(--ink)}
.pairs .vd{margin:14px 0 0;padding-top:12px;border-top:1px solid var(--rule);font-weight:700}
.keyband{background:var(--orange);color:#16181b}.keyband .w{padding:56px 20px 60px}
.keyband b{display:block;font:600 clamp(88px,13vw,180px)/1 var(--mono);letter-spacing:-.03em}
.keyband p{font-size:clamp(22px,2.4vw,30px);font-weight:700;line-height:1.35;margin:18px 0 0;max-width:30ch}
.keyband .small{color:#16181b;font-weight:500;font-size:15px;max-width:none;margin-top:14px}
.gal{display:grid;grid-template-columns:repeat(auto-fill,minmax(min(100%,215px),1fr));gap:26px 22px;margin-top:30px}
.gal figure{margin:0;cursor:pointer}
.gal .paper{aspect-ratio:16/9}
.gal video{width:100%;height:100%;object-fit:cover}
.gal figcaption{margin-top:10px;font-size:14px;color:var(--ink3);line-height:1.5}
.gal figcaption b{display:block;color:var(--ink);font-size:16px}
.tabs{display:flex;gap:6px;overflow-x:auto;padding:2px 2px 12px;scrollbar-width:thin}
.tabs button{flex:none;font:500 15px var(--sans);color:var(--ink2);background:var(--bg);border:1px solid var(--rule);
min-height:44px;padding:0 16px;cursor:pointer}
.tabs button[aria-pressed=true]{background:var(--ink);color:var(--bg);border-color:var(--ink)}
.dwg{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,300px);gap:30px;align-items:start}
.dwg ul{padding-left:20px;margin:0}
.dwg li{margin-bottom:8px;color:var(--ink2)}
.notes{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,330px),1fr));gap:34px 34px;margin-top:30px}
.notes .paper{aspect-ratio:4/3;margin-bottom:14px;background:var(--paper2)}
.notes .paper img{width:100%;height:100%;object-fit:contain;transform:scale(1.18);mix-blend-mode:multiply}
.notes p{color:var(--ink2);font-size:15.5px;margin:0}
.cols.c3{grid-template-columns:repeat(auto-fit,minmax(min(100%,320px),1fr))}
.c3 .tbl{margin-bottom:14px}.c3 .tbl td{font-size:14px}
.stack{display:flex;flex-wrap:wrap;gap:8px}
.stack span{font-size:14px;border:1px solid var(--rule);padding:3px 10px;background:var(--bg)}
ul.plain{padding-left:20px;margin:0}
ul.plain li{margin-bottom:8px}
footer{padding:34px 0 46px;font-size:14px;color:var(--ink3)}
@media(max-width:760px){.hero,.dwg,.fail{grid-template-columns:minmax(0,1fr)}.hero{gap:28px;padding-top:36px}
section{padding:52px 0}}
@media(max-width:600px){table{font-size:13.5px}.st thead{display:none}.st tr{display:grid;padding-block:10px;
border-bottom:1px solid var(--rule)}.st td{display:flow-root;border:0;padding:3px 0;padding-inline-start:6.5em;text-align:start}
.st td::before{content:attr(data-l);float:inline-start;width:6em;margin-inline-start:-6.5em;color:var(--ink3);
white-space:normal}.st td:empty{display:none}}
@media(min-width:900px){.tabs{display:grid;grid-template-columns:repeat(5,1fr);overflow:visible}.tabs button{padding:0 10px}}
.flow{overflow-x:auto}.flow svg{min-width:720px}.pap svg{min-width:500px}
@media(prefers-reduced-motion:reduce){*{scroll-behavior:auto}}
"""

JS = r"""{
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
const hero = document.getElementById('hero-v');
if (hero && !reduce) { hero.muted = true; hero.play().catch(() => {}); }
for (const f of document.querySelectorAll('.gal figure')) {
  const v = f.querySelector('video');
  const on = () => { if (!reduce) v.play().catch(() => {}); };
  const off = () => v.pause();
  f.addEventListener('pointerenter', on);
  f.addEventListener('pointerleave', off);
  f.addEventListener('focusin', on);
  f.addEventListener('focusout', off);
  f.addEventListener('click', () => { if (v.paused) v.play().catch(() => {}); else v.pause(); });
  f.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); f.click(); } });
}
const tabs = [...document.querySelectorAll('#dwg-tabs button')];
const img = document.getElementById('dwg-img');
const cap = document.getElementById('dwg-cap');
const pick = b => {
  for (const t of tabs) t.setAttribute('aria-pressed', String(t === b));
  img.src = b.dataset.src; img.alt = b.dataset.alt; cap.textContent = b.dataset.cap;
};
tabs.forEach((b, i) => {
  b.addEventListener('click', () => pick(b));
  b.addEventListener('keydown', e => {
    const k = e.key === 'ArrowRight' ? 1 : e.key === 'ArrowLeft' ? -1 : 0;
    if (!k) return;
    e.preventDefault();
    const n = tabs[(i + k + tabs.length) % tabs.length];
    n.focus(); pick(n);
  });
});
for (const b of document.querySelectorAll('button.copy')) {
  b.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(document.getElementById(b.dataset.for).textContent); b.textContent = '복사됨'; }
    catch { b.textContent = '복사 안 됨'; }
    setTimeout(() => { b.textContent = '복사'; }, 1600);
  });
}
const labels = () => {
  for (const c of document.querySelectorAll('table.st td:not([data-l])')) {
    let i = 0, p = c;
    while ((p = p.previousElementSibling)) i += p.colSpan;
    c.dataset.l = c.closest('table').rows[0].cells[i]?.textContent || '';
  }
};
labels();
}"""


def ensure_posters() -> None:
    """media/parts/<key>-poster.jpg: the first frame of each turntable, so poster and video match."""
    if not shutil.which("ffmpeg"):
        return
    for part in B.PARTS:
        video = B.DOCS / "media" / "parts" / f"{part.key}.mp4"
        poster = video.with_name(f"{part.key}-poster.jpg")
        if video.exists() and (not poster.exists() or poster.stat().st_mtime < video.stat().st_mtime):
            subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-i", str(video), "-frames:v", "1",
                            "-q:v", "3", str(poster)], check=True)


def poster(key: str) -> str:
    rel = f"media/parts/{key}-poster.jpg"
    return rel if B.media(rel) else f"media/parts/{key}.png"


def filled(v: str) -> bool:
    return bool(v) and "[" not in v


def build_web(d: Dict[str, Any]) -> str:
    ensure_posters()
    esc, prof, rs = B.esc, d["profile"], d["ref_summary"]
    bound = B.pow10_above(d["max_dv"])
    t = d["tests"]
    flange = B.BY_KEY["flange"]
    fd = d["fail_demo"]
    repo = d["repo"]

    who = ""
    if filled(prof["name"]):
        bits = [esc(v) for k in ("role", "school", "email", "phone") if filled(v := prof[k])]
        who = f'<p class="who"><b>{esc(prof["name"])}</b><br>{" · ".join(bits)}</p>'
    my_part = (f"<h3>내 역할</h3><p>{esc(prof['my_part'])}</p>" if filled(prof["my_part"]) else "")
    ai_note = prof["ai_note"] if filled(prof["ai_note"]) else "개발에는 AI 코딩 도구를 활용했습니다."

    counts = {v: sum(c["expected"] == v for c in d["cases"]) for v in ("match", "near", "differs")}
    figs = [
        (str(len(d["parts"])), "기준 부품", "프롬프트·레퍼런스 코드·손계산이 서로 맞음", ""),
        (f"&lt;&#8202;{bound}", "손계산과 CAD 체적의 최대 차이", "단위 mm³, 10종 전체", ""),
        (f"{rs['match']}/{rs['n']}", "레퍼런스 자기 판정 일치", "판정 도구 점검", ""),
        (f"{d['cases_ok']}/{len(d['cases'])}", "일부러 틀린 부품을 의도대로 판정",
         f"일치 {counts['match']} · 근접 {counts['near']} · 불일치 {counts['differs']}", ""),
    ] + [
        (str(t["passed"]) if t and not t["failed"] else "-", "자동 테스트 통과",
         t["date"] if t else "", "m"),
    ]
    figs_html = "".join(
        f'<div class="{c if c == "key" else ""}"><b>{n}</b><span>{esc(s)}'
        f'{f"<i class={chr(34)}{c}{chr(34)}>{esc(x)}</i>" if x else ""}</span></div>'
        for n, s, x, c in figs)

    lv = d["live"]
    keyband = (f'<div class="keyband"><div class="w"><b>{lv["match"]}/{lv["n"]}</b><p>글로만 설명한 기준 부품 {lv["n"]}종 — '
               f'AI가 만든 형상이 모두 사양과 일치했습니다</p><p class="small">{esc(lv["label"])} · {lv["date"]} · 1회 실행 · '
               f'첫 시도 성공 {lv["first_try"]}/{lv["n"]} · 총 ${lv["cost"]:.2f}</p></div></div>') if lv else ""
    status = B.live_status(d)

    gallery = "".join(
        f'<figure tabindex="0" aria-label="{esc(x["p"].name_ko)} 회전 영상, 누르면 재생">'
        f'<div class="paper"><video muted loop playsinline preload="none" poster="{poster(x["p"].key)}">'
        f'<source src="media/parts/{x["p"].key}.mp4" type="video/mp4"></video></div>'
        f'<figcaption><b>{esc(x["p"].name_ko)}</b>{esc(B.short_material(x["p"]))} · {x["p"].mass_g:,.0f} g · '
        f'{esc(B.extents_text(x["fp"]))}<br>{esc(x["p"].process)}</figcaption></figure>'
        for x in d["parts"])

    def dwg_cap(x: Dict[str, Any]) -> str:
        return (f"{x['p'].name_ko} · {B.short_material(x['p'])} · 외형 {B.extents_text(x['fp'])} · "
                f"구멍 {B.holes_text(x['fp'])}")

    first = next(x for x in d["parts"] if x["p"].key == "bearing_block")
    tabs = "".join(
        f'<button type="button" aria-pressed="{str(x is first).lower()}" '
        f'data-src="media/drawings/{x["p"].key}.png" data-alt="{esc(x["p"].name_ko)} 3각법 도면" '
        f'data-cap="{esc(dwg_cap(x))}">{esc(x["p"].name_ko)}</button>' for x in d["parts"])

    notes = "".join(
        f'<div><div class="paper"><img src="media/parts/{k}.png" alt="{esc(B.BY_KEY[k].name_ko)}" loading="lazy"></div>'
        f'<h3>{esc(title)}</h3><p>{esc(body)}</p></div>' for k, title, body in B.DESIGN_NOTES)

    grader = B.grader_table(d).replace("<table>", '<table class="st">', 1)
    fl = next(x for x in d["parts"] if x["p"].key == "flange")

    search = ("문장이나 손스케치로 부품을 설명하면 AI 모델이 CadQuery 코드를 써서 STEP을 만들고, 손계산으로 검증한 "
              "기준 부품 10종과 비교해 채점하는 CAD 에이전트의 프로젝트 소개 페이지. 부품 회전 영상, 자동 생성한 "
              "3각법 도면, 검증 표, 실패 피드백 예시를 보여 준다. 흰 도면지 바탕에 주황 강조색. 설계 자동화 포트폴리오.")

    return f"""<!DOCTYPE html>
<html lang="ko"><head><meta charset="utf-8">
<title>CAD Agent 포트폴리오</title>
<meta name="claude:search" content="{esc(search)}">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="{FONT_CSS}">
<link rel="stylesheet" href="{MONO_CSS}">
<style>{CSS}</style></head>
<body>
<header><div class="w"><b>CAD Agent</b><nav class="scroll" aria-label="섹션">
<a href="#how">구조</a><a href="#check">검증</a><a href="#parts">부품 10종</a><a href="#drawings">도면</a>
<a href="#app">웹 앱</a><a href="#notes">설계 메모</a><a href="#result">결과와 한계</a></nav></div></header>

<main>
<div class="heroband"><div class="w hero"><div>
<h1>문장으로 설계하고, 계산으로 확인하는 CAD 에이전트</h1>
<p class="lead">자연어나 손스케치를 CadQuery 코드로 바꿔 STEP·STL을 만들고, 만든 형상을 직접 실행해 검사하며,
손계산으로 검증한 기준 부품 10종과 비교해 채점합니다. 모델이 ‘만들었다’고 주장하는 대신, 실행 결과가 판단합니다.</p>
<div class="links"><a class="btn main" href="#check">검증 방법 보기</a><a class="btn" href="{esc(repo)}">GitHub 저장소</a></div>
{who}</div>
<div class="paper"><video id="hero-v" muted loop playsinline preload="auto" poster="{poster('flange')}"
aria-label="4공 플랜지 회전 영상"><source src="media/parts/flange.mp4" type="video/mp4"></video></div></div></div>

{keyband}<div class="t" style="background:var(--tint)"><div class="w figs">{figs_html}</div></div>

<section id="how"><div class="w">
<h2>실패를 근거로 스스로 고치는 루프</h2>
<p class="lead">모델이 쓴 코드는 이 컴퓨터의 별도 프로세스에서 실행되고, 커널 예외·솔리드 2개·무효 BRep은 모두 실패로 처리되어
오류 유형, 실패한 줄, 오류별 힌트와 함께 모델에게 돌아갑니다. {esc(status)}</p>
<figure style="margin:30px 0 0"><div class="paper flow" style="padding:18px 14px">{B.flow_svg()}</div>
<figcaption class="small" style="margin-top:10px">위: 에이전트 루프. 아래: 벤치마크 채점 — 결과 STEP을 손계산으로 검증한 레퍼런스와 지문으로 비교합니다.</figcaption></figure>
<div class="dec">
<div><h3>코드로 만드는 CAD</h3><p>메쉬가 아니라 CadQuery 스크립트를 생성합니다. 치수가 변수로 남아 수정·재사용이 쉽고, STEP(B-rep)으로 상용 CAD에서 이어 작업합니다.</p></div>
<div><h3>실행해서 확인</h3><p>AST 정적 검사(허용 import는 cadquery·math·numpy) 뒤 시간·메모리 제한을 건 하위 프로세스에서 실행하고, trimesh로 메쉬 수밀성까지 확인합니다.</p></div>
<div><h3>오류별 힌트</h3><p>오류 유형마다 원인과 고치는 방법을 정리해 실패한 줄과 함께 보냅니다. 같은 실수를 반복하지 않게 합니다.</p></div>
<div><h3>공급자 독립</h3><p>Claude(Messages API)와 Grok(OpenAI 호환)을 같은 루프로 씁니다. 형식 차이는 어댑터 하나가 맡고, 가짜 API 서버로 테스트합니다.</p></div></div>
<h3>실패하면 모델이 돌려받는 것 (실제 출력)</h3>
<p class="small">모서리 반지름 16이 판 폭 30의 절반보다 커서 커널이 필렛을 만들지 못한 경우입니다. 이 페이지를 만들 때 실제 실행기로 돌린 결과이고, traceback은 마지막 줄만 보입니다.</p>
<div class="fail">
<div><div class="k"><span>모델이 쓴 코드 (예)</span><button class="copy" type="button" data-for="code-fail">복사</button></div><pre id="code-fail">{esc(fd['code'].strip())}</pre></div>
<div><div class="k"><span>실행기가 돌려보내는 결과</span></div><pre>{esc(B.failure_json(fd['payload']))}</pre></div></div>
<div class="steps">
<div class="card"><h3>입력: 부품 설명</h3><p class="prompt">{esc(flange.prompt)}</p></div>
<div class="card"><h3>CadQuery 스크립트 (발췌)</h3><pre>{esc(B.flange_code_excerpt())}</pre></div>
<div class="card"><h3>형상 (STEP)</h3><div class="paper rp"><img src="media/parts/flange.png" alt="4공 플랜지 렌더링" loading="lazy"></div></div>
<div class="card"><h3>도면 (자동 생성)</h3><div class="paper"><img src="media/drawings/flange.png" alt="4공 플랜지 도면" loading="lazy"></div></div></div>
<p class="small" style="margin-top:12px">예: 4공 플랜지. 스크립트는 채점용으로 손으로 쓴 레퍼런스이고, 모델이 쓴 스크립트도 같은 경로로 실행·검사·채점됩니다.</p>
</div></section>

<section id="check" class="t"><div class="w">
<h2>빌드되는 것과 맞는 것은 다르다</h2>
<p class="lead">기준 부품이 틀리면 채점도 틀립니다. 그래서 레퍼런스마다 CAD 커널과 독립적인 손계산을 붙였고, 10종 모두
CAD 커널(BRep) 체적과 {bound} mm³ 미만으로, 즉 부동소수점 오차 수준에서 일치합니다.</p>
<div class="cols" style="margin-top:26px"><div class="tbl">{B.verification_table(d)}</div>
<div><figure style="margin:0"><div class="paper flow pap" style="padding:10px">{B.pappus_svg()}</div>
<figcaption class="small" style="margin-top:10px">Pappus 제2정리: 회전체의 체적 = 단면적 × 도심이 한 바퀴 도는 길이. 모따기·필렛 링 하나가 식 한 줄입니다.</figcaption></figure>
<h3 style="margin-top:22px">예: 4공 플랜지의 항별 계산</h3><div class="tbl">{B.terms_table(fl)}</div></div></div>
<h3 style="margin-top:46px">같아 보여도 틀리면 불일치, 달라 보여도 같으면 일치</h3>
<div class="pairs">
<div><div class="two"><figure><div class="paper"><img src="media/pairs/l_bracket_ref.png" alt="기준 L 브래킷" loading="lazy"></div>
<figcaption><b>기준</b> L 브래킷</figcaption></figure>
<figure><div class="paper"><img src="media/pairs/l_bracket_moved.png" alt="돌리고 옮긴 L 브래킷" loading="lazy"></div>
<figcaption><b>시험</b> 다른 위치·방향으로 모델링</figcaption></figure></div>
<p class="vd"><span class="chip match">일치</span> 위치·축 방향과 무관한 지문이 같음</p></div>
<div><div class="two"><figure><div class="paper"><img src="media/pairs/flange_ref.png" alt="기준 4공 플랜지" loading="lazy"></div>
<figcaption><b>기준</b> 볼트 구멍 PCD 90</figcaption></figure>
<figure><div class="paper"><img src="media/pairs/flange_pcd92.png" alt="볼트 구멍 PCD 92 플랜지" loading="lazy"></div>
<figcaption><b>시험</b> PCD 92 (2 mm 차이)</figcaption></figure></div>
<p class="vd"><span class="chip differs">불일치</span> 구멍 위치가 다름 — 눈으로는 구분하기 어려운 차이</p></div></div>
<h3 style="margin-top:40px">일부러 틀린 부품으로 판정기 점검</h3>
<p>레퍼런스 스크립트의 한 줄을 바꿔 ‘모델이 낼 법한 실수’를 만들고 채점한 실제 결과입니다. 비교는 체적·표면적·주관성모멘트·외형,
구멍의 지름과 배치, 필렛·원통 반지름, 면 구성으로 하며, 모두 위치와 축 방향에 무관합니다.</p>
<div class="tbl">{grader}</div>
<div class="cols" style="margin-top:28px"><div><h3>판정 기준</h3><div class="tbl">{B.criteria_table().replace("<table>", '<table class="st">', 1)}</div></div>
<div><h3>‘근접’의 뜻</h3><p>외형과 구멍 배치는 같은데 세부가 다른 경우입니다. 예를 들어 베어링 시트 깊이 1 mm 오류는 근접으로 남아 사람이
확인해야 합니다. 판정기의 한계를 숨기지 않고 그대로 표시합니다.</p></div></div>
</div></section>

<section id="parts"><div class="w">
<h2>기준 부품 10종</h2>
<p class="lead">판금, 선반, 밀링, 사출 성형, 주조 부품을 고루 넣어 홈, 키홈, 카운터보어, 접시 구멍, 얇은 셸, 보스 같은 특징을 다룹니다.
부품에 마우스를 올리거나 누르면 회전합니다.</p>
<div class="gal">{gallery}</div>
</div></section>

<section id="drawings" class="t"><div class="w">
<h2>같은 BRep에서 뽑은 3각법 도면</h2>
<p class="lead">은선 제거 투영으로 정면·평면·우측면도와 등각도를 그리고, 구멍을 찾아 구멍표로 정리합니다.</p>
<div class="tabs" id="dwg-tabs" aria-label="도면 고르기">{tabs}</div>
<div class="dwg"><figure style="margin:0"><div class="paper"><img id="dwg-img" src="media/drawings/{first['p'].key}.png"
alt="{esc(first['p'].name_ko)} 3각법 도면"></div><figcaption id="dwg-cap" class="small" style="margin-top:10px">{esc(dwg_cap(first))}</figcaption></figure>
<ul><li>숨은선은 파선, 중심선과 외형 치수</li><li>구멍표: 관통, 깊이 ↧, 카운터보어 ⌴, 접시 ⌵, PCD</li>
<li>예: 베어링 시트 <b>Ø16 THRU ⌴Ø22 ↧7</b>, 깊이는 입구 모따기를 포함해 표면부터</li>
<li>재질·척도·일반 공차(KS B ISO 2768-m)·주기·표제란</li>
<li>한계: 구멍 위치 치수, 모따기·나사 지시, 기하 공차는 아직 없음</li></ul></div>
</div></section>

<section id="app"><div class="w">
<h2>웹 앱</h2>
<div class="cols"><div><p class="lead">Streamlit 앱에서 부품 설명이나 스케치를 넣고 생성하면, 시도마다 상태와 실행 로그가 갱신되고
3D 뷰어와 형상 검사 표, STL·STEP·스크립트 내려받기가 나옵니다.</p>
<p class="small">녹화는 API 키 없이 동작하는 데모 모드입니다. 예제 스크립트를 실제 CadQuery 실행기로 재생하므로 토큰을 쓰지 않습니다.</p></div>
<div class="paper"><video controls muted playsinline preload="none" poster="media/ui/demo-03-result.png"
aria-label="웹 앱 데모 화면 녹화"><source src="media/ui/demo-walkthrough.mp4" type="video/mp4"></video></div></div>
</div></section>

<section id="notes" class="t"><div class="w">
<h2>치수에는 근거가 있다</h2>
<p class="lead">체결, 끼워맞춤, 가공, 성형을 고려한 근거를 부품마다 남겼습니다.</p>
<div class="notes">{notes}</div>
</div></section>

<section id="result"><div class="w">
<h2>결과와 한계</h2>
<div class="cols c3" style="margin-top:20px">
<div><h3>벤치마크</h3><div class="tbl">{B.run_summary_compact(d)}</div>{B.repair_case_html(d, "small")}
<h3 style="margin-top:26px">테스트와 재현성</h3><p>{esc(B.tests_text(d))}. GitHub Actions가 push마다 같은 테스트를 돌리고,
이 페이지와 PDF의 그림·표·수치는 <code>python tools/build_docs.py</code>가 저장소에서 다시 만듭니다.</p>
{my_part}</div>
<div><h3>한계</h3><ul class="plain">
<li>공차·표면 거칠기·기하 공차(GD&amp;T)는 모델에 없습니다. 도면에는 일반 공차만 있습니다.</li>
<li>판정기의 ‘근접’은 깊이·모따기 같은 세부 오류를 사람에게 넘깁니다.</li>
<li>강도·강성 해석(FEA)은 하지 않았습니다. 질량은 체적 × 밀도입니다.</li>
<li>스케치 입력은 기능만 있고, 정량 평가는 아직 없습니다.</li>
<li>모델이 쓴 코드는 정적 검사와 프로세스 제한 안에서 돌지만 컨테이너 격리는 아닙니다.</li></ul>
<h3 style="margin-top:26px">다음 단계</h3><ul class="plain">
<li>{'모델·effort별 비교(Sonnet·Haiku, low·medium)와 반복 실행으로 편차 측정' if d["live"] else '실제 API 벤치마크(모델·effort별) 측정과 실패 사례 분석'}</li>
<li>도면에 끼워맞춤 공차(예: Ø22 H7)와 기하 공차 표기</li>
<li>L 브래킷·모터 마운트의 하중 조건 FEA로 두께 결정 근거 보강</li></ul></div>
<div><h3>기술 스택</h3><div class="stack"><span>Python 3.13</span><span>CadQuery 2.8 / OpenCASCADE 7.9</span><span>trimesh</span>
<span>Claude API</span><span>Grok API</span><span>Streamlit · Plotly</span><span>three.js</span><span>Playwright</span>
<span>pytest · GitHub Actions</span></div>
<h3 style="margin-top:26px">배운 것</h3><ul class="plain">
<li>형상 검증은 ‘체적이 같다’로 끝나지 않습니다. 구멍 배치와 특징 치수를 함께 봐야 같은 체적의 다른 부품을 가려냅니다.</li>
<li>손계산은 CAD의 검증 수단입니다. Pappus 정리로 모따기·필렛 링 체적을 닫힌 식으로 확인했습니다.</li>
<li>규격(관통 구멍, 키홈, 베어링)을 프롬프트와 판정 기준에 넣으면 사람과 모델이 같은 기준으로 일합니다.</li></ul>
<h3 style="margin-top:26px">작업 방식</h3><p>{esc(ai_note)}</p>
<p class="small">설명서·부품 카탈로그(PDF)와 인쇄용 포트폴리오(PDF)는 <a href="{esc(repo)}">저장소</a>의 docs 폴더에 있습니다.</p></div>
</div></div></section>
</main>
<footer><div class="w">rev {esc(d['rev'])} · {esc(d['date'])} · 이 페이지의 수치와 그림은 저장소 코드가 만든 것입니다.</div></footer>
<script>{JS}</script>
</body></html>
"""
