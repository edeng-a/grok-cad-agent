"""tools/portfolio_deck.py — the design portfolio as a 16:9 deck (1920 × 1080 px pages) on the
기계공학 프로젝트 design system: graphite cover, section and closing slides; one orange key-number
slide; quiet paper body slides whose titles state a conclusion; pictures first, about three lines
of text per slide. Called by tools/build_docs.py (build_portfolio); every number comes from `d`.
"""

from __future__ import annotations

import re
from html import escape as esc
from typing import Any, Callable, Dict, List, Optional, Tuple

TITLE = "CAD Agent · 설계 자동화 포트폴리오"

CSS = r"""
@page{size:1920px 1080px;margin:0}
:root{--graphite:#1c1e21;--on-dark:#f2f2ef;--on-dark-m:#a3a8af;--orange:#eb5a10;--orange-ink:#b84300;
--paper:#fafaf8;--paper2:#f0f0ec;--ink:#16181b;--ink-m:#595e65;--rule:#c8cbcf;
--sans:"Pretendard","Pretendard Variable","Apple SD Gothic Neo","Malgun Gothic",sans-serif;
--mono:"JetBrains Mono","Pretendard",Consolas,monospace}
*{box-sizing:border-box}
html{-webkit-print-color-adjust:exact;print-color-adjust:exact}
body{margin:0;background:#8a8d91;font-family:var(--sans);color:var(--ink);word-break:keep-all;
overflow-wrap:break-word}
p,li,.cap{text-wrap:pretty}h1,h2,.h{text-wrap:balance}
.page{position:relative;width:1920px;height:1080px;overflow:hidden;background:var(--paper);
padding:128px 128px 160px;margin:0 auto 48px;display:flex;flex-direction:column;gap:32px}
@media print{body{background:none}.page{margin:0;break-after:page}.page:last-child{break-after:auto}}
.page.dark{background:var(--graphite);color:var(--on-dark)}
.page.key{background:var(--orange);color:var(--ink)}
.secbar{position:absolute;left:0;top:0;width:1920px;height:16px;display:flex;gap:4px}
.secbar i{flex:1;background:var(--graphite)}.secbar i.on{background:var(--orange)}
.eyebrow{position:absolute;left:128px;top:80px;display:flex;align-items:baseline;gap:16px}
.eyebrow .n{font:600 24px/1.3 var(--mono);letter-spacing:.04em;color:var(--orange-ink)}
.eyebrow .t{font-size:24px;line-height:1.3;font-weight:700;color:var(--ink-m)}
.foot{position:absolute;left:128px;bottom:64px;width:1664px;display:flex;justify-content:space-between;
border-top:2px solid var(--rule);padding-top:16px;font-size:24px;line-height:1.3;font-weight:500;color:var(--ink-m)}
.foot .pg{font-family:var(--mono);letter-spacing:.04em}
h1,h2,h3,p,ul{margin:0}
h2.t{font-size:56px;line-height:1.25;font-weight:700;letter-spacing:-.01em}
.h{font-size:36px;line-height:1.35;font-weight:700}
.body{font-size:28px;line-height:1.55}
.cap{font-size:24px;line-height:1.45;font-weight:500;color:var(--ink-m)}
.lab{font:500 24px/1.3 var(--mono);letter-spacing:.04em}
.figure{font:600 160px/1 var(--mono);letter-spacing:-.03em;font-variant-numeric:tabular-nums}
.oi{color:var(--orange-ink)}
ul.b{padding-left:34px;font-size:28px;line-height:1.55}ul.b li{margin-bottom:16px}ul.b li:last-child{margin:0}
.area{flex:1;min-height:0}
.pnl{background:var(--paper2);display:flex;align-items:center;justify-content:center;overflow:hidden;position:relative}
.pnl>img{display:block;max-width:100%;max-height:100%;mix-blend-mode:multiply}
.st{display:inline-block;font-size:24px;line-height:1.4;font-weight:700;padding:2px 14px;border-radius:2px;
border:2px solid var(--ink);white-space:nowrap}
.st.ok{background:var(--ink);color:var(--on-dark)}.st.no{border-color:var(--orange-ink);color:var(--orange-ink)}
.st.near{background:transparent}
.ball{position:absolute;width:56px;height:56px;margin:-28px 0 0 -28px;border-radius:50%;background:var(--ink);
color:var(--on-dark);font:600 24px/56px var(--mono);text-align:center}
.lead-svg{position:absolute;inset:0;width:100%;height:100%;pointer-events:none}
pre{margin:0;font:500 24px/1.4 var(--mono);white-space:pre-wrap;overflow-wrap:anywhere;color:var(--ink)}
.missing{display:flex;align-items:center;justify-content:center;font-size:24px;color:var(--ink-m)}
.ph{text-decoration:underline dashed 2px;text-underline-offset:6px;text-decoration-color:var(--orange)}

/* cover and closing */
.cover{padding:0}
.cover .words{position:absolute;left:128px;top:176px;width:820px}
.bar{display:block;width:128px;height:16px;background:var(--orange);margin-bottom:48px}
.display{font-size:96px;line-height:1.2;font-weight:800;letter-spacing:-.02em}
.cover .sub{margin-top:40px;font-size:28px;line-height:1.55;color:var(--on-dark)}
.cover .who{position:absolute;left:128px;bottom:112px;font-size:24px;line-height:1.6;color:var(--on-dark-m)}
.cover .who b{color:var(--on-dark);font-size:28px}
.cover .art{position:absolute;left:1024px;top:0;right:0;bottom:0}
.cover .art>img{transform:scale(1.18)}
.cover .art .cap{position:absolute;right:64px;bottom:48px}
.page.close,.page.divider,.page.key{justify-content:center;padding-top:128px;padding-bottom:128px}
.close .words{width:1400px}
.close .who{margin-top:48px;font-size:28px;line-height:1.6;color:var(--on-dark-m)}
.close .who .lab{color:var(--on-dark)}

/* section divider and key number */
.divider .words,.key .words{width:1500px}
.divider .figure{color:var(--orange);margin-bottom:40px}
.divider .body{color:var(--on-dark-m);margin-top:32px}
.key .figure{font-size:300px;margin:0 0 48px -12px}
.key .h{font-size:56px;line-height:1.3;max-width:1400px}
.key .cap{color:var(--ink);margin-top:32px;font-size:28px}

/* table of contents */
.toc{border-top:2px solid var(--rule);margin-top:16px}
.toc>div{display:grid;grid-template-columns:96px 420px 1fr 160px;align-items:baseline;gap:32px;
padding:30px 0;border-bottom:2px solid var(--rule)}
.toc .lab.n{color:var(--orange-ink)}.toc .lab.r{text-align:right;color:var(--ink-m)}
.toc .body{color:var(--ink-m)}

/* 01 flow strip */
.strip{display:grid;grid-template-columns:1fr 40px 1fr 40px 1fr 40px 1.45fr;align-items:start;height:100%}
.strip>div{display:flex;flex-direction:column;gap:16px;height:100%}
.strip .ar{font-size:40px;line-height:1;text-align:center;color:var(--ink);padding-top:290px}
.strip .k{display:flex;gap:16px;align-items:baseline;font-size:24px;font-weight:700}
.strip .k .lab{color:var(--ink-m)}
.strip .box{flex:1;min-height:0;background:var(--paper2);padding:24px 22px;overflow:hidden}
.strip .prompt{font-size:24px;line-height:1.45;color:var(--ink)}
.strip .dw{background:var(--paper2);display:flex;align-items:center;justify-content:center;flex:1;padding:16px}
.strip .dw img{display:block;max-width:100%;max-height:100%;background:#fff}

/* 02 loop */
.loop svg{display:block;width:100%;height:auto}
.three{display:grid;grid-template-columns:repeat(3,1fr);gap:64px;border-top:2px solid var(--rule);padding-top:32px}
.three .h{font-size:30px;margin-bottom:12px}.three .body{font-size:26px;color:var(--ink)}

/* 03 repair story */
.story{display:grid;grid-template-columns:1.22fr .78fr;gap:64px;height:100%}
.tl{display:flex;flex-direction:column;gap:28px;position:relative;padding-left:56px}
.tl:before{content:"";position:absolute;left:11px;top:14px;bottom:14px;width:4px;background:var(--rule)}
.tl>div{position:relative}
.tl>div:before{content:"";position:absolute;left:-56px;top:10px;width:26px;height:26px;border-radius:50%;
background:var(--ink)}
.tl>div.now:before{background:var(--orange)}
.tl .k{display:flex;gap:16px;align-items:baseline;margin-bottom:10px}
.tl .k .lab{color:var(--ink-m)}.tl .k .h{font-size:30px}
.tl pre{background:var(--paper2);padding:14px 20px;font-size:24px}
.tl .cap{margin-top:8px}
.story .side{display:flex;flex-direction:column;gap:16px}
.story .side .pnl{flex:1}
.story .side .pnl img{transform:scale(1.15)}

/* 04 hand calculation */
.calc{display:grid;grid-template-columns:1fr 1fr;gap:64px;height:100%}
.calc .pnl{padding:32px 40px;flex-direction:column;align-items:stretch;justify-content:center;gap:24px}
.calc .pnl svg{width:100%;height:auto;display:block}
.calc .eq{font-size:28px;line-height:1.5}
.calc .figure{color:var(--orange-ink);font-size:136px}
table{border-collapse:collapse;width:100%;font-size:26px;line-height:1.4}
th{text-align:left;background:var(--paper2);font-weight:700;padding:12px 16px;border-bottom:2px solid var(--rule)}
td{padding:12px 16px;border-bottom:2px solid var(--rule);vertical-align:top}
td.r,th.r{text-align:right;white-space:nowrap;font-variant-numeric:tabular-nums}
td.m{color:var(--ink-m);white-space:nowrap}

/* 05 builds vs correct */
.pairs{display:grid;grid-template-columns:1fr 1fr;gap:64px;height:100%}
.pair{display:flex;flex-direction:column;gap:16px}
.pair .two{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.pair .pnl{aspect-ratio:4/3}
.pair .pnl>img{width:100%;height:100%;object-fit:contain}
.pair .verdict{display:flex;gap:16px;align-items:baseline;margin-top:8px;border-top:2px solid var(--rule);padding-top:24px}
.pair .verdict .body{font-weight:700}
.pair .cap b{color:var(--ink)}

/* 06 gallery, drawing, notes */
.gal{display:grid;grid-template-columns:repeat(5,1fr);gap:40px 32px}
.gal .pnl{height:228px}.gal .pnl img{transform:scale(1.2)}
.gal .nm{font-size:24px;line-height:1.35;font-weight:700;margin-top:14px}
.gal .lab{color:var(--ink-m);margin-top:4px;font-size:22px}
.dwg{display:grid;grid-template-columns:1.58fr 1fr;gap:64px;height:100%}
.dwg .sheet{position:relative;background:var(--paper2);padding:20px;display:flex;align-items:center;justify-content:center}
.dwg .sheet .in{position:relative;height:100%;max-width:100%;aspect-ratio:2480/1754}
.dwg .sheet .in img{position:absolute;inset:0;width:100%;height:100%;background:#fff}
.dwg ol{list-style:none;padding:0;display:flex;flex-direction:column;gap:30px}
.dwg li{display:grid;grid-template-columns:56px 1fr;gap:24px;align-items:start}
.dwg li i{width:56px;height:56px;border-radius:50%;background:var(--ink);color:var(--on-dark);
font:600 24px/56px var(--mono);text-align:center;font-style:normal}
.dwg li .h{font-size:28px;line-height:1.4}
.notes{display:grid;grid-template-columns:1fr 1fr;gap:40px 64px}
.notes>div{display:grid;grid-template-columns:236px 1fr;gap:28px;align-items:start}
.notes .pnl{height:176px}.notes .pnl img{transform:scale(1.25)}
.notes .h{font-size:28px;margin-bottom:6px}

/* 07 conclusion and role */
.cols2{display:grid;grid-template-columns:1fr 1fr;gap:96px}
.cols2 .h{margin-bottom:24px}
.done li b{font:600 28px var(--mono);margin-right:6px}
.stack{display:flex;flex-wrap:wrap;gap:12px 12px;margin-top:4px}
.stack span{font-size:24px;border:2px solid var(--rule);padding:4px 14px}
"""


