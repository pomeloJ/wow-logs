"""Paths NPCs walk, from the open-source server databases, into an existing world database.

Guards, couriers, caravans and escorted NPCs keep to the roads, so the long paths they walk in
the server emulators' databases trace much of the road network; routes prefer them (see
server/app/terrain.py). Two sources, either or both:

  * cMaNGOS classic-db (GPL-2.0): its full dump, Full_DB/ClassicDB_1_12_1_*.sql.gz, tables
    creature_movement (per spawn), creature_movement_template (per kind of NPC) and
    script_waypoint (escorts). Flying NPCs (InhabitType without ground) are left out.
  * AzerothCore (GPL-2.0, 3.3.5a, the old continents are the same land): the folder
    data/sql/base/db_world with creature.sql, creature_addon.sql, creature_template_addon.sql,
    waypoint_data.sql, waypoints.sql and script_waypoint.sql.

Only the two old continents (0 Eastern Kingdoms, 1 Kalimdor) are kept, in world yards. A path
must be long (300 yards or more) and reach out (200 yards or more from end to end of its
extent): a mob pacing round its camp is not a road. A step longer than 120 yards is a flight or
a teleport and drops the path. The same path walked by several NPCs, or in both sources, is kept
once. One table, `world_npc_paths`, replaced on every run.

    python -m world_importer npcpaths --cmangos ClassicDB_1_12_1_z2815.sql.gz --azerothcore <db_world folder> --out worlddata/world.db
"""
import gzip
import json
import math
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

SCHEMA = """
CREATE TABLE IF NOT EXISTS world_npc_paths (
  id INTEGER PRIMARY KEY, source TEXT NOT NULL, kind TEXT, npc_id INTEGER, continent INTEGER NOT NULL,
  length REAL, points TEXT NOT NULL, imported_at TEXT);
CREATE INDEX IF NOT EXISTS world_npc_paths_continent ON world_npc_paths (continent);
"""
MIN_LENGTH, MIN_REACH, MAX_STEP = 300.0, 200.0, 120.0


def rows(values: str) -> Iterator[List[str]]:
    """The tuples of a MySQL `VALUES (...),(...)` list, as strings."""
    i, n = 0, len(values)
    while i < n:
        if values[i] != "(":
            i += 1
            continue
        i += 1
        row: List[str] = []
        cur: List[str] = []
        quoted = False
        while i < n:
            c = values[i]
            if quoted:
                if c == "\\":
                    cur.append(values[i + 1])
                    i += 2
                    continue
                if c == "'":
                    if i + 1 < n and values[i + 1] == "'":
                        cur.append("'")
                        i += 2
                        continue
                    quoted = False
                else:
                    cur.append(c)
            elif c == "'":
                quoted = True
            elif c == ",":
                row.append("".join(cur))
                cur = []
            elif c == ")":
                row.append("".join(cur))
                i += 1
                break
            else:
                cur.append(c)
            i += 1
        yield row


def tables(text: str, want: set) -> Dict[str, List[Dict[str, str]]]:
    """Rows of the wanted tables in a SQL dump, as dicts by column name."""
    cols: Dict[str, List[str]] = {}
    for m in re.finditer(r"CREATE TABLE `(\w+)` \((.*?)\n\)", text, re.S):
        if m.group(1) in want:
            cols[m.group(1)] = re.findall(r"^\s*`(\w+)`", m.group(2), re.M)
    out: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for m in re.finditer(r"INSERT INTO `(\w+)` (?:\([^)]*\) )?VALUES", text):
        t = m.group(1)
        if t not in want or t not in cols:
            continue
        end = text.find(";\n", m.end())
        out[t] += [dict(zip(cols[t], r)) for r in rows(text[m.end():end if end > 0 else len(text)])]
    return out


def keep(points: List[Tuple[float, float]]) -> bool:
    if len(points) < 2:
        return False
    steps = [math.dist(a, b) for a, b in zip(points, points[1:])]
    if max(steps) > MAX_STEP or sum(steps) < MIN_LENGTH:
        return False
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return math.hypot(max(xs) - min(xs), max(ys) - min(ys)) >= MIN_REACH


