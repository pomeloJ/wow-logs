import io
import json
from datetime import datetime, timedelta, timezone

from conftest import AUTH, READ_TOKEN, TOKEN

READ = {"Authorization": f"Bearer {READ_TOKEN}"}
T0 = datetime(2026, 11, 30, 15, 0, tzinfo=timezone.utc)
POS = {"map_id": 1437, "x": 40.0, "y": 50.0, "zone_name": "濕地"}


def at(minutes):
    return T0 + timedelta(minutes=minutes)


def a_night():
    """A long stretch (a dungeon entered twice, two levels), 50 minutes of nothing, a short one, 50 more, an empty one."""
    rows = [(0, "MOB_KILLED", {**POS, "monster_name": "雜斑迅猛龍", "player_level": 29})]
    rows += [(m, "MOB_KILLED", {**POS, "monster_name": "雜斑迅猛龍"}) for m in range(5, 60, 5)]
    rows += [(20, "WEATHER_CHANGED", {"weather": "rain", "zone_name": "濕地"}), (30, "MONEY_CHANGED", {"total": 900, "delta": -100}),
             (40, "ITEM_LOOTED", {"item_name": "碎頭者", "sell_price": 6125}), (41, "ITEM_LOOTED", {"item_name": "亞麻布", "sell_price": 13}),
             (60, "GROUP_JOINED", {"group_id": "g", "members": [{"name": "戴恩", "class": "DRUID", "level": 32}]}),
             # flown over on the way: neither where the night was spent nor its weather
             (61, "FLIGHT_STARTED", POS), (62, "WEATHER_CHANGED", {"weather": "snow", "zone_name": "丹莫洛"}),
             *((63, "LOCATION_SAMPLE", {**POS, "zone_name": "丹莫洛"}) for _ in range(4)), (65, "FLIGHT_ENDED", POS),
             (115, "GROUP_MEMBER_JOINED", {"name": "我愛", "class": "DRUID", "level": 30}),
             (70, "INSTANCE_ENTERED", {"name": "暴風城監獄"}), (71, "INSTANCE_LEFT", {"name": "暴風城監獄"}),
             (72, "INSTANCE_ENTERED", {"name": "暴風城監獄"}),
             (80, "GROUP_ENCOUNTER", {"name": "卡姆·深怒", "success": True, "duration": 16, "damage": {"": 720, "戴恩": 1233}, "taken": {"": 425}}),
             (90, "INSTANCE_LEFT", {"name": "暴風城監獄"}), (91, "INSTANCE_ENTERED", {"name": "暴風城監獄"}),
             (100, "GROUP_ENCOUNTER", {"name": "哈姆霍克", "success": True, "duration": 10, "damage": {"": 678}}),
             (110, "INSTANCE_LEFT", {"name": "暴風城監獄"}), (111, "QUEST_COMPLETED", {**POS, "quest_name": "監獄暴動"}),
             (111, "LEVEL_UP", {"level": 30}), (112, "CHAT_MESSAGE", {"message": "秘密的話", "channel_type": "party"}),
             (120, "PLAYER_DIED", POS), (130, "LEVEL_UP", {"level": 31}), (140, "MONEY_CHANGED", {"total": 1500, "delta": 600}),
             # 50 minutes later: a short stretch with enough in it
             (190, "QUEST_COMPLETED", {**POS, "quest_name": "發現歷史"}), (200, "QUEST_COMPLETED", {**POS, "quest_name": "來自灰燼"}),
             (205, "INSTANCE_ENTERED", {"name": "死亡礦坑"}), (206, "GROUP_ENCOUNTER", {"name": "拉克佐", "success": True, "duration": 9, "damage": {"": 5}}),
             # chat an hour later is not play and continues nothing; then a stretch with nothing to tell
             (230, "CHAT_MESSAGE", {"message": "有人嗎", "channel_type": "general"}),
             (260, "LOCATION_SAMPLE", POS), (265, "MOB_KILLED", {**POS, "monster_name": "骷髏"})]
    return rows


def seed(client, rows, cid="c1"):
    client.put(f"/api/v1/characters/{cid}/snapshot", headers=AUTH, json={
        "captured_at": T0.isoformat(), "device_id": "pc", "data": {"name": "亞克", "level": 31, "class": "DRUID", "race": "NightElf"}})
    events = [{"event_id": f"{cid}:{i:04d}", "character_id": cid, "event_type": t, "timestamp": at(m).isoformat(), "payload": p}
              for i, (m, t, p) in enumerate(sorted(rows, key=lambda r: r[0]))]
    assert client.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "pc", "events": events}).json()["accepted"] == len(rows)


