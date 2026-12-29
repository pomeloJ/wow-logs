import io
from datetime import datetime, timedelta, timezone

from conftest import AUTH, READ_TOKEN, open_db

READ = {"Authorization": f"Bearer {READ_TOKEN}"}
T0 = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)
GID = "inst:g1"


def seed(client, cid="c1"):
    snap = {"captured_at": T0.isoformat(), "device_id": "mac",
            "data": {"name": "小德", "level": 22, "class": "DRUID", "race": "NightElf"}}
    client.put(f"/api/v1/characters/{cid}/snapshot", json=snap, headers=AUTH)
    pos = {"map_id": 1436, "x": 40.0, "y": 50.0, "zone_name": "西部荒野"}
    rows = [
        (-10, "MOB_KILLED", {**pos, "monster_name": "組隊前的怪"}),
        (0, "GROUP_JOINED", {**pos, "group_id": GID, "size": 2, "leader": True, "raid": False,
                             "members": [{"name": "艾莉", "class": "PRIEST", "level": 23}]}),
        (1, "LOCATION_SAMPLE", pos),
        (2, "GROUP_MEMBER_JOINED", {"group_id": GID, "name": "波波", "class": "MAGE", "level": 21}),
        (3, "MOB_KILLED", {**pos, "monster_id": 1, "monster_name": "迪菲亞盜賊"}),
        (4, "MOB_KILLED", {**pos, "monster_id": 1, "monster_name": "迪菲亞盜賊", "killed_by": "波波"}),
        (5, "XP_GAINED", {"amount": 300}),
        (6, "ITEM_LOOTED", {"item_id": 2, "item_name": "亞麻布", "count": 3, "sell_price": 13}),
        (7, "CHAT_MESSAGE", {"message": "秘密", "channel_type": "party"}),
        (8, "INSTANCE_ENTERED", {"name": "死亡礦坑"}),
        (9, "PLAYER_DIED", pos),
        (10, "LOCATION_SAMPLE", {**pos, "x": 42.0}),
        (12, "GROUP_MEMBER_LEFT", {"group_id": GID, "name": "艾莉"}),
        (20, "GROUP_LEFT", {**pos, "group_id": GID, "duration": 1200}),
        (30, "MOB_KILLED", {**pos, "monster_name": "組隊後的怪"}),
    ]
    events = [{"event_id": f"{cid}:{i:04d}", "character_id": cid, "event_type": t,
               "timestamp": (T0 + timedelta(minutes=m)).isoformat(), "payload": p}
              for i, (m, t, p) in enumerate(rows)]
    r = client.post("/api/v1/events/batch", headers=AUTH,
                    json={"schema_version": 1, "device_id": "mac", "events": events})
    assert r.json()["accepted"] == len(rows)


def test_group_list_and_share_page(client):
    seed(client)
    items = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"]
    assert len(items) == 1
    g = items[0]
    assert (g["group_id"], g["ongoing"], g["duration"], g["kills"], g["xp"]) == (GID, False, 1200, 2, 300)
    assert [(m["name"], m["class"], m["left"]) for m in g["members"]] == [("艾莉", "PRIEST", True), ("波波", "MAGE", False)]
    tok = g["token"]
    assert len(tok) == 12
    assert client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"][0]["token"] == tok   # stable

    d = client.get(f"/api/v1/shared/party/{tok}").json()          # no login needed with the link
    assert d["owner"] == {"name": "小德", "full_name": None, "class": "DRUID", "level": 22} and d["full_names"] == {}
    assert d["stats"]["kills"] == 2 and d["stats"]["xp"] == 300 and d["stats"]["loot_value"] == 39
    assert d["kills_by"] == [{"name": "小德", "kills": 1, "monsters": [{"name": "迪菲亞盜賊", "count": 1}]},
                             {"name": "波波", "kills": 1, "monsters": [{"name": "迪菲亞盜賊", "count": 1}]}]
    assert d["deaths"] == 1 and d["instances"] == ["死亡礦坑"] and d["zones"] == ["西部荒野"]
    # when each member was in the group, for the replay: 艾莉 from the start until she left
    assert {m["name"]: m["spans"] for m in d["members"]} == {"艾莉": [["2026-11-22T12:00:00Z", "2026-11-22T12:12:00Z"]],
                                                             "波波": [["2026-11-22T12:02:00Z", None]]}
    assert d["maps"] == [{"map_id": 1436, "name": "西部荒野", "has_image": False, "members": {},
                          "points": [["2026-11-22T12:01:00Z", 40.0, 50.0], ["2026-11-22T12:10:00Z", 42.0, 50.0]]}]
    text = str(d)
    assert "組隊前的怪" not in text and "組隊後的怪" not in text       # only the session's own window
    assert "秘密" not in text and "CHAT_MESSAGE" not in text          # never any chat
    assert [e["type"] for e in d["timeline"]][:3] == ["GROUP_JOINED", "GROUP_MEMBER_JOINED", "MOB_KILLED"]

    page = client.get(f"/party/{tok}")
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert 'property="og:title"' in page.text and "秘密" not in page.text     # the link's preview lines, never chat
    assert client.get("/api/v1/shared/party/wrongwrong12").status_code == 404
    assert client.get(f"/api/v1/shared/party/{tok}/map/1436").status_code == 404      # no image uploaded
    # the party link opens nothing else
    assert client.get("/api/v1/events", headers={"Authorization": f"Bearer {tok}"}).status_code == 403
    assert client.get(f"/voice?t={tok}").status_code == 404


def test_shared_map_only_for_maps_of_that_session(client):
    seed(client)
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), (40, 90, 40)).save(buf, "JPEG")
    jpeg = buf.getvalue()
    for m in (1436, 1429):
        client.put(f"/api/v1/maps/{m}/image", content=jpeg, headers=AUTH)
    tok = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"][0]["token"]
    assert client.get(f"/api/v1/shared/party/{tok}/map/1436").content == jpeg
    assert client.get(f"/api/v1/shared/party/{tok}/map/1429").status_code == 404
    assert client.get(f"/api/v1/shared/party/{tok}").json()["maps"][0]["has_image"] is True


def test_unfinished_group_runs_to_the_latest_data(client):
    seed(client, "c2")
    late = {"event_id": "c2:9000", "character_id": "c2", "event_type": "GROUP_JOINED",
            "timestamp": (T0 + timedelta(minutes=40)).isoformat(),
            "payload": {"group_id": "inst:g2", "members": [{"name": "新隊友"}]}}
    kill = {"event_id": "c2:9001", "character_id": "c2", "event_type": "MOB_KILLED",
            "timestamp": (T0 + timedelta(minutes=55)).isoformat(), "payload": {"monster_name": "野豬"}}
    client.post("/api/v1/events/batch", headers=AUTH,
                json={"schema_version": 1, "device_id": "mac", "events": [late, kill]})
    items = client.get("/api/v1/groups?character_id=c2", headers=READ).json()["items"]
    assert [i["group_id"] for i in items] == ["inst:g2", GID]              # newest first
    assert items[0]["ongoing"] is True and items[0]["duration"] == 900 and items[0]["kills"] == 1


def test_group_list_respects_the_character_share_token(client):
    seed(client, "c1")
    seed(client, "c2")
    tok = client.post("/api/v1/characters/c1/voice-token", headers=AUTH).json()["token"]
    S = {"Authorization": f"Bearer {tok}"}
    assert len(client.get("/api/v1/groups?character_id=c1", headers=S).json()["items"]) == 1
    assert client.get("/api/v1/groups?character_id=c2", headers=S).status_code == 403
    assert client.get("/api/v1/groups?character_id=c1").status_code == 401


def test_party_page_data_from_members(client):
    seed(client)
    extra = [
        (3, "PARTY_LOOT", {"looter": "波波", "item_id": 9, "item_name": "綠色法杖", "count": 1, "sell_price": 500}),
        (3, "PARTY_LOOT", {"looter": "波波", "item_id": 2, "item_name": "亞麻布", "count": 4, "sell_price": 13}),
        (4, "PARTY_MEMBER_DIED", {"name": "艾莉", "map_id": 1436, "x": 41.0, "y": 50.0}),
        (5, "GROUP_METER", {"group_id": GID, "damage": {"": 300, "波波": 500}, "healing": {"艾莉": 250}}),
        (6, "GROUP_METER", {"group_id": GID, "damage": {"": 100}, "healing": {}, "taken": {"": 80, "波波": 20}, "fight": 40,
                            "spells": {"": {"月火術": 70, "近戰": 30}, "波波": {"射擊": 9}},
                            "best": {"": [70, "月火術", "迪菲亞盜賊", True], "波波": "bad"},
                            "hits": {"": [10, 4], "波波": [1, "x"]}, "cc": {"艾莉": [2, 1]}, "over": {"艾莉": 50},
                            "hurt": {"迪菲亞盜賊｜近戰": 70, "迪菲亞法師｜火球術": 30}}),
        (6, "PARTY_POSITIONS", {"group_id": GID, "map_id": 1436, "members": {"波波": {"x": 41.5, "y": 50.5}}}),
        (7, "PARTY_POSITIONS", {"group_id": GID, "map_id": 1436, "members": {"波波": {"x": 42.5, "y": 50.5}}}),
        (8, "GROUP_MEMBER_LEVEL_UP", {"group_id": GID, "name": "波波", "level": 22}),
        (9, "QUEST_COMPLETED", {"quest_id": 5, "quest_name": "清理荒野", "xp_reward": 900, "money_reward": 600}),
        (9, "SKILL_UP", {"text": "你的剝皮技能提高到了79。"}),
        (10, "SKILL_UP", {"text": "你的剝皮技能提高到了80。"}),
        (25, "PARTY_LOOT", {"looter": "波波", "item_id": 9, "item_name": "組隊後的東西", "count": 1}),
        (4, "PARTY_LOOT", {"looter": "波波", "item_id": 8, "item_name": "買來的子彈", "count": 200, "how": "received"}),
        (4, "ITEM_LOOTED", {"item_id": 7, "item_name": "自己做的繃帶", "count": 20, "sell_price": 10, "how": "created"}),
        (7, "GROUP_ENCOUNTER", {"name": "范克里夫", "success": True, "duration": 95,
                                "damage": {"": 40, "波波": 60}, "healing": {"艾莉": 30}, "taken": {"": 50}}),
        (4, "ITEM_LOOTED", {"item_id": 9, "item_name": "戰利品", "count": 1, "sell_price": 500}),      # a roll, not a pick-up
    ]
    events = [{"event_id": f"x:{i:04d}", "character_id": "c1", "event_type": t,
               "timestamp": (T0 + timedelta(minutes=m, seconds=i)).isoformat(), "payload": p}
              for i, (m, t, p) in enumerate(extra)]
    client.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "mac", "events": events})
    # rows from the combat log file: one per hit or miss
    t = int((T0 + timedelta(minutes=5)).timestamp() * 1000)
    hit = lambda pos, who, spell, amount, crit=0, miss=None, pet=0, raw=None, at=t: [     # noqa: E731
        pos, at, "out", who, pet, "x", "迪菲亞盜賊", 589, 1, spell, 1, "range", amount, raw, -1, 0, 0, 0, crit, 0, 0, miss,
        None, None, None, None, None]
    rows = [hit(1, "", "月火術", 100, raw=125), hit(2, "", "月火術", 140, raw=175), hit(3, "", "月火術", 300, 1, raw=375),
            hit(4, "", "月火術", 0, miss="RESIST"), hit(5, "波波", "射擊", 80), hit(6, "波波", "爪擊", 30, pet=1),
            hit(7, "", "月火術", 999, at=t + 3600_000)]                               # after the group ended
    assert client.post("/api/v1/combat/hits", json={"character_id": "c1", "source": "log.txt", "rows": rows}).status_code == 401
    post = lambda r: client.post("/api/v1/combat/hits", headers=AUTH,                 # noqa: E731
                                 json={"character_id": "c1", "source": "log.txt", "rows": r})
    assert post(rows).json()["accepted"] == 7 and post(rows).json()["changes"] == 7      # sent again: replaced, not doubled
    assert post([rows[0][:5]]).status_code == 422
    tok = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"][0]["token"]
    d = client.get(f"/api/v1/shared/party/{tok}").json()
    moon, shot, claw = d["skills"]
    assert (moon["who"], moon["spell"], moon["attempts"], moon["hits"], moon["missed"], moon["total"]) == ("小德", "月火術", 4, 3, 1, 540)
    assert (moon["min"], moon["max"], moon["avg"], moon["median"]) == (100, 300, 180.0, 140)
    assert moon["normal"] == {"n": 2, "min": 100, "max": 140, "avg": 120.0, "total": 240}
    assert moon["crit"] == {"n": 1, "min": 300, "max": 300, "avg": 300.0, "total": 300}
    assert moon["misses"] == [{"type": "RESIST", "name": "抵抗", "count": 1}] and moon["reduced"] == 0.2
    assert (shot["who"], shot["pet"], shot["reduced"], claw["spell"], claw["pet"]) == ("波波", False, None, "爪擊", True)
    base = f"/api/v1/shared/party/{tok}"
    assert post([hit(8, "", "月火術", 60) [:6] + ["迪菲亞法師", 590] + hit(8, "", "月火術", 60)[8:]]).json()["accepted"] == 1
    r = client.get(base + "/skills").json()
    assert [(e["name"], e["damage"], e["hits"]) for e in r["enemies"]] == [("迪菲亞盜賊", 650, 6), ("迪菲亞法師", 60, 1)]
    one = client.get(base + "/skills", params={"enemy": "迪菲亞法師"}).json()["skills"]
    assert [(k["who"], k["total"], k["hits"]) for k in one] == [("小德", 60, 1)]
    am = client.get(base + "/amounts", params={"spell": "月火術"}).json()["members"]
    assert am == [{"who": "小德", "normal": [100, 140, 60], "crit": [300]}]
    assert client.get(base + "/amounts", params={"spell": "爪擊", "pet": "true"}).json()["members"][0]["who"] == "波波"
    line = client.get(base + "/dps", params={"start": t, "end": t + 9000, "step": 5}).json()
    assert (line["start"], line["step"], line["count"]) == (t, 5, 2)
    assert line["series"]["小德"]["own"] == [600, 0] and line["series"]["波波"] == {"own": [80, 0], "pet": [30, 0]}
    assert client.get(base + "/dps", params={"step": 1}).json()["count"] <= 1501          # widened to stay drawable
    tl = client.get(base + "/timeline", params={"start": t - 1000, "end": t + 9000}).json()
    assert tl["start"] == t - 1000 and len(tl["hits"]) == 7
    assert tl["hits"][0] == [1000, "小德", 0, "月火術", 100, 0, None] and tl["hits"][2][5] == 1 and tl["hits"][3][6] == "抵抗"
    assert [h[3] for h in client.get(base + "/timeline", params={"start": t - 1000, "enemy": "迪菲亞法師"}).json()["hits"]] == ["月火術"]
    fs = client.get(base + "/fights").json()["items"]
    assert [(f["start"], f["end"], f["damage"], f["hits"]) for f in fs] == [(t, t, 710, 7)]
    assert fs[0]["enemies"] == [{"name": "迪菲亞盜賊", "damage": 650}, {"name": "迪菲亞法師", "damage": 60}]
    cast = hit(10, "波波", "瞄準射擊", 0)
    cast[2], cast[6], cast[13] = "cast", "迪菲亞法師", 2500
    assert post([cast]).json()["accepted"] == 1
    assert client.get(base + "/timeline", params={"start": t - 1000}).json()["casts"] == [[1000, "波波", 0, "瞄準射擊", 2500, "迪菲亞法師"]]
    assert client.get(base + "/timeline", params={"start": t - 1000, "enemy": "迪菲亞盜賊"}).json()["casts"] == []
    ev = client.get(base + "/hits", params={"limit": 4}).json()["items"]
    assert len(ev) == 4 and ev[3]["miss"] == "抵抗" and ev[0]["who"] == "小德" and ev[0]["spell"] == "月火術"
    assert post([hit(9, "=cmd()", "@x", 1)]).json()["accepted"] == 1               # a name shaped like a formula
    sheet = client.get(base + "/hits.csv")
    assert "'=cmd()" in sheet.text and "'@x" in sheet.text and ",-1.0," in sheet.text   # text is defused, numbers are not
    assert (sheet.headers["referrer-policy"], sheet.headers["x-content-type-options"], sheet.headers["x-frame-options"]) == \
        ("no-referrer", "nosniff", "DENY")
    assert sheet.headers["content-type"].startswith("text/csv") and len(sheet.text.strip().splitlines()) == 10     # 8 hits, a cast, the header line
    assert "999" not in sheet.text                                # nothing from outside the session
    assert client.get("/api/v1/shared/party/nope/skills").status_code == 404

    # ---- the same session for a tool: asked for by character, with a read token, in small pieces
    mine = "/api/v1/characters/c1/groups"
    assert client.get(mine).status_code == 401
    listed = client.get(mine, headers=READ).json()["items"]
    gid = listed[0]["group_id"]
    assert listed[0]["page"] == f"/party/{tok}" and listed[0]["kills"] == d["stats"]["kills"]
    assert client.get(mine, params={"limit": 1}, headers=READ).json()["items"] == listed[:1]
    one = client.get(f"{mine}/{gid}", headers=READ).json()
    assert one["kills_by"] == d["kills_by"] and [m["name"] for m in one["meter"]["members"]] == [m["name"] for m in d["meter"]["members"]]
    assert one["omitted"] == ["route", "timeline", "skills", "charts", "screenshots"]
    assert not {"maps", "marks", "timeline", "skills", "xp_points", "damage_minutes", "kill_times", "screenshots"} & set(one)
    # per-second figures and shares are worked out: 40 seconds of fighting in this session
    top = one["meter"]["members"][0]
    assert (top["name"], top["damage"], top["dps"], top["damage_pct"]) == ("波波", 500, 12.5, 55.6) and one["meter"]["group_dps"] == 22.5
    assert one["meter"]["members"][1]["crit_pct"] == 40.0 and one["meter"]["members"][2]["hps"] == 6.2
    fight = one["encounters"][0]
    assert fight["group_dps"] == round(100 / 95, 1) and fight["damage"][0] == {"name": "波波", "amount": 60, "dps": 0.6, "pct": 60.0}
    assert client.get(f"{mine}/latest", headers=READ).json()["group_id"] == gid          # "latest" stands for the newest
    more = client.get(f"{mine}/{gid}", params={"include": "route,timeline"}, headers=READ).json()
    assert more["maps"] == d["maps"] and more["timeline"] == d["timeline"] and more["omitted"] == ["skills", "charts", "screenshots"]
    assert client.get(f"{mine}/{gid}", params={"include": "all"}, headers=READ).json()["omitted"] == []
    assert client.get(f"{mine}/{gid}", params={"include": "nonsense"}, headers=READ).status_code == 400
    assert client.get(f"{mine}/nope", headers=READ).status_code == 404
    sk = client.get(f"{mine}/{gid}/skills", headers=READ).json()
    assert [(k["who"], k["spell"]) for k in sk["skills"]][:3] == [("小德", "月火術"), ("波波", "射擊"), ("波波", "爪擊")]
    assert [e["name"] for e in sk["enemies"]] == ["迪菲亞盜賊", "迪菲亞法師"]
    assert [k["spell"] for k in client.get(f"{mine}/{gid}/skills", params={"member": "波波"}, headers=READ).json()["skills"]] == ["射擊", "爪擊"]
    assert len(client.get(f"{mine}/{gid}/skills", params={"spell": "月火術", "enemy": "迪菲亞法師"}, headers=READ).json()["skills"]) == 1
    assert len(client.get(f"{mine}/{gid}/skills", params={"limit": 1}, headers=READ).json()["skills"]) == 1
    assert (sk["skills"][0]["hit_pct"], sk["skills"][0]["crit_pct"], sk["skills"][0]["pct_of_member"]) == (80.0, 25.0, 100.0)
    # one boss fight up close, by number or by name; or the whole session
    boss = client.get(f"{mine}/{gid}/fight", params={"boss": "1", "log": 5}, headers=READ).json()
    assert boss["fight"]["boss"] == "范克里夫" and boss["fight"]["number"] == 1 and boss["fight"]["seconds"] == 95
    assert [(m["name"], m["damage"], m["dps"], m["damage_pct"]) for m in boss["members"]] == [("波波", 60, 0.6, 60.0), ("小德", 40, 0.4, 40.0), ("艾莉", 0, 0.0, None)]
    assert boss["members"][2]["healing"] == 30 and boss["dps_over_time"]["step_seconds"] == 5
    assert client.get(f"{mine}/{gid}/fight", params={"boss": "范克里夫"}, headers=READ).json()["fight"]["number"] == 1
    lost = client.get(f"{mine}/{gid}/fight", params={"boss": "不存在"}, headers=READ)
    assert lost.status_code == 404 and "1. 范克里夫" in lost.json()["detail"]
    whole = client.get(f"{mine}/{gid}/fight", params={"log": 3}, headers=READ).json()
    assert whole["fight"]["boss"] is None and whole["members"][0]["name"] == "波波" and len(whole["log"]) == 3
    assert whole["skills"][0]["spell"] == "月火術" and "小德" in whole["dps_over_time"]["series"] and "at" in whole["log"][0]
    an = client.get(f"{mine}/{gid}/analysis", headers=READ).json()
    assert set(an) == {"group_id", "defence", "level_gaps", "dots", "guard", "buffs", "debuffs", "heals", "activity", "pets", "autoshot", "casts"}
    assert an["defence"][0]["name"] == "迪菲亞盜賊"
    part = client.get(f"{mine}/{gid}/analysis", params={"parts": "defence,activity", "limit": 1}, headers=READ).json()
    assert set(part) == {"group_id", "defence", "activity"} and len(part["defence"]) == 1
    assert client.get(f"{mine}/{gid}/analysis", params={"parts": "magic"}, headers=READ).status_code == 400
    # combat outside a session: any stretch of time
    when = {"start_time": T0.isoformat(), "end_time": (T0 + timedelta(hours=3)).isoformat()}
    wide = client.get("/api/v1/characters/c1/combat/skills", params=when, headers=READ).json()["skills"]
    assert wide[0]["total"] == 999 + 600 and wide[0]["spell"] == "月火術"             # includes the hit after the group ended
    assert client.get("/api/v1/characters/c1/combat/skills", headers=READ).json()["skills"] == []   # nothing in the last day
    assert client.get("/api/v1/characters/c1/combat/skills", params={"start_time": "2026-11-22T12:00:00"}, headers=READ).status_code == 400
    assert client.get("/api/v1/characters/c1/combat/analysis", params={**when, "parts": "defence"}, headers=READ).json()["defence"][0]["hits"] >= 6
    # the description a tool reads: every endpoint filed and explained
    api = client.get("/openapi.json").json()
    assert "character_id" in api["info"]["description"] and [t["name"] for t in api["tags"]][1] == "組隊 Groups"
    ops = {(m, p): o for p, methods in api["paths"].items() for m, o in methods.items()}
    assert ops[("get", "/api/v1/characters/{character_id}/groups/{group_id}/analysis")]["tags"] == ["組隊 Groups"]
    assert ops[("get", "/api/v1/characters/{character_id}/combat/skills")]["tags"] == ["戰鬥分析 Combat"]
    assert ops[("post", "/api/v1/events/batch")]["tags"] == ["上傳 Uploads"] and ops[("get", "/api/v1/world/items")]["tags"] == ["世界資料 World"]
    assert not [key for key, o in ops.items() if key[0] == "get" and not o.get("description")]      # nothing left unexplained

    loot = d["member_loot"]
    assert [(m["name"], m["count"], m["value"]) for m in loot] == [("波波", 5, 552)]
    assert [i["name"] for i in loot[0]["items"]] == ["綠色法杖", "亞麻布"]            # most valuable first
    assert "組隊後的東西" not in str(d)
    assert "買來的子彈" not in str(d["member_loot"]) and d["stats"]["items_looted"] == 3    # bought or crafted is not loot
    # the recorder's own loot, whole and valued like the members': not the crafted bandages, not the roll
    assert [(i["name"], i["count"], i["value"]) for i in d["my_loot"]] == [("亞麻布", 3, 39)]
    assert [m["level"] for m in d["members"] if m["name"] == "波波"] == [22]                # the level they ended on
    assert d["damage"] == [{"name": "波波", "amount": 500}, {"name": "小德", "amount": 400}]   # "" is the recorder
    assert d["healing"] == [{"name": "艾莉", "amount": 250}]
    assert {x["name"]: x["deaths"] for x in d["deaths_by"]} == {"小德": 1, "艾莉": 1}
    assert d["maps"][0]["members"] == {"波波": [["2026-11-22T12:06:05Z", 41.5, 50.5], ["2026-11-22T12:07:06Z", 42.5, 50.5]]}
    assert d["quests"] == [{"name": "清理荒野", "xp": 900, "money": 600}]
    assert d["skill_ups"] == ["你的剝皮技能提高到了80。"]                           # the latest line per skill
    kinds = [h["type"] for h in d["highlights"]]
    assert kinds.count("PARTY_MEMBER_DIED") == 1 and "GROUP_MEMBER_LEVEL_UP" in kinds and "PLAYER_DIED" in kinds
    assert d["pace"]["kills_per_hour"] == 6.0 and d["pace"]["xp_per_hour"] == 900
    assert d["xp_points"] == [["2026-11-22T12:05:00Z", 300]]
    m = d["meter"]
    assert m["fight_seconds"] == 40 and [x["name"] for x in m["members"]] == ["波波", "小德", "艾莉"]
    me_row = m["members"][1]
    assert (me_row["damage"], me_row["taken"], me_row["spells"][0]) == (400, 80, {"name": "月火術", "amount": 70})
    assert me_row["best"] == {"amount": 70, "spell": "月火術", "target": "迪菲亞盜賊", "crit": True}
    assert m["members"][0]["best"] is None and m["members"][2]["healing"] == 250
    assert (me_row["hits"], me_row["crits"], m["members"][0]["hits"]) == (10, 4, 0)
    assert (m["members"][2]["dispels"], m["members"][2]["interrupts"], m["members"][2]["overheal"]) == (2, 1, 50)
    assert m["threats"] == [{"enemy": "迪菲亞盜賊", "spell": "近戰", "amount": 70}, {"enemy": "迪菲亞法師", "spell": "火球術", "amount": 30}]
    assert len(d["kill_times"]) == d["stats"]["kills"]
    assert [list(x[1].items()) for x in d["damage_minutes"]] == [[("小德", 300), ("波波", 500)], [("小德", 100)]]
    boss = d["encounters"][0]
    assert (boss["name"], boss["success"], boss["duration"]) == ("范克里夫", True, 95)
    assert boss["damage"] == [{"name": "波波", "amount": 60}, {"name": "小德", "amount": 40}]
    types = {e["type"] for e in d["timeline"]}
    assert "GROUP_ENCOUNTER" not in types and not [e for e in d["timeline"] if e.get("item_name") == "戰利品"]
    assert not types & {"PARTY_POSITIONS", "GROUP_METER", "PARTY_LOOT", "CHAT_MESSAGE"}     # too noisy for a timeline
    # the noisy kinds can be left out of event lists, several at once
    r = client.get("/api/v1/events?character_id=c1&exclude_type=LOCATION_SAMPLE,PARTY_POSITIONS,GROUP_METER&limit=1000",
                   headers=READ).json()["items"]
    assert not {e["event_type"] for e in r} & {"LOCATION_SAMPLE", "PARTY_POSITIONS", "GROUP_METER"}
    assert "PARTY_LOOT" in {e["event_type"] for e in r}
    # the player's own totals never include what members picked up
    act = client.get("/api/v1/stats/activity?character_id=c1", headers=READ).json()
    assert act["items_looted"] == 3


