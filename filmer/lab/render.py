"""An experiment: frames written by dump.py drawn by Blender instead of the browser.

    blender -b --python render.py -- FRAMES.jsonl OUT [--engine cycles|eevee] [--samples 64] [--width 1920]
                                     [--frames all | 120,150 | 100:200:10] [--fstop 1.2] [--exposure 0] [--blend FILE]
                                     [--no-text] [--no-bevel]

Every line of FRAMES.jsonl is read in turn (each only says what changed since the one before), and the
frames asked for are drawn into OUT as PNG. The shapes, where they stand and the camera are the replay's
own, to the frame; the light is Blender's: a sun with soft shadows, light bounced between things, glows
and fires that light what is around them, edges rounded a little, a lens with depth.
"""
import base64
import json
import math
import os
import sys
import time

import bpy
import numpy as np
from mathutils import Matrix, Vector

args = sys.argv[sys.argv.index("--") + 1:]
SRC, OUT = os.path.abspath(args[0]), os.path.abspath(args[1])


def opt(name, default=None, flag=False):
    if name in args:
        return True if flag else args[args.index(name) + 1]
    return False if flag else default


ENGINE = opt("--engine", "cycles")
SAMPLES = int(opt("--samples", 64))
WIDTH = int(opt("--width", 1920))
FSTOP = float(opt("--fstop", 1.2))
EXPOSURE = float(opt("--exposure", 0))
WANT = opt("--frames", "all")
GLOW = float(opt("--glow", 1.6))
GLOWLIGHT = float(opt("--glowlight", 60))
HAZE = float(opt("--haze", 0))
NO_TEXT, NO_BEVEL = opt("--no-text", flag=True), opt("--no-bevel", flag=True)
os.makedirs(OUT, exist_ok=True)
TEXDIR = os.path.join(OUT, "_tex")
os.makedirs(TEXDIR, exist_ok=True)

UP = Matrix.Rotation(math.radians(90), 4, "X")          # three.js has y up, Blender z: (x, y, z) -> (x, -z, y)
m4 = lambda e: Matrix((e[0::4], e[1::4], e[2::4], e[3::4]))          # three.js keeps a matrix column by column
f32 = lambda s: np.frombuffer(base64.b64decode(s), dtype=np.float32)


def wanted(n):
    if WANT == "all":
        return True
    if ":" in WANT:
        a, b, *s = (int(x) for x in WANT.split(":"))
        return a <= n <= b and (n - a) % (s[0] if s else 1) == 0
    return n in {int(x) for x in WANT.split(",")}


# ---------------------------------------------------------------- the scene, emptied
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
col = scene.collection
scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = WIDTH, WIDTH * 9 // 16, 100
scene.render.image_settings.file_format = "PNG"
scene.render.image_settings.compression = int(opt("--png", 15))
if ENGINE == "cycles":
    scene.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA", "METAL"):
        try:
            prefs.compute_device_type = kind
            prefs.get_devices()
            got = [d for d in prefs.devices if d.type == kind]
            if got:
                for d in prefs.devices:
                    d.use = d.type == kind
                print("LAB device", kind, [d.name for d in got])
                break
        except Exception:
            pass
    scene.cycles.device = "GPU"
    scene.cycles.samples = SAMPLES
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.02
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 6
    scene.cycles.sample_clamp_indirect = 8
else:
    scene.render.engine = "BLENDER_EEVEE"
    ee = scene.eevee
    for k, name, kind in (("shadow_step_count", "--shadow-steps", int), ("shadow_ray_count", "--shadow-rays", int), ("shadow_resolution_scale", "--shadow-res", float)):
        print("LAB eevee", k, getattr(ee, k, "?"))
        if opt(name):
            setattr(ee, k, kind(opt(name)))
    for k, v in (("taa_render_samples", SAMPLES), ("use_raytracing", not opt("--no-rt", flag=True)), ("use_shadows", not opt("--no-shadows", flag=True))):
        try:
            setattr(ee, k, v)
        except Exception as e:
            print("LAB eevee", k, e)
for k, v in (("view_transform", "AgX"), ("look", "AgX - Medium High Contrast")):
    try:
        setattr(scene.view_settings, k, v)
    except Exception as e:
        print("LAB view", k, e)
