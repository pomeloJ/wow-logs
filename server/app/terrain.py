"""What the ground is like, for routes: roads, water and mountains, from public data only.

Roads. The paths NPCs walk in the open-source server databases (cMaNGOS classic-db and
AzerothCore: patrols, couriers, escorts), long ones only, imported into the world database by
`world_importer npcpaths`. Guards and caravans keep to the roads, so these lines trace much of
the road network; they are not a map of it, and some roads have no NPC on them at all.

Water and mountains. Read off the game's own zone pictures (the map art, 1411-1461): water is
painted a dull grey-blue, mountains with dense dark strokes on brown. Both are found by colour
and by how busy the picture is, then thin lines (painted roads) are removed from the mountains.
Large mountains and lakes come out well; small cliffs are not on the pictures at all, cities and
farm icons can pass for mountains, and pale mountains (Wetlands) come out patchy.

No terrain heights or collision exist for this game version, so none of this proves a way
passable: it only makes a route prefer roads and avoid what the map shows as water or mountain.
"""
import json
import math
import os
import sqlite3
import struct
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

ART = range(1411, 1462)          # the zone pictures the colour rules were tuned on
SCALE = 2                        # masks are kept at half the picture's size (about 7 yards a pixel)


def masks(path: str) -> Optional[Tuple[int, int, bytes]]:
    """(width, height, one byte per pixel: 0 ground, 1 water, 2 mountain) for a zone picture."""
    try:
        from PIL import Image, ImageChops, ImageFilter
    except ImportError:
        return None
    with Image.open(path) as pic:
        img = pic.convert("RGB")
    r, g, b = img.split()
    h, s, v = img.convert("HSV").split()
    on = lambda im, test: im.point(lambda p: 255 if test(p) else 0)        # noqa: E731
    both = ImageChops.multiply
    # water: little colour, not dark, not much redder than green
    water = both(both(on(s, lambda p: p < 107), on(v, lambda p: p > 76)),
                 on(ImageChops.subtract(r, g), lambda p: p <= 30)).filter(ImageFilter.MedianFilter(7))
    # mountains: many strong edges close together, on brown ground
    busy = on(img.convert("L").filter(ImageFilter.FIND_EDGES), lambda p: p > 60).filter(ImageFilter.BoxBlur(6))
    brown = both(both(on(ImageChops.subtract(r, g), lambda p: p > 0), on(ImageChops.subtract(g, b), lambda p: p > 0)),
                 on(h, lambda p: p < 32))
    hills = both(both(on(busy, lambda p: p > 76), brown), ImageChops.invert(water))
    hills = hills.filter(ImageFilter.MaxFilter(7)).filter(ImageFilter.MinFilter(7))      # fill between strokes
    hills = hills.filter(ImageFilter.MinFilter(15)).filter(ImageFilter.MaxFilter(15))    # drop thin lines (roads)
    w, hh = img.width // SCALE, img.height // SCALE
    wet = water.resize((w, hh), Image.BILINEAR).point(lambda p: 1 if p > 127 else 0)
    high = hills.resize((w, hh), Image.BILINEAR).point(lambda p: 2 if p > 127 else 0)
    return w, hh, ImageChops.lighter(wet, high).tobytes()          # water wins where both (never: hills skip water)


class Terrain:
    """Road cells and water/mountain lookups for one server, cached."""

    def __init__(self, world, maps_dir: str, res: float):
        self.world, self.maps_dir, self.res = world, maps_dir, res
        self._roads: Dict[int, Tuple[float, Set[Tuple[int, int]]]] = {}
        self._masks: Dict[int, Tuple[float, Optional[Tuple[int, int, bytes]]]] = {}

    def roads(self, inst: int) -> Set[Tuple[int, int]]:
        """Cells (res yards) of one continent that an NPC path runs through."""
        hit = self._roads.get(inst)
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
        cells: Set[Tuple[int, int]] = set()
        rows: List[Any] = []
        if self.world.available():
            try:
                with self.world.conn() as c:
                    rows = c.execute("SELECT points FROM world_npc_paths WHERE continent=?", (inst,)).fetchall()
            except sqlite3.OperationalError:           # a world database without the table
                rows = []
        step = self.res / 2
        for r in rows:
            pts = json.loads(r["points"])
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                n = max(1, int(math.hypot(x1 - x0, y1 - y0) / step))
                for i in range(n + 1):
                    f = i / n
                    cells.add((int((x0 + (x1 - x0) * f) // self.res), int((y0 + (y1 - y0) * f) // self.res)))
        self._roads[inst] = (time.time(), cells)
        return cells

    def mask(self, mid: int) -> Optional[Tuple[int, int, bytes]]:
        """The picture's mask: from memory, else from its file beside the pictures (`.terrain/<id>.bin`,
        good while newer than the picture), else worked out (about a second) and saved there."""
        path = os.path.join(self.maps_dir, f"{mid}.jpg")
        try:
            mtime = os.path.getmtime(path)
        except OSError:
            return None
        hit = self._masks.get(mid)
        if hit and hit[0] == mtime:
            return hit[1]
        saved = os.path.join(self.maps_dir, ".terrain", f"{mid}.bin")
        m = None
        try:
            if os.path.getmtime(saved) >= mtime:
                with open(saved, "rb") as f:
                    raw = f.read()
                w, h = struct.unpack("<II", raw[:8])
                if len(raw) == 8 + w * h:
                    m = (w, h, raw[8:])
        except (OSError, struct.error):
            pass
        if m is None:
            try:
                m = masks(path)
            except Exception:                           # a broken picture: no terrain there
                m = None
            if m:
                try:
                    os.makedirs(os.path.dirname(saved), exist_ok=True)
                    tmp = f"{saved}.{threading.get_ident()}.tmp"
                    with open(tmp, "wb") as f:
                        f.write(struct.pack("<II", m[0], m[1]) + m[2])
                    os.replace(tmp, saved)
                except OSError:                         # a read-only folder: kept in memory only
                    pass
        self._masks[mid] = (mtime, m)
        return m

    def warm(self) -> None:
        """Work out every zone picture's mask ahead of the first route (run in the background)."""
        for mid in ART:
            try:
                self.mask(mid)
            except Exception:
                pass

    def ground(self, zones: List[Dict[str, Any]]) -> Callable[[float, float], int]:
        """A lookup world (x, y) -> 0 ground or unknown, 1 water, 2 mountain, over the given zones
        (map rectangles with pictures); where zones overlap the smallest one decides."""
        found = []
        for m in zones:
            if m["ui_map_id"] not in ART:
                continue
            k = self.mask(m["ui_map_id"])
            if k:
                found.append(((m["x_max"] - m["x_min"]) * (m["y_max"] - m["y_min"]), m, k))
        found.sort(key=lambda f: f[0])

        def at(wx: float, wy: float) -> int:
            for _, m, (w, h, px) in found:
                if m["x_min"] <= wx < m["x_max"] and m["y_min"] <= wy < m["y_max"]:
                    i = int((m["y_max"] - wy) / (m["y_max"] - m["y_min"]) * w)
                    j = int((m["x_max"] - wx) / (m["x_max"] - m["x_min"]) * h)
                    return px[min(h - 1, j) * w + min(w - 1, i)]
            return 0
        return at
