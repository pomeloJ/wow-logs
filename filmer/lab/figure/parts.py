"""An experiment: the parts a person in the replay is put together from (server/app/figures.js, geos()),
made in Blender instead of out of three.js's balls and tubes, and written out for the replay to wear.

    blender -b --python parts.py -- OUT.json [OUT.blend] [--js server/app/parts.js] [--from FILE.blend]

--js writes the parts as the replay reads them (server/app/parts.js: for each, its triangles' points as 16-bit
numbers of a tenth of a millimetre, in base64).

Each part keeps the name, the size and the joint (its own zero point) of the one it stands in for, so the
replay moves it as it moved the old one. Parts are thought of here as three.js has them (y up, facing +z);
in the .blend they stand z up, and can be reshaped by hand there and written out again with --from FILE.
"""
import json
import math
import sys

import bmesh
import bpy

args = sys.argv[sys.argv.index("--") + 1:]
SRC = args[args.index("--from") + 1] if "--from" in args else None
JS = args[args.index("--js") + 1] if "--js" in args else None
rest = [a for k, a in enumerate(args) if a not in ("--from", "--js") and (k == 0 or args[k - 1] not in ("--from", "--js"))]
OUT = rest[0]
BLEND = rest[1] if len(rest) > 1 else None

PARTS = {}                                                     # name -> (points, faces, bevel)


def loft(rings, n=8, flat=True, bevel=0.008, wave=None, open_=False):
    """Rings from the bottom up, each (y, rx, rz[, cz[, cx]]); flat: a face, not a corner, looks forward."""
    pts, faces = [], []
    ph = math.pi / n if flat else 0
    for y, rx, rz, *c in rings:
        cz, cx = (c + [0, 0])[:2]
        for k in range(n):
            a = ph + math.tau * k / n
            w = wave(k, y) if wave else 1
            pts.append((cx + rx * w * math.sin(a), y, cz + rz * w * math.cos(a)))
    for r in range(len(rings) - 1):
        for k in range(n):
            a, b = r * n + k, r * n + (k + 1) % n
            faces.append((a, b, b + n, a + n))
    if not open_:
        faces.append(tuple(range(n - 1, -1, -1)))
        faces.append(tuple(range((len(rings) - 1) * n, len(rings) * n)))
    return pts, faces, bevel


def side(profile, widths, bevel=0.008):
    """A shape seen from the side: (z, y) points around, with half its width at each."""
    n = len(profile)
    pts = [(-w, y, z) for (z, y), w in zip(profile, widths)] + [(w, y, z) for (z, y), w in zip(profile, widths)]
    faces = [(k, (k + 1) % n, (k + 1) % n + n, k + n) for k in range(n)]
    faces += [tuple(range(n - 1, -1, -1)), tuple(range(n, 2 * n))]
    return pts, faces, bevel


def ico(r, y=0, z=0, sx=1, sy=1, sz=1, sub=1, bevel=0):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=sub, radius=r)
    pts = [(v.co.x * sx, v.co.z * sy + y, -v.co.y * sz + z) for v in bm.verts]
    faces = [tuple(v.index for v in f.verts) for f in bm.faces]
    bm.free()
    return pts, faces, bevel


def mesh(pts, faces, bevel=0):
    return pts, faces, bevel


# ------------------------------------------------------------------ legs
PARTS["thigh"] = loft([(-0.46, 0.058, 0.06), (-0.42, 0.076, 0.08), (-0.2, 0.098, 0.105, 0.008), (-0.02, 0.108, 0.108), (0.04, 0.07, 0.07)], n=6)
PARTS["shin"] = loft([(-0.435, 0.056, 0.06), (-0.38, 0.064, 0.068), (-0.14, 0.088, 0.098, -0.012), (-0.02, 0.08, 0.082), (0.03, 0.06, 0.06)], n=6)
PARTS["knee"] = loft([(-0.07, 0.045, 0.03, 0.03), (-0.02, 0.078, 0.06, 0.03), (0.04, 0.07, 0.055, 0.03), (0.075, 0.035, 0.025, 0.03)], n=6, bevel=0.005)
PARTS["cuff"] = loft([(-0.375, 0.09, 0.094), (-0.34, 0.1, 0.104), (-0.27, 0.112, 0.116), (-0.262, 0.1, 0.104)], n=6, bevel=0.005)
PARTS["boot"] = side([(-0.11, -0.49), (0.2, -0.49), (0.225, -0.465), (0.2, -0.425), (0.1, -0.385), (0.07, -0.33), (-0.09, -0.33), (-0.115, -0.44)],
                     [0.078, 0.07, 0.062, 0.066, 0.082, 0.084, 0.084, 0.08], bevel=0.012)
# ------------------------------------------------------------------ trunk
PARTS["pelvis"] = loft([(-0.1, 0.13, 0.095), (-0.04, 0.185, 0.125), (0.09, 0.19, 0.125)], n=8)
# the trunk tapers from a broad chest to the waist (at the belt) and out again over the hips; each ring of the abdomen
# lies flush with the chest's above it and the pelvis's below, so the three read as one
PARTS["abdomen"] = loft([(-0.13, 0.19, 0.125), (-0.01, 0.176, 0.117), (0.06, 0.18, 0.12), (0.12, 0.184, 0.12)], n=8)
PARTS["chest"] = loft([(-0.2, 0.18, 0.12), (-0.08, 0.222, 0.146, 0.008), (0.04, 0.272, 0.168, 0.016), (0.12, 0.285, 0.17, 0.012), (0.17, 0.235, 0.14, 0.004), (0.2, 0.11, 0.085)], n=8, bevel=0.012)
PARTS["belt"] = loft([(-0.04, 0.204, 0.138), (-0.03, 0.214, 0.146), (0.03, 0.214, 0.146), (0.04, 0.204, 0.138)], n=8, bevel=0)
PARTS["neck"] = loft([(-0.06, 0.078, 0.078), (0.06, 0.066, 0.066)], n=6, bevel=0)
# a breastplate with a ridge down the middle (its back at z 0, lying on the chest)
PARTS["plate"] = mesh([(-0.2, 0.13, 0), (0, 0.15, 0.02), (0.2, 0.13, 0), (0.215, -0.02, 0), (0, -0.17, 0), (-0.215, -0.02, 0),
                       (0, 0.1, 0.085), (0, -0.07, 0.07), (-0.12, 0.03, 0.062), (0.12, 0.03, 0.062)],
                      [(0, 8, 6), (0, 6, 1), (1, 6, 9), (1, 9, 2), (2, 9, 3), (3, 9, 7), (3, 7, 4), (4, 7, 5), (5, 7, 8), (5, 8, 0), (8, 7, 6), (6, 7, 9)], 0.006)
# ------------------------------------------------------------------ head
PARTS["head"] = loft([(-0.192, 0.068, 0.07, 0.045), (-0.14, 0.12, 0.122, 0.028), (-0.05, 0.158, 0.165, 0.008), (0.035, 0.172, 0.18, 0), (0.115, 0.165, 0.172, -0.006),
                      (0.175, 0.115, 0.12, -0.01), (0.2, 0.05, 0.05, -0.01)], n=8, bevel=0.01)
PARTS["nose"] = mesh([(-0.028, -0.035, -0.02), (0.028, -0.035, -0.02), (0, 0.04, -0.02), (0, -0.03, 0.04)], [(0, 2, 1), (0, 3, 2), (1, 2, 3), (0, 1, 3)], 0.003)
PARTS["hair"] = None                                          # made below (hair()), once the head is known
PARTS["helm"] = loft([(-0.075, 0.212, 0.218), (-0.055, 0.226, 0.232), (0.05, 0.226, 0.232), (0.14, 0.175, 0.18), (0.2, 0.09, 0.1), (0.235, 0.02, 0.03)], n=8, bevel=0.008)
PARTS["guard"] = side([(-0.012, -0.075), (0.02, -0.06), (0.02, 0.06), (-0.012, 0.075)], [0.016, 0.02, 0.02, 0.016], bevel=0.003)
# a hood that leaves the face out, a great helm, a cap
PARTS["hood"] = loft([(-0.17, 0.185, 0.185, -0.075), (-0.03, 0.228, 0.215, -0.07), (0.1, 0.218, 0.222, -0.05), (0.19, 0.14, 0.16, -0.06), (0.245, 0.04, 0.06, -0.1)], n=8, bevel=0.01)
PARTS["great"] = loft([(-0.16, 0.2, 0.21), (-0.14, 0.216, 0.226), (0.09, 0.204, 0.214), (0.155, 0.17, 0.18), (0.17, 0.09, 0.1)], n=8, bevel=0.008)
PARTS["capTop"] = loft([(0.04, 0.208, 0.21), (0.1, 0.19, 0.195), (0.17, 0.12, 0.125), (0.2, 0.04, 0.04)], n=8, bevel=0.006)
# ------------------------------------------------------------------ arms
PARTS["upper"] = loft([(-0.335, 0.054, 0.055), (-0.3, 0.06, 0.064), (-0.11, 0.076, 0.082), (0, 0.08, 0.08), (0.035, 0.05, 0.05)], n=6)
PARTS["fore"] = loft([(-0.3, 0.046, 0.048), (-0.27, 0.058, 0.06), (-0.1, 0.072, 0.074), (-0.02, 0.062, 0.064), (0.03, 0.054, 0.056)], n=6)
PARTS["elbow"] = loft([(-0.055, 0.046, 0.05), (-0.022, 0.064, 0.068), (0.022, 0.064, 0.068), (0.055, 0.046, 0.05)], n=6, bevel=0.006)
PARTS["padPlate"] = loft([(-0.055, 0.17, 0.17), (-0.04, 0.184, 0.184), (0.05, 0.17, 0.17), (0.125, 0.11, 0.11), (0.17, 0.035, 0.035)], n=8, bevel=0.008)
PARTS["padSoft"] = loft([(-0.03, 0.13, 0.13), (0.04, 0.125, 0.125), (0.1, 0.08, 0.08), (0.13, 0.03, 0.03)], n=6, bevel=0.008)
# ------------------------------------------------------------------ cloth and steel
PARTS["robe"] = loft([(-0.66, 0.37, 0.37), (-0.33, 0.28, 0.28), (0, 0.215, 0.215)], n=16, bevel=0, open_=True,
                     wave=lambda k, y: 1 - (0.13 if k % 2 else 0) * min(1, -y / 0.33))
