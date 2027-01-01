PRINT = (222, 225, 230)
import argparse
import json
import math
import os
import shutil
import sys

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.environ.get("MPC_SDK") or os.path.join(HERE, "..", "..", ".."), "tools"))
from gen_ui import (Obj, obj, dump_json, entry, component_definition, action, knob_filmstrip_data,  # noqa: E402
                    button_data, knob_overlay_data, menu_overlay_data, overlay_component)
import bent_board  # noqa: E402  the BENT page, shared look across the GreasyCratez family
import bent_spec   # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
FONT_LABEL = os.path.join(HERE, "fonts", "BarlowSemiCondensed-Medium.ttf")   # OFL (Barlow): the thin condensed print
FONT_SEMI = os.path.join(HERE, "fonts", "BarlowSemiCondensed-SemiBold.ttf")  # OFL (Barlow)
FONT_SCRIPT = os.path.join(HERE, "fonts", "SedgwickAve-Regular.ttf")         # OFL (Sedgwick Ave)
FONT_MONT = os.path.join(HERE, "fonts", "Montserrat-VF.ttf")                 # OFL (Montserrat): the bold humanist caps
def font(path, size):
    return ImageFont.truetype(path, int(round(size)))


def jura(size, weight=300):
    f = ImageFont.truetype(FONT_JURA, int(round(size)))
    try:
        f.set_variation_by_axes([weight])
    except Exception:
        pass
    return f


def rgba(rgb, a=255):
    return tuple(int(v) for v in rgb) + (int(a),)


def argb(rgb, a=255):
    return "%02x%02x%02x%02x" % (a, rgb[0], rgb[1], rgb[2])


def mix(c1, c2, t):
    return tuple(int(round(c1[i] + (c2[i] - c1[i]) * t)) for i in range(3))


def tracked(d, xy, text, fnt, fill, track=1.5, anchor="mm"):
    """Text with letter spacing. anchor 'mm' = centred on xy, 'lm' = left, 'rm' = right."""
    widths = [d.textlength(ch, font=fnt) for ch in text]
    total = sum(widths) + track * (len(text) - 1)
    x = xy[0] - total / 2 if anchor[0] == "m" else (xy[0] - total if anchor[0] == "r" else xy[0])
    asc, desc = fnt.getmetrics()
    y = xy[1] - (asc + desc) / 2 + desc * 0.35
    for ch, w_ in zip(text, widths):
        d.text((x, y), ch, font=fnt, fill=fill)
        x += w_ + track
    return total


def down(im, w, h):
    return im.resize((w, h), Image.LANCZOS)


