from datetime import datetime, timedelta, timezone

from conftest import AUTH, READ_TOKEN, open_db

READ = {"Authorization": f"Bearer {READ_TOKEN}"}
JPEG = b"\xff\xd8\xff\xe0" + b"1" * 200
THUMB = b"\xff\xd8\xff\xe0" + b"2" * 50
T0 = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc)


def put(client, shot_id, cid="c1", minutes=5, headers=AUTH):
    r = client.put(f"/api/v1/screenshots/{shot_id}", content=JPEG, headers=headers, params={
        "character_id": cid, "taken_at": (T0 + timedelta(minutes=minutes)).isoformat(), "width": 1920, "height": 1080})
    if r.status_code == 200:
        assert client.put(f"/api/v1/screenshots/{shot_id}/thumb", content=THUMB, headers=headers).status_code == 200
    return r


def events(client, cid, rows):
    ev = [{"event_id": f"{cid}:s{i}", "character_id": cid, "event_type": t,
           "timestamp": (T0 + timedelta(minutes=m)).isoformat(), "payload": p} for i, (m, t, p) in enumerate(rows)]
    client.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "mac", "events": ev})


def test_upload_list_and_place_on_the_timeline(client):
    events(client, "c1", [
        (4, "LOCATION_SAMPLE", {"map_id": 1439, "x": 40.0, "y": 50.0, "zone_name": "黑海岸"}),
        (5.5, "MOB_KILLED", {"monster_name": "雷鱗巫師", "map_id": 1439, "x": 41.0, "y": 50.5, "zone_name": "黑海岸"}),
        (30, "LOCATION_SAMPLE", {"map_id": 1436, "x": 1.0, "y": 1.0, "zone_name": "西部荒野"}),
        (5, "CHAT_MESSAGE", {"message": "秘密"})])
    assert put(client, "WoWScrnShot_112226_200500").status_code == 200
    assert put(client, "later", minutes=120).status_code == 200
    r = client.get("/api/v1/screenshots?character_id=c1", headers=READ).json()
    assert r["total"] == 2 and [s["id"] for s in r["items"]] == ["later", "WoWScrnShot_112226_200500"]   # newest first
    shot = r["items"][1]
    assert shot["place"] == {"map_id": 1439, "zone": "黑海岸", "x": 41.0, "y": 50.5, "facing": None,
                             "source": "events", "seconds_off": 30, "spot": None}   # the nearest recorded position (no map picture here)
    assert shot["moment"] == "擊殺 雷鱗巫師" and (shot["width"], shot["height"]) == (1920, 1080)
    assert r["items"][0]["place"] is None and r["items"][0]["moment"] is None          # nothing recorded around it
    assert "秘密" not in str(r)
    assert client.get("/api/v1/screenshots/later/image", headers=READ).content == JPEG
    assert client.get("/api/v1/screenshots/later/thumb", headers=READ).content == THUMB
    older = client.get("/api/v1/screenshots", headers=READ,
                       params={"before": (T0 + timedelta(minutes=60)).isoformat()}).json()
    assert [s["id"] for s in older["items"]] == ["WoWScrnShot_112226_200500"]


def test_upload_rules_and_delete(client):
    assert put(client, "a", headers=READ).status_code == 403                 # read tokens cannot upload
    assert put(client, "bad id!").status_code == 400
    r = client.put("/api/v1/screenshots/x", content=b"not a jpeg", headers=AUTH,
                   params={"character_id": "c1", "taken_at": T0.isoformat()})
    assert r.status_code == 400
    r = client.put("/api/v1/screenshots/x", content=JPEG, headers=AUTH,
                   params={"character_id": "c1", "taken_at": "2026-11-22T12:00:00"})
    assert r.status_code == 400                                               # a time needs its timezone
    assert put(client, "a").status_code == 200
    assert client.get("/api/v1/screenshots/a/image").status_code == 401
    assert client.delete("/api/v1/screenshots/a", headers=READ).status_code == 403
    assert client.delete("/api/v1/screenshots/a", headers=AUTH).status_code == 200
    assert client.get("/api/v1/screenshots/a/image", headers=READ).status_code == 404
    assert client.delete("/api/v1/screenshots/a", headers=AUTH).status_code == 404


