"""A replay made into a film on this computer.

A browser without a window (Chrome or Edge, whichever the computer has) opens the party's page with a
clock of its own (shim.js): time on the page only moves when it is told to, so the replay is stepped one
frame at a time and photographed after each, however long a frame takes to draw. The page plays no sound
while that goes on; what it would have played, when and how loud, is written down, mixed afterwards and
joined to the pictures by ffmpeg. Nothing is sent anywhere: the film is a file on this computer.
"""
import asyncio
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional

import numpy as np
import websockets

HERE = os.path.dirname(os.path.abspath(__file__))
RATE = 44100                       # of the sound, a second
FPS = 30
TAIL = 6                           # seconds of the closing card kept
CARD, FADE = 4.5, 0.9              # seconds of the opening card, the last of them fading into the replay
SIZES = {"1080p": (1920, 1080, "25"), "720p": (1280, 720, "24")}        # width, height, how hard the pictures are pressed (x264's crf)
SHOT = {"format": "jpeg", "quality": 92, "optimizeForSpeed": True}
# what a film has no use for: the buttons, the bar at the bottom, the offers to skip or wait
HIDE = """.rp-menu,.rp-x,.rp-bar,.rp-skipbox,.rp-wait,.rp-end .acts,.rp-sum .acts{display:none!important}
.rp-nar{bottom:56px!important;font-size:%dpx!important;max-width:min(1300px,calc(100%% - 80px))!important}"""
QUIET = {"creationflags": 0x08000000} if sys.platform == "win32" else {}       # no console window flashing up


class Stopped(Exception):
    """The film was called off."""


class Failed(Exception):
    """The film could not be made; the words are for whoever asked for it."""


def resource(name: str) -> str:
    """A file that comes with the program (inside the one-file build, or beside this module)."""
    for base in (getattr(sys, "_MEIPASS", None), HERE):
        if base and os.path.exists(os.path.join(base, name)):
            return os.path.join(base, name)
        if base and os.path.exists(os.path.join(base, "adventurefilm", name)):
            return os.path.join(base, "adventurefilm", name)
    return os.path.join(HERE, name)


def ffmpeg() -> str:
    """The ffmpeg that comes with the program, else the computer's own."""
    name = "ffmpeg.exe" if sys.platform == "win32" else "ffmpeg"
    for path in (resource(name), os.path.join(os.path.dirname(sys.executable), name)):
        if os.path.exists(path):
            return path
    found = shutil.which("ffmpeg")
    if not found:
        raise Failed("找不到 ffmpeg：請把 ffmpeg.exe 放在這個程式旁邊。")
    return found