def test_research_on_targets_pets_and_costs(client):
    client.put("/api/v1/characters/c1/snapshot", headers=AUTH, json={
        "captured_at": T0.isoformat(), "device_id": "mac", "data": {"name": "小德", "class": "DRUID", "level": 24}})
    ev = [(0, "GROUP_JOINED", {"group_id": GID, "members": [{"name": "波波", "class": "HUNTER", "level": 22}]}),
          (30, "GROUP_LEFT", {"group_id": GID, "duration": 1800})]
    client.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "mac", "events": [
        {"event_id": f"r:{i}", "character_id": "c1", "event_type": t, "timestamp": (T0 + timedelta(minutes=m)).isoformat(), "payload": p}
        for i, (m, t, p) in enumerate(ev)]})
    t = int((T0 + timedelta(minutes=5)).timestamp() * 1000)
    n = [0]

    def row(way, who, kind, spell, amount, at, *, pet=0, crit=0, glancing=0, miss=None, raw=None, overkill=-1, blocked=0,
            armor=None, level=None, guid="Creature-0-1-0-1-589-AAA", enemy="迪菲亞盜賊", unit="x", spell_id=1, school=1):
        n[0] += 1
        return [n[0], t + at, way, who, pet, unit, enemy, 589, spell_id, spell, school, kind, amount, raw, overkill, 0, blocked, 0,
                crit, glancing, 0, miss, None, None, armor, level, None, guid]
    rows = [
        row("out", "波波", "range", "自動射擊", 80, 0, raw=100, armor=400, level=24, spell_id=75),
        row("out", "波波", "range", "自動射擊", 90, 2000, raw=100, armor=300, level=24, spell_id=75),
        row("out", "", "swing", "近戰", 40, 2500, raw=50),
        row("out", "", "swing", "近戰", 0, 3000, miss="DODGE"),
        row("out", "", "swing", "近戰", 30, 3500, raw=50, glancing=1),
        row("out", "", "swing", "近戰", 90, 4000, raw=100, crit=1, blocked=5, overkill=12),          # the killing blow
        row("out", "", "spell", "月火術", 60, 4100, raw=60, school=64, guid="Creature-0-1-0-1-589-BBB", level=25, armor=400),
        row("out", "波波", "swing", "近戰", 20, 1000, pet=1, unit="小白"),
        row("in", "波波", "swing", "近戰", 15, 1500, pet=1, unit="小白"),
        row("cast", "", "0", "月火術", 30, 4000, raw=1500),
        row("cast", "", "1", "槌擊", 150, 4000),
        # a bleed that was up for 3 of the 4 seconds its target lived, and ticked twice
        row("aura", "", "APPLIED", "掃擊", None, 1000, miss="DEBUFF"), row("aura", "", "REFRESH", "掃擊", None, 2000, miss="DEBUFF"),
        row("aura", "", "REMOVED", "掃擊", None, 4000, miss="DEBUFF"),
        row("out", "", "dot", "掃擊", 12, 2000), row("out", "", "dot", "掃擊", 14, 3000),
        # a buff on a member for 2 of the seconds they were seen, and one never seen to end
        row("aura", "波波", "APPLIED", "野性印記", None, 1000, miss="BUFF", enemy=None, unit="小德-伺服器"),
        row("aura", "波波", "REMOVED", "野性印記", None, 3000, miss="BUFF", enemy=None, unit="小德-伺服器"),
        row("aura", "波波", "APPLIED", "強擊光環", None, 2000, miss="BUFF", enemy=None, unit="波波-伺服器"),
        row("death", "波波", None, None, None, 5000, pet=1, unit="小白", enemy=None),
        row("in", "", "swing", "近戰", 50, 2000), row("in", "", "swing", "近戰", 0, 2100, miss="DODGE"),
        row("in", "", "swing", "近戰", 30, 2200, blocked=10), row("in", "", "spell", "火球術", 80, 2300, crit=1),
        row("heal", "", "heal", "治療之觸", 70, 3000, raw=100, crit=1), row("heal", "", "hot", "回春術", 20, 3500, raw=20),
    ]
    rows += [row("out", "波波", "range", "自動射擊", 80, 10000 + at, spell_id=75) for at in [k * 2000 for k in range(22)] + [44600]]
    rows += [row("out", "波波", "swing", "近戰", 20, 20000 + i * 1500, pet=1, unit="小白") for i in range(20)]
    assert client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": "c1", "source": "l", "rows": rows}).status_code == 200
    assert client.post("/api/v1/combat/hits", headers=AUTH,                     # the shape older agents send
                       json={"character_id": "c2", "source": "old", "rows": [rows[0][:27]]}).status_code == 200
    tok = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"][0]["token"]
    r = client.get(f"/api/v1/shared/party/{tok}/research").json()
    foe, = r["defence"]
    assert (foe["name"], foe["level"], foe["units"], foe["kills"], foe["ttk"]["avg"]) == ("迪菲亞盜賊", "24–25", 2, 1, 4.0)
    assert foe["armor"] == {"min": 300, "max": 400, "median": 400, "n": 3}
    melee = {x["key"]: x for x in foe["types"]["melee"]["results"]}
    assert foe["types"]["melee"]["attempts"] == 4 and melee["DODGE"]["pct"] == 25.0 and melee["DODGE"]["ci"][0] < 25 < melee["DODGE"]["ci"][1]
    assert {x["key"] for x in foe["types"]["melee"]["results"]} == {"normal", "crit", "glancing", "DODGE"}
    assert foe["types"]["pet"]["attempts"] == 21 and foe["block"] == {"n": 1, "of": 29, "pct": 3.4, "ci": foe["block"]["ci"]}
    physical = next(x for x in foe["schools"] if x["school"] == "物理")
    assert physical["reduced"] == round(1 - (80 + 90 + 40) / 250, 3) and physical["n"] == 3     # glancing and critical hits are left out
    assert [m["who"] for m in foe["members"]] == ["波波", "小德"]
    gap = {(g["type"], g["gap"]): g for g in r["level_gaps"]}
    assert gap[("ranged", 2)]["attempts"] == 25 and gap[("melee", 0)]["dodge"]["n"] == 1 and gap[("spell", 1)]["attempts"] == 1
    pet, = r["pets"]
    assert (pet["who"], pet["pet"], pet["damage"], pet["taken"], pet["swing_seconds"], pet["melee"]["avg"]) == ("波波", "小白", 420, 15, 1.5, 20.0)
    shots, = r["autoshot"]
    assert (shots["who"], shots["cycle"], shots["late"]["n"]) == ("波波", 2.0, 1) and 0.98 < shots["efficiency"] < 1
    bleed, = r["dots"]
    assert (bleed["who"], bleed["spell"], bleed["applied"], bleed["targets"], bleed["up_seconds"], bleed["ticks"], bleed["tick_damage"]) == \
        ("小德", "掃擊", 2, 1, 3, 2, 26)
    assert bleed["coverage"] == round(3000 / 54600, 3) and bleed["per_application"] == 13.0
    on, = r["buffs"]
    mark = {b["spell"]: b for b in on["buffs"]}
    assert on["who"] == "波波" and (mark["野性印記"]["up_seconds"], mark["野性印記"]["by"], mark["野性印記"]["applied"]) == (2, "小德", 1)
    assert mark["強擊光環"]["up_seconds"] > 40                      # still up when the member was last seen
    me_guard, = r["guard"]
    assert (me_guard["who"], me_guard["attacks"], me_guard["damage"], me_guard["avg_hit"]) == ("小德", 4, 160, 53.3)
    assert (me_guard["dodge"]["n"], me_guard["block"]["n"], me_guard["crit"]["n"], me_guard["hit"]["pct"]) == (1, 1, 1, 75.0)
    touch, rejuv = r["heals"]
    assert (touch["spell"], touch["healing"], touch["overheal"], touch["crit"]["n"], rejuv["periodic"], rejuv["crit"]) == ("治療之觸", 70, 0.3, 1, True, None)
    # the healing of one stretch alone, to set fights side by side: only the touch falls in it
    part = client.get(f"/api/v1/shared/party/{tok}/heals?start={t + 2900}&end={t + 3100}").json()
    assert [h["spell"] for h in part["heals"]] == ["治療之觸"] and (part["start"], part["end"]) == (t + 2900, t + 3100)
    assert len(client.get(f"/api/v1/shared/party/{tok}/heals").json()["heals"]) == 2
    # the seconds with any healing in them, each once: the touch and the tick fall in the same one
    assert client.get(f"/api/v1/shared/party/{tok}/heal-times").json()["seconds"] == sorted({(t + 3000) // 1000, (t + 3500) // 1000})
    busy = {x["who"]: x for x in r["activity"]}
    assert busy["波波"]["share"] == 1.0 and busy["小德"]["active_seconds"] == 5 and busy["小德"]["active_dps"] == round((40 + 30 + 90 + 60 + 26) / 5, 1)
    cost, = r["casts"]
    assert (cost["cast_seconds"], cost["per_cast_second"]) == (1.5, 40.0) and pet["deaths"] == 1
    log = client.get(f"/api/v1/shared/party/{tok}/hits", params={"limit": 2000}).json()["items"]
    assert {e["way"] for e in log} == {"out", "in", "heal", "aura", "death"}
    dump = client.get(f"/api/v1/shared/party/{tok}/hits.json").json()
    assert dump["columns"][0] == "ts" and len(dump["rows"]) == len(rows) and len(dump["rows"][0]) == len(dump["columns"])
    boss = client.get(f"/api/v1/shared/party/{tok}/amounts", params={"spell": "自動射擊", "start": t, "end": t + 2500}).json()["members"]
    assert boss == [{"who": "波波", "normal": [80, 90], "crit": []}]
    assert (cost["spell"], cost["casts"], cost["damage"], cost["cost"], cost["per_point"], cost["power"]) == ("月火術", 1, 60, 30.0, 2.0, "法力")
    ac = client.get(f"/api/v1/shared/party/{tok}/across", params={"who": "波波", "spell": "自動射擊"}).json()["targets"]
    assert (ac[0]["enemy"], ac[0]["n"], ac[0]["armor"], ac[0]["reduced"]) == ("迪菲亞盜賊", 25, 400, 0.15) and ac[0]["ci"][0] < ac[0]["avg"] < ac[0]["ci"][1]
    db = client.get("/api/v1/combat/npcs?character_id=c1", headers=READ).json()["items"]
    assert db[0]["name"] == "迪菲亞盜賊" and client.get("/api/v1/combat/npcs?character_id=c1").status_code == 401
    # an agent that keeps where the unit stood: world yards, the UI map (0 inside a dungeon), the game's map
    placed = row("out", "", "swing", "近戰", 1, 2600) + ["Creature-0-1-48-1-589-AAA", -800.84, -90.56, 6.1988, 0, 48]
    assert client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": "c1", "source": "l", "rows": [placed]}).status_code == 200
    assert client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": "c1", "source": "l", "rows": [placed[:-1]]}).status_code == 422
    dump = client.get(f"/api/v1/shared/party/{tok}/hits.json").json()
    got = [dict(zip(dump["columns"], r)) for r in dump["rows"]]
    where = next(x for x in got if x["ts"] == placed[1])
    assert (where["p_guid"], where["x"], where["y"], where["facing"], where["map_id"], where["inst"]) == \
        ("Creature-0-1-48-1-589-AAA", -800.84, -90.56, 6.1988, 0, 48)
    assert next(x for x in got if x["ts"] == rows[0][1])["x"] is None        # rows from before: no position


def test_playing_alone_is_cut_into_sessions_with_the_same_pages_as_a_group(client):
    seed(client)                                                # a group session from T0 to T0+20 min
    at = lambda minutes: int((T0 + timedelta(minutes=minutes)).timestamp() * 1000)     # noqa: E731
    hit = lambda pos, minutes, amount, crit=0: [                                       # noqa: E731
        pos, at(minutes), "out", "", 0, "x", "迪菲亞盜賊", 589, 1, "月火術", 1, "range", amount, None, -1, 0, 0, 0, crit, 0, 0, None,
        None, None, None, None, None]
    rows = [hit(1, -60, 100), hit(2, -55, 120), hit(3, -50, 300, 1),          # alone, an hour before the group
            hit(4, -8, 50), hit(5, 5, 70), hit(6, 15, 80), hit(7, 28, 90), hit(8, 35, 110),   # a pause under an hour: the same
            # stretch, on into the group and out again
            hit(9, 200, 40),                                                  # one stray hit: too short to be a session
            hit(10, 300, 60), hit(11, 300.5, 75)]                             # short, but it killed something
    assert client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": "c1", "source": "l", "rows": rows}).status_code == 200
    kill = {"event_id": "c1:9100", "character_id": "c1", "event_type": "MOB_KILLED",
            "timestamp": (T0 + timedelta(minutes=300.5, seconds=2)).strftime("%Y-%m-%dT%H:%M:%SZ"), "payload": {"monster_name": "野棘捕獵者"}}
    client.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "mac", "events": [kill]})
    solo = client.get("/api/v1/characters/c1/solo", headers=READ).json()["items"]
    assert [(s["started_at"][11:16], s["ended_at"][11:16], s["damage"]) for s in solo] == [
        ("17:00", "17:00", 135),                                                          # thirty seconds and a kill
        ("12:20", "12:35", 200), ("11:00", "11:59", 570)]                                # newest first; the group's part cut out
    assert all(s["group_id"].startswith("solo-") and s["members"] == [] and s["page"] == "/party/" + s["token"] for s in solo)
    assert solo[1]["zone_name"] == "西部荒野" and solo[1]["kills"] == 1               # 組隊後的怪, killed at T0+30
    # the group's own list is as before, and its numbers do not take in what was fought alone
    groups = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"]
    assert len(groups) == 1 and not groups[0]["group_id"].startswith("solo")
    # the page: the same answers as a group session's, with one member
    first = solo[-1]
    d = client.get(f"/api/v1/shared/party/{first['token']}").json()
    assert d["solo"] is True and d["members"] == [] and d["owner"]["name"] == "小德"
    moon = d["skills"][0]
    assert (moon["who"], moon["spell"], moon["hits"], moon["total"], moon["crit"]["n"]) == ("小德", "月火術", 4, 570, 1)
    assert client.get(f"/api/v1/shared/party/{first['token']}/skills").json()["skills"][0]["total"] == 570
    # in parts like a group: the fighting cut where it pauses ten minutes or more
    assert [(p["kind"], p["started_at"][11:16], p["ended_at"][11:16]) for p in d["parts"]] == [("field", "11:00", "11:10"), ("field", "11:50", "11:52")]
    assert d["default_part"] == "all"
    assert client.get(f"/api/v1/shared/party/{first['token']}/research").status_code == 200
    assert client.get(f"/api/v1/shared/party/{groups[0]['token']}").json()["solo"] is False
    # for tools: the same endpoints as a group session, by its id or as the newest
    base = "/api/v1/characters/c1/groups/"
    assert client.get(base + first["group_id"], headers=READ).json()["solo"] is True
    assert client.get(base + "solo-latest", headers=READ).json()["group_id"] == solo[0]["group_id"]
    assert client.get(base + first["group_id"] + "/skills", headers=READ).json()["skills"][0]["total"] == 570
    assert client.get(base + first["group_id"] + "/analysis?parts=defence", headers=READ).status_code == 200
    assert client.get(base + "latest", headers=READ).json()["solo"] is False
    assert client.get(base + "solo-1", headers=READ).status_code == 404
    # it keeps its link while it grows
    more = [hit(10, -45, 60)]
    client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": "c1", "source": "l", "rows": more})
    again = client.get("/api/v1/characters/c1/solo", headers=READ).json()["items"][-1]
    assert (again["token"], again["damage"], again["ended_at"][11:16]) == (first["token"], 630, "11:59")
    # someone else's token does not get in
    assert client.get("/api/v1/characters/c1/solo").status_code == 401
    assert "/api/v1/characters/{character_id}/solo" in client.get("/openapi.json").json()["paths"]


