from datetime import datetime, timedelta, timezone

from conftest import AUTH, READ_TOKEN
from test_items import snapshot

READ = {"Authorization": f"Bearer {READ_TOKEN}"}
T0 = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
ORC, TROLL, FRIEND = "Player-4-000000F1", "Player-4-000000F2", "Player-4-000000A1"


def events(client, *items):
    r = client.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "pc", "events": [
        {"event_id": f"c1:pvp{kind}{s}", "character_id": "c1", "event_type": kind, "timestamp": (T0 + timedelta(seconds=s)).isoformat(),
         "payload": p} for i, (kind, s, p) in enumerate(items)]})
    assert r.json()["accepted"] == len(items)


def hits(client, *rows):
    from app.combat import COLUMNS
    out = []
    for pos, (s, way, enemy, guid, amount, overkill, pet) in enumerate(rows):
        r = dict.fromkeys(COLUMNS)
        r.update(pos=pos, ts=int((T0.timestamp() + s) * 1000), way=way, who="", pet=pet, unit="x", enemy=enemy, kind="swing",
                 amount=amount, overkill=overkill, guid=guid)
        out.append([r[c] for c in COLUMNS])
    assert client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": "c1", "source": "l", "rows": out}).status_code == 200


def test_fights_with_the_other_faction_by_encounter_with_who_they_were(client):
    snapshot(client, faction="Alliance")
    events(client,
           ("LOCATION_SAMPLE", 0, {"map_id": 1436, "x": 50, "y": 50, "zone_name": "西部荒野"}),
           ("ENEMY_PLAYER_SEEN", 5, {"guid": ORC, "name": "兇狠獸人", "faction": "Horde", "race": "獸人", "race_file": "Orc",
                                     "class": "盜賊", "class_file": "ROGUE", "level": 30, "zone_name": "西部荒野"}),
           ("ENEMY_PLAYER_KILLED", 4000, {"victim_guid": TROLL, "victim_name": "食人妖甲", "faction": "Horde", "class": "法師",
                                          "class_file": "MAGE", "level": 28, "zone_name": "赤脊山"}))
    hits(client,
         (10, "out", "兇狠獸人-某伺服器", ORC, 300, None, 0), (12, "in", "兇狠獸人-某伺服器", ORC, 120, None, 0),
         (14, "out", "兇狠獸人-某伺服器", ORC, 200, 15, 1),           # the pet's killing blow: the character's kill
         (400, "in", "兇狠獸人-某伺服器", ORC, 500, 30, 0),           # later, a second encounter: killed by him
         (1000, "out", "路人甲", "Player-4-000000F3", 80, None, 0),   # never seen by the addon: faction guessed
         (2000, "out", "小德", "Player-1234-00ABCDEF", 10, None, 0),  # the character itself
         (3000, "out", "迪菲亞盜賊", "Creature-0-1-1-1-589-00000A", 50, 0, 0),
         (3100, "out", "隊友乙", FRIEND, 40, None, 0), (3101, "heal", "隊友乙", FRIEND, 90, None, 0),   # healed: a friend
         (3200, "out", "隊友丙-某伺服器", "Player-4-000000A2", 40, None, 0))                        # in the group
    events(client, ("GROUP_JOINED", 3150, {"members": [{"name": "隊友丙-某伺服器"}]}))
    v = client.get("/api/v1/characters/c1/pvp", headers=READ).json()
    assert v["character"]["faction"] == "Alliance"
    assert v["total"] == {"encounters": 4, "kills": 2, "deaths": 1, "dealt": 580, "taken": 620}
    horde, = v["against"]
    assert (horde["faction_name"], horde["opponents"], horde["guessed"]) == ("部落", 3, 1)
    top = v["opponents"][0]
    assert (top["name"], top["encounters"], top["kills"], top["deaths"], top["class_file"], top["level"], top["guessed"]) == \
        ("兇狠獸人", 2, 1, 1, "ROGUE", 30, False)
    guessed = next(o for o in v["opponents"] if o["name"] == "路人甲")
    assert guessed["guessed"] and guessed["class"] is None and guessed["faction"] == "Horde"
    first = v["recent"][-1]
    assert (first["zone"], first["killed"], first["lost"], first["dealt"], first["taken"], first["seconds"]) == ("西部荒野", ["兇狠獸人"], False, 500, 120, 4)
    assert [x["name"] for x in first["foes"]] == ["兇狠獸人"] and first["foes"][0]["class_file"] == "ROGUE"
    assert v["recent"][-2]["killed_by"] == "兇狠獸人"
    latest = v["recent"][0]
    assert latest["foes"][0]["name"] == "食人妖甲" and latest["zone"] == "赤脊山" and latest["killed"] == ["食人妖甲"]
    assert {c["class_file"]: c["encounters"] for c in v["classes"]} == {"ROGUE": 2, "MAGE": 1}
    assert v["zones"][0] == {"zone": "西部荒野", "encounters": 2, "kills": 1, "deaths": 1, "dealt": 500, "taken": 620}   # 路人甲: no place within ten minutes
    # the events show in the timeline with the rest of the fighting
    kinds = {e["event_type"] for e in client.get("/api/v1/events?character_id=c1", headers=READ).json()["items"]}
    assert {"ENEMY_PLAYER_SEEN", "ENEMY_PLAYER_KILLED"} <= kinds