def cmangos(path: Path) -> List[Tuple[str, int, int, List[Tuple[float, float]]]]:
    with gzip.open(path, "rt", encoding="utf-8", errors="replace") if path.suffix == ".gz" else open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    t = tables(text, {"creature", "creature_template", "creature_movement", "creature_movement_template", "script_waypoint"})
    inhabit = {int(r["Entry"]): int(r["InhabitType"]) for r in t["creature_template"]}
    spawn: Dict[int, Tuple[int, int]] = {}
    maps_of: Dict[int, Counter] = defaultdict(Counter)
    for r in t["creature"]:
        spawn[int(r["guid"])] = (int(r["id"]), int(r["map"]))
        maps_of[int(r["id"])][int(r["map"])] += 1
    group: Dict[tuple, list] = defaultdict(list)
    for r in t["creature_movement"]:
        group[("patrol", int(r["Id"]))].append((int(r["Point"]), float(r["PositionX"]), float(r["PositionY"])))
    for name, kind in (("creature_movement_template", "patrol"), ("script_waypoint", "escort")):
        for r in t[name]:
            group[(kind, int(r["Entry"]), int(r["PathId"]))].append((int(r["Point"]), float(r["PositionX"]), float(r["PositionY"])))
    out = []
    for key, pts in group.items():
        if len(key) == 2:                       # per spawn
            if key[1] not in spawn:
                continue
            entry, mp = spawn[key[1]]
        else:                                   # per kind of NPC: only when it lives on one map
            entry, c = key[1], maps_of.get(key[1])
            if not c or len(c) != 1:
                continue
            mp = next(iter(c))
        if not inhabit.get(entry, 3) & 1:
            continue
        out.append((key[0], entry, mp, [p[1:] for p in sorted(pts)]))
    return out


def azerothcore(folder: Path) -> List[Tuple[str, int, int, List[Tuple[float, float]]]]:
    def read(name: str, want: str) -> List[Dict[str, str]]:
        p = folder / f"{name}.sql"
        return tables(p.read_text(encoding="utf-8", errors="replace"), {want})[want] if p.is_file() else []
    spawn: Dict[int, Tuple[int, int]] = {}
    maps_of: Dict[int, Counter] = defaultdict(Counter)
    for r in read("creature", "creature"):
        spawn[int(r["guid"])] = (int(r["id1"]), int(r["map"]))
        maps_of[int(r["id1"])][int(r["map"])] += 1
    owner: Dict[int, Tuple[int, int]] = {}
    for r in read("creature_addon", "creature_addon"):
        if int(r["path_id"] or 0) and int(r["guid"]) in spawn:
            owner[int(r["path_id"])] = spawn[int(r["guid"])]
    for r in read("creature_template_addon", "creature_template_addon"):
        c = maps_of.get(int(r["entry"]))
        if int(r["path_id"] or 0) and c and len(c) == 1:
            owner.setdefault(int(r["path_id"]), (int(r["entry"]), next(iter(c))))
    group: Dict[tuple, list] = defaultdict(list)
    for r in read("waypoint_data", "waypoint_data"):
        group[("patrol", int(r["id"]))].append((int(r["point"]), float(r["position_x"]), float(r["position_y"])))
    for name, kind, px in (("waypoints", "patrol", "position"), ("script_waypoint", "escort", "location")):
        for r in read(name, name):
            group[(kind, -int(r["entry"]))].append((int(r["pointid"]), float(r[px + "_x"]), float(r[px + "_y"])))
    out = []
    for (kind, k), pts in group.items():
        if k > 0:                               # waypoint_data: its owner, or by custom path id = guid * 10
            who = owner.get(k) or spawn.get(k // 10)
            if not who:
                continue
            entry, mp = who
        else:                                   # by kind of NPC
            entry, c = -k, maps_of.get(-k)
            if not c or len(c) != 1:
                continue
            mp = next(iter(c))
        out.append((kind, entry, mp, [p[1:] for p in sorted(pts)]))
    return out


def run(out: Path, cmangos_dump: Optional[Path], azerothcore_dir: Optional[Path]) -> Dict[str, int]:
    found: List[Tuple[str, str, int, int, List[Tuple[float, float]]]] = []
    if cmangos_dump:
        found += [("cmangos", *p) for p in cmangos(cmangos_dump)]
    if azerothcore_dir:
        found += [("azerothcore", *p) for p in azerothcore(azerothcore_dir)]
    seen, rows_out = set(), []
    for source, kind, entry, mp, pts in found:
        if mp not in (0, 1) or not keep(pts):
            continue
        pts = [(round(x, 1), round(y, 1)) for x, y in pts]
        sig = (mp, tuple((round(x / 5), round(y / 5)) for x, y in pts))
        if sig in seen:
            continue
        seen.add(sig)
        rows_out.append((source, kind, entry, mp, round(sum(math.dist(a, b) for a, b in zip(pts, pts[1:])), 1),
                         json.dumps(pts, separators=(",", ":"))))
    if not rows_out:
        raise ValueError("no NPC paths found in the given sources")
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = sqlite3.connect(str(out))
    try:
        conn.executescript(SCHEMA)
        with conn:
            conn.execute("DELETE FROM world_npc_paths")
            conn.executemany("INSERT INTO world_npc_paths (source, kind, npc_id, continent, length, points, imported_at) "
                             "VALUES (?,?,?,?,?,?,?)", [r + (now,) for r in rows_out])
    finally:
        conn.close()
    count = Counter(r[0] for r in rows_out)
    return {"paths": len(rows_out), **count, "km": round(sum(r[4] for r in rows_out) / 1000)}
