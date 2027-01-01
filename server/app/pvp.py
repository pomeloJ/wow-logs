"""陣營交戰: the fights a character had with players of the other faction.

What is known comes from two places:

* the game's combat log (combat_hits, rows whose other unit is a Player- GUID): every hit the
  character (or its pet) gave or took, and who landed a killing blow. This has everything back to
  the first log sent, but it does not say what faction, race or class the other player was;
* the addon (0.4.21 on) writes ENEMY_PLAYER_SEEN when a player of the other faction is targeted or
  under the mouse (name, race, class, level, faction) and ENEMY_PLAYER_KILLED when one is killed by
  the character or a group member.

A player whose faction the addon never saw is taken to be of the other main faction (`guessed`):
in the open world the players one can fight are almost always that; a duel with someone of one's
own faction would be counted as well, unless it is a group member or someone the character healed.

The hits with one player are cut into 交手 (encounters) wherever a minute passes without one.
"""
import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import Depends, HTTPException, Query

GAP_MS = 60_000                               # a minute without a hit ends an encounter
OTHER = {"Alliance": "Horde", "Horde": "Alliance"}
FACTION_ZH = {"Alliance": "聯盟", "Horde": "部落"}
EVENTS = ("ENEMY_PLAYER_SEEN", "ENEMY_PLAYER_KILLED")


