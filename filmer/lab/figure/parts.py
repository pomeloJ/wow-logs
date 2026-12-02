"""An experiment: the parts a person in the replay is put together from (server/app/figures.js, geos()),
made in Blender instead of out of three.js's balls and tubes, and written out for the replay to wear.

    blender -b --python parts.py -- OUT.json [OUT.blend]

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
rest = [a for k, a in enumerate(args) if a != "--from" and (k == 0 or args[k - 1] != "--from")]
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
PARTS["abdomen"] = loft([(-0.12, 0.192, 0.126), (-0.02, 0.172, 0.114), (0.12, 0.205, 0.135)], n=8)
PARTS["chest"] = loft([(-0.18, 0.2, 0.13), (-0.04, 0.25, 0.165, 0.012), (0.09, 0.285, 0.172, 0.016), (0.165, 0.235, 0.14, 0.005), (0.2, 0.11, 0.085)], n=8, bevel=0.012)
PARTS["belt"] = loft([(-0.04, 0.204, 0.138), (-0.03, 0.214, 0.146), (0.03, 0.214, 0.146), (0.04, 0.204, 0.138)], n=8, bevel=0)
PARTS["neck"] = loft([(-0.06, 0.078, 0.078), (0.06, 0.066, 0.066)], n=6, bevel=0)
# a breastplate with a ridge down the middle (its back at z 0, lying on the chest)
PARTS["plate"] = mesh([(-0.2, 0.13, 0), (0, 0.15, 0.02), (0.2, 0.13, 0), (0.215, -0.02, 0), (0, -0.17, 0), (-0.215, -0.02, 0),
                       (0, 0.1, 0.085), (0, -0.07, 0.07), (-0.12, 0.03, 0.062), (0.12, 0.03, 0.062)],
                      [(0, 8, 6), (0, 6, 1), (1, 6, 9), (1, 9, 2), (2, 9, 3), (3, 9, 7), (3, 7, 4), (4, 7, 5), (5, 7, 8), (5, 8, 0), (8, 7, 6), (6, 7, 9)], 0.006)
# ------------------------------------------------------------------ head
PARTS["head"] = loft([(-0.195, 0.05, 0.06, 0.045), (-0.14, 0.105, 0.115, 0.03), (-0.05, 0.158, 0.165, 0.008), (0.035, 0.172, 0.18, 0), (0.115, 0.165, 0.172, -0.006),
                      (0.175, 0.115, 0.12, -0.01), (0.2, 0.05, 0.05, -0.01)], n=8, bevel=0.01)
PARTS["nose"] = mesh([(-0.028, -0.035, -0.02), (0.028, -0.035, -0.02), (0, 0.04, -0.02), (0, -0.03, 0.04)], [(0, 2, 1), (0, 3, 2), (1, 2, 3), (0, 1, 3)], 0.003)
PARTS["hair"] = loft([(-0.13, 0.15, 0.09, -0.115), (-0.03, 0.2, 0.13, -0.08), (0.075, 0.204, 0.2, -0.008), (0.15, 0.165, 0.165, -0.01), (0.215, 0.07, 0.075, -0.015)], n=8, bevel=0.01)
PARTS["helm"] = loft([(-0.075, 0.212, 0.218), (-0.055, 0.226, 0.232), (0.05, 0.226, 0.232), (0.14, 0.175, 0.18), (0.2, 0.09, 0.1), (0.235, 0.02, 0.03)], n=8, bevel=0.008)
PARTS["guard"] = side([(-0.012, -0.075), (0.02, -0.06), (0.02, 0.06), (-0.012, 0.075)], [0.016, 0.02, 0.02, 0.016], bevel=0.003)
# a hood that leaves the face out, a great helm, a cap
PARTS["hood"] = loft([(-0.17, 0.185, 0.185, -0.075), (-0.03, 0.228, 0.215, -0.07), (0.1, 0.218, 0.222, -0.05), (0.19, 0.14, 0.16, -0.06), (0.245, 0.04, 0.06, -0.1)], n=8, bevel=0.01)
PARTS["great"] = loft([(-0.16, 0.2, 0.21), (-0.14, 0.216, 0.226), (0.09, 0.204, 0.214), (0.155, 0.17, 0.18), (0.17, 0.09, 0.1)], n=8, bevel=0.008)
PARTS["capTop"] = loft([(0.04, 0.208, 0.21), (0.1, 0.19, 0.195), (0.17, 0.12, 0.125), (0.2, 0.04, 0.04)], n=8, bevel=0.006)
# ------------------------------------------------------------------ arms
PARTS["upper"] = loft([(-0.335, 0.05, 0.05), (-0.3, 0.06, 0.064), (-0.11, 0.076, 0.082), (0, 0.08, 0.08), (0.035, 0.05, 0.05)], n=6)
PARTS["fore"] = loft([(-0.3, 0.046, 0.048), (-0.27, 0.058, 0.06), (-0.1, 0.074, 0.076), (-0.02, 0.066, 0.068), (0.03, 0.048, 0.048)], n=6)
PARTS["elbow"] = ico(0.082)
PARTS["glove"] = loft([(-0.075, 0.05, 0.06), (-0.04, 0.066, 0.078), (0.03, 0.062, 0.07), (0.07, 0.05, 0.052)], n=6, bevel=0.012)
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
print("PARTS", len(out), "parts,", sum(len(v["p"]) // 9 for v in out.values()), "triangles")