def smooth(e0, e1, x):
    t = np.clip((x - e0) / (e1 - e0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def grid(w, h):
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    return xx + 0.5, yy + 0.5


def to_img(rgb, alpha=None):
    """float arrays (h, w, 3) [+ alpha 0..1] -> PIL image."""
    a = np.clip(rgb, 0, 255).astype(np.uint8)
    if alpha is None:
        return Image.fromarray(a, "RGB")
    return Image.fromarray(np.dstack([a, (np.clip(alpha, 0, 1) * 255).astype(np.uint8)]), "RGBA")


def soft_blob(size, cx, cy, rx, ry, alpha, blur, colour=(0, 0, 0)):
    """A blurred ellipse on a transparent square: contact shadows and glows."""
    im = Image.new("RGBA", (size, size), rgba(colour, 0))
    ImageDraw.Draw(im).ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=rgba(colour, alpha))
    return im.filter(ImageFilter.GaussianBlur(blur))



# ------------------------------------------------------------------------------------------------------------------
# Light: one studio set-up for every piece of hardware (key light top left)
# ------------------------------------------------------------------------------------------------------------------
def normals(hm):
    gy, gx = np.gradient(hm.astype(np.float32))
    inv = 1.0 / np.sqrt(gx * gx + gy * gy + 1.0)
    return -gx * inv, -gy * inv, inv


_ENV_X = [-1.0, -0.72, -0.45, -0.2, 0.0, 0.16, 0.30, 0.42, 0.52, 0.66, 0.82, 1.0]
_ENV_Y = [44.0, 70.0, 52.0, 118.0, 176.0, 232.0, 250.0, 120.0, 58.0, 226.0, 255.0, 150.0]
ENV_FLAT = 176.0


def env(hm):
    """What a mirror with height map hm shows of the studio: a big soft light overhead, a dark gap, a strip light
    low at the top left, a dim floor at the bottom right. Returns luminance 0..255 (a flat mirror gives ENV_FLAT)."""
    nx, ny, nz = normals(hm)
    rx, ry = 2.0 * nz * nx, 2.0 * nz * ny          # the reflected view ray, sideways part
    d = -(0.47 * rx + 0.88 * ry)
    return np.interp(d, _ENV_X, _ENV_Y).astype(np.float32)


def diffuse(hm, amb=0.5):
    nx, ny, nz = normals(hm)
    lx, ly, lz = -0.42, -0.60, 0.68
    dif = np.clip(nx * lx + ny * ly + nz * lz, 0.0, None)
    return (amb + (1.0 - amb) * dif) / (amb + (1.0 - amb) * lz)


def sdf_round_box(xx, yy, x0, y0, x1, y1, r):
    cx, cy, hx, hy = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 - r, (y1 - y0) / 2 - r
    qx, qy = np.abs(xx - cx) - hx, np.abs(yy - cy) - hy
    return np.hypot(np.clip(qx, 0, None), np.clip(qy, 0, None)) + np.minimum(np.maximum(qx, qy), 0) - r


def sdf_hex(dx, dy, apothem, rot_deg):
    d = None
    for k in range(3):
        a = math.radians(rot_deg + 60 * k)
        v = np.abs(dx * math.cos(a) + dy * math.sin(a)) - apothem
        d = v if d is None else np.maximum(d, v)
    return d


def blur_f(a, sigma):
    """Gaussian blur of a float array (Pillow's filters do not take float images)."""
    rad = max(1, int(math.ceil(sigma * 3)))
    ker = np.exp(-0.5 * (np.arange(-rad, rad + 1) / sigma) ** 2).astype(np.float32)
    ker /= ker.sum()
    out = a.astype(np.float32)
    for axis in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[axis] = (rad, rad)
        src = np.pad(out, pad, mode="edge")
        acc = np.zeros_like(out)
        n = out.shape[axis]
        for i, kv in enumerate(ker):
            acc += kv * (src[i:i + n, :] if axis == 0 else src[:, i:i + n])
        out = acc
    return out


def value_noise(w, h, cell, rng):
    """Smooth noise 0..1 (bilinear blow-up of a small random grid, then blurred)."""
    small = rng.random((h // cell + 3, w // cell + 3)).astype(np.float32)
    im = Image.fromarray((small * 255).astype(np.uint8), "L").resize((w + 2 * cell, h + 2 * cell), Image.BICUBIC)
    return np.asarray(im.crop((cell, cell, cell + w, cell + h)), np.float32) / 255.0



def place_box(im, box, x, y, shadow=(5, 9, 9, 170)):
    dx, dy, blur, a = shadow
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    sh.paste((0, 0, 0, a), (x + dx, y + dy), box.getchannel("A"))
    im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(blur)))
    tight = Image.new("RGBA", im.size, (0, 0, 0, 0))
    tight.paste((0, 0, 0, 150), (x + 1, y + 2), box.getchannel("A"))
    im.alpha_composite(tight.filter(ImageFilter.GaussianBlur(2)))
    im.alpha_composite(box, (x, y))


def chrome_rgb(lum):
    """Chrome: cool in the lights, a little warm and blue-black in the darks."""
    t = np.clip(lum / 255.0, 0, 1)[..., None]
    lo = np.array([16.0, 17.0, 24.0], np.float32)
    hi = np.array([255.0, 255.0, 255.0], np.float32)
    return lo + (hi - lo) * t ** 0.9


def stomp(size, pressed=False):
    """Footswitch from above: a chrome hex nut with chamfered corners, the round chrome collar standing out of it,
    a dark gap and the domed satin button. The nut's faces are very slightly crowned, so the mirror shows the studio
    (light, dark gap, light) instead of one flat grey."""
    big = size * SS
    c = big / 2.0
    k = big / 100.0                                   # the drawing is laid out on a 100-unit square
    xx, yy = grid(big, big)
    dx, dy = xx - c, yy - c + 1.5 * k
    r = np.hypot(dx, dy)
    apo = 35.0 * k
    dh = r - apo                                      # a round barrel, as on the photo (no hex nut)
    # nut: a hex prism whose corners are cut by a cone, as on every machined nut
    nut_h = 16.0 * k
    side = np.clip(-dh * 3.4, 0.0, nut_h)
    cone = nut_h - np.clip(r - apo * 0.93, 0.0, None) * 0.55
    crown = -0.115 * (r * r) / apo
    hm = np.minimum(side, cone) + crown
    hm = np.where(dh < 0, hm, 0.0)
    # collar: a turned ring with a rounded lip
    r_col, lip = 31.0 * k, 4.6 * k
    col_h = nut_h + 13.0 * k
    tcol = np.clip((r_col - r) / lip, 0.0, 1.0)
    collar = nut_h + (col_h - nut_h) * np.sqrt(1.0 - (1.0 - tcol) ** 2) - 0.05 * (r * r) / r_col
    hm = np.where(r < r_col, np.maximum(hm, collar), hm)
    # the well round the button, then the button with a rounded edge and a low dome
    r_btn = (26.4 if not pressed else 25.9) * k
    gap_w = 1.3 * k
    well = col_h - 0.05 * r_col - np.clip((r_btn + gap_w + 2.6 * k - r), 0.0, None) * 1.5
    hm = np.where(r < r_btn + gap_w + 2.6 * k, np.minimum(hm, well), hm)
    in_gap = (r < r_btn + gap_w) & (r >= r_btn - 0.3 * k)
    btn_edge = 3.6 * k
    tb = np.clip((r_btn - r) / btn_edge, 0.0, 1.0)
    btn_top = col_h + (5.0 if not pressed else 2.5) * k
    btn = btn_top - btn_edge * (1.0 - np.sqrt(1.0 - (1.0 - tb) ** 2)) + 2.4 * k * (1.0 - (r / r_btn) ** 2)
    hm = np.where(r < r_btn, btn, hm)
    hm = blur_f(hm, SS * 0.4)
    lum = env(hm)
    col = chrome_rgb(lum)
    # the button is satin: its own light grey, softly shaded, with fine scratches and a breath of the chrome's reflection
    rng = np.random.default_rng(11)
    scr = blur_f(rng.random((big, big)).astype(np.float32) - 0.5, 1.1) * 3.0
    scr += np.repeat(blur_f(rng.random((big, 1)).astype(np.float32) - 0.5, 1.5), big, 1) * 0.5
    sh = diffuse(hm * 1.2, 0.60) * (1.0 if not pressed else 0.90)
    satin = np.array([232.0, 231.0, 226.0], np.float32)[None, None, :] * sh[..., None] * (1.0 + 0.09 * scr[..., None])
    satin = satin + 0.10 * (col - ENV_FLAT)
    wb = np.clip((r_btn - r) / (1.0 * k), 0.0, 1.0)[..., None]
    col = col * (1.0 - wb) + satin * wb
    col = np.where(in_gap[..., None], col * 0.10, col)
    # occlusion: where the collar stands on the nut, and the nut's own outline
    col *= (1.0 - 0.60 * smooth(r_col + 3.0 * k, r_col, r) * (r >= r_col))[..., None]
    col *= (1.0 - 0.45 * smooth(-1.6 * k, 0.0, dh) * (r >= r_col))[..., None]
    alpha = np.clip(0.5 - np.where(r < r_col, -1.0, dh), 0.0, 1.0)
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    sh_im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    rv = apo / math.cos(math.radians(30))
    ImageDraw.Draw(sh_im).ellipse([c - apo + 2.2 * k, c - 1.5 * k - apo + 4.0 * k, c + apo + 2.2 * k, c - 1.5 * k + apo + 4.0 * k], fill=(0, 0, 0, 225))
    im.alpha_composite(sh_im.filter(ImageFilter.GaussianBlur(2.4 * k)))
    im.alpha_composite(to_img(col, alpha))
    return down(im, size, size)


def lamp(size, on, lens_d=27.0):
    """A lamp as on the pedal: a translucent cap in a black hole. Lit: white-hot centre, amber rim, a halo spilling
    on the gloss paint. Dark: a deep amber-brown dome with one small highlight."""
    big = size * SS
    c = big / 2.0
    k = SS
    rl = lens_d / 2.0 * k
    xx, yy = grid(big, big)
    r = np.hypot(xx - c, yy - c)
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    if on:
        halo = np.clip(1.0 - (r - rl) / (big / 2.0 - rl - k), 0.0, 1.0) ** 2.2 * (r > rl * 0.8)
        hcol = np.zeros((big, big, 3), np.float32) + np.array([255.0, 138.0, 30.0], np.float32)
        im.alpha_composite(to_img(hcol, halo * 0.55))
    # the hole's rim
    rim = np.clip((rl + 2.6 * k - r) + 0.5, 0, 1)
    rimcol = np.zeros((big, big, 3), np.float32) + (np.array([70.0, 26.0, 4.0]) if on else np.array([4.0, 4.0, 6.0])).astype(np.float32)
    im.alpha_composite(to_img(rimcol, rim))
    t = np.clip(r / rl, 0.0, 1.0)
    if on:
        core = np.array([255.0, 252.0, 236.0], np.float32)
        mid = np.array([255.0, 214.0, 132.0], np.float32)
        edge = np.array([255.0, 150.0, 34.0], np.float32)
        w1 = smooth(0.45, 0.86, t)[..., None]
        w2 = smooth(0.80, 1.0, t)[..., None]
        col = (core * (1 - w1) + mid * w1) * (1 - w2) + edge * w2
    else:
        dome = np.sqrt(np.clip(1.0 - t * t, 0.0, 1.0)) * rl * 0.55
        sh = diffuse(dome, 0.45)[..., None]
        col = np.array([66.0, 40.0, 20.0], np.float32) * sh * (1.0 - 0.45 * t[..., None] ** 2)
        hx, hy = c - rl * 0.34, c - rl * 0.40
        spot = np.clip(1.0 - np.hypot(xx - hx, yy - hy) / (rl * 0.30), 0.0, 1.0)[..., None] ** 1.5
        col = col + spot * 120.0
        ring = (smooth(0.78, 0.92, t) * smooth(1.0, 0.94, t))[..., None]
        col = col + ring * np.array([54.0, 30.0, 10.0], np.float32)
    im.alpha_composite(to_img(col, np.clip((rl - r) + 0.5, 0, 1)))
    return down(im, size, size)


def lamp_strip(size, frames):
    strip = Image.new("RGBA", (size, size * len(frames)), (0, 0, 0, 0))
    for fi, on in enumerate(frames):
        strip.paste(lamp(size, on), (0, fi * size))
    return strip


def bolt_head(size):
    """A black-oxide socket-head bolt."""
    big = size * SS
    c = big / 2.0
    xx, yy = grid(big, big)
    dx, dy = xx - c, yy - c
    r = np.hypot(dx, dy)
    rh = big * 0.40
    t = np.clip((rh - r) / (rh * 0.32), 0, 1)
    hm = rh * 0.5 * np.sqrt(1.0 - (1.0 - t) ** 2)
    dh = sdf_hex(dx, dy, rh * 0.42, 15.0)
    hm = np.where(dh < 0, hm - rh * 0.5 * np.clip(-dh / (rh * 0.12), 0, 1), hm)
    lum = env(hm)
    col = chrome_rgb(lum * 0.62) * np.array([0.92, 0.94, 1.0], np.float32)
    col = np.where((dh < 0)[..., None], col * 0.45, col)
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    im.alpha_composite(soft_blob(big, c + SS * 0.6, c + SS * 1.0, rh * 1.05, rh * 1.05, 200, SS * 0.9))
    im.alpha_composite(to_img(col, np.clip((rh - r) + 0.5, 0, 1)))
    return down(im, size, size)


def bracket(w, h):
    """The joiner plate that bolts the side box to the pedal: blued steel, two socket bolts."""
    s = SS
    bw, bh = w * s, h * s
    xx, yy = grid(bw, bh)
    d = sdf_round_box(xx, yy, 2 * s, 2 * s, bw - 2 * s, bh - 4 * s, 4 * s)
    t = np.clip(-d / (2.2 * s), 0, 1)
    hm = 2.4 * s * np.sqrt(1.0 - (1.0 - t) ** 2)
    lum = env(hm)
    rng = np.random.default_rng(5)
    brush = np.repeat(rng.uniform(0.92, 1.08, (bh, 1)).astype(np.float32), bw, 1)
    col = chrome_rgb(lum * 0.42)[..., :] * brush[..., None] * np.array([0.90, 0.94, 1.08], np.float32)
    im = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    shd = np.clip(0.5 - (d - 1.0 * s), 0, 1)
    sh = to_img(np.zeros((bh, bw, 3), np.float32), shd * 0.8)
    im.alpha_composite(Image.new("RGBA", (bw, bh), (0, 0, 0, 0)))
    shim = Image.new("RGBA", (bw, bh), (0, 0, 0, 0))
    shim.alpha_composite(sh, (0, 0))
    im.alpha_composite(shim.filter(ImageFilter.GaussianBlur(1.4 * s)).transform((bw, bh), Image.AFFINE, (1, 0, -1.0 * s, 0, 1, -2.0 * s)))
    im.alpha_composite(to_img(col, np.clip(0.5 - d, 0, 1)))
    im = down(im, w, h)
    b = bolt_head(14)
    im.alpha_composite(b, (5, (h - 2) // 2 - 7))
    im.alpha_composite(b, (w - 19, (h - 2) // 2 - 7))
    return im


def value_slot(w, h):
    """The window a live value sits in: a small recessed display let into the paint."""
    s = SS
    bw, bh = w * s, h * s
    xx, yy = grid(bw, bh)
    d = sdf_round_box(xx, yy, 0, 0, bw, bh, 5 * s)
    inside = np.clip(0.5 - d, 0, 1)
    depth = np.clip(-d / (3.0 * s), 0, 1)
    col = np.zeros((bh, bw, 3), np.float32)
    col += np.array([3.0, 3.0, 5.0], np.float32)
    v = yy / bh
    col += (10.0 * smooth(0.55, 1.0, v) * depth)[..., None] * np.array([1.0, 0.8, 0.55], np.float32)   # a faint amber floor glow
    # the cut edge: dark on the top and left (in shadow), a thin light line on the bottom and right
    hm = -3.0 * s * np.sqrt(1.0 - (1.0 - np.clip(-d / (1.6 * s), 0, 1)) ** 2)
    e = env(hm) - ENV_FLAT
    col += np.clip(e, 0, None)[..., None] * 0.36 * (depth < 0.6)[..., None]
    return down(to_img(col, inside), w, h)


class Print:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.im = Image.new("RGBA", (w * PS, h * PS), (255, 255, 255, 0))
        self.d = ImageDraw.Draw(self.im)

    def text(self, xy, s, size, fill=PRINT, track=1.0, anchor="mm", path=FONT_LABEL):
        return tracked(self.d, (xy[0] * PS, xy[1] * PS), s, font(path, size * PS), rgba(fill), track * PS, anchor) / PS

    def line(self, pts, width=2.0, fill=PRINT):
        self.d.line([(x * PS, y * PS) for x, y in pts], fill=rgba(fill), width=max(1, int(round(width * PS))))

    def poly(self, pts, fill=PRINT):
        self.d.polygon([(x * PS, y * PS) for x, y in pts], fill=rgba(fill))

    def rect(self, box, fill=PRINT, radius=0.0):
        b = [v * PS for v in box]
        if radius:
            self.d.rounded_rectangle(b, radius=radius * PS, fill=rgba(fill))
        else:
            self.d.rectangle(b, fill=rgba(fill))

    def ring(self, box, width=2.0, fill=PRINT):
        self.d.ellipse([v * PS for v in box], outline=rgba(fill), width=max(1, int(round(width * PS))))

    def arc(self, box, a0, a1, width=2.0, fill=PRINT):
        self.d.arc([v * PS for v in box], a0, a1, fill=rgba(fill), width=max(1, int(round(width * PS))))

    def paste_mask(self, mask, xy, fill=PRINT):
        """mask: an 'L' image already at print scale."""
        self.im.paste(rgba(fill), (int(round(xy[0] * PS)), int(round(xy[1] * PS))), mask)

    def spine(self, xy, s, size, fill=PRINT, track=4.0, path=FONT_SEMI):
        """Text turned a quarter to the left (it reads bottom to top), centred on xy."""
        fnt = font(path, size * PS)
        total = sum(self.d.textlength(ch, font=fnt) for ch in s) + track * PS * (len(s) - 1)
        asc, desc = fnt.getmetrics()
        m = Image.new("L", (int(total) + 8 * PS, asc + desc + 8 * PS), 0)
        tracked(ImageDraw.Draw(m), (m.width / 2, m.height / 2), s, fnt, 255, track * PS)
        m = m.rotate(90, expand=True, resample=Image.BICUBIC)
        self.im.paste(rgba(fill), (int(round(xy[0] * PS - m.width / 2)), int(round(xy[1] * PS - m.height / 2))), m)

    def flat(self):
        return down(self.im, self.w, self.h)


def polar(cx, cy, r, a):
    """a: degrees clockwise from 12 o'clock."""
    t = math.radians(a)
    return cx + math.sin(t) * r, cy - math.cos(t) * r



FONT_JURA = os.path.join(HERE, "fonts", "Jura-VF.ttf")

# ------------------------------------------------------------------------------------------------------------------
# Parameters: a mirror of src/choruz_params.h (checked against build/params.json)
# ------------------------------------------------------------------------------------------------------------------
PARAMS = ["Level", "Level Mode", "Fx Level", "Level Auto", "Depth", "Depth Auto", "Dynamics", "Dyn Mode", "Auto",
          "Input Level", "Rate", "Rate Auto", "Feedback", "Fb Auto", "Pitch", "Pitch Mode", "On",
          "Shape", "Algorithm", "Auto Mode", "Patch Level", "Patch Rate", "Patch Depth", "Patch Fback",
          "Release", "Ramp", "Center Note", "Set Input Lvl", "Set Center", "Track Tempo", "Ext LFO Rate",
          "Sync MPC", "Sync Div", "Width", "Live Screen", "Input Cal", "Tone Cal",
          "Dyn Input", "Dyn CV", "Pitch Cursor", "Pitch CV", "CV In Level", "CV In Rate", "CV In Depth", "CV In Fback",
          "Wander", "Bit Rot", "Starve", "Leak", "Hum", "Short", "Word", "Bend"]
P = {n: i for i, n in enumerate(PARAMS)}
CHOICES = {"Level Mode": ["In", "Wet", "Mix"], "Dyn Mode": ["Fast", "Rise", "Gate"], "Input Level": ["Inst", "Line", "EU"],
           "Pitch Mode": ["Note", "Tone", "V/Oct"], "Shape": ["Saw", "Sine", "Ramp"], "Algorithm": ["Chorus", "Ensemble", "Flange"],
           "Auto Mode": ["Sum", "Ext", "Alt"], "Patch Level": ["None", "Dyn", "Pitch"], "Patch Rate": ["None", "Dyn", "Pitch"],
           "Patch Depth": ["None", "Dyn", "Pitch"], "Patch Fback": ["None", "Dyn", "Pitch"],
           "Sync Div": ["1/1", "1/2", "1/4", "1/8", "1/16"], "Word": ["Float", "12 bit", "8 bit"]}
BOOLS = ["Auto", "On", "Set Input Lvl", "Set Center", "Track Tempo", "Sync MPC", "Live Screen", "Bend"]
STATUS = {"Dyn Input": 12, "Dyn CV": 12, "Pitch Cursor": 12, "Pitch CV": 11, "CV In Level": 5, "CV In Rate": 5, "CV In Depth": 5, "CV In Fback": 5}


def H(name):
    return "Parameter %d" % P[name]


# ------------------------------------------------------------------------------------------------------------------
# Palette (from the photo, muted: the real face is loud, ours is satin and calm)
# ------------------------------------------------------------------------------------------------------------------
BLACK = (27, 27, 30)              # the textured black powder coat of the towers
CHANNEL = (43, 44, 49)            # the recessed charcoal channel
BLUE = (40, 90, 160)              # the metal-flake panels, calm
FAR_BASE = (15, 17, 24)           # the hidden layer's panel: the same coat a shade darker, a breath of blue
WHITE = (222, 225, 230)           # print: dimmed white
SOFT = (156, 161, 172)
DYN_RED = (214, 64, 52)
PIT_BLUE = (150, 196, 236)
VALUE = (196, 214, 238)           # live values
W, HT = 1280, 628
CHASSIS = os.path.join(HERE, "chassis")     # desk.png: the butcher-block desk (tools/render_desk.py)
MARGIN = 26                                  # wood showing round the deck and the PATCH page's body
GAP = 22                                     # wood between the pedal and the deck
SS = 4                            # hardware supersampling
PS = 3                            # print supersampling

# Geometry (screen pixels). The face is the real pedal's top view: two towers and a recessed channel, 600 x 616
# (0.2.0: "fatter" than 0.1.0's 440, so every knob, jack and switch is bigger and nothing shares a touch area).
FX, FY, FW, FH = 8, 6, 600, 616
LX, RX, CX = FX + 100, FX + 500, FX + 300      # centre line of the left tower, the right tower, the channel
CH0, CH1 = 204, 396                             # the channel's recess, face-local x
BIG, MID, MINI = 72, 56, 40                     # knob skirt diameters (MID: the PATCH page's amount knobs)
MINI_DX = 66                                    # a mini knob stands beside its big knob, on the channel side
ROW = {"top_sw": 10, "legend": 28, "k1": 80, "lab1": 128, "slot1": 148, "k1m": 88, "k2": 218, "lab2": 266, "slot2": 286, "k2m": 226,
       "kd": 386, "labd": 436, "slotd": 455, "sub": 473, "sw": 491, "icon": 510, "icolab": 524, "stomp": 562}
SLOT_W, SLOT_H = 76, 19                         # the value window under a big knob
VAL_W, VAL_H = SLOT_W, SLOT_H
FS = 70                                         # footswitch
STOMP_LBL = 17
# The flat face lies on the desk at 94.8 % (the layout above is drawn at full size, then reduced): FS_K, its corner OX, OY
FS_K = 0.948
OX, OY = 22, 22
OW, OH = int(round(FW * FS_K)), int(round(FH * FS_K))
PX, PY = OX + OW + GAP, MARGIN                  # the hidden layer's panel, beside the face
PW, PH = W - MARGIN - PX, HT - 2 * MARGIN


def sy(v):
    return FY + v


# ------------------------------------------------------------------------------------------------------------------
# Textures
# ------------------------------------------------------------------------------------------------------------------
def mont(size, weight=700):
    f = ImageFont.truetype(FONT_MONT, int(round(size)))
    try:
        f.set_variation_by_axes([weight])
    except Exception:
        pass
    return f


def wrinkle(w, h, seed, base, grain=3.0, relief=1.0, lit=0.0):
    """Fine wrinkle powder coat from above: a height map of two scales of noise, lit from the top left."""
    rng = np.random.default_rng(seed)
    hm = value_noise(w, h, 3, rng) * 1.4 + value_noise(w, h, 7, rng) * 1.0 + rng.random((h, w)).astype(np.float32) * 0.5
    hm = blur_f(hm, 0.6) * relief
    nx, ny, nz = normals(hm * 1.6)
    key = np.clip(-nx * 0.55 - ny * 0.62, -1.0, 1.0)
    shade = 1.0 + 0.10 * key + lit
    col = np.empty((h, w, 3), np.float32)
    for i in range(3):
        col[..., i] = base[i] * shade
    col += ((rng.random((h, w)).astype(np.float32) - 0.5) * grain)[..., None]
    return col


def body_box(w, h, radius, seed, base, grain=3.0, bevel=5.0, relief=1.0):
    s = 2
    bw, bh = w * s, h * s
    xx, yy = grid(bw, bh)
    d = sdf_round_box(xx, yy, 0, 0, bw, bh, radius * s)
    col = wrinkle(bw, bh, seed, base, grain, relief)
    t = np.clip(-d / (bevel * s), 0.0, 1.0)
    hm = bevel * s * 0.85 * np.sqrt(1.0 - (1.0 - t) ** 2)
    nx, ny, nz = normals(hm)
    key = np.clip(-nx * 0.55 - ny * 0.62, -1.0, 1.0)
    col += (key * 26.0 * (t < 1.0))[..., None]
    alpha = np.clip(0.5 - d, 0.0, 1.0)
    return down(to_img(col, alpha), w, h)


def mute(rgb, sat=0.78, val=0.92):
    r, g, b = [v / 255.0 for v in rgb]
    mx, mn = max(r, g, b), min(r, g, b)
    gray = (r + g + b) / 3.0
    r, g, b = [gray + (v - gray) * sat for v in (r, g, b)]
    return tuple(int(round(v * val * 255)) for v in (r, g, b))


def flake_panel(w, h, seed, poly, base=BLUE):
    """A metal-flake panel: fine grain, a few fine sparkles, calm. poly = polygon in panel pixels (the panel's outline)."""
    s = 2
    pw, ph = w * s, h * s
    rng = np.random.default_rng(seed)
    cloud = value_noise(pw, ph, 120 * s, rng)
    grain = rng.random((ph, pw)).astype(np.float32)
    grain = blur_f(grain, 0.55)
    sp = (rng.random((ph, pw)) < 0.035).astype(np.float32) * rng.random((ph, pw)).astype(np.float32)
    sp = blur_f(sp, 0.5) * 6.0
    col = np.empty((ph, pw, 3), np.float32)
    shade = 1.0 + 0.10 * (cloud - 0.5) + 0.06 * (np.linspace(0, 1, ph)[:, None] - 0.5)
    for i in range(3):
        col[..., i] = base[i] * shade
    col += ((grain - 0.5) * 20.0)[..., None] * np.array([0.7, 0.85, 1.2], np.float32)
    col += (sp * 38.0)[..., None] * np.array([0.8, 0.9, 1.0], np.float32)
    m = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(m).polygon([(x * s, y * s) for x, y in poly], fill=255)
    m = m.filter(ImageFilter.GaussianBlur(0.6))
    return down(to_img(col, np.asarray(m, np.float32) / 255.0), w, h)


# ------------------------------------------------------------------------------------------------------------------
# The knob: a knurled skirt, a dished black cap, a white wedge on the skirt (the film strip)
# ------------------------------------------------------------------------------------------------------------------
def choir_knob(skirt_d, blue=0.0, seed=7):
    """The knob without its pointer, with its shadow on the coat. skirt_d: the skirt's diameter. The cap is 64 % of it.
    blue: how much of the panel's blue shows in the skirt (the knobs on the flake panels)."""
    side = int(skirt_d * 1.3) // 2 * 2
    big = side * SS
    c = big / 2.0
    rs = skirt_d * SS / 2.0
    rc = rs * 0.78
    xx, yy = grid(big, big)
    dx, dy = xx - c, yy - c
    r = np.hypot(dx, dy)
    ang = np.arctan2(dx, -dy)
    # skirt: knurled teeth, lit from the top left; a glossy black rim ring at the cap's edge
    teeth = 0.5 + 0.5 * np.cos(ang * 48.0)
    lightk = 0.5 + 0.5 * np.cos(ang - math.radians(-50))
    sk = (26.0 + 62.0 * lightk ** 1.5 * (0.35 + 0.65 * teeth))[..., None] * np.array([1.0, 1.0, 1.04], np.float32)
    sk += (blue * (14.0 + 40.0 * lightk ** 1.2 * teeth))[..., None] * np.array([0.30, 0.60, 1.2], np.float32)
    sk *= (1.0 - 0.45 * smooth(0.82, 1.0, r / rs))[..., None]
    # the cap: a shallow dish of matte black with a fine grain, a glossy ring at its edge
    rng = np.random.default_rng(seed)
    gr = blur_f(rng.random((big, big)).astype(np.float32), 0.7) - 0.5
    dish = 14.0 + 7.0 * (r / rc) ** 2 + gr * 9.0
    dish += 20.0 * np.exp(-((dx + 0.38 * rc) ** 2 + (dy + 0.4 * rc) ** 2) / (0.5 * rc) ** 2)
    ring = (smooth(rc * 0.80, rc * 0.93, r) * smooth(rc * 1.0, rc * 0.95, r))
    rim_light = 0.5 + 0.5 * np.cos(ang - math.radians(-50))
    cap = (dish + ring * (24.0 + 80.0 * rim_light ** 3))[..., None] * np.array([1.0, 1.0, 1.05], np.float32)
    a_cap = np.clip((rc - r) + 0.5, 0.0, 1.0)[..., None]
    gap = smooth(rc + 0.04 * rs, rc, r)[..., None]
    col = sk * (1.0 - 0.55 * gap) * (1.0 - a_cap) + cap * a_cap
    a_body = np.clip((rs - r) + 0.5, 0.0, 1.0)
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    im.alpha_composite(soft_blob(big, c + 0.10 * rs, c + 0.26 * rs, rs * 1.02, rs * 1.02, 160, 0.16 * rs))
    im.alpha_composite(soft_blob(big, c + 0.03 * rs, c + 0.06 * rs, rs * 1.03, rs * 1.03, 150, 0.05 * rs))
    im.alpha_composite(to_img(col, a_body))
    return down(im, side, side), side


def pointer_strip(skirt_d, frames=127, sweep=300.0):
    """The film strip: only the white wedge on the skirt (the knob itself is in the page)."""
    size = skirt_d
    big = size * SS
    c = big / 2.0
    rs = big / 2.0
    strip = Image.new("RGBA", (size, size * frames), (255, 255, 255, 0))
    for fi in range(frames):
        t = fi / (frames - 1)
        a = math.radians(-90 - sweep / 2 + sweep * t)
        ux, uy = math.cos(a), math.sin(a)
        px_, py_ = -uy, ux
        r0, r1 = rs * 0.70, rs * 0.99
        w0, w1 = rs * 0.055, rs * 0.075
        pts = [(c + ux * r0 + px_ * w0, c + uy * r0 + py_ * w0), (c + ux * r1 + px_ * w1, c + uy * r1 + py_ * w1),
               (c + ux * r1 - px_ * w1, c + uy * r1 - py_ * w1), (c + ux * r0 - px_ * w0, c + uy * r0 - py_ * w0)]
        sh = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        ImageDraw.Draw(sh).polygon([(x + SS * 0.6, y + SS * 0.9) for x, y in pts], fill=(0, 0, 0, 130))
        im = sh.filter(ImageFilter.GaussianBlur(SS * 0.7))
        ImageDraw.Draw(im).polygon(pts, fill=(236, 238, 240, 255))
        strip.paste(down(im, size, size), (0, fi * size))
    return strip


# ------------------------------------------------------------------------------------------------------------------
# Small hardware: switch levers, jacks, LED windows, bars, cables
# ------------------------------------------------------------------------------------------------------------------
def lever(w, h, on):
    """The slide switch's lever in one zone: a black block with ridges and a lit edge (transparent when off)."""
    im = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
    if not on:
        return down(im, w, h)
    d = ImageDraw.Draw(im)
    bw, bh = int(w * 0.66) * SS, int(h * 0.62) * SS
    x0, y0 = (w * SS - bw) // 2, (h * SS - bh) // 2
    d.rounded_rectangle([x0, y0 + SS, x0 + bw, y0 + bh + SS], radius=2 * SS, fill=(0, 0, 0, 150))
    d.rounded_rectangle([x0, y0, x0 + bw, y0 + bh], radius=2 * SS, fill=(30, 31, 35, 255), outline=(98, 100, 108, 255), width=SS)
    for k in range(1, 5):
        x = x0 + bw * k // 5
        d.line([(x, y0 + 2 * SS), (x, y0 + bh - 2 * SS)], fill=(80, 82, 90, 255), width=max(1, SS // 2))
    return down(im, w, h)


def slot_hole(w, h):
    """The dark slot a slide switch runs in."""
    im = Image.new("RGBA", (w * SS, h * SS), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, w * SS - 1, h * SS - 1], radius=3 * SS, fill=(6, 6, 8, 255), outline=(70, 72, 80, 255), width=SS)
    return down(im, w, h)


def jack_img(size=34, outline=False):
    """A 6.35 mm socket from above: a black nut, a bright rim, a dark olive hole with a glint."""
    big = size * SS
    c = big / 2.0
    xx, yy = grid(big, big)
    r = np.hypot(xx - c, yy - c)
    rr = size * SS * 0.5
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    im.alpha_composite(soft_blob(big, c + SS, c + 1.6 * SS, rr * 0.80, rr * 0.80, 190, SS * 1.5))
    ang = np.arctan2(yy - c, xx - c)
    nut = (12.0 + 26.0 * np.clip(np.cos(ang + 2.3), 0, 1) * smooth(0.55, 0.80, r / rr))[..., None] * np.array([1.0, 1.0, 1.05], np.float32)
    rim = (smooth(0.46, 0.50, r / rr) * smooth(0.60, 0.54, r / rr) * (70.0 + 80.0 * np.clip(np.cos(ang + 2.3), 0, 1)))[..., None]
    hole = (r / rr < 0.46)[..., None]
    col = np.where(hole, np.array([10.0, 16.0, 12.0], np.float32), nut + rim)
    col = np.where(((r / rr > 0.18) & (r / rr < 0.30) & (ang > 0.6) & (ang < 1.9))[..., None] & hole, np.array([48.0, 70.0, 56.0], np.float32), col)
    im.alpha_composite(to_img(col, np.clip((rr * 0.74 - r) + 0.5, 0, 1)))
    d = ImageDraw.Draw(im)
    if outline:
        d.ellipse([c - rr * 0.94, c - rr * 0.94, c + rr * 0.94, c + rr * 0.94], outline=(214, 217, 222, 235), width=int(SS * 1.1))
    return down(im, size, size)


def led_square(size, rgb, lit, glow=True):
    """A square LED window: dark glass when off, a soft bright square (with its halo) when on."""
    big = size * SS
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    m = int(big * 0.18)
    if lit > 0.02:
        if glow:
            halo = Image.new("RGBA", (big, big), (0, 0, 0, 0))
            ImageDraw.Draw(halo).rounded_rectangle([m // 2, m // 2, big - m // 2, big - m // 2], radius=2 * SS, fill=rgba(rgb, int(150 * lit)))
            im.alpha_composite(halo.filter(ImageFilter.GaussianBlur(big * 0.14)))
        d.rounded_rectangle([m, m, big - m, big - m], radius=2 * SS, fill=rgba(mix((18, 18, 22), rgb, min(1.0, 0.35 + 0.65 * lit)), 255))
        hi = mix(rgb, (255, 255, 255), 0.55)
        d.rounded_rectangle([m + SS, m + SS, big - m - SS, big - m - SS], radius=SS, fill=rgba(mix(rgb, hi, 0.45 * lit), int(255 * min(1.0, 0.5 + lit))))
    else:
        d.rounded_rectangle([m, m, big - m, big - m], radius=2 * SS, fill=(14, 14, 18, 255), outline=(52, 54, 62, 255), width=SS)
    return down(im, size, size)


def white_led(size, on):
    return led_square(size, (206, 226, 255), 1.0 if on else 0.0)


# --- the live LED bars -------------------------------------------------------------------------------------------
# Two sizes: the face's (20 x 100) and the PATCH page's tracker modules' (BIGBAR). BAR_SIZE is switched while a set
# of strips is drawn (bar_set()).
BAR_W, BAR_H, SEG_N = 20, 100, 11
BIGBAR = (26, 236)
BAR_SIZE = [BAR_W, BAR_H]


def seg_h():
    return BAR_SIZE[1] * 0.07


def seg_y(i):
    """Top of segment i (0 = the bottom one) inside a bar image."""
    bh = BAR_SIZE[1]
    pitch = (bh - 8 - seg_h()) / (SEG_N - 1)
    return bh - 4 - seg_h() - i * pitch


def bar_back():
    """The bar's dark glass, with eleven unlit segments."""
    s = SS
    bw, bh = BAR_SIZE
    sh_ = seg_h()
    im = Image.new("RGBA", (bw * s, bh * s), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, bw * s - 1, bh * s - 1], radius=4 * s, fill=(8, 9, 12, 255), outline=(60, 62, 70, 255), width=s)
    for i in range(SEG_N):
        y = seg_y(i) * s
        d.rounded_rectangle([4 * s, y, (bw - 4) * s, y + sh_ * s], radius=2 * s, fill=(26, 28, 34, 255))
    return down(im, bw, bh)


def bar_frame(lit, colour_of, glow=0.5):
    """lit: dict segment -> (rgb, strength 0..1). Returns the RGBA layer for those segments."""
    s = SS
    bw, bh = BAR_SIZE
    sh_ = seg_h()
    im = Image.new("RGBA", (bw * s, bh * s), (0, 0, 0, 0))
    gl = Image.new("RGBA", (bw * s, bh * s), (0, 0, 0, 0))
    for i, (rgb, k) in lit.items():
        y = seg_y(i) * s
        gd = ImageDraw.Draw(gl)
        gd.rounded_rectangle([2 * s, y - 1 * s, (bw - 2) * s, y + (sh_ + 1) * s], radius=3 * s, fill=rgba(rgb, int(120 * k * glow * 2)))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle([4 * s, y, (bw - 4) * s, y + sh_ * s], radius=2 * s, fill=rgba(mix((40, 40, 46), rgb, min(1.0, 0.25 + 0.85 * k)), 255))
        d.rounded_rectangle([5 * s, y + 1 * s, (bw - 5) * s, y + (sh_ * 0.45) * s], radius=1 * s, fill=rgba(mix(rgb, (255, 255, 255), 0.5), int(150 * k)))
    out = Image.alpha_composite(gl.filter(ImageFilter.GaussianBlur(2.4 * s)), im)
    return down(out, bw, bh)


def bar_set(size):
    """Every bar strip at one size: {suffix: (image, frames)}."""
    old = list(BAR_SIZE)
    BAR_SIZE[:] = list(size)
    out = {"dyn_in": (dyn_in_strip(), 12), "thresh": (thresh_strip(), 11), "pit_knob": (thresh_strip((120, 170, 240)), 11),
           "dyn_cv": (dyn_cv_strip(), 12), "pit_cur": (pit_cur_strip(), 12), "pit_cv": (pit_cv_strip(), 11), "back": (bar_back(), 1)}
    BAR_SIZE[:] = old
    return out


WHITE_LED = (236, 240, 248)
THRESH = (255, 214, 120)


def strip_of(frames):
    h = frames[0].height
    s = Image.new("RGBA", (frames[0].width, h * len(frames)), (0, 0, 0, 0))
    for i, f in enumerate(frames):
        s.paste(f, (0, i * h))
    return s


def dyn_in_strip():          # 12 frames: 0..11 white segments filled from the bottom
    return strip_of([bar_frame({i: (WHITE_LED, 0.85) for i in range(n)}, None, 0.35) for n in range(12)])


def dyn_cv_strip():          # 12 frames: 0 none, k = one red segment at k - 1 and a dim trail below it
    fr = []
    for k in range(12):
        lit = {}
        if k:
            lit[k - 1] = (DYN_RED, 1.0)
            if k > 1:
                lit[k - 2] = (DYN_RED, 0.30)
        fr.append(bar_frame(lit, None, 0.7))
    return strip_of(fr)


def thresh_strip(rgb=None):  # 11 frames: one marker segment (amber: the DYN threshold; blue: the PITCH knob)
    return strip_of([bar_frame({i: (rgb or THRESH, 1.0)}, None, 0.5) for i in range(SEG_N)])


def pit_cur_strip():         # 12 frames: the white cursor at segment 0..10, 11 = off
    fr = [bar_frame({i: (WHITE_LED, 1.0)}, None, 0.6) for i in range(SEG_N)]
    fr.append(bar_frame({}, None))
    return strip_of(fr)


def pit_cv_strip():          # 11 frames: signed CV, segment 5 is the centre: blue below, red above
    fr = []
    for k in range(SEG_N):
        lit = {}
        if k > 5:
            for i in range(6, k + 1):
                lit[i] = (DYN_RED, 0.40 + 0.60 * (i - 5) / 5.0)
        elif k < 5:
            for i in range(k, 5):
                lit[i] = (PIT_BLUE, 0.40 + 0.60 * (5 - i) / 5.0)
        fr.append(bar_frame(lit, None, 0.6))
    return strip_of(fr)


def cv_led_strip():          # 5 frames: strong blue, soft blue, off, soft red, strong red
    sz = 14
    spec = [((90, 150, 255), 1.0), ((90, 150, 255), 0.45), ((90, 150, 255), 0.0), ((240, 70, 50), 0.45), ((240, 70, 50), 1.0)]
    return strip_of([led_square(sz, rgb, k) for rgb, k in spec])


def out_led_dyn_strip():     # 12 frames bound to Dyn CV: off, then red growing
    sz = 14
    return strip_of([led_square(sz, (240, 70, 50), 0.0 if k == 0 else min(1.0, 0.35 + 0.65 * k / 11.0)) for k in range(12)])


def out_led_pit_strip():     # 11 frames bound to Pitch CV: blue below, off at the centre, red above
    sz = 14
    fr = []
    for k in range(11):
        if k > 5:
            fr.append(led_square(sz, (240, 70, 50), min(1.0, 0.35 + 0.65 * (k - 5) / 5.0)))
        elif k < 5:
            fr.append(led_square(sz, (110, 168, 255), min(1.0, 0.35 + 0.65 * (5 - k) / 5.0)))
        else:
            fr.append(led_square(sz, (255, 255, 255), 0.0))
    return strip_of(fr)


# --- cables ---------------------------------------------------------------------------------------------------------
CAB = (FX + CH0 + 2, FY + 140, CH1 - CH0 - 4, 252)   # the face patch bay's region on the screen: x, y, w, h


def bezier(p0, p1, p2, p3, n=60):
    pts = []
    for i in range(n + 1):
        t = i / n
        a, b, c, d = (1 - t) ** 3, 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t * t, t ** 3
        pts.append((a * p0[0] + b * p1[0] + c * p2[0] + d * p3[0], a * p0[1] + b * p1[1] + c * p2[1] + d * p3[1]))
    return pts


def plug(im, cx, cy, collar, rad=14):
    """A chrome plug seen from above on a jack, its collar ring in the tracker's colour."""
    s = SS
    d = ImageDraw.Draw(im)
    r = rad * s
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse([cx - r + 2 * s, cy - r + 4 * s, cx + r + 2 * s, cy + r + 4 * s], fill=(0, 0, 0, 170))
    im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(2.4 * s)))
    d = ImageDraw.Draw(im)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(176, 178, 184, 255), outline=(236, 238, 242, 255), width=int(1.4 * s))
    d.ellipse([cx - r * 0.82, cy - r * 0.82, cx + r * 0.82, cy + r * 0.82], outline=rgba(collar, 255), width=int(2.6 * s))
    d.ellipse([cx - r * 0.58, cy - r * 0.58, cx + r * 0.58, cy + r * 0.58], fill=(132, 134, 140, 255), outline=(96, 98, 104, 255), width=s)
    d.ellipse([cx - r * 0.44, cy - r * 0.50, cx + r * 0.10, cy - r * 0.04], fill=(214, 216, 222, 150))


def cable_frame(w, h, jin, jout, collar, left_in, left_out, bulge=46, plug_r=14, thick=9.0, ctrl=None):
    """One cable between an output jack and an input jack, in the region's own pixels (jin, jout in region pixels).
    ctrl: the two bezier control points (region pixels), to draw a chosen curve."""
    s = SS
    im = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0))
    xi, yi = jin[0] * s, jin[1] * s
    xo, yo = jout[0] * s, jout[1] * s
    bi = (-1 if left_in else 1) * bulge * s
    bo = (-1 if left_out else 1) * bulge * s
    if ctrl:
        p1, p2 = (ctrl[0][0] * s, ctrl[0][1] * s), (ctrl[1][0] * s, ctrl[1][1] * s)
    elif left_in == left_out:
        p1, p2 = (xo + bo, yo - 30 * s), (xi + bi, yi + 36 * s)
    else:
        p1, p2 = (xo + (30 if left_out else -30) * s, yo - 50 * s), (xi + (-30 if left_in else 30) * s, yi + 50 * s)
    pts = bezier((xo, yo), p1, p2, (xi, yi), 80)
    sh = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh).line([(x + 2 * s, y + 4 * s) for x, y in pts], fill=(0, 0, 0, 150), width=int(thick * s), joint="curve")
    im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(2.6 * s)))
    d = ImageDraw.Draw(im)
    d.line(pts, fill=(78, 80, 92, 255), width=int(thick * s), joint="curve")
    d.line(pts, fill=(128, 130, 144, 255), width=int(thick * 0.82 * s), joint="curve")
    # the braid: short diagonal strokes along the cable
    for k in range(0, len(pts) - 1, 1):
        (x0, y0), (x1, y1) = pts[k], pts[k + 1]
        dx, dy = x1 - x0, y1 - y0
        ln = math.hypot(dx, dy) or 1.0
        nx, ny = -dy / ln, dx / ln
        if k % 2 == 0:
            d.line([(x0 - nx * 3.0 * s, y0 - ny * 3.0 * s), (x0 + nx * 3.0 * s + dx * 0.9, y0 + ny * 3.0 * s + dy * 0.9)], fill=(168, 170, 184, 255), width=max(1, int(1.5 * s)))
        else:
            d.line([(x0 + nx * 3.0 * s, y0 + ny * 3.0 * s), (x0 - nx * 3.0 * s + dx * 0.9, y0 - ny * 3.0 * s + dy * 0.9)], fill=(100, 102, 116, 255), width=max(1, int(1.2 * s)))
    plug(im, xo, yo, collar, plug_r)
    plug(im, xi, yi, collar, plug_r)
    return down(im, w, h)