def test_full_names_come_from_the_combat_log_and_are_only_shown(client):
    """The log writes "小德-德魯-PvP-KR": shown as "小德 德魯"; everything stays keyed by "小德"."""
    seed(client)
    t = int((T0 + timedelta(minutes=5)).timestamp() * 1000)
    rows = [[i, t + i, "aura", who, 0, unit, None, None, 1, "增益", 1, "APPLIED", None, None, None, None, None, None,
             0, 0, 0, "BUFF", None, None, None, None, None, None]
            for i, (who, unit) in enumerate([("", "小德-德魯-PvP-KR"), ("波波", "波波-火法-PvP-KR"), ("艾莉", "艾莉-甲-PvP-KR"),
                                             ("艾莉", "艾莉-乙-PvP-KR"), ("", "x"), ("", "迪菲亞盜賊")])]
    assert client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": "c1", "source": "l", "rows": rows}).status_code == 200
    me = client.get("/api/v1/characters/c1", headers=READ).json()
    assert (me["name"], me["full_name"]) == ("小德", "小德 德魯")
    g = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"][0]
    assert g["full_names"] == {"波波": "波波 火法"}                      # two 艾莉 seen: left short, never the wrong one
    assert [m["name"] for m in g["members"]] == ["艾莉", "波波"]
    d = client.get(f"/api/v1/shared/party/{g['token']}").json()
    assert d["full_names"] == {"小德": "小德 德魯", "波波": "波波 火法"} and d["owner"]["name"] == "小德"
    assert client.get("/api/v1/characters/c1/snapshot", headers=READ).json()["full_name"] == "小德 德魯"
    # the addon's own word wins, and a snapshot without it keeps what is known
    snap = lambda m, data: client.put("/api/v1/characters/c1/snapshot", headers=AUTH, json={      # noqa: E731
        "captured_at": (T0 + timedelta(minutes=m)).isoformat(), "device_id": "mac", "data": data})
    snap(60, {"name": "小德", "full_name": "小德 真名", "level": 22})
    assert client.get("/api/v1/characters/c1", headers=READ).json()["full_name"] == "小德 真名"
    snap(61, {"name": "小德", "level": 22})
    assert client.get("/api/v1/characters/c1", headers=READ).json()["full_name"] == "小德 真名"
    assert client.get("/api/v1/characters", headers=READ).json()["items"][0]["full_name"] == "小德 真名"


def test_buffs_and_debuffs_with_their_times(client):
    client.put("/api/v1/characters/c1/snapshot", headers=AUTH, json={
        "captured_at": T0.isoformat(), "device_id": "mac", "data": {"name": "小德", "class": "DRUID", "level": 24}})
    ev = [(0, "GROUP_JOINED", {"group_id": GID, "members": [{"name": "波波", "class": "HUNTER", "level": 22}]}),
          (30, "GROUP_LEFT", {"group_id": GID, "duration": 1800})]
    client.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "mac", "events": [
        {"event_id": f"a:{i}", "character_id": "c1", "event_type": t, "timestamp": (T0 + timedelta(minutes=m)).isoformat(), "payload": p}
        for i, (m, t, p) in enumerate(ev)]})
    t = int((T0 + timedelta(minutes=5)).timestamp() * 1000)
    me_guid, mob = "Player-1-00000001", "Creature-0-1-0-1-568-AAA"

    def aura(n, at, who, kind, spell, kind_of, *, enemy=None, unit="暗皮戰士", guid=me_guid, stacks=None):
        return [n, t + at, "aura", who, 0, unit, enemy, None, 7405 if spell == "破甲攻擊" else 1, spell, 1, kind, stacks,
                *[None] * 8, kind_of, *[None] * 5, guid]
    rows = [
        aura(1, 0, "", "APPLIED", "破甲攻擊", "DEBUFF"),
        aura(2, 1000, "", "APPLIED_DOSE", "破甲攻擊", "DEBUFF", stacks=2),
        aura(3, 2000, "", "APPLIED_DOSE", "破甲攻擊", "DEBUFF", stacks=3),
        aura(4, 2500, "", "REFRESH", "破甲攻擊", "DEBUFF"),
        aura(5, 4000, "", "REMOVED", "破甲攻擊", "DEBUFF"),
        aura(6, 500, "", "APPLIED", "王者祝福", "BUFF", unit="艾莉-伺服器"),                    # never seen to wear off
        aura(7, 1500, "", "APPLIED", "精靈之火", "DEBUFF", enemy="暗皮戰士", unit="小德-伺服器", guid=mob),
        aura(8, 3500, "", "REMOVED", "精靈之火", "DEBUFF", enemy="暗皮戰士", unit="小德-伺服器", guid=mob),
    ]
    assert client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": "c1", "source": "l", "rows": rows}).status_code == 200
    r = client.get(f"/api/v1/characters/c1/combat/auras?group_id={GID}", headers=READ).json()
    by = {a["spell"]: a for a in r["auras"]}
    sunder = by["破甲攻擊"]
    assert (sunder["target"], sunder["caster"], sunder["type"], sunder["on_enemy"]) == ("小德", "暗皮戰士", "DEBUFF", False)
    assert (sunder["seconds"], sunder["stacks"], sunder["refreshes"], sunder["still_up"]) == (4.0, 3, 1, False)
    kings = by["王者祝福"]
    assert kings["caster"] == "艾莉" and kings["still_up"] and kings["end"] is None
    fire = by["精靈之火"]
    assert (fire["target"], fire["caster"], fire["on_enemy"], fire["seconds"]) == ("暗皮戰士", "小德", True, 2.0)
    assert [a["spell"] for a in r["auras"]] == ["破甲攻擊", "王者祝福", "精靈之火"]           # in the order they started
    only = client.get(f"/api/v1/characters/c1/combat/auras?group_id={GID}&type=DEBUFF&on=members", headers=READ).json()
    assert [a["spell"] for a in only["auras"]] == ["破甲攻擊"]
    assert client.get(f"/api/v1/characters/c1/combat/auras?group_id={GID}&type=X", headers=READ).status_code == 422
    # summed up per member, and stack rows never count as new applications anywhere
    a = client.get(f"/api/v1/characters/c1/groups/{GID}/analysis?parts=debuffs,dots", headers=READ).json()
    assert a["debuffs"] == [{"who": "小德", "spell": "破甲攻擊", "spell_id": 7405, "times": 1, "stacks": 3,
                             "up_seconds": 4, "by": "暗皮戰士"}]
    assert a["dots"][0]["applied"] == 1
    # the session's page gets the effects on the group (not on enemies) through its link
    tok = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"][0]["token"]
    shared = client.get(f"/api/v1/shared/party/{tok}/auras").json()["auras"]
    assert [x["spell"] for x in shared] == ["破甲攻擊", "王者祝福"]
    assert client.get(f"/api/v1/shared/party/{tok}/aggro").json() == {"fights": []}
    assert "debuffs" in client.get(f"/api/v1/shared/party/{tok}/research").json()


def test_replay_assets(client):
    # the party page's 3D replay: its script and three.js come from this server, as scripts
    for name in ("replay.js", "scenery.js", "figures.js", "themes.js", "parts.js", "three.module.min.js"):
        r = client.get(f"/assets/{name}")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")
    assert 'from "./three.module.min.js"' in client.get("/assets/replay.js").text
    assert 'from "./scenery.js"' in client.get("/assets/replay.js").text
    assert 'from "./parts.js"' in client.get("/assets/figures.js").text
    assert 'from "./figures.js"' in client.get("/assets/replay.js").text and 'from "./themes.js"' in client.get("/assets/replay.js").text
    # its own address: the party page ending in #replay, which Back leaves and a link opens
    js = client.get("/assets/replay.js").text
    assert "ctx.link" in js and "ctx.onOpen(shut)" in js
    assert "max-age" in client.get("/assets/three.module.min.js").headers["cache-control"]
    for name in ("party.html", "..%2Fmain.py", "vendor%2Fthree.module.min.js", "nope.js"):
        assert client.get(f"/assets/{name}").status_code == 404