def test_character_share_token_sees_only_its_own_screenshots(client):
    for cid in ("c1", "c2"):
        client.put(f"/api/v1/characters/{cid}/snapshot", headers=AUTH,
                   json={"captured_at": T0.isoformat(), "device_id": "mac", "data": {"name": cid}})
    put(client, "mine", "c1")
    put(client, "theirs", "c2")
    tok = client.post("/api/v1/characters/c1/voice-token", headers=AUTH).json()["token"]
    S = {"Authorization": f"Bearer {tok}"}
    assert [s["id"] for s in client.get("/api/v1/screenshots", headers=S).json()["items"]] == ["mine"]
    asked = client.get("/api/v1/screenshots?character_id=c2", headers=S)       # refused, never answered with its own
    assert asked.status_code == 403 and asked.json()["detail"]["error"] == "character_not_authorized"
    assert client.get("/api/v1/screenshots/mine/thumb", headers=S).status_code == 200
    assert client.get("/api/v1/screenshots/theirs/thumb", headers=S).status_code == 404


def test_party_page_gets_the_screenshots_of_its_session_only(client):
    events(client, "c1", [
        (0, "GROUP_JOINED", {"group_id": "g1", "members": [{"name": "艾莉"}]}),
        (20, "GROUP_LEFT", {"group_id": "g1"})])
    put(client, "during", minutes=10)
    put(client, "after", minutes=40)
    tok = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"][0]["token"]
    d = client.get(f"/api/v1/shared/party/{tok}").json()
    assert [s["id"] for s in d["screenshots"]] == ["during"]
    assert client.get(f"/api/v1/shared/party/{tok}/shot/during").content == JPEG
    assert client.get(f"/api/v1/shared/party/{tok}/shot/during?thumb=1").content == THUMB
    assert client.get(f"/api/v1/shared/party/{tok}/shot/after").status_code == 404      # outside the session
    assert client.get("/api/v1/shared/party/wrongwrong12/shot/during").status_code == 404


def test_latest_screenshot_is_what_the_player_sees_now(make_client, tmp_path):
    import sqlite3
    client = make_client()
    assert client.get("/api/v1/characters/c1/screenshots/latest", headers=READ).status_code == 404
    now = datetime.now(timezone.utc)
    for sid, ago in (("older", 600), ("newest", 20)):
        r = client.put(f"/api/v1/screenshots/{sid}", content=JPEG, headers=AUTH, params={
            "character_id": "c1", "taken_at": (now - timedelta(seconds=ago)).isoformat(), "width": 1920, "height": 1080})
        assert r.status_code == 200
    got = client.get("/api/v1/characters/c1/screenshots/latest", headers=READ).json()
    assert got["id"] == "newest" and 15 <= got["age_seconds"] <= 60
    assert got["image"] == "/api/v1/screenshots/newest/image"
    assert client.get(got["image"], headers=READ).content == JPEG
    img = client.get("/api/v1/characters/c1/screenshots/latest/image", headers=READ)
    assert img.content == JPEG and img.headers["content-type"] == "image/jpeg" and img.headers["cache-control"] == "no-store"
    assert 15 <= int(img.headers["x-age-seconds"]) <= 60
    # an assistant can ask for a recent one only
    assert client.get("/api/v1/characters/c1/screenshots/latest?max_age=5", headers=READ).status_code == 404
    assert client.get("/api/v1/characters/c1/screenshots/latest/image?max_age=120", headers=READ).status_code == 200
    # another person's token never sees it, even asking by the character's id
    db = open_db(tmp_path / "server.db")
    with db:
        db.execute("INSERT INTO upload_tokens VALUES ('person2', 'p2', NULL, '2026-11-26T00:00:00Z', NULL, NULL)")
        db.execute("INSERT INTO token_characters VALUES ('c2', 'person2', '2026-11-26T00:00:00Z')")
    theirs = {"Authorization": "Bearer person2"}
    assert client.get("/api/v1/characters/c1/screenshots/latest", headers=theirs).status_code == 403
    assert client.get("/api/v1/characters/c1/screenshots/latest/image", headers=theirs).status_code == 403
    assert client.get("/api/v1/characters/c2/screenshots/latest", headers=theirs).status_code == 404     # theirs has none
    assert client.get("/api/v1/characters/c1/screenshots/latest").status_code == 401