# ------------------------------------------------------------------------------------------------------------------
# Face layout tables (face-local x, y; screen = + FX, FY)
# ------------------------------------------------------------------------------------------------------------------
_C = CX - FX                                     # the channel's centre, face-local
JIN = {"Level": (_C - 44, 176), "Rate": (_C + 44, 176), "Depth": (_C - 44, 238), "Fback": (_C + 44, 238)}
JOUT = {"dyn1": (_C - 44, 304), "pit1": (_C + 44, 304), "dyn2": (_C - 44, 364), "pit2": (_C + 44, 364)}
IN_NAMES = ("Level", "Rate", "Depth", "Fback")
IN_OUT = {"Level": 1, "Rate": 1, "Depth": 2, "Fback": 2}        # which pair of output jacks each input's cable comes from
JACK_IN, JACK_OUT = 40, 44
BAR_X = (CX - 52, CX + 52)
BAR_Y = FY + 440
TAP = 50                                          # the touch cell round a face IN jack


def bg_face(alt):
    """The pedal's top view: black towers, the recessed charcoal channel, the two flake panels."""
    im = Image.new("RGBA", (W, HT), (0, 0, 0, 0))
    body = body_box(FW, FH, 18, 3, BLACK, grain=3.0, bevel=6.0, relief=1.0)
    im.alpha_composite(body, (FX, FY))
    # the channel: recessed, lighter charcoal wrinkle, shadowed by the towers' inner edges
    cx0, cy0, cx1, cy1 = CH0, 20, CH1, 606
    cw, ch = cx1 - cx0, cy1 - cy0
    xx, yy = grid(cw, ch)
    chan = wrinkle(cw, ch, 9, CHANNEL, grain=3.4, relief=1.1)
    sh = 1.0 - 0.55 * smooth(14, 0, xx) - 0.25 * smooth(8, 0, yy) - 0.10 * smooth(cw - 10, cw, xx)
    chan *= sh[..., None]
    d = sdf_round_box(xx, yy, 0, 0, cw, ch, 5)
    chan_im = to_img(chan, np.clip(0.5 - d, 0, 1))
    # the channel's rim (a thin lit edge on the bottom and right, dark on the top and left)
    im.alpha_composite(chan_im, (FX + cx0, FY + cy0))
    dr = ImageDraw.Draw(im)
    dr.line([(FX + cx0 - 1, FY + cy0), (FX + cx0 - 1, FY + cy1)], fill=(8, 8, 10, 255), width=2)
    dr.line([(FX + cx1 + 1, FY + cy0), (FX + cx1 + 1, FY + cy1)], fill=(60, 62, 68, 255), width=1)
    dr.line([(FX + cx0, FY + cy1 + 1), (FX + cx1, FY + cy1 + 1)], fill=(64, 66, 72, 255), width=1)
    # the flake panels: lower edge cut on a diagonal, higher on the outside
    pl = [(12, 26), (188, 26), (188, 360), (12, 306)]
    pr = [(FW - x, y) for x, y in pl]
    for pts, ox in ((pl, 0), (pr, 0)):
        xs = [p[0] for p in pts]
        x0, x1 = min(xs), max(xs)
        pan = flake_panel(x1 - x0 + 2, 366, 41 + x0, [(x - x0 + 1, y) for x, y in pts], base=mute(BLUE, 0.8, 0.96))
        # rounded top corners: knock them out
        pim = Image.new("RGBA", (W, HT), (0, 0, 0, 0))
        pim.alpha_composite(pan, (FX + x0 - 1, FY))
        edge = Image.new("RGBA", (W, HT), (0, 0, 0, 0))
        ImageDraw.Draw(edge).line([(FX + x, FY + y) for x, y in pts] + [(FX + pts[0][0], FY + pts[0][1])], fill=(8, 12, 22, 200), width=2)
        im.alpha_composite(pim)
        im.alpha_composite(edge)
    return im