def test_a_session_is_told_in_lines_someone_writes_from_its_brief(client):
    seed(client)
    tok = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"][0]["token"]
    base = f"/api/v1/shared/party/{tok}/narration"
    none = client.get(base).json()                                                           # none yet: the replay plays without
    assert none["styles"] == [] and [x["label"] for x in none["available"]] == ["播報", "旁白", "熱血"]
    ms = lambda minutes, sec=0: int((T0 + timedelta(minutes=minutes, seconds=sec)).timestamp() * 1000)   # noqa: E731
    row = lambda pos, ts, way, who, enemy, spell, kind, amount, over=None, guid=None: (            # noqa: E731
        [pos, ts, way, who, 0, "x", enemy, None, 0, spell, 1, kind, amount, None, over] + [None] * 12 + [guid] + [None] * 6)
    mob = "Creature-0-1-0-1-1-0001"
    rows = [row(1, ms(3), "out", "波波", "迪菲亞盜賊", "火球術", "spell", 210, 5, mob),
            row(2, ms(8, 50), "in", "", None, "溺水", "env", 96),                               # the recorder drowned
            row(3, ms(9), "death", "", None, None, None, None),
            row(4, ms(11), "death", "波波", None, None, None, None)]                             # and nothing says why 波波 fell
    assert client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": "c1", "source": "l", "rows": rows}).status_code == 200
    text = client.get(base + "/brief").text
    assert "# 旁白稿資料：死亡礦坑" in text and "- 小德：22 級德魯伊（紀錄這場的人）" in text and "## 怎麼寫" in text
    assert "## 風格：旁白" in text and "## 風格：播報" in client.get(base + "/brief", params={"style": "cast"}).text
    assert client.get(base + "/brief", params={"style": "rap"}).status_code == 422
    assert "2026-11-22T12:09:00Z（20:09:00） 小德 倒下。倒下前 15 秒受到 環境：溺水 96" in text
    assert "波波 倒下。紀錄裡沒有他倒下前受傷的資料：只說他倒下，不要講原因" in text
    assert "整場最痛的一下：波波的火球術打在迪菲亞盜賊身上，210" in text and "打倒的怪（共 1 隻）：迪菲亞盜賊 1" in text
    assert "進入副本：死亡礦坑" in text and "秘密" not in text                                  # never any chat
    assert client.get(base + "/brief", params={"tz": 0}).text.count("（12:09:00）") == 1

    lines = {"lines": [{"t": "2026-11-22T12:09:00Z", "text": " 小德  倒下了。 "},
                       {"t": "2026-11-22T12:03:00Z", "by": "2026-11-22T12:03:20Z", "text": "波波一發火球。"}], "author": "test"}
    assert client.put(base, json=lines).status_code == 401                                  # writing needs a token
    assert client.put(base, json=lines, headers=READ).status_code == 403
    assert client.put(base, json={"lines": [{"t": "2026-11-23T12:00:00Z", "text": "x"}]}, headers=AUTH).status_code == 422   # not in the session
    assert client.put(base, json={"lines": [{"t": "2026-11-22T12:03:00Z", "by": "2026-11-22T12:02:00Z", "text": "x"}]}, headers=AUTH).status_code == 422
    assert client.put(base, json={"lines": []}, headers=AUTH).status_code == 422
    assert client.put(base, json=lines, headers=AUTH).json()["lines"] == 2
    got, = client.get(base).json()["styles"]                                                # anyone with the link reads it, in order
    assert got["lines"] == [{"t": "2026-11-22T12:03:00Z", "text": "波波一發火球。", "by": "2026-11-22T12:03:20Z"},
                            {"t": "2026-11-22T12:09:00Z", "text": "小德 倒下了。"}] and (got["style"], got["label"], got["author"]) == ("story", "旁白", "test")
    # told again in another style, kept apart; what the first writer made of the session is handed to the next
    hype = {"lines": [{"t": "2026-11-22T12:03:00Z", "text": "火球！！"}], "overview": "兩個人的死亡礦坑。"}
    assert client.put(base, params={"style": "rap"}, json=hype, headers=AUTH).status_code == 422
    assert client.put(base, params={"style": "hype"}, json=hype, headers=AUTH).json()["style"] == "hype"
    assert [(x["style"], len(x["lines"])) for x in client.get(base).json()["styles"]] == [("story", 2), ("hype", 1)]
    assert "## 之前整理過的概況" in client.get(base + "/brief", params={"style": "cast"}).text
    assert client.delete(base, params={"style": "hype"}, headers=AUTH).json() == {"removed": True}
    assert client.get("/api/v1/shared/party/wrongwrong12/narration").status_code == 404
    assert client.delete(base).status_code == 401 and client.delete(base, headers=AUTH).json() == {"removed": True}
    assert client.get(base).json()["styles"] == []


def test_background_is_kept_for_the_whole_server_and_reaches_the_brief(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from conftest import TOKEN
    asked = []

    def wiki(site, title):
        asked.append(title)
        if title == "Nobody":
            return None
        if title == "Down":
            raise RuntimeError("no network")
        return {"title": "The Deadmines", "url": "https://wiki.test/The_Deadmines", "revision": 7, "revised_at": "2026-01-01T00:00:00Z",
                "text": "A mine under Westfall.\n== References ==\n1. a book"}
    client = TestClient(create_app(str(tmp_path / "lore.db"), TOKEN, READ_TOKEN, lore_fetch=wiki))
    seed(client)
    fetch = lambda **body: client.post("/api/v1/lore/pages/fetch", json=body, headers=AUTH)       # noqa: E731
    assert client.post("/api/v1/lore/pages/fetch", json={"title": "Deadmines"}).status_code == 401
    assert client.post("/api/v1/lore/pages/fetch", json={"title": "Deadmines"}, headers=READ).status_code == 403
    page = fetch(title="Deadmines", about=["死亡礦坑"]).json()
    assert (page["title"], page["revision"], page["license"], page["cached"], page["text"]) == \
        ("The Deadmines", 7, "CC BY-SA 4.0", False, "A mine under Westfall.")              # as the wiki had it, without its footnotes
    again = fetch(title="the deadmines", about=["西部荒野"]).json()                          # kept: the wiki is not asked twice
    assert again["cached"] is True and again["about"] == ["死亡礦坑", "西部荒野"] and asked == ["Deadmines"]
    assert fetch(title="The Deadmines", refresh=True).json()["cached"] is False and len(asked) == 2
    assert fetch(title="Nobody").status_code == 404 and fetch(title="Down").status_code == 502
    assert fetch(title="a|b").status_code == 422 and fetch(title="x", site="elsewhere").status_code == 422
    assert client.get("/api/v1/lore/pages").status_code == 401
    listed = client.get("/api/v1/lore/pages", params={"about": "死亡礦坑"}, headers=READ).json()
    assert listed["total"] == 1 and "text" not in listed["items"][0]
    assert client.get(f"/api/v1/lore/pages/{page['id']}", headers=READ).json()["text"] == "A mine under Westfall."

    note = {"title": "死亡礦坑的來歷", "text": "西部荒野地底的舊礦坑。", "about": ["死亡礦坑"], "sources": [f"page:{page['id']}"], "by": "test"}
    assert client.put("/api/v1/lore/notes", json=note, headers=READ).status_code == 403
    assert client.put("/api/v1/lore/notes", json={**note, "sources": ["page:999"]}, headers=AUTH).status_code == 422
    made = client.put("/api/v1/lore/notes", json=note, headers=AUTH).json()
    assert (made["status"], made["version"], made["written_by"]) == ("draft", 1, "test")
    tok = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"][0]["token"]
    brief = lambda: client.get(f"/api/v1/shared/party/{tok}/narration/brief").text             # noqa: E731
    text = brief()
    assert "## 背景（空檔可以聊的話題）" in text and "〔死亡礦坑〕死亡礦坑的來歷：西部荒野地底的舊礦坑。（草稿，還沒確認）" in text
    assert "來源原文（Warcraft Wiki「The Deadmines」修訂 7，CC BY-SA 4.0）：A mine under Westfall." in text
    assert client.post(f"/api/v1/lore/notes/{made['id']}/confirm", headers=READ).status_code == 403
    assert client.post(f"/api/v1/lore/notes/{made['id']}/confirm", headers=AUTH).json()["status"] == "confirmed"
    text = brief()                                              # confirmed: told as fact, and the source text need not be read again
    assert "死亡礦坑的來歷：西部荒野地底的舊礦坑。\n" in text and "來源原文" in text and "〔死亡礦坑〕來源原文" not in text
    changed = client.put("/api/v1/lore/notes", json={**note, "id": made["id"], "text": "改過。"}, headers=AUTH).json()
    assert (changed["status"], changed["version"]) == ("draft", 2)                           # changed: to be checked again
    assert client.get("/api/v1/lore/notes", params={"status": "confirmed"}, headers=READ).json()["total"] == 0
    assert client.delete(f"/api/v1/lore/notes/{made['id']}", headers=AUTH).json() == {"removed": True}


def test_the_owner_writes_and_speaks_narrations_from_the_back_office(tmp_path):
    import time
    from fastapi.testclient import TestClient
    from app.main import create_app
    from conftest import TOKEN
    asked, spoken, answer = [], [], {"text": '好的，這是旁白稿：```json\n{"overview": "兩個人的礦坑。", "lines": [{"t": "2026-11-22T12:03:00Z", '
                                             '"text": "波波一發火球。"}, {"t": "2026-11-22T12:09:00Z", "text": "小德倒下。"}]}\n```'}

    def llm(cfg, system, user):
        asked.append((cfg["llm_base"], cfg["llm_model"], cfg["llm_key"], user))
        if answer["text"] is None:
            raise RuntimeError("語言模型服務回了 401")
        return answer["text"]

    def tts(cfg, text):
        spoken.append((cfg["tts_provider"], cfg["edge_voice"], text))
        return b"ID3" + text.encode()
    app = create_app(str(tmp_path / "studio.db"), TOKEN, READ_TOKEN, narration_llm=llm, narration_tts=tts)
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    seed(lan)
    A = "/api/v1/admin/narration"
    assert web.get("/admin/narration").status_code == 404 and web.get(A + "/sessions").status_code == 404      # the owner's network only
    assert "旁白後台" in lan.get("/admin/narration").text and "/admin/narration" in lan.get("/admin").text
    one, = lan.get(A + "/sessions").json()["items"]
    assert (one["character"], one["told"], len(one["token"])) == ("小德", [], 12)
    tok = one["token"]

    def wait(kind, style="story"):
        for _ in range(200):
            job = lan.get(f"{A}/sessions/{tok}").json()["jobs"].get(f"{kind}|{style}")
            if job and job["state"] != "running":
                return job
            time.sleep(0.02)
        raise AssertionError("the job never ended")

    # the services: a key goes in and never comes back out
    assert lan.post(f"{A}/sessions/{tok}/generate").status_code == 409                    # nothing set up yet
    first = lan.get(A + "/settings").json()
    assert first["settings"]["llm_base"] == "https://api.poe.com/v1" and first["settings"]["tts_provider"] == "browser"
    assert [p["id"] for p in first["providers"]] == ["browser", "edge", "elevenlabs"] and not first["settings"]["llm_key_set"]
    saved = lan.put(A + "/settings", json={"llm_key": "sk-secret-0123456789", "llm_model": "Some-Model"})
    assert saved.json()["settings"]["llm_key_set"] and saved.json()["settings"]["llm_key_tail"] == "6789" and "sk-secret" not in saved.text
    assert "sk-secret" not in lan.get(A + "/settings").text
    assert lan.put(A + "/settings", json={"llm_model": "Other"}).json()["settings"]["llm_key_set"]       # left out: kept
    assert lan.put(A + "/settings", json={"tts_provider": "pigeon"}).status_code == 422
    assert lan.put(A + "/settings", json={"llm_base": "ftp://x"}).status_code == 422

    # writing: the model is given the session's brief; what it answers is checked and kept
    assert lan.post(f"{A}/sessions/{tok}/generate").json()["state"] == "running"
    assert wait("write") == {"state": "done", "message": "寫好了，2 句", "at": wait("write")["at"]}
    base, model, key, brief = asked[0]
    assert (base, model, key) == ("https://api.poe.com/v1", "Other", "sk-secret-0123456789")
    assert "# 旁白稿資料：死亡礦坑" in brief and "## 風格：旁白" in brief and lan.get(f"{A}/sessions/{tok}/brief").text.startswith(brief[:300])
    tale, = lan.get(f"{A}/sessions/{tok}").json()["narrations"]
    assert (tale["style"], tale["author"], tale["overview"], [x["text"] for x in tale["lines"]]) == \
        ("story", "Other", "兩個人的礦坑。", ["波波一發火球。", "小德倒下。"])
    assert len(web.get(f"/api/v1/shared/party/{tok}/narration").json()["styles"][0]["lines"]) == 2       # the replay gets it
    # a part of the session is written apart: its own lines, under "<token>~<part>"; the whole keeps its own
    whole_ = lan.get(f"{A}/sessions/{tok}").json()
    assert whole_["part"] is None and whole_["base"] == tok and isinstance(whole_["parts"], list)
    a0 = int(datetime.fromisoformat(whole_["started_at"].replace("Z", "+00:00")).timestamp())
    part = f"{a0}-{a0 + 600}"
    one = lan.get(f"{A}/sessions/{tok}~{part}").json()
    assert (one["token"], one["part"], one["narrations"]) == (f"{tok}~{part}", part, [])
    assert lan.put(f"{A}/sessions/{tok}~{part}/lines", json={"lines": [{"t": whole_["started_at"], "text": "開場。"}]}).json() == {"lines": 1}
    assert [x["text"] for x in lan.get(f"{A}/sessions/{tok}~{part}").json()["narrations"][0]["lines"]] == ["開場。"]
    assert len(lan.get(f"{A}/sessions/{tok}").json()["narrations"][0]["lines"]) == 2
    assert lan.get(A + "/sessions").json()["items"][0]["parts_told"] == 1
    assert [p["told"] for p in lan.get(f"{A}/sessions/{tok}").json()["parts"] if p["id"] == part] == [1]
    assert web.get(f"/api/v1/shared/party/{tok}~{part}/narration").json()["styles"][0]["lines"][0]["text"] == "開場。"
    assert lan.delete(f"{A}/sessions/{tok}~{part}/lines").json() == {"removed": True}
    for bad, said in ((None, "401"), ("沒有 JSON", "沒有回傳 JSON"), ('{"lines": [{"t": "2027-01-01T00:00:00Z", "text": "x"}]}', "outside the session")):
        answer["text"] = bad
        lan.post(f"{A}/sessions/{tok}/generate", params={"style": "hype"})
        failed = wait("write", "hype")
        assert failed["state"] == "error" and said in failed["message"]
    assert [t["style"] for t in lan.get(f"{A}/sessions/{tok}").json()["narrations"]] == ["story"]          # nothing kept from those

    # speaking: one file per line in the chosen voice, kept; a changed line loses its file
    assert lan.post(f"{A}/sessions/{tok}/voice").status_code == 409                       # the browser speaks: no files
    lan.put(A + "/settings", json={"tts_provider": "edge"})
    assert lan.post(f"{A}/sessions/{tok}/voice", params={"style": "cast"}).status_code == 404
    lan.post(f"{A}/sessions/{tok}/voice")
    assert wait("voice")["message"] == "語音好了，新唸了 2 句，共 2 句" and spoken[0] == ("edge", "zh-TW-HsiaoChenNeural", "波波一發火球。")
    lines = web.get(f"/api/v1/shared/party/{tok}/narration").json()["styles"][0]["lines"]
    assert all(x["audio"].startswith(f"/api/v1/shared/party/{tok}/narration/audio/") for x in lines)
    heard = web.get(lines[0]["audio"])
    assert heard.content == "ID3波波一發火球。".encode() and heard.headers["content-type"] == "audio/mpeg"
    assert web.get(f"/api/v1/shared/party/{tok}/narration/audio/../../studio.db").status_code == 404
    assert web.get(f"/api/v1/shared/party/{tok}/narration/audio/{'0' * 20}.mp3").status_code == 404
    lan.post(f"{A}/sessions/{tok}/voice")
    assert wait("voice")["message"] == "語音好了，新唸了 0 句，共 2 句" and len(spoken) == 2
    edited = [{"t": lines[0]["t"], "text": lines[0]["text"]}, {"t": lines[1]["t"], "text": "小德倒下，又站了起來。"}]
    assert lan.put(f"{A}/sessions/{tok}/lines", json={"lines": edited}).json() == {"lines": 2}
    assert lan.put(f"{A}/sessions/{tok}/lines", json={"lines": [{"t": "2027-01-01T00:00:00Z", "text": "x"}]}).status_code == 422
    now = lan.get(f"{A}/sessions/{tok}").json()["narrations"][0]
    assert ["audio" in x for x in now["lines"]] == [True, False] and now["overview"] == "兩個人的礦坑。" and now["author"] == "後台"
    assert lan.get(A + "/sessions").json()["items"][0]["told"][0] | {"updated_at": 0} == \
        {"style": "story", "label": "旁白", "lines": 2, "author": "後台", "updated_at": 0, "spoken": 1}
    assert lan.post(A + "/test/voice", json={"text": "試聽"}).content == "ID3試聽".encode()

    # styles and rules: the owner's own words reach the brief
    got = lan.get(A + "/styles").json()
    assert [x["style"] for x in got["styles"]] == ["cast", "story", "hype"] and not got["rules_changed"]
    assert lan.put(A + "/styles/Bad Key", json={"label": "x", "prompt": "y"}).status_code == 422
    assert lan.put(A + "/styles/bedtime", json={"label": "睡前故事", "prompt": "輕聲細語。", "position": 9}).status_code == 200
    assert lan.put(A + "/styles/cast", json={"label": "播報", "prompt": "改過的播報提詞。", "enabled": False, "position": 1}).status_code == 200
    assert [x["label"] for x in web.get(f"/api/v1/shared/party/{tok}/narration").json()["available"]] == ["旁白", "熱血", "睡前故事"]
    text = lan.get(f"{A}/sessions/{tok}/brief", params={"style": "bedtime"}).text
    assert "## 風格：睡前故事\n輕聲細語。" in text and "## 怎麼寫" in text
    assert "改過的播報提詞。" in lan.get(f"{A}/sessions/{tok}/brief", params={"style": "cast"}).text
    lan.put(A + "/rules", json={"rules": "## 我的規則\n只寫三句。"})
    text = lan.get(f"{A}/sessions/{tok}/brief").text
    assert "## 我的規則\n只寫三句。" in text and "## 怎麼寫" not in text and lan.get(A + "/styles").json()["rules_changed"]
    lan.put(A + "/rules", json={"rules": ""})
    assert "## 怎麼寫" in lan.get(f"{A}/sessions/{tok}/brief").text
    assert lan.delete(A + "/styles/story").status_code == 409 and lan.delete(A + "/styles/bedtime").json() == {"removed": True}
    assert lan.delete(f"{A}/sessions/{tok}/lines").json() == {"removed": True} and lan.get(A + "/sessions").json()["items"][0]["told"] == []


def test_a_voice_that_takes_direction_is_told_how_each_style_is_spoken(tmp_path):
    import sqlite3
    import time
    from fastapi.testclient import TestClient
    from app.main import create_app
    from conftest import TOKEN
    spoken = []

    def tts(cfg, text):
        spoken.append((cfg["eleven_model"], cfg["eleven_voice"], cfg["eleven_stability"], text))
        return b"ID3" + text.encode()
    # a server from before styles said how they are spoken: the table gains what it lacks
    old = open_db(str(tmp_path / "v.db"))
    old.execute("CREATE TABLE narration_styles (style TEXT PRIMARY KEY, label TEXT NOT NULL, prompt TEXT NOT NULL, "
                "enabled INTEGER NOT NULL DEFAULT 1, position INTEGER NOT NULL DEFAULT 0, updated_at TEXT)")
    old.execute("INSERT INTO narration_styles (style, label, prompt) VALUES ('story', '我的旁白', '我的提詞')")
    old.commit()
    old.close()
    app = create_app(str(tmp_path / "v.db"), TOKEN, READ_TOKEN, narration_tts=tts)
    lan = TestClient(app, client=("192.168.1.5", 1))
    seed(lan)
    A = "/api/v1/admin/narration"
    ways = {x["style"]: x for x in lan.get(A + "/styles").json()["styles"]}
    assert (ways["story"]["label"], ways["story"]["delivery"], ways["story"]["stability"]) == ("我的旁白", "[Calm, measured documentary narration]", 0.6)
    assert ways["hype"]["stability"] == 0.3 and lan.get(A + "/styles").json()["defaults"]["cast"]["delivery"] == "[Relaxed but engaged sports commentary, conversational and expressive]"
    tok = lan.get(A + "/sessions").json()["items"][0]["token"]

    def voice(style="story"):
        lan.post(f"{A}/sessions/{tok}/voice", params={"style": style})
        for _ in range(200):
            job = lan.get(f"{A}/sessions/{tok}").json()["jobs"].get(f"voice|{style}")
            if job and job["state"] != "running":
                return job
            time.sleep(0.02)
    lines = [{"t": "2026-11-22T12:03:00Z", "text": "波波一發火球。", "say": "[excited] 波波……一發火球！"}, {"t": "2026-11-22T12:09:00Z", "text": "小德倒下。", "say": "小德倒下。"}]
    assert lan.put(f"{A}/sessions/{tok}/lines", json={"lines": lines}).json() == {"lines": 2}
    kept = lan.get(f"/api/v1/shared/party/{tok}/narration").json()["styles"][0]["lines"]
    assert kept[0]["say"] == "[excited] 波波……一發火球！" and "say" not in kept[1]          # the same as the line: not kept twice

    # settings: the newest model by default, how steady, and whether the writer marks delivery
    first = lan.get(A + "/settings").json()
    assert first["settings"]["eleven_model"] == "eleven_v4_turbo" and first["settings"]["eleven_stability"] == "0.5" and not first["tagged"]
    assert lan.put(A + "/settings", json={"eleven_stability": 1.5}).status_code == 422
    assert "## 語氣標記" not in lan.get(f"{A}/sessions/{tok}/brief").text
    saved = lan.put(A + "/settings", json={"tts_provider": "elevenlabs", "eleven_key": "sk_0123456789abcdef", "eleven_voice": "V1", "voice_tags": True})
    assert saved.json()["settings"]["voice_tags"] == "1" and lan.get(A + "/settings").json()["tagged"]
    assert "## 語氣標記" in lan.get(f"{A}/sessions/{tok}/brief").text and '"say": "[calm] …"' in lan.get(f"{A}/sessions/{tok}/brief").text

    # spoken with the style's direction and steadiness; the marked version where a line has one
    assert voice()["message"] == "語音好了，新唸了 2 句，共 2 句"
    assert spoken == [("eleven_v4_turbo", "V1", "0.6", "[Calm, measured documentary narration] [excited] 波波……一發火球！"),
                      ("eleven_v4_turbo", "V1", "0.6", "[Calm, measured documentary narration] 小德倒下。")]
    assert all("audio" in x for x in lan.get(f"{A}/sessions/{tok}").json()["narrations"][0]["lines"])
    # the way the style is spoken changes: its lines are to be spoken again
    lan.put(A + "/styles/story", json={"label": "旁白", "prompt": "p", "delivery": "[whispering]", "stability": None})
    assert not any("audio" in x for x in lan.get(f"{A}/sessions/{tok}").json()["narrations"][0]["lines"])
    assert voice()["message"] == "語音好了，新唸了 2 句，共 2 句" and spoken[-1] == ("eleven_v4_turbo", "V1", "0.5", "[whispering] 小德倒下。")
    # a model that takes no direction is given the plain line
    lan.put(A + "/settings", json={"eleven_model": "eleven_multilingual_v2"})
    voice()
    assert spoken[-1][3] == "小德倒下。" and spoken[-2][3] == "波波一發火球。"
    # a sentence to listen to: another voice, in a style's way
    lan.put(A + "/settings", json={"eleven_model": "eleven_v4_turbo"})
    assert lan.post(A + "/test/voice", json={"text": "試聽", "voice": "V9", "style": "hype"}).content == "ID3[Shouting with excitement, high energy] 試聽".encode()
    assert spoken[-1][:3] == ("eleven_v4_turbo", "V9", "0.3")


def test_asides_fill_the_silence_and_the_game_itself_is_background_to_every_session(tmp_path):
    import sqlite3
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app import narration
    from conftest import TOKEN
    # a server from before: its 播報 as it was then, never changed by the owner, becomes the one of now and comes first
    old = open_db(str(tmp_path / "a.db"))
    old.executescript(narration.SCHEMA)
    old.execute("INSERT INTO narration_styles (style, label, prompt, position) VALUES ('cast', '播報', ?, 1)", (narration.BEFORE["cast"][0][1],))
    old.execute("INSERT INTO narration_styles (style, label, prompt, position, updated_at) VALUES ('story', '旁白', '我改過的', 0, '2026-11-29T00:00:00Z')")
    old.commit()
    old.close()
    fetched = []

    def wiki(site, title):
        fetched.append(title)
        return {"title": title, "url": "https://warcraft.wiki.gg/wiki/x", "revision": 7, "revised_at": "2026-11-20T00:00:00Z",
                "text": "Forever is set in the first year of World of Warcraft. Level cap at 60, indefinitely."}
    app = create_app(str(tmp_path / "a.db"), TOKEN, READ_TOKEN, lore_fetch=wiki)
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("8.8.8.8", 1))
    seed(lan)
    A = "/api/v1/admin/narration"
    ways = lan.get(A + "/styles").json()["styles"]
    assert [x["style"] for x in ways] == ["cast", "story", "hype"] and "麥克風不會空著" in ways[0]["prompt"] and ways[1]["prompt"] == "我改過的"
    tok = lan.get(A + "/sessions").json()["items"][0]["token"]

    # an aside is kept as one, and has no `by`: the replay finds it a place
    lines = [{"t": "2026-11-22T12:03:00Z", "by": "2026-11-22T12:04:00Z", "text": "波波一發火球。"},
             {"t": "2026-11-22T12:05:00Z", "by": "2026-11-22T12:08:00Z", "text": "順帶一提，這個版本的等級上限是六十。", "aside": True},
             {"t": "2026-11-22T12:09:00Z", "text": "小德倒下。", "aside": False}]
    assert lan.put(f"{A}/sessions/{tok}/lines", params={"style": "cast"}, json={"lines": lines}).json() == {"lines": 3}
    kept = web.get(f"/api/v1/shared/party/{tok}/narration").json()["styles"][0]
    assert kept["style"] == "cast" and [(x.get("aside"), "by" in x) for x in kept["lines"]] == [(None, True), (True, False), (None, False)]

    # the back office keeps the background: only on the owner's network; a page fetched, a note written about the game itself
    assert web.get(A + "/lore").status_code == 404
    empty = lan.get(A + "/lore").json()
    assert (empty["notes"], empty["pages"], empty["game"]) == ([], [], "魔獸世界：永恆") and "獵人" in empty["classes"]
    page = lan.post(A + "/lore/fetch", json={"title": "World of Warcraft: Forever", "about": ["魔獸世界：永恆"]}).json()
    assert not page["cached"] and fetched == ["World of Warcraft: Forever"] and lan.get(f"{A}/lore/pages/{page['id']}").json()["text"].startswith("Forever is set")
    note = lan.put(A + "/lore/notes", json={"title": "等級上限", "text": "《永恆》的等級上限固定在六十級。", "about": ["魔獸世界：永恆"],
                                            "sources": [f"page:{page['id']}"]}).json()
    assert note["status"] == "draft" and note["written_by"] == "後台"
    brief = lan.get(f"{A}/sessions/{tok}/brief", params={"style": "cast"}).text
    assert "## 風格：播報" in brief and '"aside": true' in brief and "句閒聊句" in brief
    assert "〔魔獸世界：永恆〕等級上限：《永恆》的等級上限固定在六十級。（草稿，還沒確認）" in brief and "來源原文（Warcraft Wiki「World of Warcraft: Forever」" in brief
    assert lan.post(f"{A}/lore/notes/{note['id']}/confirm").json()["status"] == "confirmed"
    brief = lan.get(f"{A}/sessions/{tok}/brief", params={"style": "cast"}).text
    assert "等級上限：《永恆》的等級上限固定在六十級。\n" in brief and "來源原文（" not in brief          # confirmed: said as fact, the page no longer needed
    same = {"id": note["id"], "title": "等級上限", "text": "《永恆》的等級上限固定在六十級。", "about": ["魔獸世界：永恆"], "sources": [f"page:{page['id']}"]}
    ev = lan.put(A + "/lore/notes", json={**same, "kind": "event"}).json()
    assert (ev["status"], ev["kind"], ev["on"]) == ("confirmed", "event", None)              # only its kind changed: still as checked
    assert f"- [{note['id']}]〔魔獸世界：永恆｜活動〕等級上限" in lan.get(f"{A}/sessions/{tok}/brief", params={"style": "cast"}).text
    assert lan.put(A + "/lore/notes", json={**same, "on": "1999-01"}).json()["on"] == "1999-01"
    assert "〔魔獸世界：永恆｜活動〕等級上限" not in lan.get(f"{A}/sessions/{tok}/brief", params={"style": "cast"}).text   # long past: left out
    assert lan.put(A + "/lore/notes", json={**same, "on": "1999-01-01"}).json()["kind"] == "event"
    assert "等級上限" not in lan.get(f"{A}/sessions/{tok}/brief", params={"style": "cast"}).text.split("## 背景")[-1]   # long past: left out
    back = lan.put(A + "/lore/notes", json={**same, "kind": "basic", "on": ""}).json()
    assert (back["status"], back["kind"], back["on"]) == ("confirmed", "basic", None)
    assert [n["status"] for n in lan.get(A + "/lore").json()["notes"]] == ["confirmed"] and len(lan.get(A + "/lore").json()["pages"]) == 1
    assert lan.delete(f"{A}/lore/notes/{note['id']}").json() == {"removed": True} and lan.delete(f"{A}/lore/pages/{page['id']}").json() == {"removed": True}
    assert "## 背景" not in lan.get(f"{A}/sessions/{tok}/brief", params={"style": "cast"}).text or "等級上限" not in lan.get(f"{A}/sessions/{tok}/brief", params={"style": "cast"}).text