def test_screenshot_upload_setting_is_one_per_token(make_client, tmp_path):
    import sqlite3
    from conftest import TOKEN
    client = make_client()
    assert client.get("/api/v1/sync-settings", headers=AUTH).json()["upload_screenshots"] is False     # off at first
    assert client.put("/api/v1/sync-settings", headers=AUTH, json={"upload_screenshots": True}).json()["upload_screenshots"] is True
    assert client.get("/api/v1/sync-settings", headers=AUTH).json()["upload_screenshots"] is True
    # a person's token has a choice of its own
    db = open_db(tmp_path / "server.db")
    with db:
        db.execute("INSERT INTO upload_tokens VALUES ('person1', 'p', NULL, '2026-11-26T00:00:00Z', NULL, NULL)")
    mine = {"Authorization": "Bearer person1"}
    assert client.get("/api/v1/sync-settings", headers=mine).json()["upload_screenshots"] is False
    client.put("/api/v1/sync-settings", headers=mine, json={"upload_screenshots": True})
    client.put("/api/v1/sync-settings", headers=AUTH, json={"upload_screenshots": False})
    assert client.get("/api/v1/sync-settings", headers=mine).json()["upload_screenshots"] is True
    assert client.get("/api/v1/sync-settings", headers=READ).status_code == 403                         # a read token uploads nothing


def test_the_server_keeps_the_newest_screenshots_only(make_client, tmp_path):
    import os
    import sqlite3
    client = make_client()
    db = open_db(tmp_path / "server.db")
    with db:
        db.execute("INSERT INTO upload_tokens VALUES ('person1', 'p', NULL, '2026-11-26T00:00:00Z', NULL, NULL)")
    mine = {"Authorization": "Bearer person1"}
    held = client.get("/api/v1/sync-settings", headers=mine).json()
    assert (held["keep_screenshots"], held["screenshots_stored"]) == (50, 0)          # 50 unless chosen otherwise
    # a partial change leaves the other choice alone
    assert client.put("/api/v1/sync-settings", headers=mine, json={"upload_screenshots": True}).json()["keep_screenshots"] == 50
    assert client.put("/api/v1/sync-settings", headers=mine, json={"keep_screenshots": 3}).json()["upload_screenshots"] is True
    assert client.put("/api/v1/sync-settings", headers=mine, json={"keep_screenshots": 0}).status_code == 422
    assert client.put("/api/v1/sync-settings", headers=mine, json={"keep_screenshots": 501}).status_code == 422
    for i in range(5):                                       # five taken, one minute apart, by this person
        assert put(client, f"mine{i}", cid="c-mine", minutes=i, headers=mine).status_code == 200
    put(client, "someone-else", cid="c-other", minutes=0)    # the owner's, for a character of nobody's
    listed = client.get("/api/v1/screenshots", headers=READ).json()["items"]
    assert sorted(s["id"] for s in listed) == ["mine2", "mine3", "mine4", "someone-else"]   # the newest three of theirs
    assert not os.path.exists(tmp_path / "shots" / "mine0.jpg") and not os.path.exists(tmp_path / "shots" / "mine0.t.jpg")
    assert client.get("/api/v1/sync-settings", headers=mine).json()["screenshots_stored"] == 3
    # keeping fewer deletes the oldest at once; the owner's own count is apart
    assert client.put("/api/v1/sync-settings", headers=mine, json={"keep_screenshots": 1}).json()["screenshots_stored"] == 1
    assert [s["id"] for s in client.get("/api/v1/screenshots?character_id=c-mine", headers=READ).json()["items"]] == ["mine4"]
    assert client.get("/api/v1/sync-settings", headers=AUTH).json()["screenshots_stored"] == 1


