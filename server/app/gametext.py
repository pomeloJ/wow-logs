"""遊戲內文字: what the game's own people say and write, as players' addons saw it — an NPC's lines (say, yell,
emote), what its dialog window says, a quest's text when it is offered, asked about, handed in and as the log
tells it, books and plaques, and the title under an NPC's name (＜旅店老闆＞). Each text is kept once, with who
says it (the NPC, by game ID and name), which quest it belongs to, where it was seen, when first and last and how
many times. It is the surest source for what a place's people would say: virtual residents and the collaborator
search it; the world's quest and NPC pages fill from it what the game data lacks (a quest's text, an NPC's title).

It is built from the events table (NPC_SPEECH, QUEST_ACCEPTED, NPC_INTERACTION and the addon's GAME_TEXT), once
each, as they arrive and, at start, for those not yet read. A player's own name in a text is put back as the
game writes it ($N), so no one's character is in it."""
import json
import re
from typing import Any, Dict, Iterable, List, Optional

from fastapi import Depends, Query
from . import dbconn

SCHEMA = """
CREATE TABLE IF NOT EXISTS game_texts (
    id AUTO_ID, kind TEXT NOT NULL, how TEXT, src TEXT NOT NULL, npc_id INTEGER, speaker TEXT,
    quest_id INTEGER, quest_name TEXT, item TEXT, page INTEGER, text TEXT NOT NULL,
    map_id INTEGER, zone TEXT, subzone TEXT, first_at TEXT NOT NULL, last_at TEXT NOT NULL, times INTEGER NOT NULL DEFAULT 1,
    UNIQUE (kind, src, text));
CREATE INDEX IF NOT EXISTS ix_game_texts_npc ON game_texts(npc_id);
CREATE INDEX IF NOT EXISTS ix_game_texts_quest ON game_texts(quest_id);
CREATE TABLE IF NOT EXISTS game_text_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

# kind: what sort of text, with its name in Chinese for whoever reads it
KINDS = {
    "speech": "NPC 說的話",            # say, yell, emote, whisper (how)
    "gossip": "對話視窗",              # an NPC's dialog window
    "greeting": "任務問候",            # an NPC with several quests: what it says before the list
    "quest_detail": "任務說明",        # a quest as it is offered
    "quest_log": "任務日誌",           # a quest as the log tells it once taken (description and objectives)
    "quest_progress": "任務進行中",    # asked about before it is done
    "quest_reward": "交任務",          # what is said on handing it in
    "book": "書本與牌匾",
    "title": "NPC 頭銜",
}
TYPES = ("NPC_SPEECH", "QUEST_ACCEPTED", "NPC_INTERACTION", "GAME_TEXT")
CAP = 4000                              # the longest text kept (a book's page is under this)


def ensure(conn) -> None:
    conn.executescript(SCHEMA)


def _clean(t: Any) -> Optional[str]:
    if not isinstance(t, str):
        return None
    t = re.sub(r"[ \t]+", " ", t.replace("\r\n", "\n").replace("\r", "\n"))
    t = re.sub(r"\n{3,}", "\n\n", t).strip()
    return t[:CAP] or None


def _names(conn) -> List[str]:
    """Players' characters' names, longest first (so 亞克斯迪 goes before 亞克)."""
    out = set()
    for r in conn.execute("SELECT name, full_name FROM characters"):
        for n in (r["name"], r["full_name"]):
            if isinstance(n, str) and len(n.strip()) >= 2:
                out.add(n.strip())
    return sorted(out, key=len, reverse=True)


def _unname(text: str, names: Iterable[str]) -> str:
    for n in names:
        if n in text:
            text = text.replace(n, "$N")
    return text


def _npc(p: Dict[str, Any]):
    i = p.get("npc_id")
    return i if isinstance(i, int) and i > 0 else None


def _rows(ev_type: str, p: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The texts one event carries."""
    out: List[Dict[str, Any]] = []
    where = {"map_id": p.get("map_id") if isinstance(p.get("map_id"), int) else None,
             "zone": p.get("zone_name") if isinstance(p.get("zone_name"), str) else None,
             "subzone": p.get("subzone") if isinstance(p.get("subzone"), str) and p.get("subzone") else None}
    npc, speaker = _npc(p), p.get("speaker") or p.get("npc_name")
    speaker = speaker if isinstance(speaker, str) and speaker else None
    q = p.get("quest_id") if isinstance(p.get("quest_id"), int) else None
    qn = p.get("quest_name") if isinstance(p.get("quest_name"), str) else None

    def add(kind, text, **kw):
        text = _clean(text)
        if text:
            out.append({"kind": kind, "text": text, "npc_id": npc, "speaker": speaker, "quest_id": q, "quest_name": qn,
                        **where, **kw})

    if ev_type == "NPC_SPEECH":
        add("speech", p.get("text"), how=p.get("kind") if isinstance(p.get("kind"), str) else None)
    elif ev_type == "QUEST_ACCEPTED" and q:
        npc, speaker = None, None
        text = "\n\n".join(x for x in (_clean(p.get("description")), _clean(p.get("objectives_text"))) if x)
        add("quest_log", text)
    elif ev_type == "NPC_INTERACTION":
        add("title", p.get("sub_name"))
    elif ev_type == "GAME_TEXT":
        kind = p.get("kind")
        if kind in ("say", "yell", "emote", "whisper", "party", "boss_emote", "boss_whisper"):
            add("speech", p.get("text"), how=kind)
        elif kind in KINDS and kind != "speech":
            if kind == "book":
                npc, speaker = None, None
                item = p.get("item") if isinstance(p.get("item"), str) and p.get("item") else None
                page = p.get("page") if isinstance(p.get("page"), int) else None
                add("book", p.get("text"), item=item, page=page)
            else:
                add(kind, p.get("text"))
            if kind != "title" and _clean(p.get("sub_name")):
                add("title", p.get("sub_name"))
    return out