def test_play_is_cut_where_it_stops_and_a_long_stretch_gives_posts_of_its_own():
    from app import feed
    events = [(at(m), t, p) for m, t, p in sorted(a_night(), key=lambda r: r[0])]
    parts = feed.stretches(events)
    assert [(p[0][0], p[-1][0]) for p in parts] == [(at(0), at(140)), (at(190), at(230)), (at(260), at(265))]
    who = {"name": "亞克", "level": 31}
    long, short, empty = (feed.planned(p, who) for p in parts)
    assert [(p["kind"], p["title"]) for p in long] == [("diary", "濕地"), ("dungeon", "暴風城監獄"), ("level", "升到 31 級")]
    f = long[0]["facts"]
    assert (f["level_from"], f["level_to"], f["kills"], f["money"], f["weather"]) == (29, 31, 12, 500, "rain")
    # the dungeon has a post of its own: the diary is what was done outside it, the dungeon one line pointing there
    assert f["fights"] == [] and f["dungeons"] == [] and [x["name"] for x in f["loot"]] == ["碎頭者"] and f["minutes"] == 140
    assert f["zones"] == ["濕地"] and [m["name"] for m in f["party"]] == ["戴恩", "我愛"]
    # the dungeon's own post: who was there then, at the level it was done at; the door walked through twice is one
    # visit told once, the look inside with no boss is none
    d = long[1]["facts"]
    assert [m["name"] for m in d["party"]] == ["戴恩"] and len(d["fights"]) == 2 and (d["level_from"], d["level_to"]) == (29, 29)
    assert d["fights"][0]["damage"] == {"亞克": 720, "戴恩": 1233}
    assert {k: d["dungeons"][0][k] for k in ("name", "bosses", "times", "minutes")} == {"name": "暴風城監獄", "bosses": 2, "times": 2, "minutes": 38}
    # a short stretch is its diary only, whatever is in it; one with nothing to tell gives nothing
    assert [p["kind"] for p in short] == ["diary"] and empty == []
    # a little play is told only after a long silence (planned(..., quiet_ok)), and only when it lasted a while
    assert feed.planned(parts[2], who, True) == []                   # five minutes: never
    quiet = [(at(m), "LOCATION_SAMPLE", POS) for m in range(0, 31, 3)] + [(at(10), "MOB_KILLED", {**POS, "monster_name": "骷髏"})]
    quiet.sort(key=lambda e: e[0])
    assert feed.planned(quiet, who) == [] and [p["kind"] for p in feed.planned(quiet, who, True)] == ["diary"]
    assert "只是上線小玩一下" in feed.brief(feed.planned(quiet, who, True)[0], who) and "小玩一下" not in feed.brief(short[0], who)
    assert f["also"] == ["副本戰報（暴風城監獄）", "里程碑（升到 31 級）"]
    # the levels' own post is about the moments they came at, not the night again, nor the dungeon just before them
    up = long[2]["facts"]
    assert up["fights"] == [] and up["kills"] == 0 and up["minutes"] == 140
    assert [(x["level"], x["where"], x["by"]) for x in up["levels"]] == [(30, "濕地", "剛交了任務「監獄暴動」"), (31, "濕地", None)]
    assert f["story"] == ["進暴風城監獄", "升到 30 級", "在濕地陣亡", "升到 31 級"] and feed.awards(up, "亞克", "level") == [{"title": "連升 2 級", "who": "亞克"}]
    assert "事情的先後（不要講反）：進暴風城監獄 → 升到 30 級" in feed.brief(long[0], {"name": "亞克"}) and "升到 30 級：人在濕地，剛交了任務「監獄暴動」" in feed.brief(long[2], {"name": "亞克"})
    # a post says things the way a feed does: no clock, roughly how much, titles instead of figures
    me = {"name": "亞克", "race": "NightElf", "class": "DRUID"}
    told = feed.brief(long[0], me, "brag")
    assert "晚上，整段玩了兩個半小時" in told and "多了幾銀" in told and "自己打倒的怪（是我殺的，不是殺我的）：十幾隻" in told and "傷害排名" not in told
    assert "傷害排名（高到低）：亞克、戴恩；亞克排第 1" in feed.brief(long[1], me, "brag")
    assert "全艾澤拉斯最強的人在臭屁" in told and "另有一則貼文專門講：副本戰報（暴風城監獄）" in told
    assert not any(x in told for x in ("秘密", "23:", "720", "1233", "5 銀")) and "不要重講" in feed.brief(long[2], me)
    assert feed.awards(f, "亞克") == [{"title": "連升 2 級", "who": "亞克"}, {"title": "今晚的苦主", "who": "雜斑迅猛龍"}]
    whole = feed.facts(parts[0], who)                                 # the stretch as a whole: what the serial below reads
    assert feed.awards(whole, "亞克") == [{"title": "火力擔當", "who": "亞克"}, {"title": "人肉沙包", "who": "亞克"},
                                          {"title": "連升 2 級", "who": "亞克"}, {"title": "今晚的苦主", "who": "雜斑迅猛龍"}]
    # the serial: what runs on from the diaries before (the latest first) into this one
    last = {"dungeons": [{"name": "暴風城監獄"}], "fights": [{"name": "哈姆霍克", "won": False}], "deaths": [{"zone": "濕地"}],
            "party": [{"name": "戴恩"}], "main_zones": ["濕地"], "top_kills": [["雜斑迅猛龍", 9]]}
    assert feed.threads([last, last], whole) == ["第 3 次進暴風城監獄", "之前輸給哈姆霍克，這次打倒了", "連續 3 段都有陣亡", "上一段也在濕地躺過", "和戴恩連續 3 段同隊"]
    assert feed.threads([last], d, "dungeon") == ["第 2 次進暴風城監獄", "之前輸給哈姆霍克，這次打倒了"] and feed.threads([], whole) == []
    assert feed.threads([last], short[0]["facts"]) == ["上一段躺了 1 次，這次一次都沒死", "連續 2 段都泡在濕地"]
    serial = feed.brief({**long[0], "threads": ["連續 3 段都有陣亡"], "last_hook": "下次不躺", "note": "是我自己拉錯怪",
                         "recent": [{"title": "日記・濕地", "caption": "昨天的事"}]}, me)
    assert all(x in serial for x in ("## 連續劇", "- 連續 3 段都有陣亡", "上一則結尾留的話（這次的事正好碰到它講的）：「下次不躺」", "之前的貼文（日記・濕地）：昨天的事",
                                     "## 玩家自己補充（當事人說的真相，也是這則要寫的重點）\n是我自己拉錯怪"))
    assert "## 連續劇" not in told and "## 玩家自己補充" not in told
    assert [feed.about(n) for n in (7, 13, 25, 42, 60, 137, 192)] == ["7", "十幾", "二十幾", "四十幾", "六十", "一百多", "快兩百"]
    assert feed.rough(2294) == "二十幾銀" and feed.rough(1908) == "十幾銀"
    assert [feed.rough(n) for n in (23612, 7146, 30100)] == ["兩金多", "七十幾銀", "三金"] and feed.lasted(212) == "三個半小時"


