"""An experiment within the experiment (render.py --look): one frame made as fine as Blender can make it
from what the replay gives, time no object. Nothing here is drawn by hand: it is all done to the shapes
and lights that came out of the replay.

  shapes    edges truly rounded, round things rounder, cloth given thickness
  surfaces  a little unevenness in colour and relief; bricks and stone stand out by their own picture
  light     a key light and a rim light that follow the party; the replay's own lights kept
  air       mist that catches the light
  land      (outdoors) three times the trees and rocks, tufts of grass around the party
  lens      bloom
"""
import math
import random

import bpy
from mathutils import Matrix, Vector
from mathutils.bvhtree import BVHTree

done = {"mods": set(), "mats": set(), "once": False}
made = {}


baked = {}


def bake(o, key):
    """What the modifiers make of a shape, worked out once and kept as a shape of its own: left on the object they
    are worked out again for every frame. Things of the same shape, bevelled alike, share the one result."""
    mat = o.material_slots[0].material if o.material_slots else None
    if key not in baked:
        dg = bpy.context.evaluated_depsgraph_get()
        dg.update()
        baked[key] = bpy.data.meshes.new_from_object(o.evaluated_get(dg))
    o.modifiers.clear()
    o.data = baked[key]
    if mat is not None:
        if not o.data.materials:
            o.data.materials.append(None)
        o.material_slots[0].link = "OBJECT"
        o.material_slots[0].material = mat


def shapes(R):
    n = 0
    for oid in R["shown"]:
        th = R["things"][oid]
        d = R["G"]["mats"][th["d"]["mat"]]
        if th["kind"] not in ("Mesh", "Instanced") or "e" not in th["lab"] or d["vc"]:
            continue
        for o in th["objs"]:
            if o.name in done["mods"] or o.data is None:
                continue
            done["mods"].add(o.name)
            me = o.data
            if len(me.vertices) > 4000 or len(me.polygons) == 0:
                continue
            xs = [v.co for v in me.vertices]
            dims = [max(c[k] for c in xs) - min(c[k] for c in xs) for k in range(3)]
            scale = sum(o.matrix_world.to_scale()) / 3 or 1
            if max(dims) * scale > 25:
                continue
            raw = me.name
            w = o.modifiers.new("weld", "WELD")
            w.merge_threshold = 1e-4
            thin = min(dims) < 1e-4
            if thin:
                s = o.modifiers.new("thick", "SOLIDIFY")
                s.thickness = 0.02 / scale
                s.offset = 0
            solid = [x for x in dims if x > 1e-4] or [0.1]
            width = min(0.05, max(0.004, 0.08 * min(solid) * scale)) / scale
            if thin:
                width = 0.006 / scale
            b = o.modifiers.new("bevel", "BEVEL")
            b.width, b.segments, b.limit_method = width, 3, "ANGLE"
            b.angle_limit = math.radians(32 if d["flat"] else 50)
            if not d["flat"] and not thin:
                sub = o.modifiers.new("round", "SUBSURF")
                sub.levels = sub.render_levels = 1
            bake(o, (raw, d["flat"], thin, round(width, 3)))
            n += 1
    if n:
        print("LOOK shapes", n, "kinds", len(baked))


def surfaces(R):
    n = 0
    for key, (m, lab) in R["mats"].items():
        if key in done["mats"] or "e" not in lab:
            continue
        done["mats"].add(key)
        nodes, links = m.node_tree.nodes, m.node_tree.links
        bsdf = next((x for x in nodes if x.type == "BSDF_PRINCIPLED"), None)
        if not bsdf:
            continue
        d = lab["d"]
        tex = next((x for x in nodes if x.type == "TEX_IMAGE"), None)
        bump = nodes.new("ShaderNodeBump")
        if tex and not d["vc"]:                                  # bricks and stone: their own picture as relief
            links.new(tex.outputs["Color"], bump.inputs["Height"])
            bump.inputs["Strength"].default_value = 0.6
            bump.inputs["Distance"].default_value = 0.12
        else:
            tc, noise = nodes.new("ShaderNodeTexCoord"), nodes.new("ShaderNodeTexNoise")
            links.new(tc.outputs["Object"], noise.inputs["Vector"])
            noise.inputs["Scale"].default_value = 3 if d["vc"] else 14
            noise.inputs["Detail"].default_value = 6
            links.new(noise.outputs["Fac"], bump.inputs["Height"])
            bump.inputs["Strength"].default_value = 0.35 if d["vc"] else 0.18
            bump.inputs["Distance"].default_value = 0.08 if d["vc"] else 0.02
            # and the colour not quite even
            src = bsdf.inputs["Base Color"].links[0].from_socket if bsdf.inputs["Base Color"].links else None
            if src:
                ramp, mix = nodes.new("ShaderNodeMapRange"), nodes.new("ShaderNodeMix")
                links.new(noise.outputs["Fac"], ramp.inputs["Value"])
                ramp.inputs["To Min"].default_value, ramp.inputs["To Max"].default_value = 0.78, 1.12
                mix.data_type, mix.blend_type = "RGBA", "MULTIPLY"
                mix.inputs[0].default_value = 1
                links.new(src, mix.inputs[6])
                links.new(ramp.outputs[0], mix.inputs[7])
                links.new(mix.outputs[2], bsdf.inputs["Base Color"])
        bev = next((x for x in nodes if x.type == "BEVEL"), None)
        if bev:
            links.new(bump.outputs[0], bev.inputs["Normal"])
        else:
            links.new(bump.outputs[0], bsdf.inputs["Normal"])
        if d["metal"] > 0.4:
            bsdf.inputs["Roughness"].default_value = max(0.18, d["rough"] * 0.7)
        n += 1
    if n:
        print("LOOK surfaces", n)