def _src(r: Dict[str, Any]) -> str:
    if r["kind"] == "book":
        return "book:" + (r.get("item") or "?") + ":" + str(r.get("page") or 1)
    if r["kind"].startswith("quest_"):
        return f"quest:{r['quest_id']}" if r.get("quest_id") else "npc:" + str(r.get("npc_id") or r.get("speaker") or "?")
    return f"npc:{r['npc_id']}" if r.get("npc_id") else "name:" + (r.get("speaker") or "?")


def take(conn, ev_type: str, payload: Dict[str, Any], at: str, names: Optional[List[str]] = None) -> int:
    """Keep the texts of one event; how many were new."""
    names = names if names is not None else _names(conn)
    if isinstance(payload.get("target"), str) and len(payload["target"]) >= 2:
        names = [payload["target"], *names]
    new = 0
    for r in _rows(ev_type, payload):
        r["text"] = _unname(r["text"], names)
        src = _src(r)
        hit = conn.execute("SELECT id, first_at, last_at, npc_id FROM game_texts WHERE kind=? AND src=? AND text=?",
                           (r["kind"], src, r["text"])).fetchone()
        if hit:
            conn.execute("UPDATE game_texts SET times=times+1, first_at=CASE WHEN first_at<? THEN first_at ELSE ? END, "
                         "last_at=CASE WHEN last_at>? THEN last_at ELSE ? END, "
                         "npc_id=COALESCE(npc_id, ?), speaker=COALESCE(speaker, ?), subzone=COALESCE(subzone, ?), "
                         "zone=COALESCE(zone, ?), map_id=COALESCE(map_id, ?), quest_name=COALESCE(quest_name, ?) WHERE id=?",
                         (at, at, at, at, r.get("npc_id"), r.get("speaker"), r.get("subzone"), r.get("zone"), r.get("map_id"),
                          r.get("quest_name"), hit[0]))
            continue
        conn.execute("INSERT INTO game_texts (kind, how, src, npc_id, speaker, quest_id, quest_name, item, page, text, map_id, "
                     "zone, subzone, first_at, last_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (r["kind"], r.get("how"), src, r.get("npc_id"), r.get("speaker"), r.get("quest_id"), r.get("quest_name"),
                      r.get("item"), r.get("page"), r["text"], r.get("map_id"), r.get("zone"), r.get("subzone"), at, at))
        new += 1
    return new