def test_pvp_is_part_of_the_fighting_record_and_empty_without_fights(client):
    snapshot(client, faction="Horde")
    v = client.get("/api/v1/characters/c1/pvp", headers=READ).json()
    assert v["total"]["encounters"] == 0 and v["against"] == [] and v["recent"] == []
    assert client.get("/api/v1/characters/nobody/pvp", headers=AUTH).status_code in (403, 404)
    from app import sections
    assert sections.ROUTES["/api/v1/characters/{character_id}/pvp"] == "groups"
    assert {"ENEMY_PLAYER_SEEN", "ENEMY_PLAYER_KILLED"} <= sections.EVENTS["groups"]


def test_two_players_at_once_make_one_fight_told_blow_by_blow(client):
    snapshot(client, faction="Alliance")
    from app.combat import COLUMNS

    def row(pos, s, way, enemy, guid, amount, **more):
        r = dict.fromkeys(COLUMNS)
        r.update({"pos": pos, "ts": int((T0.timestamp() + s) * 1000), "way": way, "who": "", "pet": 0, "unit": "小德", "enemy": enemy,
                  "kind": "spell", "amount": amount, "guid": guid, **more})
        return [r[c] for c in COLUMNS]
    war, pri = "Player-4-000000B1", "Player-4-000000B2"
    rows = [row(0, 0, "in", "阿戰-某服", war, 135, spell="近戰", kind="swing", overkill=-1),
            row(1, 2, "in", "阿戰-某服", war, 19, spell="攔截昏迷", t_hp=2400, t_maxhp=3000, t_level=36),
            row(3, 3, "in", "阿牧-某服", pri, 104, spell="暗言術：痛", kind="dot", t_hp=2296, t_maxhp=3000, t_level=36),
            row(4, 4, "out", "阿戰-某服", war, 300, spell="月火術", crit=1, t_hp=900, t_maxhp=3800, t_level=39),
            row(5, 6, "out", "阿戰-某服", war, 900, spell="憤怒", overkill=20, t_hp=0, t_maxhp=3800, t_level=39),
            row(6, 20, "in", "阿牧-某服", pri, 2400, spell="心靈震爆", overkill=40, t_hp=0, t_maxhp=3000, t_level=36),
            row(7, 30, "out", "迪菲亞盜賊", "Creature-0-1-1-1-589-00000A", 50)]
    aura = dict.fromkeys(COLUMNS)
    for pos, s, unit, enemy, spell, kind, miss in ((10, 2, "阿戰-某服", None, "攔截昏迷", "APPLIED", "DEBUFF"),
                                                  (11, 5, "阿戰-某服", None, "攔截昏迷", "REMOVED", "DEBUFF"),
                                                  (12, 3, "小德", None, "樹皮術", "APPLIED", "BUFF")):
        aura.update(pos=pos, ts=int((T0.timestamp() + s) * 1000), way="aura", who="", pet=0, unit=unit, enemy=enemy, spell=spell,
                    kind=kind, miss=miss)
        rows.append([aura[c] for c in COLUMNS])
    assert client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": "c1", "source": "l", "rows": rows}).status_code == 200
    v = client.get("/api/v1/characters/c1/pvp", headers=READ).json()
    fight, = v["recent"]
    assert v["total"]["encounters"] == 1 and v["against"][0]["opponents"] == 2
    # a player's "level" in the combat log is the average item level of their gear, not their level
    assert {x["name"]: (x["class_file"], x["class_guessed"], x["level"], x["item_level"]) for x in fight["foes"]} == \
        {"阿戰": ("WARRIOR", True, None, 39), "阿牧": ("PRIEST", True, None, None)}
    assert (fight["killed"], fight["killed_by"], fight["seconds"]) == (["阿戰"], "阿牧", 20)
    d = client.get(f"/api/v1/characters/c1/pvp/fights/{fight['id']}", headers=READ).json()
    assert d["me"]["level"] == 22 and d["me"]["item_level"] == 36       # no level-up recorded: the level now
    assert d["me"]["max_hp"] == 3000 and d["me"]["low_hp"] == 0
    events(client, ("LEVEL_UP", -600, {"level": 20}), ("LEVEL_UP", 3600, {"level": 21}))
    assert client.get(f"/api/v1/characters/c1/pvp/fights/{fight['id']}", headers=READ).json()["me"]["level"] == 20
    assert d["health"]["foes"]["阿戰"] == [[4.0, 900, 3800], [6.0, 0, 3800]]
    war_ = next(x for x in d["foes"] if x["name"] == "阿戰")
    assert (war_["max_hp"], war_["low_hp"]) == (3800, 0)
    kinds = [m["kind"] for m in d["moments"]]
    assert kinds[0] == "first" and "control_in" in kinds and "buff" in kinds and "kill" in kinds and kinds[-1] == "death"
    stun = next(m for m in d["moments"] if m["kind"] == "control_in")
    assert stun["seconds"] == 3.0 and "阿戰" in stun["text"]
    assert d["skills"]["theirs"][0] == {"who": "阿牧", "spell": "心靈震爆", "hits": 1, "total": 2400, "crits": 0, "misses": 0, "biggest": 2400}
    assert d["skills"]["mine"][0]["spell"] == "憤怒"
    assert all(x.get("spell") != "迪菲亞盜賊" for x in d["log"]) and not any(x.get("to") == "迪菲亞盜賊" for x in d["log"])
    assert d["replay"] is None or d["replay"].startswith("/party/")
    assert client.get("/api/v1/characters/c1/pvp/fights/123", headers=READ).status_code == 404


def test_the_class_is_guessed_only_from_spells_one_class_has():
    from collections import Counter
    from app.pvp import guess_class, CLASS_SPELLS
    words = [w for ws in CLASS_SPELLS.values() for w in set(ws.split())]
    assert len(words) == len(set(words))                                   # no spell in two classes
    # an item's effect many classes have (墓穴之觸) says nothing; a paladin's own spells do
    assert guess_class(Counter({"近戰": 9, "神聖打擊": 2, "墓穴之觸": 1, "神聖之盾": 1, "憤怒之錘": 1})) == "PALADIN"
    assert guess_class(Counter({"墓穴之觸": 3})) is None
    assert guess_class(Counter({"速效毒藥 VI": 4, "截肢": 4})) == "ROGUE"    # the rank is the same spell
    assert guess_class(Counter({"憤怒之錘": 1, "暗言術：痛": 1})) is None     # as likely one as the other
    assert guess_class(Counter({"痛苦災厄": 12, "獻祭": 6})) == "WARLOCK"
