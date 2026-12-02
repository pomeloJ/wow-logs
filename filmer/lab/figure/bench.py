"""An experiment: the replay's people stood in a row and photographed, as they are and wearing the parts made
in Blender (parts.py). The replay's own figures.js is used, with one line more so that parts can be handed to it.

    python bench.py PARTS.json OUTDIR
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

APP = os.path.join(HERE, "..", "..", "..", "server", "app")
ANCHOR = "  });\n  return G;\n}"
HOOK = """  });
  for (const [k, d] of Object.entries(globalThis.__parts || {})) { const b = new THREE.BufferGeometry();
    b.setAttribute("position", new THREE.Float32BufferAttribute(d.p, 3)); b.setAttribute("normal", new THREE.Float32BufferAttribute(d.n, 3)); G[k] = b; }
  return G;
}"""
PAGE = """<!doctype html><meta charset="utf-8"><style>html,body{margin:0;background:#11151c}canvas{display:block}</style><canvas id="c"></canvas>
<script type="module">
import * as THREE from "./three.module.min.js";
const q = new URLSearchParams(location.search);
if (q.get("parts") === "1") globalThis.__parts = await (await fetch("./parts.json")).json();
const F = await import("./figures.js");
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
pick.forEach((cls, k) => {
  const col = new THREE.Color(CLS[cls]);
  const rig = F.humanoid({ ...F.heroLook(cls), armor: col.clone(), trim: col.clone().multiplyScalar(0.5), skin: SKIN[k % 4], hair: HAIR[k % 4], cape: view === "row" && k % 3 === 0 ? 0x802020 : null });
  rig.pose({ t: 1, ...(view === "row" ? POSE[k] : {}) });
  rig.root.position.x = (k - (pick.length - 1) / 2) * (view === "row" ? 1.5 : 1.25); rig.root.rotation.y = view === "row" ? 0.35 : 0.45 - k * 0.3;
  rig.root.traverse(o => { if (o.isMesh) o.receiveShadow = true; });
  scene.add(rig.root);
});
const camera = new THREE.PerspectiveCamera(view === "row" ? 30 : 26, W / H, 0.1, 200);
if (view === "row") { camera.position.set(0, 3.4, 15); camera.lookAt(0, 1.0, 0); }
else if (view === "far") { camera.fov = 48; camera.updateProjectionMatrix(); camera.position.set(0, 9, 13); camera.lookAt(0, 0.8, 0); }
else { camera.position.set(0.6, 1.9, 6.2); camera.lookAt(0, 1.12, 0); }
renderer.render(scene, camera); document.title = "done";
</script>"""


def main(parts, out):
    os.makedirs(out, exist_ok=True)
    web = tempfile.mkdtemp(prefix="figbench-")
    src = open(os.path.join(APP, "figures.js"), encoding="utf-8").read().replace("\r\n", "\n")
    if ANCHOR not in src:
        raise SystemExit("figures.js: the line the parts are handed in after was not found")
    open(os.path.join(web, "figures.js"), "w", encoding="utf-8", newline="\n").write(src.replace(ANCHOR, HOOK, 1))
    shutil.copy(os.path.join(APP, "scenery.js"), web)
    shutil.copy(os.path.join(APP, "vendor", "three.module.min.js"), web)
    shutil.copy(parts, os.path.join(web, "parts.json"))
    open(os.path.join(web, "index.html"), "w", encoding="utf-8").write(PAGE)
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=web)
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    for view in ("row", "near", "far"):
        for p in (0, 1):
            shot = os.path.join(out, f"{view}-{'new' if p else 'old'}.png")
            subprocess.run([core.browser(), "--headless=new", "--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist", "--hide-scrollbars", "--no-first-run",
                            "--force-device-scale-factor=1", "--window-size=1920,1080", f"--user-data-dir={os.path.join(web, 'profile')}", "--virtual-time-budget=8000",
                            f"--screenshot={shot}", f"http://127.0.0.1:{srv.server_port}/index.html?parts={p}&view={view}"],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
            print(shot, os.path.exists(shot))


if __name__ == "__main__":
    main(os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2]))