def test_the_server_tells_what_ended_once_and_only_to_the_person(tmp_path):
    from fastapi.testclient import TestClient
    from PIL import Image
    from app.main import create_app
    asked, painted, fail = [], [], []

    def llm(cfg, system, user):
        asked.append(user)
        return json.dumps({"caption": "今晚刷了監獄。" if "玩家自己補充（" not in user else "其實是我拉錯怪。", "tags": ["#監獄", "熊坦"],
                           "image": "a bear in a prison", "hook": "下次不在濕地躺"})

    def painter(cfg, prompt):
        if fail:
            raise RuntimeError(fail.pop())
        painted.append((cfg["feed_image_model"], prompt))
        out = io.BytesIO()
        Image.new("RGB", (2000, 2000), "red").save(out, "PNG")
        return out.getvalue()
    app = create_app(str(tmp_path / "feed.db"), TOKEN, READ_TOKEN, narration_llm=llm, feed_painter=painter)
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    seed(lan, a_night())
    seed(lan, [(0, "LEVEL_UP", {"level": 5})], "c2")
    A, tick = "/api/v1/admin/feed", app.state.feed_tick
    assert web.get(A).status_code == 404 and lan.get(A).json()["image_model"] == "nano-banana-2"

    # nobody is told until the owner says who
    assert tick(now=at(400)) == {"noted": 0, "made": 0}
    lan.put("/api/v1/admin/narration/settings", json={"llm_key": "sk-secret-0123456789", "llm_model": "M"})
    assert lan.put(A, json={"characters": ["nobody"]}).status_code == 404
    assert [c["on"] for c in lan.put(A, json={"characters": ["c1"]}).json()["characters"] if c["id"] == "c1"] == [True]

    # while the last stretch may still go on it is not told; the first try fails and is tried again
    fail.append("沒額度")
    assert tick(now=at(215)) == {"noted": 3, "made": 2}
    assert [p["state"] for p in lan.get(A).json()["posts"]].count("failed") == 1
    assert tick(now=at(400)) == {"noted": 1, "made": 2}
    assert tick(now=at(400)) == {"noted": 0, "made": 0} and len(asked) == 5 and len(painted) == 4
    assert painted[0][0] == "nano-banana-2" and painted[0][1].startswith("Square 1:1 humorous cartoon") and painted[0][1].endswith("no severed heads or body parts. a bear in a prison The whole image must look like " + __import__("app.feed").feed.LOCKS["comic"] + ".")
    assert "邊講邊笑自己" in asked[0]

    posts = web.get("/api/v1/feed", headers=READ).json()["posts"]
    assert [(p["kind"], p["title"]) for p in posts] == [("diary", "濕地"), ("level", "升到 31 級"), ("dungeon", "暴風城監獄"), ("diary", "濕地")]   # by when the play began, newest first
    top = posts[0]
    assert top["caption"] == "今晚刷了監獄。" and top["tags"] == ["監獄", "熊坦"] and top["name"] == "亞克" and top["facts"]["fights"][0]["name"] == "拉克佐"
    got = web.get(top["image"], headers=READ)
    assert got.headers["content-type"] == "image/jpeg" and Image.open(io.BytesIO(got.content)).size == (1080, 1080)
    page = web.get("/api/v1/feed?limit=1", headers=READ).json()
    assert [c["id"] for c in page["characters"]] == ["c1"] and len(page["posts"]) == 1          # who has posts at all, past this page
    assert web.get(f"/api/v1/feed?limit=5&before={page['next']}", headers=READ).json()["posts"][0]["id"] == posts[1]["id"]

    # the serial: a later post is written knowing the ones before it and the line the last diary ended on
    assert "## 連續劇" not in asked[0] and "之前的貼文（日記・濕地）：今晚刷了監獄。" in asked[-1] and "正好碰到它講的）：「下次不在濕地躺」" in asked[-1] and "用過的結尾：下次不在濕地躺" in asked[-1]
    assert "第 2 次進" not in asked[1] and "正好碰到" not in asked[1]          # a dungeon's own post does not count its stretch's diary as a time before
    assert top["threads"] == ["上一段躺了 1 次，這次一次都沒死", "連續 2 段都泡在濕地"] and posts[3]["threads"] == []

    # 補一句: the owner says what really happened and the post is written and painted again with it; the
    # server's read-only token and an outsider may not; a rewrite that fails leaves the post as it was
    N = f"/api/v1/feed/posts/{top['id']}"
    assert web.put(N + "/note", headers=READ, json={"text": "x"}).status_code == 403 and web.put(N + "/note", json={"text": "x"}).status_code == 401
    assert web.put(N + "/note", headers=AUTH, json={"text": "x" * 301}).status_code == 422
    said = web.put(N + "/note", headers=AUTH, json={"text": "  是我自己\n拉錯怪 "}).json()
    assert said["rewriting"] is True and said["caption"] == "今晚刷了監獄。"
    now = web.get(N, headers=READ).json()
    assert (now["note"], now["caption"], now["rewriting"], now["rewrite_error"]) == ("是我自己 拉錯怪", "其實是我拉錯怪。", False, None)
    assert now["image"] != top["image"] and web.get(top["image"], headers=READ).status_code == 404 and "是我自己 拉錯怪" in asked[-1]
    fail.append("沒額度")
    web.put(N + "/note", headers=AUTH, json={"text": "再改"})
    now = web.get(N, headers=READ).json()
    assert now["caption"] == "其實是我拉錯怪。" and "沒額度" in now["rewrite_error"] and not now["rewriting"] and web.get(now["image"], headers=READ).status_code == 200
    web.put(N + "/note", headers=AUTH, json={"text": ""})
    assert web.get(N, headers=READ).json()["note"] is None and web.get(N, headers=READ).json()["caption"] == "今晚刷了監獄。"
    top = web.get(N, headers=READ).json()
    painted_before = len(painted)

    # read by the person only: no token, an unknown one and a sharing link are refused, pictures too
    assert web.get("/api/v1/feed").status_code == 401 and web.get(top["image"]).status_code == 401
    assert web.get("/api/v1/feed", headers={"Authorization": "Bearer nobody"}).status_code == 403
    assert web.get("/feed").status_code == 200 and "冒險動態" in web.get("/feed").text and 'id="feed"' in web.get("/").text
    # 加到主畫面: the page names a manifest open to all, which starts at /feed standalone with icons that are there
    assert "/feed.webmanifest" in web.get("/feed").text
    m = web.get("/feed.webmanifest")
    assert m.status_code == 200 and m.headers["content-type"].startswith("application/manifest+json")
    m = m.json()
    assert m["start_url"] == "/feed" and m["display"] == "standalone" and m["name"] == "冒險動態"
    assert all(web.get(i["src"]).status_code == 200 for i in m["icons"]) and {i["sizes"] for i in m["icons"]} == {"192x192", "512x512"}

    # the owner takes a post off or has it made again; a stretch told is not told twice
    assert web.delete(f"{A}/posts/{top['id']}").status_code == 404
    assert lan.delete(f"{A}/posts/{top['id']}").json() == {"state": "hidden"} and web.get(top["image"], headers=READ).status_code == 404
    assert lan.post(f"{A}/posts/{posts[1]['id']}/redo").json() == {"state": "pending"}
    assert lan.post(f"{A}/run?wait=true").json() == {"noted": 0, "made": 1} and len(painted) == painted_before + 1
    assert len(web.get("/api/v1/feed", headers=READ).json()["posts"]) == 3
    # the side columns: who the posts are of (level, how far to the next, where now) and the latest pictures
    side = web.get("/api/v1/feed/side?tz=480&days=14", headers=READ).json()
    assert [(c["id"], c["name"], c["level"], c["posts"]) for c in side["characters"]] == [("c1", "亞克", 31, 3)]
    assert len(side["days"]) == 14 and side["days"][-1]["date"] > side["days"][0]["date"] and set(side["week"]) >= {"minutes", "kills", "main"}
    assert [x["id"] for x in side["album"]] == [p["id"] for p in web.get("/api/v1/feed", headers=READ).json()["posts"]]
    assert web.get("/api/v1/feed/side?character_id=nobody", headers=READ).json()["album"] == []
    assert web.get("/api/v1/feed/side").status_code == 401
    assert web.get(posts[1]["image"], headers=READ).status_code == 404           # the old picture went with the new one
    assert top["awards"] == [] and posts[2]["awards"][0] == {"title": "火力擔當", "who": "亞克"}

    # the owner's page: the tone of the words and the look of the pictures are chosen there, and what was told
    # can be told anew that way (what the owner took off stays off)
    assert web.get("/admin/feed").status_code == 404 and "動態後台" in lan.get("/admin/feed").text
    assert lan.put(A, json={"tone": "shouting"}).status_code == 422 and lan.put(A, json={"look": "oil"}).status_code == 422
    now = lan.put(A, json={"image_model": "gpt-image-2", "tone": "brag", "look": "selfie"}).json()
    assert (now["image_model"], now["tone"], now["look"]) == ("gpt-image-2", "brag", "selfie") and len(now["tones"]) == len(__import__("app.feed").feed.TONES) and len(now["looks"]) == len(__import__("app.feed").feed.LOOKS)
    shown = [p for p in now["posts"] if p["state"] == "ready"][0]
    assert shown["caption"] == "今晚刷了監獄。" and lan.get(shown["image"]).status_code == 200 and web.get(shown["image"]).status_code == 404
    del asked[:], painted[:]
    assert lan.post(f"{A}/run?wait=true&again=true&days=60").json()["busy" if False else "made"] == 3
    assert "全艾澤拉斯最強的人在臭屁" in asked[0] and painted[0][0] == "gpt-image-2" and "wide-angle selfie" in painted[0][1]
    assert sorted(p["state"] for p in lan.get(A).json()["posts"]) == ["hidden", "ready", "ready", "ready"]
    lan.put(A, json={"image_style": "Square pixel art."})
    lan.post(f"{A}/posts/{lan.get(A).json()['posts'][0]['id']}/redo")
    lan.post(f"{A}/run?wait=true")
    assert painted[-1][1].startswith("Square pixel art. The picture fills the whole square")


