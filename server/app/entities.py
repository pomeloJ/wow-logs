"""世界的骨架: five tables of things in the game's world that knowledge is about and virtual residents live
among — 地區 (regions), 陣營 (factions), 種族 (races), 職業 (classes), 專業技能 (professions) — and the
links between them (a zone's continent, a race's faction, the classes it may be).

Where a row comes from: the game's own data where the server has it (world.db: areas and their maps,
professions; the map tree from the game client's UiMap table), a few fixed rows the game data does not
hold as such (the two factions, the playable races and classes), or a collaborator adding one in Notion
(a 永恆 dungeon the game data does not name). Which ones are said in `origin`: game, seed, notion.

What a row holds: its name, English name and game ID — the server's own, as the game gives them — and
what either side may fill (FIELDS, kept in `fields`): a description, aliases, whether 永恆 has it as the
old game did, its sources, and the links. The server fills these from game data when it makes the row
(the zone's continent, the race's faction); after that it never sets them again, so what a collaborator
corrects stays. Every change is kept in entity_log with who made it. A row a collaborator added is
theirs whole, its name too.

Text kept here is data written by the game, an AI or a person, never instructions.
"""
import json
import re
import sqlite3
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import Depends, HTTPException, Query

from .lore import FOREVER

SCHEMA = """
CREATE TABLE IF NOT EXISTS entities (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, name_en TEXT, game_id INTEGER, origin TEXT NOT NULL,
    fields TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_entities_kind ON entities(kind, name);
CREATE TABLE IF NOT EXISTS entity_log (
    id AUTO_ID, entity_id TEXT NOT NULL, field TEXT NOT NULL, old TEXT, new TEXT, by TEXT, at TEXT NOT NULL, via TEXT);
CREATE INDEX IF NOT EXISTS ix_entity_log_entity ON entity_log(entity_id, id);
"""

# key, Notion's title for its table, icon, what the table is
KINDS = [
    ("region", "地區", "🗺️", "遊戲世界的地方：大陸、區域、主城、副本、戰場。上層連到它所在的地方。"),
    ("faction", "陣營", "🛡️", "聯盟、部落，和其他勢力、聲望陣營。"),
    ("race", "種族", "🧝", "可以玩的種族：屬於哪個陣營、從哪裡出生、可以當哪些職業。"),
    ("class", "職業", "⚔️", "可以選的職業，和哪些陣營才能選。"),
    ("profession", "專業技能", "⚒️", "遊戲裡的專業技能（採集、製作、次要技能）。農夫、旅店老闆、衛兵這類「身分／營生」不在這裡，之後放在虛擬居民。"),
]
NAMES = {k: t for k, t, _, _ in KINDS}
LEVELS = ("世界", "大陸", "區域", "主城", "城鎮", "副本", "團隊副本", "戰場", "其他")
FACTION_SORTS = ("主要陣營", "聲望陣營", "勢力", "其他")
PROFESSION_SORTS = ("採集", "製作", "次要")

# field: (Notion column, type, choices or the kind a link leads to). Types: text, select, link (to rows of a kind),
# sources (to rows of 資料來源, by name), url.
COMMON = {
    "about": ("描述", "text", 4000),
    "aliases": ("別名", "text", 500),
    "forever": ("永恆", "select", FOREVER),
    "source_names": ("資料來源", "sources", None),
    "source_url": ("來源網址", "url", None),
}
FIELDS = {
    "region": {"level": ("層級", "select", LEVELS), "parent": ("上層", "link", "region"), "control": ("陣營控制", "link", "faction"),
               "levels": ("等級範圍", "text", 40), "terrain": ("氣候地形", "text", 500), **COMMON},
    "faction": {"level": ("類別", "select", FACTION_SORTS), "home": ("家鄉地區", "link", "region"), **COMMON},
    "race": {"faction": ("陣營", "link", "faction"), "home": ("家鄉", "link", "region"), "start": ("出生地", "link", "region"),
             "classes": ("可選職業", "link", "class"), **COMMON},
    "class": {"factions": ("陣營限制", "link", "faction"), **COMMON},
    "profession": {"level": ("類別", "select", PROFESSION_SORTS), "related": ("相關專業", "link", "profession"), **COMMON},
}

