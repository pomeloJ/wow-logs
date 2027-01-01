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
    assert (first["zone"], first["won"], first["lost"], first["dealt"], first["taken"], first["seconds"]) == ("西部荒野", True, False, 500, 120, 4)
    assert v["recent"][0]["name"] == "食人妖甲" and v["recent"][0]["zone"] == "赤脊山" and v["recent"][0]["won"]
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