def test_the_owner_makes_posts_by_hand_text_first_and_the_picture_when_asked(tmp_path):
    from fastapi.testclient import TestClient
    from PIL import Image
    from app import feed
    from app.main import create_app
    asked, painted, cut = [], [], [1]

    def llm(cfg, system, user):
        asked.append(user)
        if "其實是我拉錯怪" in user and cut:                  # once, an answer cut off halfway: asked again
            cut.pop()
            return '{"caption":"今天的濕地像在'
        return json.dumps({"caption": "手動寫的。" if "玩家自己補充（" not in user else "照補充寫的。", "tags": ["濕地"], "image": "a bear", "hook": "",
                           "complex": False, "angles": ["重點放在監獄", " ", "重點放在戴恩", "重點放在雨", "多的一個"]})          # simple, every one: a dungeon's is painted by the better all the same

    def painter(cfg, prompt):
        painted.append((cfg["feed_image_model"], prompt))
        out = io.BytesIO()
        Image.new("RGB", (64, 64), "red").save(out, "PNG")
        return out.getvalue()
    app = create_app(str(tmp_path / "feed.db"), TOKEN, READ_TOKEN, narration_llm=llm, feed_painter=painter)
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    # the stretches are of the last days: what is untold is looked for that far back from now
    now = datetime.now(timezone.utc).replace(microsecond=0)
    global T0
    keep, T0 = T0, now - timedelta(days=2)
    try:
        seed(lan, a_night())
    finally:
        T0 = keep
    lan.put("/api/v1/admin/narration/settings", json={"llm_key": "sk-secret-0123456789", "llm_model": "M"})
    lan.put("/api/v1/admin/feed", json={"characters": ["c1"]})
    S = "/api/v1/feed/studio"

    # only the owner sees the panel: not the read-only token, not a stranger
    assert web.get(S, headers=READ).status_code == 403 and web.get(S).status_code == 401
    got = web.get(S, headers=AUTH).json()
    assert [(c["id"], c["mode"], c["waiting"], c["drafts"]) for c in got["characters"]] == [("c1", "auto", 4, [])]
    assert (got["every_minutes"], got["gap_minutes"], got["batch"]) == (feed.EVERY // 60, feed.GAP // 60, 5)

    # by hand, the server's own looks leave the character be
    assert web.put(S + "/mode", headers=AUTH, json={"character_id": "c1", "mode": "manual"}).json()["characters"][0]["mode"] == "manual"
    assert web.put(S + "/mode", headers=AUTH, json={"character_id": "c2", "mode": "manual"}).status_code == 404
    assert app.state.feed_tick() == {"noted": 0, "made": 0} and not asked

    # 開始製作: the newest (up to five) are written, oldest first, with no picture, and are not up yet
    assert web.post(S + "/make", headers=AUTH, json={"character_id": "c1"}).json() == {"writing": 4}
    got = web.get(S, headers=AUTH).json()["characters"][0]
    assert got["waiting"] == 0 and [d["state"] for d in got["drafts"]] == ["draft"] * 4 and got["drafts"][0]["caption"] == "手動寫的。"
    assert got["drafts"][0]["angles"] == ["重點放在監獄", "重點放在戴恩", "重點放在雨"]          # three at most, blank ones left out
    assert len(asked) == 4 and not painted and web.get("/api/v1/feed", headers=AUTH).json()["posts"] == []
    one, two, three = (d["id"] for d in got["drafts"][:3])

    # a word from the owner rewrites the text only; the picture is painted when asked, and then it is up
    web.post(f"{S}/posts/{one}/write", headers=AUTH, json={"text": "其實是我拉錯怪"})
    assert web.get(S, headers=AUTH).json()["characters"][0]["drafts"][0]["caption"] == "照補充寫的。" and not painted and not cut
    assert web.post(f"{S}/posts/{one}/paint", headers=READ).status_code == 403
    # a scene the writer called simple is painted by the cheaper painter, a busy one by the better (the draft says which)
    d = web.get(S, headers=AUTH).json()["characters"][0]["drafts"]
    assert [(x["cheap"], x["painter"]) for x in d][0] == (True, "Nano-Banana-2-Lite") and "畫圖並發佈" in web.get("/feed").text
    assert all(x["painter"] == "nano-banana-2" for x in d if x["kind"] == "dungeon") and any(x["kind"] == "dungeon" for x in d)   # a dungeon: always the better
    assert web.post(f"{S}/posts/{one}/paint", headers=AUTH).json() == {"working": True} and painted == [("Nano-Banana-2-Lite", painted[0][1])]
    assert web.get("/api/v1/admin/feed").status_code == 404
    TestClient(app, client=("192.168.1.5", 1)).put("/api/v1/admin/feed", json={"image_model_lite": ""})
    assert web.get(S, headers=AUTH).json()["characters"][0]["drafts"][0]["painter"] == "nano-banana-2"
    assert web.post(f"{S}/posts/{two}/publish", headers=AUTH).json() == {"state": "ready"}
    assert web.delete(f"{S}/posts/{three}", headers=AUTH).json() == {"state": "dropped"}
    me = web.get(S, headers=AUTH).json()["characters"][0]
    assert [x["id"] for x in me["dropped"]] == [three] and three not in [x["id"] for x in me["drafts"]] and len(me["drafts"]) == 1
    # dropped by mistake: brought back as it was, then dropped again
    assert web.post(f"{S}/posts/{three}/restore", headers=READ).status_code == 403
    assert web.post(f"{S}/posts/{three}/restore", headers=AUTH).json() == {"state": "draft"}
    me = web.get(S, headers=AUTH).json()["characters"][0]
    assert me["dropped"] == [] and len(me["drafts"]) == 2
    assert web.post(f"{S}/posts/{three}/restore", headers=AUTH).status_code == 404     # not dropped now
    assert web.delete(f"{S}/posts/{three}", headers=AUTH).json() == {"state": "dropped"}
    assert "捨棄草稿" in web.get("/feed").text and "救回" in web.get("/feed").text
    up =web.get("/api/v1/feed", headers=AUTH).json()["posts"]
    assert {p["id"]: bool(p["image"]) for p in up} == {one: True, two: False} and up[0]["caption"] == "照補充寫的。"
    assert web.post(f"{S}/posts/{one}/paint", headers=AUTH).status_code == 404       # up already: not a draft
    assert len(web.get(S, headers=AUTH).json()["characters"][0]["drafts"]) == 1

    # left to the server, a character's stretches are written by its own look as drafts too: the picture waits for the owner
    keep, T0 = T0, now - timedelta(days=1)
    try:
        seed(lan, a_night(), "c3")
    finally:
        T0 = keep
    lan.put("/api/v1/admin/feed", json={"characters": ["c1", "c3"]})
    del asked[:]
    assert app.state.feed_tick(pictures=False) == {"noted": 4, "made": 4} and len(asked) == 4 and len(painted) == 1
    mine = {c["id"]: c for c in web.get(S, headers=AUTH).json()["characters"]}
    assert mine["c3"]["mode"] == "auto" and [d["state"] for d in mine["c3"]["drafts"]] == ["draft"] * 4 and len(mine["c1"]["drafts"]) == 1
    assert app.state.feed_tick(pictures=False) == {"noted": 0, "made": 0} and len(web.get("/api/v1/feed", headers=AUTH).json()["posts"]) == 2

    # a little play after long without a post is told; the same an hour or two after one is not
    keep, T0 = T0, now - timedelta(days=1)
    try:
        seed(lan, [(m, "LOCATION_SAMPLE", POS) for m in range(0, 31, 3)] + [(150 + m, "LOCATION_SAMPLE", POS) for m in range(0, 31, 3)], "c4")
    finally:
        T0 = keep
    lan.put("/api/v1/admin/feed", json={"characters": ["c1", "c3", "c4"]})
    assert app.state.feed_tick(pictures=False) == {"noted": 1, "made": 1}
    assert [d["title"] for c in web.get(S, headers=AUTH).json()["characters"] if c["id"] == "c4" for d in c["drafts"]] == ["濕地"]
    assert "只是上線小玩一下" in asked[-1]

    # by hand, a stretch still being played can be written once it is worth it ("I stop here"); what is played
    # after is a stretch of its own, told when it is worth a post too
    keep, T0 = T0, now - timedelta(minutes=70)
    try:
        seed(lan, [(m, "MOB_KILLED", {**POS, "monster_name": "森林狼"}) for m in range(0, 31, 2)], "c5")
        later_on = [{"event_id": f"c5b:{i}", "character_id": "c5", "event_type": "MOB_KILLED", "timestamp": at(m).isoformat(),
                     "payload": {**POS, "monster_name": "狗頭人"}} for i, m in enumerate(range(34, 61, 2))]
    finally:
        T0 = keep
    lan.put("/api/v1/admin/feed", json={"characters": ["c1", "c3", "c4", "c5"]})
    web.put(f"{S}/mode", headers=AUTH, json={"character_id": "c5", "mode": "manual"})
    c5 = lambda: next(c for c in web.get(S, headers=AUTH).json()["characters"] if c["id"] == "c5")
    assert c5()["waiting"] == 0 and c5()["playing"]["posts"] == ["日記"] and c5()["playing"]["minutes"] == 30   # 40 minutes ago: not ended
    assert web.post(f"{S}/make", headers=AUTH, json={"character_id": "c5"}).json() == {"writing": 0}      # what ended only: nothing
    assert web.post(f"{S}/make", headers=AUTH, json={"character_id": "c5", "playing": True}).json() == {"writing": 1}
    assert [(d["state"], d["title"]) for d in c5()["drafts"]] == [("draft", "濕地")] and c5()["playing"] is None
    assert web.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "pc", "events": later_on[:2]}).json()["accepted"] == 2
    assert app.state.feed_tick(pictures=False)["noted"] == 0 and c5()["drafts"][0]["ended_at"] == (now - timedelta(minutes=40)).strftime("%Y-%m-%dT%H:%M:%SZ")
    web.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "pc", "events": later_on[2:]})
    web.post(f"{S}/make", headers=AUTH, json={"character_id": "c5", "playing": True})
    assert [d["started_at"] for d in c5()["drafts"]] == [later_on[0]["timestamp"].replace("+00:00", "Z"), (now - timedelta(minutes=70)).strftime("%Y-%m-%dT%H:%M:%SZ")]


