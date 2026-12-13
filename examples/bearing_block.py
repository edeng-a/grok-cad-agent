# Bearing block for a 608 deep-groove ball bearing (8 x 22 x 7): 60 x 30 x 20 mm block,
# Ø22 x 7 seat from the top with a Ø16 relief hole through, 2x Ø6.6 bolt holes, 1 mm
# lead-in chamfer on the seat.
# Reference model for the benchmark (bench.py) and the catalog.
import cadquery as cq

# --- parameters (mm) ---------------------------------------------------------------
length, width, height = 60.0, 30.0, 20.0
seat_d, seat_depth = 22.0, 7.0   # 608 outer ring Ø22 x 7 (a real seat would be Ø22 H7/J7)
relief_d = 16.0                  # through hole under the seat: the shoulder carries the outer
                                 # ring only, the inner ring (≈Ø12) runs free
bolt_d = 6.6                     # M6 clearance, ISO 273 medium
bolt_offset = 22.0               # bolt centres ±22 mm from the seat axis, on the long centre line
seat_chamfer = 1.0               # lead-in for pressing the bearing in

# --- block: centred in X/Y, 0..20 in Z ------------------------------------------------
block = cq.Workplane("XY").box(length, width, height, centered=(True, True, False))

# --- seat + relief: a counterbored through hole from the top face ----------------------
result = block.faces(">Z").workplane().cboreHole(relief_d, seat_d, seat_depth)

# --- 2x M6 bolt holes, vertical, through ------------------------------------------------
result = (
    result.faces(">Z").workplane()
    .pushPoints([(-bolt_offset, 0.0), (bolt_offset, 0.0)])
    .hole(bolt_d)
)

# --- lead-in chamfer on the seat's top edge (the only edge centred on the axis at the top)
result = result.edges(cq.selectors.BoxSelector((-1, -1, height - 0.1), (1, 1, height + 0.1)))
result = result.chamfer(seat_chamfer)