def _iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ms(text: str) -> Optional[int]:
    try:
        return int(datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def _short(name: Any) -> str:
    """The name the game shows: "某某-某伺服器" -> "某某"."""
    return str(name or "").split("-")[0]


def _where(conn, cid: str, ms: int) -> Optional[str]:
    """The zone the character was in at that moment: the last place recorded before it, within ten minutes."""
    row = conn.execute("SELECT timestamp, payload_json FROM events WHERE character_id=? AND event_type IN "
                       "('LOCATION_SAMPLE','ZONE_CHANGED','ENEMY_PLAYER_SEEN') AND timestamp<=? "
                       "ORDER BY timestamp DESC LIMIT 1", (cid, _iso(ms + 1000))).fetchone()
    if row is None or (_ms(row["timestamp"]) or 0) < ms - 600_000:
        return None
    try:
        p = json.loads(row["payload_json"] or "{}")
    except ValueError:
        return None
    return p.get("zone_name") or p.get("zone") or None


def summary(conn, cid: str, limit: int = 20) -> Dict[str, Any]:
    me = conn.execute("SELECT name, faction, guid FROM characters WHERE id=?", (cid,)).fetchone()
    if me is None:
        raise HTTPException(404, "no such character")
    mine, my_guid = me["faction"], me["guid"]

    # what the addon saw of each player: the latest look wins
    info: Dict[str, Dict[str, Any]] = {}
    by_name: Dict[str, str] = {}
    kills_seen: List[Dict[str, Any]] = []
    for r in conn.execute("SELECT event_type, timestamp, payload_json FROM events WHERE character_id=? AND event_type IN (?, ?) "
                          "ORDER BY timestamp", (cid, *EVENTS)).fetchall():
        try:
            p = json.loads(r["payload_json"] or "{}")
        except ValueError:
            continue
        if r["event_type"] == "ENEMY_PLAYER_SEEN" and isinstance(p.get("guid"), str):
            info[p["guid"]] = p
            if p.get("name"):
                by_name[p["name"]] = p["guid"]
        elif r["event_type"] == "ENEMY_PLAYER_KILLED":
            kills_seen.append({**p, "ms": _ms(r["timestamp"])})

    # a group member or anyone the character healed is a friend: a hit on them was a duel or a mind control
    friends = {r["guid"] for r in conn.execute("SELECT DISTINCT guid FROM combat_hits WHERE character_id=? AND way='heal' "
                                              "AND guid LIKE 'Player-%'", (cid,)).fetchall()}
    mates = set()
    for r in conn.execute("SELECT payload_json FROM events WHERE character_id=? AND event_type IN ('GROUP_JOINED','GROUP_MEMBER_JOINED')",
                          (cid,)).fetchall():
        try:
            p = json.loads(r["payload_json"] or "{}")
        except ValueError:
            continue
        mates.update(_short(m.get("name")) for m in p.get("members") or [] if isinstance(m, dict))
        mates.add(_short(p.get("name")))
    mates.discard("")
    hits = conn.execute("SELECT ts, way, pet, enemy, guid, amount, overkill FROM combat_hits WHERE character_id=? "
                        "AND who='' AND way IN ('out','in') AND guid LIKE 'Player-%' ORDER BY ts", (cid,)).fetchall()
    per: Dict[str, List[Any]] = defaultdict(list)
    names: Dict[str, str] = {}
    for h in hits:
        g = h["guid"]
        if g == my_guid or g in friends or _short(h["enemy"]) in ("", me["name"]) or _short(h["enemy"]) in mates:
            continue
        per[g].append(h)
        names[g] = h["enemy"]

    encounters: List[Dict[str, Any]] = []
    for g, rows in per.items():
        cur = None
        for h in rows:
            if cur is None or h["ts"] - cur["end"] > GAP_MS:
                cur = {"guid": g, "start": h["ts"], "end": h["ts"], "dealt": 0, "taken": 0, "won": False, "lost": False}
                encounters.append(cur)
            cur["end"] = h["ts"]
            amount = h["amount"] or 0
            killing = h["overkill"] is not None and h["overkill"] >= 0
            if h["way"] == "out":
                cur["dealt"] += amount
                cur["won"] = cur["won"] or killing
            elif not h["pet"]:
                cur["taken"] += amount
                cur["lost"] = cur["lost"] or killing
    # a kill the addon saw but the combat log has no hits for (the log was off, or a group member's blow)
    for k in kills_seen:
        g, t = k.get("victim_guid"), k.get("ms")
        if not isinstance(g, str) or t is None or k.get("killed_by"):
            continue
        same = [e for e in encounters if e["guid"] == g and e["start"] - 10_000 <= t <= e["end"] + 10_000]
        for e in same:
            e["won"] = True
        if same:
            continue
        names.setdefault(g, k.get("victim_name") or "")
        if k.get("race") or k.get("class"):
            info.setdefault(g, {"name": k.get("victim_name"), "race": k.get("race"), "class": k.get("class"),
                                "class_file": k.get("class_file"), "level": k.get("level"), "faction": k.get("faction")})
        encounters.append({"guid": g, "start": t, "end": t, "dealt": 0, "taken": 0, "won": True, "lost": False,
                           "zone": k.get("zone_name")})

    def who(g: str) -> Dict[str, Any]:
        p = info.get(g) or info.get(by_name.get(_short(names.get(g)), ""), {})
        faction = p.get("faction") if p.get("faction") in OTHER else None
        return {"name": _short(names.get(g)) or p.get("name") or "不明玩家", "realm": p.get("realm"),
                "faction": faction or OTHER.get(mine), "guessed": faction is None,
                "race": p.get("race"), "class": p.get("class"), "class_file": p.get("class_file"), "level": p.get("level")}

    for e in encounters:
        e.update(who(e["guid"]))
        e["faction_name"] = FACTION_ZH.get(e["faction"], "敵對玩家")
        if "zone" not in e or not e["zone"]:
            e["zone"] = _where(conn, cid, e["start"])

    def tally(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {"encounters": len(rows), "kills": sum(1 for e in rows if e["won"]), "deaths": sum(1 for e in rows if e["lost"]),
                "dealt": round(sum(e["dealt"] for e in rows)), "taken": round(sum(e["taken"] for e in rows))}

    against = []
    for f in sorted({e["faction"] for e in encounters if e["faction"]}):
        rows = [e for e in encounters if e["faction"] == f]
        against.append({"faction": f, "faction_name": FACTION_ZH.get(f, f), "opponents": len({e["guid"] for e in rows}),
                        "guessed": sum(1 for e in rows if e["guessed"]), **tally(rows)})

    opponents = []
    for g in {e["guid"] for e in encounters}:
        rows = [e for e in encounters if e["guid"] == g]
        last = max(rows, key=lambda e: e["end"])
        opponents.append({k: last[k] for k in ("name", "realm", "faction", "faction_name", "guessed", "race", "class", "class_file", "level")}
                         | {"guid": g, "last": _iso(last["end"]), **tally(rows)})
    opponents.sort(key=lambda o: o["last"], reverse=True)              # the latest first among equals
    opponents.sort(key=lambda o: (-o["encounters"], -o["kills"]))

    def by(key: str) -> List[Dict[str, Any]]:
        out = []
        for value, n in Counter(e[key] for e in encounters if e.get(key)).most_common():
            rows = [e for e in encounters if e.get(key) == value]
            item = {key: value, **tally(rows)}
            if key == "class":
                item["class_file"] = next((e["class_file"] for e in rows if e.get("class_file")), None)
            out.append(item)
        return out

    recent = sorted(encounters, key=lambda e: -e["end"])[:limit]
    return {
        "character": {"name": me["name"], "faction": mine, "faction_name": FACTION_ZH.get(mine)},
        "total": tally(encounters),
        "against": against,
        "opponents": opponents[:15],
        "zones": by("zone")[:10],
        "classes": by("class"),
        "known": sum(1 for o in opponents if o["race"] or o["class"]),
        "recent": [{"start": _iso(e["start"]), "end": _iso(e["end"]), "seconds": round((e["end"] - e["start"]) / 1000),
                    **{k: e[k] for k in ("name", "realm", "faction", "faction_name", "guessed", "race", "class", "class_file",
                                         "level", "zone", "won", "lost")},
                    "dealt": round(e["dealt"]), "taken": round(e["taken"])} for e in recent],
    }


def register(app, db, can_read) -> None:
    @app.get("/api/v1/characters/{character_id}/pvp")
    def character_pvp(character_id: str, limit: int = Query(20, ge=1, le=200), scope: Optional[str] = Depends(can_read)):
        """陣營交戰: the character's fights with players of the other faction (needs the combat log; race and
        class of the other player need the addon 0.4.21 or later to have seen them as a target or under the mouse).

        `total` and `against` (per faction: `encounters`, `opponents`, `kills` the character's own killing blows,
        `deaths` killing blows taken, `dealt`, `taken`; `guessed` counts encounters whose faction is assumed to be
        the other main faction because the addon never saw that player); `opponents` most fought first; `zones`
        and `classes` (the latter only for players the addon saw); `recent` the `limit` latest encounters. An
        encounter is every hit with one player until a minute passes without one."""
        if scope is not None and character_id != scope:
            raise HTTPException(403, "this link only covers one character")
        with db() as conn:
            return summary(conn, character_id, limit)
