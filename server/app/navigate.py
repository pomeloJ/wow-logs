"""Maps and routes for an assistant: where a map lies in the world, what its picture covers,
and a suggested way from a character to a place (an NPC, an object, a quest, a point).

Geometry. Every map's rectangle in its continent, in yards, comes from the game client's own
tables (world_uimaps in the world database, see world_importer/uimaps.py); a map missing there
is taken from the addon's MAP_RECT events, which ask the client the same thing. World X grows
to the north and Y to the west. Positions everywhere else in the API are a UiMapID with x, y
in percent of that map's picture (0,0 top-left), which is what the game itself shows.

Routes. Without a walking map (below) there is no terrain, collision or navigation mesh, so a route
cannot be proved walkable. It is computed on a grid over the continent. Cheap: cells where
characters have actually walked (their position samples, flights left out) and cells an NPC
path runs through (the roads guards and couriers keep to, see terrain.py). Dear: everything
else, dearer still what the zone picture paints as water (a swim), and dearest what it paints
as mountains. The way follows roads where it can and cuts across where nothing is known.
Each leg says which ground it is on (`ground`, and `walked` for trail or road);
`verified_passable` is false, and the answer says so in words, so an assistant never
presents a guessed line as a sure way.

Walking maps. Where the server has one (navdata.py: another addon's map baked from the game client,
kept on the server only), the search runs on its ~8 yard cells instead: blocked cells are never
entered, water and ground are what the map says, trails and roads are still preferred, and a way
the map vouches for end to end is `verified_passable`. Without a way through on it, the route falls
back to the guess above and says so.
"""
import heapq
import copy
import io
import json
import math
import os
import sqlite3
import threading
import time
from collections import OrderedDict
from datetime import datetime
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from fastapi import Depends, HTTPException, Query
from fastapi.responses import Response

from . import navdata
from .terrain import Terrain

RES = 15.0                  # yards: the size of a cell of walked ground
MAX_CELLS = 160_000         # a larger search area is searched on coarser cells
WALK, MOUNT60, MOUNT100 = 7.0, 11.2, 14.0       # yards per second
COST_WALKED, COST_NEAR, COST_UNKNOWN = 1.0, 1.6, 3.0
COST_WATER, COST_MOUNTAIN = 8.0, 40.0           # a swim; a mountain only when nothing else gets there
# With a walking map (navdata.py) the ground is known: off a trail or road a yard counts 1.5 (a road is
# taken when it adds less than half again), water 3, and blocked cells are not entered at all.
NAV_OPEN, NAV_WATER = 1.5, 3.0
# How much a yard off the known paths counts, by the route's preference: (on the walking map, next to a known
# path without one, far from any without one). roads (the default) takes a detour of two or three times the
# straight line to stay on trails and roads, balanced up to about half again, shortest the shortest passable way.
PREFER = {"roads": (3.0, 2.0, 4.0), "balanced": (NAV_OPEN, COST_NEAR, COST_UNKNOWN), "shortest": (1.0, 1.0, 1.1)}
PREFER_WORDS = {"roads": "只走大路：盡量走玩家走過的路與 NPC 的路，繞遠也照走", "balanced": "平衡：近路省得多才離開大路",
                "shortest": "最短可行：走得過去就走最短的路，可能穿過山坡與野地"}
NAV_MAX_CELLS = 900_000     # on the map's own ~8 yard cells; a longer way samples coarser cells
ROUTE_CACHE_SECONDS = 60    # /world/route and its /image share one search for this long
TYPES = {0: "cosmic", 1: "world", 2: "continent", 3: "zone", 4: "dungeon", 5: "micro", 6: "battleground"}
GROUND = {"trail": "玩家走過", "road": "NPC 巡邏的路", "open": "野地（沒人走過）", "water": "水域（要游泳）",
          "mountain": "地圖上畫的山區"}
NOTE_NAV = ("走路地圖驗證過的路線：可走、水域與擋住的格子來自從遊戲用戶端烘出的走路地圖（約 8 碼一格），"
            "路線不會穿過山壁與建築；仍優先走玩家走過的路與 NPC 的路。這份地圖還沒區分單向的斷崖、洞穴與上下樓層，"
            "那些地方以遊戲內為準。")
NOTE = ("推測路線：沒有這個遊戲版本的地形與導航資料。路線優先走玩家走過的路與 NPC 巡邏的大路（walked），"
        "並避開區域地圖上畫的水域與山區；但地圖上看不出小懸崖與斷層，野地路段是直線推測，"
        "可能被山壁、水域或建築擋住，不保證能到達。")


def _ts(s: str) -> float:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()


