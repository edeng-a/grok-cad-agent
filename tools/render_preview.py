#!/usr/bin/env python3
"""tools/render_preview.py — turn an exported STL into a still and a turntable GIF.

Why not matplotlib: a Painter's-algorithm 3D collection sorts whole triangles and tears
apart tessellated holes (see any 3D scatter of a bracket). Why not pyrender/VTK: they need
a GL context, which a CI box or a phone-hosted container usually does not have. So this
file ships ~120 lines of numpy z-buffer rasteriser: orthographic camera, per-face Lambert
+ Blinn specular, 2x supersampled. No GPU, no browser, no font stack.

    python tools/render_preview.py examples/out/l_bracket.stl --png assets/l_bracket.png
    python tools/render_preview.py examples/out/flange.stl --gif assets/flange.gif
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

import numpy as np
import trimesh

BASE_RGB = np.array([0.44, 0.49, 0.57])   # cool steel grey
BACKGROUND = np.ones(3)                    # white


# --------------------------------------------------------------------------------------
# geometry / camera
# --------------------------------------------------------------------------------------
def load_mesh(stl_path: str, max_faces: int = 24000):
    mesh = trimesh.load(stl_path, force="mesh")
    if len(mesh.faces) > max_faces:
        try:  # trimesh >= 4: the first positional argument is a fraction, not a face count
            mesh = mesh.simplify_quadric_decimation(face_count=max_faces)
        except ImportError as exc:  # needs the optional fast_simplification package
            print(f"note: rendering all {len(mesh.faces)} faces, no decimation ({exc}). "
                  "`pip install fast_simplification` makes large previews faster.")
    v = np.asarray(mesh.vertices, dtype=np.float64)
    f = np.asarray(mesh.faces, dtype=np.int64)
    v = v - v.mean(axis=0)
    return v, f


def camera_basis(elev: float, azim: float):
    e, a = math.radians(elev), math.radians(azim)
    d = np.array([math.cos(e) * math.cos(a), math.cos(e) * math.sin(a), math.sin(e)])
    right = np.cross([0.0, 0.0, 1.0], d)
    right /= np.linalg.norm(right) or 1.0
    up = np.cross(d, right)
    return d, right, up


def face_colors(v: np.ndarray, f: np.ndarray, d, right, up) -> np.ndarray:
    tri = v[f]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    n /= np.where(np.linalg.norm(n, axis=1, keepdims=True) == 0, 1, np.linalg.norm(n, axis=1, keepdims=True))

    key = 0.62 * d + 0.66 * up + 0.28 * right
    key /= np.linalg.norm(key)
    fill = 0.45 * d - 0.80 * right + 0.15 * up
    fill /= np.linalg.norm(fill)
    half = key + d
    half /= np.linalg.norm(half)

    lam_key = np.clip(n @ key, 0, None)
    lam_fill = np.clip(n @ fill, 0, None)
    spec = np.clip(n @ half, 0, 1) ** 42
    rim = np.clip(1.0 - np.abs(n @ d), 0, 1) ** 3

    shade = 0.30 + 0.55 * lam_key + 0.16 * lam_fill
    rgb = BASE_RGB[None, :] * shade[:, None] + 0.22 * spec[:, None] + 0.10 * rim[:, None]
    return np.clip(rgb, 0, 1)


# --------------------------------------------------------------------------------------
# rasteriser
# --------------------------------------------------------------------------------------
def rasterize(v, f, colors, elev, azim, width, height, ss=2) -> np.ndarray:
    d, right, up = camera_basis(elev, azim)
    sx, sy, sz = v @ right, v @ up, v @ d

    W, H = width * ss, height * ss
    pad = 0.07
    span = max(sx.max() - sx.min(), sy.max() - sy.min()) * (1 + 2 * pad)
    cx, cy = (sx.max() + sx.min()) / 2, (sy.max() + sy.min()) / 2
    px = (sx - cx) / span * W + W / 2
    py = H / 2 - (sy - cy) / span * H

    zbuf = np.full((H, W), -np.inf, dtype=np.float32)
    cbuf = np.tile(BACKGROUND.astype(np.float32), (H, W, 1))

    for i, (a, b, c) in enumerate(f):
        x0, y0, z0 = px[a], py[a], sz[a]
        x1, y1, z1 = px[b], py[b], sz[b]
        x2, y2, z2 = px[c], py[c], sz[c]

        xmin, xmax = int(max(0, np.floor(min(x0, x1, x2)))), int(min(W - 1, np.ceil(max(x0, x1, x2))))
        ymin, ymax = int(max(0, np.floor(min(y0, y1, y2)))), int(min(H - 1, np.ceil(max(y0, y1, y2))))
        if xmin > xmax or ymin > ymax:
            continue

        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        if abs(area) < 1e-9:
            continue

        gx = np.arange(xmin, xmax + 1) + 0.5
        gy = np.arange(ymin, ymax + 1) + 0.5
        X, Y = np.meshgrid(gx, gy)

        w0 = ((x1 - X) * (y2 - Y) - (x2 - X) * (y1 - Y)) / area
        w1 = ((x2 - X) * (y0 - Y) - (x0 - X) * (y2 - Y)) / area
        w2 = 1.0 - w0 - w1
        inside = (w0 >= 0) & (w1 >= 0) & (w2 >= 0)
        if not inside.any():
            continue

        depth = w0 * z0 + w1 * z1 + w2 * z2
        patch = zbuf[ymin:ymax + 1, xmin:xmax + 1]
        hit = inside & (depth > patch)
        if not hit.any():
            continue

        patch[hit] = depth[hit]
        cpatch = cbuf[ymin:ymax + 1, xmin:xmax + 1]
        cpatch[hit] = colors[i]

    if ss > 1:
        cbuf = cbuf.reshape(height, ss, width, ss, 3).mean(axis=(1, 3))
    return np.clip(cbuf, 0, 1)


def _save_png(img: np.ndarray, path: str) -> str:
    from PIL import Image

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray((np.clip(img, 0, 1) * 255).astype(np.uint8)).save(out)
    return str(out)


# --------------------------------------------------------------------------------------
# public helpers
# --------------------------------------------------------------------------------------
def render_png(stl_path: str, png_path: str, elev: float = 26, azim: float = -52,
               size=(1500, 1100), ss: int = 2, max_faces: int = 24000) -> str:
    v, f = load_mesh(stl_path, max_faces=max_faces)
    d, right, up = camera_basis(elev, azim)
    colors = face_colors(v, f, d, right, up)
    img = rasterize(v, f, colors, elev, azim, size[0], size[1], ss=ss)
    return _save_png(img, png_path)


def render_gif(stl_path: str, gif_path: str, frames: int = 36, fps: int = 14,
               size=(720, 720), elev: float = 24, ss: int = 2,
               max_faces: int = 16000) -> str:
    from PIL import Image

    v, f = load_mesh(stl_path, max_faces=max_faces)
    images = []
    for i in range(frames):
        azim = 360.0 * i / frames - 40.0
        d, right, up = camera_basis(elev, azim)
        colors = face_colors(v, f, d, right, up)
        img = rasterize(v, f, colors, elev, azim, size[0], size[1], ss=ss)
        images.append(Image.fromarray((img * 255).astype(np.uint8)))

    out = Path(gif_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    images[0].save(out, save_all=True, append_images=images[1:],
                   duration=int(1000 / fps), loop=0, optimize=True)
    return str(out)


def main() -> None:
    ap = argparse.ArgumentParser(description="Render an STL to PNG / turntable GIF (numpy z-buffer)")
    ap.add_argument("stl")
    ap.add_argument("--png")
    ap.add_argument("--gif")
    ap.add_argument("--elev", type=float, default=26)
    ap.add_argument("--azim", type=float, default=-52)
    ap.add_argument("--frames", type=int, default=36)
    ap.add_argument("--fps", type=int, default=14)
    args = ap.parse_args()

    if args.png:
        print(render_png(args.stl, args.png, elev=args.elev, azim=args.azim))
    if args.gif:
        print(render_gif(args.stl, args.gif, frames=args.frames, fps=args.fps, elev=args.elev))
    if not args.png and not args.gif:
        ap.error("give --png and/or --gif")


if __name__ == "__main__":
    main()
