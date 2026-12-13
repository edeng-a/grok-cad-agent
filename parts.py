"""parts.py — the ten benchmark parts: prompt, hand-modelled reference script, and a
closed-form ("by hand") volume for each.

Three independent things have to agree before a reference counts as correct:

1. the prompt (what the agent is asked for, written like a drawing: every size given once),
2. the CadQuery script in ``examples/<key>.py``, written by hand from that prompt, and
3. the closed-form volume below: prisms and cylinders, chamfer and fillet rings by Pappus
   (area × 2π × centroid radius), circular segments by the integral of √(r² − t²).

``tests/test_parts.py`` builds every script and checks it against 3. The benchmark then grades
each model-written part against 2 with rotation-independent fingerprints (``verify.py``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Tuple

ROOT = Path(__file__).resolve().parent
EXAMPLES = ROOT / "examples"
PI = math.pi

# density in g/cm³ (= mg/mm³), for the catalog's mass column
DENSITY = {
    "SS275 (구조용 강, 구 SS400)": 7.85,
    "S45C (기계구조용 탄소강)": 7.85,
    "STS304 (스테인리스강)": 7.93,
    "A6061-T6 (알루미늄 합금)": 2.70,
    "POM (폴리아세탈)": 1.41,
    "ABS": 1.04,
}


# --------------------------------------------------------------------------------------
# closed-form building blocks
# --------------------------------------------------------------------------------------
def cyl(r: float, h: float) -> float:
    return PI * r * r * h


def strip(r: float, a: float) -> float:
    """Area of a circle of radius r between the chords t = −a and t = +a: ∫ √(r² − t²) dt."""
    return a * math.sqrt(r * r - a * a) + r * r * math.asin(a / r)


def chamfer_outer(r: float, c: float) -> float:
    """45° chamfer c on a convex circular edge of radius r, material inside r (removed)."""
    return 2 * PI * (r - c / 3) * c * c / 2


def chamfer_hole(r: float, c: float) -> float:
    """45° chamfer c on the mouth of a hole of radius r, material outside r (removed)."""
    return 2 * PI * (r + c / 3) * c * c / 2


def fillet_root(r: float, f: float) -> float:
    """Concave fillet f where a shaft of radius r meets a face, outside r (added)."""
    area = f * f * (1 - PI / 4)
    offset = f * (10 - 3 * PI) / (12 - 3 * PI)  # spandrel centroid from each wall
    return 2 * PI * (r + offset) * area


def keyway(r: float, width: float, flat: float, length: float) -> float:
    """Keyway of `width` in a bore of radius r whose flat lies `flat` from the axis."""
    a = width / 2
    return (width * flat - strip(r, a)) * length


def rounded_rect(length: float, width: float, r: float) -> float:
    return length * width - (4 - PI) * r * r


# --------------------------------------------------------------------------------------
# the ten parts
# --------------------------------------------------------------------------------------
def _l_bracket() -> float:
    prism = 80 * 50 * 6 + 6 * 50 * (54 - 6)
    holes = 6 * cyl(2.25, 6)
    c = 1.0
    chamfer = c * c / 2 * 2 * (6 + 50) - 4 * c ** 3 / 3  # four edge wedges minus corner overlaps
    return prism - holes - chamfer


def _shaft_collar() -> float:
    c = 0.6
    body = cyl(15, 12) + cyl(11, 8) - cyl(6, 20)
    removed = (chamfer_outer(15, c) * 2      # bottom rim, step rim
               + chamfer_outer(11, c)        # top rim
               + chamfer_hole(6, c) * 2)     # both bore mouths
    added = 2 * PI * (11 + c / 3) * c * c / 2  # inside corner of the step
    return body - removed + added


def _flange() -> float:
    c = 0.8
    body = cyl(60, 12) + cyl(35, 8) - cyl(20, 20) - 4 * cyl(7, 12)
    removed = (chamfer_outer(60, c) * 2 + chamfer_outer(35, c)
               + chamfer_hole(20, c) * 2 + chamfer_hole(7, c) * 8)
    added = 2 * PI * (35 + c / 3) * c * c / 2  # hub root
    return body - removed + added


def _motor_mount() -> float:
    t = 8.0
    plate = rounded_rect(100, 70, 2) * t
    return plate - cyl(11, t) - 4 * cyl(1.7, t) - 4 * cyl(2.25, t)


def _bearing_block() -> float:
    return (60 * 30 * 20 - cyl(11, 7) - cyl(8, 13) - 2 * cyl(3.3, 20)
            - chamfer_hole(11, 1.0))


def _vbelt_pulley() -> float:
    # groove: trapezoid 4 wide at r = 34, 10 wide at r = 40; centroid from the inner side
    h, b_in, b_out = 6.0, 4.0, 10.0
    area = (b_in + b_out) / 2 * h
    r_c = 34 + h * (b_in + 2 * b_out) / (3 * (b_in + b_out))
    groove = 2 * PI * r_c * area
    return (cyl(40, 20) - cyl(6, 20) - keyway(6, 4, 7.8, 20)
            - 2 * chamfer_outer(40, 1.0) - groove)


def _pipe_clamp() -> float:
    shell = PI / 2 * (35 ** 2 - 27 ** 2) * 40
    # an ear is the block 27 <= x <= 55, 0 <= z <= 8 minus the part already inside R35
    inside = (strip(35, 8) / 2) - 27 * 8  # ∫0..8 √(35² − z²) dz − 27·8
    ear = ((55 - 27) * 8 - inside) * 40 - cyl(3.3, 8)
    return shell + 2 * ear


def _gear_blank() -> float:
    return (cyl(30, 8) + cyl(15, 4) - cyl(10, 12) - keyway(10, 6, 12.8, 12)
            - 2 * chamfer_outer(30, 1.0) + fillet_root(15, 2.0))


def _hinge_leaf() -> float:
    plate = 60 * 30 * 3
    gaps = strip(3.5, 1.5) * 24                       # plate cut back around the mating knuckles
    knuckles = (cyl(3, 36) - strip(3, 1.5) * 36)      # minus the part inside the plate
    pin = cyl(1.5, 36)
    csk_extra = PI * 1.5 / 3 * (3.2 ** 2 + 3.2 * 1.7 + 1.7 ** 2) - cyl(1.7, 1.5)
    holes = 4 * (cyl(1.7, 3) + csk_extra)
    return plate - gaps + knuckles - pin - holes


def _enclosure_lid() -> float:
    outer = rounded_rect(120, 80, 4) * 19
    pocket = rounded_rect(114, 74, 1) * 15
    rebate = (rounded_rect(117, 77, 2.5) - rounded_rect(114, 74, 1)) * 2
    bosses = 4 * cyl(3.5, 15) - 4 * cyl(1.25, 12)
    return outer - pocket - rebate + bosses


@dataclass(frozen=True)
class Part:
    key: str                      # examples/<key>.py
    name: str
    name_ko: str
    prompt: str
    bbox: Tuple[float, float, float]   # nominal extents, sorted large → small for comparison
    volume_fn: Callable[[], float]
    material: str
    process: str                  # how it would be made (catalog)
    notes_ko: str                 # design notes (catalog)

    @property
    def script(self) -> Path:
        return EXAMPLES / f"{self.key}.py"

    @property
    def volume(self) -> float:
        return self.volume_fn()

    @property
    def mass_g(self) -> float:
        return self.volume / 1000 * DENSITY[self.material]


PARTS: Tuple[Part, ...] = (
    Part(
        "l_bracket", "L-bracket", "L 브래킷",
        "L-bracket: base plate 80 x 50 x 6 mm with an upright leg, 6 mm thick, at one end, "
        "54 mm tall overall. 4x Ø4.5 (M4 clearance) holes through the base, centres 12 mm from "
        "each end of the part and 30 mm apart across the width; 2x Ø4.5 holes through the leg, "
        "30 mm apart, centres 30 mm above the underside of the base. 1 mm chamfer on the four "
        "top edges of the leg.",
        (80, 54, 50), _l_bracket, "SS275 (구조용 강, 구 SS400)", "판금 절곡 또는 밀링",
        "Ø4.5는 M4 볼트용 ISO 273 중급(medium) 관통 구멍. 다리 윗면 모서리 1 mm 모따기로 "
        "날카로운 모서리를 제거.",
    ),
    Part(
        "shaft_collar", "Stepped shaft collar", "단차 축 칼라",
        "Stepped shaft collar, 20 mm long overall: Ø30 for the first 12 mm, Ø22 for the "
        "remaining 8 mm, a Ø12 bore all the way through, and a 0.6 mm chamfer on every circular "
        "edge (including the inside corner of the step).",
        (30, 30, 20), _shaft_collar, "S45C (기계구조용 탄소강)", "선반 가공",
        "축 방향 위치 결정용 칼라. 단차 안쪽 모서리의 0.6 mm 모따기는 살을 더해 응력 집중을 "
        "줄이는 쪽으로 작용(Pappus 계산에서 +12.7 mm³).",
    ),
    Part(
        "flange", "4-hole flange", "4공 플랜지",
        "Round flange: Ø120 x 12 mm plate with a raised hub Ø70 x 8 mm on one face (20 mm "
        "overall), a Ø40 bore through both, 4x Ø14 through holes on a 90 mm bolt circle at "
        "45°, 135°, 225° and 315°, and a 0.8 mm chamfer on every circular edge (including the "
        "hub root and both ends of every hole).",
        (120, 120, 20), _flange, "SS275 (구조용 강, 구 SS400)", "선반 + 드릴링",
        "Ø14는 M12 볼트용 ISO 273 중급 관통 구멍(13.5)보다 약간 큰 여유 구멍. PCD 90, 45° 등분.",
    ),
    Part(
        "motor_mount", "NEMA 17 motor mount plate", "NEMA 17 모터 마운트 플레이트",
        "NEMA 17 motor mount plate, 100 x 70 x 8 mm, all holes through: a Ø22 hole in the "
        "centre for the motor's pilot boss, 4x Ø3.4 holes on a 31 x 31 mm square centred on it "
        "(M3 motor screws), 4x Ø4.5 mounting holes with centres 8 mm in from both adjacent "
        "edges, and R2 fillets on the four vertical corner edges.",
        (100, 70, 8), _motor_mount, "A6061-T6 (알루미늄 합금)", "CNC 밀링 (판재)",
        "NEMA 17 규격: 파일럿 보스 Ø22, 체결 피치 31 mm 정사각, M3 나사. Ø3.4/Ø4.5는 ISO 273 "
        "중급 관통 구멍(M3/M4).",
    ),
    Part(
        "bearing_block", "Bearing block (608)", "608 베어링 블록",
        "Bearing block for a 608 bearing: rectangular block 60 x 30 x 20 mm (length x width x "
        "height). From the centre of the top face: a Ø22 bearing seat 7 mm deep, continued by a "
        "Ø16 hole through the rest of the block. 2x Ø6.6 vertical through holes for M6 bolts "
        "on the length centre line, 22 mm either side of the seat axis. 1 mm x 45° chamfer on "
        "the top edge of the bearing seat.",
        (60, 30, 20), _bearing_block, "A6061-T6 (알루미늄 합금)", "CNC 밀링 + 보링",
        "608 베어링(8×22×7) 외륜 시트. 실제 도면이라면 Ø22 H7(또는 J7) 공차와 표면거칠기를 "
        "지정. Ø16 릴리프는 외륜만 단에 닿고 내륜(약 Ø12)은 자유롭게 돌도록 한 치수.",
    ),
    Part(
        "vbelt_pulley", "V-belt pulley (simplified)", "V벨트 풀리 (단순화)",
        "Simplified V-belt pulley: Ø80 x 20 mm wide disc with a Ø12 bore. One groove around "
        "the rim, centred on the width: symmetric trapezoid 10 mm wide at the Ø80 surface, "
        "6 mm deep, 4 mm wide flat bottom. Keyway in the bore: 4 mm wide, through the full "
        "width, its flat 7.8 mm from the bore axis. 1 mm x 45° chamfer on both outer rim edges.",
        (80, 80, 20), _vbelt_pulley, "A6061-T6 (알루미늄 합금)", "선반 + 키홈 슬로팅",
        "키홈은 KS B 1311(평행 키) 4×4 키, 축 지름 10~12 mm 구간의 보스 쪽 깊이 t2 = 1.8 mm를 "
        "적용(6 + 1.8 = 7.8). 홈은 단순화한 사다리꼴(실제 V벨트 홈은 벨트 형식과 풀리 지름에 "
        "따라 34~38° 홈 각도를 사용).",
    ),
    Part(
        "pipe_clamp", "Pipe clamp half", "파이프 클램프 (반쪽)",
        "Half pipe clamp for a Ø54 pipe, 40 mm wide along the pipe: a half-cylinder shell, "
        "inner radius 27 mm, outer radius 35 mm, cut on a split plane through the pipe axis. "
        "Two flat ears, 8 mm thick, on the split plane and on the shell's side of it, running "
        "the full 40 mm width and reaching 55 mm from the pipe axis on each side. In each ear a "
        "Ø6.6 through hole perpendicular to the split plane, centred 45 mm from the pipe axis "
        "and midway across the width.",
        (110, 40, 35), _pipe_clamp, "SS275 (구조용 강, 구 SS400)", "주조 또는 판금 성형",
        "두 개를 마주 보게 M6 볼트(Ø6.6, ISO 273 중급)로 체결. 귀(ear) 두께 8 mm, 볼트 중심은 "
        "축에서 45 mm로 셸 바깥면에서 10 mm 띄움.",
    ),
    Part(
        "gear_blank", "Gear blank", "기어 블랭크",
        "Gear blank, one solid: Ø60 x 8 mm web with a Ø30 hub standing 4 mm proud on one face "
        "(12 mm overall), a Ø20 bore through both, and a 6 mm wide keyway through the full "
        "length with its flat 12.8 mm from the bore axis. 1 mm x 45° chamfer on both edges of "
        "the Ø60 rim, R2 fillet where the hub meets the web.",
        (60, 60, 12), _gear_blank, "S45C (기계구조용 탄소강)", "선반 + 키홈 슬로팅 (치형은 후가공)",
        "키홈은 KS B 1311 6×6 키, 축 지름 17~22 mm 구간 t2 = 2.8 mm(10 + 2.8 = 12.8). 허브 "
        "뿌리 R2 필렛은 Pappus로 +83.3 mm³.",
    ),
    Part(
        "hinge_leaf", "Hinge leaf", "힌지 리프",
        "Hinge leaf: 60 x 30 x 3 mm plate. Along one 60 mm edge, three knuckles: Ø6 cylinders "
        "12 mm long whose axis lies on that edge at mid-thickness, at 0-12, 24-36 and 48-60 mm "
        "along it. In the two gaps the plate is cut back so nothing lies within 3.5 mm of the "
        "knuckle axis. A Ø3 pin hole runs along the axis through all knuckles. 4x Ø3.4 through "
        "holes countersunk 90° to Ø6.4 on one face, centred 10 mm from the short edges and "
        "8 mm and 20 mm from the long edge opposite the knuckles.",
        (60, 33, 6), _hinge_leaf, "STS304 (스테인리스강)", "레이저 절단 + 성형, 또는 3D 프린팅",
        "상대 리프의 너클(Ø6)이 돌 수 있도록 틈 구간을 축에서 R3.5까지 잘라 반경 0.5 mm "
        "간극을 확보. M3 접시머리 나사용 90° 카운터싱크 Ø6.4.",
    ),
    Part(
        "enclosure_lid", "Enclosure lid", "인클로저 뚜껑",
        "Enclosure lid, open side down: outside 120 x 80 mm, 19 mm tall overall, R4 on the four "
        "vertical outer edges. Hollowed from the open side: a 114 x 74 mm pocket, 15 mm deep, R1 "
        "inner vertical corners (4 mm top, 3 mm walls). Four Ø7 screw bosses inside the pocket, "
        "from the top plate to the open edge, centres 5 mm from both adjacent inner walls, each "
        "with a Ø2.5 pilot hole 12 mm deep from the open end. Gasket rebate around the open "
        "edge: the pocket outline offset outwards by 1.5 mm (corner radius 2.5), 2 mm deep.",
        (120, 80, 19), _enclosure_lid, "ABS", "사출 성형 또는 3D 프린팅",
        "바깥 R4 − 벽 3 = 안쪽 R1로 모서리까지 벽 두께 균일(사출 성형 수축·휨 방지). 보스는 "
        "벽에서 1.5 mm 띄워 두꺼운 살(싱크 마크)을 피함. M3 셀프태핑용 Ø2.5 파일럿.",
    ),
)

BY_KEY: Dict[str, Part] = {p.key: p for p in PARTS}


if __name__ == "__main__":
    for p in PARTS:
        print(f"{p.key:14s} V = {p.volume:12.2f} mm³   m = {p.mass_g:8.1f} g ({p.material})")
