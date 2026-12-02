"""An experiment: a stretch of a replay written out as shapes and frames, for drawing somewhere other than
a browser (render.py does it in Blender).

    python dump.py scan URL OUT            every frame's mark (boss fight? staged moment?) into OUT/marks.json
    python dump.py dump URL OUT A B        frames A..B into OUT/frames.jsonl, with the browser's own picture of
                                           each in OUT/ref/ to set beside what is drawn from them

The replay is run as the film program runs it (filmer/adventurefilm: a browser without a window, a clock
of its own). replay.js is given one more line as the page fetches it, so that the scene can be reached
from outside; nothing in the repository or on the server is changed.
"""
import asyncio
import base64
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

import websockets

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from adventurefilm import core  # noqa: E402

FPS = 30
W, H = 1920, 1080
ANCHOR = "const camera = new THREE.PerspectiveCamera(48, 1, 0.1, 2400);"
HOOK = " if (window.__film) window.__film.stage = { THREE, scene, camera, renderer, peek: () => ({ cam, cine, view, g, halt }) };"


class Tab:
    """A page of the browser, spoken to over its debugging socket; what it says unasked goes to `on`."""

    def __init__(self, ws):
        self.ws, self.n, self.waiting, self.on = ws, 0, {}, {}
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        async for raw in self.ws:
            got = json.loads(raw)
            if "id" in got:
                fut = self.waiting.pop(got["id"], None)
                if fut and not fut.done():
                    fut.set_result(got)
            elif got.get("method") in self.on:
                asyncio.create_task(self.on[got["method"]](got["params"]))

    async def call(self, method, **params):
        self.n += 1
        fut = asyncio.get_running_loop().create_future()
        self.waiting[self.n] = fut
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        got = await fut
        if "error" in got:
            raise RuntimeError(f"{method}: {got['error'].get('message')}")
        return got["result"]

    async def js(self, code):
        got = await self.call("Runtime.evaluate", expression=code, returnByValue=True)
        if "exceptionDetails" in got:
            raise RuntimeError("page: " + json.dumps(got["exceptionDetails"])[:600])
        return got["result"].get("value")


FIG_ANCHOR = "  });\n  return G;\n}"
FIG_HOOK = """  });
  for (const [k, d] of Object.entries(globalThis.__parts || {})) { const b = new THREE.BufferGeometry();
    b.setAttribute("position", new THREE.Float32BufferAttribute(d.p, 3)); b.setAttribute("normal", new THREE.Float32BufferAttribute(d.n, 3)); G[k] = b; }
  return G;
}"""


