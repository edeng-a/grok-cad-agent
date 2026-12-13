# NEMA 17 motor mount plate: 100 x 70 x 8 mm, Ø22 pilot hole, 4x Ø3.4 on a 31 mm square,
# 4x Ø4.5 mounting holes 8 mm in from the edges, R2 vertical corners.
# Reference model for the benchmark (bench.py) and the catalog.
import cadquery as cq

# --- parameters (mm) ---------------------------------------------------------------
length, width, thick = 100.0, 70.0, 8.0
corner_r = 2.0
pilot_d = 22.0          # NEMA 17 pilot boss Ø22 (motor flange 42.3 mm square)
motor_pitch = 31.0      # NEMA 17 screw square
motor_hole_d = 3.4      # M3 clearance, ISO 273 medium
mount_inset = 8.0       # mounting-hole centres from both adjacent edges
mount_hole_d = 4.5      # M4 clearance, ISO 273 medium

# --- plate: centred on the origin in X/Y, 0..8 in Z ----------------------------------
plate = (
    cq.Workplane("XY")
    .box(length, width, thick, centered=(True, True, False))
    .edges("|Z")
    .fillet(corner_r)
)

# --- holes, all through, drilled from the top face ------------------------------------
result = plate.faces(">Z").workplane().hole(pilot_d)
result = (
    result.faces(">Z").workplane()
    .rect(motor_pitch, motor_pitch, forConstruction=True).vertices()
    .hole(motor_hole_d)
)
result = (
    result.faces(">Z").workplane()
    .rect(length - 2 * mount_inset, width - 2 * mount_inset, forConstruction=True).vertices()
    .hole(mount_hole_d)
)