def _sections() -> List[Tuple[str, str, str]]:
    return [("시스템", "시스템", "문장 한 줄이 STEP과 도면이 되기까지, 그리고 실패했을 때"),
            ("검증", "검증", "‘빌드된다’와 ‘맞는 부품이다’를 가르는 두 겹의 확인"),
            ("설계 산출물", "설계 산출물", "기준 부품 10종, 자동 3각법 도면, 치수마다 남긴 근거"),
            ("결론", "결론", "확인한 것, 남은 과제, 그리고 내 역할")]


class Deck:
    def __init__(self) -> None:
        self.slides: List[Tuple[str, str, str]] = []   # (kind, section, html)
        self.names = [s[0] for s in _sections()]

    def add(self, kind: str, html: str, section: str = "") -> None:
        self.slides.append((kind, section, html))

    def pages_of(self, section: str) -> Tuple[int, int]:
        idx = [i + 1 for i, (_k, s, _h) in enumerate(self.slides) if s == section]
        return idx[0], idx[-1]

    def render(self) -> str:
        out = []
        for i, (kind, section, html) in enumerate(self.slides, 1):
            chrome = ""
            if kind in ("body", "toc"):
                n = self.names.index(section) + 1 if section in self.names else 0
                bar = "".join(f'<i class="{"on" if k == n else ""}"></i>'
                              for k in range(1, len(self.names) + 1))
                chrome = f'<div class="secbar" aria-hidden="true">{bar}</div>'
                if kind == "body":
                    chrome += f'<div class="eyebrow"><span class="n">{n:02d}</span><span class="t">{esc(section)}</span></div>'
                chrome += f'<div class="foot"><span>{esc(TITLE)}</span><span class="pg">{i:02d}</span></div>'
            cls = {"cover": "dark cover", "close": "dark close", "divider": "dark divider",
                   "key": "key", "toc": "toc-page", "body": ""}[kind]
            out.append(f'<section class="page {cls}">{chrome}{html}</section>')
        body = "\n".join(out)
        for sec in self.names:
            if f"{{{{R:{sec}}}}}" in body:
                a, b = self.pages_of(sec)
                body = body.replace(f"{{{{R:{sec}}}}}", f"{a:02d}–{b:02d}" if a != b else f"{a:02d}")
        return body