def test_a_starred_screenshot_is_kept_and_not_counted_in_the_newest_n(make_client, tmp_path):
    import sqlite3
    client = make_client()
    db = open_db(tmp_path / "server.db")
    with db:
        db.execute("INSERT INTO upload_tokens VALUES ('person1', 'p', NULL, '2026-11-26T00:00:00Z', NULL, NULL)")
        db.execute("INSERT INTO upload_tokens VALUES ('person2', 'q', NULL, '2026-11-26T00:00:00Z', NULL, NULL)")
    mine, theirs = {"Authorization": "Bearer person1"}, {"Authorization": "Bearer person2"}
    client.put("/api/v1/sync-settings", headers=mine, json={"keep_screenshots": 2})
    for i in range(2):
        assert put(client, f"mine{i}", cid="c-mine", minutes=i, headers=mine).status_code == 200
    star = lambda sid, on, h=mine: client.put(f"/api/v1/screenshots/{sid}/star", headers=h, json={"starred": on})
    # only the player: not another person, a read-only token or a friend's view
    assert star("mine0", True, theirs).status_code == 404
    assert star("mine0", True, READ).status_code == 403
    assert star("mine0", True, {**mine, "X-Friend": "f1"}).status_code == 403
    assert star("nothing", True).status_code == 404
    assert star("mine0", True).json() == {"id": "mine0", "starred": True, "deleted": False, "pruned": 0}
    for i in range(2, 5):                                    # three newer: the starred oldest stays, outside the two
        assert put(client, f"mine{i}", cid="c-mine", minutes=i, headers=mine).status_code == 200
    listed = {s["id"]: s["starred"] for s in client.get("/api/v1/screenshots?character_id=c-mine", headers=READ).json()["items"]}
    assert listed == {"mine0": True, "mine3": False, "mine4": False}
    # sent again (a retry), it keeps its star
    assert put(client, "mine0", cid="c-mine", minutes=0, headers=mine).status_code == 200
    assert client.get("/api/v1/screenshots?character_id=c-mine", headers=READ).json()["items"][-1]["starred"] is True
    # the star taken off: older than the newest two, so it goes at once
    assert star("mine0", False).json() == {"id": "mine0", "starred": False, "deleted": True, "pruned": 1}
    assert [s["id"] for s in client.get("/api/v1/screenshots?character_id=c-mine", headers=READ).json()["items"]] == ["mine4", "mine3"]
    assert star("mine4", True, AUTH).json()["starred"] is True                 # the server's own token may too


def test_the_place_a_picture_carries_wins_over_any_record(client):
    events(client, "c1", [(4, "LOCATION_SAMPLE", {"map_id": 1439, "x": 40.0, "y": 50.0, "zone_name": "黑海岸"})])
    r = client.put("/api/v1/screenshots/coded", content=JPEG, headers=AUTH, params={
        "character_id": "c1", "taken_at": (T0 + timedelta(minutes=5)).isoformat(),
        "map_id": 1439, "x": 41.234, "y": 50.5, "facing": 270})
    assert r.status_code == 200
    place = client.get("/api/v1/characters/c1/screenshots/latest", headers=READ).json()["place"]
    assert place == {"map_id": 1439, "zone": "黑海岸", "x": 41.234, "y": 50.5, "facing": 270,
                     "source": "screenshot", "seconds_off": 0}
    assert client.put("/api/v1/screenshots/bad", content=JPEG, headers=AUTH, params={
        "character_id": "c1", "taken_at": T0.isoformat(), "x": 140}).status_code == 422


def test_an_ai_screenshots_own_record_beats_a_nearer_one(client):
    events(client, "c1", [
        (5, "LOCATION_SAMPLE", {"map_id": 1439, "x": 40.0, "y": 50.0}),
        (5.05, "AI_SCREENSHOT", {"map_id": 1439, "x": 42.0, "y": 51.0, "facing": 90})])
    assert put(client, "f12").status_code == 200
    place = client.get("/api/v1/characters/c1/screenshots/latest", headers=READ).json()["place"]
    assert (place["x"], place["facing"], place["source"]) == (42.0, 90, "ai_screenshot")


def test_a_clean_screenshot_carries_its_notes_to_the_players_own_album(client):
    events(client, "c1", [
        (5, "LOCATION_SAMPLE", {"map_id": 1439, "x": 40.0, "y": 50.0}),
        (5.03, "CLEAN_SCREENSHOT", {"map_id": 1439, "x": 42.0, "y": 51.0, "facing": 90, "zone_name": "黑海岸",
                                    "graphics": {"graphicsQuality": "7", "screen_w": 2560, "screen_h": 1440},
                                    "character": {"name": "亞克", "level": 24, "health": 900, "health_max": 1000},
                                    "group": {}, "subzone": "", "game_time": "21:05", "local_ts": 1})])
    assert put(client, "clean").status_code == 200
    item = client.get("/api/v1/screenshots?character_id=c1", headers=AUTH).json()["items"][0]
    assert (item["place"]["x"], item["place"]["facing"], item["place"]["source"]) == (42.0, 90, "clean_screenshot")
    assert item["clean"] == {"graphics": {"graphicsQuality": "7", "screen_w": 2560, "screen_h": 1440},
                             "character": {"name": "亞克", "level": 24, "health": 900, "health_max": 1000},
                             "zone_name": "黑海岸", "game_time": "21:05"}       # empty ones and local_ts left out
    # a read-only token (and so a friend or a sharing link) sees what a shared picture's page shows of the notes:
    # the graphics, the place, the character's name and level; never health, guild, target or group
    other = client.get("/api/v1/screenshots?character_id=c1", headers=READ).json()["items"][0]
    assert other["clean"] == {"graphics": {"graphicsQuality": "7", "screen_w": 2560, "screen_h": 1440},
                              "zone_name": "黑海岸", "game_time": "21:05"}
    assert other["character"]["name"] == "亞克" and other["character"]["level"] == 24 and "health" not in other["character"]
    assert "shares" not in other
    assert "clean" not in client.get("/api/v1/characters/c1/screenshots/latest", headers=AUTH).json()


