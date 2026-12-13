# Simplified V-belt pulley: Ø80 x 20 mm, one trapezoidal groove (10 mm wide at the rim,
# 6 mm deep, 4 mm flat bottom), Ø12 bore with a 4 mm keyway, 1 mm rim chamfers.
# Reference model for the benchmark (bench.py) and the catalog.
import cadquery as cq

# --- parameters (mm) ---------------------------------------------------------------
od, face_w = 80.0, 20.0
bore_d = 12.0
groove_top, groove_bottom, groove_depth = 10.0, 4.0, 6.0   # centred on the face width
rim_chamfer = 1.0
key_w = 4.0          # 4 x 4 key for Ø10-12 shafts (KS B 1311 / ISO 6885 series)
key_flat = 7.8       # keyway flat from the bore axis: 6 + t2 1.8

# --- turned body: half cross-section (radius, axial) revolved about Z ------------------
r_out, r_in, r_bot = od / 2, bore_d / 2, od / 2 - groove_depth
z_mid = face_w / 2
profile = [
    (r_in, 0.0),
    (r_out - rim_chamfer, 0.0),
    (r_out, rim_chamfer),
    (r_out, z_mid - groove_top / 2),
    (r_bot, z_mid - groove_bottom / 2),
    (r_bot, z_mid + groove_bottom / 2),
    (r_out, z_mid + groove_top / 2),
    (r_out, face_w - rim_chamfer),
    (r_out - rim_chamfer, face_w),
    (r_in, face_w),
]
# "XZ" workplane: local x = global X (radius), local y = global Z (axial)
body = cq.Workplane("XZ").polyline(profile).close().revolve(360, (0, 0, 0), (0, 1, 0))

# --- keyway: 4 mm wide, through the full face width ------------------------------------
keyway = (
    cq.Workplane("XY")
    .workplane(offset=-1.0)
    .center(0, key_flat / 2)
    .rect(key_w, key_flat)
    .extrude(face_w + 2.0)
)
result = body.cut(keyway)