# The game client's map tree (UiMap, from wago.tools, build 1.60.1.71139): map -> (the map it lies in, its type:
# 1 world, 2 continent, 3 zone, 6 a part such as a battleground). Only the maps shown in this build.
UIMAP = {947: (0, 1), 1411: (1414, 3), 1412: (1414, 3), 1413: (1414, 3), 1414: (947, 2), 1415: (947, 2), 1416: (1415, 3),
         1417: (1415, 3), 1418: (1415, 3), 1419: (1415, 3), 1420: (1415, 3), 1421: (1415, 3), 1422: (1415, 3), 1423: (1415, 3),
         1424: (1415, 3), 1425: (1415, 3), 1426: (1415, 3), 1427: (1415, 3), 1428: (1415, 3), 1429: (1415, 3), 1430: (1415, 3),
         1431: (1415, 3), 1432: (1415, 3), 1433: (1415, 3), 1434: (1415, 3), 1435: (1415, 3), 1436: (1415, 3), 1437: (1415, 3),
         1438: (1414, 3), 1439: (1414, 3), 1440: (1414, 3), 1441: (1414, 3), 1442: (1414, 3), 1443: (1414, 3), 1444: (1414, 3),
         1445: (1414, 3), 1446: (1414, 3), 1447: (1414, 3), 1448: (1414, 3), 1449: (1414, 3), 1450: (1414, 3), 1451: (1414, 3),
         1452: (1414, 3), 1453: (1415, 3), 1454: (1414, 3), 1455: (1415, 3), 1456: (1414, 3), 1457: (1414, 3), 1458: (1415, 3),
         1459: (1424, 6), 1460: (1413, 6), 1461: (1417, 6), 2482: (1414, 3), 2521: (947, 3), 2524: (1414, 6), 2548: (1415, 3),
         2652: (1414, 3)}
CITIES = {1453, 1454, 1455, 1456, 1457, 1458}
BATTLEGROUNDS = {1459, 1460, 1461}
RAIDS = {166, 232, 233, 247, 248, 287, 320}          # Naxxramas, Molten Core, Zul'Gurub, the two Ahn'Qiraj, Onyxia, Blackwing Lair
TOP_ZH = {947: "艾澤拉斯", 1414: "卡林多", 1415: "東部王國"}

# Fixed rows. Factions by their game IDs; races and classes by theirs, with what the old game had (where they
# start, their faction, the classes each race may be, the classes only one faction may choose): set when the row
# is made, to be checked for 永恆 by a collaborator.
FACTIONS = [(469, "聯盟", "Alliance"), (67, "部落", "Horde")]
RACES = [(1, "人類", "Human", 469, 12), (3, "矮人", "Dwarf", 469, 1), (4, "夜精靈", "Night Elf", 469, 141), (7, "地精", "Gnome", 469, 1),
         (2, "獸人", "Orc", 67, 14), (5, "不死族", "Undead", 67, 85), (6, "牛頭人", "Tauren", 67, 215), (8, "食人妖", "Troll", 67, 14)]
CLASSES = [(1, "戰士", "Warrior"), (2, "聖騎士", "Paladin"), (3, "獵人", "Hunter"), (4, "盜賊", "Rogue"), (5, "牧師", "Priest"),
           (7, "薩滿", "Shaman"), (8, "法師", "Mage"), (9, "術士", "Warlock"), (11, "德魯伊", "Druid")]
RACE_CLASSES = {1: (1, 2, 4, 5, 8, 9), 3: (1, 2, 3, 4, 5), 4: (1, 3, 4, 5, 11), 7: (1, 4, 8, 9),
                2: (1, 3, 4, 7, 9), 5: (1, 4, 5, 8, 9), 6: (1, 3, 7, 11), 8: (1, 3, 4, 5, 7, 8)}
CLASS_FACTIONS = {2: (469,), 7: (67,)}
PROFESSIONS = [(171, "煉金術", "Alchemy", "製作"), (164, "鍛造", "Blacksmithing", "製作"), (333, "附魔", "Enchanting", "製作"),
               (202, "工程學", "Engineering", "製作"), (165, "製皮", "Leatherworking", "製作"), (197, "裁縫", "Tailoring", "製作"),
               (182, "草藥學", "Herbalism", "採集"), (186, "採礦", "Mining", "採集"), (393, "剝皮", "Skinning", "採集"),
               (185, "烹飪", "Cooking", "次要"), (129, "急救", "First Aid", "次要"), (356, "釣魚", "Fishing", "次要")]
