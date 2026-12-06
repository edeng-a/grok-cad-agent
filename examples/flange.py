# 4-hole flange: Ø120 plate, 12 mm thick, Ø70 x 8 mm hub, Ø40 bore, 4x Ø14 on PCD 90.
# Reference model used by `python agent.py --demo flange`.
import math

import cadquery as cq

# --- parameters (mm) ---------------------------------------------------------------
plate_od = 120.0
plate_thk = 12.0
hub_od = 70.0
hub_h = 8.0
bore_d = 40.0
bolt_pcd = 90.0
bolt_d = 14.0
bolt_angles = (45.0, 135.0, 225.0, 315.0)
chamfer = 0.8

# --- plate + raised hub ---------------------------------------------------------------
plate = cq.Workplane("XY").circle(plate_od / 2).extrude(plate_thk)
hub = cq.Workplane("XY").workplane(offset=plate_thk).circle(hub_od / 2).extrude(hub_h)
blank = plate.union(hub)

# --- Ø40 through-bore ------------------------------------------------------------------
bore = (
    cq.Workplane("XY")
    .workplane(offset=-1.0)
    .circle(bore_d / 2)
    .extrude(plate_thk + hub_h + 2.0)
)

# --- 4x Ø14 bolt holes on a 90 mm bolt circle, through the plate -------------------------
bolt_points = [
    (bolt_pcd / 2 * math.cos(math.radians(a)), bolt_pcd / 2 * math.sin(math.radians(a)))
    for a in bolt_angles
]
bolt_holes = (
    cq.Workplane("XY")
    .workplane(offset=-1.0)
    .pushPoints(bolt_points)
    .circle(bolt_d / 2)
    .extrude(plate_thk + 2.0)
)

result = blank.cut(bore).cut(bolt_holes)

# --- break the circular edges -----------------------------------------------------------
result = result.edges("%CIRCLE").chamfer(chamfer)
