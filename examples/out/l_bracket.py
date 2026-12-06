# L-bracket with 4x M4 clearance holes in the base and 2x in the upright leg.
# Reference model used by `python agent.py --demo l_bracket`.
import cadquery as cq

# --- parameters (mm) ---------------------------------------------------------------
base_len = 80.0        # X, base plate length
base_wid = 50.0        # Y, base plate width
thick = 6.0            # plate and leg thickness
leg_h = 54.0           # Z, overall height
hole_d = 4.5           # M4 clearance
hole_inset = 12.0      # hole centre distance from the free end of the base
hole_span = 15.0       # +/- Y position of the base holes
leg_hole_z = 30.0      # Z position of the holes in the leg
chamfer = 1.0

# --- base plate: 0..80 in X, -25..25 in Y, 0..6 in Z -------------------------------
base = cq.Workplane("XY").box(base_len, base_wid, thick, centered=(False, True, False))

# --- upright leg at the X=0 end, sharing the base footprint -------------------------
leg = cq.Workplane("XY").box(thick, base_wid, leg_h, centered=(False, True, False))

blank = base.union(leg)

# --- 4x M4 through the base, vertical -------------------------------------------------
base_holes = (
    cq.Workplane("XY")
    .pushPoints(
        [(x, y) for x in (hole_inset, base_len - hole_inset)
                for y in (-hole_span, hole_span)]
    )
    .circle(hole_d / 2)
    .extrude(thick)
)

# --- 2x M4 through the leg, horizontal ------------------------------------------------
leg_holes = (
    cq.Workplane("YZ")                       # normal +X: local (y, z) = global (Y, Z)
    .pushPoints([(-hole_span, leg_hole_z), (hole_span, leg_hole_z)])
    .circle(hole_d / 2)
    .extrude(thick)
)

result = blank.cut(base_holes).cut(leg_holes)

# --- break the top edge of the leg ----------------------------------------------------
result = result.edges(">Z").chamfer(chamfer)