def test_a_death_says_what_it_came_from_and_the_writer_is_not_left_to_guess():
    from app import feed as F
    t = datetime(2026, 12, 4, 16, 2, 47, tzinfo=timezone.utc)
    s = lambda n: t + timedelta(seconds=n)
    died = (t, "PLAYER_DIED", {"zone_name": "梣谷"})
    fell = (s(-108), "GROUP_METER", {"hurt": {"環境｜摔落": 1570}})          # long before: not this death
    hit = (s(12), "GROUP_METER", {"hurt": {"碎木崗哨衛兵｜近戰": 1156, "部落獵人｜射擊": 40, "碎木崗哨衛兵｜猛擊": 90}})
    assert F.killed_by([fell, died, hit], t) == {"by": ["碎木崗哨衛兵", "部落獵人"]}
    assert F.killed_by([died, (s(10), "GROUP_METER", {"hurt": {"環境｜摔落": 2000}})], t) == {"how": "摔死"}
    assert F.killed_by([died, (s(1), "THREAT", {"mob_name": "野棘毒蜘蛛"})], t) == {"by": ["野棘毒蜘蛛"]}
    assert F.killed_by([fell, died], t) == {}
    f = F.facts([died, hit, (s(300), "MOB_KILLED", {"monster_name": "部落斥候", "zone_name": "梣谷"})], {"name": "亞克"})
    told = F.brief({"kind": "diary", "title": "梣谷", "facts": {**f, "level_to": 33, "level_from": 32}}, {"name": "亞克"})
    assert "在梣谷被碎木崗哨衛兵和部落獵人打死" in told and "不要拿下面打倒的怪來當兇手" in told and "是我殺的，不是殺我的" in told
    f["deaths"][0].pop("by")
    assert "在梣谷（不知道被什麼打死）" in F.brief({"kind": "diary", "title": "梣谷", "facts": {**f, "level_to": 33, "level_from": 32}}, {"name": "亞克"})