scene.view_settings.exposure = EXPOSURE              # three.js's ACES curve lifts everything by 1/0.6

cam_data = bpy.data.cameras.new("cam")
cam = bpy.data.objects.new("cam", cam_data)
col.objects.link(cam)
scene.camera = cam
cam_data.sensor_fit = "VERTICAL"
cam_data.clip_start, cam_data.clip_end = 0.1, 2400
cam_data.dof.use_dof = FSTOP > 0
cam_data.dof.aperture_fstop = FSTOP or 1

sun_data = bpy.data.lights.new("sun", "SUN")
sun = bpy.data.objects.new("sun", sun_data)
col.objects.link(sun)
sun_data.angle = math.radians(2.5)

# the sky: what the camera sees is the replay's own (horizon to top); what lights the scene is its
# 'hemisphere' light, sky colour from above and ground colour from below
world = bpy.data.worlds.new("world")
scene.world = world
try:
    world.use_nodes = True
except Exception:
    pass
wn, wl = world.node_tree.nodes, world.node_tree.links
wn.clear()
W = {}
tc = wn.new("ShaderNodeTexCoord")
sep = wn.new("ShaderNodeSeparateXYZ")
wl.new(tc.outputs["Generated"], sep.inputs[0])


def ramp(power):
    c = wn.new("ShaderNodeClamp")
    wl.new(sep.outputs["Z"], c.inputs[0])
    p = wn.new("ShaderNodeMath")
    p.operation = "POWER"
    wl.new(c.outputs[0], p.inputs[0])
    p.inputs[1].default_value = power
    return p


def rgb(nodes, v=(1, 1, 1)):
    n = nodes.new("ShaderNodeRGB")
    n.outputs[0].default_value = (*v, 1)
    return n


def mixc(nodes, links, a, b, fac=None, kind="MIX"):
    n = nodes.new("ShaderNodeMix")
    n.data_type, n.blend_type = "RGBA", kind
    n.inputs[0].default_value = 1
    if fac is not None:
        links.new(fac, n.inputs[0])
    links.new(a, n.inputs[6])
    links.new(b, n.inputs[7])
    return n.outputs[2]


W["horizon"], W["top"], W["up"], W["down"] = rgb(wn), rgb(wn), rgb(wn), rgb(wn)
seen = mixc(wn, wl, W["horizon"].outputs[0], W["top"].outputs[0], ramp(0.55).outputs[0])
half = wn.new("ShaderNodeMath")
half.operation = "GREATER_THAN"
wl.new(sep.outputs["Z"], half.inputs[0])
half.inputs[1].default_value = 0
lit = mixc(wn, wl, W["down"].outputs[0], W["up"].outputs[0], half.outputs[0])
path = wn.new("ShaderNodeLightPath")
both = mixc(wn, wl, lit, seen, path.outputs["Is Camera Ray"])
bg = wn.new("ShaderNodeBackground")
wl.new(both, bg.inputs["Color"])
wout = wn.new("ShaderNodeOutputWorld")
if HAZE > 0:
    vol = wn.new("ShaderNodeVolumeScatter")
    vol.inputs["Density"].default_value = HAZE
    vol.inputs["Anisotropy"].default_value = 0.3
    wl.new(vol.outputs[0], wout.inputs["Volume"])
wl.new(bg.outputs[0], wout.inputs["Surface"])

# ---------------------------------------------------------------- what the frames speak of
G = {"geos": {}, "mats": {}, "texs": {}, "objs": {}}       # as dump.py wrote them
meshes, mats, images, things = {}, {}, {}, {}
three = {}                                                 # id -> the matrix three.js had for it
shown = set()
lamps = {}

quad = bpy.data.meshes.new("quad")
quad.from_pydata([(-.5, -.5, 0), (.5, -.5, 0), (.5, .5, 0), (-.5, .5, 0)], [], [(0, 1, 2, 3)])
quad.uv_layers.new(name="UVMap")
for k, uv in enumerate(((0, 0), (1, 0), (1, 1), (0, 1))):
    quad.uv_layers[0].data[k].uv = uv
bpy.ops.mesh.primitive_ico_sphere_add(subdivisions=1, radius=1)
ball = bpy.context.active_object.data
bpy.data.objects.remove(bpy.context.active_object)


