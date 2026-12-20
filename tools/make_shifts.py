"""Builds src/shifts.h: where spots go on the full map when their true place falls outside the drawn area.

The full map is a simplified picture, so a correct position can land beside the area it belongs to (mostly on map
14), and some hidden areas aren't drawn at all. For every fixed spot and random candidate of the maps' point sets
this compares the icon's place with the picture and stores a small shift onto the area, or that its area isn't drawn.

Usage: python tools/make_shifts.py [recomp folder]   (needs Pillow and numpy)
"""
import io
import os
import struct
import sys
import zlib

import numpy as np
from PIL import Image

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gamedata as gd

T_POINTS, T_AREAS, T_TEX = 0x52776AB1, 0x6FF78212, 0x241F5DEB
MODEL_DUMMY = 38   # placeholders parked far outside the map
HALF = 5.6         # half an icon at the default size, in map units (the map is 256 x 256)
MAX_OUTSIDE = 0.35 # an icon may hang over the area's edge this much before it is moved
REACH = 16         # farthest move; an area farther from all its spots than this isn't drawn
NOT_DRAWN = -128
# From the game: world size per map (table behind main+0x50094C) and the whole map's scale and offset (cUIOWholeMap).
WORLD = [60000, 60000, 42000, 50000, 50000, 60000, 70000, 50000, 52000, 30000, 30000, 64000, 60000, 60000, 60000,
         30000, 30000, 53000, 40000, 30000, 20000, 30000, 60000, 50000, 60000, 30000, 60000, 60000]
VIEW = [None, (1.0, 0.0, 0.0), (1.0, 0.0, -6.7), (1.102, 3.0, 2.0),
        (1.042, 0.0, 0.0), (1.0, 0.0, 0.0), (1.05, 0.0, 0.0), (1.084, -2.0, 1.0),
        (0.933, -2.0, 5.0), (1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 0.0, 0.0),
        (1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.305, -7.0, 0.0),
        (1.0, 0.0, 0.0), (1.625, 1.0, 21.0), (1.625, -9.0, 4.0), (1.0, 0.0, 0.0),
        (1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 0.0, 0.0),
        (1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.6, 0.0, -5.0)]


def arc(path):
    a = open(path, 'rb').read()
    return {(n, t): zlib.decompress(a[o:o + c]) for _, n, t, c, _, o in gd.arc_entries(a)}