def test_a_session_is_written_in_steps_after_the_template_of_its_style(tmp_path):
    import json
    import sqlite3
    import time
    from fastapi.testclient import TestClient
    from app import narration
    from app.main import create_app
    from conftest import TOKEN
    asked, broken = [], {"plan": 1}

    def llm(cfg, system, user):
        if "英文名稱" in system:                     # background first: this model knows no page for the dungeon
            return json.dumps({"pages": [{"name": "死亡礦坑", "title": None}]})
        asked.append((system, user))
        if "事前功課" in system:                     # the session cut into stretches; what is not a time is left out
            return json.dumps({"overview": "三個人的礦坑。", "thread": "下礦坑", "highlights": [{"t": "2026-11-22T12:09:00Z", "what": "小德倒下"}],
                               "roles": {"小德": "頂在前面"}, "sections": [{"from": "2026-11-22T12:07:30Z", "title": "進礦坑", "kind": "clear", "what": "一路清怪"},
                                                                          {"from": "昨天", "title": "不算"}, {"from": "2026-11-22T12:01:00Z", "title": "集合", "what": "等人"}]})
        if "排大綱" in system:
            if broken["plan"]:                       # an answer that cannot be read is asked for once more
                broken["plan"] -= 1
                return "我想想……"
            return json.dumps({"sections": [
                {"n": 1, "events": [{"t": "2026-11-22T12:02:00Z", "what": "波波加入"}], "asides": [{"topic": "隊伍的搭配", "say": "德魯伊帶兩個輸出"}]},
                {"n": 2, "events": [{"t": "2026-11-22T12:09:00Z", "what": "小德倒下"}, {"t": "2026-11-22T11:00:00Z", "what": "太早的事"}],
                 "asides": [{"topic": "隊伍的搭配", "say": "講過了"}, {"topic": "經驗", "say": "三百點"}]}]})
        if "校稿" in system:
            return json.dumps({"fix": [{"n": 1, "text": "波波帶著火球加入隊伍，三個人到齊。", "why": "太短"}], "drop": [],
                               "add": [{"t": "2026-11-22T12:16:00Z", "aside": True, "text": "這一趟小德拿了三百點經驗，不多不少。"}], "notes": "可以"})
        if "→ 第 1 段" in user:
            return json.dumps({"lines": [{"t": "2026-11-22T12:02:00Z", "text": "波波加入。"},
                                         {"t": "2026-11-22T12:30:00Z", "aside": True, "text": "德魯伊帶著一個獵人一個法師，補血的只有他自己。"}]})
        return json.dumps({"lines": [{"t": "2026-11-22T12:09:00Z", "text": "小德在礦坑裡倒下，隊友還站著。"}, {"t": "不是時間", "text": "不算"}]})
    app = create_app(str(tmp_path / "steps.db"), TOKEN, READ_TOKEN, narration_llm=llm)
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    seed(lan)
    A = "/api/v1/admin/narration"
    tok = lan.get(A + "/sessions").json()["items"][0]["token"]
    lan.put(A + "/settings", json={"llm_key": "sk-secret-0123456789", "llm_model": "M"})

    def wait(style="cast"):
        for _ in range(300):
            job = lan.get(f"{A}/sessions/{tok}").json()["jobs"].get(f"write|{style}")
            if job and job["state"] != "running":
                return job
            time.sleep(0.02)
        raise AssertionError("the job never ended")

    assert lan.post(f"{A}/sessions/{tok}/generate", params={"style": "cast", "steps": 1, "from": "sing"}).status_code == 422
    lan.post(f"{A}/sessions/{tok}/generate", params={"style": "cast", "steps": 1, "from": "write"})
    assert wait()["state"] == "error" and "排話題" in wait()["message"] and not asked      # nothing to start from yet

    lan.post(f"{A}/sessions/{tok}/generate", params={"style": "cast", "steps": 1})
    done = wait()
    assert done["state"] == "done" and "寫好了，4 句（分 2 段，問了模型 7 次；檢查改了 1 句、刪 0 句、補 1 句" in done["message"], done
    one = lan.get(f"{A}/sessions/{tok}").json()
    tale, = one["narrations"]
    assert one["worked"] == ["cast"] and (tale["author"], tale["overview"], tale["template"]) == ("M・分步", "三個人的礦坑。", False)
    assert [(x["t"][11:16], x.get("aside"), x["text"]) for x in tale["lines"]] == [
        ("12:02", None, "波波帶著火球加入隊伍，三個人到齊。"), ("12:07", True, "德魯伊帶著一個獵人一個法師，補血的只有他自己。"),   # kept within its stretch
        ("12:09", None, "小德在礦坑裡倒下，隊友還站著。"), ("12:16", True, "這一趟小德拿了三百點經驗，不多不少。")]
    work = lan.get(f"{A}/sessions/{tok}/work", params={"style": "cast"}).json()
    assert [o["step"] for o in work["order"]] == ["understand", "plan", "write", "review"] and set(work["steps"]) == set(o["step"] for o in work["order"])
    secs = work["steps"]["understand"]["body"]["sections"]
    assert [(x["n"], x["from"][11:19], x["to"][11:19], x["title"]) for x in secs] == [(1, "12:00:00", "12:07:30", "集合"), (2, "12:07:30", "12:20:00", "進礦坑")]
    assert sum(x["asides"] for x in secs) == 7
    plan = work["steps"]["plan"]["body"]
    assert [[a["topic"] for a in p["asides"]] for p in plan] == [["隊伍的搭配"], ["經驗"]]                 # no topic twice
    assert [e["t"][11:16] for e in plan[1]["events"]] == ["12:07", "12:09"]                               # a moment outside its stretch is brought into it
    review = work["steps"]["review"]["body"]
    assert "第 1 句太短（5 個字）" in review["found"] and any("沒有話" in x for x in review["found"]) and review["notes"] == "可以"
    systems = [s for s, _ in asked]
    assert ["事前功課" in systems[0], "排大綱" in systems[1], "排大綱" in systems[2], "寫旁白稿" in systems[3], "校稿" in systems[5]] == [True] * 5
    second = asked[4][1]                             # the writer of a stretch: its plan, its part of the timeline, what was said before
    assert "→ 第 2 段" in second and "話題「經驗」：三百點" in second and "## 前一段最後講的" in second and "德魯伊帶著一個獵人" in second
    assert "小德 倒下" in second and "波波 加入隊伍" not in second.split("## 這一段的時間軸")[1].split("## 整場的數字")[0]
    assert "## 前面已經講過的話題\n隊伍的搭配" in second and "## 風格：播報" in second and "## 範本" not in second

    # only the check again: the lines as they were written, nothing else asked
    asked.clear()
    lan.post(f"{A}/sessions/{tok}/generate", params={"style": "cast", "steps": 1, "from": "review"})
    assert wait()["state"] == "done" and len(asked) == 1 and "校稿" in asked[0][0] and "1｜2026-11-22T12:02:00Z（20:02:00）｜事件｜波波加入。" in asked[0][1]
    # another style: the session need not be understood again unless asked to; its plan is its own
    asked.clear()
    lan.post(f"{A}/sessions/{tok}/generate", params={"style": "hype", "steps": 1, "from": "plan"})
    assert wait("hype")["state"] == "done" and not any("事前功課" in s for s, _ in asked)
    assert sorted(lan.get(f"{A}/sessions/{tok}").json()["worked"]) == ["cast", "hype"]

    # a template: this session's 播報 is what the others are written after; never shown with the session it is, nor outside the back office
    assert web.put(f"{A}/styles/cast/template", json={"token": tok}).status_code == 404
    assert lan.put(f"{A}/styles/story/template", json={"token": tok}).status_code == 409             # nothing written in that style
    made = lan.put(f"{A}/styles/cast/template", json={"token": tok}).json()["template"]
    assert (made["token"], made["lines"]) == (tok, 4)
    assert lan.get(f"{A}/sessions/{tok}").json()["narrations"][0]["template"]
    assert {x["style"]: (x["template"] or {}).get("token") for x in lan.get(A + "/styles").json()["styles"]} == {"cast": tok, "story": None, "hype": None}
    assert "## 範本" not in lan.get(f"{A}/sessions/{tok}/brief", params={"style": "cast"}).text
    conn = open_db(str(tmp_path / "steps.db"))
    conn.row_factory = sqlite3.Row
    shown = narration.example(conn, "cast", {"character_id": "someone", "group_id": "else"})
    assert "共 4 句，其中閒聊句 2 句" in shown and "- （事件）波波帶著火球加入隊伍，三個人到齊。" in shown and "- （閒聊）這一趟小德拿了三百點經驗" in shown
    assert narration.example(conn, "story") is None
    conn.close()
    assert "## 範本" not in web.get(f"/api/v1/shared/party/{tok}/narration/brief", params={"style": "cast"}).text
    assert lan.delete(f"{A}/styles/cast/template").json() == {"removed": True} and not lan.get(f"{A}/sessions/{tok}").json()["narrations"][0]["template"]