PARTS["blade"] = mesh([(0, 0.11, 0.014), (0.04, 0.11, 0), (0, 0.11, -0.014), (-0.04, 0.11, 0),
                       (0, 0.8, 0.012), (0.034, 0.8, 0), (0, 0.8, -0.012), (-0.034, 0.8, 0), (0, 0.95, 0)],
                      [(0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7), (4, 5, 8), (5, 6, 8), (6, 7, 8), (7, 4, 8), (3, 2, 1, 0)], 0)
_rim = [(-0.25, 0.3), (0, 0.34), (0.25, 0.3), (0.28, 0.02), (0.18, -0.22), (0, -0.38), (-0.18, -0.22), (-0.28, 0.02)]
PARTS["shield"] = mesh([(x, y, -0.02) for x, y in _rim] + [(x * 0.93, y * 0.93, 0.025) for x, y in _rim] + [(0, 0.3, 0.05), (0, -0.02, 0.07), (0, -0.33, 0.045)],
                       [(k, (k + 1) % 8, (k + 1) % 8 + 8, k + 8) for k in range(8)] + [tuple(range(8))]
                       + [(8, 9, 16), (9, 10, 16), (8, 16, 17, 15), (16, 10, 11, 17), (15, 17, 18, 14), (17, 11, 12, 18), (14, 18, 13), (18, 12, 13)], 0.006)
PARTS["maceHead"] = ico(0.13)
PARTS["orb"] = ico(0.095, sub=2)


_HEAD = [(-0.192, 0.068, 0.07, 0.045), (-0.14, 0.12, 0.122, 0.028), (-0.05, 0.158, 0.165, 0.008), (0.035, 0.172, 0.18, 0), (0.115, 0.165, 0.172, -0.006),
         (0.175, 0.115, 0.12, -0.01), (0.2, 0.05, 0.05, -0.01)]


def hair():
    """Hair lying close over the head (which figures.js makes 1.08 tall, the hair being set 0.02 up and 0.01 back): high over
    the brow with a fringe cut in points, lower over the ears, down to the nape behind, and a crown on top."""
    def head_at(y):                                            # the head's ring at this height of the hair, in the head's own measure
        y = (y + 0.02) / 1.08
        if y >= _HEAD[-1][0]:                                  # over the head's top ring: closing in to the top
            k = max(0.0, 1 - (y - _HEAD[-1][0]) / 0.02)
            return [_HEAD[-1][1] * k, _HEAD[-1][2] * k, _HEAD[-1][3]]
        for (y0, *r0), (y1, *r1) in zip(_HEAD, _HEAD[1:]):
            if y0 <= y <= y1:
                t = min(1, max(0, (y - y0) / (y1 - y0)))
                return [u + (v - u) * t for u, v in zip(r0, r1)]
        return list(_HEAD[0][1:])
    n, rings, pts, faces = 16, 5, [], []
    for j in range(rings):
        s_ = j / rings
        for k in range(n):
            a = math.tau * k / n
            edge = -0.12 + 0.2 * ((1 + math.cos(a)) / 2) ** 1.3
            if j == 0 and math.cos(a) > 0.5 and k % 2:          # the fringe: every other point in front cut lower
                edge -= 0.03
            y = edge + (0.205 - edge) * (1 - (1 - s_) ** 1.6) if j else edge
            rx, rz, cz = head_at(y)
            t = 0.018 if j else 0.01
            pts.append(((rx + t) * math.sin(a), y, cz + 0.01 + (rz + t) * math.cos(a)))
    pts.append((0, 0.226, -0.005))
    top = len(pts) - 1
    for j in range(rings - 1):
        for k in range(n):
            a, b = j * n + k, j * n + (k + 1) % n
            faces.append((a, b, b + n, a + n))
    for k in range(n):
        faces.append(((rings - 1) * n + k, (rings - 1) * n + (k + 1) % n, top))
    inner = [(x * 0.93, y, z * 0.93 - 0.002) for x, y, z in pts[:n]]   # an inside edge, so the hair has a thickness at its rim
    base = len(pts)
    pts += inner
    for k in range(n):
        faces.append((base + k, base + (k + 1) % n, (k + 1) % n, k))
    return pts, faces, 0


PARTS["hair"] = hair()


def join(*shapes, bevel=0):
    pts, faces = [], []
    for p, f, _ in shapes:
        faces += [tuple(i + len(pts) for i in face) for face in f]
        pts += p
    return pts, faces, bevel


def turned(shape, ax, move=(0, 0, 0)):
    """A shape leant about x (towards +z for a positive angle) and moved."""
    c, s_ = math.cos(ax), math.sin(ax)
    return [(x + move[0], y * c - z * s_ + move[1], y * s_ + z * c + move[2]) for x, y, z in shape[0]], shape[1], shape[2]


# a closed hand (it holds what is carried through its middle, front to back): knuckles to the front, the fingers
# curled under, the thumb laid down across them, and a cuff that flares at the wrist
PARTS["glove"] = join(loft([(-0.07, 0.032, 0.04, 0.012), (-0.056, 0.045, 0.06, 0.01), (-0.012, 0.05, 0.066, 0.008), (0.02, 0.046, 0.058, 0.002), (0.03, 0.068, 0.074),
                            (0.072, 0.066, 0.072), (0.082, 0.05, 0.056)], n=8, bevel=0),
                      turned(loft([(0, 0.017, 0.019), (0.035, 0.016, 0.017), (0.06, 0.011, 0.012)], n=5, bevel=0), 2.3, (0, 0.012, 0.05)))

def bow():
    """A recurved bow in the x-y plane, bent about the hand (as the half ring it stands in for), thick at the grip, and its string."""
    pts, faces, n = [], [], 13
    for k in range(n):
        u = math.pi * k / (n - 1)
        mid = math.sin(u)
        R = 0.44 + 0.07 * abs(math.cos(u)) ** 3
        t, w = 0.01 + 0.016 * mid ** 2, 0.014 + 0.012 * mid ** 2
        cx, cy = R * math.cos(u), R * math.sin(u)
        for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
            pts.append((cx + math.cos(u) * t * a, cy + math.sin(u) * t * a, w * b))
    for k in range(n - 1):
        for j in range(4):
            a, b = k * 4 + j, k * 4 + (j + 1) % 4
            faces.append((a, b, b + 4, a + 4))
    faces += [(0, 1, 2, 3), tuple(range(n * 4 - 1, n * 4 - 5, -1))]
    x0 = 0.44 + 0.07
    string = [(x, y, z) for x in (-x0, x0) for y, z in ((-0.004, -0.004), (0.004, -0.004), (0.004, 0.004), (-0.004, 0.004))]
    sf = [(0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7), (0, 3, 2, 1), (4, 5, 6, 7)]
    return join((pts, faces, 0), (string, sf, 0))


# a pointed hat with its point fallen back, and its brim; a bow; a tine of an antler, forked
PARTS["hat"] = loft([(-0.26, 0.205, 0.205), (-0.25, 0.21, 0.21), (-0.17, 0.165, 0.165, -0.004), (-0.15, 0.15, 0.15, -0.006), (0.02, 0.085, 0.085, -0.03),
                     (0.15, 0.04, 0.04, -0.085), (0.24, 0.012, 0.012, -0.16)], n=8, bevel=0.006)
PARTS["brim"] = loft([(-0.022, 0.335, 0.335), (-0.008, 0.35, 0.35), (0.004, 0.345, 0.345), (0.016, 0.2, 0.2)], n=10, bevel=0)
PARTS["bow"] = bow()
PARTS["tine"] = join(loft([(-0.1, 0.022, 0.022), (0.0, 0.017, 0.017, -0.006), (0.1, 0.005, 0.005, 0.004)], n=5, flat=False, bevel=0),
                     turned(loft([(0, 0.011, 0.011), (0.085, 0.003, 0.003)], n=4, flat=False, bevel=0), 0.95, (0, -0.02, 0)))


def lying(shape):
    """A shape made standing, laid along z (its top to the front)."""
    return turned(shape, math.pi / 2)


def across(shape, move=(0, 0, 0)):
    """A shape made standing, laid along x."""
    return [(y + move[0], x + move[1], z + move[2]) for x, y, z in shape[0]], shape[1], shape[2]