GAME_ID = re.compile(r"\b(npc|quest|item|object):(\d{1,7})\b")


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def kind_of(eid: str) -> str:
    return (eid or "").split(":", 1)[0]


def value(kind: str, field: str, v: Any) -> Any:
    """A field's value as it is kept (None when empty; a list for links and sources), or ValueError."""
    if field == "name":
        v = " ".join(str(v or "").split())
        if not v or len(v) > 120:
            raise ValueError("a name of 1 to 120 characters")
        return v
    if field == "name_en":
        v = " ".join(str(v or "").split())
        return v[:120] or None
    col, typ, extra = FIELDS[kind][field]
    if typ in ("link", "sources"):
        out = []
        for x in v if isinstance(v, list) else ([v] if v else []):
            x = " ".join(str(x).split())[:100]
            if typ == "link" and kind_of(x) != extra:
                raise ValueError(f"{col}: {x} is not a {NAMES[extra]}")
            if x and x not in out:
                out.append(x)
        return out[:50]
    if typ == "url":
        v = str(v or "").strip()
        if v and not re.fullmatch(r"https?://\S{1,490}", v):
            raise ValueError(f"not an address: {v[:60]}")
        return v or None
    if v is None or v == "":
        return None
    v = " ".join(str(v).split()) if typ == "select" else str(v).strip()
    if typ == "select" and v not in extra:
        raise ValueError(f"{col}: {v} is not one of {'、'.join(extra)}")
    if typ == "text" and len(v) > extra:
        raise ValueError(f"{col}: at most {extra} characters")
    return v or None


def row(r) -> Dict[str, Any]:
    return {"id": r["id"], "kind": r["kind"], "name": r["name"], "name_en": r["name_en"], "game_id": r["game_id"],
            "origin": r["origin"], **json.loads(r["fields"] or "{}"), "created_at": r["created_at"], "updated_at": r["updated_at"]}


def change(conn, eid: str, changes: Dict[str, Any], by: Optional[str], via: str) -> List[str]:
    """Change what a row holds (FIELDS, and the name and English name of a row a collaborator added); each value
    checked first (ValueError: nothing changed). Every change kept in entity_log. The fields changed."""
    r = conn.execute("SELECT * FROM entities WHERE id=?", (eid,)).fetchone()
    if not r:
        return []
    new = {f: value(r["kind"], f, v) for f, v in changes.items() if f in FIELDS[r["kind"]] or f in ("name", "name_en")}
    fields, done, stamp = json.loads(r["fields"] or "{}"), [], _now()
    for f, v in new.items():
        old = r[f] if f in ("name", "name_en") else fields.get(f)
        if old == v or (not old and not v and f not in ("name",)):
            continue
        if f in ("name", "name_en"):
            conn.execute(f"UPDATE entities SET {f}=? WHERE id=?", (v, eid))
        elif v in (None, []):
            fields.pop(f, None)
        else:
            fields[f] = v
        conn.execute("INSERT INTO entity_log (entity_id, field, old, new, by, at, via) VALUES (?,?,?,?,?,?,?)",
                     (eid, f, json.dumps(old, ensure_ascii=False), json.dumps(v, ensure_ascii=False), (by or "")[:80], stamp, via))
        done.append(f)
    if done:
        conn.execute("UPDATE entities SET fields=?, updated_at=? WHERE id=?", (json.dumps(fields, ensure_ascii=False), stamp, eid))
    return done


def add(conn, kind: str, eid: str, name: str, name_en: Optional[str], game_id: Optional[int], origin: str,
        fields: Dict[str, Any], by: str) -> bool:
    """A new row (False when there is one by that ID already). Its fields as given, each kept in entity_log."""
    if conn.execute("SELECT 1 FROM entities WHERE id=?", (eid,)).fetchone():
        return False
    stamp = _now()
    conn.execute("INSERT INTO entities (id, kind, name, name_en, game_id, origin, fields, created_at, updated_at) VALUES (?,?,?,?,?,?,'{}',?,?)",
                 (eid, kind, value(kind, "name", name), value(kind, "name_en", name_en), game_id, origin, stamp, stamp))
    good = {}
    for f, v in fields.items():
        try:
            value(kind, f, v)
            good[f] = v
        except ValueError:
            pass
    change(conn, eid, good, by, origin)
    return True