def decode(tex):
    """Mip 0 of a block-linear MT texture (BC1 or BC3)."""
    w2 = struct.unpack_from('<I', tex, 8)[0]
    mips, width, height = w2 & 0x3F, (w2 >> 6) & 0x1FFF, (w2 >> 19) & 0x1FFF
    bpb, fourcc = {19: (8, b'DXT1'), 23: (16, b'DXT5')}[tex[0xD]]
    rows, pitch, bh = (height + 3) // 4, (width + 3) // 4 * bpb, 16
    while bh > 1 and rows <= bh // 2 * 8:
        bh //= 2
    src, out = tex[0x18 + 4 * (mips - 1):], bytearray(pitch * rows)
    for y in range(rows):
        for x in range(0, pitch, 16):
            gob = ((y // 8 // bh * ((pitch + 63) // 64) + x // 64) * bh + y // 8 % bh) * 512
            r, c = y % 8, x % 64
            at = gob + (c // 32 << 8 | r // 2 << 6 | c % 32 // 16 << 5 | r % 2 << 4)
            out[y * pitch + x:y * pitch + x + 16] = src[at:at + 16]
    dds = struct.pack('<4sIIIIIII44xII4s20xI16x', b'DDS ', 124, 0x81007, height, width, len(out), 0, 1, 32, 4, fourcc, 0x1000)
    return Image.open(io.BytesIO(dds + bytes(out))).convert('RGBA')


def spots(d):
    """(area, x, z) of the fixed spots and the random candidates."""
    u = lambda o: struct.unpack_from('<II', d, o)
    rnd, out = struct.unpack_from('<I', d, 0x18)[0] + 0x34, []
    for a in range(struct.unpack_from('<I', d, 8)[0]):
        off, n = u(0x34 + 8 * a)
        for r in range(0x34 + off, 0x34 + off + 36 * n, 36):
            if d[r + 31] != MODEL_DUMMY:
                x, _, z = struct.unpack_from('<3f', d, r + 4)
                out.append((a, x, z))
        off, n = u(rnd + 8 * a)
        for g in range(n):
            o, k = u(rnd + off + 8 * g)
            for r in range(rnd + o, rnd + o + 28 * k, 28):
                x, _, z = struct.unpack_from('<3f', d, r)
                out.append((a, x, z))
    return out


def blobs(img):
    """Masks of the drawn areas at 256 x 256: the connected colored parts, without digits, paths and outlines."""
    p = np.array(img.resize((256, 256), Image.NEAREST)).astype(int)
    on = (p[..., 3] > 100) & (p[..., :3].max(2) > 40)
    seen, out = np.zeros_like(on), []
    for y0, x0 in zip(*np.nonzero(on)):
        if seen[y0, x0]:
            continue
        todo, cells = [(y0, x0)], []
        seen[y0, x0] = True
        while todo:
            y, x = todo.pop()
            cells.append((y, x))
            for v, h in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                if 0 <= v < 256 and 0 <= h < 256 and on[v, h] and not seen[v, h]:
                    seen[v, h] = True
                    todo.append((v, h))
        c = np.array(cells)
        flat = (p[c[:, 0], c[:, 1], :3].min(1) > 250).mean() > 0.9  # digits and the camp icon are plain white
        if len(c) >= 40 and not flat:
            m = np.zeros_like(on)
            m[c[:, 0], c[:, 1]] = True
            out.append(m)
    return out


def outside(total, x, y):
    """Share of an icon at x, y that isn't over the area (total: the mask's summed-area table)."""
    x0, x1, y0, y1 = (int(np.clip(round(v), 0, 256)) for v in (x - HALF, x + HALF, y - HALF, y + HALF))
    return 1 - (total[y1, x1] - total[y0, x1] - total[y1, x0] + total[y0, x0]) / (2 * HALF) ** 2


def main(args):
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.abspath(args[0] if args else os.path.join(here, '..', '..'))
    native, rows = os.path.join(root, 'data', gd.NATIVE), []
    steps = sorted(((dx / 2, dy / 2) for dx in range(-2 * REACH, 2 * REACH + 1) for dy in range(-2 * REACH, 2 * REACH + 1)
                    if dx * dx + dy * dy <= 4 * REACH * REACH), key=lambda s: s[0] ** 2 + s[1] ** 2)
    for m in range(1, 28):
        files = arc(os.path.join(native, 'loc', 'arc', 'stage', 'map_com', 'm%02d.arc' % m))
        get = lambda t: next((v for (n, k), v in files.items() if k == t and n.endswith('m%02dd' % m)), None)
        points, areas = get(T_POINTS), get(T_AREAS)
        if not points:
            continue
        pic = next(v for (n, k), v in arc(os.path.join(native, 'eng', 'arc', 'stage', 'map_com', 'm%02d_eng.arc' % m)).items()
                   if k == T_TEX and n.endswith('map_%02ddn_BM_NOMIP' % m))
        masks = blobs(decode(pic))
        scale, ox, oy = VIEW[m]
        scale *= 256 / WORLD[m]
        by_area = {}
        for a, x, z in spots(points):
            wx, wz = struct.unpack_from('<2i', areas, 8 + 20 * a)
            by_area.setdefault(a, []).append((x, z, (x + wx) * scale + 2 * ox + 128, (z + wz) * scale + 2 * oy + 128))
        moved = 0
        for a, pts in sorted(by_area.items()):
            def far(mask):
                ys, xs = np.nonzero(mask)
                return np.mean([np.sqrt(((xs + .5 - p[2]) ** 2 + (ys + .5 - p[3]) ** 2).min()) for p in pts])
            best = min(masks, key=far)
            drawn = far(best) <= 6
            total = np.pad(best.astype(int).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
            for x, z, px, py in pts:
                if not drawn:
                    rows.append((m, a, round(x), round(z), NOT_DRAWN, 0))
                elif outside(total, px, py) > MAX_OUTSIDE:
                    dx, dy = min(steps, key=lambda s: np.hypot(*s) + 25 * max(0, outside(total, px + s[0], py + s[1]) - MAX_OUTSIDE))
                    if dx or dy:
                        rows.append((m, a, round(x), round(z), int(dx * 4), int(dy * 4)))
                        moved += 1
            if not drawn:
                print('map %d area %d: not drawn (%d spots)' % (m, a, len(pts)))
        print('map %d: %d of %d spots moved' % (m, moved, sum(map(len, by_area.values()))))
    rows = sorted(set(rows))
    with open(os.path.join(here, '..', 'src', 'shifts.h'), 'w', encoding='utf-8', newline='\n') as f:
        f.write('// Generated by tools/make_shifts.py from the maps. Do not edit.\n'
                '// Spots whose place on the full map is off the drawn area: map, area, shift in quarter map units\n'
                '// (SHIFT_NOT_DRAWN: the map has no such area), world x and z within the area.\n'
                '#define SHIFT_NOT_DRAWN %d\n#define SHIFT_COUNT %d\n' % (NOT_DRAWN, len(rows)))
        f.write('static const Shift g_shifts[SHIFT_COUNT] = {\n')
        for m, a, x, z, dx, dy in rows:
            f.write('    {%d, %d, %d, %d, %d, %d},\n' % (m, a, dx, dy, x, z))
        f.write('};\n')
    print('wrote src/shifts.h (%d entries)' % len(rows))


if __name__ == '__main__':
    main(sys.argv[1:])
