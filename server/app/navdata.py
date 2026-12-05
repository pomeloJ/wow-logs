"""Walking maps, when this server has them: where a player can walk, where it is water and where
nothing gets through, cell by cell, for routes (navigate.py) and the owner's 圖資 panel (/admin).

The maps are not part of this repository. They are another addon's data (Shortest Path Forever,
GPL-3.0-or-later, baked from the game client), copied from the owner's installed copy to the
server's data folder by `scripts/upload-nav.sh`, and read by a decoder that is kept beside this
server but not committed (server/private/navgrid.py). With either missing, everything here says
"not installed" and routes are guessed as before.

The decoder is asked for `load(folder) -> {continent id: map}`, a map having `kind(x, y)` (0 blocked,
1 ground, 2 water, None outside), `cell` (yards), `bounds()` and `info()`.
"""
import importlib.util
import io
import json
import math
import os
import re
import threading
import time
import urllib.request
from typing import Any, Callable, Dict, Optional

HERE = os.path.dirname(os.path.abspath(__file__))
DECODER = os.path.join(HERE, "..", "private", "navgrid.py")
RELEASES = "https://api.github.com/repos/cjber/shortest-path-forever/releases/latest"
UPSTREAM = "https://github.com/cjber/shortest-path-forever"
BLOCKED, GROUND, WATER = 0, 1, 2


def _version_key(v: Optional[str]):
    return tuple(int(n) for n in re.findall(r"\d+", v or ""))


