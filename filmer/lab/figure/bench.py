"""An experiment: the replay's people stood in a row and photographed, without and with the parts made
in Blender (parts.py). The replay's own figures.js is used as it is.

    python bench.py OUTDIR [PARTS.js]         (PARTS.js: server/app/parts.js unless another is named)
"""
import functools
import http.server
import os
import shutil
import subprocess
import sys
import tempfile
import threading

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(os.path.dirname(HERE)))
from adventurefilm import core  # noqa: E402

BEFORE = os.environ.get("BENCH_BEFORE", "ecc5287")              # figures.js as it was before it wore parts (or another commit's, which wears them)
BEFORE_SCENE = "a57d26a"                                       # scenery.js as it was before its tombs, obelisks, bones and signs were made in Blender
APP = os.path.join(HERE, "..", "..", "..", "server", "app")
PAGE = """<!doctype html><meta charset="utf-8"><style>html,body{margin:0;background:#11151c}canvas{display:block}</style><canvas id="c"></canvas>
<script type="module">
import * as THREE from "./three.module.min.js";
const q = new URLSearchParams(location.search);
const F = await import(q.get("parts") === "1" ? "./new/figures.js" : "./old/figures.js"), SC = await import(q.get("parts") === "1" ? "./new/scenery.js" : "./old/scenery.js");
const W = 1920, H = 1080, renderer = new THREE.WebGLRenderer({ canvas: document.getElementById("c"), antialias: true });
renderer.setSize(W, H); renderer.shadowMap.enabled = true; renderer.shadowMap.type = THREE.PCFSoftShadowMap; renderer.toneMapping = THREE.ACESFilmicToneMapping; renderer.toneMappingExposure = 1.15;
const scene = new THREE.Scene(); scene.background = new THREE.Color(0x1a2230);
scene.add(new THREE.HemisphereLight(0xbcd0ff, 0x3a3020, 1.1));
const sun = new THREE.DirectionalLight(0xfff0d8, 2.6); sun.position.set(-6, 10, 8); sun.castShadow = true; sun.shadow.mapSize.set(4096, 4096);
Object.assign(sun.shadow.camera, { left: -12, right: 12, top: 8, bottom: -8 }); sun.shadow.bias = -0.0004; scene.add(sun);
const rim = new THREE.DirectionalLight(0x88aaff, 1.2); rim.position.set(6, 5, -8); scene.add(rim);
const ground = new THREE.Mesh(new THREE.PlaneGeometry(60, 60), new THREE.MeshStandardMaterial({ color: 0x4a5a40, roughness: 1 })); ground.rotation.x = -Math.PI / 2; ground.receiveShadow = true; scene.add(ground);
const CLS = { WARRIOR: 0xC79C6E, PALADIN: 0xF58CBA, HUNTER: 0xABD473, ROGUE: 0xFFF569, PRIEST: 0xF0F0F0, SHAMAN: 0x0070DE, MAGE: 0x69CCF0, WARLOCK: 0x9482C9, DRUID: 0xFF7D0A };
const POSE = [{ walk: 1, phase: 0.9 }, {}, { act: "shoot", f: 0.6 }, { act: "swing", f: 0.3 }, { act: "cast", f: 0.5 }, { walk: 1, phase: 4 }, { act: "cast", f: 0.5 }, {}, { walk: 1, phase: 2.2 }];
const SKIN = [0xe0b48c, 0xc79a74, 0x8a5a3c, 0xf0c8a8], HAIR = [0x2a2018, 0x6b4a2b, 0xc8a050, 0x8a3018];
const view = q.get("view") || "row", names = Object.keys(CLS), pick = view === "row" ? names : (q.get("who") || "WARRIOR,MAGE,ROGUE").split(",");
const stand = (rig, k, n, pose, gap = 1.9) => { rig.pose({ t: 1, ...pose }); rig.root.position.x = (k - (n - 1) / 2) * gap; rig.root.rotation.y = 0.6; rig.root.traverse(o => { if (o.isMesh) o.receiveShadow = true; }); scene.add(rig.root); };
if (view === "beasts") [["wolf", 0x6b5034], ["cat", 0x3a3046], ["bear", 0x5a3a24], ["stag", 0x8a6a44], ["seal", 0x6a7a8a], ["spider", 0x4a3a5a]].forEach(([shape, color], k) => stand(F.beast({ color, shape }), k, 6, k % 2 ? { walk: 1, phase: 1 } : {}));
if (view === "foes") ["豺狼人", "魚人", "骷髏戰士", "迪菲亞盜賊", "暗影法師", "暴風城衛兵"].forEach((name, k) => stand(F.humanoid({ armor: 0x6a2a24, trim: 0x3a1a14, skin: 0xc79a74, hair: 0x1a1410, ...F.foeLook(name, k) }), k, 7, k % 2 ? { act: "swing", f: 0.3 } : {}, 1.5));
if (view === "foes") stand(F.formRig("moonkin"), 6, 7, {}, 1.5);
if (view === "forms") ["cat", "bear", "cheetah", "seal", "moonkin", "ghostwolf"].forEach((form, k) => stand(F.formRig(form), k, 6, k % 2 ? { walk: 1, phase: 1 } : {}, 2.3));   // a druid's shapes, a shaman's wolf
if (view === "scene") {                                        // trees and buildings on flat ground, as scenery.js grows them beside a road along x
  const T = { seed: 7, size: 60, avgColor: new THREE.Color(0x4a5a40), height: () => 0, pathDist: (x, z) => Math.abs(z), info: (x, z) => ({ b: { water: 0, forest: z < 0 ? 0.9 : 0.25, mount: 0, snow: 0, dry: 0 } }) };
  if (!q.get("town")) { const trees = SC.scatter({ ...T, size: 34 }, { cx: 0, cz: -14, biome: { trees: { pine: 3, broad: 3, giant: 1, bush: 2, dead: 1, palm: 1, cactus: 1 }, lush: 0.4 } });
    trees.children.filter(o => !o.isInstancedMesh).forEach(o => trees.remove(o)); scene.add(trees); }
  else { const S = SC.sights(T, { avoid: [[-16, 0], [16, 0]] }, { sights: q.get("town") === "1" ? ["house", "tower", "well", "ruin", "house"] : q.get("town").split(","), dense: 14 }); scene.add(S.group); window.__S = S; }
}
if (view === "zoo") {                                          // a polymorphed sheep, a flight-path bird, and pets of each kind
  const put = (o, x, z = 0, ry = 0.6) => { o.position.set(x, 0, z); o.rotation.y = ry; scene.add(o); };   // as the replay has them: casting shadows, not taking them
  put(F.sheep(), -3.7);
  const b = F.bird(0x6a4a30); b.flap(0.3); b.root.scale.setScalar(0.8); put(b.root, -1.4, -2.5, 0.9); b.root.position.y = 1.3;
  if (F.pet) ["小鬼", "虛無行者", "魅魔", "地獄獵犬", "豹", "熊"].forEach((f, k) => { const r = F.pet(f, "HUNTER"); r.pose({ t: 1, ...(k % 2 ? { walk: 1, phase: 1 } : {}) }); put(r.root, 0.3 + k * 0.85, 1.2); });
}
if (!["beasts", "foes", "zoo", "scene", "forms"].includes(view)) pick.forEach((cls, k) => {
  const col = new THREE.Color(CLS[cls]);
  const rig = F.humanoid({ ...F.heroLook(cls), armor: col.clone(), trim: col.clone().multiplyScalar(0.5), skin: SKIN[k % 4], hair: HAIR[k % 4], cape: view === "row" && k % 3 === 0 ? 0x802020 : null });
  rig.pose({ t: 1, ...(view === "row" ? POSE[k] : {}) });
  rig.root.position.x = (k - (pick.length - 1) / 2) * (view === "row" ? 1.5 : 1.25); rig.root.rotation.y = view === "row" ? 0.35 : 0.45 - k * 0.3;
  rig.root.traverse(o => { if (o.isMesh) o.receiveShadow = true; });
  scene.add(rig.root);
});
const camera = new THREE.PerspectiveCamera(view === "row" ? 30 : 26, W / H, 0.1, 200);
if (view === "row") { camera.position.set(0, 3.4, 15); camera.lookAt(0, 1.0, 0); }
else if (view === "forms") { camera.position.set(0, 3.0, 17); camera.lookAt(0, 0.9, 0); }
else if (view === "beasts") { camera.position.set(0, 2.6, 14); camera.lookAt(0, 0.6, 0); }
else if (view === "scene") { camera.fov = 50; camera.updateProjectionMatrix(); camera.position.set(0, 9, 26); camera.lookAt(0, 1.5, -4); }
else if (view === "zoo") { camera.position.set(0.4, 3.0, 13); camera.lookAt(0, 0.7, 0); }
else if (view === "foes") { camera.position.set(0, 3.2, 17); camera.lookAt(0, 0.9, 0); }
else if (view === "far") { camera.fov = 48; camera.updateProjectionMatrix(); camera.position.set(0, 9, 13); camera.lookAt(0, 0.8, 0); }
else { camera.position.set(0.6, 1.9, 6.2); camera.lookAt(0, 1.12, 0); }
if (q.get("cam")) { const [x, y, z, lx, ly, lz, fov] = q.get("cam").split(",").map(Number); camera.fov = fov; camera.updateProjectionMatrix(); camera.position.set(x, y, z); camera.lookAt(lx, ly, lz); }   // a closer look
if (q.get("look") && window.__S) { const g = window.__S.group.children[+q.get("look")], d = (q.get("dist") || "5,3,6").split(",").map(Number);   // a sight seen from in front of it
  camera.fov = 40; camera.updateProjectionMatrix(); camera.position.copy(g.localToWorld(new THREE.Vector3(d[0], d[1], d[2]))); camera.lookAt(g.localToWorld(new THREE.Vector3(0, d[3] ?? 1.2, 0))); }
renderer.render(scene, camera); document.title = "done";
</script>"""