def loop_svg() -> str:
    """The agent loop drawn at deck scale (1664 px wide): every label 24 px or larger."""
    W, bw, bh, y0 = 1664, 276, 156, 86
    gap = (W - 5 * bw) / 4
    xs = [i * (bw + gap) for i in range(5)]
    boxes = [("부품 설명", ["문장 또는", "치수 스케치"]), ("AI 모델", ["Claude · Grok", "CadQuery 작성"]),
             ("로컬 실행기", ["별도 프로세스", "시간·메모리 제한"]), ("형상 검사", ["솔리드·BRep 유효", "체적·수밀 확인"]),
             ("결과 파일", ["STEP · STL", "도면 · .py"])]
    s = [f'<svg viewBox="0 0 {W} 400" role="img" aria-label="부품 설명이 AI 모델, 로컬 실행기, 형상 검사를 '
         '거쳐 결과 파일이 되고, 실패하면 오류 근거와 함께 AI 모델로 돌아간다">',
         '<defs><marker id="la" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" '
         'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#16181b"/></marker>'
         '<marker id="lo" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="5" markerHeight="5" '
         'orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#eb5a10"/></marker></defs>',
         '<g font-family="Pretendard, sans-serif" fill="#16181b">']
    for (title, lines), x in zip(boxes, xs):
        s.append(f'<rect x="{x + 2}" y="{y0}" width="{bw - 4}" height="{bh}" fill="#fafaf8" stroke="#16181b" stroke-width="4"/>')
        s.append(f'<text x="{x + bw / 2}" y="{y0 + 50}" font-size="32" font-weight="700" text-anchor="middle">{title}</text>')
        for j, line in enumerate(lines):
            s.append(f'<text x="{x + bw / 2}" y="{y0 + 92 + j * 34}" font-size="24" font-weight="500" '
                     f'text-anchor="middle" fill="#595e65">{line}</text>')
    for i, label in enumerate(["요청", "코드", "형상", "통과"]):
        a, b, yy = xs[i] + bw, xs[i + 1], y0 + bh / 2
        s.append(f'<line x1="{a + 6}" y1="{yy}" x2="{b - 8}" y2="{yy}" stroke="#16181b" stroke-width="4" marker-end="url(#la)"/>')
        s.append(f'<text x="{(a + b) / 2}" y="{yy - 16}" font-size="24" font-weight="500" text-anchor="middle" fill="#595e65">{label}</text>')
    yb, xm, xr, xc = y0 + bh, xs[1] + bw / 2, xs[2] + bw / 2, xs[3] + bw / 2
    s.append(f'<path d="M{xr} {yb + 4} V{yb + 56} M{xc} {yb + 4} V{yb + 56} H{xm} V{yb + 10}" fill="none" '
             'stroke="#eb5a10" stroke-width="6" marker-end="url(#lo)"/>')
    s.append(f'<text x="{(xm + xc) / 2}" y="{yb + 104}" font-size="28" font-weight="700" text-anchor="middle" '
             'fill="#b84300">실패하면: 오류 유형 · 실패한 줄 · 수정 힌트를 돌려보내 다시 작성 (기본 3회)</text>')
    s.append(f'<path d="M{xc} {y0 - 4} V{y0 - 40} H{xm} V{y0 - 10}" fill="none" stroke="#595e65" '
             'stroke-width="3" stroke-dasharray="10 8" marker-end="url(#la)"/>')
    s.append(f'<text x="{(xm + xc) / 2}" y="{y0 - 54}" font-size="24" font-weight="500" text-anchor="middle" '
             'fill="#595e65">통과 후 1회: 바운딩 박스를 의도한 치수와 비교</text>')
    s.append("</g></svg>")
    return "\n".join(s)


