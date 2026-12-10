"""LED glow: make every status LED on the skin read at a glance on the MPC screen.

Runs after make_skin.py, on the finished Plugin Skins folder. For every LED / lamp image in TUI.json (an Image film
strip, or a non-focusable Button pair, whose file name starts with "led" or "lamp"), it:

  * pads each frame so a glow has room to spread onto the face (each side as far as that side allows),
  * gives every lit frame a soft halo in the LED's own colour plus a little more heat in the lens,
  * leaves unlit frames as drawn; only when an unlit lens is so coloured that it reads almost as lit does it dim it,
  * grows the component's bounds in TUI.json by the same padding, never across a Q-Link frame (it mirrors the SDK
    validator's cut-through and even-gap checks) or off the screen, and draws the LED under any control it reaches,
  * patches the matching docs/skin-preview PNGs (the new frame laid over the one each preview shows).

Nothing else changes: no parameter, no Q-Link, no control image. A stamp in build/ stops it running twice on the same
skins. Added 2026-12-10 (GreasyCratez house rule: a footswitch's state must read at a glance). MIT, (c) 2026 GreasyCratez.

Usage: led_glow.py <skins dir> [--preview <dir>] [--stamp <file>] [--skip name.png ...]
"""
import argparse, hashlib, json, math, os, re
import numpy as np
from PIL import Image

LED_RX = re.compile(r"^(led|lamp)", re.I)
STRENGTH = 0.78          # halo opacity at the lens rim
SPREAD = 3.2             # wanted padded frame side, in lens diameters
DIM_OFF = 0.55           # an unlit lens that reads almost lit is darkened to this


def frames_of(im, n):
    w, h = im.size
    if n <= 1:
        return [im], "v"
    if h >= w:
        fh = h // n
        return [im.crop((0, i * fh, w, (i + 1) * fh)) for i in range(n)], "v"
    fw = w // n
    return [im.crop((i * fw, 0, (i + 1) * fw, h)) for i in range(n)], "h"


def join(frames, orient):
    w, h = frames[0].size
    if orient == "v":
        out = Image.new("RGBA", (w, h * len(frames)), (0, 0, 0, 0))
        for i, f in enumerate(frames):
            out.paste(f, (0, i * h))
    else:
        out = Image.new("RGBA", (w * len(frames), h), (0, 0, 0, 0))
        for i, f in enumerate(frames):
            out.paste(f, (i * w, 0))
    return out


def lens_of(frames):
    """Centre and diameter of the solid part (bezel + lens), from all frames together."""
    a = np.zeros((frames[0].size[1], frames[0].size[0]), np.float32)
    for f in frames:
        a = np.maximum(a, np.asarray(f, np.float32)[:, :, 3])
    ys, xs = np.nonzero(a > 110)
    if len(xs) == 0:
        h, w = a.shape
        return w / 2, h / 2, min(w, h) * 0.5
    return (xs.min() + xs.max() + 1) / 2, (ys.min() + ys.max() + 1) / 2, max(xs.max() - xs.min() + 1, ys.max() - ys.min() + 1)


def lens_mask(frame, cx, cy, d):
    a = np.asarray(frame, np.float32)
    h, w = a.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    m = ((xx + 0.5 - cx) ** 2 + (yy + 0.5 - cy) ** 2 <= (d * 0.42) ** 2) & (a[:, :, 3] > 160)
    return m if m.sum() >= 3 else (a[:, :, 3] > 160)