def test_a_quest_reward_is_told_as_one_and_quests_and_flights_are_told_plainly():
    from app import feed as F
    t = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)
    s = lambda n: t + timedelta(seconds=n)
    ash = {"zone_name": "梣谷"}
    part = [(s(0), "QUEST_COMPLETED", {**ash, "quest_name": "萊恩的淨化"}), (s(60), "QUEST_COMPLETED", {**ash, "quest_name": "萊恩的淨化"}),
            (s(61), "ITEM_LOOTED", {"item_name": "冰川石", "sell_price": 5871}), (s(61), "QUEST_COMPLETED", {**ash, "quest_name": "萊恩的淨化"}),
            (s(200), "ITEM_LOOTED", {"item_name": "鋒利的獠牙", "sell_price": 50, "quality": 2}),
            (s(300), "FLIGHT_STARTED", ash), (s(320), "LOCATION_SAMPLE", {"zone_name": "濕地"}), (s(600), "FLIGHT_ENDED", {"zone_name": "鐵爐堡"}),
            (s(640), "QUEST_COMPLETED", {"zone_name": "鐵爐堡", "quest_name": "史前稜石"}),
            (s(639), "ITEM_LOOTED", {"item_name": "探險者協會防塵套", "sell_price": 2205})]
    f = F.facts(sorted(part, key=lambda r: r[0]), {"name": "亞克"})
    assert {x["name"]: x.get("for") for x in f["loot"]} == {"冰川石": "萊恩的淨化", "探險者協會防塵套": "史前稜石", "鋒利的獠牙": None}
    assert f["flights"] == [{"from": "梣谷", "to": "鐵爐堡"}] and len(f["quests"]) == 4
    json.dumps(f)                                     # stored as it is
    told = F.brief({"kind": "diary", "title": "梣谷", "facts": {**f, "level_to": 33, "level_from": 33}}, {"name": "亞克"})
    assert "萊恩的淨化（一連串交了 3 次）、史前稜石" in told and "搭飛行點：梣谷 → 鐵爐堡" in told
    assert "冰川石（「萊恩的淨化」的獎勵）" in told and "不是打怪撿的" in told and "打怪或撿到的東西：鋒利的獠牙" in told


def test_the_quest_a_stretch_was_spent_on_is_its_main_thread():
    from app import feed as F
    t = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)
    s = lambda n: t + timedelta(seconds=n)
    ash = {"zone_name": "梣谷"}
    part = [(s(0), "QUEST_COMPLETED", {**ash, "quest_name": "守衛石爪山"}), (s(10), "QUEST_COMPLETED", {**ash, "quest_name": "萊恩的淨化"}),
            (s(20), "MOB_KILLED", {**ash, "monster_name": "血牙守衛"}),
            (s(21), "QUEST_PROGRESS", {**ash, "quest_name": "萊恩的淨化", "objective": "4/4 殺死血牙守衛", "have": 4, "need": 4}),
            (s(30), "MOB_KILLED", {**ash, "monster_name": "蘭恩·血牙"}), (s(31), "ITEM_LOOTED", {"item_name": "蘭恩·血牙的顱骨", "sell_price": 0}),
            (s(32), "QUEST_PROGRESS", {**ash, "quest_name": "萊恩的淨化", "objective": "1/1 蘭恩·血牙的顱骨", "have": 1, "need": 1}),
            (s(40), "ITEM_LOOTED", {"item_name": "冰川石", "sell_price": 5871}), (s(40), "QUEST_COMPLETED", {**ash, "quest_name": "萊恩的淨化"})]
    f = F.facts(part, {"name": "亞克"})
    assert f["main_quest"] == {"name": "萊恩的淨化", "times": 2, "rewards": ["冰川石"], "goals": [
        {"goal": "殺死血牙守衛", "have": 4, "need": 4}, {"goal": "蘭恩·血牙的顱骨", "have": 1, "need": 1, "from": "蘭恩·血牙"}]}
    told = F.brief({"kind": "diary", "title": "梣谷", "facts": {**f, "level_to": 33, "level_from": 33}}, {"name": "亞克"})
    assert "主線" in told and "蘭恩·血牙的顱骨（1/1），是打倒蘭恩·血牙拿到的" in told and "不要拿物品當結尾的笑點" in told
    # one quest handed in once, nothing pushed: no main thread made up
    assert "main_quest" not in F.facts([(s(0), "QUEST_COMPLETED", {**ash, "quest_name": "守衛石爪山"})], {"name": "亞克"})


def test_a_character_knows_the_players_other_characters_without_taking_their_story():
    from app import feed as F
    t = datetime(2026, 12, 5, 6, 0, tzinfo=timezone.utc)
    f = {**F.facts([(t, "MOB_KILLED", {"monster_name": "野狼", "zone_name": "泰達希爾"})], {"name": "起承"}), "level_to": 5, "level_from": 5}
    alt = F.brief({"kind": "diary", "title": "泰達希爾", "facts": f}, {"name": "起承", "kin": [{"name": "亞克", "class": "DRUID", "level": 33}]})
    assert "同一個玩家的其他角色：亞克（33 級德魯伊）。主角色是亞克，這隻是小號。" in alt and "不要寫成這隻的經歷" in alt
    main = F.brief({"kind": "diary", "title": "泰達希爾", "facts": {**f, "level_to": 33}}, {"name": "亞克", "kin": [{"name": "起承", "level": 5}]})
    assert "這隻是主角色。" in main
    assert "同一個玩家" not in F.brief({"kind": "diary", "title": "泰達希爾", "facts": f}, {"name": "起承"})