# ------------------------------------------------------------------------------------------------------------------
# Print
# ------------------------------------------------------------------------------------------------------------------
def mtxt(p, xy, s, size, fill=WHITE, track=0.6, weight=700, anchor="mm"):
    fnt = mont(size * PS, weight)
    return tracked(p.d, (xy[0] * PS, xy[1] * PS), s, fnt, rgba(fill), track * PS, anchor) / PS


def wave_icon(p, cx, cy, shape, w=18, h=10, fill=WHITE, lw=1.6):
    pts = []
    n = 40
    for i in range(n + 1):
        t = i / n
        if shape == "saw":
            v = (2 * t - 1) if t < 0.99 else None
            y = cy + h / 2 - (t) * h
            pts.append((cx - w / 2 + t * w, y))
            if i == n:
                pts.append((cx + w / 2, cy + h / 2))
        elif shape == "ramp":
            pts.append((cx - w / 2 + t * w, cy - h / 2 + t * h))
            if i == n:
                pts.append((cx + w / 2, cy - h / 2))
        else:
            pts.append((cx - w / 2 + t * w, cy - math.sin(t * 2 * math.pi) * h / 2))
    p.line(pts, width=lw, fill=fill)


def icon_decay(p, cx, cy, fill=WHITE):      # FAST: a sharp rise, then a falling curve
    pts = [(cx - 9, cy + 5), (cx - 9, cy - 5)] + [(cx - 9 + k * 1.2, cy - 5 + 10 * (1 - math.exp(-k / 6.0))) for k in range(1, 16)]
    p.line(pts, width=1.7, fill=fill)


def icon_rise(p, cx, cy, fill=WHITE):       # RISE: a slow ramp up and a sharp fall
    p.line([(cx - 9, cy + 5), (cx + 5, cy - 5), (cx + 5, cy + 5), (cx + 9, cy + 5)], width=1.7, fill=fill)


def icon_gate(p, cx, cy, fill=WHITE):       # GATE: a square pulse
    p.line([(cx - 10, cy + 5), (cx - 5, cy + 5), (cx - 5, cy - 5), (cx + 3, cy - 5), (cx + 3, cy + 5), (cx + 10, cy + 5)], width=1.7, fill=fill)


def icon_note(p, cx, cy, fill=WHITE):       # NOTE: a circle crossed by a line
    p.ring([cx - 6, cy - 6, cx + 6, cy + 6], width=1.5, fill=fill)
    p.line([(cx - 9, cy), (cx + 9, cy)], width=1.5, fill=fill)


def icon_tone(p, cx, cy, fill=WHITE):       # TONE: a half-filled circle
    p.ring([cx - 6, cy - 6, cx + 6, cy + 6], width=1.5, fill=fill)
    p.d.pieslice([(cx - 6) * PS, (cy - 6) * PS, (cx + 6) * PS, (cy + 6) * PS], 270, 450, fill=rgba(fill))


def icon_volt(p, cx, cy, fill=WHITE):       # V/OCT: a circle with a V in it
    p.ring([cx - 6, cy - 6, cx + 6, cy + 6], width=1.5, fill=fill)
    p.line([(cx - 3, cy - 3), (cx, cy + 3), (cx + 3, cy - 3)], width=1.4, fill=fill)


def bird_glyph(p, cx, cy, fill=WHITE, k=1.0, lw=1.5):
    """Our mark where the maker's glyph sits: a mockingbird perched on a microphone stand, in thin white line.
    (cx, cy) = the middle of the glyph, about 44 x 80 at k = 1."""
    def T(x, y):
        return (cx + (x - 30) * k, cy + (y - 45) * k)
    # the stand: a pole, a tripod foot, the mic clip and capsule
    p.line([T(30, 40), T(30, 84)], width=lw, fill=fill)
    for a in (T(14, 90), T(46, 90), T(30, 92)):
        p.line([T(30, 80), a], width=lw, fill=fill)
    p.ring([cx + (22 - 30) * k, cy + (28 - 45) * k, cx + (38 - 30) * k, cy + (46 - 45) * k], width=lw, fill=fill)
    for yy in (33, 37, 41):
        p.line([T(23.5, yy), T(36.5, yy)], width=lw * 0.6, fill=fill)
    # the bird on top: body, head, beak, eye, wing, a long tail, two legs
    p.ring([cx + (22 - 30) * k, cy + (8 - 45) * k, cx + (48 - 30) * k, cy + (26 - 45) * k], width=lw, fill=fill)       # body
    p.ring([cx + (43 - 30) * k, cy + (4 - 45) * k, cx + (54 - 30) * k, cy + (15 - 45) * k], width=lw, fill=fill)       # head
    p.line([T(53.5, 8), T(60, 10), T(53.5, 12)], width=lw, fill=fill)                                                    # beak
    p.d.ellipse([(cx + (49 - 30) * k - 1.0) * PS, (cy + (8 - 45) * k - 1.0) * PS, (cx + (49 - 30) * k + 1.0) * PS, (cy + (8 - 45) * k + 1.0) * PS], fill=rgba(fill))
    p.line([T(26, 15), T(34, 22), T(42, 18)], width=lw * 0.8, fill=fill)                                                 # wing
    p.line([T(23, 14), T(4, 6), T(2, 10), T(22, 19)], width=lw, fill=fill)                                              # tail
    p.line([T(4, 6), T(-2, 2)], width=lw * 0.8, fill=fill)
    p.line([T(32, 26), T(31, 30)], width=lw, fill=fill)
    p.line([T(38, 26), T(37, 30)], width=lw, fill=fill)


def crate_pix(p, x, y, px=2.0, fill=WHITE):
    rows = ["..#.#.#.#..", "..#.#.#.#..", ".#########.", ".#.......#.", ".#..###..#.", ".#.......#.",
            ".#########.", ".#.......#.", ".#########.", ".#.......#.", ".#########."]
    for j, row in enumerate(rows):
        for i, ch in enumerate(row):
            if ch == "#":
                p.rect([x + i * px, y + j * px, x + (i + 1) * px, y + (j + 1) * px], fill=fill)


def vtext(p, xy, s, size, fill=WHITE, track=1.0, weight=700, direction=90):
    """Text turned a quarter (direction 90 reads bottom to top, -90 top to bottom), centred on xy."""
    fnt = mont(size * PS, weight)
    total = sum(p.d.textlength(ch, font=fnt) for ch in s) + track * PS * (len(s) - 1)
    asc, desc = fnt.getmetrics()
    m = Image.new("L", (int(total) + 8 * PS, asc + desc + 8 * PS), 0)
    tracked(ImageDraw.Draw(m), (m.width / 2, m.height / 2), s, fnt, 255, track * PS)
    m = m.rotate(direction, expand=True, resample=Image.BICUBIC)
    p.im.paste(rgba(fill), (int(round(xy[0] * PS - m.width / 2)), int(round(xy[1] * PS - m.height / 2))), m)