def test_a_picture_shared_has_its_own_page_and_shows_no_private_notes(make_client, tmp_path):
    import sqlite3
    client = make_client()
    db = open_db(tmp_path / "server.db")
    with db:
        db.execute("INSERT INTO upload_tokens VALUES ('person1', 'p', NULL, '2026-11-26T00:00:00Z', NULL, NULL)")
    mine = {"Authorization": "Bearer person1"}
    client.put("/api/v1/sync-settings", headers=mine, json={"keep_screenshots": 1})
    events(client, "c-mine", [(5.02, "CLEAN_SCREENSHOT", {
        "map_id": 1439, "x": 42.0, "y": 51.0, "facing": 90, "zone_name": "黑海岸", "game_time": "21:05",
        "graphics": {"graphicsQuality": "7"}, "target": {"name": "雷鱗巫師"}, "group": {"size": 2, "members": [{"name": "隊友"}]},
        "character": {"name": "亞克", "level": 24, "guild": "起承", "health": 900, "mounted": True}})])
    assert put(client, "pic", cid="c-mine", minutes=5, headers=mine).status_code == 200
    share = lambda on, h=mine: client.put("/api/v1/screenshots/pic/share", headers=h, json={"shared": on})
    assert share(True, READ).status_code == 403
    assert share(True, {**mine, "X-Friend": "f1"}).status_code == 403
    j = share(True).json()
    assert j["shared"] is True and j["url"].startswith("/s/")
    url = j["url"]
    assert share(True).json()["url"] == url                     # shared again: the same address
    own = client.get("/api/v1/screenshots?character_id=c-mine", headers=mine).json()["items"][0]
    assert own["share"] == url
    # anyone with the link, no token: the picture, the place, the graphics; not health, guild, target or group
    v = client.get("/api/v1/shared/shot/" + url[3:]).json()
    assert v["image"] == url + "/image" and v["place"]["zone"] == "黑海岸" and v["place"]["facing"] == 90
    assert v["frame"] == "none"
    assert v["clean"] == {"graphics": {"graphicsQuality": "7"}, "zone_name": "黑海岸", "game_time": "21:05"}
    assert v["character"] == {"name": "亞克", "level": 24, "mounted": True}
    assert client.get(url + "/image").content == JPEG
    page = client.get(url)
    assert page.status_code == 200 and 'og:image' in page.text and "亞克 · 黑海岸" in page.text
    # a newer one does not push a shared picture out of the newest 1
    assert put(client, "pic2", cid="c-mine", minutes=9, headers=mine).status_code == 200
    ids = {s["id"] for s in client.get("/api/v1/screenshots?character_id=c-mine", headers=mine).json()["items"]}
    assert ids == {"pic", "pic2"}
    assert own["shares"] == [{"url": url, "frame": "none", "created_at": own["shares"][0]["created_at"]}]
    # each frame (and style) its own fixed address: the same frame again gives it back, another frame a new one
    dark = client.put("/api/v1/screenshots/pic/share", headers=mine, json={"shared": True, "frame": "dark"}).json()
    assert dark["frame"] == "dark" and dark["url"] != url and len(dark["shares"]) == 2
    assert client.put("/api/v1/screenshots/pic/share", headers=mine, json={"shared": True, "frame": "dark"}).json()["url"] == dark["url"]
    assert client.get("/api/v1/shared/shot/" + url[3:]).json()["frame"] == "none"          # the first one is unchanged
    assert client.get("/api/v1/shared/shot/" + dark["url"][3:]).json()["frame"] == "dark"
    assert client.put("/api/v1/screenshots/pic/share", headers=mine, json={"shared": True, "frame": "gold"}).status_code == 422
    assert client.put("/api/v1/screenshots/pic/share", headers=mine, json={"shared": True, "frame": "news:x"}).status_code == 422
    for frame in ("polaroid", "poem", "film", "news", "wuxia", "hotblood", "drama", "chill", "grumpy", "brag", "postcard", "quest", "wanted", "manga", "magazine", "pixel", "movie", "weather", "passport", "gfx", "vhs", "camera", "gfx:2", "news:7", "brag:0", "wanted:1"):
        assert client.put("/api/v1/screenshots/pic/share", headers=mine, json={"shared": True, "frame": frame}).json()["frame"] == frame
    # the player's page of all they share: every share, in its frame, nothing private
    g = v["gallery"]
    assert g.startswith("/u/") and dark["gallery"] == g
    page = client.get("/api/v1/shared/gallery/" + g[3:]).json()
    assert len(page["items"]) == 28 and {i["frame"] for i in page["items"]} >= {"none", "dark", "news:7"}
    assert [c["name"] for c in page["characters"]] == ["亞克"]
    assert all(set(i) == {"url", "thumb", "frame", "taken_at", "zone", "subzone", "character", "width", "height"} for i in page["items"])
    assert client.get(page["items"][0]["thumb"]).status_code == 200
    assert "亞克 的截圖分享" in client.get(g).text
    assert client.get("/u/nosuchpage1").status_code == 404
    # stopping one frame leaves the others
    left = client.put("/api/v1/screenshots/pic/share", headers=mine, json={"shared": False, "frame": "dark"}).json()
    assert len(left["shares"]) == 27 and client.get("/api/v1/shared/shot/" + dark["url"][3:]).status_code == 404
    assert client.get("/api/v1/shared/shot/" + url[3:]).status_code == 200
    # stopped altogether: every address is gone, and the picture with it now that it is older than the newest 1
    assert share(False).json() == {"id": "pic", "shared": False, "url": None, "frame": None, "shares": [], "deleted": True,
                                   "pruned": 1, "gallery": None}
    assert client.get("/api/v1/shared/shot/" + url[3:]).status_code == 404
    assert client.get(url + "/image").status_code == 404
    assert client.get(url).status_code == 404
    assert client.get("/api/v1/shared/gallery/" + g[3:]).json()["items"] == []


