"""Channel logos made ready for the guide: clean/<name>.png for every logo in the repo.

The logos here are 800x800 squares with the logo small in the middle of a white background. Shown in the guide as
they are (or with only the white made clear) they come out tiny, and dark ones disappear on the dark guide. For each
one this makes a version with:
  - the background made clear (from the edges in, so white inside the logo stays),
  - the empty space around the logo cut off (so it fills its spot in the guide),
  - dark grey / black lettering turned light (so it shows on the dark guide),
  - at most 600 x 300.

Josh IPTV uses clean/ on every device, so a logo looks the same everywhere and never depends on a device tidying it.
Runs with the guide; only new or changed logos are redone.
"""
import glob
import hashlib
import json
import os

from PIL import Image

OUT = "clean"
STAMP = os.path.join(OUT, "stamps.json")


def clean(path):
    im = Image.open(path).convert("RGBA")
    w, h = im.size
    px = im.load()
    corners = [px[0, 0], px[w - 1, 0], px[0, h - 1], px[w - 1, h - 1]]
    if all(c[3] > 240 for c in corners):
        r0, g0, b0 = (sum(c[k] for c in corners) / 4 for k in range(3))
        if all(abs(c[0] - r0) + abs(c[1] - g0) + abs(c[2] - b0) < 40 for c in corners):
            dist = lambda c: abs(c[0] - r0) + abs(c[1] - g0) + abs(c[2] - b0)
            seen = bytearray(w * h)
            stack = [(x, 0) for x in range(w)] + [(x, h - 1) for x in range(w)] + [(0, y) for y in range(h)] + [(w - 1, y) for y in range(h)]
            while stack:
                x, y = stack.pop()
                i = y * w + x
                if seen[i]:
                    continue
                seen[i] = 1
                c = px[x, y]
                d = dist(c)
                if d >= 120:
                    continue
                if d < 60:
                    px[x, y] = (c[0], c[1], c[2], 0)
                    if x > 0: stack.append((x - 1, y))
                    if x < w - 1: stack.append((x + 1, y))
                    if y > 0: stack.append((x, y - 1))
                    if y < h - 1: stack.append((x, y + 1))
                else:
                    px[x, y] = (c[0], c[1], c[2], int(c[3] * (d - 60) / 60))
    # dark grey / black lettering turns light
    tot = n = 0
    grey = lambda c: max(c[:3]) - min(c[:3]) < 40
    lum = lambda c: 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
    for y in range(h):
        for x in range(w):
            c = px[x, y]
            if c[3] > 128 and grey(c):
                tot += lum(c); n += 1
    if n and tot / n < 140:
        for y in range(h):
            for x in range(w):
                c = px[x, y]
                if c[3] > 0 and grey(c):
                    l = lum(c)
                    if l < 160:
                        v = round(255 - l * 0.3)
                        px[x, y] = (v, v, v, c[3])
    # cut off the empty space (anything nearly clear), keeping a small margin
    alpha = im.getchannel("A").point(lambda a: 255 if a > 24 else 0)
    bb = alpha.getbbox()
    if bb:
        m = max(2, round(max(bb[2] - bb[0], bb[3] - bb[1]) * 0.02))
        bb = (max(0, bb[0] - m), max(0, bb[1] - m), min(w, bb[2] + m), min(h, bb[3] + m))
        im = im.crop(bb)
    im.thumbnail((600, 300), Image.LANCZOS)
    return im


def main():
    os.makedirs(OUT, exist_ok=True)
    try:
        stamps = json.load(open(STAMP))
    except Exception:
        stamps = {}
    done = 0
    for f in sorted(glob.glob("*.png")):
        h = hashlib.sha1(open(f, "rb").read()).hexdigest()
        out = os.path.join(OUT, f)
        if stamps.get(f) == h and os.path.exists(out):
            continue
        try:
            clean(f).save(out, optimize=True)
            stamps[f] = h
            done += 1
        except Exception as e:
            print(f"WARNING {f}: {e}")
    json.dump(stamps, open(STAMP, "w"), indent=1, sort_keys=True)
    print(f"clean logos: {done} made")


if __name__ == "__main__":
    main()
