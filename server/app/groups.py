"""Group sessions: one party or raid from joining to leaving, with its own share page.

A session is derived from the GROUP_JOINED / GROUP_LEFT events the addon records. Each one
gets a short random token; `/party/<token>` shows that session alone (who was there, what
was killed and looted, the route) to anyone holding the link. The link exposes nothing
outside the session's time window and never any chat.
"""
import json
import logging
import os
import secrets
import sqlite3
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from fastapi import Depends, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

from . import combat
from . import dbconn

log = logging.getLogger(__name__)

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
# Older addon versions recorded every roll for group loot as a pick-up, named after the roll
# window's link instead of the item. Those records are left out wherever loot is counted.
ROLL_LINES = ("戰利品", "Loot")
HIDDEN = ("LOCATION_SAMPLE", "CHAT_MESSAGE", "MAP_SCREENSHOT", "PARTY_POSITIONS", "GROUP_METER", "PARTY_LOOT",
          "GROUP_ENCOUNTER", "THREAT", "TRADE_COMPLETED", "QUEST_PROGRESS", "PET_SUMMONED", "TERRAIN")
LOOKS = ("race", "sex")             # what a member looks like, from addon 0.4.3 on
HIGHLIGHTS = ("LEVEL_UP", "ACHIEVEMENT_EARNED", "PLAYER_DIED", "PARTY_MEMBER_DIED", "GROUP_MEMBER_LEVEL_UP",
              "INSTANCE_ENTERED", "ENCOUNTER_END")
LOGIN_LEAVE = 10                   # s: a group said to be left this soon after a log-in was left before it
SOLO_GAP = 60 * 60 * 1000          # ms with nothing recorded after which a stretch of playing alone is over
SOLO_SHORTEST = 60 * 1000          # shorter than this is not worth a page (or a part)
FIELD_GAP = 20 * 60 * 1000         # in a group session, a pause in the fighting this long starts another part
SOLO_PART_GAP = 10 * 60 * 1000     # alone, a pause this long does
ZONE_STAY = 10                     # minutes: alone, a part is cut where the character went on to another zone this long
RANK_NAMES = {"elite": "精英", "rare_elite": "稀有精英", "boss": "首領", "rare": "稀有"}


def _device_is(device: Any) -> str:
    """The SQL for "from this computer" (device_id), None being the records that name none."""
    return "device_id IS NULL" if device is None else "device_id=?"


def _device(device: Any) -> tuple:
    return () if device is None else (device,)


def _dt(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)


def _ms(ts: str) -> int:
    return int(_dt(ts).timestamp() * 1000)


def level_at(conn, character_id: str, ts: str, now: Optional[int] = None) -> Optional[int]:
    """The character's level at `ts`, not today's: the last level the game told (a login or reload, a level-up) at or
    before it; else one below the first level-up after it, or the level the next login found; else `now`."""
    told = "event_type IN ('SESSION_START','LEVEL_UP') AND character_id=? AND payload_json LIKE '%\"level\"%'"
    queries = ((f"SELECT event_type, payload_json FROM events WHERE {told} AND timestamp<=? "
                "ORDER BY timestamp DESC, event_id DESC LIMIT 1", False),
               (f"SELECT event_type, payload_json FROM events WHERE {told} AND timestamp>? "
                "ORDER BY timestamp, event_id LIMIT 1", True))
    for sql, later in queries:
        row = conn.execute(sql, (character_id, ts)).fetchone()
        if not row:
            continue
        try:
            lv = int(json.loads(row["payload_json"]).get("level") or 0)
        except (ValueError, TypeError, AttributeError):
            continue
        if lv:
            return lv - 1 if later and row["event_type"] == "LEVEL_UP" else lv
    return now


def _amounts(table: Any) -> List[Any]:
    """(name, number) pairs of a table that came from outside."""
    if not isinstance(table, dict):
        return []
    return [(k, v) for k, v in table.items() if isinstance(v, (int, float)) and not isinstance(v, bool)]