async def run(mode, url, out, a=0, b=0, parts=None, wanted=()):
    os.makedirs(os.path.join(out, "ref"), exist_ok=True)
    work = tempfile.mkdtemp(prefix="filmlab-")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    chrome = subprocess.Popen(
        [core.browser(), "--headless=new", "--use-angle=d3d11", "--enable-gpu", "--ignore-gpu-blocklist", "--disable-gpu-vsync", "--disable-frame-rate-limit",
         "--hide-scrollbars", "--mute-audio", "--no-first-run", "--force-device-scale-factor=1", f"--window-size={W},{H}", f"--remote-debugging-port={port}",
         f"--user-data-dir={os.path.join(work, 'profile')}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **core.QUIET)
    try:
        page = None
        for _ in range(150):
            try:
                page = next(p for p in json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2)) if p["type"] == "page")
                break
            except Exception:
                await asyncio.sleep(0.2)
        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=None) as ws:
            tab = Tab(ws)
            hooked = []

            async def paused(p):                                  # replay.js on its way to the page: one line more
                rid = p["requestId"]
                body = await tab.call("Fetch.getResponseBody", requestId=rid)
                text = (base64.b64decode(body["body"]) if body["base64Encoded"] else body["body"].encode("utf-8")).decode("utf-8")
                if ANCHOR in text:
                    text = text.replace(ANCHOR, ANCHOR + HOOK, 1)
                    hooked.append(1)
                text = text.replace("\r\n", "\n")
                if FIG_ANCHOR in text and "function geos()" in text:    # figures.js: parts made elsewhere may be handed to it
                    text = text.replace(FIG_ANCHOR, FIG_HOOK, 1)
                    hooked.append("parts")
                await tab.call("Fetch.fulfillRequest", requestId=rid, responseCode=200,
                               responseHeaders=[{"name": "Content-Type", "value": "text/javascript"}, {"name": "Cache-Control", "value": "no-store"}],
                               body=base64.b64encode(text.encode("utf-8")).decode("ascii"))

            tab.on["Fetch.requestPaused"] = paused
            await tab.call("Page.enable")
            await tab.call("Fetch.enable", patterns=[{"urlPattern": "*/assets/replay.js*", "requestStage": "Response"},
                                                        {"urlPattern": "*/assets/figures.js*", "requestStage": "Response"}])
            if parts:
                await tab.call("Page.addScriptToEvaluateOnNewDocument", source="window.__parts = " + open(parts, encoding="utf-8").read())
            await tab.call("Emulation.setDeviceMetricsOverride", width=W, height=H, deviceScaleFactor=1, mobile=False)
            for name in (core.resource("shim.js"), os.path.join(HERE, "stage.js")):
                await tab.call("Page.addScriptToEvaluateOnNewDocument", source=open(name, encoding="utf-8").read())
            await tab.call("Page.navigate", url=core.address(url))
            dt = 1000 / FPS

            async def step(more="null"):
                since = time.time()
                while True:
                    at = await tab.js("window.__film ? __film.peek() : null")
                    if at and (not at["busy"] or time.time() - since > 10):
                        break
                    await asyncio.sleep(0.03)
                return await tab.js(f"[__film.step({dt}), {more}]")

            since = time.time()
            while True:
                at, _ = await step()
                if at["open"]:
                    break
                if time.time() - since > 60:
                    raise RuntimeError("the replay did not open")
                await asyncio.sleep(0.02)
            if not hooked:
                raise RuntimeError("replay.js was not found to add the line to (has the line it follows changed?)")
            await tab.js(f"document.head.appendChild(Object.assign(document.createElement('style'), {{textContent: {json.dumps(core.HIDE % 26)}}}))")
            # the flat layer (bars, cards, the words being said) is photographed apart, with nothing behind it
            await tab.js("document.head.appendChild(Object.assign(document.createElement('style'), {textContent:"
                         " 'html,body{background:transparent!important} body>*:not(.rp){visibility:hidden!important} .rp{visibility:visible!important;background:transparent!important}'}))")
            await tab.call("Emulation.setDefaultBackgroundColorOverride", color={"r": 0, "g": 0, "b": 0, "a": 0})
            os.makedirs(os.path.join(out, "hud"), exist_ok=True)
            t0, frame = time.time(), 0
            if mode == "scan":
                marks = []
                while True:
                    at, mark = await step("__film.mark()")
                    frame += 1
                    marks.append(mark)
                    if frame % 600 == 0:
                        print(f"frame {frame}  part {at.get('part'):.3f}  {time.time() - t0:.0f}s", flush=True)
                    if mark["ended"]:
                        break
                json.dump(marks, open(os.path.join(out, "marks.json"), "w", encoding="utf-8"), ensure_ascii=False)
                print(f"{frame} frames in {time.time() - t0:.0f}s")
                return
            if mode == "shots":                                     # the browser's own picture of a few frames, no more
                if parts and "parts" not in hooked:
                    raise RuntimeError("figures.js was not found to hand the parts to")
                for want in sorted(wanted):
                    while frame <= want:
                        await step()
                        frame += 1
                    shot = await tab.call("Page.captureScreenshot", format="png")
                    open(os.path.join(out, f"{want:06d}.png"), "wb").write(base64.b64decode(shot["data"]))
                    print(f"frame {want}  {time.time() - t0:.0f}s", flush=True)
                return
            while frame < a:                                        # up to where the stretch starts
                await step()
                frame += 1
                if frame % 600 == 0:
                    print(f"frame {frame}  {time.time() - t0:.0f}s", flush=True)
            size, v0 = 0, None
            with open(os.path.join(out, "frames.jsonl"), "w", encoding="utf-8") as fh:
                while frame <= b:
                    at, d = await step("__film.dump()")
                    v0 = at["v"] if v0 is None else v0
                    d["frame"] = frame
                    line = json.dumps(d, ensure_ascii=False, separators=(",", ":"))
                    size += len(line)
                    fh.write(line + "\n")
                    shot = await tab.call("Page.captureScreenshot", format="jpeg", quality=92)
                    open(os.path.join(out, "ref", f"{frame:06d}.jpg"), "wb").write(base64.b64decode(shot["data"]))
                    await tab.js("document.querySelector('.rp canvas').style.visibility = 'hidden'")
                    shot = await tab.call("Page.captureScreenshot", format="png")
                    open(os.path.join(out, "hud", f"{frame:06d}.png"), "wb").write(base64.b64decode(shot["data"]))
                    await tab.js("document.querySelector('.rp canvas').style.visibility = ''")
                    frame += 1
                    if frame % 150 == 0:
                        print(f"frame {frame}  {time.time() - t0:.0f}s", flush=True)
            json.dump({"v0": v0, "frames": b - a + 1, "sounds": await tab.js("__film.sounds()")}, open(os.path.join(out, "sounds.json"), "w", encoding="utf-8"))
            print(f"frames {a}..{b} written, {size / 1e6:.1f} MB, {time.time() - t0:.0f}s")
    finally:
        chrome.terminate()


if __name__ == "__main__":
    mode, url, out = sys.argv[1:4]
    a, b = (int(sys.argv[4]), int(sys.argv[5])) if mode == "dump" else (0, 0)
    if mode == "shots":                                             # python dump.py shots URL OUT 5400,7300 [PARTS.json]
        asyncio.run(run(mode, url, out, wanted=[int(x) for x in sys.argv[4].split(",")], parts=sys.argv[5] if len(sys.argv) > 5 else None))
    else:
        asyncio.run(run(mode, url, out, a, b))