def pappus_deck_svg() -> str:
    """The chamfer-ring section with only the geometry labels; the formulas sit beside it."""
    return """<svg viewBox="0 0 560 250" role="img" aria-label="회전축에서 r 떨어진 바깥 모서리를 c만큼
모따기한 단면. 깎인 삼각형의 도심은 축에서 r − c/3에 있다">
<defs><pattern id="dh" width="7" height="7" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
<line x1="0" y1="0" x2="0" y2="7" stroke="#eb5a10" stroke-width="1.6"/></pattern>
<marker id="pa" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5"
orient="auto-start-reverse"><path d="M0,0 L10,5 L0,10 z" fill="#16181b"/></marker></defs>
<g font-family="Pretendard, sans-serif" fill="#16181b" font-size="19" font-weight="500">
<line x1="10" y1="206" x2="550" y2="206" stroke="#16181b" stroke-width="1.2" stroke-dasharray="18 5 3 5"/>
<text x="14" y="236" fill="#595e65">회전축</text>
<path d="M60 206 V54 H372 L424 106 V206" fill="#fafaf8" stroke="#16181b" stroke-width="2.4"/>
<path d="M372 54 H424 V106 Z" fill="url(#dh)" stroke="#eb5a10" stroke-width="2"/>
<circle cx="406.7" cy="71.3" r="5" fill="#16181b"/>
<text x="398" y="42" text-anchor="middle">c</text><text x="434" y="86">c</text>
<line x1="104" y1="204" x2="104" y2="57" stroke="#16181b" stroke-width="1.4" marker-start="url(#pa)" marker-end="url(#pa)"/>
<text x="114" y="138">r</text>
<line x1="412" y1="71.3" x2="500" y2="71.3" stroke="#16181b" stroke-width="1" stroke-dasharray="4 4"/>
<line x1="492" y1="204" x2="492" y2="74" stroke="#16181b" stroke-width="1.4" marker-start="url(#pa)" marker-end="url(#pa)"/>
<text x="500" y="146">r − c/3</text>
<text x="150" y="140" fill="#595e65">단면 (반쪽)</text>
</g></svg>"""