def browser() -> str:
    """Chrome, else Edge (every Windows has it)."""
    roots = [os.environ.get(k) for k in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA")]
    for tail in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"):
        for root in roots:
            if root and os.path.exists(os.path.join(root, tail)):
                return os.path.join(root, tail)
    for name in ("google-chrome", "chromium", "chromium-browser", "microsoft-edge"):
        if shutil.which(name):
            return shutil.which(name)
    raise Failed("找不到 Chrome 或 Edge 瀏覽器。")


def address(text: str) -> str:
    """The page to film from what was pasted: a party's page, opened at its replay."""
    url = text.strip()
    if not url.lower().startswith(("http://", "https://")):
        raise Failed("請貼上冒險頁的網址（http 或 https 開頭）。")
    return url.split("#")[0] + "#replay"


def name_of(url: str) -> str:
    """A file name for the film of a page: the last part of its address."""
    last = url.split("#")[0].split("?")[0].rstrip("/").split("/")[-1]
    return "".join(c for c in last if c.isalnum() or c in "-_") or "replay"


def make(url: str, folder: str, size: str = "1080p", tell: Callable[[Dict[str, Any]], None] = lambda at: None,
         stop: Callable[[], bool] = lambda: False, seconds: Optional[float] = None) -> str:
    """Film the replay of the page at `url` into `folder` and return the file. `tell` hears how far it is
    ({"stage", "part" 0..1, "frames", "took", ...}); `stop` is asked between frames whether to give up;
    `seconds` films only that much from the start (for trying it out)."""
    return asyncio.run(_make(address(url), folder, size, tell, stop, seconds))


async def _make(url, folder, size, tell, stop, seconds) -> str:
    width, height, crf = SIZES[size]
    exe, ff = browser(), ffmpeg()
    os.makedirs(folder, exist_ok=True)
    work = tempfile.mkdtemp(prefix="adventurefilm-")
    out = os.path.join(folder, f"{name_of(url)}-{time.strftime('%Y%m%d-%H%M')}.mp4")
    silent, wav = os.path.join(work, "pictures.mp4"), os.path.join(work, "sound.wav")
    with socket.socket() as s:                                  # a port nobody is on
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    soft = sys.platform != "win32"                              # no graphics card to count on elsewhere (a server)
    chrome = subprocess.Popen(
        [exe, "--headless=new", *(["--no-sandbox", "--use-angle=swiftshader", "--enable-unsafe-swiftshader"] if soft else ["--use-angle=d3d11", "--enable-gpu"]),
         "--ignore-gpu-blocklist", "--disable-gpu-vsync", "--disable-frame-rate-limit", "--hide-scrollbars", "--mute-audio", "--no-first-run",
         "--force-device-scale-factor=1", f"--window-size={width},{height}", f"--remote-debugging-port={port}",
         f"--user-data-dir={os.path.join(work, 'profile')}", "about:blank"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **QUIET)
    enc, ok = None, False
    try:
        tell({"stage": "open", "part": 0})
        page = None
        for _ in range(150):
            try:
                pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list", timeout=2))
                page = next(p for p in pages if p["type"] == "page")
                break
            except Exception:
                await asyncio.sleep(0.2)
        if page is None:
            raise Failed("瀏覽器開不起來。")
        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=None) as ws:
            n = 0

            async def call(method, **params):
                nonlocal n
                n += 1
                await ws.send(json.dumps({"id": n, "method": method, "params": params}))
                while True:
                    got = json.loads(await ws.recv())
                    if got.get("id") == n:
                        if "error" in got:
                            raise Failed(f"{method}: {got['error'].get('message')}")
                        return got["result"]

            async def js(code):
                got = await call("Runtime.evaluate", expression=code, returnByValue=True)
                if "exceptionDetails" in got:
                    raise Failed("頁面出錯：" + str(got["exceptionDetails"].get("text"))[:200])
                return got["result"].get("value")

            await call("Page.enable")
            await call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=1, mobile=False)
            await call("Page.addScriptToEvaluateOnNewDocument", source=open(resource("shim.js"), encoding="utf-8").read())
            await call("Page.navigate", url=url)
            dt = 1000 / FPS

            async def step():
                """One frame further, once nothing is being fetched (ten seconds at most are waited for that)."""
                since = time.time()
                while True:
                    if stop():
                        raise Stopped()
                    at = await js("window.__film ? __film.peek() : null")
                    if at and (not at["busy"] or time.time() - since > 10):
                        break
                    await asyncio.sleep(0.03)
                return await js(f"__film.step({dt})")

            since = time.time()
            while True:                                           # the page, before the replay is up
                at = await step()
                if at["open"]:
                    break
                if time.time() - since > 60:
                    raise Failed("這個網址沒有打開回放：請確認是冒險頁的網址，而且那一場有回放。")
                await asyncio.sleep(0.02)
            await js(f"document.head.appendChild(Object.assign(document.createElement('style'), {{textContent: {json.dumps(HIDE % (26 * height // 1080))}}}))")
            drawn = await js("(() => { const c = document.createElement('canvas').getContext('webgl'); const e = c && c.getExtension('WEBGL_debug_renderer_info');"
                             " return e ? c.getParameter(e.UNMASKED_RENDERER_WEBGL) : ''; })()") or ""
            v0 = at["v"]
            enc = subprocess.Popen([ff, "-y", "-loglevel", "error", "-f", "image2pipe", "-framerate", str(FPS), "-i", "-", "-c:v", "libx264",
                                    "-preset", "medium", "-crf", crf, "-pix_fmt", "yuv420p", silent], stdin=subprocess.PIPE, **QUIET)
            frames, ended, t0 = 0, 0, time.time()
            most = round(seconds * FPS) if seconds else None
            # the opening card: the replay stands still under it until it starts to fade
            lead = round((CARD - FADE) * FPS) if await js("__film.card()") else 0
            for k in range(lead):
                if stop():
                    raise Stopped()
                await js(f"__film.cardAt({k / FPS}, {CARD}, {FADE})")
                enc.stdin.write(base64.b64decode((await call("Page.captureScreenshot", **SHOT))["data"]))
            while most is None or frames < most:
                at = await step()
                if lead and frames <= FADE * FPS:
                    await js(f"__film.cardAt({(lead + frames) / FPS}, {CARD}, {FADE})")
                shot = await call("Page.captureScreenshot", **SHOT)
                enc.stdin.write(base64.b64decode(shot["data"]))
                frames += 1
                if at["ended"] and at["v"] - v0 > 3000:
                    ended = ended or frames
                    if frames - ended >= TAIL * FPS:
                        break
                if frames % 15 == 0:
                    part = frames / most if most else (1 if ended else min(0.999, at.get("part") or 0))
                    tell({"stage": "film", "part": part, "frames": frames, "took": time.time() - t0, "soft": "SwiftShader" in drawn})
            enc.stdin.close()
            if enc.wait():
                raise Failed("影片壓不起來（ffmpeg 出錯）。")
            enc = None
            sounds = await js("__film.sounds()")
            ok = True
    finally:
        chrome.terminate()
        if enc is not None:
            try:
                enc.stdin.close()
            except Exception:
                pass
            enc.kill()
        if not ok:
            shutil.rmtree(work, ignore_errors=True)
    try:
        tell({"stage": "sound", "part": 1, "frames": frames})
        mix(ff, opened(sounds, v0, lead / FPS), v0 - lead / FPS * 1000, (lead + frames) / FPS, wav)
        if subprocess.run([ff, "-y", "-loglevel", "error", "-i", silent, "-i", wav, "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                           "-movflags", "+faststart", "-shortest", out], **QUIET).returncode:
            raise Failed("聲音和畫面接不起來（ffmpeg 出錯）。")
    finally:
        shutil.rmtree(work, ignore_errors=True)
    tell({"stage": "done", "part": 1, "frames": lead + frames, "took": time.time() - t0, "file": out, "size": os.path.getsize(out)})
    return out


def opened(sounds: List[Dict[str, Any]], v0: float, lead: float) -> List[Dict[str, Any]]:
    """The sounds with the music the replay starts with brought forward under the opening card (`lead`
    seconds before `v0`), coming up from nothing: a card in silence is not much of an opening."""
    first = next((s for s in sounds if s.get("loop") and s["segs"] and s["segs"][0]["at"] - v0 < 3000), None)
    if not lead or first is None:
        return sounds
    vol, seg = first["vol"], dict(first["segs"][0])
    k = next((i for i in range(1, len(vol) - 1) if vol[i][0] >= seg["at"] and vol[i + 1][1] <= vol[i][1]), len(vol) - 1)     # where it has come up
    start = v0 - lead * 1000
    seg["at"] = start
    new = dict(first, segs=[seg, *first["segs"][1:]], vol=[[start, 0], [start + 1800, vol[k][1]], *vol[k:]])
    return [new if s is first else s for s in sounds]


def decode(ff: str, url: str, rate: float, kept: Dict[Any, Any]) -> np.ndarray:
    """A sound as samples (two channels), said `rate` times as fast without its pitch changing."""
    if (url, rate) not in kept:
        cmd = [ff, "-loglevel", "error", "-i", url] + (["-af", f"atempo={rate:.4f}"] if abs(rate - 1) > 0.001 else []) + \
              ["-f", "f32le", "-ac", "2", "-ar", str(RATE), "-"]
        raw = subprocess.run(cmd, stdout=subprocess.PIPE, **QUIET).stdout
        kept[(url, rate)] = np.frombuffer(raw[:len(raw) // 8 * 8], dtype=np.float32).reshape(-1, 2)
    return kept[(url, rate)]


def mix(ff: str, sounds: List[Dict[str, Any]], v0: float, length: float, out: str) -> None:
    """The sounds the page wrote down (shim.js: for each, the stretches it played and its loudness over
    time, on the page's clock in ms) laid on one track `length` seconds long, starting at `v0`."""
    n = int(length * RATE)
    track = np.zeros((n, 2), dtype=np.float32)
    kept: Dict[Any, Any] = {}
    for s in sounds:
        vt = np.array([(t - v0) / 1000 for t, _ in s["vol"]])
        vv = np.array([x for _, x in s["vol"]], dtype=np.float32)
        for seg in s["segs"]:
            a, b = (seg["at"] - v0) / 1000, (seg["to"] - v0) / 1000
            i0, i1 = max(0, int(a * RATE)), min(n, int(b * RATE))
            src = decode(ff, s["url"], round(seg["rate"], 4), kept) if i1 > i0 else ()
            if not len(src):
                continue
            first = int(seg["from"] / seg["rate"] * RATE) + (i0 - int(a * RATE))
            for j0 in range(i0, i1, 1 << 20):                   # a piece at a time, to keep what is held small
                j1 = min(i1, j0 + (1 << 20))
                idx = first + np.arange(j0 - i0, j1 - i0)
                if s.get("loop"):
                    idx %= len(src)
                else:
                    idx = idx[idx < len(src)]
                if not len(idx):
                    break
                when = (j0 + np.arange(len(idx))) / RATE
                track[j0:j0 + len(idx)] += src[idx] * np.interp(when, vt, vv).astype(np.float32)[:, None]
        if not s.get("loop"):
            for key in [k for k in kept if k[0] == s["url"] and len(kept[k]) > 3 * RATE]:      # a line is not wanted again
                del kept[key]
    peak = float(np.abs(track).max()) if n else 0
    if peak > 1:
        track /= peak
    pcm = (track * 32767).astype("<i2").tobytes()
    if subprocess.run([ff, "-y", "-loglevel", "error", "-f", "s16le", "-ac", "2", "-ar", str(RATE), "-i", "-", out], input=pcm, **QUIET).returncode:
        raise Failed("聲音混不起來（ffmpeg 出錯）。")
