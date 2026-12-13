# Enclosure lid, open side down: 120 x 80 x 19 mm, R4 outer corners, 114 x 74 x 15 pocket with
# R1 corners (4 mm top, 3 mm walls), 4x Ø7 screw bosses with Ø2.5 pilot holes, gasket rebate.
# Reference model for the benchmark (bench.py) and the catalog.
import cadquery as cq

# --- parameters (mm) ---------------------------------------------------------------
L, W, H = 120.0, 80.0, 19.0
top_t, wall = 4.0, 3.0
outer_r = 4.0
inner_r = outer_r - wall               # R1: the wall stays 3 mm thick through the corners
boss_d, boss_inset = 7.0, 5.0          # boss centres 5 mm from both adjacent inner walls
pilot_d, pilot_depth = 2.5, 12.0       # pilot for M3 self-tapping screws (plastics)
rebate_w, rebate_depth = 1.5, 2.0      # gasket rebate around the open edge

depth = H - top_t                      # 15 mm pocket from the open side (Z = 0)
pl, pw = L - 2 * wall, W - 2 * wall    # 114 x 74


def rounded_block(length, width, height, radius, z0=0.0):
    return (cq.Workplane("XY").workplane(offset=z0)
            .rect(length, width).extrude(height)
            .edges("|Z").fillet(radius))


shell = rounded_block(L, W, H, outer_r)
shell = shell.cut(rounded_block(pl, pw, depth + 1.0, inner_r, z0=-1.0))
shell = shell.cut(rounded_block(pl + 2 * rebate_w, pw + 2 * rebate_w, rebate_depth + 1.0,
                                inner_r + rebate_w, z0=-1.0))

# --- screw bosses: from the underside of the top plate down to the open edge -------------
centres = [(sx * (pl / 2 - boss_inset), sy * (pw / 2 - boss_inset))
           for sx in (-1, 1) for sy in (-1, 1)]
bosses = cq.Workplane("XY").pushPoints(centres).circle(boss_d / 2).extrude(depth)
pilots = (cq.Workplane("XY").workplane(offset=-1.0)
          .pushPoints(centres).circle(pilot_d / 2).extrude(pilot_depth + 1.0))
result = shell.union(bosses).cut(pilots)