# ------------------------------------------------------------------ the rest of what a person wears or carries
PARTS["horn"] = loft([(-0.13, 0.046, 0.046), (-0.03, 0.036, 0.036), (0.06, 0.022, 0.022, 0.014), (0.13, 0.005, 0.005, 0.045)], n=5, flat=False, bevel=0)
PARTS["feather"] = side([(0, -0.15), (0.012, -0.05), (0.04, 0.03), (0.03, 0.11), (0, 0.15), (-0.03, 0.11), (-0.04, 0.03), (-0.012, -0.05)], [0.004] * 8, bevel=0)
PARTS["plume"] = loft([(-0.16, 0.03, 0.03), (-0.05, 0.055, 0.06), (0.06, 0.045, 0.06, -0.03), (0.16, 0.01, 0.02, -0.09)], n=5, bevel=0)
PARTS["axeHead"] = side([(-0.03, 0.05), (0.06, 0.04), (0.2, 0.14), (0.24, 0), (0.2, -0.14), (0.06, -0.04), (-0.03, -0.05)], [0.02, 0.018, 0.008, 0.002, 0.008, 0.018, 0.02], bevel=0)
PARTS["staff"] = loft([(-0.8, 0.03, 0.03), (-0.5, 0.034, 0.034, 0.006), (-0.2, 0.031, 0.031, -0.005, 0.005), (0.1, 0.03, 0.03, 0.006, -0.004), (0.4, 0.027, 0.027, -0.004),
                       (0.7, 0.03, 0.03, 0.003), (0.8, 0.024, 0.024)], n=6, bevel=0.004)
PARTS["prong"] = loft([(-0.1, 0.016, 0.016), (-0.03, 0.027, 0.027), (0.1, 0.003, 0.003)], n=4, flat=False, bevel=0)
PARTS["hoodTip"] = loft([(-0.11, 0.09, 0.09), (0, 0.06, 0.06), (0.11, 0.008, 0.008)], n=6, bevel=0)
PARTS["spike"] = loft([(-0.08, 0.04, 0.04), (0.08, 0.003, 0.003)], n=4, flat=False, bevel=0)
PARTS["ear"] = loft([(-0.045, 0.035, 0.02), (0.045, 0.004, 0.004)], n=4, flat=False, bevel=0)
PARTS["xguard"] = across(loft([(-0.155, 0.012, 0.02), (-0.13, 0.027, 0.032), (0, 0.02, 0.036), (0.13, 0.027, 0.032), (0.155, 0.012, 0.02)], n=6, bevel=0), (0, 0.1, 0))
PARTS["grip"] = loft([(-0.11, 0.026, 0.026), (-0.04, 0.032, 0.032), (0.04, 0.032, 0.032), (0.11, 0.026, 0.026)], n=6, bevel=0)
PARTS["pommel"] = ico(0.042, y=-0.12)
PARTS["boss"] = ico(0.08)
PARTS["strap"] = loft([(-0.24, 0.05, 0.046), (0.24, 0.05, 0.046)], n=4, bevel=0.004)
PARTS["snoutHead"] = loft([(-0.14, 0.12, 0.13), (-0.04, 0.155, 0.165), (0.08, 0.155, 0.165), (0.14, 0.1, 0.11)], n=8, bevel=0.008)
PARTS["snout"] = side([(-0.1, -0.065), (0.1, -0.05), (0.1, 0.02), (0.06, 0.055), (-0.1, 0.065)], [0.085, 0.06, 0.06, 0.066, 0.085], bevel=0.006)
# a fish's head: a wide jaw thrust forward under eyes set high, narrowing to a crest
PARTS["fishHead"] = loft([(-0.21, 0.1, 0.12, 0.04), (-0.15, 0.21, 0.25, 0.07), (-0.07, 0.255, 0.28, 0.07), (-0.03, 0.25, 0.25, 0.04), (0.04, 0.23, 0.2, 0.0),
                          (0.13, 0.2, 0.17, -0.02), (0.21, 0.14, 0.13, -0.03), (0.27, 0.05, 0.06, -0.04)], n=10, bevel=0.006)
PARTS["fin"] = side([(-0.06, -0.12), (0.06, -0.12), (0, 0.12)], [0.012, 0.012, 0.002], bevel=0)


def mouth():
    """A thin dark band laid across the front of the fish's jaw (where it is widest), following its facets."""
    n, ph = 10, math.pi / 10
    rx, rz, cz, y = 0.2519, 0.2613, 0.05125, -0.045            # the jaw's ring at that height, between those it is lofted from
    at = lambda a: (rx * math.sin(a), cz + rz * math.cos(a))
    edge = lambda k: at(ph + math.tau * k / n)
    mid = lambda k: tuple((u + v) / 2 for u, v in zip(edge(k), edge(k + 1)))
    line = [mid(-3)] + [edge(k) for k in (-2, -1, 0, 1)] + [mid(1)]
    pts, faces = [], []
    for x, z in line:
        for out, h in ((1.0, -0.016), (1.035, -0.016), (1.035, 0.012), (1.0, 0.012)):
            pts.append((x * out, y + h, cz + (z - cz) * out))
    for k in range(len(line) - 1):
        for j in range(4):
            a, b = k * 4 + j, k * 4 + (j + 1) % 4
            faces.append((a, b, b + 4, a + 4))
    faces += [(0, 1, 2, 3), tuple(range(len(line) * 4 - 1, len(line) * 4 - 5, -1))]
    return pts, faces, 0


PARTS["fishMouth"] = mouth()
PARTS["beak"] = loft([(-0.08, 0.06, 0.045), (0.08, 0.004, 0.004)], n=4, bevel=0)
# ------------------------------------------------------------------ beasts: made one unit big, and sized by figures.js for each kind
PARTS["beastTrunk"] = lying(loft([(-0.5, 0.2, 0.22), (-0.42, 0.4, 0.42), (-0.15, 0.46, 0.47), (0.2, 0.5, 0.53, 0.03), (0.42, 0.42, 0.45), (0.5, 0.22, 0.26)], n=8, bevel=0))
PARTS["beastHump"] = ico(1, sub=2, sy=0.8)
# a head narrowing to the front, with the brow high and the cheeks out; a muzzle narrowing and dropping to the nose
PARTS["beastHead"] = lying(loft([(-0.5, 0.34, 0.36, 0.02), (-0.34, 0.5, 0.48, -0.02), (-0.05, 0.52, 0.5, -0.04), (0.25, 0.46, 0.42, 0.0), (0.5, 0.36, 0.3, 0.06)], n=8, bevel=0))
PARTS["beastSnout"] = lying(loft([(-0.5, 0.5, 0.5), (-0.1, 0.48, 0.46, 0.02), (0.3, 0.4, 0.36, 0.08), (0.5, 0.3, 0.24, 0.14)], n=8, bevel=0))
PARTS["beastEar"] = loft([(-0.08, 0.06, 0.03), (0.08, 0.004, 0.004)], n=4, flat=False, bevel=0)
PARTS["beastEarRound"] = ico(0.07)
# a leg thick with muscle at the top, thin below the hock, on a paw that reaches forward
PARTS["beastLeg"] = loft([(-1.0, 0.82, 1.0, 0.38), (-0.92, 0.86, 1.06, 0.3), (-0.84, 0.52, 0.58, 0.04), (-0.6, 0.6, 0.66, -0.06), (-0.36, 0.86, 1.0, -0.02),
                          (-0.14, 1.22, 1.5, 0.06), (0.06, 1.05, 1.25, 0.06)], n=6, bevel=0)
# a short leg set out to the side (+x; figures.js turns it about for the left), on a wide flat foot: a seal's, a turtle's, a lizard's
PARTS["beastStub"] = loft([(-1.0, 1.3, 1.6, 0.5, 0.9), (-0.88, 1.3, 1.6, 0.5, 0.9), (-0.78, 0.8, 0.9, 0.2, 0.7), (-0.4, 0.9, 1.0, 0.0, 0.35), (0.05, 1.1, 1.2, 0, 0)], n=6, bevel=0)
PARTS["beastTail"] = loft([(-0.5, 0.05, 0.05), (-0.1, 0.075, 0.075), (0.3, 0.06, 0.06), (0.5, 0.015, 0.015)], n=5, bevel=0)

PARTS["spiderBody"] = ico(0.42)
PARTS["spiderHead"] = ico(0.24)
PARTS["spiderUp"] = loft([(0, 0.03, 0.03), (0.25, 0.046, 0.046), (0.5, 0.03, 0.03)], n=4, flat=False, bevel=0)
PARTS["spiderLow"] = loft([(-0.57, 0.005, 0.005), (-0.3, 0.036, 0.036), (0, 0.03, 0.03)], n=4, flat=False, bevel=0)



# ------------------------------------------------------------------ trees (scenery.js, scatter): metres, standing on y 0
import random


def lump(r, at=(0, 0, 0), sq=(1, 1, 1), seed=1, rough=0.14, sub=1):
    """An icosahedron with its points pushed in and out a little: a clump of leaves, a stone."""
    rr = random.Random(seed)
    pts, faces, _ = ico(1, sub=sub)
    out = []
    for x, y, z in pts:
        k = r * (1 + (rr.random() - 0.5) * 2 * rough)
        out.append((at[0] + x * k * sq[0], at[1] + y * k * sq[1], at[2] + z * k * sq[2]))
    return out, faces, 0