def light(R, name, kind, at, to, colour, watts, **more):
    if name not in made:
        ld = bpy.data.lights.new(name, kind)
        made[name] = bpy.data.objects.new(name, ld)
        R["col"].objects.link(made[name])
    o = made[name]
    o.matrix_world = Matrix.Translation(at) @ (at - to).to_track_quat("Z", "Y").to_matrix().to_4x4()
    o.data.color, o.data.energy = colour, watts
    for k, v in more.items():
        setattr(o.data, k, v)


def lights_and_air(R, d, outdoors, F, fwd, right):
    up = Vector((0, 0, 1))
    k = float(R["opt"]("--look-light", 1))
    if outdoors:
        R["sun_data"].energy *= 2.2                                # the moon (or the sun) is the key
        R["sun_data"].angle = math.radians(1.2)
        # from far off and alike everywhere (a lamp near the party drew a bright ring on the ground about them)
        light(R, "rim", "SUN", F + fwd * 90 + up * 60 - right * 40, F + up, (0.55, 0.7, 1.0), 2.5 * k, angle=math.radians(3))
        light(R, "fill", "SUN", F - fwd * 70 + up * 50 + right * 50, F + up, (1.0, 0.8, 0.62), 0.6 * k, angle=math.radians(8))
        dens = 0.004
    else:
        light(R, "key", "AREA", F - fwd * 4 + up * 8 - right * 5, F + up, (1.0, 0.84, 0.66), 2600 * k, size=3.5)
        light(R, "rim", "SPOT", F + fwd * 8 + up * 7 + right * 4, F + up, (0.5, 0.62, 1.0), 14000 * k, spot_size=math.radians(110), spot_blend=1.0, shadow_soft_size=0.4)
        dens = 0.014
    dens *= float(R["opt"]("--look-air", 1))
    if "air" not in made and dens > 0:
        bpy.ops.mesh.primitive_cube_add(size=1)
        box = bpy.context.active_object
        box.name = "air"
        m = bpy.data.materials.new("air")
        try:
            m.use_nodes = True
        except Exception:
            pass
        m.node_tree.nodes.clear()
        vol, out = m.node_tree.nodes.new("ShaderNodeVolumeScatter"), m.node_tree.nodes.new("ShaderNodeOutputMaterial")
        vol.inputs["Density"].default_value = dens
        vol.inputs["Anisotropy"].default_value = 0.45
        vol.inputs["Color"].default_value = (0.9, 0.93, 1, 1)
        m.node_tree.links.new(vol.outputs[0], out.inputs["Volume"])
        box.data.materials.append(m)
        box.visible_shadow = False
        made["air"] = box
    if "air" in made:
        made["air"].matrix_world = Matrix.Translation(F + up * 20) @ Matrix.Diagonal((220, 220, 60, 1))


def road(R):
    """Where the party will be, frame by frame, read ahead from the frames' file: (frame, point, who is to be seen)."""
    if "road" not in done:
        import json
        out = []
        with open(R["SRC"], encoding="utf-8") as fh:
            for line in fh:
                d = json.loads(line)
                e, f = d["cam"]["m"], d["cam"]["focus"]
                p = Vector((e[12] - e[8] * f, e[13] - e[9] * f, e[14] - e[10] * f))
                out.append((d["frame"], R["UP"] @ p, set(d["vis"]), R["UP"] @ Vector((e[12], e[13], e[14]))))
        done["road"] = out
    return done["road"]


def find_terrain(R):
    for oid in R["shown"]:
        th = R["things"][oid]
        d = R["G"]["mats"][th["d"]["mat"]]
        if th["kind"] == "Mesh" and d["vc"] and d.get("map") and th["objs"] and len(th["objs"][0].data.polygons) > 200:
            return oid
    return None