def test_a_picture_shared_the_old_way_keeps_its_address_and_frame(make_client, tmp_path):
    import sqlite3
    client = make_client()
    events(client, "c1", [(5.02, "CLEAN_SCREENSHOT", {"map_id": 1439, "x": 42.0, "y": 51.0, "zone_name": "黑海岸"})])
    assert put(client, "old", minutes=5).status_code == 200
    db = open_db(tmp_path / "server.db")
    with db:
        db.execute("DELETE FROM shot_shares")
        db.execute("UPDATE screenshots SET share_token='oldtoken123', share_frame='news:4' WHERE id='old'")
    client2 = make_client()                    # started again: the old share moves to its own row
    assert client2.get("/api/v1/shared/shot/oldtoken123").json()["frame"] == "news:4"
    assert db.execute("SELECT share_token FROM screenshots WHERE id='old'").fetchone()[0] is None


def test_the_addons_auto_screenshot_choice_is_kept_and_the_newest_wins(client):
    """自動截圖 (BETA), chosen in the game or the sync program, kept per token for every computer: none at first;
    a choice made later replaces it, one made earlier (an old computer catching up) does not."""
    get = lambda: client.get("/api/v1/sync-settings", headers=AUTH).json()
    assert get()["auto_shot"] is None
    put = lambda **a: client.put("/api/v1/sync-settings", headers=AUTH, json={"auto_shot": a})
    assert put(on=True, level="often", clean="ui", at=2000).status_code == 200
    assert get()["auto_shot"] == {"on": True, "level": "often", "clean": "ui", "at": 2000}
    put(on=False, level="big", clean="clean", at=1500)                 # older: not taken
    assert get()["auto_shot"]["at"] == 2000 and get()["auto_shot"]["on"] is True
    put(on=False, level="some", clean="auto", at=2500)
    assert get()["auto_shot"] == {"on": False, "level": "some", "clean": "auto", "at": 2500}
    assert get()["upload_screenshots"] is False                          # the other choices untouched
    assert put(on=True, level="sometimes", clean="auto", at=3000).status_code == 422