# what is photographed: a view of bench's own, or one of them seen from closer (x, y, z, looking at x, y, z, field of view)
ONLY = os.environ.get("BENCH_ONLY")                             # e.g. BENCH_ONLY=scene: only the views whose name starts so
VIEWS = [("row", None), ("near", None), ("far", None), ("beasts", None), ("foes", None), ("scene", None), ("scene-near", "-4,3.2,6,-4,2.4,-6,50"), ("scene-town", "town=1&cam=0,14,32,0,1,0,55"), ("scene-house", "town=1&cam=-3,4.5,-1,-6,2,6,60"), ("scene-props", "town=camp,stones,lamp,totem,lantern,camp&cam=0,11,26,0,1,0,50"), ("scene-camp", "town=camp,camp,camp&look=0&dist=3.5,3.6,6.5,0.6"), ("scene-totem", "town=totem,totem,totem&look=0&dist=1.5,2.4,5,1.9"), ("scene-lamp", "town=lamp,lamp,lamp&look=0&dist=1.5,2,3.4,2.2"), ("scene-tomb", "town=tomb,tomb,tomb&look=0&dist=2.5,3,6,0.6"), ("scene-obelisk", "town=obelisk,obelisk,obelisk&look=0&dist=3,3.5,9,3.2"), ("scene-bones", "town=bones,bones,bones&look=0&dist=5,4.5,7,0.6"), ("scene-sign", "town=sign,sign,sign&look=0&dist=1,1.8,3.6,1.6"), ("scene-rest", "town=tomb,obelisk,bones,sign,tomb,bones&cam=0,11,26,0,1,0,50"), ("scene-lantern", "town=lantern,lantern,lantern&look=0&dist=2.2,2,3.6,1.7"), ("zoo", None), ("forms", None), ("zoo-bird", "-1.4,6,1.5,-1.4,1.3,-2.5,40"),
         ("beasts-wolf", "-3.2,1.5,4.2,-4.6,0.55,0,32"), ("beasts-bear", "0.6,1.8,4.8,-0.95,0.7,0,32"), ("beasts-seal", "4.2,1.2,3.8,2.85,0.35,0,32"),
         ("foes-murloc", "-2.0,1.9,2.6,-3,1.7,0,30"), ("foes-owl", "5.5,2.2,3.0,4.5,1.8,0,30"),
         ("forms-cat", "-5.75,1.6,4.6,-5.75,0.7,0,30"), ("forms-stag", "-1.15,1.8,5,-1.15,0.9,0,30"), ("forms-seal", "1.15,1.4,4.4,1.15,0.5,0,30"), ("forms-moonkin", "3.45,2.6,6,3.45,1.5,0,30"),
         ("near-faces", "who=MAGE,DRUID,HUNTER,PRIEST&cam=0.2,1.95,3.2,0,1.82,0,30")]