def test_the_replay_has_a_few_sounds_the_owner_has_made(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from conftest import TOKEN
    asked = []

    def sfx(cfg, text, seconds):
        asked.append((cfg["eleven_key"], text, seconds))
        if "broken" in text:
            raise RuntimeError("ElevenLabs 回了 401")
        return b"ID3" + f"{len(asked)}{text}".encode()
    app = create_app(str(tmp_path / "sfx.db"), TOKEN, READ_TOKEN, narration_sfx=sfx)
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    A = "/api/v1/admin/narration"
    assert web.get(A + "/sounds").status_code == 404 and web.post(A + "/sounds/level/generate", json={}).status_code == 404
    first = lan.get(A + "/sounds").json()
    assert [x["key"] for x in first["sounds"]] == ["level", "pull", "boss", "death", "revive", "quest", "enter", "loot"]
    assert not first["key_set"] and all(x["url"] is None and x["prompt"] == x["default_prompt"] for x in first["sounds"])
    assert web.get("/api/v1/replay/sounds").json() == {"sounds": {}}                            # nothing made: a silent replay
    assert lan.post(A + "/sounds/level/generate", json={}).status_code == 409                    # no key yet
    lan.put(A + "/settings", json={"eleven_key": "el-secret-0123456789"})
    assert lan.post(A + "/sounds/sneeze/generate", json={}).status_code == 404

    made = lan.post(A + "/sounds/level/generate", json={}).json()                                # the server's own description
    assert asked == [("el-secret-0123456789", made["default_prompt"], 2.0)] and made["url"].startswith("/api/v1/replay/sounds/level-")
    assert web.get("/api/v1/replay/sounds").json() == {"sounds": {"level": made["url"]}}         # anyone's replay gets it
    got = web.get(made["url"])
    assert got.content.startswith(b"ID3") and got.headers["content-type"] == "audio/mpeg" and "immutable" in got.headers["cache-control"]
    assert web.get("/api/v1/replay/sounds/..%2F..%2Fsfx.db").status_code == 404 and web.get("/api/v1/replay/sounds/level-000000000000.mp3").status_code == 404

    again = lan.post(A + "/sounds/level/generate", json={"prompt": "  a tiny   bell ", "seconds": 1.2}).json()     # the owner's own, kept
    assert asked[-1][1:] == ("a tiny bell", 1.2) and (again["prompt"], again["seconds"]) == ("a tiny bell", 1.2) and again["url"] != made["url"]
    assert web.get(made["url"]).status_code == 404 and web.get(again["url"]).status_code == 200  # the one before is gone
    assert lan.post(A + "/sounds/level/generate", json={}).json()["prompt"] == "a tiny bell" and asked[-1][1:] == ("a tiny bell", 1.2)
    assert lan.post(A + "/sounds/level/generate", json={"prompt": ""}).json()["prompt"] == again["default_prompt"]   # emptied: the server's own again
    failed = lan.post(A + "/sounds/pull/generate", json={"prompt": "broken"})
    assert failed.status_code == 502 and "401" in failed.json()["detail"] and "pull" not in web.get("/api/v1/replay/sounds").json()["sounds"]
    assert lan.post(A + "/sounds/level/generate", json={"seconds": 99}).status_code == 422

    assert lan.delete(A + "/sounds/level").json() == {"removed": True} and web.get("/api/v1/replay/sounds").json() == {"sounds": {}}
    assert lan.delete(A + "/sounds/level").json() == {"removed": False}
    page, replay = lan.get("/admin/narration").text, web.get("/assets/replay.js").text
    assert "回放的音效" in page and "ctx.sounds" in replay


def test_a_replay_has_the_music_the_owner_put_there_in_the_sessions_it_is_on_for(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from conftest import TOKEN
    app = create_app(str(tmp_path / "music.db"), TOKEN, READ_TOKEN)
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    seed(lan)
    A = "/api/v1/admin/narration"
    tok = lan.get(A + "/sessions").json()["items"][0]["token"]
    song = b"ID3" + b"\x00" * 64
    assert web.get(A + "/music").status_code == 404 and web.post(A + "/music", params={"name": "x"}, content=song).status_code == 404
    first = lan.get(A + "/music").json()
    assert (first["tracks"], first["all"], [m["id"] for m in first["moods"]]) == ([], False, ["calm", "town", "drive", "boss", "danger", "victory"])
    assert lan.post(A + "/music", params={"name": "x"}, content=b"RIFFnot an mp3").status_code == 400
    assert lan.post(A + "/music", params={"name": "x"}, content=b"ID3" + b"\x00" * (25 * 1024 * 1024)).status_code == 413
    road = lan.post(A + "/music", params={"name": " The  Slow Road ", "moods": "calm,nonsense"}, content=song).json()
    assert (road["name"], road["moods"], road["volume"], road["size"]) == ("The Slow Road", ["calm"], 0.3, 67)
    assert lan.get(road["url"]).content == song and web.get(road["url"]).status_code == 404       # the owner listens from the back office
    fight = lan.post(A + "/music", params={"name": "Winning Stride", "moods": "drive", "volume": 0.25}, content=b"\xff\xfb" + b"\x01" * 40).json()
    assert [t["name"] for t in lan.get(A + "/music").json()["tracks"]] == ["The Slow Road", "Winning Stride"]

    # only in the sessions it is switched on for, unless it is on for all
    assert web.get(f"/api/v1/shared/party/{tok}/music").json() == {"tracks": []} and not lan.get(f"{A}/sessions/{tok}").json()["music"]
    assert web.put(f"{A}/sessions/{tok}/music").status_code == 404
    assert lan.put(f"{A}/sessions/{tok}/music", params={"on": True}).json() == {"music": True} and lan.get(f"{A}/sessions/{tok}").json()["music"]
    got = web.get(f"/api/v1/shared/party/{tok}/music").json()["tracks"]
    assert [(t["name"], t["moods"], t["volume"]) for t in got] == [("The Slow Road", ["calm"], 0.3), ("Winning Stride", ["drive"], 0.25)]
    played = web.get(got[0]["url"])
    assert played.content == song and played.headers["content-type"] == "audio/mpeg" and "immutable" in played.headers["cache-control"]
    assert web.get(got[0]["url"].replace(tok, "wrongwrong12")).status_code == 404
    assert web.get(f"/api/v1/shared/party/{tok}/music/..%2F..%2Fmusic.db").status_code == 404
    assert web.get("/api/v1/shared/party/wrongwrong12/music").status_code == 404
    lan.put(f"{A}/sessions/{tok}/music", params={"on": False})
    assert web.get(f"/api/v1/shared/party/{tok}/music").json() == {"tracks": []}
    assert lan.put(A + "/music/scope", params={"all": True}).json() == {"all": True} and lan.get(f"{A}/sessions/{tok}").json()["music_all"]
    assert len(web.get(f"/api/v1/shared/party/{tok}/music").json()["tracks"]) == 2

    # a track changed and removed
    changed = lan.put(f"{A}/music/{fight['id']}", json={"name": "Stride", "moods": ["calm", "drive"], "volume": 0.4}).json()
    assert (changed["name"], changed["moods"], changed["volume"]) == ("Stride", ["calm", "drive"], 0.4)
    assert lan.put(f"{A}/music/999", json={"name": "x"}).status_code == 404 and lan.put(f"{A}/music/{fight['id']}", json={"name": "x", "volume": 2}).status_code == 422
    assert lan.delete(f"{A}/music/{road['id']}").json() == {"removed": True} and lan.delete(f"{A}/music/{road['id']}").json() == {"removed": False}
    assert [t["name"] for t in web.get(f"/api/v1/shared/party/{tok}/music").json()["tracks"]] == ["Stride"] and web.get(got[0]["url"]).status_code == 404
    assert "回放的背景音樂" in lan.get("/admin/narration").text and "ctx.music" in web.get("/assets/replay.js").text


def test_a_feign_death_is_not_kept_as_a_death():
    import sqlite3
    from app import combat
    conn = open_db(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(combat.SCHEMA)
    cols = ("source", "pos", "character_id", "ts", "way", "who", "pet", "kind", "spell", "overkill")

    def put(pos, ts, way, who, kind=None, spell=None, pet=0, overkill=None):
        conn.execute(f"INSERT INTO combat_hits ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                     ("l", pos, "c1", ts, way, who, pet, kind, spell, overkill))
    put(1, 10_000, "death", "獵人")                                   # shoots again later: Feign Death
    put(2, 11_000, "out", "獵人", "range", "自動射擊")
    put(3, 30_000, "in", "牧師", "swing", "近戰", overkill=40)       # killed outright
    put(4, 30_100, "death", "牧師")
    put(5, 31_000, "cast", "牧師", "0", "治療術")                    # (whatever follows, it was a death)
    put(6, 40_000, "death", "法師")                                   # raised, then casts: still a death
    put(7, 42_000, "cast", "牧師", "0", "復活術")
    put(8, 43_000, "cast", "法師", "0", "火球術")
    put(9, 50_000, "death", "術士")                                   # only its damage over time goes on
    put(10, 51_000, "out", "術士", "dot", "獻祭")
    put(11, 60_000, "death", "德魯伊")                                # and only heals over time on them
    put(12, 61_000, "heal", "德魯伊", "hot", "回春術")
    put(13, 70_000, "death", "獵人", pet=1)                           # a pet: left alone
    put(14, 71_000, "out", "獵人", "swing", "啃咬", pet=1)
    put(15, 100_000, "death", "獵人")                                 # a long one: back after 12 seconds
    put(16, 112_000, "cast", "獵人", "0", "猛禽一擊")
    put(17, 200_000, "death", "戰士")                                 # back only after 20 seconds
    put(18, 221_000, "out", "戰士", "swing", "近戰")
    put(19, 300_000, "death", "坦克")                                 # Thorns on them hits back as they fall: a death
    put(20, 300_000, "out", "坦克", "spell", "尖刺")
    put(21, 400_000, "feign", "坦克")                                 # kept as feigned by an earlier rule: a death again
    put(22, 400_000, "out", "坦克", "spell", "尖刺")
    assert combat.mark_feigned(conn) == 3
    ways = {r["pos"]: r["way"] for r in conn.execute("SELECT pos, way FROM combat_hits WHERE way IN ('death','feign')")}
    assert ways == {1: "feign", 4: "death", 6: "death", 9: "death", 11: "death", 13: "death", 15: "feign", 17: "death", 19: "death", 21: "death"}
    assert combat.mark_feigned(conn, "c1", 0, 500_000) == 0     # nothing more on a second pass


def test_a_wipe_is_told_with_how_it_came_about():
    from datetime import datetime, timezone
    from app import narration
    T0 = 1_800_000_000_000
    rows, at = [], lambda s: T0 + int(s * 1000)

    def row(s, way, who, guid, enemy, amount=50, overkill=None, spell=None):
        rows.append({"ts": at(s), "way": way, "who": who, "pet": 0, "guid": guid, "enemy": enemy, "amount": amount,
                     "overkill": overkill, "spell": spell})
    for k in range(40):                                               # the usual: one or two at a time
        row(k * 20, "out", "戰士", f"Creature-0-1-2-3-9-{k:010X}", "狼")
        row(k * 20 + 4, "in", "戰士", f"Creature-0-1-2-3-9-{k:010X}", "狼")
    row(999, "out", "戰士", "Creature-0-1-2-3-8-0000000001", "鱷魚")    # the warrior opens on one crocodile
    for k in range(6):                                                # then six at once
        g = f"Creature-0-1-2-3-8-{k:010X}"
        row(1000 + k, "in", "戰士", g, "鱷魚" if k else "鱷魚王")
        for s in range(1001 + k, 1040, 3):                            # the party's damage, mostly on the king
            row(s, "out", "獵人", g, "鱷魚" if k else "鱷魚王", 300 if k == 0 else 20)
        for s in range(1006, 1040, 2):
            row(s, "in", "牧師" if k % 2 else "戰士", g, "鱷魚" if k else "鱷魚王")
    row(1025, "out", "獵人", "Creature-0-1-2-3-8-0000000002", "鱷魚", 20, overkill=5)   # one crocodile falls
    row(1039, "out", "獵人", "Creature-0-1-2-3-8-0000000000", "鱷魚王", 300, overkill=10)
    row(1022, "cast", "獵人", None, None, 0, spell="冰凍陷阱")
    row(1020, "in", "牧師", "Creature-0-1-2-3-7-0000000001", "巡邏兵")   # and one more, at the healer
    for s in range(1000, 1060, 2):
        row(s, "heal", "牧師", None, None, 300 if s < 1030 else 20)
    fell = [(datetime.fromtimestamp(at(1030) / 1000, timezone.utc), "牧師"), (datetime.fromtimestamp(at(1045) / 1000, timezone.utc), "戰士")]
    fight = [(datetime.fromtimestamp(at(1000) / 1000, timezone.utc), datetime.fromtimestamp(at(1040) / 1000, timezone.utc), "鱷魚王")]
    (t, text), = narration.trouble(rows, fell, "牧師", "戰士", 8, fight)
    assert t == fell[0][0] and "進來 6 隻（鱷魚 5 隻、鱷魚王）" in text and "開打首領鱷魚王" in text and "平常同時 1 隻" in text
    assert "先動手的是戰士，打的是鱷魚" in text and "鱷魚 4 隻、鱷魚王沒人去打就自己衝上來" in text
    assert "傷害打在王身上，一起進來的 5 隻小怪倒了 1 隻，王倒下時還有 4 隻活著" in text
    assert "戰士拉住了鱷魚 2 隻，鱷魚 3 隻沒被拉住，主要去打牧師" in text and "控場：冰凍陷阱，第一次在開打後 23 秒" in text
    assert "又來 1 隻（巡邏兵），先打牧師" in text and "補最多的牧師" in text and "之後 15 秒的治療只剩" in text and "牧師、戰士" in text
    assert narration.trouble(rows, fell[:1], "牧師", "戰士", 8, fight) == []          # one fell: not a wipe


def test_being_pushed_back_without_a_wipe_is_told():
    from datetime import datetime, timezone
    from app import narration
    T0 = 1_800_000_000_000
    rows, at = [], lambda s: T0 + int(s * 1000)
    when = lambda s: datetime.fromtimestamp(at(s) / 1000, timezone.utc)                         # noqa: E731

    def row(s, way, who, guid, enemy, amount=50, overkill=None, x=None, y=0.0, hp=None):
        rows.append({"ts": at(s), "way": way, "who": who, "pet": 0, "guid": guid, "enemy": enemy, "amount": amount, "overkill": overkill,
                     "spell": None, "p_guid": "Player-1-1" if x is not None else None, "x": x, "y": y, "t_hp": hp, "t_maxhp": 1000 if hp else None})
    for k in range(40):                                               # the usual: one or two at a time, walking on
        row(k * 20, "out", "戰士", f"Creature-0-1-2-3-9-{k:010X}", "狼", x=k * 5.0)
        row(k * 20 + 4, "in", "戰士", f"Creature-0-1-2-3-9-{k:010X}", "狼", overkill=None)
        row(k * 20 + 6, "out", "戰士", f"Creature-0-1-2-3-9-{k:010X}", "狼", overkill=1)
    row(950, "cast", "戰士", None, None, x=300.0)                     # walked on from here
    for k in range(2):                                                # two still being fought
        row(1000, "out", "戰士", f"Creature-0-1-2-3-7-{k:010X}", "哨兵", x=500.0)
        for s in range(1004, 1050, 4):
            row(s, "in", "戰士", f"Creature-0-1-2-3-7-{k:010X}", "哨兵")
    for k in range(6):                                                # then six rush in
        g = f"Creature-0-1-2-3-8-{k:010X}"
        row(1010 + k, "in", "獵人", g, "鱷魚", hp=900 - k * 150)
        for s in range(1012, 1050, 2):
            row(s, "in", "獵人", g, "鱷魚")
            row(s + 1, "out", "戰士", g, "鱷魚", overkill=1 if k < 2 and s == 1048 else None)
    for s in range(1010, 1060, 5):                                    # falling back while fighting
        row(s, "cast", "戰士", None, None, x=500.0 - max(0, s - 1020) * 8)
    row(1049, "out", "戰士", "Creature-0-1-2-3-7-0000000000", "哨兵", overkill=1)
    exits = [(when(1070), when(1085))]
    (t, text), = narration.retreats(rows, [], exits, "戰士", 8)
    assert t == when(1010) and "進來 6 隻（鱷魚 6 隻）" in text and "前面的 2 隻（哨兵 2 隻）還沒打完" in text
    assert "這 6 隻都是自己衝上來先打人的" in text and "獵人的血最低剩 15%" in text
    assert "起往回撤" in text and "邊退邊打倒 3 隻" in text and "5 隻（鱷魚 4 隻、哨兵）到最後沒倒" in text
    assert "離開副本，15 秒後又進來" in text and "不要講成滅團或有人倒下" in text
    fell = [(when(1030), "獵人"), (when(1040), "戰士")]
    assert narration.retreats(rows, fell, exits, "戰士", 8) == []      # two fell: a wipe, told by trouble()
    assert narration.retreats(rows, [], [], "戰士", 8) != []           # fell back without leaving: still told
    still = [r for r in rows if r["way"] != "cast" or r["ts"] < at(1010)]
    assert narration.retreats(still, [], [], "戰士", 8) == []          # stood its ground: nothing to tell
    onward = [dict(r, x=500.0 + (r["ts"] - at(1020)) / 125) if r["way"] == "cast" and r["ts"] >= at(1010) else r for r in rows]
    assert narration.retreats(onward, [], [], "戰士", 8) == []         # pressing on, not back the way they came


def test_the_games_basic_notes_told_in_the_last_videos_are_not_told_again():
    import json
    import sqlite3
    from app import narration
    conn = open_db(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(narration.SCHEMA)
    notes = [{"id": "cap60xx", "title": "等級上限", "text": "等級上限固定在 60 級，不會再往上加。"},
             {"id": "dualspec", "title": "便利設計", "text": "雙天賦：40 級就能向職業訓練師買，50 金。材料包是從正式服搬來的。"},
             {"id": "camping", "title": "紮營和 Legacy", "text": "紮營是新系統，升起營火待一會，路過的冒險者可以替你上增益。"},
             {"id": "servers", "title": "伺服器", "text": "每種規則只有一個大伺服器，角色可以有名字和姓氏。"}]

    def video(group, when, *lines):
        conn.execute("INSERT INTO group_narrations VALUES ('c', ?, 'cast', ?, NULL, NULL, ?)",
                     (group, json.dumps([dict(t="2026-12-01T00:00:00Z", text=x[0], aside=True, **x[1]) for x in lines], ensure_ascii=False), when))
    video("g1", "2026-12-01", ("每種規則只有一個大伺服器，角色還能取姓氏。", {}))                         # the oldest: told long ago
    video("g2", "2026-12-02", ("這段路很長。", {"bg": "cap60xx"}))                                     # marked
    video("g3~1-2", "2026-12-03", ("《永恆》四十級就能買雙天賦，五十金。", {}))                          # not marked: read
    video("g4", "2026-12-04", ("大家走到營地。", {}))
    video("g9~5-6", "2026-12-05", ("營火升起來，路過的冒險者幫忙上增益。", {}))                          # this session's own: not counted
    assert narration.told_lately(conn, "g9", notes) == {"cap60xx": "等級上限", "dualspec": "便利設計"}
    assert narration.told_lately(conn, "g8", notes) == {"camping": "紮營和 Legacy", "dualspec": "便利設計"}
    assert narration.told_lately(conn, "g9", notes, last=4)["servers"] == "伺服器"


def test_the_background_a_session_lacks_is_found_on_the_wiki_and_written_as_drafts(tmp_path):
    import json
    import time
    from fastapi.testclient import TestClient
    from app.main import create_app
    from conftest import TOKEN
    asked, fetched, known = [], [], {"pages": [{"n": 1, "title": "The Deadmines"}, {"n": 9, "title": "Elwynn Forest"}]}

    def llm(cfg, system, user):
        asked.append((system, user))
        if "英文名稱" in system:
            return json.dumps(known)
        if "講別的" in user:
            return json.dumps({"match": False})
        return json.dumps({"match": True, "title": "死亡礦坑的來歷", "text": "死亡礦坑在西部荒野的月溪鎮底下，原本是出產黃金的礦坑，後來成了迪菲亞兄弟會的巢穴。"})

    def wiki(site, title):
        fetched.append(title)
        if title == "Nowhere":
            return None
        return {"title": title, "url": "https://warcraft.wiki.gg/wiki/x", "revision": 3, "revised_at": "2026-11-20T00:00:00Z",
                "text": "講別的" if title == "Westfall" else "The Deadmines are a mine beneath Moonbrook in Westfall, now the Defias Brotherhood's hideout."}
    app = create_app(str(tmp_path / "fill.db"), TOKEN, READ_TOKEN, narration_llm=llm, lore_fetch=wiki)
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    seed(lan)
    A = "/api/v1/admin/narration"
    tok = lan.get(A + "/sessions").json()["items"][0]["token"]
    lacks = lan.get(f"{A}/sessions/{tok}").json()["lacking"]
    assert lacks == ["死亡礦坑"] and web.post(f"{A}/sessions/{tok}/lore").status_code == 404
    assert lan.post(f"{A}/sessions/{tok}/lore").status_code == 409                               # no model set up
    lan.put(A + "/settings", json={"llm_key": "sk-secret-0123456789", "llm_model": "M"})

    def wait():
        for _ in range(300):
            job = lan.get(f"{A}/sessions/{tok}").json()["jobs"].get("lore|all")
            if job and job["state"] != "running":
                return job
            time.sleep(0.02)
        raise AssertionError("the job never ended")

    lan.post(f"{A}/sessions/{tok}/lore")
    done = wait()
    assert done["state"] == "done" and "寫了 1 則草稿（死亡礦坑）" in done["message"] and "找不到" not in done["message"], done
    assert fetched == ["The Deadmines"]                                                          # only what the session lacks, only a title it was sure of
    assert "1. 死亡礦坑（副本）" in asked[0][1] and "The Deadmines are a mine" in asked[1][1] and "替「死亡礦坑」（副本）" in asked[1][1]
    note, = lan.get(A + "/lore").json()["notes"]
    page, = lan.get(A + "/lore").json()["pages"]
    assert (note["status"], note["about"], note["sources"], note["written_by"]) == ("draft", ["死亡礦坑"], [f"page:{page['id']}"], "M（自動）")
    assert "迪菲亞兄弟會的巢穴。（草稿，還沒確認）" in lan.get(f"{A}/sessions/{tok}/brief").text and "還沒有背景資料的" not in lan.get(f"{A}/sessions/{tok}/brief").text
    assert lan.get(f"{A}/sessions/{tok}").json()["lacking"] == []                                # written, or looked for in vain: not again by itself

    asked.clear()
    lan.post(f"{A}/sessions/{tok}/lore")
    assert "都已經有背景了" in wait()["message"] and not asked
    # a page that is about something else gives no note; a name that led nowhere is not tried again unless asked to
    lan.delete(f"{A}/lore/notes/{note['id']}")
    lan.delete(f"{A}/lore/pages/{page['id']}")
    known["pages"] = [{"n": 1, "title": "Westfall"}]
    lan.post(f"{A}/sessions/{tok}/lore")
    assert "1 個找不到（死亡礦坑）" in wait()["message"] and fetched[-1] == "Westfall" and lan.get(A + "/lore").json() | {"game": 0, "classes": 0} == {"notes": [], "pages": [], "game": 0, "classes": 0}
    assert lan.get(f"{A}/sessions/{tok}").json()["lacking"] == []
    asked.clear()
    lan.post(f"{A}/sessions/{tok}/lore")
    assert "都已經有背景了" in wait()["message"] and not asked
    known["pages"] = [{"n": 1, "title": "The Deadmines"}]
    lan.post(f"{A}/sessions/{tok}/lore", params={"again": True})
    assert "寫了 1 則草稿（死亡礦坑）" in wait()["message"] and len(asked) == 2 and len(lan.get(A + "/lore").json()["notes"]) == 1


def test_members_looks_pets_boss_lines_and_rolls_reach_the_party_page(client):
    seed(client)
    snap = {"captured_at": (T0 + timedelta(minutes=1)).isoformat(), "device_id": "mac",
            "data": {"name": "小德", "level": 22, "class": "DRUID", "race": "NightElf", "sex": "female"}}
    client.put("/api/v1/characters/c1/snapshot", json=snap, headers=AUTH)
    pos = {"map_id": 1436, "x": 40.0, "y": 50.0, "zone_name": "西部荒野"}
    rows = [
        (0, "GROUP_MEMBER_JOINED", {"group_id": GID, "name": "艾莉", "class": "PRIEST", "level": 23,
                                    "race": "Tauren", "sex": "male", "update": True}),
        (3, "PET_SUMMONED", {**pos, "group_id": GID, "owner": "波波", "pet_name": "灰牙", "family": "狼"}),
        (3, "PET_SUMMONED", {**pos, "group_id": GID, "owner": "小德", "pet_name": "小黑", "family": "豹", "mine": True}),
        (8, "NPC_SPEECH", {**pos, "group_id": GID, "kind": "yell", "speaker": "范克里夫", "text": "你們會死在這裡！"}),
        (9, "LOOT_ROLL", {"group_id": GID, "item_id": 2169, "item_name": "蜘蛛之劍", "winner": "波波", "winner_roll": 98,
                          "rolls": [{"name": "波波", "choice": "need", "roll": 98, "won": True}]}),
        (9, "QUEST_PROGRESS", {**pos, "quest_id": 12, "quest_name": "人民軍", "objective": "4/15", "have": 4, "need": 15}),
    ]
    events = [{"event_id": f"c1:x{i:03d}", "character_id": "c1", "event_type": t,
               "timestamp": (T0 + timedelta(minutes=m, seconds=30)).isoformat(), "payload": p}
              for i, (m, t, p) in enumerate(rows)]
    assert client.post("/api/v1/events/batch", headers=AUTH,
                       json={"schema_version": 1, "device_id": "mac", "events": events}).json()["accepted"] == len(rows)
    tok = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"][0]["token"]
    d = client.get(f"/api/v1/shared/party/{tok}").json()
    members = {m["name"]: m for m in d["members"]}
    assert (members["艾莉"]["race"], members["艾莉"]["sex"]) == ("Tauren", "male")
    assert members["波波"]["pet"] == {"name": "灰牙", "family": "狼"}
    assert d["owner_looks"] == {"race": "NightElf", "sex": "female", "pet": {"name": "小黑", "family": "豹"}}
    shown = {e["type"]: e for e in d["timeline"]}
    assert shown["NPC_SPEECH"]["speaker"] == "范克里夫" and shown["NPC_SPEECH"]["kind"] == "yell"
    assert shown["LOOT_ROLL"]["winner"] == "波波" and shown["LOOT_ROLL"]["winner_roll"] == 98
    assert "QUEST_PROGRESS" not in shown and "PET_SUMMONED" not in shown


def test_new_records_are_said_in_words():
    from app import voice
    assert voice.describe("MONEY_CHANGED", {"delta": -40000, "reason": "repair"}) == "花費 4金（修裝）"
    assert voice.describe("NPC_SPEECH", {"kind": "yell", "speaker": "范克里夫", "text": "你們會死在這裡！"}) \
        == "范克里夫大喊：「你們會死在這裡！」"
    assert voice.describe("LOOT_ROLL", {"item_name": "蜘蛛之劍", "winner": "波波", "winner_roll": 98}) == "波波 以 98 點骰到 蜘蛛之劍"


def test_a_party_is_cut_into_dungeon_runs_and_the_fighting_outside(client):
    """Two runs of one dungeon (the second with a wipe and a walk back in), quests on the road before and
    after: the page opens on the dungeon runs taken together, and every part has its own numbers."""
    cid, gid = "c9", "inst:g9"
    at = lambda m: (T0 + timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")            # noqa: E731
    ms = lambda m: int((T0 + timedelta(minutes=m)).timestamp() * 1000)                    # noqa: E731
    pos = {"map_id": 1437, "x": 40.0, "y": 50.0, "zone_name": "濕地"}
    rows = [(0, "GROUP_JOINED", {**pos, "group_id": gid, "members": [{"name": "艾莉", "class": "PRIEST", "level": 30}]}),
            (1, "LOCATION_SAMPLE", pos)]
    rows += [(m, "MOB_KILLED", {**pos, "monster_name": "鱷魚"}) for m in (2, 8, 14, 20)]       # on the road
    # 艾莉 off on her own quest on the road, far across the map (her positions keep coming, and are far)
    rows += [(m, "PARTY_POSITIONS", {"group_id": gid, "map_id": 1437, "members": {"艾莉": {"x": 90.0, "y": 10.0 + m}}}) for m in range(3, 28, 3)]
    for enter, leave in ((30, 55), (56, 64), (66, 85)):
        rows += [(enter, "INSTANCE_ENTERED", {"instance_id": 2998, "name": "挖掘場"}),
                 (leave, "INSTANCE_LEFT", {"instance_id": 2998, "name": "挖掘場"})]
    rows += [(35, "ENCOUNTER_END", {"name": "鹽脊", "success": True}), (50, "ENCOUNTER_END", {"name": "聖物守護者", "success": True}),
             (60, "ENCOUNTER_END", {"name": "鹽脊", "success": True}), (80, "ENCOUNTER_END", {"name": "聖物守護者", "success": True}),
             (63, "PLAYER_DIED", {})]
    rows += [(m, "MOB_KILLED", {**pos, "monster_name": "沼澤怪"}) for m in (90, 96, 102, 108)]  # after it
    rows += [(110, "GROUP_LEFT", {"group_id": gid})]
    events = [{"event_id": f"{cid}:{i:04d}", "character_id": cid, "event_type": t, "timestamp": at(m), "payload": p}
              for i, (m, t, p) in enumerate(rows)]
    assert client.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "mac", "events": events}).json()["accepted"] == len(rows)
    # the combat log: the first run in one copy of the dungeon, the second (in again after the wipe) in another
    hit = lambda n, m, copy: [n, ms(m), "out", "小德", 0, "x", "盜礦者", 1, 1, "月火術", 1, "range", 100, None, -1, 0, 0, 0, 0, 0, 0, None,  # noqa: E731
                              None, None, None, None, None, f"Creature-0-6874-2998-{copy}-260810-0000{n:06d}"]
    hits = [hit(i, m, "5558") for i, m in enumerate((31, 40, 50))] + [hit(10 + i, m, "7561") for i, m in enumerate((57, 62, 67, 80))]
    assert client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": cid, "source": "l", "rows": hits}).status_code == 200
    tok = client.get(f"/api/v1/groups?character_id={cid}", headers=READ).json()["items"][0]["token"]
    d = client.get(f"/api/v1/shared/party/{tok}").json()
    assert d["part"] == "all" and d["duration"] == 110 * 60 and d["stats"]["kills"] == 8      # the link alone: the whole, as before
    parts = [(p["kind"], p["started_at"][11:16], p["ended_at"][11:16], p.get("run"), p.get("entries"), len(p.get("bosses", [])))
             for p in d["parts"]]
    assert parts == [("field", "12:02", "12:29", None, None, 0),        # the road up to the door
                     ("dungeons", "12:30", "13:25", None, None, 4),
                     ("dungeon", "12:30", "12:55", 1, 1, 2),
                     ("dungeon", "12:56", "13:25", 2, 2, 2),            # in again after the wipe: the same run
                     ("field", "13:25", "13:48", None, None, 0)]
    together = d["parts"][1]
    assert d["default_part"] == together["id"] and d["parts"][2]["within"] == together["id"]
    # the page's default: the dungeon runs; its numbers are theirs alone
    auto = client.get(f"/api/v1/shared/party/{tok}~auto").json()
    assert auto["part"] == together["id"] and auto["stats"]["kills"] == 0 and len(auto["encounters"]) == 0
    assert [h["name"] for h in auto["highlights"] if h["type"] == "ENCOUNTER_END"] == ["鹽脊", "聖物守護者"] * 2
    assert auto["whole"]["duration"] == 110 * 60 and auto["parts"] == d["parts"]
    road = client.get(f"/api/v1/shared/party/{tok}~{d['parts'][0]['id']}").json()
    assert road["stats"]["kills"] == 4 and [m["name"] for m in road["members"]] == ["艾莉"]
    second = d["parts"][3]["id"]
    assert sum(s["hits"] for s in client.get(f"/api/v1/shared/party/{tok}~{second}/skills").json()["skills"]) == 4
    assert client.get(f"/api/v1/shared/party/{tok}~all").json()["part"] == "all"
    assert client.get(f"/api/v1/shared/party/{tok}~nonsense").status_code == 404
    assert client.get(f"/api/v1/shared/party/{tok}~1-2").status_code == 404                     # outside the session
    assert client.get(f"/api/v1/shared/party/{tok}~auto/research").status_code == 200
    # who was near: 艾莉 away on the road, with the group in the dungeon (fighting there needs no positions)
    assert [p["away"] for p in d["parts"]] == [["艾莉"], [], [], [], []]
    assert road["members"][0]["away"] is True and "away" not in auto["members"][0]
    # several parts at once: the road and after the dungeon, without what lay between
    both = client.get(f"/api/v1/shared/party/{tok}~{d['parts'][4]['id']},{d['parts'][0]['id']}").json()
    assert both["part"] == f"{d['parts'][0]['id']},{d['parts'][4]['id']}" and both["windows"] == [[int(x) for x in p["id"].split("-")] for p in (d["parts"][0], d["parts"][4])]
    assert both["stats"]["kills"] == 8 and both["duration"] == d["parts"][0]["duration"] + d["parts"][4]["duration"]
    assert not [h for h in both["highlights"] if h["type"] in ("ENCOUNTER_END", "INSTANCE_ENTERED", "PLAYER_DIED")]
    assert not [e for e in both["timeline"] if e["type"] in ("INSTANCE_ENTERED", "ENCOUNTER_END")]
    assert client.get(f"/api/v1/shared/party/{tok}~{d['parts'][0]['id']},{d['parts'][4]['id']}/skills").json()["skills"] == []
    assert client.get(f"/api/v1/shared/party/{tok}~{d['parts'][2]['id']},{d['parts'][3]['id']}/skills").json()["skills"][0]["hits"] == 7
    assert client.get(f"/api/v1/shared/party/{tok}").json()["stats"]["kills"] == 8          # the same connection pool, whole again
    for part in ("research", "aggro", "auras", "heal-times", "hits.json"):                  # each asks for the session twice
        assert client.get(f"/api/v1/shared/party/{tok}~{d['parts'][0]['id']},{d['parts'][4]['id']}/{part}").status_code == 200, part
    # a part told on its own: written from that stretch alone, kept apart from the whole; a part without its
    # own lines plays the picture alone, and every answer says what of the session is told
    whole_n, run_n = f"/api/v1/shared/party/{tok}/narration", f"/api/v1/shared/party/{tok}~{second}/narration"
    assert client.put(whole_n, json={"lines": [{"t": at(5), "text": "路上打鱷魚。"}]}, headers=AUTH).json()["lines"] == 1
    assert client.get(run_n).json()["styles"] == []
    assert client.get(f"/api/v1/shared/party/{tok}~auto").json()["part"] == "all"     # opens on what is told, not a silent part
    assert client.put(run_n, json={"lines": [{"t": at(5), "text": "x"}]}, headers=AUTH).status_code == 422     # not in that part
    assert client.put(run_n, json={"lines": [{"t": at(60), "text": "第二趟打倒鹽脊。"}]}, headers=AUTH).json()["lines"] == 1
    got = client.get(run_n).json()
    assert got["styles"][0]["lines"][0]["text"] == "第二趟打倒鹽脊。"
    assert got["told"] == [{"part": None, "styles": ["旁白"]}, {"part": second, "styles": ["旁白"]}]
    assert client.get(whole_n).json()["styles"][0]["lines"][0]["text"] == "路上打鱷魚。"                       # the whole untouched
    assert client.get(f"/api/v1/shared/party/{tok}~{d['parts'][0]['id']}/narration").json()["styles"] == []
    brief = client.get(run_n + "/brief").text
    assert "（20:56:00） 到 2026-11-22T13:25:00Z（21:25:00），共 29 分鐘" in brief and "鱷魚" not in brief      # that stretch alone
    assert client.delete(run_n, headers=AUTH).json() == {"removed": True}
    client.delete(whole_n, headers=AUTH)
    assert client.get(f"/api/v1/shared/party/{tok}~auto").json()["part"] == d["default_part"]   # nothing told: the default
    assert client.get(run_n).json()["styles"] == [] and client.get(run_n).json()["told"] == []


def test_fights_split_on_pauses():
    import sqlite3
    from app import combat
    conn = open_db(":memory:")
    conn.row_factory = sqlite3.Row
    conn.executescript(combat.SCHEMA)
    rows = [(0, "狼", 10), (2000, "狼", 20), (9000, "狼", 5),        # one fight: no pause over eight seconds
            (30000, "熊", 40), (31000, "狼", 1),                       # another, after twenty-one seconds
            (60000, "鷹", 7)]                                          # a single swing: not a fight
    for i, (ts, foe, amount) in enumerate(rows):
        conn.execute("INSERT INTO combat_hits (source, pos, character_id, ts, way, who, pet, enemy, amount) VALUES ('s', ?, 'c', ?, 'out', '', 0, ?, ?)",
                     (i, ts, foe, amount))
    got = combat.fights(conn, "c", 0, 100000)
    assert [(f["start"], f["end"], f["damage"], f["hits"]) for f in got] == [(0, 9000, 35, 3), (30000, 31000, 41, 2)]
    assert [e["name"] for e in got[1]["enemies"]] == ["熊", "狼"]
    assert combat.fights(conn, "c", 0, 100000, limit=1)[0]["start"] == 30000


def test_a_stretch_alone_is_cut_where_it_moves_on_to_another_zone_and_old_links_still_open(client):
    seed(client)                                                # a group session from T0 to T0+20 min; this is ten hours on
    T = T0 + timedelta(hours=10)
    at = lambda minutes: int((T + timedelta(minutes=minutes)).timestamp() * 1000)      # noqa: E731
    hit = lambda pos, minutes: [pos, at(minutes), "out", "", 0, "x", "狼", 589, 1, "月火術", 1, "range", 10, None, -1, 0, 0, 0, 0, 0, 0, None,  # noqa: E731
                                None, None, None, None, None]
    rows = [hit(i, m) for i, m in enumerate(list(range(0, 41)) + [55, 56, 57], 1)]      # forty minutes, a pause, three more
    assert client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": "c1", "source": "l", "rows": rows}).status_code == 200
    zone = lambda m: "西部荒野" if m < 20 else "暮色森林"                                  # noqa: E731
    events = [{"event_id": f"c1:z{m}", "character_id": "c1", "event_type": "LOCATION_SAMPLE",
               "timestamp": (T + timedelta(minutes=m, seconds=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "payload": {"map_id": 1436, "x": 50, "y": 50, "zone_name": zone(m)}} for m in range(0, 58)]
    client.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "mac", "events": events})
    solo = client.get("/api/v1/characters/c1/solo", headers=READ).json()["items"]
    solo = [x for x in solo if x["started_at"] >= T.strftime("%Y-%m-%dT%H:%M:%SZ")]
    assert len(solo) == 1
    d = client.get(f"/api/v1/shared/party/{solo[0]['token']}").json()
    assert [(p["started_at"][11:16], p["ended_at"][11:16], p["name"].split("、")[0]) for p in d["parts"]] == [
        ("22:00", "22:19", "西部荒野"), ("22:20", "22:40", "暮色森林"), ("22:55", "22:57", "暮色森林")]
    # a link made when the stretch was named after a later start opens the stretch that holds it now
    gid = "solo-%d" % (at(55) // 1000)
    assert client.get("/api/v1/characters/c1/groups/" + gid, headers=READ).json()["group_id"] == solo[0]["group_id"]


def test_a_group_told_left_only_at_the_next_log_in_ended_when_that_computer_was_last_played(client):
    """One character on two computers: the addon on the first remembers its group, and says it left only
    when it next logs in there, days later. Meanwhile the character fought alone on the other one."""
    T = T0 + timedelta(days=30)
    iso = lambda **d: (T + timedelta(**d)).strftime("%Y-%m-%dT%H:%M:%SZ")          # noqa: E731
    ev = lambda n, kind, payload, **d: {"event_id": f"pc:{n}", "character_id": "c1", "event_type": kind,  # noqa: E731
                                        "timestamp": iso(**d), "payload": payload}
    gid = "pc:g1"
    first = [ev(1, "SESSION_START", {}, minutes=-1), ev(2, "GROUP_JOINED", {"group_id": gid, "members": [{"name": "波波"}]}),
             *[ev(10 + m, "PARTY_POSITIONS", {"group_id": gid, "map_id": 1436, "members": {"波波": {"x": 40, "y": 50}}}, minutes=m)
               for m in range(5, 35, 5)],
             ev(50, "SESSION_START", {}, days=3), ev(51, "GROUP_LEFT", {"group_id": gid}, days=3, seconds=1)]
    assert client.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "pc", "events": first}).status_code == 200
    hit = lambda pos, minutes: [pos, int((T + timedelta(days=1, minutes=minutes)).timestamp() * 1000), "out", "", 0, "x", "狼", 589,  # noqa: E731
                                1, "月火術", 1, "range", 10, None, -1, 0, 0, 0, 0, 0, 0, None, None, None, None, None, None]
    client.post("/api/v1/combat/hits", headers=AUTH, json={"character_id": "c1", "source": "other", "rows": [hit(1, 0), hit(2, 5)]})
    group = next(g for g in client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"] if g["group_id"] == gid)
    assert (group["started_at"], group["ended_at"], group["ongoing"]) == (iso(), iso(minutes=30), False)
    solo = client.get("/api/v1/characters/c1/solo", headers=READ).json()["items"]
    assert any(s["started_at"] == iso(days=1) for s in solo)                       # no longer taken for the group's


def test_what_npcs_say_and_quest_items_tell_what_was_being_done():
    from datetime import datetime, timezone
    from app import narration
    ev = lambda s, **k: {"timestamp": f"2026-12-07T16:{s}Z", **k}                               # noqa: E731
    tl = [ev("58:04", type="NPC_SPEECH", speaker="地鼠", kind="emote", text="地鼠從箱子裡慢慢地爬了出來。"),
          ev("58:24", type="NPC_SPEECH", speaker="地鼠", kind="emote", text="地鼠貼著地面聞來聞去……"),
          ev("58:41", type="NPC_SPEECH", speaker="地鼠", kind="emote", text="地鼠貼著地面聞來聞去……"),
          ev("58:50", type="NPC_SPEECH", speaker="野豬人", kind="emote", text="野豬人充滿恐懼地想要轉身逃跑！"),
          ev("58:57", type="ITEM_LOOTED", item_name="藍葉薯", count=1, sell_price=0),
          ev("59:31", type="ITEM_LOOTED", item_name="藍葉薯", count=1, sell_price=0),
          ev("59:40", type="ITEM_LOOTED", item_name="毛料", count=3, sell_price=33),
          ev("59:50", type="NPC_SPEECH", speaker="威利克斯", kind="say", text="終於！")]
    got = [text for _, text in narration.sayings(tl, "亞克", 8)]
    assert "地鼠：「地鼠從箱子裡慢慢地爬了出來。」、「地鼠貼著地面聞來聞去……」×2（到 00:58:41）" in got
    assert "亞克 撿到任務物品「藍葉薯」×2（到 00:59:31）" in got and "威利克斯說：「終於！」" in got
    assert not [x for x in got if "逃跑" in x or "毛料" in x]
    at = lambda m: datetime(2026, 12, 7, 16, m, tzinfo=timezone.utc)                           # noqa: E731
    ms = lambda m: int(at(m).timestamp() * 1000)                                                 # noqa: E731
    assert narration.lulls([ms(31), ms(33), ms(44), ms(46)], [(at(30), at(55))]) == [(at(33), at(44)), (at(46), at(55))]


def test_a_players_token_writes_its_own_lore_drafts_only(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from conftest import TOKEN
    asked = []

    def wiki(site, title):
        asked.append(title)
        return {"title": title, "url": None, "revision": 1, "revised_at": None, "text": "text of " + title}
    lan = TestClient(create_app(str(tmp_path / "lore2.db"), TOKEN, READ_TOKEN, lore_fetch=wiki), client=("192.168.1.50", 50000))
    ming = {"Authorization": "Bearer " + lan.post("/api/v1/admin/tokens", json={"label": "小明"}).json()["token"]}
    hua = {"Authorization": "Bearer " + lan.post("/api/v1/admin/tokens", json={"label": "小華"}).json()["token"]}
    # pages: a player keeps a new one, but only the server's own token asks the wiki again for a kept one
    assert lan.post("/api/v1/lore/pages/fetch", json={"title": "Deadmines"}, headers=ming).json()["cached"] is False
    assert lan.post("/api/v1/lore/pages/fetch", json={"title": "Deadmines", "refresh": True}, headers=hua).status_code == 403
    assert lan.post("/api/v1/lore/pages/fetch", json={"title": "Deadmines", "refresh": True}, headers=AUTH).json()["cached"] is False
    assert asked == ["Deadmines", "Deadmines"]
    # notes: written by a player, shown with its label, never its token
    note = {"title": "礦坑", "text": "第一版", "about": ["死亡礦坑"]}
    made = lan.put("/api/v1/lore/notes", json=note, headers=ming).json()
    assert made["written_by"] == "小明" and ming["Authorization"][7:] not in str(lan.get("/api/v1/lore/notes", headers=READ).json())
    assert lan.put("/api/v1/lore/notes", json={**note, "id": made["id"], "text": "第二版"}, headers=ming).json()["version"] == 2
    assert lan.put("/api/v1/lore/notes", json={**note, "id": made["id"], "text": "亂改"}, headers=hua).status_code == 403
    lan.post(f"/api/v1/lore/notes/{made['id']}/confirm", headers=AUTH)
    assert lan.put("/api/v1/lore/notes", json={**note, "id": made["id"], "text": "確認後再改"}, headers=ming).status_code == 403
    theirs = lan.put("/api/v1/lore/notes", json=note, headers=AUTH).json()                # the owner's note: no player changes it
    assert lan.put("/api/v1/lore/notes", json={**note, "id": theirs["id"]}, headers=ming).status_code == 403
    # the owner changes any; each change keeps what was there, and an earlier version can be put back
    assert lan.put("/api/v1/lore/notes", json={**note, "id": made["id"], "text": "站長改的"}, headers=AUTH).json()["status"] == "draft"
    assert lan.get(f"/api/v1/lore/notes/{made['id']}/history", headers=ming).status_code == 403
    h = lan.get(f"/api/v1/lore/notes/{made['id']}/history", headers=AUTH).json()
    assert [(v["version"], v["text"], v["status"]) for v in h["versions"]] == [(2, "第二版", "confirmed"), (1, "第一版", "draft")]
    back = lan.post(f"/api/v1/lore/notes/{made['id']}/revert", params={"version": 2}, headers=AUTH).json()
    assert (back["text"], back["status"], back["version"]) == ("第二版", "confirmed", 4)
    assert lan.post(f"/api/v1/lore/notes/{made['id']}/revert", params={"version": 9}, headers=AUTH).status_code == 404


def test_a_character_is_shown_at_the_level_it_was_then():
    import sqlite3
    from app.groups import level_at
    c = open_db(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE events (event_id INTEGER PRIMARY KEY, character_id TEXT, event_type TEXT, timestamp TEXT, payload_json TEXT)")
    for n, (t, kind, lv) in enumerate([("2026-12-01T10:00:00Z", "SESSION_START", 30), ("2026-12-01T12:00:00Z", "LEVEL_UP", 31),
                                       ("2026-12-05T10:00:00Z", "LEVEL_UP", 32), ("2026-12-09T10:00:00Z", "SESSION_START", 33)]):
        c.execute("INSERT INTO events (event_id, character_id, event_type, timestamp, payload_json) VALUES (?, 'c', ?, ?, ?)",
                  (n + 1, kind, t, f'{{"level": {lv}}}'))
    assert level_at(c, "c", "2026-12-01T11:00:00Z", 39) == 30          # logged in at 30, not yet up
    assert level_at(c, "c", "2026-12-03T00:00:00Z", 39) == 31          # after the first level-up
    assert level_at(c, "c", "2026-11-20T00:00:00Z", 39) == 30          # before anything: what the next login found
    assert level_at(c, "c", "2026-12-20T00:00:00Z", 39) == 33
    assert level_at(c, "x", "2026-12-20T00:00:00Z", 39) == 39          # nothing told: today's
    c.execute("DELETE FROM events WHERE event_type='SESSION_START'")
    assert level_at(c, "c", "2026-11-20T00:00:00Z", 39) == 30          # before a level-up to 31: one below


def test_kills_the_combat_log_saw_fill_in_what_the_records_lack(client):
    """A run whose kills never became records (the sync program makes them only once the addon has saved)
    still shows what was killed: the group's killing blows in the combat log, each creature once; a kill the
    recorder has (the same creature, or one of its kind within 5 seconds) is not counted twice."""
    seed(client)
    t = int((T0 + timedelta(minutes=3)).timestamp() * 1000)

    def blow(pos, who, enemy, npc, guid, overkill, at):
        r = [pos, at, "out", who, 0, "x", enemy, npc, 1, "近戰", 1, "swing", 50, None, overkill] + [None] * 12 + [guid]
        r[18:22] = [0, 0, 0, None]
        return r
    rows = [blow(1, "小德", "迪菲亞盜賊", 1, "Creature-0-1-1-1-1-A", 5, t + 1000),       # the recorder's own (3 minutes in)
            blow(2, "波波", "迪菲亞礦工", 2, "Creature-0-1-1-1-2-B", 12, t + 30_000),
            blow(3, "波波", "迪菲亞礦工", 2, "Creature-0-1-1-1-2-B", 3, t + 31_000),     # the same one hit again: once
            blow(4, "艾莉", "迪菲亞礦工", 2, "Creature-0-1-1-1-2-C", 7, t + 90_000),
            blow(5, "艾莉", "迪菲亞礦工", 2, "Creature-0-1-1-1-2-D", -1, t + 95_000)]    # not a killing blow
    assert client.post("/api/v1/combat/hits", headers=AUTH,
                       json={"character_id": "c1", "source": "log.txt", "rows": rows}).json()["accepted"] == 5
    item = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"][0]
    assert item["kills"] == 4                          # the 2 recorded, and 2 more from the log
    d = client.get(f"/api/v1/shared/party/{item['token']}").json()
    assert d["stats"]["kills"] == 4 and len(d["kill_times"]) == 4
    assert [(m["name"], m["count"]) for m in d["monsters"]] == [("迪菲亞盜賊", 2), ("迪菲亞礦工", 2)]
    assert {k["name"]: k["kills"] for k in d["kills_by"]} == {"波波": 2, "小德": 1, "艾莉": 1}