class NavData:
    def __init__(self, folder: str, decoder: str = DECODER,
                 fetch_latest: Optional[Callable[[], Optional[Dict[str, Any]]]] = None):
        self.folder = folder
        self.decoder = decoder
        self._maps: Optional[Dict[int, Any]] = None
        self._error: Optional[str] = None
        self._loaded_at = 0.0
        self._stamp = None
        self._lock = threading.Lock()
        self._fetch_latest = fetch_latest or self._github_latest
        self._latest = (0.0, None)

    # ---------------------------------------------------------------- loading
    def _nav_dir(self) -> str:
        return os.path.join(self.folder, "Nav")

    def _files_stamp(self):
        try:
            return max(os.path.getmtime(f.path) for f in os.scandir(self._nav_dir()) if f.name.endswith(".lua"))
        except (OSError, ValueError):
            return None

    def maps(self) -> Dict[int, Any]:
        """The maps, loaded once and again after the files change (a new upload)."""
        stamp = self._files_stamp()
        with self._lock:
            if self._maps is not None and stamp == self._stamp:
                return self._maps
            self._maps, self._error, self._stamp = {}, None, stamp
            if stamp is None:
                self._error = "no walking maps uploaded (scripts/upload-nav.sh)"
            elif not os.path.isfile(self.decoder):
                self._error = "the decoder (server/private/navgrid.py) is not on this server"
            else:
                try:
                    spec = importlib.util.spec_from_file_location("navgrid_private", self.decoder)
                    mod = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(mod)
                    self._maps = mod.load(self._nav_dir())
                    self._loaded_at = time.time()
                except Exception as e:              # a broken upload or decoder: routes go on without it
                    self._maps, self._error = {}, f"{type(e).__name__}: {e}"
            return self._maps

    def get(self, continent: Optional[int]):
        return self.maps().get(continent) if continent is not None else None

    def available(self) -> bool:
        return bool(self.maps())

    # ---------------------------------------------------------------- the panel
    def source(self) -> Dict[str, Any]:
        try:
            with open(os.path.join(self.folder, "source.json"), encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _github_latest() -> Optional[Dict[str, Any]]:
        req = urllib.request.Request(RELEASES, headers={"Accept": "application/vnd.github+json",
                                                        "User-Agent": "adventure-hub"})
        with urllib.request.urlopen(req, timeout=6) as r:
            d = json.load(r)
        return {"version": (d.get("tag_name") or "").lstrip("v"), "published_at": d.get("published_at"),
                "url": d.get("html_url") or UPSTREAM}

    def latest(self, refresh: bool = False) -> Dict[str, Any]:
        """The newest release of the addon the maps come from, asked of GitHub at most every 6 hours."""
        at, got = self._latest
        if refresh or got is None or time.time() - at > 6 * 3600:
            try:
                got = {"checked_at": time.time(), **(self._fetch_latest() or {})}
            except Exception as e:
                got = {"checked_at": time.time(), "error": f"{type(e).__name__}: {e}"}
            self._latest = (time.time(), got)
        return got

    def status(self, refresh: bool = False) -> Dict[str, Any]:
        maps = self.maps()
        src = self.source()
        latest = self.latest(refresh)
        have, newest = src.get("addon_version"), latest.get("version")
        return {
            "installed": bool(maps), "problem": self._error, "folder": self.folder,
            "decoder": os.path.isfile(self.decoder), "source": src,
            "files_changed_at": self._stamp, "loaded_at": self._loaded_at or None,
            "maps": [m.info() for _, m in sorted(maps.items())],
            "upstream": {**latest, "home": UPSTREAM,
                         "newer": bool(have and newest and _version_key(newest) > _version_key(have))},
        }

    # ---------------------------------------------------------------- pictures
    COLOURS = {BLOCKED: (196, 64, 52), GROUND: (92, 142, 70), WATER: (58, 112, 190)}

    def continent_png(self, continent: int, width: int = 900) -> Optional[bytes]:
        """A whole continent as the walking map sees it: green ground, blue water, red blocked, dark
        where nothing was baked. North up."""
        m = self.get(continent)
        if m is None:
            return None
        from PIL import Image
        x0, x1, y0, y1 = m.bounds()
        w = width
        h = max(1, round(w * (x1 - x0) / (y1 - y0)))
        img = Image.new("RGB", (w, h), (24, 26, 30))
        px = img.load()
        for j in range(h):
            wx = x1 - (j + 0.5) / h * (x1 - x0)
            for i in range(w):
                c = self.COLOURS.get(m.kind(wx, y1 - (i + 0.5) / w * (y1 - y0)))
                if c:
                    px[i, j] = c
        buf = io.BytesIO()
        img.save(buf, "PNG", optimize=True)
        return buf.getvalue()

    def overlay_jpeg(self, rect: Dict[str, Any], picture: str) -> Optional[bytes]:
        """A zone's own picture with what is blocked (red) and water (blue) laid over it."""
        m = self.get(rect.get("instance_id"))
        if m is None or not os.path.isfile(picture):
            return None
        from PIL import Image
        with Image.open(picture) as pic:
            base = pic.convert("RGBA")
        W, H = base.size
        layer = Image.new("RGBA", (W, H))
        px = layer.load()
        tint = {BLOCKED: (255, 40, 30, 120), WATER: (30, 120, 255, 110), None: (0, 0, 0, 90)}
        step = 2
        xr, yr = rect["x_max"] - rect["x_min"], rect["y_max"] - rect["y_min"]
        for j in range(0, H, step):
            wx = rect["x_max"] - (j + step / 2) / H * xr
            for i in range(0, W, step):
                c = tint.get(m.kind(wx, rect["y_max"] - (i + step / 2) / W * yr))
                if c:
                    for dj in range(step):
                        for di in range(step):
                            if i + di < W and j + dj < H:
                                px[i + di, j + dj] = c
        buf = io.BytesIO()
        Image.alpha_composite(base, layer).convert("RGB").save(buf, "JPEG", quality=84)
        return buf.getvalue()


def snap(m, wx: float, wy: float, reach: int = 6):
    """The nearest walkable spot to a point, within `reach` cells (a quest giver inside a building's
    wall, a click on a cliff): (x, y, moved yards), or None when nothing is near."""
    if m.kind(wx, wy) in (GROUND, WATER):
        return wx, wy, 0.0
    best = None
    for r in range(1, reach + 1):
        for di in range(-r, r + 1):
            for dj in range(-r, r + 1):
                if max(abs(di), abs(dj)) != r:
                    continue
                x, y = wx + di * m.cell, wy + dj * m.cell
                if m.kind(x, y) in (GROUND, WATER):
                    d = math.hypot(di, dj) * m.cell
                    if best is None or d < best[2]:
                        best = (x, y, d)
        if best:
            return best
    return None