def test_where_the_money_went_and_what_was_learned_are_told():
    from app import feed
    DN = {"map_id": 1457, "x": 34.7, "y": 7.4, "zone_name": "達納蘇斯"}
    rows = [(0, "MOB_KILLED", {**POS, "monster_name": "骷髏", "player_level": 33}),
            (5, "MONEY_CHANGED", {**POS, "total": 100000, "delta": 5000, "reason": "quest"}),
            (10, "MONEY_CHANGED", {**POS, "total": 99700, "delta": -300, "reason": "flight"}),
            (20, "MONEY_CHANGED", {**DN, "total": 93400, "delta": -6300, "reason": "trainer"}),
            (20, "SPELL_LEARNED", {**DN, "name": "回春術", "rank": "等級 6"}),
            (21, "MONEY_CHANGED", {**DN, "total": 80800, "delta": -12600, "reason": "trainer"}),
            (21, "SPELL_LEARNED", {**DN, "name": "月火術", "rank": "等級 6"}),
            (30, "QUEST_COMPLETED", {**POS, "quest_name": "發現歷史"})]
    f = feed.facts([(at(m), t, p) for m, t, p in rows], {"name": "亞克"})
    assert f["spent"][0] == {"for": "找訓練師學技能", "copper": 18900, "times": 2, "where": "達納蘇斯"}
    assert f["spent"][1]["for"] == "飛行費" and f["learned"] == ["回春術（等級 6）", "月火術（等級 6）"]
    assert "在達納蘇斯找訓練師學技能" in f["story"]
    text = feed.brief({"kind": "diary", "facts": f, "title": "濕地"}, {"name": "亞克", "level": 33})
    assert "找訓練師學技能（在達納蘇斯）花了一金多" in text and "飛行費" not in text      # three silver is not worth a line
    assert "新學到的技能：回春術（等級 6）、月火術（等級 6）" in text


def test_each_character_is_told_and_painted_its_own_way(tmp_path):
    from fastapi.testclient import TestClient
    from PIL import Image
    from app import feed
    from app.main import create_app
    asked, painted = [], []

    def llm(cfg, system, user):
        asked.append(user)
        return json.dumps({"caption": "寫好了。", "tags": [], "image": "a bear", "hook": "", "complex": True, "angles": []})

    def painter(cfg, prompt):
        painted.append(prompt)
        out = io.BytesIO()
        Image.new("RGB", (64, 64), "red").save(out, "PNG")
        return out.getvalue()
    app = create_app(str(tmp_path / "feed.db"), TOKEN, READ_TOKEN, narration_llm=llm, feed_painter=painter)
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    global T0
    keep, T0 = T0, datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=2)
    try:
        seed(lan, a_night())
    finally:
        T0 = keep
    lan.put("/api/v1/admin/narration/settings", json={"llm_key": "sk-secret-0123456789", "llm_model": "M"})
    lan.put("/api/v1/admin/feed", json={"characters": ["c1"], "image_style": "the site's own words"})
    S = "/api/v1/feed/studio"
    got = web.get(S, headers=AUTH).json()
    assert (got["characters"][0]["tone"], got["characters"][0]["look"]) == ("", "") and got["site"] == {"tone": "幽默自嘲", "look": "後台自訂", "tone_id": "funny", "look_id": ""}
    assert {"news", "grumpy", "literary", "hotblood"} <= {t["id"] for t in got["tones"]} and {"pixel", "ink"} <= {x["id"] for x in got["looks"]}
    # the looks that go with each tone: every tone has some, each a look there is (and each look goes with something)
    assert set(feed.PAIRS) == set(feed.TONES) and all(v and set(v) <= set(feed.LOOKS) for v in feed.PAIRS.values())
    assert {x for v in feed.PAIRS.values() for x in v} == set(feed.LOOKS)
    assert next(t for t in got["tones"] if t["id"] == "crescent")["looks"][0] == "impression"
    # chosen for the character: its words and its picture are made that way (the look over the site's own words)
    c = web.put(S + "/style", headers=AUTH, json={"character_id": "c1", "tone": "news", "look": "pixel"}).json()["characters"][0]
    assert (c["tone"], c["look"]) == ("news", "pixel")
    assert web.put(S + "/style", headers=AUTH, json={"character_id": "c1", "tone": "nope"}).status_code == 422
    assert web.put(S + "/style", headers=READ, json={"character_id": "c1", "tone": "news"}).status_code == 403
    assert web.put(S + "/style", headers=AUTH, json={"character_id": "c9", "tone": "news"}).status_code == 404
    web.put(S + "/mode", headers=AUTH, json={"character_id": "c1", "mode": "manual"})
    web.post(S + "/make", headers=AUTH, json={"character_id": "c1"})
    assert asked and all(feed.TONES["news"][1] in a for a in asked)
    one = web.get(S, headers=AUTH).json()["characters"][0]["drafts"][0]["id"]
    web.post(f"{S}/posts/{one}/paint", headers=AUTH)
    assert painted[-1].startswith(feed.LOOKS["pixel"][1]) and "the site's own words" not in painted[-1]
    assert painted[-1].endswith(f"The whole image must look like {feed.LOCKS['pixel']}.")      # said again after the scene
    assert set(feed.LOCKS) == set(feed.LOOKS)
    # random: one of them, anew for each post; empty: the site's again
    web.put(S + "/style", headers=AUTH, json={"character_id": "c1", "tone": "random", "look": ""})
    del asked[:]
    left = [x["id"] for x in web.get(S, headers=AUTH).json()["characters"][0]["drafts"]]
    web.post(f"{S}/posts/{left[0]}/write", headers=AUTH, json={"text": ""})
    assert any(t[1] in asked[-1] for t in feed.TONES.values())
    web.post(f"{S}/posts/{left[1]}/paint", headers=AUTH)
    assert painted[-1].startswith("the site's own words")
    # a draft's own ways: written again in a tone chosen for it, painted in a look chosen for it (its character's otherwise)
    D = f"{S}/posts/{left[0]}"
    assert web.post(D + "/write", headers=AUTH, json={"text": "", "tone": "shouting"}).status_code == 422
    assert web.put(D + "/look", headers=AUTH, json={"look": "shouting"}).status_code == 422
    assert web.put(D + "/look", headers=READ, json={"look": "film"}).status_code == 403
    web.post(D + "/write", headers=AUTH, json={"text": "", "tone": "crescent"})
    assert feed.TONES["crescent"][1] in asked[-1]
    assert web.put(D + "/look", headers=AUTH, json={"look": "impression"}).json() == {"look": "impression"}
    web.post(D + "/write", headers=AUTH, json={"text": "", "tone": "crescent"})          # written again: the look chosen stays
    d0 = next(x for x in web.get(S, headers=AUTH).json()["characters"][0]["drafts"] if x["id"] == left[0])
    assert (d0["tone"], d0["look"]) == ("crescent", "impression")
    web.post(D + "/paint", headers=AUTH)
    assert painted[-1].startswith(feed.LOOKS["impression"][1])
    up = web.get(f"/api/v1/feed/posts/{left[0]}", headers=AUTH).json()
    assert (up["tone"], up["look"]) == ("crescent", "impression")
    # 換風格 on a post that is up: the words only (the picture kept), the picture only (the words kept), or both
    P = f"/api/v1/feed/posts/{one}"
    was = web.get(P, headers=AUTH).json()
    assert was["look"] == "pixel" and was["tone"] in feed.TONES          # what it was made in is kept with it (換風格 starts there)
    site = web.get(S, headers=AUTH).json()["site"]
    assert site["tone_id"] in feed.TONES and site["look_id"] == ""      # the site paints in its own words here
    assert web.post(P + "/restyle", headers=AUTH, json={}).status_code == 422
    assert web.post(P + "/restyle", headers=AUTH, json={"tone": "shouting"}).status_code == 422
    assert web.post(P + "/restyle", headers=READ, json={"tone": "grumpy"}).status_code == 403
    del asked[:], painted[:]
    web.post(P + "/restyle", headers=AUTH, json={"tone": "grumpy"})
    now = web.get(P, headers=AUTH).json()
    assert feed.TONES["grumpy"][1] in asked[-1] and not painted and now["image"] == was["image"] and not now["rewriting"]
    assert (now["tone"], now["look"]) == ("grumpy", "pixel")
    web.post(P + "/restyle", headers=AUTH, json={"look": "ink"})
    after = web.get(P, headers=AUTH).json()
    assert len(asked) == 1 and painted[-1].startswith(feed.LOOKS["ink"][1]) and after["image"] != was["image"] and after["caption"] == now["caption"]
    assert (after["tone"], after["look"]) == ("grumpy", "ink")
    web.post(P + "/restyle", headers=AUTH, json={"tone": "literary", "look": "storybook"})
    assert feed.TONES["literary"][1] in asked[-1] and painted[-1].startswith(feed.LOOKS["storybook"][1]) and len(painted) == 2
    last = web.get(P, headers=AUTH).json()
    assert last["image"] != after["image"] and (last["tone"], last["look"]) == ("literary", "storybook")
    # 補一句 on it: written and painted again in its own ways, not in what its character is set to now (that is for new posts)
    web.put(S + "/style", headers=AUTH, json={"character_id": "c1", "tone": "news", "look": "pixel"})
    web.put(P + "/note", headers=AUTH, json={"text": "其實是我拉錯怪"})
    assert feed.TONES["literary"][1] in asked[-1] and painted[-1].startswith(feed.LOOKS["storybook"][1])
    assert (web.get(P, headers=AUTH).json()["tone"], web.get(P, headers=AUTH).json()["look"]) == ("literary", "storybook")
    # a random look is one that goes with the words' tone (the picture alone painted again: the tone it was written in)
    for _ in range(6):
        web.post(P + "/restyle", headers=AUTH, json={"look": "random"})
        assert web.get(P, headers=AUTH).json()["look"] in feed.PAIRS["literary"]
    web.post(P + "/restyle", headers=AUTH, json={"tone": "wuxia", "look": "random"})
    assert web.get(P, headers=AUTH).json()["look"] == "ink" and painted[-1].startswith(feed.LOOKS["ink"][1])


