#!/usr/bin/env python3
"""The desk under the pedal: an oiled butcher-block top, drawn from code (nothing photographed, nothing copied).
House asset: the master is <handbook>/shared/desk_wood.py (first used on Prismz 0.1.1, 2026-12-18); a plugin keeps its
own copy in tools/ so it builds by itself. How to use it: handbook references/desk-and-margins.md.

    python tools/desk_wood.py [--out DIR] [--seed N]
                                         writes desk_albedo.png (the colour) and desk_height.png (the relief) into DIR
                                         (default: the chassis/ folder beside this script, else the current folder)

render_pedal.py lays both on the table under the pedal (the same lights as the pedal, so the pedal's own shadow and the
wood's sheen are real) and bakes tools/chassis/desk.png, the page background make_skin.py puts behind everything.

A butcher block is narrow staves glued side by side, each stave made of shorter pieces butted end to end. So here:
staves run left to right, 0.72 in wide; every piece has its own tone (most mid brown, some dark heartwood, a few pale),
its own straight edge grain (fine streaks, darker growth lines that wander a little, the odd arched "cathedral" piece),
open pores as short dark dashes, and a thin dark glue line round it.
Texture scale: 192 px per inch = twice the MPC screen's 96 px per inch at the pedal, so the grain stays crisp.
"""
import argparse
import os

import numpy as np
from PIL import Image, ImageFilter

HERE = os.path.dirname(os.path.abspath(__file__))
SEED = 1893                    # the desk every plugin has had so far; another seed is another plank order

PPI = 192                      # texture pixels per inch
TABLE_W, TABLE_H = 18.0, 10.0  # inches of table the texture covers (render_pedal.py maps it 1:1)
STAVE = 0.72                   # stave width, inches
PIECE_MIN, PIECE_MAX = 3.2, 9.0  # piece lengths, inches

# piece tones (sRGB): dark heartwood, the mid brown most pieces have, pale sapwood
DARK, MID, PALE = (90, 60, 41), (120, 84, 55), (148, 110, 74)


def noise(h, w, cy, cx, rng):
    """Smooth value noise, cell size cy x cx pixels, 0..1."""
    small = rng.random((max(2, int(h / cy) + 3), max(2, int(w / cx) + 3))).astype(np.float32)
    im = Image.fromarray((small * 65535).astype(np.uint16).astype(np.int32), "I").resize((w, h), Image.BICUBIC)
    a = np.asarray(im, np.float32) / 65535.0
    return np.clip(a, 0.0, 1.0)