def image(key):
    if key not in images:
        t = G["texs"][key]
        images[key] = None
        if t["url"]:
            fn = os.path.join(TEXDIR, key + ".png")
            open(fn, "wb").write(base64.b64decode(t["url"].split(",", 1)[1]))
            images[key] = bpy.data.images.load(fn)
            images[key].colorspace_settings.name = "sRGB" if t["srgb"] else "Non-Color"
    return images[key]


def mesh(key, flat):
    if (key, flat) not in meshes:
        d = G["geos"][key]
        p = f32(d["p"]).reshape(-1, 3)
        me = bpy.data.meshes.new(key[:8])
        if "i" in d:
            idx = np.frombuffer(base64.b64decode(d["i"]), dtype=np.uint32)
        else:
            a, b = d.get("range", (0, len(p)))
            idx = np.arange(a, b, dtype=np.uint32)
        idx = idx[:len(idx) // 3 * 3].reshape(-1, 3)
        me.from_pydata(p.tolist(), [], idx.tolist())
        if "c" in d and len(me.vertices) == len(p):
            c = f32(d["c"]).reshape(-1, d["cs"]) / d.get("cn", 1)
            rgba = np.ones((len(p), 4), dtype=np.float32)
            rgba[:, :3] = c[:, :3]
            me.color_attributes.new(name="Col", type="FLOAT_COLOR", domain="POINT").data.foreach_set("color", rgba.ravel())
        if "uv" in d and len(idx):
            uv = f32(d["uv"]).reshape(-1, 2)
            layer = me.uv_layers.new(name="UVMap")
            loops = np.empty(len(me.loops), dtype=np.int32)
            me.loops.foreach_get("vertex_index", loops)
            layer.data.foreach_set("uv", uv[loops].ravel())
        if len(idx):
            me.polygons.foreach_set("use_smooth", np.full(len(me.polygons), not flat))
        me.update()
        meshes[(key, flat)] = me
    return meshes[(key, flat)]


def points(key):
    if ("pts", key) not in meshes:
        p = f32(G["geos"][key]["p"]).reshape(-1, 3)
        me = bpy.data.meshes.new("pts")
        me.from_pydata(p.tolist(), [], [])
        meshes[("pts", key)] = me
    return meshes[("pts", key)]


def material_new(key):
    """A three.js material as Blender nodes; .lab keeps the nodes a frame may change (colour, opacity, glow)."""
    if key in mats:
        return mats[key]
    d = G["mats"][key]
    m = bpy.data.materials.new(d["type"][:12])
    try:
        m.use_nodes = True
    except Exception:
        pass
    n, l = m.node_tree.nodes, m.node_tree.links
    n.clear()
    out = n.new("ShaderNodeOutputMaterial")
    c, o = rgb(n), n.new("ShaderNodeValue")
    o.outputs[0].default_value = 1
    lab = {"c": c, "o": o, "d": d}
    colour, alpha = c.outputs[0], o.outputs[0]
    if d["vc"]:
        vc = n.new("ShaderNodeVertexColor")
        vc.layer_name = "Col"
        colour = mixc(n, l, colour, vc.outputs["Color"], kind="MULTIPLY")
    img = image(d["map"]) if d.get("map") else None
    if img:
        tex = n.new("ShaderNodeTexImage")
        tex.image = img
        rep = G["texs"][d["map"]]["repeat"]
        if rep != [1, 1]:
            uv, mp = n.new("ShaderNodeUVMap"), n.new("ShaderNodeMapping")
            mp.inputs["Scale"].default_value = (rep[0], rep[1], 1)
            l.new(uv.outputs[0], mp.inputs["Vector"])
            l.new(mp.outputs[0], tex.inputs["Vector"])
        colour = mixc(n, l, colour, tex.outputs["Color"], kind="MULTIPLY")
        ma = n.new("ShaderNodeMath")
        ma.operation = "MULTIPLY"
        l.new(alpha, ma.inputs[0])
        l.new(tex.outputs["Alpha"], ma.inputs[1])
        alpha = ma.outputs[0]
    lit = d["type"] in ("MeshStandardMaterial", "MeshLambertMaterial")
    if lit:
        info = n.new("ShaderNodeObjectInfo")                    # an instance's own colour (white for the rest)
        colour = mixc(n, l, colour, info.outputs["Color"], kind="MULTIPLY")
        bsdf = n.new("ShaderNodeBsdfPrincipled")
        l.new(colour, bsdf.inputs["Base Color"])
        l.new(alpha, bsdf.inputs["Alpha"])
        bsdf.inputs["Roughness"].default_value = d["rough"]
        bsdf.inputs["Metallic"].default_value = d["metal"]
        e, ei = rgb(n, (0, 0, 0)), n.new("ShaderNodeValue")
        l.new(e.outputs[0], bsdf.inputs["Emission Color"])
        l.new(ei.outputs[0], bsdf.inputs["Emission Strength"])
        lab["e"], lab["ei"] = e, ei
        if not NO_BEVEL and not d["vc"] and ENGINE == "cycles":
            bev = n.new("ShaderNodeBevel")
            bev.samples = 4
            bev.inputs["Radius"].default_value = 0.018
            l.new(bev.outputs[0], bsdf.inputs["Normal"])
        fogged(n, l, lab, bsdf.outputs[0], out)
    else:                                                       # unlit in three.js: it gives off its own colour
        em, tr = n.new("ShaderNodeEmission"), n.new("ShaderNodeBsdfTransparent")
        l.new(colour, em.inputs["Color"])
        em.inputs["Strength"].default_value = 1.5 if d["type"] == "SpriteMaterial" and d["fog"] else 1     # labels: as bright as on the page
        if d["add"]:                                            # added to what is behind it
            mul = n.new("ShaderNodeMath")
            mul.operation = "MULTIPLY"
            pw = n.new("ShaderNodeMath")
            pw.operation = "POWER"
            l.new(alpha, pw.inputs[0])
            pw.inputs[1].default_value = 2.2
            l.new(pw.outputs[0], mul.inputs[0])
            mul.inputs[1].default_value = GLOW
            l.new(mul.outputs[0], em.inputs["Strength"])
            add = n.new("ShaderNodeAddShader")
            l.new(em.outputs[0], add.inputs[0])
            l.new(tr.outputs[0], add.inputs[1])
            l.new(add.outputs[0], out.inputs["Surface"])
        else:
            mx = n.new("ShaderNodeMixShader")
            l.new(alpha, mx.inputs[0])
            l.new(tr.outputs[0], mx.inputs[1])
            l.new(em.outputs[0], mx.inputs[2])
            if d["fog"] and d["type"] == "MeshBasicMaterial":
                fogged(n, l, lab, mx.outputs[0], out)
            else:
                l.new(mx.outputs[0], out.inputs["Surface"])
    see_through = d["add"] or not d["depthWrite"] or d["type"] in ("SpriteMaterial", "PointsMaterial")
    try:
        m.surface_render_method = "BLENDED" if see_through else "DITHERED"
    except Exception:
        pass
    lab["soft"] = see_through or not lit
    m["lab"] = key
    mats[key] = (m, lab)
    return mats[key]


FOG = {"c": (0, 0, 0), "near": 1e6, "far": 2e6}


mstate, lampseen = {}, {}


def material(key):
    """The material for a three.js one, made (again, if it was thrown away) in the state it was last told to be in."""
    if key not in mats:
        material_new(key)
        if key in mstate:
            restyle(key, mstate[key])
    return mats[key]


def fogged(n, l, lab, shader, out):
    cd, mr, em, mx = n.new("ShaderNodeCameraData"), n.new("ShaderNodeMapRange"), n.new("ShaderNodeEmission"), n.new("ShaderNodeMixShader")
    l.new(cd.outputs["View Distance"], mr.inputs["Value"])
    l.new(mr.outputs[0], mx.inputs[0])
    l.new(shader, mx.inputs[1])
    l.new(em.outputs[0], mx.inputs[2])
    l.new(mx.outputs[0], out.inputs["Surface"])
    lab["fog"] = (mr, em)
    refog(lab)


def refog(lab):
    mr, em = lab["fog"]
    mr.inputs["From Min"].default_value, mr.inputs["From Max"].default_value = FOG["near"], FOG["far"]
    em.inputs["Color"].default_value = (*FOG["c"], 1)


def restyle(key, s):
    if key not in mats:
        return
    _, lab = mats[key]
    lab["c"].outputs[0].default_value = (*s["c"], 1)
    lab["o"].outputs[0].default_value = s["o"]
    if "e" in lab:
        lab["e"].outputs[0].default_value = (*s["e"], 1)
        lab["ei"].outputs[0].default_value = s["ei"] if any(s["e"]) else 0
    lab["now"] = s


def new_object(name, data, soft):
    o = bpy.data.objects.new(name, data)
    col.objects.link(o)
    o.visible_shadow = not soft
    o.hide_render = o.hide_viewport = True
    return o


def give(o, mat):
    if not o.data.materials:
        o.data.materials.append(None)
    o.material_slots[0].link = "OBJECT"
    o.material_slots[0].material = mat


def drop(th):
    for o in th["objs"]:
        bpy.data.objects.remove(o)


def blob(d, md):
    """The dark disc three.js lays under a figure for want of a real shadow: not wanted where shadows are real."""
    return md["type"] == "MeshBasicMaterial" and not md["depthWrite"] and not md["add"] and not md["vc"] and not md.get("map")


def build(oid, d):
    geo_was = None
    if oid in things:
        geo_was = things[oid]["geo"]
        drop(things[oid])
        shown.discard(oid)
    md = G["mats"][d["mat"]]
    mat, lab = material(d["mat"])
    th = {"d": d, "objs": [], "kind": d["type"], "lab": lab, "skip": False, "mat": mat, "geo": geo_was}
    if d["type"] == "Sprite":
        th["text"] = not md["add"] and md["fog"]
        th["glow"] = md["add"]
        o = new_object("sprite", quad, True)
        give(o, mat)
        th["objs"].append(o)
    elif d["type"] == "Points":
        o = new_object("points", bpy.data.meshes.new("pts"), True)
        o.instance_type = "VERTS"
        b = bpy.data.objects.new("mote", ball)
        col.objects.link(b)
        give(b, mat)
        b.parent = o
        b.visible_shadow = False
        r = (md.get("size") or 0.2) * (0.07 if md.get("atten", True) else 0.3)
        b.scale = (r, r, r)
        th["objs"] += [o, b]
    elif d["type"] == "Instanced":
        th["inst"] = [m4(row.tolist()) for row in f32(d["im"]).reshape(-1, 16)]
        th["ic"] = f32(d["ic"]).reshape(-1, 3) if "ic" in d else None
    else:
        th["blob"] = blob(d, md)
    things[oid] = th


def forget(mk):
    """A shape nothing wears any more is thrown away (motes and cloth are a new shape every frame: kept, they
    are thousands, and every new one is slower to make than the last). Should it be wanted again it is made again."""
    me = meshes.get(mk)
    if me is not None and me.users == 0:
        del meshes[mk]
        bpy.data.meshes.remove(me)


def regeo(oid, key):
    th = things.get(oid)
    if not th or th["kind"] == "Sprite" or th.get("gone"):
        return
    was = th.get("meshkey")
    th["mat"], th["lab"] = material(th["d"]["mat"])
    if th["kind"] == "Points":
        th["objs"][0].data = points(key)
        th["meshkey"] = ("pts", key)
        forget(was)
        return
    me = mesh(key, G["mats"][th["d"]["mat"]]["flat"])
    th["meshkey"] = (key, G["mats"][th["d"]["mat"]]["flat"])
    if not th["objs"]:                                            # made now that its shape is known
        for k in range(len(th["inst"]) if th["kind"] == "Instanced" else 1):
            o = new_object(th["d"].get("name") or th["kind"], me, th["lab"]["soft"])
            if th.get("ic") is not None:
                o.color = (*th["ic"][k].tolist(), 1)
            th["objs"].append(o)
    for o in th["objs"]:
        o.data = me
        give(o, th["mat"])
    forget(was)


def place(oid):
    th, M = things.get(oid), three.get(oid)
    if not th or M is None or th["kind"] == "Sprite":
        return
    if not th["objs"]:
        return
    if th["kind"] == "Instanced":
        for o, im in zip(th["objs"], th["inst"]):
            o.matrix_world = UP @ M @ im
    else:
        th["objs"][0].matrix_world = UP @ M


SPENT, _at = {}, [0.0]


def tick(name):
    now = time.time()
    if name:
        SPENT[name] = SPENT.get(name, 0) + now - _at[0]
    _at[0] = now


def frame(d):
    tick(None)
    for kind in G:
        G[kind].update(d["defs"][kind])
    tick("defs")
    for oid, od in d["defs"]["objs"].items():
        build(int(oid), od)
    tick("build")
    for oid, key in d["og"].items():
        things[int(oid)]["geo"] = key
        regeo(int(oid), key)
    for oid in d["defs"]["objs"]:                                 # a thing made anew keeps the shape it had
        th = things[int(oid)]
        if oid not in d["og"] and th["geo"]:
            regeo(int(oid), th["geo"])
    tick("regeo")
    for oid, e in d["mx"].items():
        three[int(oid)] = m4(e)
        place(int(oid))
    for oid in d["defs"]["objs"]:
        place(int(oid))
    tick("place")
    for key, s in d["ms"].items():
        mstate[key] = s
        restyle(key, s)
    tick("restyle")
    now = set()
    for oid in d["vis"]:
        th = things.get(oid)
        if th and not (th.get("blob") and sum(th["lab"].get("now", {"c": (1, 1, 1)})["c"]) < 0.05) and not (NO_TEXT and th.get("text")):
            now.add(oid)
    for oid in shown - now:
        for o in things[oid]["objs"]:
            o.hide_render = o.hide_viewport = True
    for oid in now - shown:
        th = things[oid]
        if th.get("gone"):                                        # put away as long unseen, and here again
            build(oid, th["d"])
            if things[oid]["geo"]:
                regeo(oid, things[oid]["geo"])
            place(oid)
        for o in things[oid]["objs"]:
            o.hide_render = o.hide_viewport = False
    for oid in now:
        things[oid]["last"] = d["frame"]
    if d["frame"] % 100 == 0:                                     # what has not been seen for five seconds is put away,
        for oid, th in things.items():                            # and the materials, pictures and lamps nothing uses any more
            if th["objs"] and oid not in now and d["frame"] - th.get("last", -1e9) > 150:
                drop(th)
                mk, th["objs"], th["gone"] = th.pop("meshkey", None), [], True
                forget(mk)
        for key, (m, _) in list(mats.items()):
            if m.users == 0:
                del mats[key]
                bpy.data.materials.remove(m)
        for key, im in list(images.items()):
            if im is not None and im.users == 0:
                del images[key]
                bpy.data.images.remove(im)
        for k, lo in list(lamps.items()):
            if d["frame"] - lampseen.get(k, -1e9) > 150:
                ld = lo.data
                del lamps[k]
                bpy.data.objects.remove(lo)
                bpy.data.lights.remove(ld)
    shown.clear()
    shown.update(now)
    tick("show")
    # the camera, and what always faces it
    c = d["cam"]
    cam.matrix_world = UP @ m4(c["m"])
    cam_data.angle_y = math.radians(c["fov"])
    cam_data.dof.focus_distance = max(0.5, c["focus"])
    rot = cam.matrix_world.to_3x3().normalized().to_4x4()
    for oid in now:
        th = things[oid]
        if th["kind"] == "Sprite":
            M = three[oid]
            pos = UP @ M.to_translation()
            sx, sy = M.col[0].to_3d().length, M.col[1].to_3d().length
            cx, cy = th["d"].get("center", (0.5, 0.5))
            th["objs"][0].matrix_world = Matrix.Translation(pos) @ rot @ Matrix.Diagonal((sx, sy, 1, 1)) @ Matrix.Translation((0.5 - cx, 0.5 - cy, 0))
    tick("sprites")
    # light
    used = set()
    sun.hide_render = True
    for L in d["lights"]:
        if L["type"] == "DirectionalLight":
            away = Vector(L["p"]) - Vector(L["t"])               # a sun shines down its own -z
            sun.matrix_world = UP @ away.to_track_quat("Z", "Y").to_matrix().to_4x4()
            sun_data.color, sun_data.energy = L["c"], L["i"]
            sun.hide_render = False
        elif L["type"] == "HemisphereLight":
            k = L["i"] / math.pi
            W["up"].outputs[0].default_value = (*[x * k for x in L["c"]], 1)
            W["down"].outputs[0].default_value = (*[x * k for x in L["ground"]], 1)
        elif L["type"] == "PointLight":
            if L["id"] not in lamps:
                ld = bpy.data.lights.new("lamp", "POINT")
                ld.shadow_soft_size = 0.3
                ld.use_shadow = not opt("--no-lampshadows", flag=True)
                lo = bpy.data.objects.new("lamp", ld)
                col.objects.link(lo)
                lamps[L["id"]] = lo
            lo = lamps[L["id"]]
            lo.location = UP @ Vector(L["p"])
            lo.data.color = L["c"]
            lo.data.energy = L["i"] * 4 * math.pi ** 2 * 1.5     # candela to Blender's watts, and some for three.js's slower falling off
            used.add(L["id"])
    if GLOWLIGHT > 0:
        for oid in now:
            th = things[oid]
            if th.get("glow"):
                st, M = th["lab"].get("now"), three[oid]
                size = (M.col[0].to_3d().length + M.col[1].to_3d().length) / 2
                if not st or st["o"] * size < 0.05 or size > 30:
                    continue
                key = ("glow", oid)
                if key not in lamps:
                    ld = bpy.data.lights.new("glow", "POINT")
                    ld.shadow_soft_size = 0.2
                    ld.use_shadow = ENGINE == "cycles"           # Eevee has room for only so many shadows
                    lo = bpy.data.objects.new("glow", ld)
                    col.objects.link(lo)
                    lamps[key] = lo
                lo = lamps[key]
                lo.location = UP @ M.to_translation()
                lo.data.color = [max(0.02, x) for x in st["c"]]
                lo.data.energy = GLOWLIGHT * st["o"] * size * size
                used.add(key)
    tick("lights")
    for k in used:
        lampseen[k] = d["frame"]
    for k, lo in lamps.items():
        if lo.hide_render != (k not in used):
            lo.hide_render = lo.hide_viewport = k not in used
    tick("lamps")
    fog = d["fog"] or {"c": (0, 0, 0), "near": 1e6, "far": 2e6}
    if (tuple(fog["c"]), fog["near"], fog["far"]) != (tuple(FOG["c"]), FOG["near"], FOG["far"]):
        FOG.update(c=tuple(fog["c"]), near=fog["near"], far=fog["far"])
        for _, lab in mats.values():
            if "fog" in lab:
                refog(lab)
    if d["sky"]:
        W["horizon"].outputs[0].default_value = (*d["sky"]["horizon"], 1)
        W["top"].outputs[0].default_value = (*(d["sky"]["bands"][4] if d["sky"]["banded"] else d["sky"]["top"]), 1)
    elif d["bg"]:
        W["horizon"].outputs[0].default_value = W["top"].outputs[0].default_value = (*d["bg"], 1)
    tick("fog")


t0 = time.time()
drawn = 0
with open(SRC, encoding="utf-8") as fh:
    for line in fh:
        ta = time.time()
        d = json.loads(line)
        tb = time.time()
        frame(d)
        tc = time.time()
        if d["frame"] % 500 == 0 and not wanted(d["frame"]):
            print(f"LAB past {d['frame']} set {tc - tb:.2f} shapes {len(bpy.data.meshes)} things {len(bpy.data.objects)} lamps {len(lamps)} mats {len(mats)} {tc - t0:.0f}s " + " ".join(f"{k} {v:.0f}" for k, v in SPENT.items()), flush=True)
        if wanted(d["frame"]):
            scene.render.filepath = os.path.join(OUT, f"{d['frame']:06d}.png")
            t1 = time.time()
            if opt("--look", flag=True):
                sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
                import look
                look.apply(globals(), d)
            bpy.ops.render.render(write_still=True)
            drawn += 1
            if d["frame"] % 300 == 0:
                print("LAB kept", len(bpy.data.meshes), "shapes", len(bpy.data.objects), "things", len(bpy.data.materials), "materials", flush=True)
            print(f"LAB frame {d['frame']} read {tb - ta:.2f} set {tc - tb:.2f} draw {time.time() - t1:.2f} ({len(shown)} things)", flush=True)
if opt("--blend"):
    for o in bpy.data.objects:
        o.hide_viewport = o.hide_render
    bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(opt("--blend")))
print(f"LAB {drawn} frames in {time.time() - t0:.0f}s")