def bough(a, b, r0, r1, n=5):
    """A limb from a to b, r0 thick at a and r1 at b."""
    dx, dy, dz = (b[i] - a[i] for i in range(3))
    L = math.sqrt(dx * dx + dy * dy + dz * dz)
    pts, faces, _ = loft([(0, r0, r0), (L, r1, r1)], n=n, flat=False, bevel=0)
    ux, uy, uz = dx / L, dy / L, dz / L                        # turn +y onto the limb
    ax, az = uz, -ux                                           # about the axis y x u
    s_ = math.sqrt(ax * ax + az * az)
    ang = math.acos(max(-1, min(1, uy)))
    if s_ < 1e-6:
        rot = lambda v: v if uy > 0 else (v[0], -v[1], -v[2])
    else:
        ax, az = ax / s_, az / s_
        c, sn = math.cos(ang), math.sin(ang)
        def rot(v):                                            # Rodrigues, about (ax, 0, az)
            x, y, z = v
            d = ax * x + az * z
            cx, cy, cz = -az * y, az * x - ax * z, ax * y      # axis x v, the axis being (ax, 0, az)
            return (x * c + cx * sn + ax * d * (1 - c), y * c + cy * sn, z * c + cz * sn + az * d * (1 - c))
    return [tuple(q + o for q, o in zip(rot(v), a)) for v in pts], faces, 0


def tiers(spec, n=8, droop=0.22, seed=3):
    """A fir's crown: cones one above another, the rim of each cut in points that hang down."""
    rr, shapes = random.Random(seed), []
    for i, (R, y0, y1) in enumerate(spec):
        ph = rr.random() * math.tau
        rim = []
        for k in range(n):
            a = ph + math.tau * k / n
            out = R * (1.1 if k % 2 else 0.86)
            rim.append((out * math.sin(a), y0 - (droop if k % 2 else 0), out * math.cos(a)))
        pts = rim + [(0, y1, 0), (0, y0 + (y1 - y0) * 0.25, 0)]
        top, under = n, n + 1
        faces = [(k, (k + 1) % n, top) for k in range(n)] + [((k + 1) % n, k, under) for k in range(n)]
        shapes.append((pts, faces, 0))
    return join(*shapes)


def trunk(h, r0, r1, flare=1.5, n=6, lean=0.0):
    return loft([(0, r0 * flare, r0 * flare), (0.25, r0, r0), (h * 0.5, (r0 + r1) / 2, (r0 + r1) / 2, 0, lean * 0.4), (h, r1, r1, 0, lean)], n=n, flat=False, bevel=0)


PARTS["treePineTrunk"] = trunk(4.2, 0.24, 0.07)
PARTS["treePine"] = tiers([(1.5, 1.35, 3.1), (1.2, 2.2, 3.9), (0.9, 3.05, 4.6), (0.55, 3.9, 5.35)])
PARTS["treeBroadTrunk"] = join(trunk(2.9, 0.26, 0.14), bough((0, 2.0, 0), (0.75, 2.95, 0.3), 0.11, 0.05), bough((0, 2.3, 0), (-0.65, 3.1, -0.35), 0.1, 0.05))
PARTS["treeBroad"] = join(lump(1.2, (0, 3.35, 0), (1, 0.85, 1), 11), lump(0.9, (0.85, 2.95, 0.35), (1, 0.8, 1), 12), lump(0.92, (-0.75, 3.05, -0.4), (1, 0.8, 1), 13),
                          lump(0.82, (0.1, 4.0, -0.15), (1, 0.8, 1), 14), lump(0.7, (-0.2, 2.9, 0.75), (1, 0.8, 1), 15))
PARTS["treeBush"] = join(lump(0.62, (0, 0.5, 0), (1, 0.8, 1), 21), lump(0.48, (0.5, 0.38, 0.2), (1, 0.8, 1), 22), lump(0.44, (-0.42, 0.36, -0.25), (1, 0.8, 1), 23))
PARTS["treeGiantTrunk"] = join(trunk(5.8, 0.55, 0.3, flare=1.6, n=7), bough((0, 4.2, 0), (1.5, 5.1, 0.6), 0.22, 0.1), bough((0, 4.6, 0), (-1.4, 5.4, -0.7), 0.2, 0.1),
                               bough((0, 3.6, 0), (0.3, 4.6, -1.3), 0.18, 0.08))
PARTS["treeGiant"] = join(lump(2.4, (0, 6.3, 0), (1, 0.55, 1), 31), lump(1.7, (1.5, 5.2, 0.6), (1, 0.6, 1), 32), lump(1.5, (-1.4, 5.5, -0.7), (1, 0.6, 1), 33),
                          lump(1.3, (0.3, 5.0, -1.4), (1, 0.6, 1), 34), lump(1.4, (-0.4, 7.0, 0.5), (1, 0.55, 1), 35))
PARTS["treeDeadTrunk"] = trunk(2.6, 0.22, 0.08, n=5, lean=0.15)
PARTS["treeDead"] = join(bough((0.03, 1.7, 0), (0.85, 2.7, 0.2), 0.09, 0.03, 4), bough((0.6, 2.45, 0.14), (0.95, 3.2, -0.2), 0.04, 0.015, 4),
                         bough((0.05, 2.0, 0), (-0.75, 2.9, -0.3), 0.08, 0.025, 4), bough((-0.5, 2.6, -0.2), (-0.9, 3.4, 0.1), 0.035, 0.012, 4),
                         bough((0.1, 2.5, 0), (0.25, 3.6, 0.6), 0.07, 0.02, 4), bough((0.12, 2.3, 0), (-0.2, 2.9, 0.9), 0.05, 0.015, 4))


def palm():
    """Fronds: each a spine arching out and down, with leaflets cut in a zigzag, a thin plate with a face above and below."""
    shapes = []
    for f in range(7):
        a0 = math.tau * f / 7 + 0.3 * (f % 2)
        ca, sa = math.cos(a0), math.sin(a0)
        spine = []
        for k in range(7):
            t = k / 6
            spine.append((2.3 * t, 4.15 + 0.55 * math.sin(t * 2.2) - 1.1 * t * t))
        top, bot = [], []
        for k, (d, y) in enumerate(spine):
            w = 0.36 * math.sin(math.pi * min(1, (k + 0.3) / 6.3)) * (1.25 if k % 2 else 0.8)
            for side in (-1, 1):
                top.append((d, y, side * w))
        pts, faces = [], []
        for d, y, w in top:
            pts.append((d, y + 0.02, w)); pts.append((d, y - 0.02, w))
        for k in range(len(spine) - 1):
            a, b, c, e = 4 * k, 4 * k + 2, 4 * k + 4, 4 * k + 6                # top: left, right of this pair and the next
            faces += [(a, c, e, b), (a + 1, b + 1, e + 1, c + 1)]
        pts = [(x * sa + z * ca, y, x * ca - z * sa) for x, y, z in pts]
        shapes.append((pts, faces, 0))
    for k in range(3):
        shapes.append(lump(0.13, (0.22 * math.cos(k * 2.1), 3.95, 0.22 * math.sin(k * 2.1)), seed=40 + k))
    return join(*shapes)


PARTS["treePalmTrunk"] = loft([(0, 0.24, 0.24), (0.3, 0.18, 0.18), (1.0, 0.16, 0.16, 0, 0.05), (1.1, 0.19, 0.19, 0, 0.06), (2.0, 0.15, 0.15, 0, 0.16), (2.1, 0.18, 0.18, 0, 0.18),
                                (3.0, 0.13, 0.13, 0, 0.32), (3.1, 0.16, 0.16, 0, 0.34), (4.1, 0.12, 0.12, 0, 0.5)], n=6, flat=False, bevel=0)
PARTS["treePalm"] = palm()


def cactus():
    rib = lambda k, y: 0.84 if k % 2 else 1.0
    body = loft([(0, 0.2, 0.2), (0.15, 0.24, 0.24), (1.4, 0.23, 0.23), (1.85, 0.2, 0.2), (2.0, 0.1, 0.1)], n=8, wave=rib, flat=False, bevel=0)
    arm = lambda s, y0, out, up: join(bough((0.15 * s, y0, 0), (out * s, y0 + 0.05, 0), 0.12, 0.12, 6), loft([(y0, 0.13, 0.13, 0, out * s), (y0 + up, 0.12, 0.12, 0, out * s),
                                                                                                              (y0 + up + 0.15, 0.05, 0.05, 0, out * s)], n=8, wave=rib, flat=False, bevel=0))
    return join(body, arm(1, 0.85, 0.45, 0.55), arm(-1, 0.7, 0.42, 0.4))


PARTS["treeCactus"] = cactus()


# ------------------------------------------------------------------ things by the way (scenery.js, sights): metres, standing on y 0
def slab(outline, t, z=0.0):
    """A flat shape drawn in x-y (points around), t thick about z."""
    n = len(outline)
    pts = [(x, y, z - t / 2) for x, y in outline] + [(x, y, z + t / 2) for x, y in outline]
    faces = [(k, (k + 1) % n, (k + 1) % n + n, k + n) for k in range(n)] + [tuple(range(n - 1, -1, -1)), tuple(range(n, 2 * n))]
    return pts, faces, 0