def land(R, frame, toid):
    """More of what already stands on the land, and tufts of grass, along the way the party goes over this land;
    nothing is stood where they walk."""
    for o in done.get("land", []):
        try:
            bpy.data.objects.remove(o)
        except Exception:
            pass
    done["land"] = []
    R["extra"] = []
    terrain = R["things"][toid]["objs"][0]
    way, sight = [], []                                             # sight: from the camera to what it looks at
    for f, p, vis, eye in road(R):
        if f < frame:
            continue
        if toid not in vis:
            break
        way.append(p)
        if not sight or (p - sight[-1][1]).length > 2 or (eye - sight[-1][0]).length > 2:
            sight.append((eye, p))
    if not way:
        return
    centres, steps = [way[0]], [way[0]]
    for p in way:
        if (p - steps[-1]).length > 2:
            steps.append(p)
        if all((p - c).length > 30 for c in centres):
            centres.append(p)
    mw = terrain.matrix_world
    bvh = BVHTree.FromPolygons([mw @ v.co for v in terrain.data.vertices], [tuple(p.vertices) for p in terrain.data.polygons])

    def ground(x, y):
        hit = bvh.ray_cast(Vector((x, y, 500)), Vector((0, 0, -1)))
        return hit[0].z if hit[0] is not None else None

    def clear(x, y, gap):
        return all((p.x - x) ** 2 + (p.y - y) ** 2 > gap * gap for p in steps)

    def unseen(x, y, gap):
        """Not between the camera and the party at any time (seen from above), nor beside the camera."""
        for eye, p in sight:
            dx, dy = p.x - eye.x, p.y - eye.y
            t = max(0.0, min(1.0, ((x - eye.x) * dx + (y - eye.y) * dy) / (dx * dx + dy * dy + 1e-9)))
            if (eye.x + dx * t - x) ** 2 + (eye.y + dy * t - y) ** 2 < gap * gap:
                return False
        return True

    more = 0
    for oid in list(R["shown"]):
        th = R["things"][oid]
        if th["kind"] != "Instanced" or len(th["objs"]) < 20:
            continue
        rnd = random.Random(len(th["objs"]))                       # crowns and trunks have the same count: the same places
        for ci, c in enumerate(centres):
            for _ in range(len(th["objs"]) * 2):
                src = th["objs"][rnd.randrange(len(th["objs"]))]
                a, r = rnd.random() * math.tau, 6 + rnd.random() ** 0.7 * 170
                x, y = c.x + math.cos(a) * r, c.y + math.sin(a) * r
                turn, grow = rnd.random() * math.tau, 0.8 + rnd.random() * 0.6
                if any((x - q.x) ** 2 + (y - q.y) ** 2 < 170 * 170 for q in centres[:ci]) or not clear(x, y, 5) or not unseen(x, y, 8):
                    continue
                g0, g1 = ground(src.matrix_world.translation.x, src.matrix_world.translation.y), ground(x, y)
                if g0 is None or g1 is None:
                    continue
                o = bpy.data.objects.new("more", src.data)
                R["col"].objects.link(o)
                loc, rot, sc = src.matrix_world.decompose()
                o.matrix_world = Matrix.Translation((x, y, g1 + (loc.z - g0) * grow)) @ Matrix.Rotation(turn, 4, "Z") @ rot.to_matrix().to_4x4() @ Matrix.Diagonal((*(sc * grow), 1))
                o.color = src.color
                o.material_slots[0].link = "OBJECT"
                o.material_slots[0].material = src.material_slots[0].material
                more += 1
                R["extra"].append(o)
                done["land"].append(o)
    # tufts: four kinds, each stood on its own cloud of points
    if "tuftmat" not in made:
        gm = bpy.data.materials.new("tuft")
        try:
            gm.use_nodes = True
        except Exception:
            pass
        bs = next((x for x in gm.node_tree.nodes if x.type == "BSDF_PRINCIPLED"), None)
        if bs:
            bs.inputs["Base Color"].default_value = (0.16, 0.15, 0.11, 1)
            bs.inputs["Roughness"].default_value = 0.8
        made["tuftmat"] = gm
    rnd = random.Random(7)
    tufts = 0
    for kind in range(4):
        verts, faces = [], []
        for b in range(6):
            a, lean, h, w = rnd.random() * math.tau, rnd.random() * 0.12, 0.18 + rnd.random() * 0.22, 0.018
            base = Vector((math.cos(a) * 0.05, math.sin(a) * 0.05, 0))
            side = Vector((-math.sin(a), math.cos(a), 0)) * w
            tip = base + Vector((math.cos(a) * lean, math.sin(a) * lean, h))
            k0 = len(verts)
            verts += [base - side, base + side, tip]
            faces.append((k0, k0 + 1, k0 + 2))
        me = bpy.data.meshes.new("tuft")
        me.from_pydata(verts, [], faces)
        me.materials.append(made["tuftmat"])
        tuft = bpy.data.objects.new("tuft", me)
        R["col"].objects.link(tuft)
        pts = []
        for ci, c in enumerate(centres):
            for _ in range(9000):
                a, r = rnd.random() * math.tau, rnd.random() ** 0.6 * 60
                x, y = c.x + math.cos(a) * r, c.y + math.sin(a) * r
                if any((x - q.x) ** 2 + (y - q.y) ** 2 < 60 * 60 for q in centres[:ci]):
                    continue
                z = ground(x, y)
                if z is not None:
                    pts.append((x, y, z))
        pm = bpy.data.meshes.new("tufts")
        pm.from_pydata(pts, [], [])
        holder = bpy.data.objects.new("tufts", pm)
        R["col"].objects.link(holder)
        holder.instance_type = "VERTS"
        tuft.parent = holder
        tufts += len(pts)
        done["land"] += [tuft, holder]
    print("LOOK land at frame", frame, "way", len(way), "frames,", len(centres), "places: more trees and rocks", more, "tufts", tufts, flush=True)