def test_how_far_is_the_addons_count_when_it_sends_one_and_else_reckoned_from_sample_to_sample():
    from datetime import datetime, timedelta, timezone
    from app import feed as F
    F.MAP_SIZES[9001] = (4000.0, 3000.0)                       # yards across, down
    t0 = datetime(2026, 12, 1, 10, tzinfo=timezone.utc)
    at = lambda s: t0 + timedelta(seconds=s)
    s = lambda x, y, **k: {"map_id": 9001, "x": x, "y": y, **k}
    # addon 0.4.9: its own count, by how
    new = [(at(0), "LOCATION_SAMPLE", s(10, 10)), (at(10), "LOCATION_SAMPLE", s(11, 10, moved={"walk": 52.5, "swim": 3})),
           (at(20), "LOCATION_SAMPLE", s(12, 10, moved={"walk": 40, "taxi": 300, "nope": 9}))]
    assert F.travel(new) == {"walk": 92, "swim": 3, "taxi": 300}
    # addon 0.4.10: of walk, the part gone faster than running (a cat or travel form), kept beside it, not added to it
    fast = new + [(at(30), "LOCATION_SAMPLE", s(13, 10, moved={"walk": 100, "walk_fast": 70}))]
    assert F.travel(fast) == {"walk": 192, "swim": 3, "taxi": 300, "walk_fast": 70}
    parts_ = new + [(at(30), "LOCATION_SAMPLE", s(13, 10, moved={"walk": 100, "walk_fast": 70, "walk_travel": 40, "walk_dash": 30}))]
    assert F.travel(parts_)["walk_travel"] == 40 and F.travel(parts_)["walk_dash"] == 30 and F.travel(parts_)["walk"] == 192
    # older addons: a straight line from one sample to the next (1 % across = 40 yards), mounted by the sample before,
    # a flight (FLIGHT_STARTED .. ENDED) as taxi, a jump (a hearthstone: far in no time) left out
    old = [(at(0), "LOCATION_SAMPLE", s(10, 10)), (at(15), "LOCATION_SAMPLE", s(11, 10, mounted=True)),
           (at(30), "LOCATION_SAMPLE", s(13, 10)),
           (at(40), "FLIGHT_STARTED", {}), (at(50), "LOCATION_SAMPLE", s(20, 10)), (at(60), "LOCATION_SAMPLE", s(25, 10)),
           (at(70), "FLIGHT_ENDED", {}), (at(80), "LOCATION_SAMPLE", s(26, 10)), (at(81), "LOCATION_SAMPLE", s(60, 10))]
    assert F.travel(old) == {"walk": 40, "mount": 80, "taxi": 200}
    f = F.facts([(at(0), "MOB_KILLED", {"monster_name": "狼", "zone_name": "梣谷"})] + new, {"name": "x"})
    assert f["travel"]["walk"] == 92
    assert any(a["title"] == "飛毛腿" for a in F.awards({**f, "travel": {"walk": 23000}}, "x"))
    told = F.brief({"kind": "diary", "title": "梣谷", "facts": {**f, "travel": {"walk": 2000, "walk_fast": 900}}}, {"name": "x"})
    assert "步行 1.8 公里（其中 0.8 公里是變形或加速跑的）" in told and "自己一路走了約 1.8 公里" in told    # not added twice
    del F.MAP_SIZES[9001]