def catch_up(conn, limit: Optional[int] = None) -> int:
    """Read the events not read yet (by the order they came in, events.seq); how many texts were new."""
    row = conn.execute("SELECT value FROM game_text_state WHERE key='last_event'").fetchone()
    last = int(row[0]) if row else 0
    sql = ("SELECT seq, event_type, timestamp, payload_json FROM events WHERE seq>? AND event_type IN (%s) ORDER BY seq"
           % ",".join("?" * len(TYPES)))
    args: List[Any] = [last, *TYPES]
    if limit:
        sql += " LIMIT ?"
        args.append(limit)
    rows = conn.execute(sql, args).fetchall()
    top = conn.execute("SELECT MAX(seq) FROM events").fetchone()[0] or 0
    new, names = 0, None
    for r in rows:
        try:
            p = json.loads(r[3])
        except ValueError:
            continue
        if not isinstance(p, dict):
            continue
        names = names if names is not None else _names(conn)
        new += take(conn, r[1], p, r[2], names)
    mark = rows[-1][0] if (limit and len(rows) == limit) else top
    if mark != last:
        conn.execute("INSERT INTO game_text_state (key, value) VALUES ('last_event', ?) "
                     "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (str(mark),))
    return new


def _out(r) -> Dict[str, Any]:
    d = {k: r[k] for k in ("id", "kind", "how", "npc_id", "speaker", "quest_id", "quest_name", "item", "page", "text",
                           "map_id", "zone", "subzone", "first_at", "last_at", "times") if r[k] is not None}
    d["kind_name"] = KINDS.get(r["kind"], r["kind"])
    return d


def for_quest(conn, quest_id: int) -> Dict[str, Any]:
    """A quest's texts as players saw them: {kind: text}, the one seen most for each kind."""
    out: Dict[str, Any] = {}
    if not dbconn.has_table(conn, "game_texts"):          # a database the store was never made in
        return out
    rows = conn.execute("SELECT kind, text FROM game_texts WHERE quest_id=? AND kind LIKE 'quest_%' "
                        "ORDER BY times DESC, last_at DESC", (quest_id,)).fetchall()
    for r in rows:
        out.setdefault(r[0], r[1])
    return out


def for_npc(conn, npc_id: int, limit: int = 50) -> Dict[str, Any]:
    """An NPC's title and what it says, as players saw them."""
    if not dbconn.has_table(conn, "game_texts"):
        return {"title": None, "said": []}
    rows = conn.execute("SELECT * FROM game_texts WHERE npc_id=? AND kind!='title' ORDER BY times DESC, last_at DESC LIMIT ?",
                        (npc_id, limit)).fetchall()
    title = conn.execute("SELECT text FROM game_texts WHERE npc_id=? AND kind='title' ORDER BY times DESC, last_at DESC LIMIT 1",
                         (npc_id,)).fetchone()
    return {"title": title[0] if title else None, "said": [_out(r) for r in rows]}


def register(app, db, can_read) -> Dict[str, Any]:
    """GET /api/v1/gametext (search) and /api/v1/gametext/summary, for any token that reads."""
    with db() as conn:
        ensure(conn)
        catch_up(conn)
    dep = [Depends(can_read)]

    @app.get("/api/v1/gametext", dependencies=dep)
    def search(q: Optional[str] = Query(None, max_length=100), kind: Optional[str] = Query(None, pattern="^(" + "|".join(KINDS) + ")$"),
               npc_id: Optional[int] = None, quest_id: Optional[int] = None, zone: Optional[str] = Query(None, max_length=60),
               limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)):
        """遊戲內文字: what the game's people say and write, as players saw it. `q` in the text or who says it; `kind`
        (speech 說的話, gossip 對話視窗, greeting, quest_detail, quest_log, quest_progress, quest_reward 交任務, book 書本,
        title 頭銜); an NPC or quest by game ID; `zone` (or subzone) by name."""
        where, args = [], []
        if q:
            like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            where.append("(text LIKE ? ESCAPE '\\' OR speaker LIKE ? ESCAPE '\\' OR quest_name LIKE ? ESCAPE '\\' "
                         "OR item LIKE ? ESCAPE '\\')")
            args += [like] * 4
        for col, v in (("kind", kind), ("npc_id", npc_id), ("quest_id", quest_id)):
            if v is not None:
                where.append(f"{col}=?")
                args.append(v)
        if zone:
            where.append("(zone=? OR subzone=?)")
            args += [zone, zone]
        sql = " FROM game_texts" + (" WHERE " + " AND ".join(where) if where else "")
        with db() as conn:
            total = conn.execute("SELECT COUNT(*)" + sql, args).fetchone()[0]
            rows = conn.execute("SELECT *" + sql + " ORDER BY last_at DESC, id DESC LIMIT ? OFFSET ?",
                                args + [limit, offset]).fetchall()
        return {"total": total, "items": [_out(r) for r in rows]}

    @app.get("/api/v1/gametext/summary", dependencies=dep)
    def summary():
        """How many texts of each kind, how many NPCs and quests they come from, and the zones with the most."""
        with db() as conn:
            kinds = {r[0]: r[1] for r in conn.execute("SELECT kind, COUNT(*) FROM game_texts GROUP BY kind")}
            npcs = conn.execute("SELECT COUNT(DISTINCT npc_id) FROM game_texts WHERE npc_id IS NOT NULL").fetchone()[0]
            quests = conn.execute("SELECT COUNT(DISTINCT quest_id) FROM game_texts WHERE quest_id IS NOT NULL").fetchone()[0]
            zones = conn.execute("SELECT zone, COUNT(*) FROM game_texts WHERE zone IS NOT NULL GROUP BY zone "
                                 "ORDER BY 2 DESC LIMIT 20").fetchall()
        return {"total": sum(kinds.values()), "kinds": {k: {"name": KINDS.get(k, k), "count": v} for k, v in kinds.items()},
                "npcs": npcs, "quests": quests, "zones": [{"zone": z, "count": n} for z, n in zones]}

    return {"catch_up": catch_up, "for_quest": for_quest, "for_npc": for_npc}
