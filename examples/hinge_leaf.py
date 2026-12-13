# Hinge leaf: 60 x 30 x 3 mm plate, three Ø6 x 12 knuckles on one long edge (gaps cut back
# for the mating leaf), Ø3 pin hole, 4x countersunk holes for M3 flat-head screws.
# Reference model for the benchmark (bench.py) and the catalog.
import cadquery as cq

# --- parameters (mm) ---------------------------------------------------------------
L, W, T = 60.0, 30.0, 3.0
knuckle_d, knuckle_len = 6.0, 12.0
knuckle_starts = (0.0, 24.0, 48.0)   # knuckles at 0-12, 24-36, 48-60; the gaps take the
gap_starts = (12.0, 36.0)            # mating leaf's knuckles
gap_clear_r = 3.5                    # 0.5 mm radial clearance around the mating Ø6 knuckles
pin_d = 3.0
hole_d, csk_d, csk_angle = 3.4, 6.4, 90.0     # M3 clearance + 90° countersink
holes = [(10.0, 8.0), (50.0, 8.0), (10.0, 20.0), (50.0, 20.0)]

axis_y, axis_z = W, T / 2            # knuckle axis: along X, on the long edge, mid-thickness

# --- plate: 0..60 in X, 0..30 in Y, 0..3 in Z ------------------------------------------
plate = cq.Workplane("XY").box(L, W, T, centered=False)


def along_x(radius: float, x0: float, length: float):
    """Cylinder on the knuckle axis from x0 to x0 + length."""
    return (cq.Workplane("YZ", origin=(x0, axis_y, axis_z))
            .circle(radius).extrude(length))


for x0 in gap_starts:                 # clear the plate edge where the mating knuckles turn
    plate = plate.cut(along_x(gap_clear_r, x0, knuckle_len))
for x0 in knuckle_starts:
    plate = plate.union(along_x(knuckle_d / 2, x0, knuckle_len))
plate = plate.cut(along_x(pin_d / 2, -1.0, L + 2.0))

# --- countersunk holes, countersink on the top face (Z = 3) ----------------------------
result = (
    plate.copyWorkplane(cq.Workplane("XY", origin=(0, 0, T)))
    .pushPoints(holes)
    .cskHole(hole_d, csk_d, csk_angle)
)