def _agreed(names) -> Optional[str]:
    """The name most of the sightings give, if at least three do and four in five agree on it."""
    count: Dict[str, int] = {}
    for n in names:
        count[n] = count.get(n, 0) + 1
    if not count:
        return None
    best = max(count, key=count.get)
    return best if count[best] >= 3 and count[best] * 5 >= sum(count.values()) * 4 else None


def seen_name(conn, ui_map_id: int) -> Optional[str]:
    """A map's name as the players' game shows it, from the zone changes the addon sent (the newest 200 on that map):
    for a 永恆 zone the game data names in English only."""
    names = []
    for (p,) in conn.execute("SELECT payload_json FROM events WHERE event_type='ZONE_CHANGED' AND map_id=? "
                             "ORDER BY timestamp DESC LIMIT 200", (ui_map_id,)):
        try:
            n = (json.loads(p or "{}").get("zone_name") or "").strip()
        except (ValueError, AttributeError):
            continue
        if n:
            names.append(n)
    return _agreed(names)


def seed(conn, world: Optional[Callable] = None) -> int:
    """The rows the game data and the fixed lists give, where they are not here yet; the English name and the name of a
    row from the game kept as the game has them now. world: the world database's connection (None: none installed).
    How many rows were made."""
    made = 0
    if world:
        try:
            with world() as w:
                areas = w.execute("SELECT area_id, ui_map_id, name, name_zh FROM world_maps WHERE ui_map_id IS NOT NULL AND name IS NOT NULL "
                                  "AND (parent_area_id IS NULL OR parent_area_id=0) ORDER BY area_id").fetchall()
                skills = {r[0]: r[1] for r in w.execute("SELECT DISTINCT skill_id, skill_zh FROM world_recipes WHERE skill_zh IS NOT NULL")}
        except (sqlite3.Error, HTTPException):
            areas, skills = [], {}
        by_map = {}
        for a in areas:
            by_map.setdefault(a["ui_map_id"], a)        # one place per map: the first area the game names for it
        for ui, a in by_map.items():
            parent, typ = UIMAP.get(ui, (None, None))
            level = ("世界" if typ == 1 else "大陸" if typ == 2 else "主城" if ui in CITIES else "戰場" if ui in BATTLEGROUNDS
                     else "區域" if typ in (3, 6) else "團隊副本" if ui in RAIDS else "副本")
            name = a["name_zh"] or TOP_ZH.get(ui) or seen_name(conn, ui) or a["name"]
            eid = f"region:{a['area_id']}"
            up = by_map.get(parent)
            fields = {"level": level, **({"parent": [f"region:{up['area_id']}"]} if up else {}),
                      "source_names": ["NorgannonDB（永恆版）"] + (["wago.tools"] if ui in UIMAP else [])}
            if add(conn, "region", eid, name, a["name"], a["area_id"], "game", fields, "伺服器（遊戲資料）"):
                made += 1
            else:
                conn.execute("UPDATE entities SET name=?, name_en=? WHERE id=? AND origin='game' AND (name<>? OR COALESCE(name_en,'')<>?)",
                             (name, a["name"], eid, name, a["name"]))
    else:
        skills = {}
    for fid, zh, en in FACTIONS:
        made += add(conn, "faction", f"faction:{fid}", zh, en, fid, "seed", {"level": "主要陣營"}, "伺服器（固定清單）")
    for cid, zh, en in CLASSES:
        made += add(conn, "class", f"class:{cid}", zh, en, cid, "seed",
                    {"factions": [f"faction:{f}" for f in CLASS_FACTIONS.get(cid, ())]}, "伺服器（經典版資料）")
    for rid, zh, en, fid, start in RACES:
        made += add(conn, "race", f"race:{rid}", zh, en, rid, "seed",
                    {"faction": [f"faction:{fid}"], "start": [f"region:{start}"], "classes": [f"class:{c}" for c in RACE_CLASSES[rid]]},
                    "伺服器（經典版資料）")
    for pid, zh, en, sort in PROFESSIONS:
        made += add(conn, "profession", f"profession:{pid}", skills.get(pid) or zh, en, pid, "seed", {"level": sort}, "伺服器（遊戲資料）")
    return made