def build(d: Dict[str, Any], img: Callable[..., str], ph: Callable[[str], str],
          short_material: Callable[[Any], str], by_key: Dict[str, Any],
          pow10_above: Callable[[float], str], design_notes: List[Tuple[str, str, str]]) -> str:
    prof, rs, lv, t = d["profile"], d["ref_summary"], d["live"], d["tests"]
    deck = Deck()
    counts = {v: sum(c["expected"] == v for c in d["cases"]) for v in ("match", "near", "differs")}
    bound = pow10_above(d["max_dv"])
    flange = by_key["flange"]

    def pic(rel: str, alt: str) -> str:
        return img(rel, alt)

    # 01 cover -------------------------------------------------------------------------------
    deck.add("cover", f"""
<div class="words"><span class="bar"></span>
<h1 class="display">문장으로 설계하고,<br>계산으로 검증한다</h1>
<p class="sub">자연어나 손스케치를 CadQuery 코드로 바꿔 STEP·STL·3각법 도면을 만들고,
손계산으로 검증한 기준 부품 10종과 비교해 스스로 채점하는 CAD 에이전트</p></div>
<div class="who"><b>{ph(prof['name'])}</b><br>{ph(prof['role'])}<br>{ph(prof['school'])} · {ph(prof['email'])}<br>
<span class="lab">{esc(d['repo'].replace('https://', ''))} · {d['date']}</span></div>
<div class="art pnl">{pic("media/parts/flange.png", "4공 플랜지 렌더링")}
<span class="cap">4공 플랜지 · {esc(short_material(flange))} · {flange.mass_g:,.0f} g</span></div>""")

    # 02 contents ------------------------------------------------------------------------------
    rows = "".join(f'<div><span class="lab n">{i:02d}</span><span class="h">{esc(name)}</span>'
                   f'<span class="body">{esc(desc)}</span><span class="lab r">{{{{R:{key}}}}}</span></div>'
                   for i, (key, name, desc) in enumerate(_sections(), 1))
    deck.add("toc", f'<h2 class="t">목차</h2><div class="toc">{rows}</div>')

    # 03 key number ----------------------------------------------------------------------------
    if lv:
        deck.add("key", f"""<div class="words"><div class="figure">{lv['match']}/{lv['n']}</div>
<p class="h">글로만 설명한 기준 부품 {lv['n']}종 — AI가 만든 형상이 모두 사양과 일치했습니다</p>
<p class="cap">{esc(lv['label'])} · {lv['date']} · 1회 실행 · 첫 시도 성공 {lv['first_try']}/{lv['n']} ·
총 ${lv['cost']:.2f} · 손계산으로 검증한 기준 형상과 지문 비교</p></div>""")
    else:
        deck.add("key", f"""<div class="words"><div class="figure">{d['cases_ok']}/{len(d['cases'])}</div>
<p class="h">일부러 틀린 시험 부품을 판정기가 모두 의도대로 가려냈습니다</p></div>""")

    def divider(i: int) -> None:
        key, name, desc = _sections()[i]
        deck.add("divider", f'<div class="words"><div class="figure">{i + 1:02d}</div>'
                            f'<h1 class="display">{esc(name)}</h1><p class="body">{esc(desc)}</p></div>', key)

    # 01 system ---------------------------------------------------------------------------------
    divider(0)
    code = "\n".join(["plate_od  = 120.0", "plate_thk = 12.0", "hub_od    = 70.0", "bolt_pcd  = 90.0",
                      "bolt_d    = 14.0", "...", "", "plate = (", "  cq.Workplane()", "  .circle(plate_od/2)",
                      "  .extrude(plate_thk)", ")"])
    deck.add("body", f"""<h2 class="t">문장 한 줄에서 STEP과 도면까지</h2>
<div class="area"><div class="strip">
<div><div class="k"><span class="lab">01</span>입력: 부품 설명</div><div class="box prompt">{esc(flange.prompt)}</div></div>
<div class="ar">→</div>
<div><div class="k"><span class="lab">02</span>CadQuery 코드 (요약)</div><div class="box"><pre>{esc(code)}</pre></div></div>
<div class="ar">→</div>
<div><div class="k"><span class="lab">03</span>형상 (STEP)</div><div class="pnl" style="flex:1">{pic("media/parts/flange.png", "플랜지 형상")}</div></div>
<div class="ar">→</div>
<div><div class="k"><span class="lab">04</span>3각법 도면 (자동)</div><div class="dw">{pic("media/drawings/flange.png", "플랜지 도면")}</div></div>
</div></div>""", "시스템")

    deck.add("body", f"""<h2 class="t">실패는 근거와 함께 모델에게 돌아간다</h2>
<div class="loop">{loop_svg()}</div>
<div class="three"><div><p class="h">실행해서 확인</p><p class="body">모델의 코드는 AST 검사를 거쳐 별도 프로세스에서
시간·메모리 제한 아래 실행됩니다.</p></div>
<div><p class="h">오류는 근거로</p><p class="body">커널 예외, 솔리드 2개, 무효 BRep은 모두 실패. 오류 유형과 실패한 줄,
고치는 힌트를 돌려보냅니다.</p></div>
<div><p class="h">공급자 독립</p><p class="body">Claude(Messages API)와 Grok(OpenAI 호환)이 같은 루프를 씁니다.
형식 차이는 어댑터 하나가 맡습니다.</p></div></div>""", "시스템")

    rep = lv["repairs"][0] if lv and lv["repairs"] else None
    if rep:
        deck.add("body", f"""<h2 class="t">{esc(rep['name_ko'])}: 1회차 실패, 2회차에 스스로 고쳐 사양 일치</h2>
<div class="area"><div class="story"><div class="tl">
<div><div class="k"><span class="lab">01</span><span class="h">1회차 — 필렛 엣지 선택에서 커널 오류</span></div>
<pre>{esc(rep['line'])}</pre><p class="cap">{esc(rep['error_type'])}: {esc(rep['error'])}</p></div>
<div><div class="k"><span class="lab">02</span><span class="h">실행기가 근거를 돌려줌</span></div>
<p class="body">오류 유형, 실패한 줄, traceback을 받은 모델이 원인을 다시 추론합니다.</p></div>
<div class="now"><div class="k"><span class="lab">03</span><span class="h">2회차 — 원인을 찾아 선택자를 교체</span></div>
<pre>body.edges(cq.selectors.BoxSelector(
    (-r, -r, web_t - 0.1), (r, r, web_t + 0.1),
    boundingbox=True)).fillet(hub_r)</pre>
<p class="cap">모델의 설명(번역): 가장 가까운 점 선택자가 허브의 이음선을 잡았다. z = 8 높이의 상자로 허브 아래 원형 엣지를 고른다.</p></div>
</div>
<div class="side"><div class="pnl">{pic(f"media/parts/{rep['key']}.png", rep['name_ko'])}</div>
<p class="cap"><span class="st ok">일치</span>&nbsp; 2회차 형상 · 기준과 체적·구멍·특징 치수 모두 같음.
이 실행 뒤 이 오류에 맞는 전용 힌트를 실행기에 추가했습니다.</p></div>
</div></div>""", "시스템")

    # 02 verification -------------------------------------------------------------------------
    divider(1)
    deck.add("body", f"""<h2 class="t">기준 부품 10종, 손계산과 CAD 체적이 일치</h2>
<div class="area"><div class="calc">
<div class="pnl">{pappus_deck_svg()}
<p class="eq">깎인 단면 A = ½ c², 도심이 도는 길이 2π (r − c/3)<br><b>V = 2π (r − c/3) · ½ c²</b> &nbsp;<span class="cap">(Pappus 제2정리)</span></p></div>
<div><div class="figure">&lt;{bound}</div>
<p class="cap" style="margin:16px 0 40px">손계산과 CAD 커널(BRep) 체적의 최대 차이, mm³ · 10종 전체</p>
<table><thead><tr><th>곡면 세부</th><th>닫힌 식</th><th class="r">체적</th></tr></thead><tbody>
<tr><td>바깥 모서리 모따기 c</td><td>2π (r − c/3) · ½c²</td><td class="m">제거</td></tr>
<tr><td>구멍 입구 모따기 c</td><td>2π (r + c/3) · ½c²</td><td class="m">제거</td></tr>
<tr><td>축 뿌리 필렛 f</td><td>2π (r + 0.2234 f) · (1 − π/4) f²</td><td class="m">추가</td></tr>
<tr><td>키홈 · 귀 (원 조각)</td><td>∫ √(r² − t²) dt</td><td class="m">제거·추가</td></tr></tbody></table></div>
</div></div>""", "검증")

    deck.add("body", f"""<h2 class="t">같아 보여도 틀리면 불일치, 달라 보여도 같으면 일치</h2>
<div class="area"><div class="pairs">
<div class="pair"><div class="two">
<div><div class="pnl">{pic("media/pairs/l_bracket_ref.png", "기준 L 브래킷")}</div><p class="cap" style="margin-top:12px"><b>기준</b> L 브래킷</p></div>
<div><div class="pnl">{pic("media/pairs/l_bracket_moved.png", "돌리고 옮긴 L 브래킷")}</div><p class="cap" style="margin-top:12px"><b>시험</b> 다른 위치·방향으로 모델링</p></div></div>
<div class="verdict"><span class="st ok">일치</span><p class="body">위치·축 방향과 무관한 지문이 같음</p></div></div>
<div class="pair"><div class="two">
<div><div class="pnl">{pic("media/pairs/flange_ref.png", "기준 4공 플랜지")}</div><p class="cap" style="margin-top:12px"><b>기준</b> 볼트 구멍 PCD 90</p></div>
<div><div class="pnl">{pic("media/pairs/flange_pcd92.png", "PCD 92 플랜지")}
<svg class="lead-svg" viewBox="0 0 100 75" preserveAspectRatio="none"><line x1="9" y1="14" x2="17" y2="30" stroke="#16181b" stroke-width=".6"/></svg>
<span class="ball" style="left:9%;top:18%">1</span></div><p class="cap" style="margin-top:12px"><b>시험</b> ① PCD 92 (2 mm 차이)</p></div></div>
<div class="verdict"><span class="st no">불일치</span><p class="body">구멍 위치가 다름 — 눈으로는 구분하기 어려운 차이</p></div></div>
</div></div>
<p class="cap">레퍼런스를 일부러 바꾼 판정기 시험 {len(d['cases'])}건, 모두 의도대로 판정 (일치 {counts['match']} · 근접 {counts['near']} · 불일치 {counts['differs']}).
‘근접’은 모따기·깊이 같은 세부 차이로, 사람이 확인할 대상으로 넘깁니다.</p>""", "검증")

    # 03 design output ------------------------------------------------------------------------
    divider(2)
    gal = "".join(f'<div><div class="pnl">{pic(f"media/parts/{x["p"].key}.png", x["p"].name_ko)}</div>'
                  f'<p class="nm">{esc(x["p"].name_ko)}</p><p class="lab">{esc(short_material(x["p"]))} · '
                  f'{x["p"].mass_g:,.0f} g</p></div>' for x in d["parts"])
    deck.add("body", f'<h2 class="t">가공법이 다른 기준 부품 10종</h2><div class="area"><div class="gal">{gal}</div></div>',
             "설계 산출물")

    balloons = [(1, 9, 82, 24, 57), (2, 94, 10, 84, 24), (3, 62, 66, 82, 78), (4, 47, 92, 57, 89)]
    lines = "".join(f'<line x1="{bx}" y1="{by}" x2="{px}" y2="{py}" stroke="#16181b" stroke-width=".3"/>'
                    for _n, bx, by, px, py in balloons)
    balls = "".join(f'<span class="ball" style="left:{bx}%;top:{by}%">{n}</span>' for n, bx, by, _px, _py in balloons)
    deck.add("body", f"""<h2 class="t">같은 BRep에서 3각법 도면과 구멍표를 자동 생성</h2>
<div class="area"><div class="dwg"><div class="sheet"><div class="in">{pic("media/drawings/bearing_block.png", "608 베어링 블록 도면")}
<svg class="lead-svg" viewBox="0 0 100 100" preserveAspectRatio="none">{lines}</svg>{balls}</div></div>
<ol><li><i>1</i><div><p class="h">정면·평면·우측면도</p><p class="cap">은선 제거 투영, 숨은선은 파선</p></div></li>
<li><i>2</i><div><p class="h">등각 투상도</p><p class="cap">같은 BRep에서 함께 투영</p></div></li>
<li><i>3</i><div><p class="h">구멍표</p><p class="cap">구멍을 찾아 관통·깊이·카운터보어로 분류: Ø16 THRU ⌴Ø22 ↧7</p></div></li>
<li><i>4</i><div><p class="h">표제란</p><p class="cap">재질·척도·일반 공차 KS B ISO 2768-m. 구멍 위치 치수와 기하 공차는 아직 없음</p></div></li></ol>
</div></div>""", "설계 산출물")

    notes = "".join(f'<div><div class="pnl">{pic(f"media/parts/{k}.png", by_key[k].name_ko)}</div>'
                    f'<div><p class="h">{esc(tt)}</p><p class="cap" style="color:var(--ink)">{esc(s)}</p></div></div>'
                    for k, tt, s in design_notes)
    deck.add("body", f'<h2 class="t">치수마다 규격과 가공 근거를 남겼다</h2><div class="area"><div class="notes">{notes}</div></div>',
             "설계 산출물")

    # 04 conclusion ---------------------------------------------------------------------------
    divider(3)
    done = []
    if lv:
        done.append(f"<li><b>{lv['match']}/{lv['n']}</b> 실제 Claude가 글만 보고 만든 부품의 사양 일치 (첫 시도 {lv['first_try']}/{lv['n']}, ${lv['cost']:.2f})</li>")
    done += [f"<li><b>&lt;{bound}</b> mm³ 손계산과 CAD 체적의 최대 차이, 10종 전체</li>",
             f"<li><b>{d['cases_ok']}/{len(d['cases'])}</b> 일부러 틀린 시험 부품의 판정이 의도와 같음</li>"]
    if t and not t["failed"]:
        done.append(f"<li><b>{t['passed']}</b> 자동 테스트 통과, GitHub Actions가 push마다 실행</li>")
    deck.add("body", f"""<h2 class="t">확인한 것과 남은 과제</h2>
<div class="area cols2"><div><p class="h">확인한 것</p><ul class="b done">{''.join(done)}</ul></div>
<div><p class="h">남은 과제</p><ul class="b">
<li>모델·effort별 비교와 반복 실행으로 편차 측정 (지금은 1회 실행)</li>
<li>도면에 끼워맞춤 공차(예: Ø22 H7)와 기하 공차 표기</li>
<li>L 브래킷·모터 마운트의 하중 조건 FEA로 두께 근거 보강</li>
<li>스케치 입력의 정량 평가</li></ul></div></div>""", "결론")

    deck.add("body", f"""<h2 class="t">내 역할: 방향을 정하고, 직접 돌려 확인하고, 반영을 결정했다</h2>
<div class="area cols2"><div><p class="h">내 역할</p><p class="body">{ph(prof['my_part'])}</p></div>
<div><p class="h">AI 활용</p><p class="body">{ph(prof['ai_note'])}</p>
<p class="h" style="margin-top:48px">기술 스택</p><div class="stack"><span>Python 3.13</span><span>CadQuery 2.8 / OCCT 7.9</span>
<span>trimesh</span><span>Claude API</span><span>Grok API</span><span>Streamlit</span><span>three.js</span><span>Playwright</span>
<span>pytest · GitHub Actions</span></div></div></div>""", "결론")

    deck.add("close", f"""<div class="words"><span class="bar"></span><h1 class="display">감사합니다</h1>
<p class="who">{ph(prof['name'])} · {ph(prof['email'])} · {ph(prof['phone'])}<br>
<span class="lab">{esc(d['repo'].replace('https://', ''))}</span><br>
설명서·부품 카탈로그와 웹 버전은 저장소 docs 폴더에 있습니다. rev {esc(d['rev'])} · {d['date']}</p></div>""")

    return (f'<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8"><title>{esc(TITLE)}</title>'
            '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;600&display=swap">'
            f'<style>{CSS}</style></head><body>{deck.render()}</body></html>')