def plate(a, b, c, t=0.03):
    """A thin triangle (a, b, c) with a face on each side."""
    nx, ny, nz = ((b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1]), (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]),
                  (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
    L = math.sqrt(nx * nx + ny * ny + nz * nz) or 1
    o = (nx / L * t / 2, ny / L * t / 2, nz / L * t / 2)
    pts = [tuple(p[i] - o[i] for i in range(3)) for p in (a, b, c)] + [tuple(p[i] + o[i] for i in range(3)) for p in (a, b, c)]
    return pts, [(0, 2, 1), (3, 4, 5), (0, 1, 4, 3), (1, 2, 5, 4), (2, 0, 3, 5)], 0


def tent():
    """An A-frame tent of canvas, its ridge sagging between the poles, the door flaps thrown back (its door to +z)."""
    w, L, h = 1.25, 1.4, 1.75
    pts = [(0, h, L), (0, h - 0.12, 0), (0, h, -L), (-w, 0, L), (-w - 0.06, 0, 0), (-w, 0, -L), (w, 0, L), (w + 0.06, 0, 0), (w, 0, -L)]
    faces = [(3, 0, 1, 4), (4, 1, 2, 5), (0, 6, 7, 1), (1, 7, 8, 2), (3, 6, 0), (5, 2, 8), (3, 4, 5, 8, 7, 6)]
    poles = [bough((0, 0, s * (L + 0.02)), (0, h + 0.2, s * (L + 0.02)), 0.04, 0.035, 5) for s in (1, -1)]
    flaps = [plate((s * 0.5, 0.02, L + 0.03), (0, 1.25, L + 0.03), (s * 1.0, 0.02, L + 0.08), 0.025) for s in (1, -1)]   # thrown back against the front
    pegs = [bough((s * (w + 0.35), 0, z), (s * (w + 0.35), 0.18, z), 0.025, 0.02, 4) for s in (1, -1) for z in (L * 0.7, -L * 0.7)]
    return join((pts, faces, 0), *poles, *flaps, *pegs)


PARTS["tent"] = tent()
PARTS["tentDoor"] = plate((-0.5, 0.0, 1.415), (0.5, 0.0, 1.415), (0, 1.25, 1.415), 0.01)
PARTS["campLogs"] = join(*[bough((0.42 * math.cos(a), 0.04, 0.42 * math.sin(a)), (0.05 * math.cos(a), 0.62, 0.05 * math.sin(a)), 0.07, 0.04, 5) for a in (0.3, 1.9, 3.4, 4.9)],
                         bough((-0.5, 0.06, 0.25), (0.45, 0.06, -0.3), 0.08, 0.07, 5))
PARTS["campSpit"] = join(bough((-0.7, 0, 0), (-0.68, 0.95, 0), 0.04, 0.035, 4), bough((-0.68, 0.8, 0), (-0.76, 1.0, 0), 0.025, 0.02, 4),
                         bough((0.7, 0, 0), (0.68, 0.95, 0), 0.04, 0.035, 4), bough((0.68, 0.8, 0), (0.76, 1.0, 0), 0.025, 0.02, 4), bough((-0.85, 0.9, 0), (0.85, 0.9, 0), 0.025, 0.025, 4))
PARTS["logSeat"] = join(bough((-0.7, 0.17, 0), (0.7, 0.16, 0), 0.18, 0.16, 7), bough((0.2, 0.25, 0.1), (0.35, 0.36, 0.26), 0.05, 0.03, 4))
PARTS["barrel"] = loft([(0, 0.25, 0.25), (0.06, 0.27, 0.27), (0.36, 0.3, 0.3), (0.66, 0.27, 0.27), (0.72, 0.25, 0.25)], n=10, flat=False, bevel=0)
PARTS["barrelHoops"] = join(loft([(0.1, 0.287, 0.287), (0.16, 0.296, 0.296)], n=10, flat=False, bevel=0), loft([(0.56, 0.296, 0.296), (0.62, 0.287, 0.287)], n=10, flat=False, bevel=0))
PARTS["bedroll"] = across(loft([(-0.5, 0.15, 0.12), (-0.47, 0.17, 0.14), (0.47, 0.17, 0.14), (0.5, 0.15, 0.12)], n=8, flat=False, bevel=0), (0, 0.13, 0))
PARTS["boulder"] = lump(0.5, (0, 0.18, 0), (1, 0.62, 0.85), 51, 0.24)


def menhir(seed, top):
    """A standing stone one metre high (scenery.js stretches it to its height), worn at the edges, its top as given."""
    rr = random.Random(seed)
    jig = [1 + (rr.random() - 0.5) * 0.22 for _ in range(6)]
    return loft([(0, 0.4, 0.27), (0.12, 0.37, 0.25), (0.5, 0.34, 0.23, 0.01, 0.01), (0.8, 0.3, 0.2, -0.01, -0.01)] + top, n=6, wave=lambda k, y: jig[k], bevel=0)


PARTS["menhir"] = menhir(61, [(0.93, 0.22, 0.16, 0, 0.04), (1.0, 0.08, 0.07, 0, 0.08)])
PARTS["menhirB"] = menhir(62, [(0.9, 0.27, 0.19, 0, -0.03), (0.97, 0.2, 0.16, 0, -0.1), (1.0, 0.04, 0.12, 0, -0.18)])
PARTS["altar"] = lump(0.9, (0, 0.2, 0), (1, 0.28, 0.65), 63, 0.12)


def street_lamp():
    """A lamp of iron by a street: a stepped foot, an eight-sided post with collars, an arm curling out to hang its lantern (at x 0.55)."""
    post = loft([(0, 0.2, 0.2), (0.16, 0.2, 0.2), (0.16, 0.14, 0.14), (0.32, 0.12, 0.12), (0.4, 0.075, 0.075), (2.75, 0.055, 0.055), (2.85, 0.07, 0.07), (2.9, 0.07, 0.07),
                 (2.95, 0.04, 0.04), (3.1, 0.035, 0.035), (3.22, 0.005, 0.005)], n=8, bevel=0)
    collar = loft([(1.0, 0.085, 0.085), (1.06, 0.085, 0.085)], n=8, bevel=0)
    arm = join(bough((0, 2.85, 0), (0.3, 3.0, 0), 0.03, 0.028, 5), bough((0.3, 3.0, 0), (0.55, 2.98, 0), 0.028, 0.025, 5), bough((0.55, 2.98, 0), (0.6, 3.05, 0), 0.025, 0.02, 4),
               bough((0, 2.45, 0), (0.3, 2.99, 0), 0.022, 0.02, 4), bough((0.55, 2.98, 0), (0.55, 2.83, 0), 0.012, 0.012, 4))
    s, y0, y1 = 0.12, 2.42, 2.73
    cage = [loft([(y0 - 0.04, 0.09, 0.09), (y0, s + 0.02, s + 0.02), (y0 + 0.03, s + 0.02, s + 0.02)], n=4, bevel=0, flat=True),
            loft([(y1, s + 0.035, s + 0.035), (y1 + 0.03, s + 0.035, s + 0.035), (y1 + 0.1, 0.05, 0.05), (y1 + 0.13, 0.02, 0.02)], n=4, bevel=0, flat=True)]
    cage += [bough((x * s, y0, z * s), (x * s, y1, z * s), 0.012, 0.012, 4) for x, z in ((1, 1), (1, -1), (-1, 1), (-1, -1))]
    cage = [([(x + 0.55, y, z) for x, y, z in p], f, 0) for p, f, _ in cage]
    return join(post, collar, arm, *cage)


PARTS["lampPost"] = street_lamp()
PARTS["lampGlass"] = ([(x + 0.55, y, z) for x, y, z in loft([(2.45, 0.105, 0.105), (2.72, 0.105, 0.105)], n=4, bevel=0)[0]], loft([(0, 1, 1), (1, 1, 1)], n=4)[1], 0)


def sweep(path, radii, n=6):
    """A tube along a path in the x-y plane ((x, y) points), each ring square to the path and as thick as given."""
    pts, faces = [], []
    for k, ((x, y), r) in enumerate(zip(path, radii)):
        a, b = path[max(0, k - 1)], path[min(len(path) - 1, k + 1)]
        tx, ty = b[0] - a[0], b[1] - a[1]
        L = math.hypot(tx, ty) or 1
        nx, ny = ty / L, -tx / L                                   # the path's normal in the plane
        for j in range(n):
            u = math.tau * j / n
            pts.append((x + nx * r * math.cos(u), y + ny * r * math.cos(u), r * math.sin(u)))
    for k in range(len(path) - 1):
        for j in range(n):
            faces.append((k * n + j, k * n + (j + 1) % n, (k + 1) * n + (j + 1) % n, (k + 1) * n + j))
    faces += [tuple(range(n - 1, -1, -1)), tuple(range((len(path) - 1) * n, len(path) * n))]
    return pts, faces, 0


def lantern_stalk():
    """A slender stalk of stone that rises from a root and bends over like a shepherd's crook, to hang a light (at x 0.64)."""
    path = [(0, 0.0), (0.0, 0.6), (-0.03, 1.3), (-0.02, 1.9), (0.03, 2.3), (0.12, 2.6), (0.26, 2.8), (0.42, 2.88), (0.56, 2.84), (0.63, 2.74), (0.64, 2.66)]
    radii = [0.12, 0.085, 0.07, 0.062, 0.056, 0.05, 0.046, 0.042, 0.038, 0.032, 0.025]
    root = lump(0.28, (0, 0.06, 0), (1, 0.45, 1), 71, 0.2)
    return join(root, sweep(path, radii, 6))


PARTS["lanternStalk"] = lantern_stalk()
PARTS["lanternOrb"] = ico(0.15, y=2.42, sy=1.25, sub=1)
PARTS["lanternCap"] = join(loft([(2.53, 0.03, 0.03), (2.56, 0.16, 0.16), (2.6, 0.15, 0.15), (2.66, 0.07, 0.07), (2.68, 0.02, 0.02)], n=6, flat=False, bevel=0),
                           *[plate((0.15 * math.cos(a), 2.56, 0.15 * math.sin(a)), (0.15 * math.cos(a + 0.5), 2.56, 0.15 * math.sin(a + 0.5)), (0.19 * math.cos(a + 0.25), 2.36, 0.19 * math.sin(a + 0.25)), 0.015)
                             for a in (0, 2.1, 4.2)])
PARTS["lanternCap"] = ([(x + 0.64, y, z) for x, y, z in PARTS["lanternCap"][0]], PARTS["lanternCap"][1], 0)
PARTS["lanternOrb"] = ([(x + 0.64, y, z) for x, y, z in PARTS["lanternOrb"][0]], PARTS["lanternOrb"][1], 0)


# a totem pole: three carved faces one above another (their brows, beaks and jaws painted, their eyes white),
# a bird at the top with its wings spread, stones about its foot
_SEG = [(0.0, 1.0, 0.36), (1.0, 1.9, 0.33), (1.9, 2.7, 0.3), (2.7, 3.4, 0.25)]


def totem_pole():
    rings = []
    for y0, y1, R in _SEG:
        rings += [(y0 + 0.02, R, R * 0.92), (y0 + 0.08, R - 0.04, R * 0.92 - 0.04), (y1 - 0.06, R - 0.03, R * 0.92 - 0.03)]
    rings += [(3.45, 0.14, 0.13), (3.55, 0.03, 0.03)]
    return loft(rings, n=8, bevel=0)


def totem_paint():
    parts = []
    for i, (y0, y1, R) in enumerate(_SEG):
        yc, f = (y0 + y1) / 2, R * 0.92 - 0.04                      # the face's front
        big = 1 - i * 0.1
        parts.append(across(loft([(-0.24 * big, 0.04, 0.05), (-0.2 * big, 0.055, 0.07), (0.2 * big, 0.055, 0.07), (0.24 * big, 0.04, 0.05)], n=4, bevel=0), (0, yc + 0.17, f)))   # brow
        if i < 3:
            beak = [(0, 0.08 * big, 0.06), (0.12 + 0.05 * i, 0.04, 0.035, 0.03), (0.2 + 0.08 * i, 0.008, 0.008, 0.08 + 0.04 * i)]
            parts.append(turned(loft(beak, n=4, bevel=0), math.pi / 2, (0, yc + 0.06, f - 0.02)))
            parts.append(across(loft([(-0.17 * big, 0.035, 0.05), (0.17 * big, 0.035, 0.05)], n=4, bevel=0), (0, yc - 0.2, f)))                     # the jaw
            parts += [plate((x * 0.15, yc - 0.17, f + 0.04), (x * 0.15 + 0.06, yc - 0.17, f + 0.04), (x * 0.15 + 0.03, yc - 0.27, f + 0.03), 0.02) for x in (-1, -0.2, 0.6)]
        else:
            parts.append(turned(loft([(0, 0.07, 0.05), (0.14, 0.03, 0.025, 0.02), (0.24, 0.005, 0.005, 0.09)], n=4, bevel=0), math.pi / 2, (0, yc, f - 0.02)))
    return join(*parts)


def totem_eyes():
    eyes = []
    for i, (y0, y1, R) in enumerate(_SEG):
        yc, f = (y0 + y1) / 2, R * 0.92 - 0.04
        for x in (-1, 1):
            eyes.append(ico(0.065 - 0.008 * i, y=yc + 0.08 + (0.03 if i == 3 else 0), z=f + 0.01, sz=0.45))
            eyes[-1] = ([(px + x * (0.12 - 0.01 * i), py, pz) for px, py, pz in eyes[-1][0]], eyes[-1][1], 0)
    return join(*eyes)


def totem_wings():
    right = [(0.15, 3.12), (0.55, 3.35), (1.05, 3.52), (1.4, 3.5), (1.32, 3.36), (1.18, 3.3), (1.15, 3.12), (1.0, 3.2), (0.92, 2.98), (0.78, 3.1), (0.68, 2.9),
             (0.54, 3.04), (0.42, 2.88), (0.3, 3.0), (0.15, 2.92)]
    crest = [(-0.03, 3.5), (0.05, 3.78), (0.12, 3.72), (0.1, 3.5)]
    return join(slab(right, 0.07, -0.02), slab([(-x, y) for x, y in reversed(right)], 0.07, -0.02), slab(crest, 0.05), slab([(-x, y) for x, y in reversed(crest)], 0.05, -0.04))


PARTS["totemPole"] = totem_pole()
PARTS["totemStones"] = join(*[lump(0.22, (0.42 * math.cos(a), 0.03, 0.42 * math.sin(a)), (1, 0.6, 1), 80 + k, 0.2) for k, a in enumerate((0.4, 2.5, 4.3))])
PARTS["totemPaint"] = totem_paint()
PARTS["totemEyes"] = totem_eyes()
PARTS["totemWings"] = totem_wings()


def moved(shape, by=(0, 0, 0), ry=0.0, mirror=False):
    """A shape turned about y (ry), mirrored across x if asked (its faces turned about to stay outward), and moved."""
    c, s_ = math.cos(ry), math.sin(ry)
    pts = []
    for x, y, z in shape[0]:
        x = -x if mirror else x
        pts.append((x * c + z * s_ + by[0], y + by[1], -x * s_ + z * c + by[2]))
    return pts, [tuple(reversed(f)) for f in shape[1]] if mirror else shape[1], shape[2]


# headstones a metre high (scenery.js sizes each), on a plinth, their faces to +z; a mound of earth before each
_PLINTH = slab([(-0.36, -0.12), (0.36, -0.12), (0.36, 0.1), (-0.36, 0.1)], 0.28)
PARTS["tombRound"] = join(slab([(-0.3, 0.0), (0.3, 0.0)] + [(0.3 * math.cos(math.pi * k / 8), 0.72 + 0.26 * math.sin(math.pi * k / 8)) for k in range(9)], 0.14), _PLINTH)
PARTS["tombPoint"] = join(slab([(-0.28, 0), (0.28, 0), (0.28, 0.7), (0.17, 0.86), (0, 0.98), (-0.17, 0.86), (-0.28, 0.7)], 0.14), _PLINTH)
PARTS["tombCross"] = join(slab([(-0.08, 0), (0.08, 0), (0.08, 0.6), (0.3, 0.6), (0.3, 0.76), (0.08, 0.76), (0.08, 1.0), (-0.08, 1.0), (-0.08, 0.76), (-0.3, 0.76), (-0.3, 0.6), (-0.08, 0.6)], 0.12),
                          slab([(-0.22, -0.12), (0.22, -0.12), (0.18, 0.12), (-0.18, 0.12)], 0.26))
PARTS["tombMark"] = join(slab([(-0.05, 0.56), (0.05, 0.56), (0.05, 0.64), (0.12, 0.64), (0.12, 0.7), (0.05, 0.7), (0.05, 0.8), (-0.05, 0.8), (-0.05, 0.7), (-0.12, 0.7), (-0.12, 0.64), (-0.05, 0.64)], 0.01, 0.072),
                         slab([(-0.18, 0.4), (0.18, 0.4), (0.18, 0.43), (-0.18, 0.43)], 0.01, 0.072), slab([(-0.13, 0.32), (0.13, 0.32), (0.13, 0.35), (-0.13, 0.35)], 0.01, 0.072))
PARTS["graveMound"] = lump(0.5, (0, -0.04, 0), (0.6, 0.24, 1.1), 91, 0.06, sub=2)


# an obelisk on two steps, a band below its point, a column of glowing marks on each face, a crystal above it
def obelisk():
    steps = join(slab([(-0.95, 0), (0.95, 0), (0.95, 0.32), (-0.95, 0.32)], 1.9), slab([(-0.7, 0.32), (0.7, 0.32), (0.7, 0.6), (-0.7, 0.6)], 1.4))
    shaft = loft([(0.6, 0.66, 0.66), (5.85, 0.4, 0.4), (5.85, 0.47, 0.47), (5.98, 0.47, 0.47), (5.98, 0.4, 0.4), (6.65, 0.005, 0.005)], n=4, bevel=0)
    return join(steps, shaft)


def obelisk_runes():
    marks = []
    for side in range(4):
        for k, y in enumerate((1.2, 1.75, 2.3, 2.85, 3.4, 3.95, 4.5, 5.05)):
            half = (0.66 + (0.4 - 0.66) * (y - 0.6) / 5.25) * math.cos(math.pi / 4) + 0.012
            shape = [(-0.12, y), (0.12, y), (0.12, y + 0.05), (-0.12, y + 0.05)] if k % 3 == 0 else \
                    [(-0.1, y + 0.12), (0, y), (0.1, y + 0.12), (0.06, y + 0.14), (0, y + 0.07), (-0.06, y + 0.14)] if k % 3 == 1 else \
                    [(0, y - 0.02), (0.08, y + 0.08), (0, y + 0.18), (-0.08, y + 0.08)]
            marks.append(moved(slab(shape, 0.02, half), ry=side * math.pi / 2))
    return join(*marks)


PARTS["obelisk"] = obelisk()
PARTS["obeliskRunes"] = obelisk_runes()
PARTS["obeliskCrystal"] = ico(0.2, y=7.0, sy=1.7, sub=1)


# the bones of something great, fallen: a spine sinking to the tail, ribs curving down (two broken), a horned skull before it, bones about
def ribcage():
    shapes = []
    for k in range(13):                                         # the spine, from the neck (z 2.6) back to the tail (z -3.8)
        z = 2.6 - k * 0.5
        y = 1.45 - max(0, (k - 9)) * 0.35 - max(0, 2 - k) * 0.12
        r = 0.17 if k < 10 else 0.17 - (k - 9) * 0.03
        shapes.append(lump(r, (0, y, z), (1.1, 0.8, 0.75), 100 + k, 0.15))
        if k < 10:
            shapes.append(bough((0, y + 0.1, z), (0, y + 0.42, z - 0.12), 0.05, 0.02, 4))
    for i, (z, sz) in enumerate(((2.0, 0.78), (1.35, 0.92), (0.7, 1.0), (0.05, 1.0), (-0.6, 0.92), (-1.25, 0.8), (-1.85, 0.66))):
        for side in (1, -1):
            path = [(0.08, 1.45), (0.55 * sz, 1.55), (1.05 * sz, 1.32), (1.38 * sz, 0.88), (1.5 * sz, 0.38), (1.42 * sz, 0.0)]
            if (i, side) in ((1, -1), (4, 1)):
                path = path[:3]                                 # broken off
            rib = sweep(path, [0.075, 0.07, 0.065, 0.06, 0.05, 0.04][:len(path)], 5)
            shapes.append(moved(rib, (0, 0, z), mirror=side < 0))
    return join(*shapes)


def skull():
    head = lying(loft([(-0.5, 0.4, 0.34), (-0.25, 0.5, 0.42, 0.04), (0.15, 0.4, 0.34, 0.02), (0.55, 0.24, 0.2, -0.04), (0.85, 0.16, 0.13, -0.08), (0.92, 0.1, 0.08, -0.08)], n=8, bevel=0))
    jaw = lying(loft([(-0.35, 0.3, 0.06, -0.22), (0.2, 0.26, 0.06, -0.26), (0.8, 0.13, 0.05, -0.3)], n=6, bevel=0))
    horns = [moved(sweep([(0.32, 0.18), (0.75, 0.32), (1.1, 0.62), (1.18, 1.0), (1.05, 1.3)], [0.13, 0.11, 0.085, 0.06, 0.02], 6), (0, 0, -0.25), mirror=m) for m in (False, True)]
    teeth = [plate((x - 0.03, -0.12, 0.62 - abs(x) * 0.5), (x + 0.03, -0.12, 0.62 - abs(x) * 0.5), (x, -0.24, 0.6 - abs(x) * 0.5), 0.03) for x in (-0.12, 0.12)]
    return join(head, jaw, *horns, *teeth)


PARTS["ribcage"] = ribcage()
PARTS["skull"] = skull()
_EYE = ico(0.09, y=0.17, z=0.18, sx=1.3, sz=0.5)
PARTS["skullHollows"] = join(moved(_EYE, (0.2, 0, 0)), moved(_EYE, (-0.2, 0, 0)), ico(0.05, y=0.03, z=0.86, sx=1.6, sz=0.5))   # the eyes, the nose
PARTS["boneBits"] = join(*[moved(join(bough((-0.45 * L, 0.07, 0), (0.45 * L, 0.07, 0), 0.05, 0.045, 5), lump(0.09, (-0.45 * L, 0.08, 0), (1, 0.8, 1.3), 110 + k), lump(0.09, (0.45 * L, 0.08, 0), (1, 0.8, 1.3), 120 + k)),
                                 (x, 0, z), ry=a) for k, (L, x, z, a) in enumerate(((1.6, 2.2, 1.6, 0.4), (1.1, -2.3, -0.4, 1.9), (0.8, 1.9, -2.2, 2.6)))])


# a signpost: a squared post with a pointed top, stones at its foot, boards cut to arrows pointing three ways, letters scored on them
def sign_board(y, length, ry, flip):
    d = -1 if flip else 1
    out = [(d * x, yy) for x, yy in [(-0.12, -0.12), (length, -0.12), (length + 0.16, 0), (length, 0.12), (-0.12, 0.12)]]
    if flip:
        out.reverse()
    board = moved(slab([(x, yy + y) for x, yy in out], 0.05, 0.085), ry=ry)
    lines = [moved(slab([(d * x0, y + yy), (d * x1, y + yy), (d * x1, y + yy + 0.025), (d * x0, y + yy + 0.025)][::(-1 if flip else 1)], 0.008, 0.112), ry=ry)
             for x0, x1, yy in ((0.0, length * 0.75, 0.03), (0.0, length * 0.5, -0.05))]
    return board, join(*lines)


_BOARDS = [sign_board(1.95, 0.8, 0.0, False), sign_board(1.6, 0.7, 0.5, True), sign_board(1.25, 0.55, -0.35, False)]
PARTS["signPost"] = join(loft([(0, 0.085, 0.085), (2.25, 0.07, 0.07), (2.4, 0.005, 0.005)], n=4, bevel=0), *[b for b, _ in _BOARDS])
PARTS["signLetters"] = join(*[l for _, l in _BOARDS])
PARTS["signStones"] = join(*[lump(0.16, (0.2 * math.cos(a), 0.03, 0.2 * math.sin(a)), (1, 0.6, 1), 130 + k, 0.2) for k, a in enumerate((0.3, 2.2, 4.1))])


# ------------------------------------------------------------------ a druid's shapes
# a big cat's body, one unit big like beastTrunk: haunches behind, the belly tucked up, the chest deep, a ridge of shoulder blades
_CAT = [(-0.5, 0.2, 0.22, -0.02), (-0.4, 0.4, 0.44, -0.02), (-0.24, 0.42, 0.43, -0.01), (-0.04, 0.35, 0.36, -0.06), (0.18, 0.43, 0.5, 0.04), (0.38, 0.42, 0.46, 0.0), (0.5, 0.2, 0.24, -0.02)]
PARTS["catTrunk"] = lying(loft(_CAT, n=10, bevel=0))
# a round head with full cheeks, the face flat; a short muzzle; short ears, rounded at the tip
PARTS["catHead"] = lying(loft([(-0.5, 0.36, 0.38, 0.0), (-0.3, 0.52, 0.5, -0.02), (0.0, 0.56, 0.5, -0.02), (0.25, 0.52, 0.42, 0.04), (0.5, 0.34, 0.3, 0.1)], n=10, bevel=0))
PARTS["catMuzzle"] = lying(loft([(-0.5, 0.52, 0.46), (0.05, 0.5, 0.42, 0.04), (0.35, 0.4, 0.32, 0.1), (0.5, 0.22, 0.18, 0.16)], n=8, bevel=0))
PARTS["catEar"] = slab([(-0.055, 0), (0.055, 0), (0.04, 0.05), (0.015, 0.075), (-0.015, 0.075), (-0.04, 0.05)], 0.022)
# a long tail hanging from the rump and curling up at its end (it goes back along -z)
PARTS["catTail"] = moved(sweep([(0, 0), (0.12, -0.04), (0.24, -0.16), (0.34, -0.34), (0.42, -0.5), (0.52, -0.6), (0.64, -0.62), (0.74, -0.56), (0.8, -0.46)],
                               [0.05, 0.048, 0.045, 0.042, 0.04, 0.037, 0.034, 0.03, 0.022], n=6), ry=math.pi / 2)


def cat_spots(seed=41, n=70):
    """A cheetah's spots on catTrunk: small dark lumps on its back and flanks, the belly left bare."""
    import random
    rnd, out = random.Random(seed), []
    for _ in range(n):
        y = rnd.uniform(-0.42, 0.42)
        k = next(i for i in range(len(_CAT) - 1) if _CAT[i][0] <= y <= _CAT[i + 1][0])
        a0, a1 = _CAT[k], _CAT[k + 1]
        f = (y - a0[0]) / (a1[0] - a0[0])
        rx, rz, cz = (a0[i] + (a1[i] - a0[i]) * f for i in (1, 2, 3))
        a = rnd.uniform(-2.1, 2.1) + math.pi                      # round the back (the loft's -z, which lying turns up)
        out.append(moved(ico(rnd.uniform(0.022, 0.034), 0, 0, 1, 1, 0.45), (rx * math.sin(a), y, cz + rz * math.cos(a)), ry=a))
    return lying(join(*out))


PARTS["cheetahSpots"] = cat_spots()
# a seal, one unit long: fat before, tapering to the tail; a round head with no ears and a blunt muzzle
PARTS["sealBody"] = lying(loft([(-0.5, 0.05, 0.04, -0.02), (-0.4, 0.16, 0.13, -0.02), (-0.2, 0.32, 0.28, 0.0), (0.05, 0.42, 0.38, 0.02), (0.28, 0.4, 0.36, 0.0), (0.42, 0.3, 0.3, -0.03), (0.5, 0.13, 0.14, -0.04)], n=10, bevel=0))
PARTS["sealHead"] = lying(loft([(-0.5, 0.4, 0.4), (-0.25, 0.52, 0.5, -0.02), (0.05, 0.54, 0.5, -0.02), (0.3, 0.46, 0.42, 0.02), (0.5, 0.3, 0.28, 0.06)], n=10, bevel=0))
PARTS["sealMuzzle"] = lying(loft([(-0.5, 0.56, 0.46), (0.1, 0.56, 0.42, 0.04), (0.38, 0.46, 0.34, 0.08), (0.5, 0.3, 0.22, 0.12)], n=8, bevel=0))


def flipper(outline, droop, t=0.03):
    """A flat paddle drawn in x (out) and y (forward), laid flat and drooping as it goes out (y down droop a unit)."""
    pts, faces, _ = slab(outline, t)
    return [(x, z - x * droop, y) for x, y, z in pts], faces, 0


PARTS["sealFlipper"] = flipper([(0, 0.05), (0.08, 0.04), (0.18, -0.02), (0.25, -0.1), (0.24, -0.16), (0.18, -0.15), (0.1, -0.1), (0.02, -0.05)], 0.55)
PARTS["sealFlipperRear"] = flipper([(-0.02, 0.04), (0.05, 0.03), (0.12, -0.08), (0.2, -0.2), (0.15, -0.21), (0.11, -0.25), (0.06, -0.22), (0.01, -0.24), (-0.02, -0.14)], 0.05, t=0.025)
PARTS["sealWhiskers"] = join(*[moved(slab([(0, -0.003), (0.09, -0.003 - 0.02 * k), (0.09, 0.0 - 0.02 * k), (0, 0.003)], 0.004), (0.04, 0, 0), ry=-0.15 * k, mirror=m)
                               for k in range(3) for m in (False, True)])


# a moonkin: feathers in tiers, each tier flaring out to a scalloped edge over the one below
def tiered(tiers, n=16, flare=1.06, notch=0.05):
    """Rings from the bottom up; tiers: (y bottom, y top, rx, rz[, cz]) each, its bottom edge flared out a little and cut into feather tips."""
    rings, edge = [], set()
    for yb, yt, rx, rz, *c in tiers:
        cz = c[0] if c else 0
        rings += [(yb, rx * flare, rz * flare, cz), (yb + min(0.04, (yt - yb) * 0.35), rx, rz, cz), (yt, rx * 0.97, rz * 0.97, cz)]
        edge.add(yb)
    return loft(rings, n=n, bevel=0, wave=lambda k, y: (1 + notch if k % 2 else 1 - notch * 0.5) if y in edge else 1)


# the body in the torso's measure (as chest: set 0.38 up), a barrel of a bird, the belly forward
PARTS["moonkinChest"] = tiered([(-0.44, -0.3, 0.24, 0.22, 0.03), (-0.34, -0.1, 0.34, 0.31, 0.06), (-0.14, 0.1, 0.33, 0.29, 0.05), (0.06, 0.28, 0.27, 0.22, 0.02)], n=12, flare=1.08, notch=0.1)
PARTS["moonkinBelly"] = ico(0.17, 0, 0, 1.2, 1.7, 0.4, sub=2)
PARTS["moonkinMantle"] = tiered([(-0.22, -0.06, 0.38, 0.31, 0.0), (-0.09, 0.06, 0.27, 0.22, -0.01)], n=12, flare=1.1, notch=0.14)
# the head: broad and round, a pale disc about each eye, horns sweeping out and back, a tuft over each eye
PARTS["moonkinHead"] = loft([(-0.17, 0.1, 0.1), (-0.12, 0.19, 0.17), (-0.02, 0.235, 0.2), (0.08, 0.225, 0.19), (0.16, 0.16, 0.14, -0.01), (0.21, 0.06, 0.06, -0.02)], n=12, bevel=0)
PARTS["moonkinFace"] = join(ico(0.1, 0.02, 0.185, 1, 0.95, 0.3, sub=1), moved(ico(0.1, 0.02, 0.185, 1, 0.95, 0.3, sub=1), (0.17, 0, 0)), bevel=0)
PARTS["moonkinFace"] = moved(PARTS["moonkinFace"], (-0.085, 0, 0))
PARTS["moonkinHorn"] = moved(sweep([(0, 0), (0.06, 0.04), (0.13, 0.1), (0.17, 0.19), (0.17, 0.28), (0.13, 0.36), (0.08, 0.4)],
                                   [0.045, 0.04, 0.034, 0.027, 0.019, 0.011, 0.003], n=6), ry=0.55)
PARTS["moonkinTuft"] = join(*[moved(turned(side([(0, 0), (-0.02, 0.05), (-0.01, 0.12), (0.01, 0.13), (0.02, 0.05)], [0.012] * 5, bevel=0), -0.9 - 0.25 * k), (0.03 * k, 0, 0.01 * k))
                              for k in range(3)])
# a leg: a thigh of shaggy feathers, a scaled foot of three talons forward and one behind
PARTS["moonkinThigh"] = tiered([(-0.4, -0.2, 0.12, 0.12), (-0.22, 0.06, 0.145, 0.145)], n=10, flare=1.12, notch=0.14)
_TOE = lying(loft([(0, 0.03, 0.025), (0.11, 0.024, 0.02, 0.004), (0.15, 0.012, 0.012, 0.016), (0.18, 0.003, 0.003, 0.04)], n=5, flat=False, bevel=0))
PARTS["moonkinTalon"] = join(ico(0.055, -0.45, 0.02, 1.2, 0.7, 1.3, sub=1), *[moved(_TOE, (0, -0.465, 0.03), ry=a) for a in (-0.4, 0, 0.4)], moved(_TOE, (0, -0.465, -0.02), ry=math.pi))
# a forearm's fringe of long feathers hanging behind it, and a fist of three claws
_PLUME = side([(0, 0), (-0.04, -0.05), (-0.06, -0.18), (-0.035, -0.3), (0, -0.34), (0.015, -0.2), (0.012, -0.05)], [0.007] * 7, bevel=0)
PARTS["moonkinWing"] = join(*[turned(_PLUME, -0.15 - 0.12 * k, (0, -0.04 - 0.07 * k, -0.04)) for k in range(4)])
_CLAW = loft([(0, 0.018, 0.018), (0.04, 0.013, 0.013, 0.006), (0.075, 0.003, 0.003, 0.02)], n=4, flat=False, bevel=0)
PARTS["moonkinHand"] = join(ico(0.07, -0.33, 0.0, 1, 1.1, 1.1, sub=1), *[moved(turned(_CLAW, math.pi * 0.85), (x, -0.37, 0.03)) for x in (-0.03, 0, 0.03)])


def to_blender(p):
    return (p[0], -p[2], p[1])


if SRC:
    bpy.ops.wm.open_mainfile(filepath=SRC)
else:
    bpy.ops.wm.read_factory_settings(use_empty=True)
    x = 0
    for name, (pts, faces, bevel) in PARTS.items():
        me = bpy.data.meshes.new(name)
        me.from_pydata([to_blender(p) for p in pts], [], faces)
        bm = bmesh.new()
        bm.from_mesh(me)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        bm.to_mesh(me)
        bm.free()
        o = bpy.data.objects.new(name, me)
        bpy.context.scene.collection.objects.link(o)
        o.location.x = x                                           # stood in a row, to be looked at
        x += 0.7
        if bevel:
            b = o.modifiers.new("bevel", "BEVEL")
            b.width, b.segments, b.limit_method, b.angle_limit = bevel, 1, "ANGLE", math.radians(25)
    if BLEND:
        bpy.ops.wm.save_as_mainfile(filepath=BLEND)

out = {}
dg = bpy.context.evaluated_depsgraph_get()
for o in bpy.context.scene.objects:
    if o.type != "MESH":
        continue
    me = bpy.data.meshes.new_from_object(o.evaluated_get(dg))
    me.calc_loop_triangles()
    p, n = [], []
    for t in me.loop_triangles:
        for vi in t.vertices:
            c = me.vertices[vi].co
            p += [round(c.x, 4), round(c.z, 4), round(-c.y, 4)]
            n += [round(t.normal.x, 3), round(t.normal.z, 3), round(-t.normal.y, 3)]
    out[o.name] = {"p": p, "n": n}
json.dump(out, open(OUT, "w"), separators=(",", ":"))
if JS:
    import base64
    import struct
    with open(JS, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("// The parts the replay's figures and trees are put together from, made in Blender. Written by filmer/lab/figure/parts.py:\n"
                 "// not to be changed by hand. For each part its triangles' points (x, y, z; three to a triangle, none shared) as\n"
                 "// 16-bit numbers of a tenth of a millimetre (a millimetre for those in UNIT), low byte first, in base64.\n"
                 "// Read by figures.js (geos) and scenery.js (part).\n"
                 "export const PARTS = {\n")
        unit = {name: 1e3 if max(abs(v) for v in out[name]["p"]) > 3.2 else 1e4 for name in out}   # a big part (a tree): millimetres
        for name in sorted(out):
            raw = struct.pack(f"<{len(out[name]['p'])}h", *(round(v * unit[name]) for v in out[name]["p"]))
            fh.write(f'  {name}: "{base64.b64encode(raw).decode("ascii")}",\n')
        fh.write("};\n// those written in millimetres, too big for tenths of one\n")
        fh.write("export const UNIT = {" + ", ".join(f"{k}: 1000" for k in sorted(out) if unit[k] == 1e3) + "};\n")
print("PARTS", len(out), "parts,", sum(len(v["p"]) // 9 for v in out.values()), "triangles;", ", ".join(f"{k} {len(v['p']) // 9}" for k, v in out.items() if k.startswith("tree")))