def lens(R):
    scene = R["scene"]
    try:
        tree = bpy.data.node_groups.new("post", "CompositorNodeTree")
        scene.compositing_node_group = tree
        tree.interface.new_socket("Image", in_out="OUTPUT", socket_type="NodeSocketColor")
        rl, gl, out = tree.nodes.new("CompositorNodeRLayers"), tree.nodes.new("CompositorNodeGlare"), tree.nodes.new("NodeGroupOutput")
        try:
            gl.glare_type = "BLOOM"
        except Exception:
            gl.inputs["Type"].default_value = "Bloom"
        for name, v in (("Threshold", 1.2), ("Strength", 0.55), ("Size", 0.55)):
            if name in gl.inputs:
                gl.inputs[name].default_value = v
        tree.links.new(rl.outputs["Image"], gl.inputs["Image"])
        tree.links.new(gl.outputs["Image"], out.inputs[0])
        print("LOOK lens: bloom on", [i.name for i in gl.inputs])
    except Exception as e:
        print("LOOK lens failed:", repr(e))


def apply(R, d):
    cam = R["cam"]
    mw = cam.matrix_world
    fwd = -(mw.to_3x3() @ Vector((0, 0, 1))).normalized()
    right = (mw.to_3x3() @ Vector((1, 0, 0))).normalized()
    F = mw.translation + fwd * d["cam"]["focus"]
    fwd_flat = Vector((fwd.x, fwd.y, 0)).normalized()
    if "F" in done and (done["F"] - F).length < 25:
        k = 0.06
        F = done["F"].lerp(F, k)
        fwd_flat = done["fwd"].lerp(fwd_flat, k).normalized()
        right = done["right"].lerp(right, k).normalized()
    done["F"], done["fwd"], done["right"] = F, fwd_flat, right
    outdoors = d["sky"] is not None
    if not done["once"]:
        print("LOOK", "outdoors" if outdoors else "indoors", "focus", tuple(round(x, 1) for x in F))
        done["once"] = True
        R.setdefault("extra", [])
        if not R["opt"]("--look-nolens", flag=True):
            lens(R)
    if outdoors and not R["opt"]("--look-noland", flag=True):
        toid = find_terrain(R)
        if toid is not None and toid != done.get("terrain"):          # other land: what was added to the last is taken away
            done["terrain"] = toid
            land(R, d["frame"], toid)
    elif done.get("land"):
        for o in done["land"]:
            try:
                bpy.data.objects.remove(o)
            except Exception:
                pass
        done["land"], done["terrain"], R["extra"] = [], None, []
    if not R["opt"]("--look-noshapes", flag=True):
        shapes(R)
    for o in R.get("extra", []):                                   # what was added to the land is rounded too
        if o.name not in done["mods"] and len(o.data.vertices) < 4000:
            done["mods"].add(o.name)
            w = o.modifiers.new("weld", "WELD")
            w.merge_threshold = 1e-4
            b = o.modifiers.new("bevel", "BEVEL")
            sc = sum(o.matrix_world.to_scale()) / 3 or 1
            b.width, b.segments, b.limit_method, b.angle_limit = 0.03 / sc, 2, "ANGLE", math.radians(32)
            bake(o, (o.data.name, "extra", round(0.03 / sc, 3)))
    if not R["opt"]("--look-nosurfaces", flag=True):
        surfaces(R)
    if not R["opt"]("--look-nolights", flag=True):
        lights_and_air(R, d, outdoors, F, fwd_flat, right)