def tower_print(p, cx, kind):
    """The print of one tower. kind: 'L' (LEVEL / DEPTH / DYNAMICS) or 'R' (RATE / FEEDBACK / PITCH)."""
    names = ("LEVEL", "DEPTH", "DYNAMICS") if kind == "L" else ("RATE", "FEEDBACK", "PITCH")
    legend = ("IN", "WET", "MIX") if kind == "L" else ("INST", "LINE", "EU")
    for k, t in enumerate(legend):
        mtxt(p, (cx + (k - 1) * 40, sy(ROW["legend"])), t, 13, WHITE, track=0.5)
    mtxt(p, (cx, sy(ROW["lab1"])), names[0], 19, WHITE, track=0.3, weight=800)
    mtxt(p, (cx, sy(ROW["lab2"])), names[1], 19, WHITE, track=0.3, weight=800)
    mtxt(p, (cx, sy(ROW["labd"])), names[2], 18, WHITE, track=0.2, weight=800)
    # the mini knobs: a small "CV" over each (the attenuverter for the patched CV)
    mx = cx + (MINI_DX if kind == "L" else -MINI_DX)
    for r in ("k1m", "k2m"):
        p.text((mx, sy(ROW[r]) - MINI // 2 - 8), "CV", 11, SOFT, track=0.8, path=FONT_SEMI)
    # the black section: the centre detent mark and the minus / plus round the big knob
    p.line([(cx - 6, sy(ROW["kd"] - 44)), (cx + 6, sy(ROW["kd"] - 44))], width=1.8, fill=WHITE)
    p.line([(cx - 6, sy(ROW["kd"] - 40)), (cx + 6, sy(ROW["kd"] - 40))], width=1.8, fill=WHITE)
    p.line([(cx - 62, sy(ROW["kd"] + 20)), (cx - 50, sy(ROW["kd"] + 20))], width=2.0, fill=WHITE)
    p.line([(cx + 50, sy(ROW["kd"] + 20)), (cx + 62, sy(ROW["kd"] + 20))], width=2.0, fill=WHITE)
    p.line([(cx + 56, sy(ROW["kd"] + 14)), (cx + 56, sy(ROW["kd"] + 26))], width=2.0, fill=WHITE)
    sub = "AUTO + DYN = RELEASE" if kind == "L" else "ON + PITCH = RAMP"
    p.text((cx, sy(ROW["sub"])), sub, 13, SOFT, track=0.1, path=FONT_SEMI)
    if kind == "L":
        for k, (ic, lab) in enumerate(((icon_decay, "FAST"), (icon_rise, "RISE"), (icon_gate, "GATE"))):
            x = cx + (k - 1) * 44
            ic(p, x, sy(ROW["icon"]))
            p.text((x, sy(ROW["icolab"])), lab, 14, WHITE, track=0.3, path=FONT_SEMI)
    else:
        for k, (ic, lab) in enumerate(((icon_note, "NOTE"), (icon_tone, "TONE"), (icon_volt, "V/OCT"))):
            x = cx + (k - 1) * 44
            ic(p, x, sy(ROW["icon"]))
            p.text((x, sy(ROW["icolab"])), lab, 14, WHITE, track=0.3, path=FONT_SEMI)


def channel_print(p):
    # the wordmark: ours, in the face's bold humanist caps where AUTO CHORUS stands
    mtxt(p, (CX, sy(50)), "CHORUZ", 34, (206, 210, 218), track=2.0, weight=800)
    # SHAPE: three wave icons over the switch, its name under
    for k, sh in enumerate(("saw", "sine", "ramp")):
        wave_icon(p, CX - 46 + (k - 1) * 22, sy(84), sh, w=14, h=9, lw=1.5)
    mtxt(p, (CX - 46, sy(126)), "SHAPE", 13, WHITE, track=0.5)
    # ALGORITHM: CHOR / FLANGE above, ENSEMBLE under
    p.text((CX + 26, sy(84)), "CHOR", 13, WHITE, track=0.1, path=FONT_SEMI)
    p.text((CX + 70, sy(84)), "FLANGE", 13, WHITE, track=0.1, path=FONT_SEMI)
    p.text((CX + 46, sy(126)), "ENSEMBLE", 13, WHITE, track=0.1, path=FONT_SEMI)
    # IN section
    mtxt(p, (CX, sy(207)), "IN", 20, (170, 174, 184), track=1.0, weight=700)
    for nm, (jx, jy) in JIN.items():
        left = jx < _C
        vtext(p, (FX + jx + (-32 if left else 32), sy(jy)), nm.upper(), 13, WHITE, track=0.6, direction=90 if left else -90)
    # OUT section: thin lines round the output jacks, the LEDs outside them
    for x in (CX - 70, CX + 70):
        p.line([(x, sy(276)), (x, sy(392))], width=1.1, fill=SOFT)
    p.line([(CX - 70, sy(276)), (CX - 62, sy(276))], width=1.1, fill=SOFT)
    p.line([(CX + 62, sy(276)), (CX + 70, sy(276))], width=1.1, fill=SOFT)
    mtxt(p, (CX, sy(304)), "1", 18, WHITE, track=0)
    mtxt(p, (CX, sy(334)), "OUT", 18, (206, 210, 218), track=0.5)
    mtxt(p, (CX, sy(364)), "2", 18, WHITE, track=0)
    # EXT switch legends
    mtxt(p, (CX, sy(400)), "EXT", 13, WHITE, track=0.5)
    p.text((CX - 42, sy(432)), "SUM", 14, WHITE, track=0.2, path=FONT_SEMI)
    p.text((CX + 42, sy(432)), "ALT", 14, WHITE, track=0.2, path=FONT_SEMI)
    p.line([(CX - 54, sy(422)), (CX - 54, sy(428)), (CX - 48, sy(428))], width=1.0, fill=SOFT)
    p.line([(CX + 54, sy(422)), (CX + 54, sy(428)), (CX + 48, sy(428))], width=1.0, fill=SOFT)
    vtext(p, (BAR_X[0] - 22, BAR_Y + 30), "DYN", 13, WHITE, track=0.6, direction=90)
    vtext(p, (BAR_X[1] + 22, BAR_Y + 36), "PITCH", 13, WHITE, track=0.6, direction=-90)
    # the glyph between the bars and our name under them
    bird_glyph(p, CX, BAR_Y + 50, WHITE, k=0.74)
    p.text((CX, BAR_Y + 112), "GREASYCRATEZ", 15, (190, 194, 204), track=3.0, path=FONT_SEMI)
    p.text((CX, sy(590)), "HOLD AUTO + ON =", 14, WHITE, track=0.2, path=FONT_SEMI)
    p.text((CX, sy(603)), "TRACK TEMPO", 14, WHITE, track=0.2, path=FONT_SEMI)


def out_led_xy(key, jx, jy):
    """Face-local centre of an OUT jack's LED: beside the jack, outside the printed lines."""
    return (jx - 34, jy) if jx < _C else (jx + 34, jy)


def channel_hardware(im):
    """Jacks, LED windows, the bars' glass and the switch slots, baked into the page."""
    jk = jack_img(JACK_IN)
    jo = jack_img(JACK_OUT, outline=True)
    for nm, (jx, jy) in JIN.items():
        im.alpha_composite(jk, (FX + jx - JACK_IN // 2, FY + jy - JACK_IN // 2))
        im.alpha_composite(led_square(14, (90, 150, 255), 0.0), (FX + jx - 7, FY + jy - 37))
    for nm, (jx, jy) in JOUT.items():
        im.alpha_composite(jo, (FX + jx - JACK_OUT // 2, FY + jy - JACK_OUT // 2))
        lx, ly = out_led_xy(nm, jx, jy)
        im.alpha_composite(led_square(14, (90, 150, 255), 0.0), (FX + lx - 7, FY + ly - 7))
    br = bar_back()
    for bx in BAR_X:
        im.alpha_composite(br, (bx - BAR_W // 2, BAR_Y))
    for sw in switch_defs():
        sl = slot_hole(*sw["slot"])
        im.alpha_composite(sl, (sw["cx"] - sw["slot"][0] // 2, sw["cy"] - sw["slot"][1] // 2))


# switch zones: (name, param, first zone centre x (screen), y (screen), zone width, zone height, n)
SW_Z = 22


def switch_defs():
    d = []
    d.append(dict(param="Level Mode", cx=LX, cy=sy(ROW["top_sw"]), zw=40, zh=24, n=3, slot=(120, 14)))
    d.append(dict(param="Input Level", cx=RX, cy=sy(ROW["top_sw"]), zw=40, zh=24, n=3, slot=(120, 14)))
    d.append(dict(param="Dyn Mode", cx=LX, cy=sy(ROW["sw"]), zw=44, zh=26, n=3, slot=(132, 16)))
    d.append(dict(param="Pitch Mode", cx=RX, cy=sy(ROW["sw"]), zw=44, zh=26, n=3, slot=(132, 16)))
    d.append(dict(param="Shape", cx=CX - 46, cy=sy(104), zw=22, zh=24, n=3, slot=(68, 14)))
    d.append(dict(param="Algorithm", cx=CX + 46, cy=sy(104), zw=24, zh=24, n=3, slot=(74, 14)))
    d.append(dict(param="Auto Mode", cx=CX, cy=sy(416), zw=30, zh=24, n=3, slot=(92, 14)))
    return d




# ------------------------------------------------------------------------------------------------------------------
# Face widgets (screen coordinates)
# ------------------------------------------------------------------------------------------------------------------
STOMP_CY = sy(ROW["stomp"])
LED_Y = sy(572)
VALUE_TXT = (196, 214, 238)


def kn(param, cx, cy, size, vx, vy, vw, blue=0.0, menu=False, top=0, half=0, qlink=True):
    return dict(kind="knob", param=param, cx=cx, cy=cy, size=size, vx=vx, vy=vy, vw=vw, blue=blue, menu=menu, top=top, half=half,
                strip="knob_%d.png" % size, qlink=qlink)


def face_knobs():
    """Big knobs centred in each tower; each mini knob (the CV amount) beside its big knob, on the channel side.
    0.1.0 had the minis under the big knobs and stretched the top knobs' touch cells over the top switches, which
    buried Level Mode and Input Level under them (no touch reached the switches)."""
    wg = []
    for X, side, names in ((LX, 1, ("Fx Level", "Level Auto", "Depth", "Depth Auto", "Dynamics")),
                           (RX, -1, ("Rate", "Rate Auto", "Feedback", "Fb Auto", "Pitch"))):
        mx = X + side * MINI_DX
        wg.append(kn(names[0], X, sy(ROW["k1"]), BIG, X, sy(ROW["slot1"]), SLOT_W, 1.0))
        wg.append(kn(names[1], mx, sy(ROW["k1m"]), MINI, mx, sy(ROW["k1m"]), 0, 1.0))
        wg.append(kn(names[2], X, sy(ROW["k2"]), BIG, X, sy(ROW["slot2"]), SLOT_W, 1.0))
        wg.append(kn(names[3], mx, sy(ROW["k2m"]), MINI, mx, sy(ROW["k2m"]), 0, 1.0))
        wg.append(kn(names[4], X, sy(ROW["kd"]), BIG, X, sy(ROW["slotd"]), SLOT_W, 0.0))
    return wg


def tx(x):
    return OX + (x - FX) * FS_K


def ty(y):
    return OY + (y - FY) * FS_K


def on_desk(wd):
    """A face widget moved and reduced with the face. Small lamps keep their size, jack taps stay 48 px."""
    d = dict(wd)
    k = d["kind"]
    if k in ("knob", "stomp"):
        d["cx"], d["cy"], d["size"] = int(round(tx(d["cx"]))), int(round(ty(d["cy"]))), int(round(d["size"] * FS_K / 2)) * 2
        if k == "knob":
            d["vx"], d["vy"] = int(round(tx(d["vx"]))), int(round(ty(d["vy"])))
            d["vw"] = int(round(d["vw"] * FS_K / 2)) * 2
            d["strip"] = "knob_%d.png" % d["size"]
        return d
    cx, cy = tx(d["x"] + d["w"] / 2.0), ty(d["y"] + d["h"] / 2.0)
    if k == "tap" or (k == "strip" and d["w"] <= 18):
        w, h = (48, 48) if k == "tap" else (d["w"], d["h"])
        d["x"], d["y"], d["w"], d["h"] = int(round(cx - w / 2.0)), int(round(cy - h / 2.0)), w, h
        return d
    x0, y0 = int(round(tx(d["x"]))), int(round(ty(d["y"])))
    d["w"], d["h"] = int(round(tx(d["x"] + d["w"]))) - x0, int(round(ty(d["y"] + d["h"]))) - y0
    d["x"], d["y"] = x0, y0
    if d.get("lever"):                       # a switch zone keeps its full height for the finger
        d["y"], d["h"] = int(round(cy - wd["h"] / 2.0)), wd["h"]
    if d.get("lever"):
        d["img"] = "lever_%dx%d" % (d["w"], d["h"])
    return d


def face_widgets():
    wg = []
    for sw in switch_defs():
        for z in range(sw["n"]):
            x = sw["cx"] + (z - (sw["n"] - 1) / 2.0) * sw["zw"] - sw["zw"] / 2.0
            wg.append(dict(kind="legend", param=sw["param"], idx=z, n=sw["n"], x=int(round(x)), y=sw["cy"] - sw["zh"] // 2,
                           w=sw["zw"], h=sw["zh"], img="lever_%dx%d" % (sw["zw"], sw["zh"]), text="", lever=True))
    wg += face_knobs()
    # LEDs, bars, cables (live pictures bound to status parameters)
    by = BAR_Y
    for bx, layers in ((BAR_X[0], (("Dyn Input", "dyn_in", 12), ("Dynamics", "thresh", 11), ("Dyn CV", "dyn_cv", 12))),
                       (BAR_X[1], (("Pitch", "pit_knob", 11), ("Pitch Cursor", "pit_cur", 12), ("Pitch CV", "pit_cv", 11)))):
        for par, suf, fr in layers:
            wg.append(dict(kind="strip", param=par, x=bx - BAR_W // 2, y=by, w=BAR_W, h=BAR_H, strip="bar_%s.png" % suf, frames=fr))
    for nm, (jx, jy) in JIN.items():
        wg.append(dict(kind="strip", param="CV In " + nm, x=FX + jx - 7, y=FY + jy - 37, w=14, h=14, strip="led_cv.png", frames=5))
    for key, (jx, jy) in JOUT.items():
        par, st, fr = ("Dyn CV", "led_dyn.png", 12) if key.startswith("dyn") else ("Pitch CV", "led_pit.png", 11)
        lx, ly = out_led_xy(key, jx, jy)
        wg.append(dict(kind="strip", param=par, x=FX + lx - 7, y=FY + ly - 7, w=14, h=14, strip=st, frames=fr))
    for nm in IN_NAMES:
        wg.append(dict(kind="strip", param="Patch " + nm, x=CAB[0], y=CAB[1], w=CAB[2], h=CAB[3], strip="cable_%s.png" % nm.lower(), frames=3))
    # the face's IN jacks: double-tap one for a big overlay knob that picks its source (None / Dyn / Pitch).
    # The PATCH page is where you patch by touch; the face shows the cables.
    for nm, (jx, jy) in JIN.items():
        wg.append(dict(kind="tap", param="Patch " + nm, x=FX + jx - TAP // 2, y=FY + jy - TAP // 2, w=TAP, h=TAP))
    wg.append(dict(kind="strip", param="Auto", x=CX - 60 - 9, y=LED_Y - 9, w=18, h=18, strip="led_white.png", frames=2))
    wg.append(dict(kind="strip", param="On", x=CX + 60 - 9, y=LED_Y - 9, w=18, h=18, strip="led_white.png", frames=2))
    wg.append(dict(kind="stomp", param="Auto", cx=LX, cy=STOMP_CY, size=FS, label="AUTO"))
    wg.append(dict(kind="stomp", param="On", cx=RX, cy=STOMP_CY, size=FS, label="ON"))
    return [on_desk(w) for w in wg]


# --- the hidden layer ---------------------------------------------------------------------------------------------
HCOL = (PX + PW // 2 - 216, PX + PW // 2, PX + PW // 2 + 216)
KEY_W, KEY_H = 184, 46
HKN = ((("Release", HCOL[0], 142), ("Ramp", HCOL[0], 286)),
       (("Center Note", HCOL[1], 142), ("Ext LFO Rate", HCOL[1], 286)),
       (("Width", HCOL[2], 142), ("Level", HCOL[2], 274), ("Sync Div", HCOL[2], 406)))
HKEYS = (("Set Input Lvl", HCOL[0], 406, "SET INPUT LEVEL", "PLAY LOUD, THEN LATCH"),
         ("Set Center", HCOL[0], 462, "SET CENTER PITCH", "PLAY ONE NOTE, THEN LATCH"),
         ("Track Tempo", HCOL[1], 406, "TRACK TEMPO", "PLAY IN TIME, THEN LATCH"),
         ("Sync MPC", HCOL[1], 462, "SYNC MPC", "RATE FOLLOWS THE MPC"),
         ("Live Screen", HCOL[2], 508, "LIVE SCREEN (TEST)", "EXPERIMENTAL · BARS MOVE"))
CHIP_W, CHIP_H = 56, 30


def hidden_widgets():
    wg = []
    for col in HKN:
        for nm, cx, cy in col:
            # Sync Div used the menu overlay in 0.1.0: that overlay is blank on MPC 3.10.1 (handbook); a knob overlay now
            wg.append(kn(nm, cx, cy, BIG, cx, cy + 46, SLOT_W, 0.0, top=26))
    for nm, cx, cy, text, note in HKEYS:
        wg.append(dict(kind="pill", param=nm, idx=1, n=1, x=cx - KEY_W // 2, y=cy, w=KEY_W, h=KEY_H,
                       img=nm.lower().replace(" ", "_"), text=text, note=note))
    return wg


def pedal_widgets():
    return face_widgets() + hidden_widgets()


FACE_COLS = [["Fx Level", "Level Auto", "Depth", "Depth Auto"], ["Dynamics", "Dyn Mode", "Auto"],
             ["Rate", "Rate Auto", "Feedback", "Fb Auto"], ["Pitch", "Pitch Mode", "On"]]
HIDDEN_COLS = [["Release", "Ramp", "Set Input Lvl", "Set Center"], ["Center Note", "Ext LFO Rate", "Track Tempo", "Sync MPC"],
               ["Width", "Level", "Sync Div", "Live Screen"]]


def hidden_print(p):
    pc = PX + PW // 2
    mtxt(p, (pc, PY + 19), "THE HIDDEN LAYER", 20, (176, 184, 200), track=2.0, weight=700)
    p.text((pc, PY + 37), "WHAT THE PEDAL DOES WITH A HOLD, AND WHAT THIS PLUGIN ADDS", 14, (110, 118, 134), track=0.5, path=FONT_SEMI)
    for col in HKN:
        for nm, cx, cy in col:
            mtxt(p, (cx, cy - 46), nm.upper().replace("EXT LFO RATE", "EXT LFO"), 15, (200, 206, 218), track=0.5)
    notes = {"Release": "AUTO + DYN", "Ramp": "ON + PITCH", "Center Note": "SET BY THE KEY BELOW", "Ext LFO Rate": "EXT MODE ONLY",
             "Width": "RIGHT CHANNEL OFFSET", "Level": "THE PLUGIN'S MASTER", "Sync Div": "CYCLES PER BEAT"}
    for col in HKN:
        for nm, cx, cy in col:
            p.text((cx, cy + 62), notes[nm], 12, (108, 116, 132), track=0.4, path=FONT_SEMI)
    p.text((pc, PY + PH - 22), "HOLD GESTURES ARE KEYS HERE: LATCH ONE, PLAY, THE VALUE IS KEPT  ·  PATCHING: THE PATCH KEY", 12.5,
           (96, 104, 120), track=0.4, path=FONT_SEMI)


# ------------------------------------------------------------------------------------------------------------------
# The PATCH page: the patch bay up close. Two tracker modules (DYN left, PITCH right) feed four patch strips, one per
# CV input on the pedal (LEVEL, RATE, DEPTH, FEEDBACK). Each strip: the knob the CV moves, its CV amount, and three
# jacks you tap: DYN or PITCH plugs a cable into the IN jack, the IN jack pulls it out.
# ------------------------------------------------------------------------------------------------------------------
QX, QY, QW, QH = MARGIN, MARGIN, W - 2 * MARGIN, HT - 2 * MARGIN                 # the patch bay's body
MODW = 250                                        # a tracker module's width
CHX0, CHX1 = QX + MODW + 10, QX + QW - MODW - 10  # the recessed patch field (screen x)
STRIP_W = (CHX1 - CHX0) // 4
SX = [CHX0 + STRIP_W // 2 + i * STRIP_W for i in range(4)]
DEST = (("LEVEL", "Fx Level", "Level Auto", "Patch Level", "CV In Level"),
        ("RATE", "Rate", "Rate Auto", "Patch Rate", "CV In Rate"),
        ("DEPTH", "Depth", "Depth Auto", "Patch Depth", "CV In Depth"),
        ("FEEDBACK", "Feedback", "Fb Auto", "Patch Fback", "CV In Fback"))
PROW = {"name": 75, "k": 130, "slot": 182, "amt_lab": 205, "amt": 244, "amt_slot": 290, "in": 364, "src": 476, "src_lab": 518}
PJ_IN, PJ_SRC = 58, 54                            # jack sizes
SRC_DX = 46                                       # a source jack stands this far left (DYN) / right (PITCH) of the strip's centre
HIT_IN = (78, 70)
HIT_SRC = (76, 88)
PCAB_Y0, PCAB_H, PCAB_W = 320, 210, 164          # each strip's cable picture: y, height, width (inside its Q-Link frame)
MX_DYN, MX_PIT = QX + MODW // 2, QX + QW - MODW // 2
MODK_DX = 22                                      # a module's knobs stand this far in from its centre; its bar on the outside
MODBAR_DX = 86
MOD_ROW = {"title": 56, "sub": 79, "k1": 144, "lab1": 190, "slot1": 208, "k2": 272, "lab2": 312, "slot2": 332, "modes": 406,
           "out": 488, "outlab": 524, "note": 556}
MOD_OUT_DX, MOD_LED_DX = 46, 34                   # a module's OUT jacks either side of its centre; each LED outside its jack
MODE_W, MODE_H = 76, 54
CVM = {"y": 566, "w": 66, "h": 30}                # the CV mode (SUM / EXT / ALT) pills at the foot of the patch field


def src_x(i, k):
    return SX[i] + (-SRC_DX if k == 1 else SRC_DX)


def patch_widgets():
    wg = []
    # tracker modules: knobs (touch; their Q-Links are on PEDAL / HIDDEN), mode buttons, bars, OUT LEDs
    for mx, side, k1, k2, mpar, accent in ((MX_DYN, 1, "Dynamics", "Release", "Dyn Mode", DYN_RED),
                                           (MX_PIT, -1, "Pitch", "Center Note", "Pitch Mode", PIT_BLUE)):
        kx = mx + side * MODK_DX
        wg.append(kn(k1, kx, MOD_ROW["k1"], BIG, kx, MOD_ROW["slot1"], 84, 0.0, qlink=False))
        wg.append(kn(k2, kx, MOD_ROW["k2"], MID, kx, MOD_ROW["slot2"], 84, 0.0, qlink=False))
        for z in range(3):
            x = mx + (z - 1) * (MODE_W + 4) - MODE_W // 2
            wg.append(dict(kind="legend", param=mpar, idx=z, n=3, x=x, y=MOD_ROW["modes"] - MODE_H // 2, w=MODE_W, h=MODE_H,
                           img="mode_%s_%d" % (mpar.split()[0].lower(), z), text=""))
        bx = mx - side * MODBAR_DX
        bw, bh = BIGBAR
        layers = ((("Dyn Input", "dyn_in", 12), ("Dynamics", "thresh", 11), ("Dyn CV", "dyn_cv", 12)) if side == 1 else
                  (("Pitch", "pit_knob", 11), ("Pitch Cursor", "pit_cur", 12), ("Pitch CV", "pit_cv", 11)))
        for par, suf, fr in layers:
            wg.append(dict(kind="strip", param=par, x=bx - bw // 2, y=MOD_ROW["k1"] - 50, w=bw, h=bh, strip="bigbar_%s.png" % suf, frames=fr))
        for j in (-1, 1):
            lx = mx + j * (MOD_OUT_DX + MOD_LED_DX)
            par, st, fr = ("Dyn CV", "led_dyn.png", 12) if side == 1 else ("Pitch CV", "led_pit.png", 11)
            wg.append(dict(kind="strip", param=par, x=lx - 7, y=MOD_ROW["out"] - 7, w=14, h=14, strip=st, frames=fr))
    # the four patch strips
    for i, (name, base, amt, patch, cvst) in enumerate(DEST):
        x = SX[i]
        wg.append(kn(base, x, PROW["k"], BIG, x, PROW["slot"], 84, 1.0))
        wg.append(kn(amt, x, PROW["amt"], MID, x, PROW["amt_slot"], 70, 1.0))
        wg.append(dict(kind="strip", param=cvst, x=x - 52 - 7, y=PROW["in"] - 7, w=14, h=14, strip="led_cv.png", frames=5))
        # the cable picture first (under the jacks' touch areas), then the three jacks as one radio group
        wg.append(dict(kind="strip", param=patch, x=x - PCAB_W // 2, y=PCAB_Y0, w=PCAB_W, h=PCAB_H, strip="pcable_%d.png" % i, frames=3))
        wg.append(dict(kind="legend", param=patch, idx=0, n=3, x=x - HIT_IN[0] // 2, y=PROW["in"] - HIT_IN[1] // 2,
                       w=HIT_IN[0], h=HIT_IN[1], img="hit_in", text=""))
        for k, tag in ((1, "dyn"), (2, "pit")):
            sx = src_x(i, k)
            wg.append(dict(kind="legend", param=patch, idx=k, n=3, x=sx - HIT_SRC[0] // 2, y=PROW["src"] - 32,
                           w=HIT_SRC[0], h=HIT_SRC[1], img="hit_%s" % tag, text=""))
    # CV mode pills
    cx = (CHX0 + CHX1) // 2 - 40
    for z, t in enumerate(("SUM", "EXT", "ALT")):
        wg.append(dict(kind="legend", param="Auto Mode", idx=z, n=3, x=cx + (z - 1) * (CVM["w"] + 2) - CVM["w"] // 2,
                       y=CVM["y"] - CVM["h"] // 2, w=CVM["w"], h=CVM["h"], img="cvm_%s" % t.lower(), text=t))
    return wg


PATCH_COLS = [[d[1], d[2], d[3]] for d in DEST]


# ------------------------------------------------------------------------------------------------------------------
# Page drawing
# ------------------------------------------------------------------------------------------------------------------
def desk():
    """The butcher-block top every page lies on (tools/render_desk.py)."""
    return Image.open(os.path.join(CHASSIS, "desk.png")).convert("RGBA")


def lie_on_desk(im, obj, x, y):
    """Lay an object on the desk: a tight contact shadow and a wide soft one, thrown right and down (key light top left)."""
    a = obj.getchannel("A")
    for dx, dy, blur, alpha in ((7, 10, 13, 115), (2, 3, 2.5, 150)):
        mask = Image.new("L", im.size, 0)
        mask.paste(a.point(lambda v: v * alpha // 255), (x + dx, y + dy))
        sh = Image.new("RGBA", im.size, (18, 10, 4, 0))
        sh.putalpha(mask.filter(ImageFilter.GaussianBlur(blur)))
        im.alpha_composite(sh)
    im.alpha_composite(obj, (x, y))


def bake_knobs(im, widgets):
    cache = {}
    slots = {}
    for wd in widgets:
        if wd["kind"] != "knob":
            continue
        key = (wd["size"], wd["blue"])
        if key not in cache:
            cache[key] = choir_knob(wd["size"], wd["blue"], seed=7 + int(wd["size"]))
        kim, side = cache[key]
        im.alpha_composite(kim, (wd["cx"] - side // 2, wd["cy"] - side // 2))
        if not wd["vw"]:
            continue
        sk = (wd["vw"], SLOT_H)
        if sk not in slots:
            slots[sk] = value_slot(*sk)
        im.alpha_composite(slots[sk], (wd["vx"] - wd["vw"] // 2, wd["vy"] - SLOT_H // 2))


def hidden_hardware(im):
    pass


def flat_face():
    """The drawn pedal on its own (full size, transparent round it): body, panels, print, hardware, knobs."""
    face = bg_face(False)
    p = Print(W, HT)
    tower_print(p, LX, "L")
    tower_print(p, RX, "R")
    channel_print(p)
    face.alpha_composite(p.flat())
    channel_hardware(face)
    full = face_knobs()
    bake_knobs(face, full)
    return face.crop((FX, FY, FX + FW, FY + FH)).resize((OW, OH), Image.LANCZOS)


def draw_page():
    im = desk()
    lie_on_desk(im, flat_face(), OX, OY)
    lie_on_desk(im, body_box(PW, PH, 14, 23, FAR_BASE, grain=2.6, bevel=5.0), PX, PY)
    p = Print(W, HT)
    hidden_print(p)
    im.alpha_composite(p.flat())
    bake_knobs(im, hidden_widgets())
    return im


def recess(im, x0, y0, x1, y1, seed=9, radius=6):
    """A recessed charcoal channel (screen coordinates), shadowed by the walls round it, as on the pedal."""
    cw, ch = x1 - x0, y1 - y0
    xx, yy = grid(cw, ch)
    chan = wrinkle(cw, ch, seed, CHANNEL, grain=3.4, relief=1.1)
    sh = 1.0 - 0.55 * smooth(14, 0, xx) - 0.30 * smooth(10, 0, yy) - 0.10 * smooth(cw - 10, cw, xx)
    chan *= sh[..., None]
    d = sdf_round_box(xx, yy, 0, 0, cw, ch, radius)
    im.alpha_composite(to_img(chan, np.clip(0.5 - d, 0, 1)), (x0, y0))
    dr = ImageDraw.Draw(im)
    dr.line([(x0 - 1, y0 + radius), (x0 - 1, y1 - radius)], fill=(8, 8, 10, 255), width=2)
    dr.line([(x0 + radius, y0 - 1), (x1 - radius, y0 - 1)], fill=(8, 8, 10, 255), width=2)
    dr.line([(x1 + 1, y0 + radius), (x1 + 1, y1 - radius)], fill=(60, 62, 68, 255), width=1)
    dr.line([(x0 + radius, y1 + 1), (x1 - radius, y1 + 1)], fill=(64, 66, 72, 255), width=1)


def flake_at(im, pts, seed):
    """A flake panel with outline pts (screen coordinates)."""
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
    pan = flake_panel(x1 - x0 + 2, y1 + 2, seed, [(x - x0 + 1, y) for x, y in pts], base=mute(BLUE, 0.8, 0.96))
    im.alpha_composite(pan, (x0 - 1, 0))
    ImageDraw.Draw(im).line(pts + [pts[0]], fill=(8, 12, 22, 200), width=2)


def patch_print(p):
    cc = (CHX0 + CHX1) // 2
    p.text((cc, 48), "TAP  DYN  OR  PITCH  TO  PATCH  IT  IN   ·   TAP  THE  IN  JACK  TO  PULL  THE  CABLE", 13, (150, 156, 170),
           track=0.6, path=FONT_SEMI)
    for i, (name, base, amt, patch, cvst) in enumerate(DEST):
        x = SX[i]
        mtxt(p, (x, PROW["name"]), name, 20, WHITE, track=0.6, weight=800)
        p.text((x, PROW["amt_lab"]), "CV AMOUNT", 12, (200, 210, 228), track=1.2, path=FONT_SEMI)
        p.line([(x - 46, PROW["amt"] + 18), (x - 38, PROW["amt"] + 18)], width=2.0, fill=WHITE)
        p.line([(x + 38, PROW["amt"] + 18), (x + 46, PROW["amt"] + 18)], width=2.0, fill=WHITE)
        p.line([(x + 42, PROW["amt"] + 14), (x + 42, PROW["amt"] + 22)], width=2.0, fill=WHITE)
        mtxt(p, (x + 54, PROW["in"]), "IN", 15, (190, 194, 204), track=0.8, weight=700)
        p.text((x, PROW["in"] + 42), "TAP TO PULL", 11, (104, 112, 128), track=0.8, path=FONT_SEMI)
        for k, (lab, col) in ((1, ("DYN", (200, 110, 100))), (2, ("PITCH", (130, 172, 214)))):
            sx = src_x(i, k)
            p.ring([sx - PJ_SRC / 2 - 3, PROW["src"] - PJ_SRC / 2 - 3, sx + PJ_SRC / 2 + 3, PROW["src"] + PJ_SRC / 2 + 3], width=2.0, fill=col)
            p.text((sx, PROW["src_lab"]), lab, 14, col, track=1.0, path=FONT_SEMI)
        # a fine printed bracket joining the three jacks of the strip
        p.line([(x - SRC_DX, PROW["src"] - PJ_SRC / 2 - 10), (x - SRC_DX, PROW["in"] + 52), (x + SRC_DX, PROW["in"] + 52),
                (x + SRC_DX, PROW["src"] - PJ_SRC / 2 - 10)], width=1.0, fill=(84, 88, 98))
        if i:
            xl = SX[i] - STRIP_W // 2
            p.line([(xl, 322), (xl, 532)], width=1.0, fill=(58, 60, 68))
    # the CV mode pills
    pc = cc - 40
    mtxt(p, (pc - 158, CVM["y"]), "CV MODE", 13, WHITE, track=1.0, weight=700)
    p.text((pc + 112, CVM["y"]), "SUM ADDS   ·   EXT DUCKS AN LFO   ·   ALT SWAPS", 12, (120, 128, 144),
           track=0.3, anchor="lm", path=FONT_SEMI)
    # the modules
    for mx, side, title, sub, l1, l2, note, ncol in ((MX_DYN, 1, "DYN", "DYNAMICS TRACKER", "DYNAMICS", "RELEASE", "FEEDS THE RED PLUGS",
                                                      (200, 110, 100)),
                                                     (MX_PIT, -1, "PITCH", "PITCH TRACKER", "PITCH", "CENTER NOTE", "FEEDS THE BLUE PLUGS",
                                                      (130, 172, 214))):
        kx = mx + side * MODK_DX
        mtxt(p, (mx, MOD_ROW["title"]), title, 26, WHITE, track=2.0, weight=800)
        p.text((mx, MOD_ROW["sub"]), sub, 13, (200, 210, 228), track=1.4, path=FONT_SEMI)
        mtxt(p, (kx, MOD_ROW["lab1"]), l1, 17, WHITE, track=0.3, weight=800)
        mtxt(p, (kx, MOD_ROW["lab2"]), l2, 14, WHITE, track=0.4, weight=700)
        mtxt(p, (mx, MOD_ROW["out"]), "OUT", 15, (206, 210, 218), track=0.6, weight=700)
        for j, t in ((-1, "1"), (1, "2")):
            p.text((mx + j * MOD_OUT_DX, MOD_ROW["outlab"]), t, 15, WHITE, track=0, path=FONT_SEMI)
        p.text((mx, MOD_ROW["note"]), note, 12.5, ncol, track=1.2, path=FONT_SEMI)
    p.text((MX_DYN, 580), "GREASYCRATEZ", 13, (150, 156, 170), track=2.6, path=FONT_SEMI)
    mtxt(p, (MX_PIT, 580), "CHORUZ", 14, (150, 156, 170), track=2.4, weight=800)


def draw_patch_page():
    im = desk()
    lie_on_desk(im, body_box(QW, QH, 18, 5, BLACK, grain=3.0, bevel=6.0, relief=1.0), QX, QY)
    recess(im, CHX0, QY + 14, CHX1, QY + QH - 12)
    # module panels: the towers' blue, cut on a diagonal (higher on the outside)
    ml = [(QX + 12, QY + 12), (QX + MODW - 10, QY + 12), (QX + MODW - 10, 370), (QX + 12, 340)]
    flake_at(im, ml, 51)
    flake_at(im, [(W - x, y) for x, y in ml][::-1], 52)
    for i in range(4):
        x = SX[i]
        flake_at(im, [(x - STRIP_W // 2 + 8, 60), (x + STRIP_W // 2 - 8, 60), (x + STRIP_W // 2 - 8, 310), (x - STRIP_W // 2 + 8, 310)], 61 + i)
    p = Print(W, HT)
    patch_print(p)
    im.alpha_composite(p.flat())
    # hardware: jacks, LED windows, bar glass
    ji, js, jo = jack_img(PJ_IN), jack_img(PJ_SRC), jack_img(48, outline=True)
    for i in range(4):
        x = SX[i]
        im.alpha_composite(ji, (x - PJ_IN // 2, PROW["in"] - PJ_IN // 2))
        im.alpha_composite(led_square(14, (90, 150, 255), 0.0), (x - 52 - 7, PROW["in"] - 7))
        for k in (1, 2):
            im.alpha_composite(js, (src_x(i, k) - PJ_SRC // 2, PROW["src"] - PJ_SRC // 2))
    BAR_SIZE[:] = list(BIGBAR)
    bb = bar_back()
    BAR_SIZE[:] = [BAR_W, BAR_H]
    for mx, side in ((MX_DYN, 1), (MX_PIT, -1)):
        bx = mx - side * MODBAR_DX
        im.alpha_composite(bb, (bx - BIGBAR[0] // 2, MOD_ROW["k1"] - 50))
        for j in (-1, 1):
            im.alpha_composite(jo, (mx + j * MOD_OUT_DX - 24, MOD_ROW["out"] - 24))
            im.alpha_composite(led_square(14, (90, 150, 255), 0.0), (mx + j * (MOD_OUT_DX + MOD_LED_DX) - 7, MOD_ROW["out"] - 7))
    bake_knobs(im, patch_widgets())
    return im


def patch_cable_strip(i):
    """Frames: 0 no cable, 1 a cable from the strip's DYN jack into its IN jack (red plugs), 2 from PITCH (blue plugs)."""
    w, h = PCAB_W, PCAB_H
    jin = (w / 2.0, PROW["in"] - PCAB_Y0)
    fr = [Image.new("RGBA", (w, h), (0, 0, 0, 0))]
    for k, collar in ((1, DYN_RED), (2, PIT_BLUE)):
        sgn = -1 if k == 1 else 1
        jout = (w / 2.0 + sgn * SRC_DX, PROW["src"] - PCAB_Y0)
        ctrl = ((jout[0] + sgn * 34, jout[1] - 58), (jin[0] + sgn * 62, jin[1] + 38))
        fr.append(cable_frame(w, h, jin, jout, collar, sgn < 0, sgn < 0, plug_r=18, thick=11.0, ctrl=ctrl))
    return strip_of(fr)


def hit_image(kind, on):
    """The touch areas of the PATCH page's jacks. Off: clear (the page and the cable show). On: a soft ring and the
    lit label of the chosen source; for the IN jack, a dashed ring that says it is open."""
    if kind == "in":
        w, h = HIT_IN
    else:
        w, h = HIT_SRC
    im = Image.new("RGBA", (w * PS, h * PS), (0, 0, 0, 0))
    if not on:
        return down(im, w, h)
    d = ImageDraw.Draw(im)
    if kind == "in":
        cx, cy, r = w * PS / 2, h * PS / 2, (PJ_IN / 2 + 5) * PS
        for a in range(0, 360, 20):
            d.arc([cx - r, cy - r, cx + r, cy + r], a, a + 10, fill=(150, 158, 176, 200), width=int(1.6 * PS))
        return down(im, w, h)
    col = (236, 96, 82) if kind == "dyn" else (150, 196, 246)
    cx, cy = w * PS / 2, 32 * PS
    halo = Image.new("RGBA", im.size, (0, 0, 0, 0))
    r = (PJ_SRC / 2 + 7) * PS
    ImageDraw.Draw(halo).ellipse([cx - r, cy - r, cx + r, cy + r], outline=rgba(col, 200), width=int(5 * PS))
    im.alpha_composite(halo.filter(ImageFilter.GaussianBlur(3 * PS)))
    r = (PJ_SRC / 2 + 3) * PS
    d = ImageDraw.Draw(im)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=rgba(mix(col, (255, 255, 255), 0.35), 255), width=int(2.2 * PS))
    tracked(d, (cx, (PROW["src_lab"] - PROW["src"] + 32) * PS), "DYN" if kind == "dyn" else "PITCH", font(FONT_SEMI, 14 * PS),
            rgba(mix(col, (255, 255, 255), 0.45)), 1.0 * PS)
    return down(im, w, h)


def mode_button(w, h, label_, icon, on, accent):
    """A tracker mode key on the PATCH page: the pedal's icon over its name."""
    p = Print(w, h)
    fill = mix((18, 21, 29), accent, 0.30) if on else (18, 21, 29)
    p.d.rounded_rectangle([PS, PS, (w - 1) * PS, (h - 1) * PS], radius=7 * PS, fill=rgba(fill),
                          outline=rgba(mix(accent, (255, 255, 255), 0.25) if on else (58, 66, 84)), width=int(1.3 * PS))
    ink = (240, 242, 246) if on else (150, 158, 174)
    icon(p, w / 2.0, 19, fill=ink)
    p.text((w / 2.0, 40), label_, 14, ink, track=0.8, path=FONT_SEMI)
    return p.flat()


def patch_assets(save):
    for i in range(4):
        save("pcable_%d.png" % i, patch_cable_strip(i))
    for kind in ("in", "dyn", "pit"):
        save("hit_%s_on.png" % kind, hit_image(kind, True))
        save("hit_%s_off.png" % kind, hit_image(kind, False))
    modes = (("dyn", DYN_RED, ((icon_decay, "FAST"), (icon_rise, "RISE"), (icon_gate, "GATE"))),
             ("pitch", PIT_BLUE, ((icon_note, "NOTE"), (icon_tone, "TONE"), (icon_volt, "V/OCT"))))
    for tag, acc, items in modes:
        for z, (ic, lab) in enumerate(items):
            save("mode_%s_%d_on.png" % (tag, z), mode_button(MODE_W, MODE_H, lab, ic, True, acc))
            save("mode_%s_%d_off.png" % (tag, z), mode_button(MODE_W, MODE_H, lab, ic, False, acc))
    for t in ("SUM", "EXT", "ALT"):
        save("cvm_%s_on.png" % t.lower(), chip(CVM["w"], CVM["h"], t, True))
        save("cvm_%s_off.png" % t.lower(), chip(CVM["w"], CVM["h"], t, False))
    for suf, (im, fr) in bar_set(BIGBAR).items():
        if suf != "back":
            save("bigbar_%s.png" % suf, im)


# ------------------------------------------------------------------------------------------------------------------
# Asset images
# ------------------------------------------------------------------------------------------------------------------
def chrome_stomp(size, pressed=False):
    """A big chrome stomp switch from above: a hex nut with a chamfered top, two washer rings, a collar and a domed polished cap
    (pressed: lower dome, a white glow round the nut)."""
    big = size * SS
    c = big / 2.0
    k = big / 100.0
    xx, yy = grid(big, big)
    dx, dy = xx - c, yy - c
    r = np.hypot(dx, dy)
    ang = np.arctan2(dy, dx)
    apo = 44.0 * k
    dh = sdf_hex(dx, dy, apo, 0.0)

    def lum_of(nx, ny, nz, spec=1.0):
        key = np.clip(-nx * 0.55 - ny * 0.62 + nz * 0.55, 0, 1)
        fill = np.clip(nx * 0.4 - ny * 0.1 + nz * 0.5, 0, 1)
        sp = np.clip(-nx * 0.38 - ny * 0.46 + nz * 0.80, 0, 1) ** (18.0 * spec)
        return 40.0 + 120.0 * key ** 1.2 + 40.0 * fill + 190.0 * sp

    face = np.floor(((ang + math.pi) / (math.pi / 3.0)) + 0.5) % 6
    fa = face * (math.pi / 3.0) - math.pi
    lum = lum_of(np.cos(fa) * 0.55, np.sin(fa) * 0.55, 0.62) * (1.0 - 0.30 * smooth(0.60, 1.0, r / apo))
    cham = smooth(0.76, 0.86, r / apo) * smooth(1.0, 0.93, r / apo)
    lum = lum + cham * (60.0 + 110.0 * np.clip(-np.cos(ang + 0.8), 0, 1))
    col = chrome_rgb(lum)

    def band(r0, r1, nlum, hlum):
        t = np.clip((r - r0) / (r1 - r0), 0, 1)
        return chrome_rgb(nlum + (hlum - nlum) * np.clip(-np.cos(ang + 0.8) * (1 - t) + 0.2, 0, 1))

    groove = np.array([14.0, 15.0, 20.0], np.float32)
    col = np.where(((r > 36 * k) & (r < 41 * k))[..., None], band(37 * k, 40.5 * k, 70.0, 230.0), col)
    col = np.where(((r > 35 * k) & (r <= 36 * k))[..., None], groove, col)
    col = np.where(((r > 30.5 * k) & (r <= 35 * k))[..., None], band(31.5 * k, 35 * k, 60.0, 220.0), col)
    col = np.where(((r > 29 * k) & (r <= 30.5 * k))[..., None], groove, col)
    rc = 29.0 * k
    q = 0.62 if not pressed else 0.50
    t = np.clip(r / rc, 0.0, 1.0)
    hz = np.sqrt(np.clip(1.0 - (t * q) ** 2, 0, 1))
    dome = chrome_rgb(lum_of((dx / rc) * q, (dy / rc) * q, hz, 1.6) * (0.92 if not pressed else 0.8))
    refl = np.exp(-((dy / rc + 0.30) ** 2) / 0.012) * smooth(1.0, 0.7, np.abs(dx / rc)) * 70.0
    dome = dome + refl[..., None] - (np.exp(-((dy / rc - 0.28) ** 2) / 0.02) * 38.0)[..., None]
    col = np.where((r <= rc)[..., None], dome, col)
    col = np.where(((r > rc - 1.6 * k) & (r <= rc))[..., None], col * 0.55, col)
    alpha = np.clip(0.5 - dh, 0.0, 1.0)
    im = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    sh = Image.new("RGBA", (big, big), (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse([c - apo * 1.12 + 2 * k, c - apo * 1.12 + 5 * k, c + apo * 1.12 + 2 * k, c + apo * 1.12 + 5 * k], fill=(0, 0, 0, 215))
    im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(3.0 * k)))
    if pressed:
        lit = Image.new("RGBA", (big, big), (0, 0, 0, 0))
        ImageDraw.Draw(lit).ellipse([c - apo * 1.18, c - apo * 1.18, c + apo * 1.18, c + apo * 1.18], fill=(190, 220, 255, 150))
        im.alpha_composite(lit.filter(ImageFilter.GaussianBlur(5.0 * k)))
    im.alpha_composite(to_img(col, alpha))
    return down(im, size, size)


def stomp_labelled(text, pressed):
    im = Image.new("RGBA", (FS + 8, FS + STOMP_LBL), (255, 255, 255, 0))
    im.alpha_composite(chrome_stomp(FS, pressed), (4, 0))
    big = Image.new("RGBA", ((FS + 8) * PS, STOMP_LBL * PS), (255, 255, 255, 0))
    tracked(ImageDraw.Draw(big), ((FS + 8) * PS / 2, 8 * PS), text, font(FONT_SEMI, 16 * PS), rgba(WHITE), 0.9 * PS)
    im.alpha_composite(down(big, FS + 8, STOMP_LBL), (0, FS))
    return im


def hkey(w, h, text, on, note):
    """A hidden-layer key: a lit square at its left, the name, and the note under it (one touch area)."""
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, w - 1, h - 1], radius=6, fill=(18, 21, 29, 255) if not on else (26, 38, 58, 255),
                        outline=(58, 66, 84, 255) if not on else (124, 168, 232, 255), width=1)
    im.alpha_composite(led_square(22, (150, 196, 255), 1.0 if on else 0.0), (8, 4))
    big = Image.new("RGBA", (w * PS, h * PS), (0, 0, 0, 0))
    bd = ImageDraw.Draw(big)
    tracked(bd, (40 * PS, 15 * PS), text, font(FONT_SEMI, (16 if len(text) < 17 else 13.5) * PS), rgba((226, 232, 244) if on else (176, 184, 200)), 0.8 * PS, anchor="lm")
    tracked(bd, (w * PS / 2, 35 * PS), note, font(FONT_LABEL, 12.5 * PS), rgba((146, 156, 176) if on else (104, 112, 128)), 0.3 * PS)
    im.alpha_composite(down(big, w, h))
    return im


def chip(w, h, text, on):
    im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([1, 1, w - 2, h - 2], radius=5, fill=(176, 210, 248, 255) if on else (18, 21, 29, 255),
                        outline=(150, 196, 236, 255) if on else (58, 66, 84, 255), width=1)
    big = Image.new("RGBA", (w * PS, h * PS), (0, 0, 0, 0))
    tracked(ImageDraw.Draw(big), (w * PS / 2, h * PS / 2), text, font(FONT_SEMI, 15 * PS), rgba((16, 22, 34) if on else (168, 176, 192)), 0.6 * PS)
    im.alpha_composite(down(big, w, h))
    return im


# ------------------------------------------------------------------------------------------------------------------
# Layout helpers
# ------------------------------------------------------------------------------------------------------------------
def cell_geom(wd):
    """Knob + value readout as one touch cell: returns (origin x, y, w, h, knob rel x, y, value rel x, y, w)."""
    s = wd["size"]
    kx0, ky0, kx1, ky1 = wd["cx"] - s // 2, wd["cy"] - s // 2, wd["cx"] + s // 2, wd["cy"] + s // 2
    if wd["vw"]:
        vx0, vy0, vx1, vy1 = wd["vx"] - wd["vw"] // 2, wd["vy"] - SLOT_H // 2, wd["vx"] + wd["vw"] // 2, wd["vy"] + SLOT_H // 2
    else:
        vx0, vy0, vx1, vy1 = kx0, ky0, kx1, ky1
    pad = 3
    x0, y0 = min(kx0, vx0) - pad, min(ky0, vy0) - pad - wd.get("top", 0)
    x1, y1 = max(kx1, vx1) + pad, max(ky1, vy1) + pad
    if wd.get("half"):
        x0, x1 = min(x0, wd["cx"] - wd["half"]), max(x1, wd["cx"] + wd["half"])
    return x0, y0, x1 - x0, y1 - y0, kx0 - x0, ky0 - y0, vx0 - x0, vy0 - y0, wd["vw"]


def widget_box(wd):
    k = wd["kind"]
    if k == "knob":
        return cell_geom(wd)[:4]
    if k == "stomp":
        s = wd["size"]
        return wd["cx"] - (s + 8) // 2, wd["cy"] - s // 2, s + 8, s + STOMP_LBL
    return wd["x"], wd["y"], wd["w"], wd["h"]


QPAD = 4


def column_qrect(params, widgets):
    boxes = [widget_box(wd) for wd in widgets if wd["param"] in params and wd["kind"] != "strip"]
    l = min(b[0] for b in boxes) - QPAD
    t = min(b[1] for b in boxes) - QPAD
    r = max(b[0] + b[2] for b in boxes) + QPAD
    btm = max(b[1] + b[3] for b in boxes) + QPAD
    l, t, r, btm = max(l, 2), max(t, 2), min(r, W - 2), min(btm, HT - 2)
    return "%d %d %d %d" % (l, t, r - l, btm - t)


def tab_rects(cols, widgets):
    return [column_qrect(c, widgets) for c in cols]


# (tab name, function key, widgets, Q-Link columns, background). PEDAL and HIDDEN share one screen (the face and its
# hidden layer side by side); PATCH is the patch bay's own page; BENT follows.
PAGES = (("PEDAL", 0, pedal_widgets, FACE_COLS, "bg_pedal.png"),
         ("HIDDEN", 1, pedal_widgets, HIDDEN_COLS, "bg_pedal.png"),
         ("PATCH", 2, patch_widgets, PATCH_COLS, "bg_patch.png"))
BENT_KEY = 3

# ------------------------------------------------------------------------------------------------------------------
# TUI
# ------------------------------------------------------------------------------------------------------------------
FONT_NAME = "Titillium Web"


def label(kind, colour, height, just="horizontallyCentred verticallyCentred", style="SemiBold", text=None, handle="Data"):
    pairs = [("version", 1),
             ("textStyle", obj(("version", 1),
                               ("font", obj(("version", 1), ("name", FONT_NAME), ("style", style), ("height", float(height)))),
                               ("colour", colour), ("justification", just), ("case", "Original"))),
             ("type", kind), ("handleName", handle)]
    if text is not None:
        pairs.append(("text", text))
    return Obj(pairs)


def focus_child(w, h, accent=(255, 255, 255)):
    return entry("focus", "Focus", obj(("version", 1), ("backgroundColour", "18ffffff"), ("outlineColour", argb(accent)),
                                       ("backgroundInset", 2.0), ("outlineThickness", 1.0)),
                 "0 0 %d %d" % (w, h), "No", "Show", "WhenFocussed")


def acts(overlay, qlink=True, double_click=True):
    a = []
    if qlink:
        a.append(action("Mouse Down", "Q-Link", "Data", ""))
    if double_click:
        a.append(action("Double Click", "Show Overlay", "Data", overlay))
    a.append(action("Enter Pressed", "Show Overlay", "Data", overlay))
    return a


def cell_name(wd):
    g = cell_geom(wd)
    return "knob_%d_%d_%d_%d_%d_%d_%d_%d_%s" % (wd["size"], g[2], g[3], g[4], g[5], g[6], g[7], g[8], "k" if wd.get("qlink", True) else "t")


def tap_name(wd):
    return "jacktap_%d_%d" % (wd["w"], wd["h"])


def tap_cell_def(wd):
    """A face IN jack: no picture of its own (the page and the cable strip show it); a double tap opens the big
    overlay knob on its patch choice (None / Dyn / Pitch)."""
    return component_definition([action("Double Click", "Show Overlay", "Data", "knob overlay"),
                                 action("Enter Pressed", "Show Overlay", "Data", "knob overlay")],
                                [focus_child(wd["w"], wd["h"], (150, 196, 236))], "00000000")


def knob_cell_def(wd):
    x0, y0, w, h, kx, ky, vx, vy, vw = cell_geom(wd)
    ov = "knob overlay"
    children = [focus_child(w, h),
                entry("knob", "Knob", knob_filmstrip_data(wd["strip"], 127), "%d %d %d %d" % (kx, ky, wd["size"], wd["size"]), "No", "Show", "Always"),
                ] + ([entry("value", "Label", label("Value", argb(VALUE_TXT), 17.0), "%d %d %d %d" % (vx, vy, vw, SLOT_H), "No", "Show", "Always")] if vw else [])
    return component_definition(acts(ov, qlink=wd.get("qlink", True)), children, "00000000")


def build_tui(cell_defs):
    defs = list(cell_defs.items())
    bgc = "ff0c0c10"
    desk_c = "ff5e4330"                     # the desk's brown, so a late page image never flashes dark
    defs.append(("knob overlay", overlay_component("KnobOverlay", knob_overlay_data(False), bgc)))

    def children_for(widgets):
        ch = []
        for wd in widgets:
            p = wd["param"]
            remap = [("Data", H(p))]
            k = wd["kind"]
            if k == "knob":
                g = cell_geom(wd)
                ch.append(entry(p, cell_name(wd), obj(("version", 1), ("handleName", "Data")),
                                "%d %d %d %d" % g[:4], "Yes", "Hide", "Always", remap=remap))
            elif k in ("legend", "pill"):
                bid, n = (wd["idx"], wd["n"]) if wd["n"] > 1 else (1, 1)
                ch.append(entry("%s %d" % (p, wd["idx"]), "Button", button_data(wd["img"] + "_on.png", wd["img"] + "_off.png", bid, n),
                                "%d %d %d %d" % (wd["x"], wd["y"], wd["w"], wd["h"]), "No", "Hide", "Always", remap=remap))
            elif k == "stomp":
                s = wd["size"]
                nm = "stomp_" + wd["label"].lower()
                ch.append(entry(p, "Button", button_data(nm + "_on.png", nm + "_off.png", 1, 1),
                                "%d %d %d %d" % (wd["cx"] - (s + 8) // 2, wd["cy"] - s // 2, s + 8, s + STOMP_LBL), "No", "Hide", "Always", remap=remap))
            elif k == "tap":
                ch.append(entry(p + " tap", tap_name(wd), obj(("version", 1), ("handleName", "Data")),
                                "%d %d %d %d" % (wd["x"], wd["y"], wd["w"], wd["h"]), "No", "Hide", "Always", remap=remap))
            elif k == "strip":
                strip = obj(("version", 2), ("imageType", "FilmStrip"), ("colour", "0"), ("image", wd["strip"]),
                            ("numFrames", wd["frames"]), ("handleName", "Data"))
                ch.append(entry(p + " " + wd["strip"][:-4], "Image", strip, "%d %d %d %d" % (wd["x"], wd["y"], wd["w"], wd["h"]),
                                "No", "Hide", "Always", remap=remap))
        return ch

    tabs = []
    for k, (name, fk, widgets, cols, bgname) in enumerate(PAGES):
        check_touch(name, widgets())
        tabs.append(obj(("version", 1), ("tabName", name), ("fnKeyIndex", fk), ("fnKeySubIndex", 0),
                        ("componentDefinition", component_definition([], children_for(widgets()), desk_c, bg_image=bgname)),
                        ("qlinkBoundsData", tab_rects(cols, widgets()))))
    bdefs, bchildren, brects = bent_board.tui_page(bent_spec.SPEC, H)
    defs.extend(bdefs.items())
    tabs.append(obj(("version", 1), ("tabName", "BENT"), ("fnKeyIndex", BENT_KEY), ("fnKeySubIndex", 0),
                    ("componentDefinition", component_definition([], bchildren, "ff0c0c10", bg_image="bg_bent.png")),
                    ("qlinkBoundsData", brects)))
    replacements = []
    for n, chs in CHOICES.items():
        replacements.append(obj(("key", H(n)), ("value", list(chs))))
    for n in BOOLS:
        replacements.append(obj(("key", H(n)), ("value", ["Off", "On"])))
    page = obj(("version", 1),
               ("componentDefinitions", obj(("version", 2), ("importFiles", []),
                                            ("localComponentDefinitions", [obj(("key", k), ("value", v)) for k, v in defs]))),
               ("replacementStrings", replacements),
               ("info", obj(("version", 1), ("type", "CompleteDescription"))),
               ("tabs", tabs))
    return obj(("pageData", page))


def build_qlinks():
    def qmap(groups):
        m = {}
        for c, params in enumerate(groups):
            for r, p in enumerate(params):
                m[13 + c - 4 * r] = P[p]
        return Obj(("Q-Link %d" % q, m.get(q, -1)) for q in range(1, 17))

    entries = [obj(("Tab", k + 1), ("SubTab", 1), ("Bank Direction", "Column"), ("Q-Links", qmap(pg[3]))) for k, pg in enumerate(PAGES)]
    entries += [obj(("Tab", len(PAGES) + 1), ("SubTab", 1), ("Bank Direction", "Column"),
                    ("Q-Links", qmap(bent_spec.qlink_columns(bent_spec.SPEC))))]
    prog = qmap([["Fx Level", "Level Auto", "Depth", "Depth Auto"], ["Rate", "Rate Auto", "Feedback", "Fb Auto"],
                 ["Dynamics", "Pitch", "Level Mode", "Algorithm"], ["Shape", "Auto Mode", "Dyn Mode", "Pitch Mode"]])
    return obj(("version", 4), ("info", obj(("version", 1), ("type", "CompleteDescription"))),
               ("Screen Mode Q-Links", obj(("version", 4), ("map", entries))),
               ("Program Mode Q-Links", prog))


# ------------------------------------------------------------------------------------------------------------------
# Previews
# ------------------------------------------------------------------------------------------------------------------
DEMO = {"Level": 64, "Level Mode": 2, "Fx Level": 64, "Level Auto": 64, "Depth": 90, "Depth Auto": 40, "Dynamics": 64, "Dyn Mode": 0,
        "Auto": 1, "Input Level": 0, "Rate": 60, "Rate Auto": 64, "Feedback": 10, "Fb Auto": 64, "Pitch": 64, "Pitch Mode": 0, "On": 1,
        "Shape": 1, "Algorithm": 0, "Auto Mode": 0, "Patch Level": 0, "Patch Rate": 2, "Patch Depth": 1, "Patch Fback": 1,
        "Release": 64, "Ramp": 0, "Center Note": 52, "Ext LFO Rate": 40, "Sync MPC": 0, "Sync Div": 2, "Width": 32, "Live Screen": 0,
        "Set Input Lvl": 0, "Set Center": 0, "Track Tempo": 0}
DEMO_FRAME = {"Dyn Input": 8, "Dyn CV": 6, "Pitch Cursor": 5, "Pitch CV": 7, "CV In Level": 2, "CV In Rate": 4, "CV In Depth": 0, "CV In Fback": 2}
DEMO_TEXT = {"Level": "+0.0 dB", "Fx Level": "50 %", "Level Auto": "0", "Depth": "71 %", "Depth Auto": "-37 %", "Dynamics": "50 %",
             "Rate": "1.58 Hz", "Rate Auto": "0", "Feedback": "8 %", "Fb Auto": "0", "Pitch": "Note", "Release": "Follows", "Ramp": "Off",
             "Center Note": "E3", "Ext LFO Rate": "0.25 Hz", "Width": "25 %", "Sync Div": "1/4"}
DEMO_TEXT.update({"Level Auto": "0 %", "Rate Auto": "+24 %", "Depth Auto": "-37 %", "Fb Auto": "+50 %"})


def norm_of(p):
    v = DEMO.get(p, 0)
    if p in CHOICES:
        return v / max(1, len(CHOICES[p]) - 1)
    if p in BOOLS:
        return float(v)
    return v / 127.0


def frame(img, k, frames):
    hh = img.height // frames
    k = max(0, min(frames - 1, k))
    return img.crop((0, k * hh, img.width, (k + 1) * hh))


def render_preview(bg, widgets, assets, qrect=None):
    im = bg.copy()
    d = ImageDraw.Draw(im, "RGBA")
    vf = font(FONT_SEMI, 17)
    for wd in widgets:
        p, k = wd["param"], wd["kind"]
        if k == "tap":
            continue
        if k == "knob":
            s = wd["size"]
            fi = int(round(norm_of(p) * 126))
            im.alpha_composite(frame(assets[wd["strip"]], fi, 127), (wd["cx"] - s // 2, wd["cy"] - s // 2))
            if wd["vw"]:
                tracked(d, (wd["vx"], wd["vy"]), DEMO_TEXT.get(p, str(DEMO.get(p, ""))), vf, rgba(VALUE_TXT), track=0.5)
        elif k in ("legend", "pill"):
            if wd["n"] > 1:
                on = int(round(norm_of(p) * (wd["n"] - 1))) == wd["idx"]
            else:
                on = norm_of(p) >= 0.5
            im.alpha_composite(assets[wd["img"] + ("_on.png" if on else "_off.png")], (wd["x"], wd["y"]))
        elif k == "stomp":
            s = wd["size"]
            nm = "stomp_" + wd["label"].lower()
            on = norm_of(p) >= 0.5
            im.alpha_composite(assets[nm + ("_on.png" if on else "_off.png")], (wd["cx"] - (s + 8) // 2, wd["cy"] - s // 2))
        elif k == "strip":
            if p in DEMO_FRAME:
                fi = DEMO_FRAME[p]
            elif wd["frames"] == 2:
                fi = int(DEMO.get(p, 0))
            elif p.startswith("Patch"):
                fi = int(DEMO.get(p, 0))
            else:
                fi = int(round(norm_of(p) * (wd["frames"] - 1)))
            im.alpha_composite(frame(assets[wd["strip"]], fi, wd["frames"]), (wd["x"], wd["y"]))
    if qrect:
        for q in ([qrect] if isinstance(qrect, str) else qrect):
            x, y, w, h = map(int, q.split())
            d.rounded_rectangle([x, y, x + w, y + h], radius=10, outline=(255, 162, 26, 255), width=3)
    return im


# ------------------------------------------------------------------------------------------------------------------
def check_touch(tab, widgets):
    """Every touch target on a tab must stand alone: two that overlap means the later one swallows the earlier one's
    touches (0.1.0 shipped Level Mode and Input Level buried under knob cells this way). Pictures (strips) may overlap."""
    boxes = [(wd["param"] + ("" if "idx" not in wd else " %d" % wd["idx"]), widget_box(wd)) for wd in widgets if wd["kind"] != "strip"]
    bad = []
    for i, (na, (ax, ay, aw, ah)) in enumerate(boxes):
        for nb, (bx, by, bw, bh) in boxes[i + 1:]:
            if min(ax + aw, bx + bw) > max(ax, bx) and min(ay + ah, by + bh) > max(ay, by):
                bad.append("%s / %s" % (na, nb))
        if ax < 0 or ay < 0 or ax + aw > W or ay + ah > HT:
            bad.append("%s off the screen" % na)
    if bad:
        sys.exit("make_skin: touch areas overlap on %s: %s" % (tab, "; ".join(bad)))


def resize_strip(strip, frames, size):
    """Every frame of a film strip reduced to size (w, h)."""
    return strip_of([frame(strip, k, frames).resize(size, Image.LANCZOS) for k in range(frames)])


def check_params(params_json):
    with open(params_json, encoding="utf-8") as f:
        params = json.load(f)["params"]
    names = [p["name"] for p in params]
    if names != PARAMS:
        for i, (a, b) in enumerate(zip(names, PARAMS)):
            if a != b:
                sys.exit('make_skin: parameter %d is "%s", the skin expects "%s"' % (i, a, b))
        sys.exit("make_skin: the plugin has %d parameters, the skin expects %d" % (len(names), len(PARAMS)))
    for p in params:
        if p["name"] in CHOICES and p.get("choices") and p["choices"] != CHOICES[p["name"]]:
            sys.exit("make_skin: choices of %s differ: %s" % (p["name"], p["choices"]))


def build_cable_strips():
    """One film strip per input: frame 0 none, 1 from the DYN output, 2 from the PITCH output."""
    out = {}
    cx0, cy0, cw, chh = CAB
    for nm in IN_NAMES:
        jx, jy = JIN[nm]
        jin = (FX + jx - cx0, FY + jy - cy0)
        pair = IN_OUT[nm]
        fr = [Image.new("RGBA", (cw, chh), (0, 0, 0, 0))]
        for src, collar in (("dyn%d" % pair, DYN_RED), ("pit%d" % pair, PIT_BLUE)):
            ox, oy = JOUT[src]
            jout = (FX + ox - cx0, FY + oy - cy0)
            fr.append(cable_frame(cw, chh, jin, jout, collar, jx < _C, ox < _C, bulge=44, plug_r=16))
        out["cable_%s.png" % nm.lower()] = strip_of(fr)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("params")
    ap.add_argument("out")
    ap.add_argument("--preview")
    ap.add_argument("--marker-font", default="sedgwick", help="sedgwick (ships) or a path to a font for mock-ups only")
    a = ap.parse_args()
    if a.marker_font != "sedgwick":
        bent_board.set_marker_font("slopdogz", a.marker_font)
    check_params(a.params)
    if os.path.isdir(a.out):
        shutil.rmtree(a.out)
    os.makedirs(a.out)
    assets = {}

    def save(name, im):
        assets[name] = im
        im.save(os.path.join(a.out, name), optimize=True)

    for size in sorted({w["size"] for w in pedal_widgets() + patch_widgets() if w["kind"] == "knob"}):
        save("knob_%d.png" % size, pointer_strip(size))
    for lab in ("AUTO", "ON"):
        nm = "stomp_" + lab.lower()
        box = widget_box([w for w in face_widgets() if w["kind"] == "stomp"][0])[2:]
        save(nm + "_off.png", stomp_labelled(lab, False).resize(box, Image.LANCZOS))
        save(nm + "_on.png", stomp_labelled(lab, True).resize(box, Image.LANCZOS))
    face = face_widgets()
    for wd in face:
        if wd.get("lever") and wd["img"] + "_on.png" not in assets:
            save(wd["img"] + "_on.png", lever(wd["w"], wd["h"], True))
            save(wd["img"] + "_off.png", lever(wd["w"], wd["h"], False))
    sizes = {w["strip"]: (w["w"], w["h"]) for w in face if w["kind"] == "strip"}
    for suf, (im, fr) in bar_set((BAR_W, BAR_H)).items():
        if suf != "back":
            save("bar_%s.png" % suf, resize_strip(im, fr, sizes["bar_%s.png" % suf]))
    save("led_cv.png", cv_led_strip())
    save("led_dyn.png", out_led_dyn_strip())
    save("led_pit.png", out_led_pit_strip())
    save("led_white.png", strip_of([white_led(18, False), white_led(18, True)]))
    for n, im in build_cable_strips().items():
        save(n, resize_strip(im, 3, sizes[n]))
    for wd in hidden_widgets():
        if wd["kind"] == "pill":
            save(wd["img"] + "_on.png", hkey(wd["w"], wd["h"], wd["text"], True, wd["note"]))
            save(wd["img"] + "_off.png", hkey(wd["w"], wd["h"], wd["text"], False, wd["note"]))
    patch_assets(save)

    bg = draw_page()
    bg.convert("RGB").save(os.path.join(a.out, "bg_pedal.png"), optimize=True)
    bg_patch = draw_patch_page()
    bg_patch.convert("RGB").save(os.path.join(a.out, "bg_patch.png"), optimize=True)
    bgs = {"bg_pedal.png": bg, "bg_patch.png": bg_patch}
    bg_bent = bent_board.render_page(bent_spec.SPEC)
    bg_bent.save(os.path.join(a.out, "bg_bent.png"), optimize=True)
    for n, im in bent_board.make_assets(bent_spec.SPEC).items():
        save(n, im)

    cell_defs = {}
    for wd in pedal_widgets() + patch_widgets():
        if wd["kind"] == "knob":
            nm = cell_name(wd)
            if nm not in cell_defs:
                cell_defs[nm] = knob_cell_def(wd)
        elif wd["kind"] == "tap":
            cell_defs.setdefault(tap_name(wd), tap_cell_def(wd))
    tui = build_tui(cell_defs)
    with open(os.path.join(a.out, "TUI.json"), "w", encoding="utf-8", newline="\n") as f:
        f.write(dump_json(tui) + "\n")
    with open(os.path.join(a.out, "Q-Links.json"), "w", encoding="utf-8", newline="\n") as f:
        f.write(dump_json(build_qlinks()) + "\n")

    if a.preview:
        os.makedirs(a.preview, exist_ok=True)
        for f in os.listdir(a.preview):
            if f.endswith(".png"):
                os.remove(os.path.join(a.preview, f))
        for (nm, _, widgets, cols, bgname) in PAGES:
            render_preview(bgs[bgname], widgets(), assets, tab_rects(cols, widgets())).convert("RGB").save(
                os.path.join(a.preview, "Choruz - %s.png" % nm))
        render_preview(bg, pedal_widgets(), assets, None).convert("RGB").save(os.path.join(a.preview, "Choruz - PEDAL (clean).png"))
        render_preview(bg_patch, patch_widgets(), assets, None).convert("RGB").save(os.path.join(a.preview, "Choruz - PATCH (clean).png"))
        bent_board.page_with_widgets(bg_bent, bent_spec.SPEC, assets, bent_spec.DEMO).convert("RGB").save(
            os.path.join(a.preview, "Choruz - BENT.png"))
    total = sum(os.path.getsize(os.path.join(a.out, n)) for n in os.listdir(a.out))
    print("make_skin: %d files, %.1f KB" % (len(os.listdir(a.out)), total / 1024))


if __name__ == "__main__":
    main()
