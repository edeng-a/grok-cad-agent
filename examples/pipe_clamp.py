# Half pipe clamp for a Ø54 pipe: half shell R27 / R35, 40 mm wide, two 8 mm ears on the
# split plane reaching 55 mm from the pipe axis, a Ø6.6 bolt hole in each at 45 mm.
# Reference model for the benchmark (bench.py) and the catalog.
import cadquery as cq

# --- parameters (mm) ---------------------------------------------------------------
inner_r, outer_r = 27.0, 35.0    # Ø54 pipe, 8 mm wall
width = 40.0                     # along the pipe (Y)
ear_t, ear_reach = 8.0, 55.0     # ears lie on the split plane (Z = 0), shell side up
bolt_d, bolt_r = 6.6, 45.0       # M6 clearance, ISO 273 medium; 45 mm from the pipe axis

# pipe axis = Y, split plane = XY (Z = 0), the half shell is the Z >= 0 half
ring = cq.Workplane("XZ").circle(outer_r).circle(inner_r).extrude(width / 2, both=True)
upper = cq.Workplane("XY").box(2 * outer_r + 2, width + 2, outer_r + 1,
                               centered=(True, True, False))
shell = ring.intersect(upper)

# --- ears: from the bore edge outwards, so they never reach into the bore ----------------
ears = (
    cq.Workplane("XY")
    .pushPoints([(-(inner_r + ear_reach) / 2, 0), ((inner_r + ear_reach) / 2, 0)])
    .rect(ear_reach - inner_r, width)
    .extrude(ear_t)
)
result = shell.union(ears)

# --- bolt holes, perpendicular to the split plane --------------------------------------
holes = (
    cq.Workplane("XY")
    .workplane(offset=-1.0)
    .pushPoints([(-bolt_r, 0), (bolt_r, 0)])
    .circle(bolt_d / 2)
    .extrude(ear_t + 2.0)
)
result = result.cut(holes)
