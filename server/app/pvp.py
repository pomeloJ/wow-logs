"""陣營交戰: the fights a character had with players of the other faction.

What is known comes from two places:

* the game's combat log (combat_hits, rows whose other unit is a Player- GUID): every hit the
  character (or its pet) gave or took, the auras put on either side, and who landed a killing blow;
  the hits of a spell also carry the health and health cap of the unit hit, and a level that for a
  player is the average item level of their gear (a monster's is its level). This has
  everything back to the first log sent, but it does not say what faction, race or class the other
  player was: the class is guessed from the spells they used (`class_guessed`);
* the addon (0.4.21 on) writes ENEMY_PLAYER_SEEN when a player of the other faction is targeted or
  under the mouse (0.4.22: also by the name plate over their head, or as a group member's target) (name, race, class, level, faction) and ENEMY_PLAYER_KILLED when one is killed by
  the character or a group member.

A player whose faction the addon never saw is taken to be of the other main faction (`guessed`):
in the open world the players one can fight are almost always that; a duel with someone of one's
own faction would be counted as well, unless it is a group member or someone the character healed.

The hits with one player are cut into 交手 (encounters) wherever a minute passes without one; the
encounters that run into each other (two players at once, one after the other) make one 戰鬥 (fight).
The combat log holds only what touched the character's side: the other player's heals and buffs on
themselves are not in it.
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
CLASS_ZH = {"WARRIOR": "戰士", "PALADIN": "聖騎士", "HUNTER": "獵人", "ROGUE": "盜賊", "PRIEST": "牧師", "SHAMAN": "薩滿",
            "MAGE": "法師", "WARLOCK": "術士", "DRUID": "德魯伊"}
# spells only one class has (as the game names them in Chinese): what a player used tells their class
CLASS_SPELLS = {
    "WARRIOR": "英勇打擊 衝鋒 衝鋒昏迷 攔截 攔截昏迷 嗜血 致死打擊 旋風斬 斬殺 破甲攻擊 雷霆一擊 順劈斬 猛擊 盾擊 盾牌猛擊 復仇 壓制 斷筋 "
               "挫志怒吼 刺耳怒吼 破膽怒吼 撕裂 狂暴之怒 反擊風暴 魯莽 橫掃攻擊 毀滅打擊 浴血",
    "ROGUE": "邪惡攻擊 背刺 剔骨 伏擊 偷襲 腎擊 鑿擊 致盲 割裂 出血 致命毒藥 速效毒藥 致殘毒藥 麻痺毒藥 腳踢 悶棍 絞喉 刺骨 搗碎 "
             "截肢 戳刺 毒刃 影襲 劍刃亂舞",
    "MAGE": "火球術 寒冰箭 奧術飛彈 秘法飛彈 火焰衝擊 冰霜新星 冰錐術 魔爆術 秘法衝擊 炎爆術 烈焰風暴 變形術 灼燒 暴風雪 冰槍術 "
            "活體炸彈 冰霜長矛 秘法彈幕 霜火箭 寒冰護體",
    "PRIEST": "暗言術：痛 心靈震爆 精神鞭笞 懲擊 神聖之火 心靈尖嘯 吸血鬼之觸 噬靈瘟疫 暗言術：死 虛空觸鬚 苦修 真言術：盾 心靈烙印",
    "WARLOCK": "暗影箭 腐蝕術 獻祭 痛苦詛咒 恐懼術 吸取生命 燒盡 靈魂之火 死亡纏繞 暗影灼燒 恐懼嚎叫 地獄烈焰 混亂箭 鬼影纏身 "
               "吸取靈魂 痛苦災厄 痛苦無常 暗影之痛 焚燒",
    "HUNTER": "自動射擊 瞄準射擊 秘法射擊 奧術射擊 毒蛇釘刺 多重射擊 猛禽一擊 貓鼬撲擊 震盪射擊 摔絆 翼龍釘刺 冰凍陷阱 獻祭陷阱 "
              "爆炸陷阱 召喚獵鷹 蝰蛇釘刺 奇美拉射擊 爆裂射擊 側翼打擊",
    "PALADIN": "正義審判 十字軍審判 命令審判 憤怒審判 制裁之錘 奉獻 神聖震擊 憤怒之錘 驅邪術 正義聖印 命令聖印 十字軍聖印 憤怒聖印 "
               "十字軍打擊 神聖風暴 神聖打擊 神聖之盾 復仇之盾 聖光審判",
    "SHAMAN": "閃電箭 地震術 烈焰震擊 冰霜震擊 閃電鏈 風怒攻擊 風怒武器 熔岩爆裂 大地震擊 熔岩猛擊 石化武器 火舌攻擊 風暴打擊 "
              "熔岩衝擊 閃電之盾",
    "DRUID": "憤怒 月火術 星火術 糾纏根鬚 撕扯 割碎 突襲 精靈之火 揮擊 兇猛撕咬 斜掠 撕碎 重擊 蟲群 槌擊 颶風術 星湧術 割裂撕咬",
}
# a rank at the end ("速效毒藥 VI") is the same spell
RANK = __import__("re").compile(r"\s+[IVXLC]+$|\s*（等級\s*\d+）$")
SPELL_CLASS = {spell: cls for cls, words in CLASS_SPELLS.items() for spell in words.split()}
# what takes a player out of the fight for a moment: stuns, fears, roots, silences, a sheep
CONTROL = ("昏迷", "恐懼", "變形", "悶棍", "致盲", "沉默", "定身", "糾纏", "冰霜新星", "腎擊", "偷襲", "制裁之錘", "心靈尖嘯",
           "死亡纏繞", "鑿擊", "擊暈", "脅迫", "恐嚇", "震懾", "冰凍陷阱", "颶風", "重擊", "法術反制", "腳踢", "盾擊", "翼龍釘刺")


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


def _json(text: Any) -> Dict[str, Any]:
    try:
        p = json.loads(text or "{}")
    except ValueError:
        return {}
    return p if isinstance(p, dict) else {}


def guess_class(spells: Counter) -> Optional[str]:
    """The class whose own spells the player used, or None when none of theirs was seen or two classes are
    as likely. Each different spell counts once: one spell used twelve times says no more than once."""
    votes: Counter = Counter()
    for spell in spells:
        cls = SPELL_CLASS.get(RANK.sub("", spell or ""))
        if cls:
            votes[cls] += 1
    top = votes.most_common(2)
    if not top or (len(top) > 1 and top[0][1] == top[1][1]):
        return None
    return top[0][0]


def _where(conn, cid: str, ms: int) -> Optional[str]:
    """The zone the character was in at that moment: the last place recorded before it, within ten minutes."""
    row = conn.execute("SELECT timestamp, payload_json FROM events WHERE character_id=? AND event_type IN "
                       "('LOCATION_SAMPLE','ZONE_CHANGED','ENEMY_PLAYER_SEEN') AND timestamp<=? "
                       "ORDER BY timestamp DESC LIMIT 1", (cid, _iso(ms + 1000))).fetchone()
    if row is None or (_ms(row["timestamp"]) or 0) < ms - 600_000:
        return None
    p = _json(row["payload_json"])
    return p.get("zone_name") or p.get("zone") or None


def collect(conn, cid: str) -> Dict[str, Any]:
    """Every encounter and fight of the character with other players, oldest first."""
    me = conn.execute("SELECT name, faction, guid, level FROM characters WHERE id=?", (cid,)).fetchone()
    if me is None:
        raise HTTPException(404, "no such character")
    mine, my_guid = me["faction"], me["guid"]

    # what the addon saw of each player: the latest look wins
    info: Dict[str, Dict[str, Any]] = {}
    by_name: Dict[str, str] = {}
    kills_seen: List[Dict[str, Any]] = []
    for r in conn.execute("SELECT event_type, timestamp, payload_json FROM events WHERE character_id=? AND event_type IN (?, ?) "
                          "ORDER BY timestamp", (cid, *EVENTS)).fetchall():
        p = _json(r["payload_json"])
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
        p = _json(r["payload_json"])
        mates.update(_short(m.get("name")) for m in p.get("members") or [] if isinstance(m, dict))
        mates.add(_short(p.get("name")))
    mates.discard("")
    hits = conn.execute("SELECT ts, way, pet, enemy, guid, spell, amount, overkill, t_level, t_maxhp FROM combat_hits "
                        "WHERE character_id=? AND who='' AND way IN ('out','in') AND guid LIKE 'Player-%' ORDER BY ts", (cid,)).fetchall()
    per: Dict[str, List[Any]] = defaultdict(list)
    names: Dict[str, str] = {}
    for h in hits:
        g = h["guid"]
        if g == my_guid or g in friends or _short(h["enemy"]) in ("", me["name"]) or _short(h["enemy"]) in mates:
            continue
        per[g].append(h)
        names[g] = h["enemy"]

    segments: List[Dict[str, Any]] = []
    for g, rows in per.items():
        cur = None
        for h in rows:
            if cur is None or h["ts"] - cur["end"] > GAP_MS:
                cur = {"guid": g, "start": h["ts"], "end": h["ts"], "dealt": 0, "taken": 0, "won": False, "lost": False,
                       "spells": Counter(), "item_level": None, "max_hp": None}
                segments.append(cur)
            cur["end"] = h["ts"]
            amount = h["amount"] or 0
            killing = h["overkill"] is not None and h["overkill"] >= 0
            if h["way"] == "out":
                cur["dealt"] += amount
                cur["won"] = cur["won"] or killing
                if h["t_level"] and h["t_level"] > 0:          # for a player the log gives the average item level
                    cur["item_level"] = int(h["t_level"])
                if h["t_maxhp"]:
                    cur["max_hp"] = int(h["t_maxhp"])
            elif not h["pet"]:
                cur["taken"] += amount
                cur["lost"] = cur["lost"] or killing
                if h["spell"]:
                    cur["spells"][h["spell"]] += 1
    # a kill the addon saw but the combat log has no hits for (the log was off)
    for k in kills_seen:
        g, t = k.get("victim_guid"), k.get("ms")
        if not isinstance(g, str) or t is None or k.get("killed_by"):
            continue
        same = [e for e in segments if e["guid"] == g and e["start"] - 10_000 <= t <= e["end"] + 10_000]
        for e in same:
            e["won"] = True
        if same:
            continue
        names.setdefault(g, k.get("victim_name") or "")
        if k.get("race") or k.get("class"):
            info.setdefault(g, {"name": k.get("victim_name"), "race": k.get("race"), "race_file": k.get("race_file"),
                                "class": k.get("class"), "class_file": k.get("class_file"), "level": k.get("level"),
                                "faction": k.get("faction")})
        segments.append({"guid": g, "start": t, "end": t, "dealt": 0, "taken": 0, "won": True, "lost": False,
                         "spells": Counter(), "item_level": None, "max_hp": None, "zone": k.get("zone_name")})

    spells_of: Dict[str, Counter] = defaultdict(Counter)
    for e in segments:
        spells_of[e["guid"]].update(e["spells"])

    def who(e: Dict[str, Any]) -> Dict[str, Any]:
        g = e["guid"]
        p = info.get(g) or info.get(by_name.get(_short(names.get(g)), ""), {})
        faction = p.get("faction") if p.get("faction") in OTHER else None
        cls = p.get("class_file") or None
        guessed_cls = None if cls else guess_class(spells_of[g])
        return {"name": _short(names.get(g)) or p.get("name") or "不明玩家", "full_name": names.get(g), "realm": p.get("realm"),
                "faction": faction or OTHER.get(mine), "guessed": faction is None,
                "race": p.get("race"), "race_file": p.get("race_file"),
                "class": p.get("class") or CLASS_ZH.get(guessed_cls or ""), "class_file": cls or guessed_cls,
                "class_guessed": bool(guessed_cls), "level": p.get("level"), "item_level": e["item_level"]}

    segments.sort(key=lambda e: e["start"])
    fights: List[Dict[str, Any]] = []
    for e in segments:
        e.update(who(e))
        e["faction_name"] = FACTION_ZH.get(e["faction"], "敵對玩家")
        if fights and e["start"] <= fights[-1]["end"] + GAP_MS:
            f = fights[-1]
            f["end"] = max(f["end"], e["end"])
            f["segments"].append(e)
        else:
            fights.append({"id": str(e["start"]), "start": e["start"], "end": e["end"], "segments": [e]})
    for f in fights:
        zone = next((e.get("zone") for e in f["segments"] if e.get("zone")), None) or _where(conn, cid, f["start"])
        for e in f["segments"]:
            e["zone"], e["fight"] = zone, f["id"]
        f["zone"] = zone
    return {"me": me, "segments": segments, "fights": fights}


def _foe(e: Dict[str, Any]) -> Dict[str, Any]:
    return {k: e[k] for k in ("name", "realm", "faction", "faction_name", "guessed", "race", "race_file", "class", "class_file",
                              "class_guessed", "level", "item_level")}


def _fight(f: Dict[str, Any]) -> Dict[str, Any]:
    segs = f["segments"]
    foes: Dict[str, Dict[str, Any]] = {}
    for e in segs:
        x = foes.setdefault(e["guid"], {**_foe(e), "dealt": 0, "taken": 0, "won": False, "lost": False})
        x["dealt"] += e["dealt"]
        x["taken"] += e["taken"]
        x["won"] = x["won"] or e["won"]
        x["lost"] = x["lost"] or e["lost"]
    for x in foes.values():
        x["dealt"], x["taken"] = round(x["dealt"]), round(x["taken"])
    killer = next((x["name"] for x in foes.values() if x["lost"]), None)
    return {"id": f["id"], "start": _iso(f["start"]), "end": _iso(f["end"]), "seconds": round((f["end"] - f["start"]) / 1000),
            "zone": f["zone"], "foes": list(foes.values()), "killed": [x["name"] for x in foes.values() if x["won"]],
            "lost": killer is not None, "killed_by": killer,
            "dealt": round(sum(e["dealt"] for e in segs)), "taken": round(sum(e["taken"] for e in segs))}


def summary(conn, cid: str, limit: int = 20) -> Dict[str, Any]:
    c = collect(conn, cid)
    me, segments, fights = c["me"], c["segments"], c["fights"]
    mine = me["faction"]

    def tally(segs: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {"encounters": len({e["fight"] for e in segs}), "kills": sum(1 for e in segs if e["won"]),
                "deaths": sum(1 for e in segs if e["lost"]),
                "dealt": round(sum(e["dealt"] for e in segs)), "taken": round(sum(e["taken"] for e in segs))}

    against = []
    for f in sorted({e["faction"] for e in segments if e["faction"]}):
        segs = [e for e in segments if e["faction"] == f]
        against.append({"faction": f, "faction_name": FACTION_ZH.get(f, f), "opponents": len({e["guid"] for e in segs}),
                        "guessed": len({e["fight"] for e in segs if e["guessed"]}), **tally(segs)})

    opponents = []
    for g in {e["guid"] for e in segments}:
        segs = [e for e in segments if e["guid"] == g]
        last = max(segs, key=lambda e: e["end"])
        opponents.append({**_foe(last), "guid": g, "last": _iso(last["end"]), **tally(segs)})
    opponents.sort(key=lambda o: o["last"], reverse=True)              # the latest first among equals
    opponents.sort(key=lambda o: (-o["encounters"], -o["kills"]))

    def by(key: str) -> List[Dict[str, Any]]:
        out = []
        for value, _ in Counter(e[key] for e in segments if e.get(key)).most_common():
            segs = [e for e in segments if e.get(key) == value]
            item = {key: value, **tally(segs)}
            if key == "class_file":
                item["class"] = CLASS_ZH.get(value) or next((e["class"] for e in segs if e.get("class")), value)
                item["guessed"] = all(e["class_guessed"] for e in segs)
            out.append(item)
        return out

    return {
        "character": {"name": me["name"], "faction": mine, "faction_name": FACTION_ZH.get(mine)},
        "total": tally(segments),
        "against": against,
        "opponents": opponents[:15],
        "zones": by("zone")[:10],
        "classes": by("class_file"),
        "known": sum(1 for o in opponents if o["race"] or (o["class"] and not o["class_guessed"])),
        "recent": [_fight(f) for f in sorted(fights, key=lambda f: -f["end"])[:limit]],
    }


def detail(conn, cid: str, fight_id: str, told=None) -> Dict[str, Any]:
    """One fight blow by blow: both sides, health over time, the moments that mattered, the spells, every line."""
    c = collect(conn, cid)
    f = next((x for x in c["fights"] if x["id"] == fight_id), None)
    if f is None:
        raise HTTPException(404, "no such fight")
    me = c["me"]
    out = _fight(f)
    a, b = f["start"], f["end"]
    guids = {e["guid"] for e in f["segments"]}
    full = {e["full_name"]: e["name"] for e in f["segments"] if e.get("full_name")}
    short = {e["guid"]: e["name"] for e in f["segments"]}
    rows = conn.execute("SELECT * FROM combat_hits WHERE character_id=? AND ts>=? AND ts<=? ORDER BY ts, pos",
                        (cid, a - 3000, b + 3000)).fetchall()
    myname = me["name"]

    def src(r) -> str:
        """Who did it, as the page says it: 你, your pet, a group member, or the other player."""
        if r["way"] == "in":
            return short.get(r["guid"]) or _short(r["enemy"]) or "敵人"
        if r["pet"]:
            return f"{r['who'] or '你'}的{_short(r['unit']) or '寵物'}" if r["who"] else f"寵物{_short(r['unit']) or ''}"
        return r["who"] or "你"

    def dst(r) -> str:
        if r["way"] == "in":
            return (r["who"] or "你") if not r["pet"] else f"寵物{_short(r['unit']) or ''}"
        return short.get(r["guid"]) or _short(r["enemy"]) or ""

    log, moments = [], []
    hp_me, hp_foes = [], defaultdict(list)
    mine_sp: Dict[Any, Dict[str, Any]] = {}
    theirs: Dict[Any, Dict[str, Any]] = {}
    my_max, my_ilvl = None, None
    auras_on: Dict[Any, int] = {}
    first = {}
    for r in rows:
        t = round((r["ts"] - a) / 1000, 1)
        way, spell = r["way"], r["spell"] or ("近戰" if r["kind"] == "swing" else "攻擊")
        foe_row = r["guid"] in guids
        if way in ("in", "out") and foe_row:
            amount = round(r["amount"] or 0)
            who_, to = src(r), dst(r)
            log.append({"t": t, "kind": "hit", "from": who_, "to": to, "spell": spell, "amount": amount, "crit": bool(r["crit"]),
                        "miss": r["miss"], "way": way})
            first.setdefault(way, (t, who_, to, spell, amount, r["miss"]))
            book = theirs if way == "in" else mine_sp
            key = (short.get(r["guid"]), spell) if way == "in" else (who_, spell)
            s = book.setdefault(key, {"who": key[0], "spell": spell, "hits": 0, "total": 0, "crits": 0, "misses": 0, "biggest": 0})
            s["hits"] += 1
            s["total"] += amount
            s["crits"] += 1 if r["crit"] else 0
            s["misses"] += 1 if r["miss"] else 0
            s["biggest"] = max(s["biggest"], amount)
            if r["t_hp"] is not None and r["t_maxhp"]:
                if way == "in" and not r["pet"] and not r["who"]:
                    hp_me.append([t, round(r["t_hp"]), round(r["t_maxhp"])])
                    my_max = round(r["t_maxhp"])
                    if r["t_level"] and r["t_level"] > 0:
                        my_ilvl = int(r["t_level"])        # a player's "level" in the log is the average item level
                elif way == "out":
                    hp_foes[short[r["guid"]]].append([t, round(r["t_hp"]), round(r["t_maxhp"])])
            if r["overkill"] is not None and r["overkill"] >= 0:
                if way == "out":
                    moments.append({"t": t, "kind": "kill", "text": f"{who_}用{spell}擊殺 {to}"})
                elif not r["pet"] and not r["who"]:
                    moments.append({"t": t, "kind": "death", "text": f"被 {who_} 的{spell}擊殺"})
        elif way == "aura" and a - 3000 <= r["ts"] <= b + 3000:
            from_foe = full.get(r["unit"]) or (_short(r["unit"]) in short.values() and _short(r["unit"]))
            on_foe = full.get(r["enemy"]) or (_short(r["enemy"]) in short.values() and _short(r["enemy"]))
            mine_buff = not r["who"] and not r["pet"] and r["miss"] == "BUFF" and not r["enemy"] and _short(r["unit"]) == myname
            if not (from_foe or on_foe or mine_buff):
                continue
            state = r["kind"]
            target = on_foe or ("你" if not r["enemy"] else _short(r["enemy"]))
            source = from_foe or ("你" if _short(r["unit"]) == myname else (f"寵物{_short(r['unit'])}" if r["pet"] else _short(r["unit"])))
            log.append({"t": t, "kind": "aura", "from": source, "to": target, "spell": spell, "state": state, "aura": r["miss"]})
            key = (source, target, spell)
            if state == "APPLIED":
                if any(w in (spell or "") for w in CONTROL) and r["miss"] == "DEBUFF":
                    auras_on[key] = len(moments)
                    moments.append({"t": t, "kind": "control_in" if target == "你" else "control_out",
                                    "text": f"{source} 用{spell}控制{'住你' if target == '你' else '住 ' + target}"})
                elif mine_buff:
                    moments.append({"t": t, "kind": "buff", "text": f"你開了{spell}"})
            elif state == "REMOVED" and key in auras_on:
                m = moments[auras_on.pop(key)]
                if m["kind"] in ("control_in", "control_out") and "seconds" not in m:
                    m["seconds"] = round(t - m["t"], 1)
                    m["text"] += f" {m['seconds']} 秒"
        elif way == "cast" and a <= r["ts"] <= b and not r["who"]:
            to = full.get(r["enemy"]) or (_short(r["enemy"]) if r["enemy"] else None)
            if r["enemy"] and not full.get(r["enemy"]):
                continue
            if spell in ("自動射擊", "射擊", "攻擊"):
                continue
            log.append({"t": t, "kind": "cast", "from": src(r), "to": to, "spell": spell})
        elif way == "death" and a - 3000 <= r["ts"] <= b + 3000:
            dead = full.get(r["enemy"]) or full.get(r["unit"]) or (None if r["who"] else ("你" if _short(r["unit"] or r["enemy"]) == myname else None))
            if dead:
                log.append({"t": t, "kind": "death", "to": dead})

    for way, word in (("in", "先出手"), ("out", "先出手")):
        if way in first:
            t, who_, to, spell, amount, miss = first[way]
            moments.append({"t": t, "kind": "first", "text": f"{who_}{word}：{spell}打{to}" + (f" {amount}" if amount else f"（{miss or '沒打中'}）")})
    moments = [m for m in moments if m["kind"] != "first" or m["t"] == min(x["t"] for x in moments if x["kind"] == "first")]
    for way, label in (("out", "你這邊最痛的一下"), ("in", "你挨最痛的一下")):
        big = max((x for x in log if x["kind"] == "hit" and x["way"] == way and x["amount"]), key=lambda x: x["amount"], default=None)
        if big:
            moments.append({"t": big["t"], "kind": "big_" + way, "text": f"{label}：{big['from']}的{big['spell']}打{big['to']} {big['amount']}"
                            + ("（爆擊）" if big["crit"] else "")})
    moments.sort(key=lambda m: (m["t"], m["kind"] in ("kill", "death")))   # at the same moment the blow, then who fell

    out.update({
        "me": {"name": myname, "level": level_then(conn, cid, a, me["level"]), "item_level": my_ilvl, "max_hp": my_max, "faction": me["faction"],
               "low_hp": min((p[1] for p in hp_me), default=None)},
        "health": {"me": hp_me, "foes": dict(hp_foes)},
        "moments": moments,
        "skills": {"mine": sorted(mine_sp.values(), key=lambda s: -s["total"]),
                   "theirs": sorted(theirs.values(), key=lambda s: -s["total"])},
        "log": log[:800], "log_total": len(log),
        "replay": None,
    })
    for x in out["foes"]:
        pts = hp_foes.get(x["name"]) or []
        x["max_hp"] = max((p[2] for p in pts), default=None)
        x["low_hp"] = min((p[1] for p in pts), default=None)
    if told is not None:
        try:
            out["replay"] = replay_link(conn, cid, a, b, told)
        except Exception:                          # a link is a nicety: the fight shows without it
            out["replay"] = None
    return out


def level_then(conn, cid: str, ms: int, now: Optional[int]) -> Optional[int]:
    """The character's level at that moment, from its level-ups: the last one before, else one below the first
    after, else the level it has now."""
    iso = _iso(ms)
    before = conn.execute("SELECT payload_json FROM events WHERE character_id=? AND event_type='LEVEL_UP' AND timestamp<=? "
                          "ORDER BY timestamp DESC LIMIT 1", (cid, iso)).fetchone()
    if before is not None and isinstance(_json(before["payload_json"]).get("level"), int):
        return _json(before["payload_json"])["level"]
    after = conn.execute("SELECT payload_json FROM events WHERE character_id=? AND event_type='LEVEL_UP' AND timestamp>? "
                         "ORDER BY timestamp LIMIT 1", (cid, iso)).fetchone()
    if after is not None and isinstance(_json(after["payload_json"]).get("level"), int):
        return _json(after["payload_json"])["level"] - 1
    return now


def replay_link(conn, cid: str, a: int, b: int, told) -> Optional[str]:
    """The page of the group session or stretch alone the fight lies in, opened on the part holding it."""
    for s in told["every"](conn, cid):
        s_a, s_b = _ms(s["started_at"]), (_ms(s["ended_at"]) or 0) + 999
        if s_a is None or not (s_a <= a <= s_b):
            continue
        token = told["token"](conn, s)
        part = next((p["id"] for p in (told["parts"](conn, s) or {}).get("items") or []
                     if _ms(p["started_at"]) <= a <= (_ms(p["ended_at"]) or 0) + 999), None)
        return f"/party/{token}" + (f"?part={part}" if part else "")
    return None


def register(app, db, can_read, told=None) -> None:
    def check(scope: Optional[str], character_id: str) -> None:
        if scope is not None and character_id != scope:
            raise HTTPException(403, "this link only covers one character")

    @app.get("/api/v1/characters/{character_id}/pvp")
    def character_pvp(character_id: str, limit: int = Query(20, ge=1, le=200), scope: Optional[str] = Depends(can_read)):
        """陣營交戰: the character's fights with players of the other faction (needs the combat log; race and
        class of the other player need the addon 0.4.21 or later to have seen them as a target or under the
        mouse, else the class is guessed from the spells they used, `class_guessed`).

        `total` and `against` (per faction: `encounters` the fights, `opponents`, `kills` the character's own
        killing blows, `deaths` killing blows taken, `dealt`, `taken`; `guessed` counts fights whose faction is
        assumed to be the other main faction because the addon never saw that player); `opponents` most fought
        first; `zones` and `classes`; `recent` the `limit` latest fights, each with its `foes` (several when they
        came together or one after the other) and an `id` for `/pvp/fights/{id}`. An encounter with one player
        lasts until a minute passes without a hit."""
        check(scope, character_id)
        with db() as conn:
            return summary(conn, character_id, limit)

    @app.get("/api/v1/characters/{character_id}/pvp/fights/{fight_id}")
    def character_pvp_fight(character_id: str, fight_id: str, scope: Optional[str] = Depends(can_read)):
        """One fight of 陣營交戰 up close (`fight_id` from `/pvp`): the foes (health cap and `item_level`, the average
        item level, from the combat log; `level` only when the addon saw them), `health` over time for the character and each foe (seconds from the start, health, cap; only the
        hits of spells carry it), `moments` (who opened, crowd control with how long, the character's buffs, the
        hardest hits, kills and the death), `skills` per side, `log` line by line (`t` in seconds) and `replay`,
        the page of the session it lies in. The other player's heals and buffs on themselves are not in the log."""
        check(scope, character_id)
        with db() as conn:
            return detail(conn, character_id, fight_id, told)