def build(seed=SEED):
    rng = np.random.default_rng(seed)
    W, H = int(TABLE_W * PPI), int(TABLE_H * PPI)
    hs = STAVE * PPI
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)

    # ---- which piece is every pixel in? ----
    n_staves = int(np.ceil(H / hs)) + 1
    stave = np.minimum((yy / hs).astype(np.int32), n_staves - 1)
    piece = np.zeros((H, W), np.int32)
    joint = np.zeros((H, W), np.float32)            # distance to the nearest butt joint, pixels
    joint[:] = 1e6
    params = []
    for j in range(n_staves):
        x = -rng.uniform(0, PIECE_MAX) * PPI
        cuts = []
        while x < W:
            x += rng.uniform(PIECE_MIN, PIECE_MAX) * PPI
            cuts.append(x)
        rows = slice(int(j * hs), min(H, int((j + 1) * hs) + 1))
        xs = xx[rows]
        ids = np.zeros(xs.shape, np.int32)
        d = np.full(xs.shape, 1e6, np.float32)
        for c in cuts:
            ids += (xs >= c).astype(np.int32)
            d = np.minimum(d, np.abs(xs - c))
        base = len(params)
        piece[rows] = np.where(stave[rows] == j, base + ids, piece[rows])
        joint[rows] = np.where(stave[rows] == j, d, joint[rows])
        for _ in range(len(cuts) + 1):
            t = rng.random()
            tone = 0.12 + 0.70 * rng.beta(2.6, 2.6)            # 0 dark .. 1 pale, most in the middle
            if t < 0.12:
                tone = rng.uniform(0.0, 0.15)                  # a dark heartwood piece
            elif t > 0.95:
                tone = rng.uniform(0.80, 0.95)                 # a pale one
            params.append(dict(
                tone=tone, hue=rng.normal(0, 1.0), ox=rng.integers(0, W), oy=rng.integers(0, H),
                slope=rng.normal(0, 0.012),                    # grain angle (rise per pixel)
                period=rng.uniform(9, 26),                     # growth line spacing, pixels
                phase=rng.uniform(0, 1), wander=rng.uniform(0.5, 2.2),
                cathedral=(rng.uniform(0.00002, 0.00009) * rng.choice([-1, 1])) if rng.random() < 0.16 else 0.0,
                cx=rng.uniform(0, W), contrast=rng.uniform(0.6, 1.3), pores=rng.uniform(0.5, 1.2)))
    par = {k: np.array([p[k] for p in params], np.float32) for k in params[0] if k not in ("ox", "oy")}
    ox = np.array([p["ox"] for p in params], np.int64)[piece]
    oy = np.array([p["oy"] for p in params], np.int64)[piece]
    P = {k: v[piece] for k, v in par.items()}

    # ---- shared noise fields, read at each piece's own offset so no two pieces match ----
    xi, yi = xx.astype(np.int64), yy.astype(np.int64)
    sx, sy = (xi + ox) % W, (yi + oy) % H

    def at(field):
        return field[sy, sx]

    fine = at(noise(H, W, 2.2, 520, rng))            # hair-fine streaks along the grain
    mid_ = at(noise(H, W, 7.0, 1100, rng))           # broader light and dark bands
    slow = at(noise(H, W, 60, 2200, rng))            # slow figure along a piece
    warp = at(noise(H, W, 34, 900, rng)) - 0.5       # makes the growth lines wander
    warp2 = at(noise(H, W, 9, 260, rng)) - 0.5

    # ---- growth lines: thin darker late-wood lines, nearly straight (edge grain), arched on cathedral pieces ----
    v = yy + P["slope"] * xx + P["cathedral"] * (xx - P["cx"]) ** 2
    ring = v / P["period"] + P["phase"] + warp * 3.2 * P["wander"] + warp2 * 0.35
    fr = ring - np.floor(ring)
    late = np.clip(1.0 - np.abs(fr - 0.82) / 0.16, 0.0, 1.0) ** 1.5      # a narrow dark line...
    early = np.clip(1.0 - np.abs(fr - 0.35) / 0.35, 0.0, 1.0)            # ...and the pale early wood between
    line_amp = 0.55 + 0.9 * at(noise(H, W, 40, 700, rng))                # lines come and go

    # ---- pores: short dark dashes along the grain ----
    dash = np.zeros((H, W), np.float32)
    for length, rate, amp in ((9, 0.0030, 0.8), (17, 0.0017, 1.0), (30, 0.0006, 0.9)):    # any start, three lengths
        seeds = (rng.random((H, W)) < rate).astype(np.float32)
        run = np.cumsum(seeds, axis=1)
        run[:, length:] -= run[:, :-length].copy()
        dash = np.maximum(dash, np.clip(run, 0, 1) * amp)
    dash = np.asarray(Image.fromarray((dash * 255).astype(np.uint8), "L").filter(ImageFilter.GaussianBlur(0.6)), np.float32) / 255.0
    pores = at(dash) * (0.35 + 0.65 * early) * P["pores"]

    # ---- colour ----
    tone = P["tone"][..., None]
    dark, midc, pale = (np.array(c, np.float32)[None, None, :] for c in (DARK, MID, PALE))
    base = np.where(tone < 0.5, dark + (midc - dark) * (tone / 0.5), midc + (pale - midc) * ((tone - 0.5) / 0.5))
    base = base * (1.0 + np.array([0.020, 0.0, -0.030], np.float32)[None, None, :] * P["hue"][..., None])
    c = P["contrast"]
    lum = (1.0
           + 0.17 * c * (fine - 0.5)
           + 0.15 * c * (mid_ - 0.5)
           + 0.16 * (slow - 0.5)
           - 0.20 * c * late * line_amp
           + 0.045 * c * early
           - 0.30 * pores)
    rgb = base * lum[..., None]
    # late wood is redder and deeper, not just darker
    rgb *= 1.0 - (late * line_amp * 0.06 * c)[..., None] * np.array([0.0, 0.5, 1.0], np.float32)[None, None, :]

    # ---- glue lines: between staves and at the butt joints ----
    fy = yy / hs
    d_stave = np.abs(fy - np.round(fy)) * hs
    glue = np.clip(1.0 - d_stave / 1.6, 0, 1) ** 1.2
    glue = np.maximum(glue, np.clip(1.0 - joint / 1.5, 0, 1) ** 1.2)
    rgb *= (1.0 - 0.52 * glue)[..., None]
    # the faintest ease on each stave's edges (sanded flat, but the eye wants a seam)
    edge = np.clip(1.0 - d_stave / 7.0, 0, 1)
    rgb *= (1.0 - 0.05 * edge)[..., None]
    rgb += (rng.random((H, W, 1)).astype(np.float32) - 0.5) * 3.0

    height = 0.55 + 0.25 * (fine - 0.5) - 0.9 * pores - 0.75 * glue - 0.10 * late * line_amp
    return np.clip(rgb, 0, 255).astype(np.uint8), np.clip(height, 0, 1)


def main():
    ap = argparse.ArgumentParser(description="Draw the butcher-block desk texture (colour + relief).")
    chassis = os.path.join(HERE, "chassis")
    ap.add_argument("--out", default=chassis if os.path.isdir(chassis) else os.getcwd())
    ap.add_argument("--seed", type=int, default=SEED)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    rgb, height = build(a.seed)
    Image.fromarray(rgb, "RGB").save(os.path.join(a.out, "desk_albedo.png"), optimize=True)
    Image.fromarray((height * 255).astype(np.uint8), "L").save(os.path.join(a.out, "desk_height.png"), optimize=True)
    print("desk_wood: %d x %d px (%.0f x %.0f in at %d px/in)" % (rgb.shape[1], rgb.shape[0], TABLE_W, TABLE_H, PPI))


if __name__ == "__main__":
    main()