def main(out, parts):
    os.makedirs(out, exist_ok=True)
    web = tempfile.mkdtemp(prefix="figbench-")
    for kind in ("old", "new"):                                  # old: the same figures.js with no parts to wear
        os.makedirs(os.path.join(web, kind))
        for name in ("figures.js", "scenery.js"):
            shutil.copy(os.path.join(APP, name), os.path.join(web, kind))
        text = (subprocess.run(["git", "show", BEFORE + ":server/app/figures.js"], capture_output=True, cwd=APP, check=True).stdout.decode("utf-8")
                .replace('import { lerp, glowTex }', ('const PARTS = {};' + chr(10) if BEFORE == "ecc5287" else '') + 'import { lerp, glowTex }') if kind == "old"
                else open(os.path.join(APP, "figures.js"), encoding="utf-8").read()).replace('"./three.module.min.js"', '"../three.module.min.js"')
        open(os.path.join(web, kind, "figures.js"), "w", encoding="utf-8").write(text)
        text = (subprocess.run(["git", "show", BEFORE_SCENE + ":server/app/scenery.js"], capture_output=True, cwd=APP, check=True).stdout.decode("utf-8") if kind == "old"
                else open(os.path.join(APP, "scenery.js"), encoding="utf-8").read()).replace('"./three.module.min.js"', '"../three.module.min.js"')
        open(os.path.join(web, kind, "scenery.js"), "w", encoding="utf-8").write(text)
    shutil.copy(parts, os.path.join(web, "new", "parts.js")); shutil.copy(parts, os.path.join(web, "old", "parts.js"))   # the old scenery.js reads trees from it too
    shutil.copy(os.path.join(APP, "vendor", "three.module.min.js"), web)
    open(os.path.join(web, "index.html"), "w", encoding="utf-8").write(PAGE)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=web)
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for view, cam in [v for v in VIEWS if not ONLY or v[0].startswith(ONLY)]:
        for p in (0, 1):
            shot = os.path.join(out, f"{view}-{'new' if p else 'old'}.png")
            subprocess.run([core.browser(), "--headless=new", "--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist", "--hide-scrollbars", "--no-first-run",
                            "--force-device-scale-factor=1", "--window-size=1920,1080", f"--user-data-dir={os.path.join(web, 'profile')}", "--virtual-time-budget=8000",
                            f"--screenshot={shot}", f"http://127.0.0.1:{srv.server_port}/index.html?parts={p}&view={view.split('-')[0]}" + (("&" + cam if "=" in cam else f"&cam={cam}") if cam else "")],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
            print(shot, os.path.exists(shot))


if __name__ == "__main__":
    main(os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else os.path.join(APP, "parts.js")))