def litness(frame, cx, cy, d):
    """How lit a frame looks: the brightest fifth of the lens, saturated light counting more than white."""
    a = np.asarray(frame, np.float32)
    m = lens_mask(frame, cx, cy, d)
    if m.sum() < 3:
        return 0.0, (255, 255, 255)
    rgb = a[:, :, :3][m]
    mx = rgb.max(1)
    mn = rgb.min(1)
    sat = np.where(mx > 0, (mx - mn) / np.maximum(mx, 1), 0)
    score = mx * (0.4 + 0.6 * sat)
    k = max(3, len(score) // 5)
    top = np.argsort(score)[-k:]
    col = rgb[top].mean(0)
    col = col * (255.0 / max(1.0, col.max()))
    return float(score[top].mean()), tuple(int(c) for c in col)


def padded(frame, pads):
    l, t, r, b = pads
    out = Image.new("RGBA", (frame.size[0] + l + r, frame.size[1] + t + b), (0, 0, 0, 0))
    out.paste(frame, (l, t))
    return out


def dim_frame(frame, cx, cy, d):
    """Darken the lens of an unlit frame (bezel untouched), for LEDs whose off lens is nearly as bright as on."""
    a = np.asarray(frame, np.float32).copy()
    h, w = a.shape[:2]
    yy, xx = np.mgrid[0:h, 0:w]
    r = np.sqrt((xx + 0.5 - cx) ** 2 + (yy + 0.5 - cy) ** 2)
    k = np.clip((d * 0.36 - r) / max(1.0, d * 0.08), 0, 1) * (1 - DIM_OFF)
    a[:, :, :3] *= (1 - k)[:, :, None]
    return Image.fromarray(a.clip(0, 255).astype(np.uint8), "RGBA")


def round_off(frame, cx, cy, d):
    """Fade out anything a lit frame draws outside its lens (a glow of its own, clipped square at the old image edge),
    so the only halo is the round one added here."""
    a = np.asarray(frame, np.float32).copy()
    h, w = a.shape[:2]
    rin = min(cx, cy, w - cx, h - cy)
    R = d / 2.0 + 1.0
    if rin < 4:
        return frame
    R = min(R, rin - 3)
    yy, xx = np.mgrid[0:h, 0:w]
    r = np.sqrt((xx + 0.5 - cx) ** 2 + (yy + 0.5 - cy) ** 2)
    a[:, :, 3] *= np.clip((rin - r) / (rin - R), 0, 1)
    return Image.fromarray(a.clip(0, 255).astype(np.uint8), "RGBA")


def glow_frame(frame, pads, cx, cy, d, colour):
    l, t, rr, b = pads
    out = padded(round_off(frame, cx, cy, d), pads)
    W, H = out.size
    ccx, ccy = cx + l, cy + t
    yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
    r = np.sqrt((xx + 0.5 - ccx) ** 2 + (yy + 0.5 - ccy) ** 2)
    R = d / 2.0
    alpha = STRENGTH * np.exp(-0.5 * (np.maximum(r - R * 0.35, 0) / (R * 1.15)) ** 2)
    edge = np.minimum(np.minimum(xx + 0.5, W - xx - 0.5), np.minimum(yy + 0.5, H - yy - 0.5))
    alpha *= np.clip(edge / max(2.0, R * 0.9), 0, 1)          # fade out before every image edge
    halo = np.zeros((H, W, 4), np.float32)
    halo[:, :, :3] = colour
    halo[:, :, 3] = alpha * 255
    g = Image.fromarray(halo.clip(0, 255).astype(np.uint8), "RGBA")
    g.alpha_composite(out)
    # a little more heat in the lens: lift toward a pale version of the colour, strongest at the centre
    o = np.asarray(g, np.float32).copy()
    hot = np.array(colour, np.float32) * 0.45 + 255 * 0.55
    k = 0.42 * np.exp(-0.5 * (r / (R * 0.38)) ** 2) * (o[:, :, 3] / 255.0)
    o[:, :, :3] = o[:, :, :3] + (hot - o[:, :, :3]) * k[:, :, None]
    return Image.fromarray(o.clip(0, 255).astype(np.uint8), "RGBA")


def walk_components(t):
    """Yield (container list, component, tab or None) for every component, tabs and local definitions alike."""
    pd = t["pageData"]
    for tb in pd["tabs"]:
        for c in tb["componentDefinition"].get("componentsData", []):
            yield tb["componentDefinition"]["componentsData"], c, tb
    for d in pd["componentDefinitions"]["localComponentDefinitions"]:
        for c in d["value"].get("componentsData", []):
            yield d["value"]["componentsData"], c, None


def led_images(c):
    cd = c.get("componentData", {})
    d = cd.get("data", {})
    if cd.get("type") == "Image" and d.get("imageType") == "FilmStrip" and LED_RX.match(d.get("image", "")):
        return [d["image"]], max(1, int(d.get("numFrames", 1)))
    if (cd.get("type") == "Button" and c.get("bounds", {}).get("acceptsHWFocus") == "No"
            and LED_RX.match(d.get("onImage", "") or "") and LED_RX.match(d.get("offImage", "") or "")):
        return [d["offImage"], d["onImage"]], 0
    return None, None


def rect(c):
    return [int(round(float(v))) for v in c["bounds"]["bounds"].split()[:4]]


def overlaps(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def room(tab, me, box, want):
    """Largest growth per side (left, top, right, bottom; each up to want px) that keeps the LED on the screen and its
    relation to every Q-Link frame of its tab: clear of a frame it was outside, inside a frame it was inside, and no
    new uneven gap (the SDK validator's checks)."""
    x, y, w, h = box
    rects, others = [], []
    if tab:
        for r in tab.get("qlinkBoundsData") or []:
            try:
                rx, ry, rw, rh = [float(v) for v in str(r).split()]
                rects.append((rx, ry, rx + rw, ry + rh))
            except ValueError:
                pass
        for ch in tab["componentDefinition"].get("componentsData", []):
            if ch is me:
                continue
            try:
                bx, by, bw, bh = [float(v) for v in ch["bounds"]["bounds"].split()[:4]]
            except (KeyError, ValueError):
                continue
            if bw * bh < 0.5 * 1280 * 628:
                others.append((bx, by, bx + bw, by + bh))

    def uneven(r, b):
        ins = [o for o in others if o[0] >= r[0] and o[1] >= r[1] and o[2] <= r[2] and o[3] <= r[3]] + [b]
        g = (min(o[0] for o in ins) - r[0], min(o[1] for o in ins) - r[1],
             r[2] - max(o[2] for o in ins), r[3] - max(o[3] for o in ins))
        return abs(g[0] - g[2]) > 12 or abs(g[1] - g[3]) > 12

    b0 = (x, y, x + w, y + h)

    def ok(p):
        b = (x - p[0], y - p[1], x + w + p[2], y + h + p[3])
        if b[0] < 0 or b[1] < 0 or b[2] > 1280 or b[3] > 628:
            return False
        for r in rects:
            ix, iy = min(r[2], b[2]) - max(r[0], b[0]), min(r[3], b[3]) - max(r[1], b[1])
            if ix <= 0 or iy <= 0:
                continue
            if not (b[0] >= r[0] and b[1] >= r[1] and b[2] <= r[2] and b[3] <= r[3]):
                return False
            if uneven(r, b) and not uneven(r, b0):
                return False
        return True

    p = [0, 0, 0, 0]
    grew = True
    while grew:
        grew = False
        for s in range(4):
            if p[s] < want:
                q = list(p)
                q[s] += 1
                if ok(q):
                    p = q
                    grew = True
    return p


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("skins")
    ap.add_argument("--preview")
    ap.add_argument("--stamp")
    ap.add_argument("--skip", nargs="*", default=[])
    a = ap.parse_args()
    tp = os.path.join(a.skins, "TUI.json")
    raw = open(tp, "rb").read()
    if a.stamp and os.path.isfile(a.stamp) and open(a.stamp).read().strip() == hashlib.sha1(raw).hexdigest():
        print("led_glow: already applied to these skins, nothing to do")
        return
    t = json.loads(raw.decode("utf-8"))

    # 1. LED images and every component that shows them
    uses = {}
    for lst, c, tab in walk_components(t):
        imgs, n = led_images(c)
        if not imgs or any(i in a.skip for i in imgs) or any("preset" in i for i in imgs):
            continue
        uses.setdefault(tuple(imgs), {"n": n, "comps": []})["comps"].append((lst, c, tab))
    if not uses:
        print("led_glow: no LED images found")
        return

    # 2. glow each image (or pair), pad, grow bounds
    done, preview_jobs = [], []
    for imgs, u in uses.items():
        n = u["n"]
        if n == 0:   # Button pair: [off, on]
            frames = [Image.open(os.path.join(a.skins, i)).convert("RGBA") for i in imgs]
            orient = None
        else:
            frames, orient = frames_of(Image.open(os.path.join(a.skins, imgs[0])).convert("RGBA"), n)
        if len({f.size for f in frames}) != 1:
            print("led_glow: %s frames differ in size, skipped" % (imgs,))
            continue
        fw, fh = frames[0].size
        cx, cy, d = lens_of(frames)
        lit = [litness(f, cx, cy, d) for f in frames]
        scores = [s for s, _ in lit]
        mx, mn = max(scores), min(scores)
        is_lit = [(s > 150) or (s >= 0.85 * mx and mx >= 1.12 * max(mn, 1)) for s in scores]
        if any(is_lit) and not all(is_lit):
            # measure the lens on the unlit frames: a lit frame's own glow would make it look bigger
            cx, cy, d = lens_of([f for f, on in zip(frames, is_lit) if not on])
            lit = [litness(f, cx, cy, d) for f in frames]
        if not any(is_lit) or all(is_lit) and mx < 150:
            print("led_glow: %s has no lit frame (%s), skipped" % (imgs, [round(s) for s in scores]))
            continue
        # an unlit lens that is nearly as lit as the lit one gets darkened, so off reads as off
        weak = mx < 1.5 * max(mn, 1) and not all(is_lit)
        want = max(0, int(math.ceil((d * SPREAD - min(fw, fh)) / 2)))
        pads = [want] * 4
        for lst, c, tab in u["comps"]:
            x, y, w, h = rect(c)
            s = w / float(fw)
            got = room(tab, c, (x, y, w, h), int(want * s))
            pads = [min(pads[i], int(got[i] / max(s, 1e-6))) for i in range(4)]
        if max(pads) < 2:
            pads = [0, 0, 0, 0]
        new = []
        for f, on, (_, col) in zip(frames, is_lit, lit):
            if on:
                new.append(glow_frame(f, pads, cx, cy, d, col))
            else:
                new.append(padded(dim_frame(f, cx, cy, d) if weak else f, pads))
        if n == 0:
            for i, f in zip(imgs, new):
                f.save(os.path.join(a.skins, i), optimize=True)
        else:
            join(new, orient).save(os.path.join(a.skins, imgs[0]), optimize=True)
        for lst, c, tab in u["comps"]:
            x, y, w, h = rect(c)
            s = w / float(fw)
            l, tp_, r, b = [int(round(p * s)) for p in pads]
            nb = [x - l, y - tp_, w + l + r, h + tp_ + b]
            c["bounds"]["bounds"] = "%d %d %d %d" % tuple(nb)
            # draw the LED under any touch control its halo now reaches
            for j, o in enumerate(lst):
                if o is c:
                    break
                if o.get("componentData", {}).get("type") == "Image":
                    continue
                try:
                    if overlaps(nb, rect(o)):
                        lst.insert(j, lst.pop(lst.index(c)))
                        break
                except (KeyError, ValueError):
                    pass
            if tab:
                preview_jobs.append((tab["tabName"], (x, y, w, h), nb, frames, new, is_lit, weak))
        done.append("%s pads l/t/r/b %s of %d wanted, lit frames %s%s" % (
            "+".join(imgs), pads, want, [i for i, v in enumerate(is_lit) if v], ", off lens dimmed" if weak else ""))

    out = json.dumps(t, indent=4, ensure_ascii=False) if raw.lstrip().startswith(b"{\n") else json.dumps(t, ensure_ascii=False)
    open(tp, "wb").write(out.encode("utf-8"))
    if a.stamp:
        os.makedirs(os.path.dirname(a.stamp) or ".", exist_ok=True)
        open(a.stamp, "w").write(hashlib.sha1(out.encode("utf-8")).hexdigest())
    for line in done:
        print("led_glow: " + line)

    # 3. previews: lay the new frame over the one each preview shows
    if a.preview and os.path.isdir(a.preview):
        for fn in sorted(os.listdir(a.preview)):
            m = re.match(r"^.+? - (.+?)( \(clean\))?\.png$", fn)
            if not m:
                continue
            jobs = [j for j in preview_jobs if j[0] == m.group(1)]
            if not jobs:
                continue
            pv = Image.open(os.path.join(a.preview, fn)).convert("RGBA")
            if pv.size != (1280, 628):
                continue
            for tab, (x, y, w, h), nb, old, new, is_lit, weak in jobs:
                region = np.asarray(pv.crop((x, y, x + w, y + h)).convert("RGB"), np.float32)
                best, bi = None, 0
                for i, f in enumerate(old):
                    fr = np.asarray(f.resize((w, h)) if f.size != (w, h) else f, np.float32)
                    al = fr[:, :, 3:4] / 255.0
                    err = float((np.abs(region - fr[:, :, :3]) * al).sum() / max(1.0, al.sum()))
                    if best is None or err < best:
                        best, bi = err, i
                if not is_lit[bi] and not weak:
                    continue
                g = new[bi]
                if g.size != (nb[2], nb[3]):
                    g = g.resize((nb[2], nb[3]), Image.LANCZOS)
                pv.alpha_composite(g, (nb[0], nb[1]))
            pv.convert("RGB").save(os.path.join(a.preview, fn))


if __name__ == "__main__":
    main()