def register(app, db, can_read, activity: Callable, maps_dir: str, world=None, shots=None,
             can_write=None, claim=None) -> Dict[str, Callable]:
    with db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS group_shares (group_id TEXT PRIMARY KEY, "
                     "character_id TEXT NOT NULL, token TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL)")

    def sessions(conn, character_id: str) -> List[Dict[str, Any]]:
        rows = conn.execute(
            "SELECT event_type, timestamp, payload_json, device_id FROM events WHERE character_id=? AND "
            "event_type IN ('GROUP_JOINED','GROUP_MEMBER_JOINED','GROUP_MEMBER_LEFT','GROUP_MEMBER_LEVEL_UP',"
            "'GROUP_LEFT','PET_SUMMONED','SESSION_START') "
            "ORDER BY timestamp, event_id", (character_id,)).fetchall()
        last = conn.execute("SELECT MAX(timestamp) t FROM events WHERE character_id=?",
                            (character_id,)).fetchone()["t"]
        out: List[Dict[str, Any]] = []
        by_id: Dict[str, Dict[str, Any]] = {}
        login: Dict[Any, str] = {}                    # computer -> its latest log-in
        for r in rows:
            if r["event_type"] == "SESSION_START":
                login[r["device_id"]] = r["timestamp"]
                continue
            p = json.loads(r["payload_json"])
            gid = p.get("group_id")
            if not isinstance(gid, str):
                continue
            if r["event_type"] == "GROUP_JOINED":
                if gid in by_id:
                    continue
                s = {"group_id": gid, "character_id": character_id, "started_at": r["timestamp"],
                     "ended_at": None, "ongoing": True, "raid": bool(p.get("raid")), "_device": r["device_id"],
                     "leader": bool(p.get("leader")), "zone_name": p.get("zone_name"),
                     "members": {}}
                for m in p.get("members") or []:
                    if isinstance(m, dict) and m.get("name"):
                        s["members"][m["name"]] = {"name": m["name"], "class": m.get("class"),
                                                   "level": m.get("level"), "left": False,
                                                   "spans": [[r["timestamp"], None]],
                                                   **{k: m[k] for k in LOOKS if m.get(k)}}
                        if isinstance(m.get("pet"), dict) and m["pet"].get("name"):
                            s["members"][m["name"]]["pet"] = {"name": m["pet"]["name"], "family": m["pet"].get("family")}
                by_id[gid] = s
                out.append(s)
                continue
            s = by_id.get(gid)
            if not s:
                continue
            if r["event_type"] == "GROUP_MEMBER_JOINED" and p.get("name"):
                # `spans`: when each member was in the group, [joined, left or None], one per stay
                m = s["members"].get(p["name"])
                if m and p.get("update"):           # sent again when a far-away member's level becomes known
                    m["level"] = p.get("level") or m["level"]
                    m.update({k: p[k] for k in LOOKS if p.get(k)})
                    continue
                if m is None:
                    m = s["members"][p["name"]] = {"name": p["name"], "spans": []}
                m.update({"class": p.get("class") or m.get("class"), "level": p.get("level") or m.get("level"),
                          "left": False, **{k: p[k] for k in LOOKS if p.get(k)}})
                if not m["spans"] or m["spans"][-1][1] is not None:
                    m["spans"].append([r["timestamp"], None])
            elif r["event_type"] == "GROUP_MEMBER_LEFT" and p.get("name") in s["members"]:
                m = s["members"][p["name"]]
                m["left"] = True
                if m["spans"] and m["spans"][-1][1] is None:
                    m["spans"][-1][1] = r["timestamp"]
            elif r["event_type"] == "GROUP_MEMBER_LEVEL_UP" and p.get("name") in s["members"]:
                s["members"][p["name"]]["level"] = p.get("level")      # show the level they ended on
            elif r["event_type"] == "PET_SUMMONED" and p.get("pet_name"):
                pet = {"name": p["pet_name"], "family": p.get("family")}
                if p.get("mine"):
                    s["my_pet"] = pet                       # the recorder's own: the last one called
                elif p.get("owner") in s["members"]:
                    s["members"][p["owner"]]["pet"] = pet
            elif r["event_type"] == "GROUP_LEFT":
                s["ended_at"], s["ongoing"] = r["timestamp"], False
                at = login.get(r["device_id"])
                if at and 0 <= (_dt(r["timestamp"]) - _dt(at)).total_seconds() <= LOGIN_LEAVE:
                    s["_login"] = at                  # told at the next log-in on that computer: the group ended before

        def played_before(device: Any, t: Optional[str]) -> Optional[str]:
            """The newest record from that computer before t (or at all): when it was last played."""
            q = "SELECT MAX(timestamp) t FROM events WHERE character_id=? AND " + _device_is(device) + (" AND timestamp<?" if t else "")
            return conn.execute(q, (character_id, *_device(device)) + ((t,) if t else ())).fetchone()["t"]
        for k, s in enumerate(out):
            nxt = out[k + 1]["started_at"] if k + 1 < len(out) else None
            device = s.pop("_device", None)
            if s.pop("_login", None):
                # The addon remembers its group across log-outs and tells it left only when it next logs in on
                # that computer, maybe days later (a character played on two computers): it ended when that
                # computer was last played before
                s["ended_at"] = max(s["started_at"], played_before(device, login_of(conn, character_id, device, s["ended_at"])) or s["started_at"])
            elif s["ongoing"]:
                # No end recorded: it runs until the next session starts, or that computer's newest record
                s["ended_at"] = nxt or played_before(device, None) or last or s["started_at"]
                s["ongoing"] = nxt is None and s["ended_at"] == last
            if nxt and s["ended_at"] > nxt:          # never over the next one
                s["ended_at"] = max(s["started_at"], nxt)
            s["members"] = list(s["members"].values())
            s["duration"] = int((_dt(s["ended_at"]) - _dt(s["started_at"])).total_seconds())
        return out

    def login_of(conn, character_id: str, device: Any, left: str) -> str:
        """The log-in on that computer just before a group left was told."""
        row = conn.execute("SELECT MAX(timestamp) t FROM events WHERE character_id=? AND " + _device_is(device) +
                           " AND event_type='SESSION_START' AND timestamp<=?", (character_id, *_device(device), left)).fetchone()
        return row["t"] or left

    def solo_sessions(conn, character_id: str, groups: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        """Stretches of playing outside any group, oldest first, shaped like group sessions.

        A stretch runs for as long as no more than SOLO_GAP (an hour) passes without anything recorded:
        a line of the combat log or any of the addon's records, positions included. Whatever of it lies
        inside a group session is cut away, and only a stretch with fighting in it is kept (a minute or
        more from its first record to its last with a hit, or a kill). Like a group session it is cut into
        parts (cut() below): dungeon runs, and the fighting outside cut where it pauses ten minutes or
        moves on to another zone. One is named after the moment it starts, so it keeps its name (and its
        link) while it grows."""
        def runs(sql: str, args) -> List[List[int]]:
            out, start = [], None
            for e in conn.execute(sql, args):
                if e["prev"] is None or e["ts"] - e["prev"] > SOLO_GAP:
                    start = e["ts"]
                if e["nxt"] is None or e["nxt"] - e["ts"] > SOLO_GAP:
                    out.append([start if start is not None else e["ts"], e["ts"]])
                    start = None
            return out
        edge = "WHERE prev IS NULL OR nxt IS NULL OR ts-prev>? OR nxt-ts>?"
        ms = dbconn.epoch_ms(conn, "timestamp")
        found_spans = runs("SELECT ts, prev, nxt FROM (SELECT ts, LAG(ts) OVER (ORDER BY ts) prev, LEAD(ts) OVER (ORDER BY ts) nxt "
                           f"FROM combat_hits WHERE character_id=?) {edge}", (character_id, SOLO_GAP, SOLO_GAP))
        found_spans += runs(f"SELECT ts, prev, nxt FROM (SELECT {ms} ts, LAG({ms}) OVER (ORDER BY timestamp) prev, "
                            f"LEAD({ms}) OVER (ORDER BY timestamp) nxt FROM events WHERE character_id=? AND event_type<>'MAP_RECT') {edge}",
                            (character_id, SOLO_GAP, SOLO_GAP))
        spans: List[List[int]] = []
        for a, b in sorted(found_spans):
            if spans and a - spans[-1][1] <= SOLO_GAP:
                spans[-1][1] = max(spans[-1][1], b)
            else:
                spans.append([a, b])
        busy = sorted((_ms(g["started_at"]), _ms(g["ended_at"]) + 999)
                      for g in (groups if groups is not None else sessions(conn, character_id)))
        newest = spans[-1][1] if spans else 0
        iso = lambda ms: datetime.fromtimestamp(ms // 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")   # noqa: E731

        def worth(a: int, b: int) -> bool:
            """Fighting in it for a page: hits a minute or more apart, or something killed (seen in the
            game: two quick kills, fifty seconds in all, and no page to look at them on)."""
            fought = conn.execute("SELECT MIN(ts) a, MAX(ts) b FROM combat_hits WHERE character_id=? AND way IN ('out','in') "
                                  "AND ts BETWEEN ? AND ?", (character_id, a, b)).fetchone()
            if fought["a"] is not None and fought["b"] - fought["a"] >= SOLO_SHORTEST:
                return True
            return conn.execute("SELECT 1 FROM events WHERE character_id=? AND event_type='MOB_KILLED' "
                                "AND timestamp BETWEEN ? AND ? LIMIT 1",
                                (character_id, iso(a), iso(b + 5000))).fetchone() is not None

        out: List[Dict[str, Any]] = []
        for a, b in spans:
            for ga, gb in busy:                     # keep what is before a group session, go on after it
                if gb < a or ga > b:
                    continue
                if ga - 1000 >= a and worth(a, ga - 1000):
                    out.append((a, ga - 1000))
                a = gb + 1
            if b >= a and worth(a, b):
                out.append((a, b))
        found = []
        for a, b in out:
            started = datetime.fromtimestamp(a // 1000, timezone.utc)
            ended = datetime.fromtimestamp(-(-b // 1000), timezone.utc)
            found.append({"group_id": "solo-%d" % (a // 1000), "character_id": character_id, "solo": True,
                          "started_at": started.strftime("%Y-%m-%dT%H:%M:%SZ"), "ended_at": ended.strftime("%Y-%m-%dT%H:%M:%SZ"),
                          # still going while the newest hit is its last one and that was a moment ago
                          "ongoing": b == newest and datetime.now(timezone.utc).timestamp() * 1000 - b < SOLO_GAP,
                          "raid": False, "leader": False, "zone_name": None, "members": [],
                          "duration": int((ended - started).total_seconds())})
        return found

    def every(conn, character_id: str) -> List[Dict[str, Any]]:
        """Group sessions and stretches alone."""
        groups = sessions(conn, character_id)
        return groups + solo_sessions(conn, character_id, groups)

    def token_for(conn, s: Dict[str, Any]) -> str:
        row = conn.execute("SELECT token FROM group_shares WHERE group_id=?", (s["group_id"],)).fetchone()
        if row:
            return row["token"]
        token = "".join(secrets.choice(ALPHABET) for _ in range(12))
        conn.execute("INSERT INTO group_shares VALUES (?,?,?,?)",
                     (s["group_id"], s["character_id"], token,
                      datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")))
        return token

    def log_kills(conn, cid: str, a: int, b: int, recorded: Optional[List[List[Any]]] = None) -> List[Dict[str, Any]]:
        """Kills the combat log shows (a blow from the group that killed: overkill) that the recorder's own
        records lack, between a and b (ms). The sync program makes kill records of them only once the addon
        has saved, so a run may have none of its own; each recorded kill ([epoch seconds, monster id, its
        guid]) takes the logged one of the same creature, else one of the same kind within 5 seconds."""
        if recorded is None:
            recorded = []
            for r in conn.execute("SELECT timestamp, payload_json FROM events WHERE character_id=? AND event_type='MOB_KILLED' "
                                  "AND timestamp>=? AND timestamp<=?", (cid, iso_s(a // 1000), iso_s(b // 1000))):
                p = json.loads(r["payload_json"])
                recorded.append([_ms(r["timestamp"]) / 1000, p.get("monster_id"), p.get("monster_guid")])
        rows = conn.execute("SELECT guid, npc_id, enemy, who, MIN(ts) ts FROM combat_hits WHERE character_id=? AND ts>=? AND ts<=? "
                            "AND way='out' AND overkill>0 AND guid LIKE 'Creature-%' GROUP BY guid ORDER BY ts",
                            (cid, a, b)).fetchall()
        if not rows:
            return []
        guids = {k[2] for k in recorded if k[2]}
        left: Dict[Any, List[float]] = {}
        for at, npc, guid in recorded:
            if not guid:
                left.setdefault(npc, []).append(at)
        out = []
        for r in rows:
            if r["guid"] in guids:
                continue
            same = [t for t in left.get(r["npc_id"], []) if abs(t - r["ts"] / 1000) <= 5]
            if same:
                left[r["npc_id"]].remove(min(same, key=lambda t: abs(t - r["ts"] / 1000)))
                continue
            out.append({"ts": r["ts"], "id": r["npc_id"], "name": r["enemy"] or f"#{r['npc_id']}", "who": r["who"]})
        return out

    def detail(conn, s: Dict[str, Any]) -> Dict[str, Any]:
        """Everything that happened between the session's start and end."""
        cid = s["character_id"]
        act = activity(cid, _dt(s["started_at"]), _dt(s["ended_at"])) if len(s.get("windows") or []) < 2 else \
            joined([activity(cid, _dt(iso_s(a)), _dt(iso_s(b))) for a, b in s["windows"]])
        rows = conn.execute(
            "SELECT event_type, timestamp, payload_json FROM events WHERE character_id=? AND "
            "timestamp>=? AND timestamp<=? ORDER BY timestamp, event_id",
            (cid, s["started_at"], s["ended_at"])).fetchall()
        who = conn.execute("SELECT name, full_name, class, level, race FROM characters WHERE id=?", (cid,)).fetchone()
        me = (who["name"] if who else None) or "我"
        kills_by: Counter = Counter()
        kills_of: Dict[str, Counter] = {}             # member -> what they landed the kill on
        monster_ids: Dict[str, int] = {}
        loot_of: Dict[str, Dict[Any, Dict[str, Any]]] = {}
        my_loot: Dict[Any, Dict[str, Any]] = {}
        deaths_of: Counter = Counter()
        damage: Counter = Counter()
        healing: Counter = Counter()
        taken: Counter = Counter()
        spells: Dict[str, Counter] = {}               # member -> damage by ability
        best: Dict[str, List[Any]] = {}               # member -> hardest hit
        fight_seconds = 0
        hits: Dict[str, List[int]] = {}               # member -> hits landed, critical ones
        control: Dict[str, List[int]] = {}            # member -> dispels, interrupts
        overheal: Counter = Counter()
        hurt: Counter = Counter()                     # "enemy｜ability" -> damage done to the group
        kill_times: List[str] = []
        recorded: List[List[Any]] = []                # the recorder's kills: [epoch seconds, monster id, guid]
        minutes: List[Any] = []                       # [time, {member: damage that minute}]
        encounters: List[Dict[str, Any]] = []
        member_route: Dict[int, Dict[str, List[List[Any]]]] = {}
        quests: List[Dict[str, Any]] = []
        skills: Dict[str, str] = {}
        highlights: List[Dict[str, Any]] = []
        counts: Counter = Counter()
        zones: List[str] = []
        instances: List[str] = []
        route: Dict[int, List[List[Any]]] = {}
        map_names: Dict[int, Counter] = {}
        marks: List[Dict[str, Any]] = []
        timeline: List[Dict[str, Any]] = []
        for r in rows:
            p = json.loads(r["payload_json"])
            kind = r["event_type"]
            counts[kind] += 1
            zone = p.get("zone_name")
            if zone and (not zones or zones[-1] != zone) and zone not in zones:
                zones.append(zone)
            has_pos = isinstance(p.get("map_id"), int) and isinstance(p.get("x"), (int, float)) \
                and isinstance(p.get("y"), (int, float))
            if kind == "LOCATION_SAMPLE":
                if has_pos:
                    route.setdefault(p["map_id"], []).append([r["timestamp"], p["x"], p["y"]])
                    if zone:
                        map_names.setdefault(p["map_id"], Counter())[zone] += 1
                continue
            if kind == "MOB_KILLED":
                kill_times.append(r["timestamp"])
                recorded.append([_ms(r["timestamp"]) / 1000, p.get("monster_id"), p.get("monster_guid")])
                who_killed = p.get("killed_by") or me
                kills_by[who_killed] += 1
                label = p.get("monster_name") or f"#{p.get('monster_id')}"
                kills_of.setdefault(who_killed, Counter())[label] += 1
                if isinstance(p.get("monster_id"), int):
                    monster_ids[label] = p["monster_id"]
            elif kind == "PARTY_LOOT" and p.get("looter"):
                if p.get("how") in ("created", "received") or p.get("item_name") in ROLL_LINES:
                    continue                      # crafted, bought or handed over: not loot
                bag = loot_of.setdefault(p["looter"], {})
                it = bag.setdefault(p.get("item_id") or p.get("item_name"),
                                    {"id": p.get("item_id"), "name": p.get("item_name"), "count": 0, "value": 0})
                n = p.get("count") or 1
                it["count"] += n
                it["value"] += (p.get("sell_price") or 0) * n
            elif kind == "ITEM_LOOTED" and p.get("how") not in ("created", "received") \
                    and p.get("item_name") not in ROLL_LINES and (p.get("item_id") or p.get("item_name")):
                # the recorder's own loot, kept whole like the members' (top_items is only the most frequent)
                it = my_loot.setdefault(p.get("item_id") or p.get("item_name"),
                                        {"id": p.get("item_id"), "name": p.get("item_name"), "count": 0, "value": 0})
                n = p.get("count") if isinstance(p.get("count"), int) and p.get("count") > 0 else 1
                it["count"] += n
                it["value"] += (p.get("sell_price") if isinstance(p.get("sell_price"), int) else 0) * n
            elif kind == "PARTY_MEMBER_DIED" and p.get("name"):
                deaths_of[p["name"]] += 1
            elif kind == "PLAYER_DIED":
                deaths_of[me] += 1
            elif kind == "GROUP_METER":
                for table, total in ((p.get("damage"), damage), (p.get("healing"), healing), (p.get("taken"), taken)):
                    for name, amount in _amounts(table):
                        total[name or me] += amount           # "" stands for the recorder
                if _amounts(p.get("damage")):
                    # a minute can come in two parts (the game wrote the rest of it late): one point
                    if minutes and minutes[-1][0] == r["timestamp"]:
                        for name, a in _amounts(p.get("damage")):
                            minutes[-1][1][name or me] = minutes[-1][1].get(name or me, 0) + a
                    else:
                        minutes.append([r["timestamp"], {name or me: a for name, a in _amounts(p.get("damage"))}])
                for name, table in (p.get("spells") or {}).items() if isinstance(p.get("spells"), dict) else []:
                    for spell, amount in _amounts(table):
                        spells.setdefault(name or me, Counter())[spell] += amount
                for name, hit in (p.get("best") or {}).items() if isinstance(p.get("best"), dict) else []:
                    if isinstance(hit, list) and len(hit) >= 4 and isinstance(hit[0], (int, float)) \
                            and hit[0] > best.get(name or me, [0])[0]:
                        best[name or me] = hit
                if isinstance(p.get("fight"), (int, float)):
                    fight_seconds += p["fight"]
                for name, amount in _amounts(p.get("over")):
                    overheal[name or me] += amount
                for name, amount in _amounts(p.get("hurt")):
                    hurt[name] += amount
                for key, total in (("hits", hits), ("cc", control)):
                    for name, pair in (p.get(key) or {}).items() if isinstance(p.get(key), dict) else []:
                        if isinstance(pair, list) and len(pair) == 2 and all(isinstance(x, int) for x in pair):
                            mine = total.setdefault(name or me, [0, 0])
                            mine[0] += pair[0]
                            mine[1] += pair[1]
            elif kind == "GROUP_ENCOUNTER":
                encounters.append({
                    "name": p.get("name"), "success": bool(p.get("success")), "timestamp": r["timestamp"],
                    "duration": p.get("duration"),
                    **{key: [{"name": name or me, "amount": int(a)} for name, a in
                             sorted(_amounts(p.get(key)), key=lambda x: -x[1])]
                       for key in ("damage", "healing", "taken")}})
            elif kind == "PARTY_POSITIONS" and isinstance(p.get("map_id"), int) and isinstance(p.get("members"), dict):
                for name, xy in p["members"].items():
                    if isinstance(xy, dict) and isinstance(xy.get("x"), (int, float)):
                        member_route.setdefault(p["map_id"], {}).setdefault(name, []).append(
                            [r["timestamp"], xy["x"], xy.get("y")])
            elif kind == "QUEST_COMPLETED":
                quests.append({"name": p.get("quest_name") or f"任務 #{p.get('quest_id')}",
                               "xp": p.get("xp_reward"), "money": p.get("money_reward")})
            elif kind == "SKILL_UP" and p.get("text"):
                # one line per skill: the text without its number identifies the skill
                skills["".join(ch for ch in p["text"] if not ch.isdigit())] = p["text"]
            if kind in HIGHLIGHTS:
                highlights.append({"type": kind, "timestamp": r["timestamp"],
                                   **{k: p[k] for k in ("name", "level", "zone_name", "success") if k in p}})
            if kind == "INSTANCE_ENTERED" and p.get("name") and p["name"] not in instances:
                instances.append(p["name"])
            if has_pos and kind in ("MOB_KILLED", "PLAYER_DIED", "QUEST_COMPLETED"):
                marks.append({"type": kind, "map_id": p["map_id"], "x": p["x"], "y": p["y"], "t": r["timestamp"]})
            if kind in HIDDEN or kind in ("XP_GAINED", "COMBAT", "MONEY_CHANGED") \
                    or (kind == "ITEM_LOOTED" and p.get("item_name") in ROLL_LINES):
                continue
            if kind == "GROUP_MEMBER_JOINED" and p.get("update"):
                continue                          # only fills in a level; nobody new joined
            keep = {k: p[k] for k in ("monster_name", "killed_by", "item_name", "count", "quest_name", "level",
                                      "name", "zone_name", "text", "success", "sell_price", "weather", "intensity", "ghost",
                                      "speaker", "winner", "winner_roll", "all_passed") if k in p}
            if kind == "NPC_SPEECH":
                keep["kind"] = p.get("kind")          # an emote already names who does it
            timeline.append({"type": kind, "timestamp": r["timestamp"], **keep})
        # the map where most of the session happened comes first; sub-zone names share a map,
        # so the name seen most often is the zone itself
        maps = [{"map_id": m, "name": map_names[m].most_common(1)[0][0] if m in map_names else None,
                 "points": pts, "members": member_route.get(m, {}),
                 "has_image": os.path.isfile(os.path.join(maps_dir, f"{m}.jpg"))}
                for m, pts in sorted(route.items(), key=lambda kv: -len(kv[1]))]
        # what the combat log saw killed and the records lack (the sync program had not made kills of it)
        more = log_kills(conn, cid, _ms(s["started_at"]), _ms(s["ended_at"]) + 999, recorded)
        if more:
            top = {(m.get("id"), m.get("name")): dict(m) for m in act["top_monsters"]}
            for k in more:
                kill_times.append(iso_s(k["ts"] // 1000))
                who_k = k["who"] or me           # the combat log leaves the recorder's own blows unnamed
                kills_by[who_k] += 1
                kills_of.setdefault(who_k, Counter())[k["name"]] += 1
                if isinstance(k["id"], int):
                    monster_ids[k["name"]] = k["id"]
                row = top.get((k["id"], k["name"])) or next((v for (i, n), v in top.items() if i == k["id"] and k["id"]), None)
                if row is None:
                    row = top.setdefault((k["id"], k["name"]), {"id": k["id"], "name": k["name"], "count": 0})
                row["count"] += 1
            kill_times.sort()
            act = {**act, "kills": act["kills"] + len(more),
                   "top_monsters": sorted(top.values(), key=lambda v: (-v["count"], str(v["name"])))[:15]}
            counts["MOB_KILLED"] += len(more)
        # Level and rank of what was fought, from the world database when it is installed.
        monsters = []
        for mo in act["top_monsters"]:
            row = {"name": mo.get("name") or f"#{mo.get('id')}", "count": mo["count"], "level": None, "rank": None}
            info = world.npc_info(mo["id"]) if world and isinstance(mo.get("id"), int) else None
            if info:
                row.update(level=info["level"], rank=RANK_NAMES.get(info["rank"]))
                if row["rank"]:
                    highlights.append({"type": "RARE_KILL", "timestamp": None, "name": row["name"],
                                       "rank": row["rank"], "count": mo["count"]})
            monsters.append(row)
        hours = max(s["duration"], 1) / 3600
        out = {k: s[k] for k in ("group_id", "started_at", "ended_at", "ongoing", "duration", "raid",
                                 "leader", "members")}
        out["solo"] = bool(s.get("solo"))
        # what the recorder looks like and the pet they had, for drawing them (addon 0.4.3 on)
        snap = conn.execute("SELECT payload_json FROM character_snapshots WHERE character_id=?", (cid,)).fetchone()
        try:
            sdata = json.loads(snap["payload_json"]) if snap else {}
        except ValueError:
            sdata = {}
        sdata = sdata.get("data", sdata) if isinstance(sdata, dict) else {}
        out["owner_looks"] = {"race": who["race"] if who else None, "sex": sdata.get("sex"),
                              "pet": s.get("my_pet") or (sdata.get("pet") if isinstance(sdata.get("pet"), dict) else None)}
        out.update({
            "owner": {"name": me, "class": who["class"] if who else None,   # the level they were then, not today's
                      "level": level_at(conn, cid, s["ended_at"], who["level"] if who else None)},
            "zones": zones, "instances": instances,
            "stats": {k: act[k] for k in ("kills", "xp", "items_looted", "loot_value", "fights", "combat_seconds",
                                          "money_in", "money_out")},
            "deaths": counts["PLAYER_DIED"], "quests_completed": counts["QUEST_COMPLETED"],
            "level_ups": counts["LEVEL_UP"],
            "kills_by": [{"name": n, "kills": c, "monsters": [{"name": k, "count": v} for k, v in
                                                          kills_of[n].most_common(6)]}
                         for n, c in kills_by.most_common()],
            "top_monsters": act["top_monsters"], "top_items": act["top_items"], "monsters": monsters,
            "xp_points": act["xp_points"],
            "pace": {"kills_per_hour": round(act["kills"] / hours, 1), "xp_per_hour": int(act["xp"] / hours),
                     "avg_fight_seconds": round(act["combat_seconds"] / act["fights"], 1) if act["fights"] else None,
                     "combat_share": round(min(1, act["combat_seconds"] / max(s["duration"], 1)), 3)},
            "quests": quests, "skill_ups": list(skills.values()), "highlights": highlights,
            "member_loot": [{"name": n, "items": kinds(sorted(b.values(), key=lambda i: (-i["value"], -i["count"]))[:LOOT_SHOWN]),
                             "value": sum(i["value"] for i in b.values()),
                             "count": sum(i["count"] for i in b.values())} for n, b in loot_of.items()],
            # the recorder's, the same way: every item, most valuable first
            "my_loot": kinds(sorted(my_loot.values(), key=lambda i: (-i["value"], -i["count"]))[:LOOT_SHOWN]),
            "deaths_by": [{"name": n, "deaths": c} for n, c in deaths_of.most_common()],
            "screenshots": shots.between(conn, cid, s["started_at"], s["ended_at"]) if shots else [],
            "damage": [{"name": n, "amount": int(v)} for n, v in damage.most_common()],
            "healing": [{"name": n, "amount": int(v)} for n, v in healing.most_common()],
            # Read from the game's combat log file, when the recorder had it switched on.
            "meter": {"fight_seconds": int(fight_seconds), "members": [
                {"name": n, "damage": int(damage[n]), "healing": int(healing[n]), "taken": int(taken[n]),
                 "spells": [{"name": k, "amount": int(v)} for k, v in spells.get(n, Counter()).most_common(6)],
                 "best": dict(zip(("amount", "spell", "target", "crit"), best[n])) if n in best else None,
                 "hits": hits.get(n, [0, 0])[0], "crits": hits.get(n, [0, 0])[1], "overheal": int(overheal[n]),
                 "dispels": control.get(n, [0, 0])[0], "interrupts": control.get(n, [0, 0])[1]}
                for n in sorted(set(damage) | set(healing) | set(taken) | set(control), key=lambda n: -damage[n])],
                "threats": [dict(zip(("enemy", "spell"), k.split("｜", 1)), amount=int(v))
                            for k, v in hurt.most_common(8) if "｜" in k]},
            "kill_times": kill_times,
            "skills": combat.skills(conn, cid, _ms(s["started_at"]), _ms(s["ended_at"]) + 999, me),
            "damage_minutes": minutes, "encounters": encounters,
            "maps": maps, "marks": marks[:1500], "timeline": timeline[-400:],
        })
        out["owner"]["full_name"] = who["full_name"] if who else None
        seen = {me, *(m["name"] for m in out["members"]), *damage, *healing, *taken, *kills_by, *loot_of, *deaths_of,
                *(n for m in member_route.values() for n in m)}
        out["full_names"] = shown_names(conn, cid, seen, out["owner"])
        return out

    LOOT_SHOWN = 40                                   # items listed per person on the page

    def joined(acts: List[Dict[str, Any]]) -> Dict[str, Any]:
        """The totals of several stretches (each as `activity` gives them) as one."""
        out: Dict[str, Any] = {k: sum(x[k] for x in acts) for k in ("kills", "fights", "combat_seconds", "active_seconds", "xp",
                                                                    "items_looted", "loot_value", "money_in", "money_out")}
        out["counts"] = dict(sum((Counter(x["counts"]) for x in acts), Counter()))
        out["xp_points"] = [p for x in acts for p in x["xp_points"]]
        out["first_event_at"] = next((x["first_event_at"] for x in acts if x["first_event_at"]), None)
        out["last_event_at"] = next((x["last_event_at"] for x in reversed(acts) if x["last_event_at"]), None)
        for key in ("top_monsters", "top_items"):
            both: Dict[Any, Dict[str, Any]] = {}
            for x in acts:
                for row in x[key]:
                    have = both.setdefault((row.get("id"), row.get("name")), {**row, "count": 0, **({"value": 0} if "value" in row else {})})
                    have["count"] += row["count"]
                    if "value" in row:
                        have["value"] += row["value"]
            out[key] = sorted(both.values(), key=lambda v: (-v["count"], str(v["name"])))[:15]
        return out

    def kinds(items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Each item marked `kind` from the world database's item class: gear (weapons and armour),
        quest, or other; nothing when no world data is installed or the item is unknown there."""
        ids = [i["id"] for i in items if isinstance(i.get("id"), int)]
        if not ids or world is None or not world.available():
            return items
        with world.conn() as c:
            cls = {r["item_id"]: r["class"] for r in c.execute(
                "SELECT item_id, class FROM world_items WHERE item_id IN (%s)" % ",".join("?" * len(ids)), ids)}
        for i in items:
            k = cls.get(i.get("id"))
            if k is not None:
                i["kind"] = "gear" if k in (2, 4) else "quest" if k == 12 else "other"
        return items

    def shown_names(conn, cid: str, seen, owner: Optional[Dict[str, Any]] = None) -> Dict[str, str]:
        """{short name: name as the game shows it} for the names on a page. The page keeps every
        short name as it is (the data is keyed by it) and shows this one instead where it has one."""
        found = combat.names(conn, cid)
        if owner and owner.get("full_name") and owner.get("name"):
            found[owner["name"]] = owner["full_name"]
        return {k: v for k, v in found.items() if k in seen and v != k}

    def brief(conn, s: Dict[str, Any]) -> Dict[str, Any]:
        act = activity(s["character_id"], _dt(s["started_at"]), _dt(s["ended_at"]))
        more = log_kills(conn, s["character_id"], _ms(s["started_at"]), _ms(s["ended_at"]) + 999)
        out = {**{k: s[k] for k in ("group_id", "started_at", "ended_at", "ongoing", "duration", "raid",
                                    "zone_name", "members")},
               "kills": act["kills"] + len(more), "xp": act["xp"], "items_looted": act["items_looted"],
               "token": token_for(conn, s),
               "full_names": shown_names(conn, s["character_id"], {m["name"] for m in s["members"]})}
        if s.get("solo"):
            # where it was, and how much was dealt: what tells one stretch alone from another
            a, b = _ms(s["started_at"]), _ms(s["ended_at"]) + 999
            zone = conn.execute("SELECT payload_json FROM events WHERE character_id=? AND timestamp>=? AND timestamp<=? "
                                "AND payload_json LIKE '%zone_name%' ORDER BY timestamp LIMIT 1",
                                (s["character_id"], s["started_at"], s["ended_at"])).fetchone()
            dealt = conn.execute("SELECT COALESCE(SUM(amount),0) n FROM combat_hits WHERE character_id=? AND ts>=? AND ts<=? "
                                 "AND way='out'", (s["character_id"], a, b)).fetchone()["n"]
            out.update(solo=True, zone_name=json.loads(zone["payload_json"]).get("zone_name") if zone else None,
                       damage=int(dealt))
        return out

    @app.get("/api/v1/groups")
    def list_groups(character_id: str, scope: Optional[str] = Depends(can_read)):
        """Group sessions of a character, newest first, each with its share token."""
        if scope is not None and character_id != scope:
            raise HTTPException(403, "this link only covers one character")
        with db() as conn:
            items = [brief(conn, s) for s in sessions(conn, character_id)]
        return {"items": items[::-1]}

    # ------------------------------------------------ for tools: the same data, asked for by character
    # The share pages above are addressed by a session's own token. These are addressed by
    # character and need a read token, and answer in pieces small enough for a program (an MCP
    # server, a script) to hand to a language model.
    HEAVY = {"route": ("maps", "marks"), "timeline": ("timeline",), "skills": ("skills",),
             "charts": ("xp_points", "damage_minutes", "kill_times"), "screenshots": ("screenshots",)}

    def with_rates(d: Dict[str, Any]) -> Dict[str, Any]:
        """Per-second figures and shares worked out, so a reader does not have to divide."""
        meter = d.get("meter") or {}
        fight = max(1, meter.get("fight_seconds") or 0)
        total = sum(m["damage"] for m in meter.get("members", [])) or 0
        if meter.get("members"):
            meter["group_dps"] = round(total / fight, 1)
        for m in meter.get("members", []):
            m.update(dps=round(m["damage"] / fight, 1), hps=round(m["healing"] / fight, 1), dtps=round(m["taken"] / fight, 1),
                     damage_pct=round(m["damage"] / total * 100, 1) if total else None,
                     crit_pct=round(m["crits"] / m["hits"] * 100, 1) if m["hits"] else None)
        for e in d.get("encounters", []):
            seconds = max(1, e.get("duration") or 0)
            dealt = sum(r["amount"] for r in e["damage"])
            e["group_dps"] = round(dealt / seconds, 1)
            for r in e["damage"]:
                r.update(dps=round(r["amount"] / seconds, 1), pct=round(r["amount"] / dealt * 100, 1) if dealt else None)
        return d
    PARTS = ("defence", "level_gaps", "dots", "guard", "buffs", "debuffs", "heals", "activity", "pets", "autoshot", "casts")

    def mine(scope: Optional[str], character_id: str) -> None:
        if scope is not None and character_id != scope:
            raise HTTPException(403, "this token does not cover that character")

    def find(conn, character_id: str, group_id: str) -> Dict[str, Any]:
        found = sessions(conn, character_id)
        if group_id == "latest" and found:
            return found[-1]
        if group_id.startswith("solo"):
            found = solo_sessions(conn, character_id, found)
            if group_id == "solo-latest" and found:
                return found[-1]
        s = pick(found, group_id)
        if s:
            return s
        raise HTTPException(404, "no such group session")

    def pick(found: List[Dict[str, Any]], group_id: str) -> Optional[Dict[str, Any]]:
        """The session of that id. A stretch alone named before stretches were joined across pauses
        ("solo-<start>", an older and shorter one) is the stretch alone that holds its start now."""
        for s in found:
            if s["group_id"] == group_id:
                return s
        head, _, sec = group_id.partition("-")
        if head == "solo" and sec.isdigit():
            t = int(sec) * 1000
            for s in found:
                if s.get("solo") and _ms(s["started_at"]) <= t <= _ms(s["ended_at"]) + 999:
                    return s
        return None

    def owner(conn, character_id: str) -> Any:
        return conn.execute("SELECT name, level FROM characters WHERE id=?", (character_id,)).fetchone()

    def analysis(conn, character_id: str, a: int, b: int, levels: Dict[str, int], parts: Optional[str],
                 limit: int) -> Dict[str, Any]:
        who = owner(conn, character_id)
        me = (who["name"] if who else None) or "我"
        lv = level_at(conn, character_id, datetime.fromtimestamp(b // 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                      who["level"] if who else None)
        if lv:
            levels = {**levels, me: lv}
        wanted = [p.strip() for p in parts.split(",") if p.strip()] if parts else list(PARTS)
        unknown = [p for p in wanted if p not in PARTS]
        if unknown:
            raise HTTPException(400, f"unknown part {unknown[0]!r}; the parts are: {', '.join(PARTS)}")
        make = {"defence": lambda: combat.defence(conn, character_id, a, b, me, world.npc_info if world else None),
                "level_gaps": lambda: combat.level_gaps(conn, character_id, a, b, me, levels),
                "autoshot": lambda: [{k: v for k, v in x.items() if k != "gaps"}
                                     for x in combat.autoshot(conn, character_id, a, b, me)]}
        out: Dict[str, Any] = {}
        for part in wanted:
            rows = make[part]() if part in make else getattr(combat, part)(conn, character_id, a, b, me)
            out[part] = rows[:limit]
        return out

    def chosen(rows: List[Dict[str, Any]], member: Optional[str], spell: Optional[str], limit: int) -> List[Dict[str, Any]]:
        return [k for k in rows if (not member or k["who"] == member) and (not spell or k["spell"] == spell)][:limit]

    @app.get("/api/v1/characters/{character_id}/groups")
    def character_groups(character_id: str, limit: int = Query(20, ge=1, le=200), scope: Optional[str] = Depends(can_read)):
        """The character's group (party or raid) sessions, newest first.

        Each has its `group_id`, when it ran, who was in it, where, and totals for kills, the
        recorder's experience and loot. `page` is the address of the session's public page,
        which anyone can open without a token. Use `group_id` (or the word `latest`) with the
        other `/groups/...` endpoints."""
        mine(scope, character_id)
        with db() as conn:
            items = [brief(conn, s) for s in sessions(conn, character_id)][::-1][:limit]
        for item in items:
            item["page"] = f"/party/{item['token']}"
        return {"items": items}

    @app.get("/api/v1/characters/{character_id}/solo")
    def character_solo(character_id: str, limit: int = Query(20, ge=1, le=200), scope: Optional[str] = Depends(can_read)):
        """The character's stretches of playing alone, newest first (needs the combat log for fighting).

        Everything played outside a group, cut into stretches wherever an hour passes with nothing
        recorded; a stretch is kept when there was fighting in it. Each is cut into `parts` like a group
        session (dungeon runs, and the fighting outside cut at a ten-minute pause or a new zone). Each has a `group_id` that starts with `solo-`, when it ran, where, and
        totals for kills, experience, loot and damage dealt. That `group_id` (or `solo-latest`)
        works with every `/groups/{group_id}...` endpoint: the session in full, `/fight`,
        `/skills` and `/analysis` answer for a stretch alone exactly as for a group session,
        with the character (and pet) as the only member. `page` is its page, as for a group."""
        mine(scope, character_id)
        with db() as conn:
            items = [brief(conn, s) for s in solo_sessions(conn, character_id)[::-1][:limit]]
        for item in items:
            item["page"] = f"/party/{item['token']}"
        return {"items": items}

    @app.get("/api/v1/characters/{character_id}/groups/{group_id}")
    def character_group(character_id: str, group_id: str, include: Optional[str] = None,
                        scope: Optional[str] = Depends(can_read)):
        """One group session in full. `group_id` may be `latest`.

        Members; totals and pace; who landed the killing blows and on what; monsters fought with
        level and rank; loot per member; quests and skill-ups of the recorder; highlights (deaths,
        level-ups, dungeons, boss fights); and, when the game's combat log was on, `meter` (damage,
        healing, damage taken, crit rate, top abilities and hardest hit per member) and
        `encounters` (each boss fight with its length and per-member damage).

        Per-second figures are worked out: `dps`, `hps`, `dtps`, `damage_pct` and `crit_pct` per
        member (over `meter.fight_seconds`, the time the group was actually fighting), and
        `group_dps` with each member's `dps` and `pct` per boss fight.

        The bulky parts are left out unless named in `include` (comma separated): `route` (map
        positions and marks), `timeline` (event by event), `skills` (see `/skills`), `charts`
        (per-minute series), `screenshots`; `all` for everything. What was left out is in `omitted`."""
        mine(scope, character_id)
        with db() as conn:
            s = find(conn, character_id, group_id)
            d = detail(conn, s)
            d["token"] = token_for(conn, s)
        d["page"] = f"/party/{d['token']}"
        want = {x.strip() for x in (include or "").split(",") if x.strip()}
        unknown = want - set(HEAVY) - {"all"}
        if unknown:
            raise HTTPException(400, f"unknown part {sorted(unknown)[0]!r}; the parts are: {', '.join(HEAVY)}, all")
        d["omitted"] = [name for name in HEAVY if name not in want and "all" not in want]
        for name in d["omitted"]:
            for key in HEAVY[name]:
                d.pop(key, None)
        return with_rates(d)

    @app.get("/api/v1/characters/{character_id}/groups/{group_id}/fight")
    def character_group_fight(character_id: str, group_id: str, boss: Optional[str] = None,
                              step: Optional[int] = Query(None, ge=1, le=600), log: int = Query(0, ge=0, le=500),
                              limit: int = Query(8, ge=1, le=100), scope: Optional[str] = Depends(can_read)):
        """One boss fight of a group session up close, or the whole session (needs the combat log).

        `boss` is the boss's name or its number in the session's `encounters` (1 = first); left out,
        the answer covers the whole session. Gives per member damage, `dps`, share, healing and
        damage taken; `dps_over_time` (each member's damage per second in slices of `step` seconds,
        5 for a boss fight); the `limit` biggest abilities used in that stretch; and, with `log=N`,
        the first N things that happened (hits, misses, heals, auras, deaths; `at` is seconds in)."""
        mine(scope, character_id)
        with db() as conn:
            s = find(conn, character_id, group_id)
            d = with_rates(detail(conn, s))
            who = owner(conn, character_id)
            me = (who["name"] if who else None) or "我"
            fights = d["encounters"]
            if boss is None:
                a, b = _ms(s["started_at"]), _ms(s["ended_at"]) + 999
                about = {"boss": None, "seconds": d["meter"].get("fight_seconds"), "started_at": s["started_at"], "ended_at": s["ended_at"]}
                members = [{k: m[k] for k in ("name", "damage", "dps", "damage_pct", "healing", "hps", "taken", "dtps", "crit_pct")}
                           for m in d["meter"]["members"]]
                step = step or max(30, -(-s["duration"] // 60))
            else:
                chosen_fight = fights[int(boss) - 1] if boss.isdigit() and 1 <= int(boss) <= len(fights) else \
                    next((f for f in fights if f["name"] == boss), None)
                if chosen_fight is None:
                    raise HTTPException(404, "no such boss fight in this session; its fights are: "
                                        + (", ".join(f"{i + 1}. {f['name']}" for i, f in enumerate(fights)) or "none"))
                seconds = max(1, chosen_fight.get("duration") or 0)
                b = _ms(chosen_fight["timestamp"]) + 1999
                a = b - seconds * 1000 - 3000
                about = {"boss": chosen_fight["name"], "number": fights.index(chosen_fight) + 1, "success": chosen_fight["success"],
                         "seconds": seconds, "ended_at": chosen_fight["timestamp"], "group_dps": chosen_fight["group_dps"]}
                rows: Dict[str, Dict[str, Any]] = {}
                for key in ("damage", "healing", "taken"):
                    for r in chosen_fight[key]:
                        row = rows.setdefault(r["name"], {"name": r["name"], "damage": 0, "dps": 0.0, "damage_pct": None, "healing": 0, "taken": 0})
                        row[key] = r["amount"]
                        if key == "damage":
                            row.update(dps=r["dps"], damage_pct=r["pct"])
                members = sorted(rows.values(), key=lambda r: -r["damage"])
                step = step or 5
            series = combat.dps(conn, character_id, a, b, me, step)
            out = {"group_id": s["group_id"], "fight": about, "members": members,
                   "dps_over_time": {"step_seconds": series["step"],
                                     "series": {name: [round((own + pet) / series["step"], 1) for own, pet in zip(v["own"], v["pet"])]
                                                for name, v in series["series"].items()}},
                   "skills": [{k: sk[k] for k in ("who", "spell", "pet", "total", "hits", "avg", "max", "crit_pct", "hit_pct")}
                              for sk in combat.skills(conn, character_id, a, b, me)[:limit]]}
            if log:
                out["log"] = [{"at": round((e["ts"] - a) / 1000, 1), **{k: e[k] for k in ("way", "who", "pet", "enemy", "spell", "amount", "crit", "miss", "kind")
                                                                         if e.get(k) not in (None, 0, False)}}
                              for e in combat.events(conn, character_id, a, b, me, log)]
            return out

    @app.get("/api/v1/characters/{character_id}/groups/{group_id}/skills")
    def character_group_skills(character_id: str, group_id: str, member: Optional[str] = None, spell: Optional[str] = None,
                               enemy: Optional[str] = None, limit: int = Query(30, ge=1, le=500),
                               scope: Optional[str] = Depends(can_read)):
        """Ability by ability, what each member did in a group session (needs the combat log).

        Per member and ability: attempts, hits, misses by reason, total, smallest, largest, average,
        median, spread, normal and critical hits measured apart, and how much of the hit the
        target's armour and resistances took off (`reduced`). Largest total first.

        Narrow it with `member` (a character name), `spell` (an ability name) or `enemy` (a monster
        name: only attacks on that kind). `enemies` lists what was fought, to pick from."""
        mine(scope, character_id)
        with db() as conn:
            s = find(conn, character_id, group_id)
            a, b = _ms(s["started_at"]), _ms(s["ended_at"]) + 999
            who = owner(conn, character_id)
            me = (who["name"] if who else None) or "我"
            return {"group_id": s["group_id"],
                    "skills": chosen(combat.skills(conn, character_id, a, b, me, enemy), member, spell, limit),
                    "enemies": combat.enemies(conn, character_id, a, b)[:limit]}

    @app.get("/api/v1/characters/{character_id}/groups/{group_id}/analysis")
    def character_group_analysis(character_id: str, group_id: str, parts: Optional[str] = None,
                                 limit: int = Query(20, ge=1, le=500), scope: Optional[str] = Depends(can_read)):
        """The deeper combat questions about a group session (needs the combat log).

        `parts` picks what to answer (comma separated; all when left out), each a list cut to `limit`:
        `defence` how each kind of enemy took the group's attacks, its armour, mitigation and time to kill;
        `level_gaps` hit and miss rates by how many levels the target was above the attacker;
        `dots` effects put on enemies, how much of the time they were up and what they ticked for;
        `guard` what happened to attacks aimed at each member (hit, missed, dodged, parried);
        `buffs` effects on each member and their uptime; `debuffs` harmful effects on each member (how
        often, how long, most stacks, from whom); `heals` each healing ability with overhealing;
        `activity` how much of the fighting time each member was attacking;
        `pets` each pet as a fighter; `autoshot` the rhythm of hunters' automatic shots;
        `casts` casts, cost and damage per point of mana, rage or energy.
        Shares come as `{n, of, pct, ci}`: n out of `of` tries, with a 95% interval."""
        mine(scope, character_id)
        with db() as conn:
            s = find(conn, character_id, group_id)
            levels = {m["name"]: m["level"] for m in s["members"] if m.get("level")}
            return {"group_id": s["group_id"],
                    **analysis(conn, character_id, _ms(s["started_at"]), _ms(s["ended_at"]) + 999, levels, parts, limit)}

    def stretch(hours: float, start_time: Optional[datetime], end_time: Optional[datetime]):
        """A stretch of time in ms: the given start and end, or the last `hours` up to now."""
        for t in (start_time, end_time):
            if t is not None and t.tzinfo is None:
                raise HTTPException(400, "times must include a timezone, like 2026-11-24T20:00:00+08:00")
        end = end_time or datetime.now(timezone.utc)
        start = start_time or end - timedelta(hours=hours)
        return int(start.timestamp() * 1000), int(end.timestamp() * 1000)

    @app.get("/api/v1/characters/{character_id}/combat/skills")
    def character_combat_skills(character_id: str, hours: float = Query(24, gt=0, le=24 * 366),
                                start_time: Optional[datetime] = None, end_time: Optional[datetime] = None,
                                member: Optional[str] = None, spell: Optional[str] = None, enemy: Optional[str] = None,
                                limit: int = Query(30, ge=1, le=500), scope: Optional[str] = Depends(can_read)):
        """Ability statistics over any stretch of time, in a group or alone (needs the combat log).

        The same numbers as `/groups/{group_id}/skills`, for the last `hours` (24 unless given) or
        between `start_time` and `end_time`. Everyone near the character whose attacks the log
        recorded as the player's own or the group's is included; `member` narrows to one name."""
        mine(scope, character_id)
        a, b = stretch(hours, start_time, end_time)
        with db() as conn:
            who = owner(conn, character_id)
            me = (who["name"] if who else None) or "我"
            return {"skills": chosen(combat.skills(conn, character_id, a, b, me, enemy), member, spell, limit),
                    "enemies": combat.enemies(conn, character_id, a, b)[:limit]}

    @app.get("/api/v1/characters/{character_id}/combat/analysis")
    def character_combat_analysis(character_id: str, parts: Optional[str] = None, hours: float = Query(24, gt=0, le=24 * 366),
                                  start_time: Optional[datetime] = None, end_time: Optional[datetime] = None,
                                  limit: int = Query(20, ge=1, le=500), scope: Optional[str] = Depends(can_read)):
        """The deeper combat questions over any stretch of time (needs the combat log).

        The same `parts` as `/groups/{group_id}/analysis`, for the last `hours` (24 unless given)
        or between `start_time` and `end_time`. For `level_gaps` only the character's own level is
        known outside a group session."""
        mine(scope, character_id)
        a, b = stretch(hours, start_time, end_time)
        with db() as conn:
            return analysis(conn, character_id, a, b, {}, parts, limit)

    @app.get("/api/v1/characters/{character_id}/combat/auras")
    def character_combat_auras(character_id: str, hours: float = Query(1, gt=0, le=24 * 366),
                               start_time: Optional[datetime] = None, end_time: Optional[datetime] = None,
                               group_id: Optional[str] = None, who: Optional[str] = None, spell: Optional[str] = None,
                               kind: Optional[str] = Query(None, alias="type", pattern="^(BUFF|DEBUFF)$"),
                               on: Optional[str] = Query(None, pattern="^(members|enemies)$"),
                               limit: int = Query(200, ge=1, le=2000), scope: Optional[str] = Depends(can_read)):
        """Buffs and debuffs with their times (needs the combat log), in the order they started.

        Each: `target` (a member, or an enemy when `on_enemy`), `caster` (who put it on: for an
        effect on a member the player or monster that cast it, for one on an enemy the member),
        `spell`, `type` BUFF or DEBUFF, `start` and `end` (epoch ms; `end` null and `still_up`
        when it had not worn off by the end), `seconds`, `refreshes` and the most `stacks`.

        The stretch: a group or solo session (`group_id`, also `latest` / `solo-latest`), or the
        last `hours` (1 unless given), or `start_time` to `end_time`. Narrow it with `who` (a target
        or caster name), `spell`, `type`, or `on` (`members` / `enemies`). Effects on everyone near
        the character are only there if the game wrote them into its combat log: on the group and
        the player always, on enemies only what the group put on them."""
        mine(scope, character_id)
        with db() as conn:
            if group_id:
                s = find(conn, character_id, group_id)
                a, b = _ms(s["started_at"]), _ms(s["ended_at"]) + 999
            else:
                a, b = stretch(hours, start_time, end_time)
            who_ = owner(conn, character_id)
            me = (who_["name"] if who_ else None) or "我"
            rows = [x for x in combat.auras(conn, character_id, a, b, me)
                    if (not who or who in (x["target"], x["caster"])) and (not spell or x["spell"] == spell)
                    and (not kind or x["type"] == kind) and (not on or x["on_enemy"] == (on == "enemies"))]
            return {"start": a, "end": b, "total": len(rows), "auras": rows[:limit]}

    def by_token(conn, token: str) -> Dict[str, Any]:
        row = conn.execute("SELECT group_id, character_id FROM group_shares WHERE token=?", (token,)).fetchone()
        if row:
            s = pick((every if row["group_id"].startswith("solo") else sessions)(conn, row["character_id"]), row["group_id"])
            if s:
                return s
        raise HTTPException(404, "no such group session")

    # ------------------------------------------------ a session in parts
    # A party is kept whole, from joining to leaving, but what people look for in it is usually one
    # dungeon run, and a long evening holds runs, quests along the road and members coming and going.
    # So it is cut into parts: each run of a dungeon, the same dungeon run again in a row taken
    # together, and the fighting outside, cut where the members change or the fighting stops a while.
    # A part is addressed by appending "~<start>-<end>" (epoch seconds) to the link's token, "~auto"
    # for the part shown first (the dungeon) and "~all" for the whole; every shared answer below then
    # covers that stretch alone.
    RUN_GAP = 30 * 60 * 1000          # out of the dungeon longer than this: the next time in is another run
    PART_CACHE: Dict[Any, Dict[str, Any]] = {}

    def iso_s(sec: int) -> str:
        return datetime.fromtimestamp(sec, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def copy_of(conn, cid: str, a: int, b: int) -> Optional[str]:
        """Which copy of a dungeon a stretch (ms) was fought in, from the combat log: a creature's id is
        Creature-0-<server>-<map>-<copy>-<npc>-<spawn>, and a dungeon reset (another run) is another copy,
        while going out after a wipe and back in is the same one."""
        found: Counter = Counter()
        for r in conn.execute("SELECT guid FROM combat_hits WHERE character_id=? AND ts>=? AND ts<=? "
                              "AND guid LIKE 'Creature-%' LIMIT 500", (cid, a, b)):
            p = r["guid"].split("-")
            if len(p) >= 7:
                found["-".join((p[2], p[3], p[4]))] += 1
        return found.most_common(1)[0][0] if found else None

    def parts_of(conn, s: Dict[str, Any]) -> Dict[str, Any]:
        key = (s["character_id"], s["group_id"], s["started_at"], s["ended_at"])
        if key not in PART_CACHE:
            if len(PART_CACHE) > 300:
                PART_CACHE.clear()
            PART_CACHE[key] = cut(conn, s)
        return PART_CACHE[key]

    NEAR = 10.0                       # on the map (percent of its width): this close to the recorder is near
    STALE = 15 * 60 * 1000            # a member's last position older than this tells nothing
    APART = 10                        # minutes: a group split up for less than this is not cut apart

    def presence(conn, s: Dict[str, Any], a: int, b: int):
        """Minute by minute from a to b (ms), whether each member was near the recorder: True near, False
        away, None not known (or not in the group then). Near: fighting in the recorder's combat log, which
        only reaches that far, or a position on the recorder's map within NEAR. Away: a position on that
        map further off, or none on it while the others' positions keep coming (the game gives positions
        only for members on the same map). Also how often each member fought, and how much was fought."""
        cid, names = s["character_id"], [m["name"] for m in s["members"]]
        n = max(1, -(-(b - a) // 60000))
        if not names:
            return {}, Counter(), 0
        fought: Dict[str, set] = {}
        hits: Counter = Counter()
        for r in conn.execute("SELECT who, (ts-?)/60000 m, COUNT(*) c FROM combat_hits WHERE character_id=? AND ts>=? AND ts<=? "
                              "GROUP BY who, m", (a, cid, a, b)):
            fought.setdefault(r["who"], set()).add(r["m"])
            hits[r["who"]] += r["c"]
        rows = conn.execute("SELECT event_type, timestamp, payload_json FROM events WHERE character_id=? AND timestamp>=? "
                            "AND timestamp<=? AND event_type IN ('LOCATION_SAMPLE','PARTY_POSITIONS') ORDER BY timestamp, event_id",
                            (cid, iso_s((a - STALE) // 1000), iso_s(b // 1000 + 1))).fetchall()
        spans = {m["name"]: [(_ms(j), _ms(l) if l else 2 ** 62) for j, l in m.get("spans") or []] for m in s["members"]}
        out: Dict[str, List[Optional[bool]]] = {x: [None] * n for x in names}
        me, last, busy, k = None, {}, {}, 0
        for i in range(n):
            t = min(b, a + (i + 1) * 60000)
            while k < len(rows) and _ms(rows[k]["timestamp"]) <= t:
                r, k = rows[k], k + 1
                p = json.loads(r["payload_json"])
                if not isinstance(p.get("map_id"), int):
                    continue
                if r["event_type"] == "LOCATION_SAMPLE":
                    if isinstance(p.get("x"), (int, float)) and isinstance(p.get("y"), (int, float)):
                        me = (p["map_id"], p["x"], p["y"])
                elif isinstance(p.get("members"), dict):
                    tt = _ms(r["timestamp"])
                    busy[p["map_id"]] = tt
                    for name, xy in p["members"].items():
                        if isinstance(xy, dict) and isinstance(xy.get("x"), (int, float)) and isinstance(xy.get("y"), (int, float)):
                            last[name] = (p["map_id"], xy["x"], xy["y"], tt)
            for x in names:
                if not any(j <= t and l >= t - 60000 for j, l in spans.get(x) or [(0, 2 ** 62)]):
                    continue                          # not in the group then
                if i in fought.get(x, ()):
                    out[x][i] = True
                elif me is not None:
                    l = last.get(x)
                    if l and l[0] == me[0] and t - l[3] <= STALE:
                        out[x][i] = ((l[1] - me[1]) ** 2 + (l[2] - me[2]) ** 2) ** 0.5 <= NEAR
                    elif busy.get(me[0], -STALE) > t - 5 * 60000:
                        out[x][i] = False
        return out, hits, sum(hits.values())

    def away_in(conn, s: Dict[str, Any], windows: List[Any]) -> List[str]:
        """The members who were away from the recorder for most of these stretches (ms): mostly seen far
        off, or never once in a combat log full of fighting."""
        near: Counter = Counter()
        far: Counter = Counter()
        known: Counter = Counter()
        hits: Counter = Counter()
        total = 0
        for a, b in windows:
            st, h, tot = presence(conn, s, a, b)
            hits.update(h)
            total += tot
            for x, v in st.items():
                near[x] += v.count(True)
                far[x] += v.count(False)
                known[x] += 1
        return [x for x in known if (far[x] >= 3 and near[x] < 0.25 * (near[x] + far[x]))
                or (total >= 100 and not hits[x] and not near[x])]

    def by_company(conn, s: Dict[str, Any], x: int, y: int) -> List[List[int]]:
        """A stretch (ms) cut where the group split up, or came together again, for APART minutes or more."""
        st = presence(conn, s, x, y)[0]
        if not st:
            return [[x, y]]
        n = len(next(iter(st.values())))
        now: Dict[str, bool] = {}
        runs: List[List[Any]] = []                    # [first minute, last minute, who was away]
        for i in range(n):
            for name, v in st.items():
                if v[i] is not None:
                    now[name] = v[i]
            apart = frozenset(nm for nm, v in now.items() if v is False)
            if runs and runs[-1][2] == apart:
                runs[-1][1] = i
            else:
                runs.append([i, i, apart])
        kept: List[List[Any]] = []
        for r in runs:                                # a short while apart (or together) belongs to the stretch before
            if kept and (r[1] - r[0] + 1 < APART or kept[-1][2] == r[2]):
                kept[-1][1] = r[1]
            else:
                kept.append(r)
        if len(kept) > 1 and kept[0][1] - kept[0][0] + 1 < APART:
            kept[1][0] = kept[0][0]
            kept.pop(0)
        return [[x + r[0] * 60000 if j else x, x + (r[1] + 1) * 60000 - 1000 if j < len(kept) - 1 else y]
                for j, r in enumerate(kept)]

    def by_zone(conn, cid: str, x: int, y: int) -> List[List[int]]:
        """A stretch alone (ms) cut where the character went on to another zone for ZONE_STAY minutes or more,
        minute by minute from its position samples."""
        n = max(1, -(-(y - x) // 60000))
        per: List[Counter] = [Counter() for _ in range(n)]
        for r in conn.execute("SELECT timestamp, payload_json FROM events WHERE character_id=? AND event_type='LOCATION_SAMPLE' "
                              "AND timestamp>=? AND timestamp<=?", (cid, iso_s(x // 1000), iso_s(-(-y // 1000)))):
            z = json.loads(r["payload_json"]).get("zone_name")
            if z:
                per[min(n - 1, max(0, (_ms(r["timestamp"]) - x) // 60000))][z] += 1
        zone, runs = None, []                         # [first minute, last minute, zone]
        for i in range(n):
            if per[i]:
                zone = per[i].most_common(1)[0][0]
            if runs and runs[-1][2] == zone:
                runs[-1][1] = i
            else:
                runs.append([i, i, zone])
        kept: List[List[Any]] = []
        for r in runs:                                # a short while elsewhere belongs to the stretch before
            if kept and (r[1] - r[0] + 1 < ZONE_STAY or kept[-1][2] == r[2] or r[2] is None):
                kept[-1][1] = r[1]
            else:
                kept.append(r)
        if len(kept) > 1 and (kept[0][1] - kept[0][0] + 1 < ZONE_STAY or kept[0][2] is None):
            kept[1][0] = kept[0][0]
            kept.pop(0)
        return [[x + r[0] * 60000 if j else x, x + (r[1] + 1) * 60000 - 1000 if j < len(kept) - 1 else y]
                for j, r in enumerate(kept)]

    def cut(conn, s: Dict[str, Any]) -> Dict[str, Any]:
        cid = s["character_id"]
        S, E = _ms(s["started_at"]), _ms(s["ended_at"]) + 999
        rows = conn.execute(
            "SELECT event_type, timestamp, payload_json FROM events WHERE character_id=? AND timestamp>=? AND timestamp<=? "
            "AND event_type IN ('INSTANCE_ENTERED','INSTANCE_LEFT','ENCOUNTER_END','GROUP_MEMBER_JOINED','GROUP_MEMBER_LEFT',"
            "'MOB_KILLED','QUEST_COMPLETED') ORDER BY timestamp, event_id", (cid, s["started_at"], s["ended_at"])).fetchall()
        stays: List[Dict[str, Any]] = []
        here = None                                   # the stay in a dungeon going on
        bosses: List[Any] = []                        # (ms, name, success)
        acts: List[int] = []                          # kills and quests: fighting even without a combat log
        kills: List[int] = []
        changes: List[int] = []                       # members joining or leaving
        for r in rows:
            p = json.loads(r["payload_json"])
            t, kind = _ms(r["timestamp"]), r["event_type"]
            if kind == "INSTANCE_ENTERED":
                here = {"a": t, "b": E, "id": p.get("instance_id") or p.get("name"), "name": p.get("name")}
                stays.append(here)
            elif kind == "INSTANCE_LEFT":
                if here is None and not stays:        # the session began inside it
                    stays.append({"a": S, "b": t, "id": p.get("instance_id") or p.get("name"), "name": p.get("name")})
                elif here is not None:
                    here["b"] = t
                here = None
            elif kind == "ENCOUNTER_END" and p.get("name"):
                bosses.append((t, p["name"], bool(p.get("success"))))
            elif kind in ("MOB_KILLED", "QUEST_COMPLETED"):
                acts.append(t)
                if kind == "MOB_KILLED":
                    kills.append(t)
            elif not p.get("update"):
                changes.append(t)
        runs: List[Dict[str, Any]] = []
        for st in stays:
            st["copy"] = copy_of(conn, cid, st["a"], st["b"])
            st["bosses"] = [x for x in bosses if st["a"] <= x[0] <= st["b"]]
            last = runs[-1] if runs else None
            same = last is not None and last["id"] == st["id"] and st["a"] - last["b"] <= RUN_GAP
            if same and last["copy"] and st["copy"]:
                same = last["copy"] == st["copy"]
            elif same:                                # no combat log: a boss beaten again means a reset
                beaten = {n for _, n, ok in last["bosses"] if ok}
                same = not any(n in beaten for _, n, ok in st["bosses"] if ok)
            if same:
                last.update(b=st["b"], copy=last["copy"] or st["copy"], bosses=last["bosses"] + st["bosses"], entries=last["entries"] + 1)
            else:
                runs.append({**st, "entries": 1})
        # the fighting outside the runs: stretches of hits (and kills) with no long pause, cut where the members change
        # (in a group) or the zone does (alone)
        gap = SOLO_PART_GAP if s.get("solo") else FIELD_GAP
        spans = []
        edges = conn.execute(
            "SELECT ts, prev, nxt FROM (SELECT ts, LAG(ts) OVER (ORDER BY ts) prev, LEAD(ts) OVER (ORDER BY ts) nxt "
            "FROM combat_hits WHERE character_id=? AND ts>=? AND ts<=? AND way IN ('out','in')) "
            "WHERE prev IS NULL OR nxt IS NULL OR ts-prev>? OR nxt-ts>?", (cid, S, E, gap, gap)).fetchall()
        start = None
        for e in edges:
            if e["prev"] is None or e["ts"] - e["prev"] > gap:
                start = e["ts"]
            if e["nxt"] is None or e["nxt"] - e["ts"] > gap:
                spans.append([e["ts"] if start is None else start, e["ts"]])
                start = None
        spans += [[t, t] for t in acts]
        spans.sort()
        merged: List[List[int]] = []
        for a, b in spans:
            if merged and a - merged[-1][1] <= gap:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        outside: List[List[int]] = []
        for a, b in merged:                           # what of it lies outside every run
            pieces = [[a, b]]
            for r in runs:
                nxt = []
                for x, y in pieces:
                    if y < r["a"] or x > r["b"]:
                        nxt.append([x, y])
                        continue
                    if x < r["a"]:
                        nxt.append([x, r["a"] - 1000])
                    if y > r["b"]:
                        nxt.append([r["b"] + 1000, y])
                pieces = nxt
            for x, y in pieces:                       # cut where members change, but not into scraps of minutes
                for c in changes:
                    if x + 5 * 60000 < c < y - 5 * 60000:
                        outside.append([x, c])
                        x = c
                outside.append([x, y])
        if s.get("solo"):
            outside = [q for x, y in outside for q in (by_zone(conn, cid, x, y) if y - x >= 2 * ZONE_STAY * 60000 else [[x, y]])]
        else:
            outside = [q for x, y in outside for q in (by_company(conn, s, x, y) if y - x >= 2 * APART * 60000 else [[x, y]])]
        field = [p for p in outside if p[1] - p[0] >= SOLO_SHORTEST or any(p[0] <= t <= p[1] for t in acts)]

        def zones_in(a: int, b: int) -> List[str]:
            seen: Counter = Counter()
            for r in conn.execute("SELECT payload_json FROM events WHERE character_id=? AND event_type='LOCATION_SAMPLE' "
                                  "AND timestamp>=? AND timestamp<=?", (cid, iso_s(a // 1000), iso_s(-(-b // 1000)))):
                z = json.loads(r["payload_json"]).get("zone_name")
                if z:
                    seen[z] += 1
            if not seen and b - a < 5 * 60000:          # a moment (a quest handed in): where the character was around it
                return zones_in(a - 3 * 60000, b + 3 * 60000)
            return [z for z, _ in seen.most_common(2)]

        def who(a: int, b: int) -> List[str]:
            """The members in the group for a good part of a stretch (not one who left a moment after it began)."""
            out = []
            for m in s["members"]:
                stayed = sum(max(0, min(b, _ms(l) if l else b) - max(a, _ms(j))) for j, l in m.get("spans") or [])
                if stayed >= min(120000, (b - a) / 2) or not m.get("spans"):
                    out.append(m["name"])
            return out

        def part(kind: str, a: int, b: int, **more) -> Dict[str, Any]:
            a, b = a // 1000, -(-b // 1000)
            members = who(a * 1000, b * 1000 + 999)
            away = [x for x in away_in(conn, s, [(a * 1000, b * 1000 + 999)]) if x in members] if kind != "dungeons" else []
            return {"id": f"{a}-{b}", "kind": kind, "started_at": iso_s(a), "ended_at": iso_s(b), "duration": b - a,
                    "kills": sum(1 for t in kills if a * 1000 <= t <= b * 1000 + 999), "members": members, "away": away, **more}

        found: List[Dict[str, Any]] = []
        count: Counter = Counter()
        for r in runs:
            count[r["name"]] += 1
            found.append(part("dungeon", r["a"], r["b"], name=r["name"], run=count[r["name"]], entries=r["entries"],
                              bosses=[{"name": n, "success": ok} for _, n, ok in r["bosses"]]))
        for a, b in field:
            found.append(part("field", a, b, name="、".join(zones_in(a, b)) or None))
        found.sort(key=lambda p: p["started_at"])
        # the same dungeon again and again in a row, with nothing much in between: also taken together
        for p in found:
            if p["kind"] == "dungeon" and count[p["name"]] < 2:
                p.pop("run")
        chapters: List[Dict[str, Any]] = []
        row: List[Dict[str, Any]] = []
        for p in found + [None]:
            if p is not None and p["kind"] == "dungeon" and (not row or row[0]["name"] == p["name"]):
                row.append(p)
                continue
            if p is not None and p["kind"] == "field" and row and p["duration"] < 10 * 60:
                continue                              # a short stop outside between runs
            if len(row) >= 2:
                ch = part("dungeons", _ms(row[0]["started_at"]), _ms(row[-1]["ended_at"]), name=row[0]["name"], runs=len(row),
                          bosses=[x for q in row for x in q["bosses"]])
                for q in row:
                    q["within"] = ch["id"]
                ch["away"] = [x for x in ch["members"] if all(x in q["away"] for q in row)]
                chapters.append(ch)
            row = [p] if p is not None and p["kind"] == "dungeon" else []
        for ch in chapters:
            found.insert(next(i for i, p in enumerate(found) if p.get("within") == ch["id"]), ch)
        tops = [p for p in found if p["kind"] in ("dungeons", "dungeon") and not p.get("within")]
        best = max(tops, key=lambda p: (sum(1 for x in p["bosses"] if x["success"]), p["duration"]), default=None)
        return {"items": found, "default": best["id"] if best else None}

    def narrow(conn, windows: List[List[int]]) -> None:
        """For the rest of this connection, the session's records outside these stretches (epoch seconds)
        are not there: temporary views of the same names stand in front of the tables (SQLite looks in
        the temporary schema first), so every question asked on it sees the chosen parts alone."""
        ms = " OR ".join(f"(ts>={a * 1000} AND ts<={b * 1000 + 999})" for a, b in windows)
        at = lambda col: " OR ".join(f"({col}>='{iso_s(a)}' AND {col}<='{iso_s(b)}')" for a, b in windows)   # noqa: E731
        conn.execute(f"CREATE TEMP VIEW combat_hits AS SELECT * FROM main.combat_hits WHERE {ms}")
        conn.execute(f"CREATE TEMP VIEW events AS SELECT * FROM main.events WHERE {at('timestamp')}")
        conn.execute(f"CREATE TEMP VIEW screenshots AS SELECT * FROM main.screenshots WHERE {at('taken_at')}")

    def opening(conn, s: Dict[str, Any], default: Optional[str]) -> Optional[str]:
        """The part a page opens on: the default one, unless it has no narration and something else of the
        session has, then that ("all" for the whole session first, else the part told that begins first)."""
        gid = s["group_id"]
        if not dbconn.has_table(conn, "group_narrations"):                 # no narration kept on this server
            return default
        rows = conn.execute("SELECT group_id, lines_json FROM group_narrations WHERE character_id=? AND (group_id=? OR substr(group_id, 1, ?)=?)",
                            (s["character_id"], gid, len(gid) + 1, gid + "~")).fetchall()
        told = {r["group_id"].partition("~")[2] or "all" for r in rows if r["lines_json"] not in ("[]", "")}
        if not told or default in told:
            return default
        if "all" in told:
            return "all"
        return min(told, key=lambda k: int(k.split("-")[0]) if k.split("-")[0].isdigit() else 2 ** 62)

    def shared(conn, token: str) -> Dict[str, Any]:
        """The session behind a link, or parts of it (see above): "~<start>-<end>", several joined by
        commas. Then it runs from the first part's start to the last one's end, as long as the parts
        together, with the members who were in the group during them (`away` when they were far from
        the recorder most of the time), and the whole session under "whole"; what lies between the
        parts is left out of every answer on this connection."""
        base, _, want = token.partition("~")
        for name in ("combat_hits", "events", "screenshots"):    # asked again on the same connection: start whole
            conn.execute(f"DROP VIEW IF EXISTS temp.{name}")
        s = by_token(conn, base)
        info = parts_of(conn, s)
        if want in ("", "all"):
            return {**s, "parts_info": info}
        if want == "auto":
            want = opening(conn, s, info["default"])
            if not want or want == "all":
                return {**s, "parts_info": info}
        S, E = _ms(s["started_at"]) // 1000, _ms(s["ended_at"]) // 1000
        wins: List[List[int]] = []
        for piece in want.split(",")[:60]:
            try:
                a, b = (int(x) for x in piece.split("-"))
            except ValueError:
                raise HTTPException(404, "no such part of the session")
            a, b = max(a, S), min(b, E)
            if b > a:
                wins.append([a, b])
        wins.sort()
        merged: List[List[int]] = []
        for a, b in wins:
            if merged and a <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        if not merged:
            raise HTTPException(404, "no such part of the session")
        a, b = merged[0][0], merged[-1][1]
        inside = lambda j, l: any(j <= y and (l is None or l >= x) for x, y in merged)   # noqa: E731
        away = set(away_in(conn, s, [(x * 1000, y * 1000 + 999) for x, y in merged]))
        members = []
        for m in s["members"]:
            stays = [sp for sp in m.get("spans") or [] if inside(_ms(sp[0]) // 1000, sp[1] and _ms(sp[1]) // 1000)]
            stayed = sum(max(0, min(y, _ms(sp[1]) // 1000 if sp[1] else y) - max(x, _ms(sp[0]) // 1000))
                         for sp in stays for x, y in merged)
            if (stays and stayed >= min(120, sum(y - x for x, y in merged) / 2)) or not m.get("spans"):
                members.append({**m, "left": bool(stays) and stays[-1][1] is not None and _ms(stays[-1][1]) // 1000 < b,
                                **({"away": True} if m["name"] in away else {})})
        if len(merged) > 1:
            narrow(conn, merged)
        return {**s, "started_at": iso_s(a), "ended_at": iso_s(b), "duration": sum(y - x for x, y in merged),
                "ongoing": s["ongoing"] and b >= E, "members": members, "whole": s, "parts_info": info,
                "part": ",".join(f"{x}-{y}" for x, y in merged), "windows": merged}

    def told_by(conn, token: str) -> Dict[str, Any]:
        """The session behind a link as its narration, music and film are kept: the plain token is the whole
        session, "~<part>" (as above; "~auto" the part a page opens on) that part, kept apart from the whole
        and from other parts under a group id of its own, "<group id>~<part>". `token` is the link's token,
        `whole_group_id` the session's own group id."""
        base = token.partition("~")[0]
        s = shared(conn, token)
        if not s.get("part"):
            return {**s, "token": base, "whole_group_id": s["group_id"]}
        return {**s, "group_id": f"{s['group_id']}~{s['part']}", "token": f"{base}~{s['part']}", "whole_group_id": s["group_id"]}

    def told_detail(conn, s: Dict[str, Any]) -> Dict[str, Any]:
        """detail() of what told_by() gave, on a connection of its own: several parts leave out what lies between."""
        for name in ("combat_hits", "events", "screenshots"):
            conn.execute(f"DROP VIEW IF EXISTS temp.{name}")
        if len(s.get("windows") or []) > 1:
            narrow(conn, s["windows"])
        return detail(conn, s)

    @app.get("/api/v1/shared/party/{token}")
    def shared_party(token: str):
        """One group session, readable by anyone who has its link; with "~<part>" after the token,
        one part of it, or several joined by commas (`windows`: the stretches, epoch seconds). `parts` lists the session's parts (dungeon runs, the same dungeon run in a row
        taken together, the fighting outside), `part` is the one shown ("all" for the whole session)
        and `default_part` the one a page opens on."""
        with db() as conn:
            s = shared(conn, token)
            whole = s.get("whole", s)
            out = detail(conn, s)
            p = s["parts_info"]
            out.update(parts=p["items"], default_part=p["default"] or "all", part=s.get("part") or "all", windows=s.get("windows"),
                       whole={k: whole[k] for k in ("started_at", "ended_at", "duration", "ongoing")})
            return out

    def window(conn, token: str, start: Optional[int], end: Optional[int]):
        """The session behind a link, and a stretch of time (in ms) that never leaves it."""
        s = shared(conn, token)
        a, b = _ms(s["started_at"]), _ms(s["ended_at"]) + 999
        who = conn.execute("SELECT name FROM characters WHERE id=?", (s["character_id"],)).fetchone()
        return s["character_id"], max(a, start or a), min(b, end or b), (who["name"] if who else None) or "我"

    @app.get("/api/v1/shared/party/{token}/skills")
    def shared_skills(token: str, enemy: Optional[str] = None, start: Optional[int] = None, end: Optional[int] = None):
        """Ability statistics, for everything fought or one kind of enemy."""
        with db() as conn:
            cid, a, b, me = window(conn, token, start, end)
            return {"skills": combat.skills(conn, cid, a, b, me, enemy), "enemies": combat.enemies(conn, cid, a, b)}

    @app.get("/api/v1/shared/party/{token}/research")
    def shared_research(token: str):
        """The deeper questions: how each enemy defended, level gaps, pets, shot rhythm, costs."""
        with db() as conn:
            s = shared(conn, token)
            cid, a, b, me = window(conn, token, None, None)
            who = conn.execute("SELECT level FROM characters WHERE id=?", (cid,)).fetchone()
            levels = {m["name"]: m["level"] for m in s["members"] if m.get("level")}
            lv = level_at(conn, cid, datetime.fromtimestamp(b // 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), who["level"] if who else None)
            if lv:
                levels[me] = lv
            return {"defence": combat.defence(conn, cid, a, b, me, world.npc_info if world else None),
                    "level_gaps": combat.level_gaps(conn, cid, a, b, me, levels), "levels": levels,
                    "pets": combat.pets(conn, cid, a, b, me), "autoshot": combat.autoshot(conn, cid, a, b, me),
                    "casts": combat.casts(conn, cid, a, b, me), "dots": combat.dots(conn, cid, a, b, me),
                    "buffs": combat.buffs(conn, cid, a, b, me), "debuffs": combat.debuffs(conn, cid, a, b, me),
                    "guard": combat.guard(conn, cid, a, b, me),
                    "heals": combat.heals(conn, cid, a, b, me), "activity": combat.activity(conn, cid, a, b, me)}

    @app.get("/api/v1/shared/party/{token}/heals")
    def shared_heals(token: str, start: Optional[int] = None, end: Optional[int] = None):
        """For the session's page: each healing ability within a stretch of the session (ms), to
        set one fight beside another."""
        with db() as conn:
            cid, a, b, me = window(conn, token, start, end)
            return {"heals": combat.heals(conn, cid, a, b, me), "start": a, "end": b}

    @app.get("/api/v1/shared/party/{token}/heal-times")
    def shared_heal_times(token: str):
        """For the session's page: every second in which anything was healed, so the fights
        without any healing can be left out of the choice."""
        with db() as conn:
            cid, a, b, me = window(conn, token, None, None)
            return {"seconds": combat.heal_seconds(conn, cid, a, b)}

    @app.get("/api/v1/shared/party/{token}/across")
    def shared_across(token: str, who: str, spell: str, pet: bool = False):
        """For the session's page: one member's ability against each kind of enemy."""
        with db() as conn:
            cid, a, b, me = window(conn, token, None, None)
            return {"targets": combat.across(conn, cid, a, b, me, who, spell, pet)}

    @app.get("/api/v1/shared/party/{token}/aggro")
    def shared_aggro(token: str):
        """For the session's page: threat in each fight of the session, with every reading."""
        from . import threat
        with db() as conn:
            cid, a, b, me = window(conn, token, None, None)
            iso = lambda ms: datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            return {"fights": threat.fights(conn, cid, iso(a), iso(b), me, series=True, limit=300)}

    @app.get("/api/v1/shared/party/{token}/auras")
    def shared_auras(token: str):
        """For the session's page: every buff and debuff on the group, with its times."""
        with db() as conn:
            cid, a, b, me = window(conn, token, None, None)
            rows = [x for x in combat.auras(conn, cid, a, b, me) if not x["on_enemy"]]
            return {"start": a, "end": b, "auras": rows[:5000]}

    @app.get("/api/v1/combat/npcs")
    def npc_database(character_id: str, scope: Optional[str] = Depends(can_read)):
        """Everything this character's logs have shown about each kind of enemy, over all time."""
        if scope is not None and character_id != scope:
            raise HTTPException(403, "this link only covers one character")
        with db() as conn:
            who = conn.execute("SELECT name FROM characters WHERE id=?", (character_id,)).fetchone()
            return {"items": combat.defence(conn, character_id, 0, 2 ** 62, (who["name"] if who else None) or "我",
                                            world.npc_info if world else None)}

    @app.get("/api/v1/shared/party/{token}/amounts")
    def shared_amounts(token: str, spell: str, pet: bool = False, enemy: Optional[str] = None,
                       start: Optional[int] = None, end: Optional[int] = None):
        """For the session's page: every landed hit of one ability, per member, to draw its spread."""
        with db() as conn:
            cid, a, b, me = window(conn, token, start, end)
            return {"members": combat.amounts(conn, cid, a, b, me, spell, pet, enemy)}

    @app.get("/api/v1/shared/party/{token}/dps")
    def shared_dps(token: str, start: Optional[int] = None, end: Optional[int] = None, step: int = 5):
        """For the session's page: damage per member in time slices, own and pet apart."""
        with db() as conn:
            cid, a, b, me = window(conn, token, start, end)
            return combat.dps(conn, cid, a, b, me, step)

    @app.get("/api/v1/shared/party/{token}/timeline")
    def shared_timeline(token: str, start: Optional[int] = None, end: Optional[int] = None, enemy: Optional[str] = None):
        """For the session's page: a stretch of time (half an hour at most) hit by hit and cast by cast."""
        with db() as conn:
            cid, a, b, me = window(conn, token, start, end)
            return combat.timeline(conn, cid, a, min(b, a + 30 * 60 * 1000), me, enemy)

    @app.get("/api/v1/shared/party/{token}/fights")
    def shared_fights(token: str, start: Optional[int] = None, end: Optional[int] = None):
        """For the session's page: the session cut into fights (no pause in the attacks longer than
        eight seconds), each with when, how long, the damage dealt and the enemies hit."""
        with db() as conn:
            cid, a, b, me = window(conn, token, start, end)
            return {"items": combat.fights(conn, cid, a, b)}

    @app.get("/api/v1/shared/party/{token}/hits")
    def shared_hits(token: str, start: Optional[int] = None, end: Optional[int] = None, limit: int = 600):
        """For the session's page: hits, misses, heals, auras and deaths of a stretch of time, oldest first."""
        with db() as conn:
            cid, a, b, me = window(conn, token, start, end)
            return {"items": combat.events(conn, cid, a, b, me, max(1, min(limit, 2000)))}

    @app.get("/api/v1/shared/party/{token}/hits.csv")
    def shared_csv(token: str):
        """Every row of the session, for a spreadsheet or another program."""
        with db() as conn:
            cid, a, b, me = window(conn, token, None, None)
            text = "".join(combat.csv_lines(conn, cid, a, b, me))
        return Response("\ufeff" + text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="combat-hits.csv"'})

    @app.get("/api/v1/shared/party/{token}/hits.json")
    def shared_json(token: str):
        """Every row of the session as JSON: column names once, then the rows."""
        with db() as conn:
            cid, a, b, me = window(conn, token, None, None)
            cols = ("ts",) + combat.COLUMNS[2:]
            rows = [list(r) for r in conn.execute(f"SELECT {', '.join(cols)} FROM combat_hits WHERE character_id=? "
                                                  "AND ts>=? AND ts<=? ORDER BY ts, pos", (cid, a, b))]
        for row in rows:
            row[2] = row[2] or me
        return {"columns": cols, "rows": rows}

    @app.get("/api/v1/shared/party/{token}/map/{map_id}")
    def shared_map(token: str, map_id: int):
        """For the session's page: the background image of a map the session visited."""
        with db() as conn:
            s = shared(conn, token)
            seen = conn.execute("SELECT 1 FROM events WHERE character_id=? AND map_id=? AND timestamp>=? "
                                "AND timestamp<=? LIMIT 1",
                                (s["character_id"], map_id, s["started_at"], s["ended_at"])).fetchone()
        path = os.path.join(maps_dir, f"{map_id}.jpg")
        if not seen or not os.path.isfile(path):
            raise HTTPException(404, "no image for this map")
        return FileResponse(path, media_type="image/jpeg")

    @app.get("/api/v1/shared/party/{token}/around/{map_id}")
    def shared_around(token: str, map_id: int, reach: float = Query(3.0, gt=0, le=8)):
        """For the session's replay: what the world database knows to stand near the way the session
        went on one of its maps (monsters, people, ore, herbs, fires, crates), in map percent.
        Nothing when no world data is installed."""
        with db() as conn:
            maps = [m for m in detail(conn, shared(conn, token))["maps"] if m["map_id"] == map_id]
        if not maps:
            raise HTTPException(404, "the session was not on this map")
        out: Dict[str, Any] = {"map_id": map_id, "reach": reach, "npcs": {}, "objects": {}, "spawns": []}
        way: List[Any] = []                      # the way, thinned to steps of a third of a percent
        for lists in [maps[0]["points"]] + list(maps[0]["members"].values()):
            last = None
            for p in lists:
                if not isinstance(p[1], (int, float)) or not isinstance(p[2], (int, float)):
                    continue
                if last is None or abs(p[1] - last[0]) + abs(p[2] - last[1]) >= 0.3:
                    # a jump across the map (a hearthstone, a boat) is not a way that was walked
                    way.append((last if last and abs(p[1] - last[0]) + abs(p[2] - last[1]) < 12 else (p[1], p[2]),
                                (p[1], p[2])))
                    last = (p[1], p[2])
        if not way or world is None or not world.available():
            return out
        way = way[:600]
        xs, ys = [p[0] for seg in way for p in seg], [p[1] for seg in way for p in seg]

        def off(x: float, y: float) -> float:
            best = 1e9
            for (ax, ay), (bx, by) in way:
                dx, dy = bx - ax, by - ay
                f = 0.0 if not (dx or dy) else max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / (dx * dx + dy * dy)))
                best = min(best, (x - ax - dx * f) ** 2 + (y - ay - dy * f) ** 2)
            return best ** 0.5

        def named(name: Optional[str]) -> bool:      # some are listed with the English name as the translation
            return bool(name) and any("一" <= ch <= "鿿" for ch in name)

        with world.conn() as c:
            near = []
            for r in c.execute("SELECT kind, entity_id, x, y FROM world_spawns WHERE ui_map_id=? AND x BETWEEN ? AND ? "
                               "AND y BETWEEN ? AND ?", (map_id, min(xs) - reach, max(xs) + reach,
                                                         min(ys) - reach, max(ys) + reach)):
                d = off(r["x"], r["y"])
                if d <= reach:
                    near.append((d, r["kind"], r["entity_id"], r["x"], r["y"]))
            near.sort()
            for _, kind, eid, x, y in near[:1500]:
                known = out["npcs"] if kind == "npc" else out["objects"]
                if eid not in known:
                    if kind == "npc":
                        n = c.execute("SELECT name_zh, min_level, rank, reaction FROM world_npcs WHERE npc_id=?",
                                      (eid,)).fetchone()
                        # without a name in the game's language it is not something a player meets
                        known[eid] = {"name": n["name_zh"], "level": n["min_level"], "rank": n["rank"],
                                      "side": n["reaction"]} if n and named(n["name_zh"]) and (n["min_level"] or 0) <= 63 else None
                    else:
                        n = c.execute("SELECT name_zh FROM world_objects WHERE object_id=?", (eid,)).fetchone()
                        known[eid] = n["name_zh"] if n and named(n["name_zh"]) else None
                if known[eid] is not None:
                    out["spawns"].append([kind[0], eid, round(x, 2), round(y, 2)])
        for key in ("npcs", "objects"):
            out[key] = {k: v for k, v in out[key].items() if v is not None}
        return out

    @app.get("/api/v1/shared/party/{token}/sky/{map_id}")
    def shared_sky(token: str, map_id: int):
        """For the session's replay: the sky and fog the game shows over one of the session's maps.
        `lights` are the game's own, [x, y in map percent, full within (yards), gone beyond (yards),
        set]; the one that reaches 0 is seen wherever no other is. `sets` give each set at its times
        of the day (0..2880, noon 1440): [time, the sky from the top down to the horizon in five
        colours, fog, sun, sunlight, shade, how far the fog lets one see (yards, 0 unknown), where it
        begins as a share of that, clouds]. `size` is the map across and down in yards.
        Nothing when the world database has no lights or does not know where the map lies."""
        with db() as conn:
            if not any(m["map_id"] == map_id for m in detail(conn, shared(conn, token))["maps"]):
                raise HTTPException(404, "the session was not on this map")
        out: Dict[str, Any] = {"map_id": map_id, "size": None, "lights": [], "sets": {}}
        if world is None or not world.available():
            return out
        with world.conn() as c:
            try:
                m = c.execute("SELECT instance_id, x_min, x_max, y_min, y_max FROM world_uimaps WHERE ui_map_id=? "
                              "AND x_min IS NOT NULL", (map_id,)).fetchone()
                rows = c.execute("SELECT * FROM world_lights WHERE instance_id=?", (m["instance_id"],)).fetchall() if m else []
            except sqlite3.OperationalError:         # a world database from before these tables
                return out
            if not rows:
                return out
            wide, tall = m["y_max"] - m["y_min"], m["x_max"] - m["x_min"]
            out["size"] = [round(wide, 1), round(tall, 1)]
            for r in rows:
                end = r["falloff_end"] or 0
                # a light far above or below the ground is some other place's (a cave, a room in the sky)
                if end and (not -300 <= r["z"] <= 500 or end < 50 or not m["x_min"] - end < r["x"] < m["x_max"] + end
                            or not m["y_min"] - end < r["y"] < m["y_max"] + end):
                    continue
                out["lights"].append([round((m["y_max"] - r["y"]) / wide * 100, 2) if end else 0,
                                      round((m["x_max"] - r["x"]) / tall * 100, 2) if end else 0,
                                      round(min(r["falloff_start"] or 0, end), 1), round(end, 1), r["params_id"]])
            for pid in sorted({light[4] for light in out["lights"]}):
                out["sets"][pid] = [[k["time"], k["sky_top"], k["sky_middle"], k["sky_band1"], k["sky_band2"], k["sky_smog"],
                                     k["sky_fog"], k["sun"], k["direct"], k["ambient"], k["fog_end"],
                                     round(k["fog_scaler"], 3), round(k["cloud"], 2)]
                                    for k in c.execute("SELECT * FROM world_light_keys WHERE params_id=? ORDER BY time", (pid,))]
        return out

    @app.get("/api/v1/shared/party/{token}/shot/{shot_id}")
    def shared_shot(token: str, shot_id: str, thumb: bool = False):
        """A screenshot taken during that session, for anyone with the session's link."""
        with db() as conn:
            s = shared(conn, token)
            ok = shots is not None and conn.execute(
                "SELECT 1 FROM screenshots WHERE id=? AND character_id=? AND taken_at>=? AND taken_at<=?",
                (shot_id, s["character_id"], s["started_at"], s["ended_at"])).fetchone()
        path = shots.path(shot_id, thumb) if ok else None
        if not path or not os.path.isfile(path):
            raise HTTPException(404, "no such screenshot")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})

    if can_write is not None and claim is not None:               # 旁白: the session told in lines, over its replay
        from . import narration
        narration.register(app, db, told_by, told_detail, can_write, claim, world)

    # The 3D replay on the party page: its own script and three.js, served from here rather than a
    # CDN so the page keeps working without other sites. Loaded only when the replay is opened.
    ASSETS = {**{name: (name, "no-cache") for name in ("replay.js", "scenery.js", "figures.js", "themes.js", "parts.js", "shotinfo.js")},
              "three.module.min.js": (os.path.join("vendor", "three.module.min.js"), "public, max-age=2592000")}

    @app.get("/assets/{name}", include_in_schema=False)
    def asset(name: str):
        if name not in ASSETS:
            raise HTTPException(404, "no such file")
        path, cache = ASSETS[name]
        return FileResponse(os.path.join(os.path.dirname(__file__), path), media_type="text/javascript",
                            headers={"Cache-Control": cache})

    page_head: Dict[str, Callable] = {}           # cover.py puts its <meta> lines here (the link's preview)

    @app.get("/party/{token}", include_in_schema=False)
    def party_page(token: str, request: Request):
        # The page reads its data from its own address; only the lines a chat app reads for the link's
        # preview (title, who and when, the cover picture) are put in here.
        path = os.path.join(os.path.dirname(__file__), "party.html")
        heads = {"Cache-Control": "no-cache", "X-Robots-Tag": "noindex"}
        if "head" in page_head:
            try:
                extra = page_head["head"](token, request)
            except HTTPException:
                extra = ""
            except Exception:                    # the page itself never fails for want of a preview
                log.exception("cover preview for a party page")
                extra = ""
            with open(path, encoding="utf-8") as fh:
                text = fh.read()
            return HTMLResponse(text.replace("<title>冒險紀錄</title>", "<title>冒險紀錄</title>\n" + extra, 1) if extra else text,
                                headers=heads)
        return FileResponse(path, media_type="text/html", headers=heads)

    # for the narration back office: a session or a part of it, by its link's token (see told_by)
    return {"sessions": sessions, "brief": brief, "by_token": told_by, "detail": told_detail, "parts": parts_of,
            "page_head": page_head}
