# Stepped shaft collar: Ø30 x 12 mm stepping to Ø22 x 8 mm, Ø12 bore through.
# Reference model used by `python agent.py --demo shaft_collar`.
import cadquery as cq

# --- parameters (mm) ---------------------------------------------------------------
big_od = 30.0
big_len = 12.0
small_od = 22.0
small_len = 8.0
bore_d = 12.0
chamfer = 0.6

# --- two coaxial cylinders -----------------------------------------------------------
big = cq.Workplane("XY").circle(big_od / 2).extrude(big_len)
small = cq.Workplane("XY").workplane(offset=big_len).circle(small_od / 2).extrude(small_len)
blank = big.union(small)

# --- Ø12 bore, cut past both ends to avoid a coincident-face boolean ------------------
bore = (
    cq.Workplane("XY")
    .workplane(offset=-1.0)
    .circle(bore_d / 2)
    .extrude(big_len + small_len + 2.0)
)
result = blank.cut(bore)

# --- break every circular edge (step faces and bore ends) -----------------------------
result = result.edges("%CIRCLE").chamfer(chamfer)
