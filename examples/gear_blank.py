# Gear blank: Ø60 x 8 mm web, Ø30 hub standing 4 mm proud (12 mm overall), Ø20 bore with a
# 6 mm keyway, 1 mm chamfers on both rim edges, R2 fillet where the hub meets the web.
# Reference model for the benchmark (bench.py) and the catalog.
import cadquery as cq

# --- parameters (mm) ---------------------------------------------------------------
od, web_t = 60.0, 8.0
hub_d, hub_h = 30.0, 4.0
bore_d = 20.0
rim_chamfer = 1.0
hub_fillet = 2.0
key_w = 6.0          # 6 x 6 key for Ø17-22 shafts (KS B 1311 / ISO 6885 series)
key_flat = 12.8      # keyway flat from the bore axis: 10 + t2 2.8

# --- turned body: half cross-section (radius, axial) revolved about Z ------------------
r_o, r_h, r_b = od / 2, hub_d / 2, bore_d / 2
top = web_t + hub_h
c = rim_chamfer
f = hub_fillet
k = f * (1 - 2 ** -0.5)          # fillet arc midpoint offset from the corner
body = (
    cq.Workplane("XZ")
    .moveTo(r_b, 0)
    .lineTo(r_o - c, 0)
    .lineTo(r_o, c)
    .lineTo(r_o, web_t - c)
    .lineTo(r_o - c, web_t)
    .lineTo(r_h + f, web_t)
    .threePointArc((r_h + k, web_t + k), (r_h, web_t + f))   # concave R2 at the hub root
    .lineTo(r_h, top)
    .lineTo(r_b, top)
    .close()
    .revolve(360, (0, 0, 0), (0, 1, 0))
)

# --- keyway through the full length -------------------------------------------------------
keyway = (
    cq.Workplane("XY")
    .workplane(offset=-1.0)
    .center(0, key_flat / 2)
    .rect(key_w, key_flat)
    .extrude(top + 2.0)
)
result = body.cut(keyway)