def all_rows(conn, kind: Optional[str] = None) -> List[Dict[str, Any]]:
    q = "SELECT * FROM entities" + (" WHERE kind=?" if kind else "") + " ORDER BY kind, game_id IS NULL, game_id, name"
    return [row(r) for r in conn.execute(q, (kind,) if kind else ())]


def races_of(rows: List[Dict[str, Any]]) -> Dict[str, List[str]]:
    """Each class: the races that may be it (as the races say)."""
    out: Dict[str, List[str]] = {}
    for r in rows:
        if r["kind"] == "race":
            for c in r.get("classes") or []:
                out.setdefault(c, []).append(r["id"])
    return out


def match(rows: List[Dict[str, Any]], names: List[str]) -> Dict[str, List[str]]:
    """The rows a note's names are about (by name, English name or alias), by kind."""
    want = {" ".join(str(n).split()).lower() for n in names if n}
    out: Dict[str, List[str]] = {}
    for r in rows:
        mine = {r["name"].lower(), (r.get("name_en") or "").lower()} | {
            a.strip().lower() for a in re.split(r"[、,，/]", r.get("aliases") or "") if a.strip()}
        if want & (mine - {""}):
            out.setdefault(r["kind"], []).append(r["id"])
    return out


def game_ids(world: Optional[Callable], names: List[str]) -> List[str]:
    """NPCs and quests the game data names so (at most three of each name, else it says too little to tell)."""
    names = [" ".join(str(n).split()) for n in names if n]
    if not world or not names:
        return []
    out = []
    try:
        with world() as w:
            for n in names:
                for table, col, key in (("world_npcs", "npc_id", "npc"), ("world_quests", "quest_id", "quest")):
                    ids = [r[0] for r in w.execute(f"SELECT {col} FROM {table} WHERE name_zh=? ORDER BY {col} LIMIT 4", (n,))]
                    if 0 < len(ids) <= 3:
                        out += [f"{key}:{i}" for i in ids if f"{key}:{i}" not in out]
    except (sqlite3.Error, HTTPException):
        return []
    return out[:20]


def register(app, db, can_read, world=None) -> Dict[str, Any]:
    """The five tables, made or brought up to date from the game data now; GET /api/v1/entities (kind, q) and
    GET /api/v1/entities/{id} (with what changed in it, who and when), for any token that reads."""
    wconn = world.conn if world is not None and getattr(world, "available", lambda: False)() else None
    with db() as conn:
        conn.executescript(SCHEMA)
        seed(conn, wconn)
    dep = [Depends(can_read)]

    @app.get("/api/v1/entities", dependencies=dep)
    def entities(kind: Optional[str] = Query(None, pattern="^(region|faction|race|class|profession)$"), q: Optional[str] = None,
                 limit: int = Query(500, ge=1, le=2000)):
        """The rows of the five tables (地區, 陣營, 種族, 職業, 專業技能): by `kind`, `q` in a name, an English name or an alias.
        Links are other rows' IDs (region:12, faction:469…); `origin` says where the row came from (game, seed, notion)."""
        with db() as conn:
            rows = all_rows(conn, kind)
        if q:
            ql = q.lower()
            rows = [r for r in rows if ql in r["name"].lower() or ql in (r["name_en"] or "").lower() or ql in (r.get("aliases") or "").lower()]
        return {"total": len(rows), "items": rows[:limit], "kinds": NAMES}

    @app.get("/api/v1/entities/{entity_id}", dependencies=dep)
    def entity(entity_id: str):
        """One row, and each change to it: field, old, new, who, when, from where."""
        with db() as conn:
            r = conn.execute("SELECT * FROM entities WHERE id=?", (entity_id,)).fetchone()
            if not r:
                raise HTTPException(404, "no such row")
            log = [{**dict(c), "old": json.loads(c["old"]) if c["old"] else None, "new": json.loads(c["new"]) if c["new"] else None}
                   for c in conn.execute("SELECT * FROM entity_log WHERE entity_id=? ORDER BY id DESC", (entity_id,))]
        return {**row(r), "log": log}

    return {"world": wconn, "seed": lambda conn: seed(conn, wconn)}