class Geometry:
    """Map rectangles and the walked-ground grid, cached for a few minutes."""

    def __init__(self, world, db):
        self.world, self.db = world, db
        self._maps: Tuple[float, Dict[int, Dict[str, Any]]] = (0.0, {})
        self._walked: Dict[int, Tuple[float, Set[Tuple[int, int]]]] = {}

    def maps(self) -> Dict[int, Dict[str, Any]]:
        if time.time() - self._maps[0] < 300:
            return self._maps[1]
        out: Dict[int, Dict[str, Any]] = {}
        if self.world.available():
            try:
                with self.world.conn() as c:
                    for r in c.execute("SELECT * FROM world_uimaps"):
                        out[r["ui_map_id"]] = {**dict(r), "geometry_source": "client tables (" + (r["source"] or "") + ")"}
            except sqlite3.OperationalError:            # an older world database without the table
                pass
        with self.db() as conn:
            for r in conn.execute("SELECT payload_json FROM events WHERE event_type='MAP_RECT' ORDER BY timestamp"):
                p = json.loads(r["payload_json"])
                mid = p.get("map_id")
                if not isinstance(mid, int) or (mid in out and out[mid].get("x_min") is not None):
                    continue
                try:
                    x_max, y_max, x_min, y_min = (float(p[k]) for k in ("world_x0", "world_y0", "world_x1", "world_y1"))
                except (KeyError, TypeError, ValueError):
                    continue
                if x_max <= x_min or y_max <= y_min:
                    continue
                out[mid] = {**out.get(mid, {}), "ui_map_id": mid, "name": out.get(mid, {}).get("name") or p.get("map_name"),
                            "parent_ui_map_id": p.get("parent_map_id"), "type": p.get("map_type"),
                            "instance_id": p.get("continent_id"), "x_min": x_min, "x_max": x_max,
                            "y_min": y_min, "y_max": y_max, "geometry_source": "addon (C_Map.GetWorldPosFromMapPos)"}
        self._maps = (time.time(), out)
        return out

    def rect(self, map_id: Optional[int]) -> Optional[Dict[str, Any]]:
        m = self.maps().get(map_id) if map_id is not None else None
        return m if m and m.get("x_min") is not None else None

    @staticmethod
    def to_world(m: Dict[str, Any], x: float, y: float) -> Tuple[float, float]:
        return m["x_max"] - y / 100 * (m["x_max"] - m["x_min"]), m["y_max"] - x / 100 * (m["y_max"] - m["y_min"])

    @staticmethod
    def to_map(m: Dict[str, Any], wx: float, wy: float) -> Tuple[float, float]:
        return (m["y_max"] - wy) / (m["y_max"] - m["y_min"]) * 100, (m["x_max"] - wx) / (m["x_max"] - m["x_min"]) * 100

    def where(self, inst: int, wx: float, wy: float, prefer: Iterable[int] = ()) -> Optional[Dict[str, Any]]:
        """The map a world point is on: one of `prefer` if it covers it, else the smallest zone."""
        best = None
        for mid in list(prefer) + [None]:
            for m in ([self.rect(mid)] if mid is not None else self.maps().values()):
                if not m or m.get("x_min") is None or m.get("instance_id") != inst or m.get("type") not in (3, 4, 5, 6):
                    continue
                if m["x_min"] <= wx <= m["x_max"] and m["y_min"] <= wy <= m["y_max"]:
                    if mid is not None:
                        return m
                    area = (m["x_max"] - m["x_min"]) * (m["y_max"] - m["y_min"])
                    if best is None or area < best[0]:
                        best = (area, m)
        return best[1] if best else None

    def walked(self, inst: int) -> Set[Tuple[int, int]]:
        """Cells (RES yards) of one continent where characters have walked: position samples
        joined to the next one when the step is slow enough to be on foot or mounted."""
        hit = self._walked.get(inst)
        if hit and time.time() - hit[0] < 600:
            return hit[1]
        cells: Set[Tuple[int, int]] = set()
        prev: Dict[str, Tuple[float, int, float, float]] = {}
        with self.db() as conn:
            rows = conn.execute("SELECT character_id, timestamp, payload_json FROM events WHERE event_type='LOCATION_SAMPLE' "
                                "ORDER BY character_id, timestamp").fetchall()
        for r in rows:
            p = json.loads(r["payload_json"])
            m = self.rect(p.get("map_id"))
            if not m or m.get("instance_id") != inst or not isinstance(p.get("x"), (int, float)) or not isinstance(p.get("y"), (int, float)):
                continue
            t = _ts(r["timestamp"])
            wx, wy = self.to_world(m, p["x"], p["y"])
            last = prev.get(r["character_id"])
            prev[r["character_id"]] = (t, inst, wx, wy)
            if not last:
                continue
            dt, d = t - last[0], math.hypot(wx - last[2], wy - last[3])
            if dt <= 0 or dt > 180 or d / dt > 16 or d > 400:       # a flight, a hearthstone, or a gap
                continue
            steps = max(1, int(d / (RES / 2)))
            for i in range(steps + 1):
                f = i / steps
                cells.add((int((last[2] + (wx - last[2]) * f) // RES), int((last[3] + (wy - last[3]) * f) // RES)))
        self._walked[inst] = (time.time(), cells)
        return cells


def _simplify(points: List[Tuple[float, float]], tol: float) -> List[Tuple[float, float]]:
    """Ramer-Douglas-Peucker."""
    if len(points) < 3:
        return points
    (ax, ay), (bx, by) = points[0], points[-1]
    length = math.hypot(bx - ax, by - ay) or 1e-9
    far, idx = 0.0, 0
    for i, (px, py) in enumerate(points[1:-1], 1):
        d = abs((bx - ax) * (ay - py) - (ax - px) * (by - ay)) / length
        if d > far:
            far, idx = d, i
    if far <= tol:
        return [points[0], points[-1]]
    return _simplify(points[:idx + 1], tol)[:-1] + _simplify(points[idx:], tol)


COMPASS = ["北", "東北", "東", "東南", "南", "西南", "西", "西北"]
HOW = {"trail": "沿玩家常走的路", "road": "沿大路", "open": "", "water": "游泳", "mountain": "翻過山區"}


def bearing(a: Tuple[float, float], b: Tuple[float, float]) -> str:
    """The compass word for going from world point a to b (X grows north, Y west)."""
    north, east = b[0] - a[0], a[1] - b[1]
    return COMPASS[round(math.degrees(math.atan2(east, north)) % 360 / 45) % 8]


def _keep_indices(pts: List[Tuple[float, float]], lo: int, hi: int, tol: float, out: Set[int]) -> None:
    """Douglas-Peucker on world points, adding the indices it keeps between lo and hi."""
    if hi <= lo + 1:
        return
    (ax, ay), (bx, by) = pts[lo], pts[hi]
    dx, dy = bx - ax, by - ay
    n = math.hypot(dx, dy) or 1e-9
    far, idx = -1.0, lo
    for i in range(lo + 1, hi):
        d = abs(dy * (pts[i][0] - ax) - dx * (pts[i][1] - ay)) / n
        if d > far:
            far, idx = d, i
    if far > tol:
        out.add(idx)
        _keep_indices(pts, lo, idx, tol, out)
        _keep_indices(pts, idx, hi, tol, out)


def cap_points(points: List[Dict[str, Any]], max_points: int) -> List[Dict[str, Any]]:
    """At most `max_points` of a route's points (more only when the points that must stay are more): the
    ends, every zone border and every change of ground stay; the rest are thinned, coarser the longer."""
    if len(points) <= max_points:
        return points
    must = {0, len(points) - 1}
    for i in range(1, len(points)):
        if points[i]["map_id"] != points[i - 1]["map_id"] or points[i].get("ground") != points[i - 1].get("ground"):
            must.update((i - 1, i))
    world = [p["_w"] for p in points]
    anchors = sorted(must)
    tol = 2.0
    while True:
        keep = set(must)
        for lo, hi in zip(anchors, anchors[1:]):
            _keep_indices(world, lo, hi, tol, keep)
        if len(keep) <= max_points or len(keep) == len(must):
            return [points[i] for i in sorted(keep)]
        tol *= 1.6


class _Resampled:
    """A set of RES cells asked about cells of another size: is the centre of this cell on one of them."""
    def __init__(self, cells: Set[Tuple[int, int]], size: float):
        self.cells, self.size = cells, size

    def __contains__(self, c) -> bool:
        return (int((c[0] + 0.5) * self.size // RES), int((c[1] + 0.5) * self.size // RES)) in self.cells


def plan(walked: Set[Tuple[int, int]], a: Tuple[float, float], b: Tuple[float, float],
         roads: Optional[Set[Tuple[int, int]]] = None,
         ground: Optional[Callable[[float, float], int]] = None,
         nav=None, report: Optional[Dict[str, Any]] = None, widen: float = 1.0,
         prefer: str = "roads") -> List[Tuple[float, float, str]]:
    """World points from a to b, each with the ground of the leg that ends there: `trail` (players
    walked it), `road` (an NPC path), `water`, `mountain` (as the zone picture shows them) or `open`.
    With `nav` (a walking map, navdata.py) blocked cells are never entered and water and ground are
    what the map says; `report` is filled with `found` (the goal was reached) and `nav_cells` /
    `guessed_cells` (cells of the way the map knew / did not). `widen` grows the area searched round
    the straight line, for a way round a long wall. `prefer` (PREFER) is how far a way goes to keep
    to the known paths."""
    nav_open, cost_near, cost_unknown = PREFER[prefer]
    dist = math.hypot(b[0] - a[0], b[1] - a[1])
    pad = max(300.0, dist * 0.3) * widen
    x0, x1 = min(a[0], b[0]) - pad, max(a[0], b[0]) + pad
    y0, y1 = min(a[1], b[1]) - pad, max(a[1], b[1]) + pad
    base, limit = (nav.cell, NAV_MAX_CELLS) if nav is not None else (RES, MAX_CELLS)
    k = 1
    while ((x1 - x0) / (base * k)) * ((y1 - y0) / (base * k)) > limit:
        k *= 2
    size = base * k
    roads = roads or set()
    if nav is None:
        trail = walked if k == 1 else {(i // k, j // k) for i, j in walked}
        road = roads if k == 1 else {(i // k, j // k) for i, j in roads}
    else:                       # trails and roads are kept on RES cells: look each cell's centre up there
        trail, road = _Resampled(walked, size), _Resampled(roads, size)
    known = trail | road if nav is None else set()
    gx0, gy0 = int(x0 // size), int(y0 // size)
    gx1, gy1 = int(x1 // size), int(y1 // size)
    start, goal = (int(a[0] // size), int(a[1] // size)), (int(b[0] // size), int(b[1] // size))

    kinds: Dict[Tuple[int, int], str] = {}

    def on_map(c: Tuple[int, int]) -> Optional[int]:
        """The walking map's word for a cell: its centre on fine cells, the most of its samples on coarse."""
        cx, cy = c[0] * size, c[1] * size
        if k == 1:
            return nav.kind(cx + size / 2, cy + size / 2)
        seen = [nav.kind(cx + (i + 0.5) * nav.cell, cy + (j + 0.5) * nav.cell) for i in range(k) for j in range(k)]
        if all(s is None for s in seen):
            return None
        open_ = sum(1 for s in seen if s in (1, 2))
        if open_ * 2 < len(seen):
            return 0
        return 2 if sum(1 for s in seen if s == 2) * 2 > open_ else 1

    def kind(c: Tuple[int, int]) -> str:
        v = kinds.get(c)
        if v is None and nav is not None:
            m = on_map(c)
            if m == 0:
                v = "blocked"
            elif m == 2:
                v = "water"
            elif m == 1:
                v = "trail" if c in trail else "road" if c in road else "open"
            if v is not None:
                kinds[c] = v
                return v
        if v is None:
            if c in trail:
                v = "trail"
            elif c in road:
                v = "road"
            else:
                g = ground((c[0] + 0.5) * size, (c[1] + 0.5) * size) if ground else 0
                v = "water" if g == 1 else "mountain" if g == 2 else "open"
            kinds[c] = v
        return v

    near_cache: Dict[Tuple[int, int], float] = {}

    def cost(c: Tuple[int, int]) -> float:
        v = near_cache.get(c)
        if v is None and nav is not None:
            g = kind(c)
            if g == "blocked":
                v = math.inf
            elif g in ("trail", "road"):
                v = COST_WALKED
            elif g == "water":
                v = NAV_WATER if on_map(c) is not None else COST_WATER
            elif g == "open" and on_map(c) is not None:
                v = nav_open
            if v is not None:
                near_cache[c] = v
                return v
        if v is None:
            g = kind(c)
            if g in ("trail", "road"):
                v = COST_WALKED
            elif g == "mountain":
                v = COST_MOUNTAIN
            elif g == "water":
                v = COST_WATER
            elif any((c[0] + di, c[1] + dj) in known for di in (-1, 0, 1) for dj in (-1, 0, 1)):
                v = cost_near
            else:
                v = cost_unknown
            near_cache[c] = v
        return v

    came: Dict[Tuple[int, int], Tuple[int, int]] = {}
    best = {start: 0.0}
    heap = [(0.0, start)]
    steps = ((1, 0, 1.0), (-1, 0, 1.0), (0, 1, 1.0), (0, -1, 1.0),
             (1, 1, 1.4142), (1, -1, 1.4142), (-1, 1, 1.4142), (-1, -1, 1.4142))
    while heap:
        _, c = heapq.heappop(heap)
        if c == goal:
            break
        g = best[c]
        for di, dj, w in steps:
            n = (c[0] + di, c[1] + dj)
            if not (gx0 <= n[0] <= gx1 and gy0 <= n[1] <= gy1):
                continue
            cn = cost(n)
            if cn == math.inf and n != goal:
                continue
            ng = g + w * (cost(c) + (cn if cn != math.inf else nav_open)) / 2
            if ng < best.get(n, 1e18):
                best[n], came[n] = ng, c
                heapq.heappush(heap, (ng + 1.2 * math.hypot(goal[0] - n[0], goal[1] - n[1]), n))
    path = [goal]
    while path[-1] != start and path[-1] in came:
        path.append(came[path[-1]])
    path.reverse()
    if report is not None:
        report["found"] = path[0] == start
        if nav is not None:
            known_cells = sum(1 for c in path if on_map(c) is not None)
            report.update(nav_cells=known_cells, guessed_cells=len(path) - known_cells, cell_yards=round(size, 1))
    # runs of cells on the same ground, each simplified on its own
    out: List[Tuple[float, float, str]] = [(a[0], a[1], kind(start))]
    run: List[Tuple[float, float]] = []
    run_kind = None
    for c in path[1:-1]:
        g = kind(c)
        p = ((c[0] + 0.5) * size, (c[1] + 0.5) * size)
        if run_kind is None or g == run_kind:
            run.append(p)
            run_kind = g
            continue
        out += [(x, y, run_kind) for x, y in _simplify(run, size * 1.5)]
        run, run_kind = [p], g
    if run:
        out += [(x, y, run_kind) for x, y in _simplify(run, size * 1.5)]
    out.append((b[0], b[1], kind(goal)))
    return out


def register(app, db, world, can_read, maps_dir: str, nav: Optional["navdata.NavData"] = None) -> Geometry:
    geo = Geometry(world, db)
    nav = nav or navdata.NavData(os.environ.get("AH_NAV_DIR") or os.path.join(os.path.dirname(maps_dir), "nav"),
                                 os.environ.get("AH_NAV_DECODER") or navdata.DECODER)
    app.state.nav = nav
    terrain = Terrain(world, maps_dir, RES)
    threading.Thread(target=terrain.warm, name="terrain-warm", daemon=True).start()

    def map_name(mid: Optional[int]) -> Optional[str]:
        """The Chinese name where the world database has one, else the client's English one."""
        if mid is None:
            return None
        if world.available():
            with world.conn() as c:
                r = c.execute("SELECT name, name_zh FROM world_maps WHERE ui_map_id=? AND parent_area_id IS NULL "
                              "ORDER BY area_id LIMIT 1", (mid,)).fetchone()
                if r and (r["name_zh"] or r["name"]):
                    return r["name_zh"] or r["name"]
        m = geo.maps().get(mid)
        return m.get("name") if m else None

    def image_info(mid: int) -> Dict[str, Any]:
        path = os.path.join(maps_dir, f"{mid}.jpg")
        if not os.path.isfile(path):
            return {"available": False}
        w = h = None
        try:
            from PIL import Image
            with Image.open(path) as im:
                w, h = im.size
        except Exception:
            pass
        with db() as conn:
            r = conn.execute("SELECT updated_at FROM map_images WHERE map_id=?", (mid,)).fetchone()
        return {"available": True, "url": f"/api/v1/maps/{mid}/image", "format": "image/jpeg", "width": w, "height": h,
                "content_box": [0, 0, w, h] if w else None, "updated_at": r["updated_at"] if r else None}

    def describe(mid: int) -> Dict[str, Any]:
        m = geo.maps().get(mid) or {}
        rect = geo.rect(mid)
        parent = m.get("parent_ui_map_id")
        cont = None
        p, seen = m, set()
        while p and p.get("type") not in (2, None) and p.get("parent_ui_map_id") and p["parent_ui_map_id"] not in seen:
            seen.add(p["parent_ui_map_id"])
            p = geo.maps().get(p["parent_ui_map_id"])
        if p and p.get("type") == 2:
            cont = {"map_id": p["ui_map_id"], "name": map_name(p["ui_map_id"])}
        out = {
            "map_id": mid, "name": map_name(mid), "name_en": m.get("name"), "type": TYPES.get(m.get("type")),
            "parent": {"map_id": parent, "name": map_name(parent)} if parent else None, "continent": cont,
            "instance_id": m.get("instance_id"), "area_id": m.get("area_id"),
            "image": image_info(mid),
            "marked": f"/api/v1/world/map/marked?map_id={mid}&marker=x,y (the picture with marks drawn on it, see there)",
            "coordinates": {
                "system": "x, y in percent of this map's picture: (0,0) top-left, (100,100) bottom-right; "
                          "pixel = (x / 100 * width, y / 100 * height). The game shows the same numbers.",
                "ids": "map_id is the UiMapID the game's map API uses. instance_id is the continent the map lies in "
                       "(0 Eastern Kingdoms, 1 Kalimdor, ...) and area_id the zone's AreaTable id: neither is a map_id.",
            },
            "sources": {"geometry": m.get("geometry_source"), "build": m.get("build"), "image": "game map art via Warcraft Wiki"
                        if mid in range(1411, 1462) else "player's in-game map screenshot"},
        }
        if rect:
            out["world"] = {"x_min": rect["x_min"], "x_max": rect["x_max"], "y_min": rect["y_min"], "y_max": rect["y_max"],
                            "width_yards": round(rect["y_max"] - rect["y_min"], 1),
                            "height_yards": round(rect["x_max"] - rect["x_min"], 1),
                            "axes": "world X grows north, Y grows west (yards). top-left of the picture = (x_max, y_max).",
                            "to_world": "X = x_max - y/100*(x_max-x_min); Y = y_max - x/100*(y_max-y_min)"}
        return out

    @app.get("/api/v1/world/map", dependencies=[Depends(can_read)])
    def world_map(map_id: Optional[int] = None, q: Optional[str] = Query(None, max_length=60)):
        """One map for drawing and measuring: its UiMapID, names, parent and continent, the background
        picture (address, size), how a position in percent maps to the picture's pixels, and where the map
        lies in the world in yards. Look a map up by `map_id`, or by name with `q` (English or Chinese)."""
        if map_id is None and not q:
            raise HTTPException(400, "give map_id or q")
        if map_id is None:
            want = q.strip().lower()
            hits = [mid for mid, m in geo.maps().items() if want in (m.get("name") or "").lower()]
            if not hits and world.available():
                with world.conn() as c:
                    hits = [r["ui_map_id"] for r in c.execute(
                        "SELECT DISTINCT ui_map_id FROM world_maps WHERE parent_area_id IS NULL AND ui_map_id IS NOT NULL "
                        "AND (name_zh LIKE ? OR lower(name) LIKE ?) LIMIT 10", (f"%{q}%", f"%{want}%"))]
            if not hits:
                raise HTTPException(404, "no map by that name")
            hits.sort(key=lambda mid: (geo.maps().get(mid, {}).get("type") != 3, mid))
            map_id = hits[0]
        if map_id not in geo.maps() and not image_info(map_id)["available"]:
            raise HTTPException(404, "unknown map")
        return describe(map_id)

    # ---------------------------------------------------------------- marks on a map
    KINDS = ("dot", "circle", "arrow", "facing", "text")

    def parse_marker(s: str) -> Dict[str, Any]:
        from PIL import ImageColor
        parts = [p.strip() for p in s.split(",", 3)]
        try:
            x, y = float(parts[0]), float(parts[1])
        except (IndexError, ValueError):
            raise HTTPException(400, f"marker {s!r}: start with x,y in percent, e.g. 56.3,40.5")
        if not (0 <= x <= 100 and 0 <= y <= 100):
            raise HTTPException(400, f"marker {s!r}: x and y are percent, 0 to 100")
        style = (parts[2] if len(parts) > 2 else "") or "dot"
        style, _, color = style.replace("/", "#").partition("#")
        kind, _, angle = style.lower().partition(":")
        if kind not in KINDS:
            raise HTTPException(400, f"marker {s!r}: the kind is one of {', '.join(KINDS)}")
        try:
            deg = float(angle) % 360 if angle else (135.0 if kind == "arrow" else None)
            rgb = ImageColor.getrgb("#" + color if color and all(c in "0123456789abcdefABCDEF" for c in color)
                                    else color or "#ff3b30")
        except ValueError:
            raise HTTPException(400, f"marker {s!r}: an angle is degrees and a colour /rrggbb or a name")
        if kind == "facing" and deg is None:
            raise HTTPException(400, f"marker {s!r}: facing needs its direction, e.g. facing:90")
        label = parts[3] if len(parts) > 3 else ""
        if kind == "text" and not label:
            raise HTTPException(400, f"marker {s!r}: text needs the words, e.g. 56.3,40.5,text,集合點")
        return {"x": x, "y": y, "kind": kind, "angle": deg, "color": rgb[:3], "label": label[:60]}

    @app.get("/api/v1/world/map/marked", dependencies=[Depends(can_read)])
    def marked_map(map_id: int,
                   marker: List[str] = Query([], description="repeatable. `x,y[,kind[/color][,label]]`, x and y in "
                                             "percent of the map (as the game shows them). kind: `dot` (the default), "
                                             "`circle`, `arrow` (an arrow pointing at the spot; `arrow:180` arriving "
                                             "heading south, default 135 from the upper left), `facing:deg` (a dot with "
                                             "an arrow leaving it, degrees clockwise from north), `text` (only the label). "
                                             "Colour after a slash, `/ff0000` or `/yellow` (or `%23ff0000`: a bare # "
                                             "ends a URL), default red. The label is the rest of the string and may "
                                             "hold commas or Chinese. e.g. `56.3,40.5`, "
                                             "`56.3,40.5,arrow/ffd60a,鐵爐堡入口`, `30,62,facing:90/00a2ff,我`"),
                   npc_id: List[int] = Query([], description="repeatable: a dot with the name at each place on this "
                                             "map where the world data has the NPC"),
                   object_id: List[int] = Query([], description="repeatable: the same for a game object"),
                   crop: bool = Query(False, description="cut the picture down to the marks (enlarged) instead of the "
                                      "whole map"),
                   format: str = Query("jpeg", pattern="^(jpeg|png)$")):
        """The map's own picture with marks drawn on it by the server, so the positions are exact: give the
        points in percent and nothing has to be redrawn or guessed. Answers the picture itself (`image/jpeg` or
        `image/png`). The pixel each mark landed on, in the full map picture, is in the header `X-Marker-Pixels`
        (`x,y;x,y;...`, in the order the marks were given, NPCs and objects after them), the picture's size in
        `X-Map-Size`, and with `crop` the part kept in `X-Crop-Box` (left,top,right,bottom). A pixel is
        `x / 100 * width, y / 100 * height`: on Wetlands (1437, 1002 x 668) the point 56.3, 40.5 is 564, 271.
        No route is planned: for a way between two places use `/world/route/image`."""
        try:
            from PIL import Image, ImageDraw
        except ImportError:
            raise HTTPException(503, "drawing needs Pillow on the server")
        from .knowledge import _font
        marks = [parse_marker(s) for s in marker]
        if npc_id or object_id:
            if not world.available():
                raise HTTPException(503, "the world database is not loaded: npc_id and object_id need it")
            with world.conn() as c:
                for kind, ids in (("npc", npc_id), ("object", object_id)):
                    for eid in ids[:10]:
                        found = [s for s in spots(c, kind, eid, kind) if s["map_id"] == map_id][:30]
                        if not found:
                            raise HTTPException(404, f"the world data has no place for {kind} {eid} on map {map_id}")
                        marks += [{"x": s["x"], "y": s["y"], "kind": "dot", "angle": None, "color": (255, 214, 10),
                                   "label": s["name"] or f"{kind} {eid}"} for s in found]
        if not marks:
            raise HTTPException(400, "give at least one marker, npc_id or object_id")
        if len(marks) > 60:
            raise HTTPException(400, "at most 60 marks")
        path = os.path.join(maps_dir, f"{map_id}.jpg")
        if not os.path.isfile(path):
            raise HTTPException(404, f"no background picture for map {map_id}")
        with Image.open(path) as pic:
            img = pic.convert("RGB")
        W, H = img.size
        for m in marks:
            m["px"], m["py"] = m["x"] / 100 * W, m["y"] / 100 * H
        box = (0, 0, W, H)
        k = max(W, H) / 1000                     # marks keep their size on any picture
        if crop:
            xs, ys = [m["px"] for m in marks], [m["py"] for m in marks]
            pad = max(60 * k, (max(xs) - min(xs)) * 0.25, (max(ys) - min(ys)) * 0.25)
            box = (max(0, int(min(xs) - pad)), max(0, int(min(ys) - pad)),
                   min(W, int(max(xs) + pad + 0.999)), min(H, int(max(ys) + pad + 0.999)))
            grow = min(4.0, max(1.0, 1000 / max(1, box[2] - box[0])))
            img = img.crop(box).resize((int((box[2] - box[0]) * grow), int((box[3] - box[1]) * grow)), Image.LANCZOS)
            k = max(k, max(img.size) / 1000)
        else:
            grow = 1.0
        at = lambda m: ((m["px"] - box[0]) * grow, (m["py"] - box[1]) * grow)   # noqa: E731
        d = ImageDraw.Draw(img)
        font = _font(max(13, 16 * k))
        black, white = (0, 0, 0), (255, 255, 255)

        def arrow(tail, tip, color, width):
            d.line((tail, tip), fill=black, width=int(width + 4))
            d.line((tail, tip), fill=color, width=int(width))
            ang = math.atan2(tip[1] - tail[1], tip[0] - tail[0])
            head = 14 * k
            wing = [(tip[0] - head * math.cos(ang - s), tip[1] - head * math.sin(ang - s)) for s in (0.45, -0.45)]
            d.polygon([tip] + wing, fill=color, outline=black)
        for m in marks:
            x, y = at(m)
            c = m["color"]
            r = 7 * k
            if m["kind"] == "dot":
                d.ellipse((x - r - 2, y - r - 2, x + r + 2, y + r + 2), fill=black)
                d.ellipse((x - r, y - r, x + r, y + r), fill=c, outline=white, width=max(1, int(2 * k)))
            elif m["kind"] == "circle":
                r = 18 * k
                d.ellipse((x - r, y - r, x + r, y + r), outline=black, width=int(7 * k))
                d.ellipse((x - r, y - r, x + r, y + r), outline=c, width=int(4 * k))
            elif m["kind"] == "arrow":              # arrives at the spot heading `angle`
                rad = math.radians(m["angle"])
                tail = (x - 70 * k * math.sin(rad), y + 70 * k * math.cos(rad))
                arrow(tail, (x, y), c, 4 * k)
            elif m["kind"] == "facing":             # leaves the spot heading `angle`
                rad = math.radians(m["angle"])
                arrow((x, y), (x + 34 * k * math.sin(rad), y - 34 * k * math.cos(rad)), c, 4 * k)
                d.ellipse((x - r, y - r, x + r, y + r), fill=c, outline=white, width=max(1, int(2 * k)))
            if m["label"]:
                if m["kind"] == "text":
                    d.text((x, y), m["label"], font=font, fill=c, anchor="mm", stroke_width=3, stroke_fill=black)
                    continue
                gap = (20 if m["kind"] == "circle" else 11) * k
                if m["kind"] == "arrow":            # by the arrow's tail, out of the spot's way
                    rad = math.radians(m["angle"])
                    x, y = x - 70 * k * math.sin(rad), y + 70 * k * math.cos(rad)
                    gap = 6 * k
                w = d.textlength(m["label"], font=font)
                left = x + gap + w > img.width - 4
                d.text((x - gap if left else x + gap, y), m["label"], font=font, fill=white,
                       anchor="rm" if left else "lm", stroke_width=3, stroke_fill=black)
        out = io.BytesIO()
        if format == "png":
            img.save(out, "PNG", optimize=True)
        else:
            img.save(out, "JPEG", quality=90)
        headers = {"Cache-Control": "no-store", "X-Map-Size": f"{W},{H}",
                   "X-Marker-Pixels": ";".join(f"{round(m['px'])},{round(m['py'])}" for m in marks)}
        if crop:
            headers["X-Crop-Box"] = ",".join(str(v) for v in box)
        return Response(out.getvalue(), media_type=f"image/{format}", headers=headers)

    # ---------------------------------------------------------------- routes
    def latest_position(cid: str) -> Optional[Dict[str, Any]]:
        with db() as conn:
            ev = conn.execute("SELECT timestamp, payload_json FROM events WHERE character_id=? AND "
                              "event_type='LOCATION_SAMPLE' ORDER BY timestamp DESC LIMIT 1", (cid,)).fetchone()
            snap = conn.execute("SELECT captured_at, payload_json FROM character_snapshots WHERE character_id=?",
                                (cid,)).fetchone()
        found = []
        if ev:
            p = json.loads(ev["payload_json"])
            found.append((ev["timestamp"], p, "last position sample"))
        if snap:
            p = json.loads(snap["payload_json"])
            found.append((snap["captured_at"], p, "character snapshot"))
        found = [f for f in found if isinstance(f[1].get("map_id"), int) and isinstance(f[1].get("x"), (int, float))]
        if not found:
            return None
        at, p, src = max(found, key=lambda f: _ts(f[0]) if isinstance(f[0], str) else 0)
        return {"map_id": p["map_id"], "x": p["x"], "y": p["y"], "at": at,
                "source": src + " (only as new as the last save; a position read off an AI screenshot is fresher)"}

    def spots(c, kind: str, eid: int, role: str, note: Optional[str] = None) -> List[Dict[str, Any]]:
        table, key = ("world_npcs", "npc_id") if kind == "npc" else ("world_objects", "object_id")
        r = c.execute(f"SELECT name, name_zh FROM {table} WHERE {key}=?", (eid,)).fetchone()
        name = (r["name_zh"] or r["name"]) if r else None
        return [{"kind": kind, "id": eid, "name": name, "role": role, "note": note,
                 "map_id": s["ui_map_id"], "x": s["x"], "y": s["y"]}
                for s in c.execute("SELECT ui_map_id, x, y FROM world_spawns WHERE kind=? AND entity_id=? "
                                   "AND ui_map_id IS NOT NULL LIMIT 400", (kind, eid))]

    def quest_spots(c, qid: int, role: str, cid: Optional[str]) -> Tuple[List[Dict[str, Any]], str]:
        r = c.execute("SELECT data FROM world_quests WHERE quest_id=?", (qid,)).fetchone()
        if not r:
            raise HTTPException(404, "quest not found")
        d = json.loads(r["data"] or "{}")
        if role == "auto":
            role = "start"
            if cid:
                with db() as conn:
                    snap = conn.execute("SELECT payload_json FROM character_snapshots WHERE character_id=?", (cid,)).fetchone()
                log = {q.get("quest_id"): q for q in (json.loads(snap["payload_json"]).get("quests") or [])} if snap else {}
                if qid in log:
                    role = "turn_in" if log[qid].get("complete") else "objective"
        out: List[Dict[str, Any]] = []
        if role in ("start", "turn_in"):
            group = d.get("starters" if role == "start" else "finishers") or {}
            for kind, key in (("npc", "npcs"), ("object", "objects")):
                for eid in (group.get(key) or [])[:3]:
                    out += spots(c, kind, eid, role)
        else:
            obj = d.get("objectives") or {}
            for kind, key in (("npc", "npcs"), ("object", "objects")):
                for o in (obj.get(key) or [])[:4]:
                    if "id" in o:
                        out += spots(c, kind, o["id"], "objective")
            for o in (obj.get("items") or [])[:4]:
                if "id" not in o:
                    continue
                for s in c.execute("SELECT source_kind, source_entity FROM world_drops WHERE item_id=? "
                                   "ORDER BY chance DESC LIMIT 2", (o["id"],)).fetchall():
                    out += spots(c, s["source_kind"], s["source_entity"], "objective", f"drops item {o['id']}")
        return out, role

    def solve(character_id, scope, from_map, from_x, from_y, to_map, to_x, to_y, npc_id, object_id, quest_id, role, prefer="roads"):
        if scope is not None:
            if character_id not in (None, scope):
                raise HTTPException(403, "this link only covers one character")
            character_id = str(scope)
        # where from
        if from_map is not None and from_x is not None and from_y is not None:
            start = {"map_id": from_map, "x": from_x, "y": from_y, "source": "given"}
        elif character_id:
            start = latest_position(character_id)
            if not start:
                raise HTTPException(404, "no known position for this character: give from_map, from_x, from_y")
        else:
            raise HTTPException(400, "give character_id, or from_map with from_x and from_y")
        start["map_name"] = map_name(start["map_id"])
        # where to
        warnings: List[str] = []
        if to_map is not None and to_x is not None and to_y is not None:
            cands = [{"kind": "point", "map_id": to_map, "x": to_x, "y": to_y, "role": "point"}]
            target = {"kind": "point"}
        else:
            with world.conn() as c:
                if npc_id is not None:
                    cands, target = spots(c, "npc", npc_id, "npc"), {"kind": "npc", "id": npc_id}
                elif object_id is not None:
                    cands, target = spots(c, "object", object_id, "object"), {"kind": "object", "id": object_id}
                elif quest_id is not None:
                    cands, used = quest_spots(c, quest_id, role, character_id)
                    target = {"kind": "quest", "id": quest_id, "role": used}
                else:
                    raise HTTPException(400, "give a destination: to_map/to_x/to_y, npc_id, object_id or quest_id")
            if not cands:
                raise HTTPException(404, "the world data has no location for that destination")
        ms = geo.rect(start["map_id"])
        a = geo.to_world(ms, start["x"], start["y"]) if ms else None

        def measure(cnd):
            m = geo.rect(cnd["map_id"])
            if a and m and m["instance_id"] == ms["instance_id"]:
                b = geo.to_world(m, cnd["x"], cnd["y"])
                return math.hypot(b[0] - a[0], b[1] - a[1])
            if cnd["map_id"] == start["map_id"]:
                return None
            return math.inf
        for cnd in cands:
            d = measure(cnd)
            cnd["distance_yards"] = None if d is None or d == math.inf else round(d)
            cnd["_d"] = d if d is not None else math.hypot(cnd["x"] - start["x"], cnd["y"] - start["y"]) * 1e-3
            cnd["map_name"] = map_name(cnd["map_id"])
        cands.sort(key=lambda c: c["_d"])
        goal = cands[0]
        for c in cands:
            c.pop("_d", None)
        out: Dict[str, Any] = {"from": start, "to": {**target, **goal}, "other_locations": cands[1:20],
                               "verified_passable": False, "note": NOTE}
        mg = geo.rect(goal["map_id"])
        if not ms or not mg:
            if goal["map_id"] == start["map_id"]:
                out.update(method="straight line on the map (no geometry for this map)", confidence="low",
                           waypoints=[{"map_id": start["map_id"], "x": start["x"], "y": start["y"], "walked": False},
                                      {"map_id": goal["map_id"], "x": goal["x"], "y": goal["y"], "walked": False}],
                           distance_yards=None)
            else:
                out.update(method="none", waypoints=[], distance_yards=None, confidence="none")
                warnings.append("沒有這兩張地圖的世界座標，無法跨地圖規劃。")
            out["warnings"] = warnings
            return out
        if mg["instance_id"] != ms["instance_id"]:
            out.update(method="none", waypoints=[], distance_yards=None, confidence="none")
            warnings.append(f"目的地在另一塊大陸（instance {mg['instance_id']}），需要搭船、飛艇或傳送，這裡不規劃。")
            out["warnings"] = warnings
            return out
        b = geo.to_world(mg, goal["x"], goal["y"])
        inst = ms["instance_id"]
        pad = max(300.0, math.hypot(b[0] - a[0], b[1] - a[1]) * 0.3)        # the area plan() searches
        zones = [m for m in geo.maps().values() if m.get("x_min") is not None and m.get("instance_id") == inst
                 and m.get("type") in (3, 6) and m["x_min"] < max(a[0], b[0]) + pad and m["x_max"] > min(a[0], b[0]) - pad
                 and m["y_min"] < max(a[1], b[1]) + pad and m["y_max"] > min(a[1], b[1]) - pad]
        navmap, report, moved = nav.get(inst), {}, []
        if navmap is not None:          # endpoints inside a wall or on a cliff go to the nearest walkable spot
            sa, sb = navdata.snap(navmap, *a), navdata.snap(navmap, *b)
            if sa and sb:
                if sa[2] >= 8 or sb[2] >= 8:
                    moved = [round(sa[2]), round(sb[2])]
                for widen in (1.0, 2.5, 6.0):          # a long wall may need a wider search to go round
                    report.clear()
                    pts = plan(geo.walked(inst), sa[:2], sb[:2], terrain.roads(inst), terrain.ground(zones),
                               navmap, report, widen, prefer)
                    if report.get("found"):
                        break
                if report.get("found"):
                    pts = [(a[0], a[1], pts[0][2])] + pts[1:-1] + [(b[0], b[1], pts[-1][2])]
            if not report.get("found"):
                warnings.append("走路地圖上找不到走得到的路（目的地可能在洞穴、樓上或要搭乘交通工具），以下改用推測路線。")
                navmap = None
        if navmap is None:
            report = {}
            pts = plan(geo.walked(inst), a, b, terrain.roads(inst), terrain.ground(zones), report=report, prefer=prefer)
        own_maps = (start["map_id"], goal["map_id"])

        def on(wx, wy):
            return geo.where(inst, wx, wy, prefer=own_maps) or ms
        # every point on its map, with a point added where the way crosses from one zone into the next
        placed: List[Tuple[float, float, str, Dict[str, Any], Optional[int]]] = []
        for i, (wx, wy, g) in enumerate(pts):
            m = on(wx, wy)
            if placed and m["ui_map_id"] != placed[-1][3]["ui_map_id"]:
                (ax, ay, _, ma, _), lo, hi = placed[-1], 0.0, 1.0
                for _ in range(16):                    # where along the leg the map changes
                    t = (lo + hi) / 2
                    if on(ax + (wx - ax) * t, ay + (wy - ay) * t)["ui_map_id"] == ma["ui_map_id"]:
                        lo = t
                    else:
                        hi = t
                bx, by = ax + (wx - ax) * hi, ay + (wy - ay) * hi
                mb = on(bx, by)
                if mb["ui_map_id"] != ma["ui_map_id"]:
                    placed.append((bx, by, g, mb, ma["ui_map_id"]))
                    if mb["ui_map_id"] != m["ui_map_id"]:
                        m = on(wx, wy)
            placed.append((wx, wy, g, m, None))
        legs, total, maps_seen = [], 0.0, []
        yards = {k: 0.0 for k in GROUND}
        for i, (wx, wy, g, m, came_from) in enumerate(placed):
            x, y = geo.to_map(m, wx, wy)
            if i:
                seg = math.hypot(wx - placed[i - 1][0], wy - placed[i - 1][1])
                total += seg
                yards[g] += seg
            if m["ui_map_id"] not in maps_seen:
                maps_seen.append(m["ui_map_id"])
            leg = {"map_id": m["ui_map_id"], "x": round(x, 2), "y": round(y, 2), "walked": g in ("trail", "road") if i else None}
            if i:
                leg["ground"] = g
            if came_from is not None:
                leg["enters_from"] = came_from
            leg["_w"] = (wx, wy)
            legs.append(leg)
        share = (yards["trail"] + yards["road"]) / total if total else 1.0
        if len(maps_seen) > 1:
            warnings.append("路線經過 " + " → ".join(f"{map_name(m) or m}（{m}）" for m in maps_seen)
                            + "，每個路點都標了所在地圖。")
        if share < 0.5:
            warnings.append("大部分路段不在已知的路上，請以遊戲內地形為準。")
        if yards["water"] >= 30:
            warnings.append(f"約 {round(yards['water'])} 碼要游泳" + ("。" if navmap is not None else "（地圖上畫的水域）。"))
        if yards["mountain"] >= 30:
            warnings.append(f"約 {round(yards['mountain'])} 碼穿過地圖上畫的山區，可能過不去，找不到別的路才這樣走。")
        confidence = "high" if share > 0.8 else "medium" if share > 0.4 else "low"
        if yards["mountain"] >= 30 and confidence == "high":
            confidence = "medium"
        method = ("grid search over the continent: players' trails and NPC roads cheap, open ground dear, "
                  "water (a swim) and mountains as the zone pictures paint them dearer still")
        if navmap is not None:
            verified = report.get("guessed_cells", 1) == 0
            out.update(verified_passable=verified, note=NOTE_NAV,
                       walking_map={"cell_yards": report.get("cell_yards"), "cells_known": report.get("nav_cells"),
                                    "cells_guessed": report.get("guessed_cells"), "build": navmap.info().get("build")})
            confidence = "high" if verified else "medium"
            method = ("grid search on the walking map baked from the game client (blocked cells never entered), "
                      "players' trails and NPC roads preferred")
            warnings[:] = [w for w in warnings if not w.startswith("大部分路段不在已知的路上")]
            if moved:
                warnings.append(f"起點或終點不在可走的地面上（例如在牆裡），已移到最近的可走處（約 {max(moved)} 碼）。")
        out.update(
            method=method,
            waypoints=legs, maps=[{"map_id": m, "name": map_name(m)} for m in maps_seen],
            distance_yards=round(total), straight_yards=round(math.hypot(b[0] - a[0], b[1] - a[1])),
            walked_share=round(share, 2), confidence=confidence, prefer=prefer, prefer_note=PREFER_WORDS[prefer],
            ground_yards={k: round(v) for k, v in yards.items() if v >= 1},
            ground_legend=GROUND,
            minutes={"walking": round(total / WALK / 60, 1), "mount_60": round(total / MOUNT60 / 60, 1),
                     "mount_100": round(total / MOUNT100 / 60, 1)},
            warnings=warnings)
        return out

    def segments_and_steps(out: Dict[str, Any]) -> None:
        """Adds `segments` (the way cut where it crosses into another zone: each on its own map, where it
        comes in and goes out, how long and on what ground) and `steps` (directions in words, each with
        the point it ends at), from the route's full points."""
        legs = out.get("waypoints") or []
        if len(legs) < 2 or "_w" not in legs[0]:
            return
        segs: List[Dict[str, Any]] = []
        steps: List[Dict[str, Any]] = []
        run: Optional[Dict[str, Any]] = None

        def close_run():
            nonlocal run
            if run and (run["yards"] >= 10 or run["ground"] == "water"):
                how = HOW.get(run["ground"], "")
                verb = "游" if run["ground"] == "water" else "走"
                text = f"往{run['dir']}{'' if run['ground'] == 'water' else how}{verb}約 {round(run['yards'])} 碼"
                steps.append({"text": text, "map_id": run["end"]["map_id"], "x": run["end"]["x"], "y": run["end"]["y"],
                              "yards": round(run["yards"]), "ground": run["ground"]})
            run = None
        for i, leg in enumerate(legs):
            if i == 0:
                segs.append({"map_id": leg["map_id"], "map_name": map_name(leg["map_id"]),
                             "from": {"x": leg["x"], "y": leg["y"]}, "yards": 0.0, "ground_yards": {}})
                continue
            prev = legs[i - 1]
            d = math.hypot(leg["_w"][0] - prev["_w"][0], leg["_w"][1] - prev["_w"][1])
            g = leg.get("ground", "open")
            seg = segs[-1]                                   # a border point's leg still lies in the zone left
            seg["yards"] += d
            seg["ground_yards"][g] = seg["ground_yards"].get(g, 0.0) + d
            way = bearing(prev["_w"], leg["_w"])
            point = {"map_id": leg["map_id"], "x": leg["x"], "y": leg["y"]}
            if run and run["ground"] == g and (run["dir"] == way or d < 25):
                run["yards"] += d
                run["end"] = point
            elif run and d < 25 and g != "water" and run["ground"] != "water":
                run["yards"] += d
                run["end"] = point
            else:
                close_run()
                run = {"ground": g, "dir": way, "yards": d, "end": point}
            if leg.get("enters_from") is not None:
                close_run()
                left = geo.rect(seg["map_id"])
                if left:
                    x, y = geo.to_map(left, *leg["_w"])
                    seg["to"] = {"x": round(x, 2), "y": round(y, 2)}
                segs.append({"map_id": leg["map_id"], "map_name": map_name(leg["map_id"]),
                             "from": {"x": leg["x"], "y": leg["y"]}, "enters_from": leg["enters_from"],
                             "yards": 0.0, "ground_yards": {}})
                steps.append({"text": f"進入{map_name(leg['map_id']) or leg['map_id']}（地圖 {leg['map_id']}），"
                                      f"在 ({leg['x']}, {leg['y']})", "map_id": leg["map_id"], "x": leg["x"], "y": leg["y"],
                              "yards": 0, "border": True})
        close_run()
        last = legs[-1]
        segs[-1]["to"] = {"x": last["x"], "y": last["y"]}
        for sg in segs:
            sg["yards"] = round(sg["yards"])
            sg["ground_yards"] = {k: round(v) for k, v in sg["ground_yards"].items() if v >= 1}
        to = out.get("to") or {}
        steps.append({"text": f"抵達{to.get('name') or '目的地'}（{last['x']}, {last['y']}）", "map_id": last["map_id"],
                      "x": last["x"], "y": last["y"], "yards": 0, "arrive": True})
        out["segments"], out["steps"] = segs, steps

    recent: "OrderedDict[Any, Tuple[float, Dict[str, Any]]]" = OrderedDict()
    recent_lock = threading.Lock()

    def cached_solve(scope, p: Dict[str, Any]) -> Dict[str, Any]:
        """solve(), remembered for a minute: an MCP client asks for the route and then its picture, and the
        two should be one search and one route. Callers must not change what it returns."""
        key = (scope, tuple(sorted(p.items())), nav._stamp if nav is not None else None)
        now = time.time()
        with recent_lock:
            hit = recent.get(key)
            if hit and now - hit[0] < ROUTE_CACHE_SECONDS:
                recent.move_to_end(key)
                return hit[1]
        out = solve(scope=scope, **p)
        with recent_lock:
            recent[key] = (now, out)
            recent.move_to_end(key)
            while len(recent) > 32:
                recent.popitem(last=False)
        return out

    def params(character_id: Optional[str] = None,
               from_map: Optional[int] = None, from_x: Optional[float] = Query(None, ge=0, le=100),
               from_y: Optional[float] = Query(None, ge=0, le=100),
               to_map: Optional[int] = None, to_x: Optional[float] = Query(None, ge=0, le=100),
               to_y: Optional[float] = Query(None, ge=0, le=100),
               npc_id: Optional[int] = None, object_id: Optional[int] = None, quest_id: Optional[int] = None,
               role: str = Query("auto", pattern="^(auto|start|turn_in|objective)$"),
               prefer: str = Query("roads", pattern="^(roads|balanced|shortest)$",
                                   description="roads (default): keep to players' trails and NPC roads even when it is "
                                               "two or three times the straight line; balanced: leave them when a short "
                                               "cut saves half again; shortest: the shortest way that can be walked")):
        return dict(character_id=character_id, from_map=from_map, from_x=from_x, from_y=from_y, to_map=to_map,
                    to_x=to_x, to_y=to_y, npc_id=npc_id, object_id=object_id, quest_id=quest_id, role=role, prefer=prefer)

    @app.get("/api/v1/world/route")
    def route(p: Dict[str, Any] = Depends(params), scope: Optional[str] = Depends(can_read),
              max_points: int = Query(30, ge=2, le=500),
              detail: str = Query("compact", pattern="^(compact|full)$")):
        """A suggested way from a character (its last known position, or `from_map`/`from_x`/`from_y`, e.g.
        read off an AI screenshot) to a destination: a point (`to_map`/`to_x`/`to_y`), an NPC (`npc_id`), an object
        (`object_id`) or a quest (`quest_id`; `role` auto picks where the character needs to go: the quest giver,
        the objectives, or where to hand it in). The nearest of the destination's locations is chosen; the others
        are listed. Waypoints are in walking order, each on the map it lies on, and say the ground of the leg
        that ends there (`ground`): `trail` (players walked it), `road` (a path NPCs patrol, mostly the roads),
        `open` (nothing known: a straight guess), `water` (painted as water on the zone map: a swim) or
        `mountain` (painted as mountains: a way only when nothing else gets there); `walked` is true for
        trail and road. `ground_yards` adds the legs up by ground. With a walking map on the server
        (`walking_map` in the answer) blocked ground is never crossed and a way it vouches for end to end is
        `verified_passable: true`; without one small cliffs are on no map and `verified_passable` is false.
        `prefer` chooses how far the way goes to stay on known paths: `roads` (default) keeps to trails and roads
        even at two or three times the straight line, `balanced` leaves them for a cut that saves half again,
        `shortest` takes the shortest way that can be walked (over slopes and open ground); the answer says it.
        For a client with little room (an MCP tool, a chat), the answer is kept small: `waypoints` are thinned
        to about `max_points` (default 30; ends, zone borders and changes of ground always stay, so a client
        drawing straight lines between them follows the way), `points_total` says how many the full route has,
        and `detail=full` gives them all. `segments` cuts the route where it crosses into another zone (each on
        its own map's 0-100 coordinates, `from` where it comes in, `to` where it leaves, `enters_from` the zone
        before); `steps` says it in words, each step with the point it ends at. `image` is the picture of the
        same route (`/world/route/image`), drawn from all the points; the two share one search for a minute."""
        out = copy.deepcopy(cached_solve(scope, p))
        segments_and_steps(out)
        legs = out.get("waypoints") or []
        out["points_total"] = len(legs)
        if detail != "full" and legs and "_w" in legs[0]:
            legs = cap_points(legs, max_points)
            out["max_points"] = max_points
        out["waypoints"] = [{k: v for k, v in w.items() if k != "_w"} for w in legs]
        q = "&".join(f"{k}={v}" for k, v in p.items() if v is not None and k not in ("role", "prefer")) + f"&role={p['role']}"
        if p["prefer"] != "roads":
            q += f"&prefer={p['prefer']}"
        out["image"] = "/api/v1/world/route/image?" + q
        return out

    @app.get("/api/v1/world/route/image")
    def route_image(p: Dict[str, Any] = Depends(params), facing: Optional[float] = Query(None, ge=0, le=360),
                    scope: Optional[str] = Depends(can_read)):
        """The route drawn on the map background, as JPEG: blue the start (with an arrow for `facing`, degrees
        clockwise from north as the AI screenshot shows it), red the destination and small red dots its other
        locations, green legs on players' trails and NPC roads, dashed orange guessed legs over open ground,
        dashed blue swims, dashed red legs over painted mountains. Cropped to the route."""
        try:
            from PIL import Image  # noqa: F401
        except ImportError:
            raise HTTPException(503, "drawing needs Pillow on the server")
        out = cached_solve(scope, p)
        data = draw(out, facing)
        return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    WIDTH, HEIGHT = 1200, 800

    def world_canvas(ms, pts, others):
        """The zone pictures the route crosses, pasted where they lie in the world, cropped to the route."""
        from PIL import Image
        inst = ms["instance_id"]

        def world(mid, x, y):
            m = geo.rect(mid)
            return geo.to_world(m, x, y) if m and m["instance_id"] == inst else None
        line = [(w, walked) for w, walked in ((world(m, x, y), walked) for m, x, y, walked in pts) if w]
        dots = [w for w in (world(*o) for o in others) if w]
        xs = [w[0] for w, _ in line]
        ys = [w[1] for w, _ in line]
        span = max(max(xs) - min(xs), (max(ys) - min(ys)) / 1.5, 400.0) * 1.35
        cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
        x_hi, x_lo = cx + span / 2, cx - span / 2                 # north and south edges
        y_hi, y_lo = cy + span * 0.75, cy - span * 0.75           # west and east edges
        scale = WIDTH / (y_hi - y_lo)                             # pixels per yard
        img = Image.new("RGB", (WIDTH, HEIGHT), (24, 26, 30))
        start_goal = {pts[0][0], pts[-1][0]}
        maps = [m for m in geo.maps().values() if m.get("x_min") is not None and m.get("instance_id") == inst
                and m.get("type") in (3, 6) and m["x_min"] < x_hi and m["x_max"] > x_lo and m["y_min"] < y_hi
                and m["y_max"] > y_lo and os.path.isfile(os.path.join(maps_dir, f"{m['ui_map_id']}.jpg"))]
        # bigger maps first, the start's and destination's last: where pictures overlap, those win
        if not maps:
            raise HTTPException(404, "no background picture for the maps this route crosses")
        maps.sort(key=lambda m: (m["ui_map_id"] in start_goal, -(m["x_max"] - m["x_min"]) * (m["y_max"] - m["y_min"])))
        for m in maps:
            with Image.open(os.path.join(maps_dir, f"{m['ui_map_id']}.jpg")) as pic:
                W, H = pic.size
                top, bottom = min(x_hi, m["x_max"]), max(x_lo, m["x_min"])
                left, right = min(y_hi, m["y_max"]), max(y_lo, m["y_min"])
                src = ((m["y_max"] - left) / (m["y_max"] - m["y_min"]) * W, (m["x_max"] - top) / (m["x_max"] - m["x_min"]) * H,
                       (m["y_max"] - right) / (m["y_max"] - m["y_min"]) * W, (m["x_max"] - bottom) / (m["x_max"] - m["x_min"]) * H)
                dst = (int((y_hi - left) * scale), int((x_hi - top) * scale), int((y_hi - right) * scale), int((x_hi - bottom) * scale))
                if dst[2] - dst[0] < 2 or dst[3] - dst[1] < 2:
                    continue
                piece = pic.convert("RGB").crop(tuple(int(v) for v in src)).resize((dst[2] - dst[0], dst[3] - dst[1]), Image.LANCZOS)
                img.paste(piece, dst[:2])
        to = lambda w: ((y_hi - w[1]) * scale, (x_hi - w[0]) * scale)   # noqa: E731
        return img, to, line, dots, 1 / scale

    def single_map(mid, pts, others):
        """No geometry for the map: its own picture, positions in percent, cropped to the route."""
        from PIL import Image
        path = os.path.join(maps_dir, f"{mid}.jpg")
        if not os.path.isfile(path):
            raise HTTPException(404, f"no background picture for map {mid}")
        img = Image.open(path).convert("RGB")
        W, H = img.size
        line = [((x / 100 * W, y / 100 * H), w) for m, x, y, w in pts if m == mid]
        dots = [(x / 100 * W, y / 100 * H) for m, x, y in others if m == mid]
        xs = [p[0] for p, _ in line] or [W / 2]
        ys = [p[1] for p, _ in line] or [H / 2]
        span = max(max(xs) - min(xs), max(ys) - min(ys), min(W, H) * 0.25)
        cx, cy = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
        half = span / 2 + span * 0.18
        box = (max(0, int(cx - half * 1.5)), max(0, int(cy - half)), min(W, int(cx + half * 1.5)), min(H, int(cy + half)))
        scale = WIDTH / max(1, box[2] - box[0])
        img = img.crop(box).resize((int((box[2] - box[0]) * scale), int((box[3] - box[1]) * scale)), Image.LANCZOS)
        to = lambda p: ((p[0] - box[0]) * scale, (p[1] - box[1]) * scale)   # noqa: E731
        return img, to, line, dots, None

    def draw(r: Dict[str, Any], facing: Optional[float]) -> bytes:
        from PIL import Image, ImageDraw
        start, goal = r["from"], r["to"]
        pts = [(w["map_id"], w["x"], w["y"], w.get("ground")) for w in r.get("waypoints") or []] or \
              [(start["map_id"], start["x"], start["y"], None), (goal["map_id"], goal["x"], goal["y"], "open")]
        others = [(o["map_id"], o["x"], o["y"]) for o in r.get("other_locations") or []]
        ms = geo.rect(start["map_id"])
        if ms:
            img, to, line, dots, yards_per_px = world_canvas(ms, pts, others)
        else:
            img, to, line, dots, yards_per_px = single_map(start["map_id"], pts, others)
        d = ImageDraw.Draw(img)
        for p in dots:
            x, y = to(p)
            d.ellipse((x - 4, y - 4, x + 4, y + 4), fill=(220, 40, 40), outline=(0, 0, 0))
        dashed = {"water": (70, 150, 255), "mountain": (240, 60, 60)}
        mapped = bool(r.get("walking_map"))          # open ground the walking map vouches for is drawn solid
        for i in range(1, len(line)):
            (a, _), (b, ground) = line[i - 1], line[i]
            a, b = to(a), to(b)
            if ground in ("trail", "road") or (mapped and ground == "open"):
                d.line((a, b), fill=(0, 0, 0), width=9)
                d.line((a, b), fill=(60, 220, 100) if ground != "open" else (255, 170, 30), width=5)
            else:                                   # dashed: a guess, a swim or a mountain
                n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) / 14))
                for k in range(0, n, 2):
                    p0 = (a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n)
                    p1 = (a[0] + (b[0] - a[0]) * min(n, k + 1) / n, a[1] + (b[1] - a[1]) * min(n, k + 1) / n)
                    d.line((p0, p1), fill=(0, 0, 0), width=8)
                    d.line((p0, p1), fill=dashed.get(ground, (255, 170, 30)), width=4)
        if line:
            x, y = to(line[0][0])
            if facing is not None:                  # bearing clockwise from north; the picture's north is up
                rad = math.radians(facing)
                tip = (x + 26 * math.sin(rad), y - 26 * math.cos(rad))
                d.line(((x, y), tip), fill=(0, 0, 0), width=7)
                d.line(((x, y), tip), fill=(80, 170, 255), width=4)
            d.ellipse((x - 9, y - 9, x + 9, y + 9), fill=(80, 170, 255), outline=(0, 0, 0), width=2)
            gx, gy = to(line[-1][0])
            d.ellipse((gx - 10, gy - 10, gx + 10, gy + 10), fill=(230, 40, 40), outline=(255, 255, 255), width=3)
        legend = ["start (blue)  destination (red)  other spots (red dots)",
                  "green: players' trails and NPC roads   orange dashed: open ground, a guess",
                  "blue dashed: swim (painted water)   red dashed: over painted mountains"]
        if mapped:
            legend[1:] = ["checked against the walking map: green players' trails and NPC roads, orange open ground",
                          "blue dashed: swim"]
        if r.get("prefer"):
            legend.append({"roads": "preference: roads (keeps to trails and roads)", "balanced": "preference: balanced",
                           "shortest": "preference: shortest passable way"}[r["prefer"]])
        if r.get("distance_yards"):
            legend.append(f"about {r['distance_yards']} yards, {r['minutes']['walking']} min on foot"
                          f" / {r['minutes']['mount_60']} min mounted")
        if yards_per_px:                            # a 100-yard scale bar
            bar = 100 / yards_per_px
            if 20 < bar < img.width / 2:
                d.line(((14, img.height - 18), (14 + bar, img.height - 18)), fill=(255, 255, 255), width=4)
                d.text((20 + bar, img.height - 26), "100 yd", fill=(255, 255, 255))
        th = 14 * len(legend) + 10
        d.rectangle((8, 8, 470, 8 + th), fill=(0, 0, 0))
        for i, t in enumerate(legend):
            d.text((14, 12 + 14 * i), t, fill=(255, 255, 255))
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=88)
        return buf.getvalue()

    # ---------------------------------------------------------------- the owner's 圖資 panel (/admin)
    from .admin import local_only
    only = [Depends(local_only)]
    pictures: Dict[Any, bytes] = {}

    def kept(key, make):
        key = (key, nav._stamp)
        if key not in pictures:
            data = make()
            if data is None:
                raise HTTPException(404, "no walking map for that")
            if len(pictures) > 40:
                pictures.clear()
            pictures[key] = data
        return pictures[key]

    @app.get("/api/v1/admin/nav", include_in_schema=False, dependencies=only)
    def nav_status(refresh: bool = False):
        st = nav.status(refresh)
        have = {m["map"] for m in st["maps"]}
        st["zones"] = sorted(({"map_id": m["ui_map_id"], "name": map_name(m["ui_map_id"]) or m.get("name"),
                               "continent": m["instance_id"]}
                              for m in geo.maps().values() if m.get("x_min") is not None and m.get("instance_id") in have
                              and m.get("type") in (3, 6) and os.path.isfile(os.path.join(maps_dir, f"{m['ui_map_id']}.jpg"))),
                             key=lambda z: (z["continent"], z["name"] or ""))
        return st

    @app.get("/api/v1/admin/nav/continent/{continent}.png", include_in_schema=False, dependencies=only)
    def nav_continent(continent: int):
        return Response(kept(("c", continent), lambda: nav.continent_png(continent)), media_type="image/png",
                        headers={"Cache-Control": "no-store"})

    @app.get("/api/v1/admin/nav/zone/{map_id}.jpg", include_in_schema=False, dependencies=only)
    def nav_zone(map_id: int):
        rect = geo.rect(map_id)
        if not rect:
            raise HTTPException(404, "no world rectangle for that map")
        return Response(kept(("z", map_id), lambda: nav.overlay_jpeg(rect, os.path.join(maps_dir, f"{map_id}.jpg"))),
                        media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    return geo
