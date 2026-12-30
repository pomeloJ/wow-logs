"""Friends: two Google accounts see each other's characters, each side choosing what it shows."""
from datetime import datetime, timedelta, timezone

from conftest import READ_TOKEN, TOKEN, open_db
from test_auth import GOOGLE, FakeGoogle, begin, full_record, good_claims, seen, upload


def site(tmp_path):
    """One server, and a way to open a browser signed in as a given Google account."""
    from fastapi.testclient import TestClient
    from app.main import create_app
    google = FakeGoogle()
    app = create_app(str(tmp_path / "f.db"), TOKEN, READ_TOKEN, google=dict(GOOGLE), google_exchange=google)
    lan = TestClient(app, client=("192.168.1.5", 1))

    def browser(sub, email, name):
        web = TestClient(app, follow_redirects=False, client=("192.168.1.5", 2))
        asked = begin(web)
        google.claims = good_claims(asked, sub=sub, email=email, name=name)
        assert web.get("/auth/google/callback", params={"state": asked["state"], "code": "c"}).status_code == 302
        return web
    return lan, browser


def person(lan, browser, sub, name, chars):
    """A player with their own token and characters, signed in and bound."""
    token = lan.post("/api/v1/admin/tokens", json={"label": name}).json()["token"]
    for c in chars:
        upload(lan, token, c)
    web = browser(sub, f"{sub}@gmail.com", name)
    assert web.post("/api/v1/me/link", json={"token": token}).status_code == 200
    return web, token


def befriend(a, b):
    code = a.post("/api/v1/me/friends/invite").json()["made"]
    assert b.get(f"/api/v1/me/friends/invite/{code}").json()["from"]["name"] == "小明"
    return b.post("/api/v1/me/friends/accept", json={"code": code})


def test_an_invite_makes_two_accounts_friends_who_see_each_others_characters(tmp_path):
    lan, browser = site(tmp_path)
    ming, ming_token = person(lan, browser, "s-ming", "小明", ["m1", "m2"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    full_record(lan, ming_token, "m1")
    stranger, _ = person(lan, browser, "s-zz", "路人", ["z1"])
    assert ming.get("/api/v1/me/friends").json()["friends"] == []
    r = befriend(ming, hua)
    assert r.status_code == 200
    f, = r.json()["friends"]
    assert f["name"] == "小明" and [c["id"] for c in f["shown"]["characters"]] == ["m1", "m2"]
    assert f["shown"]["sections"] == ["location", "activity", "items", "quests", "character", "groups", "feed"]   # not the bank, trades or screenshots
    # 小華 reads 小明's characters through the friend header, with the sign-in cookie only
    fid = f["id"]
    assert seen(hua, **{"X-Friend": fid}) == ["m1", "m2"]
    snap = hua.get("/api/v1/characters/m1/snapshot", headers={"X-Friend": fid}).json()
    assert snap["data"]["money"] == 12345
    assert hua.get("/api/v1/screenshots?character_id=m1", headers={"X-Friend": fid}).status_code == 403
    assert hua.get("/api/v1/characters/h1/snapshot", headers={"X-Friend": fid}).status_code in (403, 404)    # never someone else's
    assert all(e["event_type"] != "CHAT_MESSAGE" for e in hua.get("/api/v1/events?character_id=m1", headers={"X-Friend": fid}).json()["items"])
    # and the other way round
    back, = ming.get("/api/v1/me/friends").json()["friends"]
    assert seen(ming, **{"X-Friend": back["id"]}) == ["h1"]
    # not friends: nothing, whatever id is tried
    assert seen(stranger, **{"X-Friend": fid}) == 403
    assert seen(lan, **{"X-Friend": fid}) == 403                    # no sign-in at all
    # the link is used up
    assert stranger.post("/api/v1/me/friends/accept", json={"code": "nope-nope"}).status_code == 404


def test_a_friend_shown_screenshots_reads_the_album_but_cannot_keep_or_share(tmp_path):
    lan, browser = site(tmp_path)
    ming, ming_token = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    befriend(ming, hua)
    jpeg = b"\xff\xd8\xff\xe0" + b"1" * 200
    h = {"Authorization": f"Bearer {ming_token}"}
    assert lan.put("/api/v1/screenshots/m-a", content=jpeg, headers=h,
                   params={"character_id": "m1", "taken_at": "2026-12-01T11:05:00+00:00"}).status_code == 200
    to_hua, = ming.get("/api/v1/me/friends").json()["friends"]
    fid = hua.get("/api/v1/me/friends").json()["friends"][0]["id"]
    assert hua.get("/api/v1/screenshots?character_id=m1", headers={"X-Friend": fid}).status_code == 403   # not ticked yet
    ming.post("/api/v1/me/friends/share", json={"id": to_hua["id"], "sections": ["screenshots"], "characters": None})
    got = hua.get("/api/v1/screenshots?character_id=m1", headers={"X-Friend": fid})
    assert got.status_code == 200 and [s["id"] for s in got.json()["items"]] == ["m-a"]
    item = got.json()["items"][0]
    assert item["place"] is None                                                     # where it was: only with 所在地 shown too
    assert item["character"].get("name") and "shares" not in item                    # who took it, as a shared picture says
    assert hua.get("/api/v1/screenshots/m-a/image", headers={"X-Friend": fid}).content == jpeg
    assert hua.put("/api/v1/screenshots/m-a/star", json={"starred": True}, headers={"X-Friend": fid}).status_code == 403
    assert hua.put("/api/v1/screenshots/m-a/share", json={"shared": True}, headers={"X-Friend": fid}).status_code == 403
    # 作者選的: the frame the player looks at it in, told by their album; the friend reads it, never sets it
    assert item["frame"] is None
    assert ming.put("/api/v1/screenshots/m-a/frame", json={"frame": "movie:3"}).json() == {"id": "m-a", "frame": "movie:3"}
    assert ming.put("/api/v1/screenshots/m-a/frame", json={"frame": "<script>"}).status_code == 422
    assert ming.put("/api/v1/screenshots/m-a/frame", json={"frame": "card:1"}).status_code == 200      # the newer frames too
    assert ming.put("/api/v1/screenshots/m-a/frame", json={"frame": "diary:0"}).status_code == 200
    assert ming.put("/api/v1/screenshots/m-a/frame", json={"frame": "movie:3"}).status_code == 200
    words = hua.get("/assets/shotwords.js")                                                      # what the frames say, beside them
    assert words.status_code == 200 and "export function words" in words.text
    assert hua.put("/api/v1/screenshots/m-a/frame", json={"frame": "none"}, headers={"X-Friend": fid}).status_code == 403
    assert hua.put("/api/v1/screenshots/m-a/frame", json={"frame": "none"}).status_code == 404       # not hers
    assert hua.get("/api/v1/screenshots?character_id=m1", headers={"X-Friend": fid}).json()["items"][0]["frame"] == "movie:3"


def test_each_side_chooses_what_it_shows_and_removing_cuts_both_ways(tmp_path):
    lan, browser = site(tmp_path)
    ming, _ = person(lan, browser, "s-ming", "小明", ["m1", "m2"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    befriend(ming, hua)
    to_hua, = ming.get("/api/v1/me/friends").json()["friends"]
    d = ming.post("/api/v1/me/friends/share", json={"id": to_hua["id"], "sections": ["location"], "characters": ["m2", "h1"]}).json()
    assert d["friends"][0]["mine"] == {"characters": ["m2"], "all": False, "sections": ["location"]}      # never another's character
    from_ming, = hua.get("/api/v1/me/friends").json()["friends"]
    assert [c["id"] for c in from_ming["shown"]["characters"]] == ["m2"] and from_ming["shown"]["sections"] == ["location"]
    assert seen(hua, **{"X-Friend": from_ming["id"]}) == ["m2"]
    assert hua.get("/api/v1/stats/activity?character_id=m2", headers={"X-Friend": from_ming["id"]}).status_code == 403
    # back to every character, including ones added later
    ming.post("/api/v1/me/friends/share", json={"id": to_hua["id"], "sections": ["location"], "characters": None})
    assert seen(hua, **{"X-Friend": from_ming["id"]}) == ["m1", "m2"]
    assert ming.post("/api/v1/me/friends/share", json={"id": to_hua["id"], "sections": ["bogus"]}).status_code == 400
    assert ming.post("/api/v1/me/friends/share", json={"id": "unknown", "sections": []}).status_code == 404
    # no longer friends: neither sees the other
    assert ming.post("/api/v1/me/friends/remove", json={"id": to_hua["id"]}).json()["friends"] == []
    assert hua.get("/api/v1/me/friends").json()["friends"] == []
    assert seen(hua, **{"X-Friend": from_ming["id"]}) == 403


def test_the_servers_own_account_shares_only_characters_it_ticks(tmp_path):
    lan, browser = site(tmp_path)
    upload(lan, TOKEN, "someone-elses")
    boss = browser("s-boss", "boss@gmail.com", "小明")
    assert boss.post("/api/v1/me/link", json={"token": TOKEN}).status_code == 200
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    befriend(boss, hua)
    from_boss, = hua.get("/api/v1/me/friends").json()["friends"]
    assert from_boss["shown"]["characters"] == [] and seen(hua, **{"X-Friend": from_boss["id"]}) == 403
    to_hua, = boss.get("/api/v1/me/friends").json()["friends"]
    assert to_hua["mine"]["all"] is False
    boss.post("/api/v1/me/friends/share", json={"id": to_hua["id"], "sections": ["location"], "characters": ["h1"]})
    assert seen(hua, **{"X-Friend": from_boss["id"]}) == ["h1"]


def test_invites_are_one_use_limited_and_never_from_another_site(tmp_path):
    lan, browser = site(tmp_path)
    ming, _ = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    code = ming.post("/api/v1/me/friends/invite").json()["made"]
    assert ming.post("/api/v1/me/friends/accept", json={"code": code}).status_code == 409          # one's own
    assert ming.get(f"/api/v1/me/friends/invite/{code}").json()["self"] is True
    assert hua.post("/api/v1/me/friends/accept", json={"code": code}, headers={"Origin": "https://evil.example"}).status_code == 403
    assert hua.post("/api/v1/me/friends/accept", json={"code": code}).status_code == 200
    assert hua.post("/api/v1/me/friends/accept", json={"code": code}).status_code == 404            # used up
    for _ in range(4):
        ming.post("/api/v1/me/friends/invite")
    assert len(ming.get("/api/v1/me/friends").json()["invites"]) == 4
    assert ming.post("/api/v1/me/friends/invite").status_code == 200
    assert ming.post("/api/v1/me/friends/invite").status_code == 409
    first = ming.get("/api/v1/me/friends").json()["invites"][0]["code"]
    assert len(ming.post("/api/v1/me/friends/invite/delete", json={"code": first}).json()["invites"]) == 4
    # an account not bound to a token, or not signed in, does none of this
    loner = browser("s-loner", "loner@gmail.com", "路人")
    assert loner.post("/api/v1/me/friends/invite").status_code == 403
    assert lan.get("/api/v1/me/friends").status_code == 401


def test_what_each_side_shows_is_chosen_before_becoming_friends(tmp_path):
    import sqlite3
    lan, browser = site(tmp_path)
    ming, ming_token = person(lan, browser, "s-ming", "小明", ["m1", "m2"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1", "h2"])
    full_record(lan, ming_token, "m1")
    # the invite carries what its maker will show: here one character, its position only
    made = ming.post("/api/v1/me/friends/invite", json={"sections": ["location"], "characters": ["m1", "h1"]}).json()
    code = made["made"]
    assert (made["invites"][0]["sections"], made["invites"][0]["characters"]) == (["location"], ["m1"])   # not someone else's
    assert ming.post("/api/v1/me/friends/invite", json={"sections": ["nonsense"]}).status_code == 400
    # the one invited sees that before accepting, and what is needed to choose their own
    look = hua.get(f"/api/v1/me/friends/invite/{code}").json()
    assert look["shows_you"]["sections"] == ["location"] and [c["id"] for c in look["shows_you"]["characters"]] == ["m1"]
    assert [c["id"] for c in look["my_characters"]] == ["h1", "h2"] and "screenshots" not in look["default"]
    assert not {"bank", "trades"} & set(look["default"])
    # until someone accepts, its maker can change what it shows; nobody else can
    assert hua.post("/api/v1/me/friends/invite/edit", json={"code": code, "sections": ["quests"]}).status_code == 404
    assert ming.post("/api/v1/me/friends/invite/edit", json={"code": code, "sections": ["nonsense"]}).status_code == 400
    edited = ming.post("/api/v1/me/friends/invite/edit", json={"code": code, "sections": ["location", "bank"], "characters": ["m1"]}).json()
    assert (edited["invites"][0]["sections"], edited["invites"][0]["characters"]) == (["location", "bank"], ["m1"])
    assert hua.get(f"/api/v1/me/friends/invite/{code}").json()["shows_you"]["sections"] == ["location", "bank"]
    ming.post("/api/v1/me/friends/invite/edit", json={"code": code, "sections": ["location"], "characters": ["m1"]})
    # accepting carries what they show back
    f, = hua.post("/api/v1/me/friends/accept", json={"code": code, "sections": ["items", "quests"], "characters": None}).json()["friends"]
    assert f["shown"]["sections"] == ["location"] and [c["id"] for c in f["shown"]["characters"]] == ["m1"]
    assert f["mine"]["sections"] == ["items", "quests"] and f["mine"]["all"]
    # and the server holds to it: 小華 reads 小明's m1 position, not its items or m2
    fid = f["id"]
    assert seen(hua, **{"X-Friend": fid}) == ["m1"]
    assert hua.get("/api/v1/locations?character_id=m1", headers={"X-Friend": fid}).status_code == 200
    assert hua.get("/api/v1/characters/m1/items", headers={"X-Friend": fid}).status_code == 403

    # an invite made before choices existed still gives what it always did
    old = ming.post("/api/v1/me/friends/invite").json()["made"]
    db = open_db(tmp_path / "f.db")
    db.execute("UPDATE friend_invites SET shares=NULL WHERE code=?", (old,))
    db.commit()
    zz, _ = person(lan, browser, "s-zz", "路人", ["z1"])
    assert zz.get(f"/api/v1/me/friends/invite/{old}").json()["shows_you"]["sections"] == look["default"]
    g, = zz.post("/api/v1/me/friends/accept", json={"code": old}).json()["friends"]
    assert g["shown"]["sections"] == look["default"] and g["mine"]["sections"] == look["default"]


def test_the_admin_page_shows_what_each_person_has_set_up(tmp_path):
    lan, browser = site(tmp_path)
    ming, ming_token = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, hua_token = person(lan, browser, "s-hua", "小華", ["h1"])
    befriend(ming, hua)
    ming.post("/api/v1/me/friends/invite")                                    # one still open
    made = ming.post("/api/v1/me/tokens", json={"label": "給朋友"}).json()["made"]
    d = lan.get("/api/v1/admin/overview").json()
    me = d["people"][ming_token]
    assert [a["email"] for a in me["accounts"]] == ["s-ming@gmail.com"]
    assert [s["label"] for s in me["shares"]] == ["給朋友"] and me["voice"] == [] and me["sync"] == []
    assert (me["friends"], me["invites"]) == (1, 1)
    assert d["people"][hua_token]["friends"] == 1 and d["people"][hua_token]["invites"] == 0
    assert made not in str(d["people"])                                       # sharing tokens are named, never shown


def posts_for(tmp_path, *chars):
    """A post up for each character, written straight into the database (no writer or painter)."""
    import json, sqlite3
    from datetime import datetime, timezone
    from app import feed as F
    conn = open_db(tmp_path / "f.db")
    for i, c in enumerate(chars):
        t = datetime(2026, 12, 1, 10 + i, tzinfo=timezone.utc)
        f = F.facts([(t, "MOB_KILLED", {"monster_name": "狼", "zone_name": "艾爾文森林", "player_level": 5})], {"name": c})
        conn.execute("INSERT INTO feed_posts (id, character_id, kind, started_at, ended_at, title, facts, caption, tags, state, created_at, "
                     "updated_at, angles) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (f"p-{c}", c, "diary", f["started_at"], f["ended_at"], "艾爾文森林",
                     json.dumps(f), f"{c} 的一天", "[]", "ready", f["started_at"], f["started_at"], json.dumps(["重點放在狼"])))
    conn.commit()


def noted(tmp_path, post_id, text):
    """A 本人補充 on a post, straight into the database (no rewrite)."""
    import sqlite3
    conn = open_db(tmp_path / "f.db")
    conn.execute("UPDATE feed_posts SET note=? WHERE id=?", (text, post_id))
    conn.commit()


def test_friends_read_each_others_posts_in_one_feed_without_what_is_private(tmp_path):
    lan, browser = site(tmp_path)
    ming, ming_token = person(lan, browser, "s-ming", "小明", ["m1", "m2"])
    hua, hua_token = person(lan, browser, "s-hua", "小華", ["h1"])
    hua.get("/feed")                                             # the feed's table is made with the server
    posts_for(tmp_path, "m1", "h1")
    noted(tmp_path, "p-m1", "只有我知道")
    assert [p["character_id"] for p in hua.get("/api/v1/feed").json()["posts"]] == ["h1"]
    befriend(ming, hua)
    got = hua.get("/api/v1/feed").json()
    assert [(p["character_id"], p["own"], (p["friend"] or {}).get("name")) for p in got["posts"]] == [("h1", True, None), ("m1", False, "小明")]
    theirs = got["posts"][1]
    assert theirs["angles"] == [] and got["posts"][0]["angles"] == ["重點放在狼"]
    assert theirs["note"] is None and ming.get("/api/v1/feed?whose=mine").json()["posts"][0]["note"] == "只有我知道"   # 本人補充: the owner's alone
    assert [c["id"] for c in got["characters"]] == ["h1", "m1"] and got["characters"][1]["friend"]["name"] == "小明"
    assert [p["character_id"] for p in hua.get("/api/v1/feed?whose=friends").json()["posts"]] == ["m1"]
    assert [p["character_id"] for p in hua.get("/api/v1/feed?whose=mine").json()["posts"]] == ["h1"]
    # read only: no word added to a friend's post; where a friend's character is, never said
    assert hua.put("/api/v1/feed/posts/p-m1/note", json={"text": "x"}).status_code == 404
    side = {c["id"]: c for c in hua.get("/api/v1/feed/side").json()["characters"]}
    assert side["m1"]["zone"] is None and side["m1"]["seen_at"] is None and side["m1"]["friend"]["name"] == "小明"
    assert [x["id"] for x in hua.get("/api/v1/feed/side").json()["album"]] == []          # one's own pictures (none here)
    assert hua.get("/api/v1/feed/posts/p-m1").json()["own"] is False
    # through a sync token only one's own; and taking the feed off what is shown to a friend takes the posts away
    assert [p["character_id"] for p in lan.get("/api/v1/feed", headers={"Authorization": f"Bearer {hua_token}"}).json()["posts"]] == ["h1"]
    to_hua = ming.get("/api/v1/me/friends").json()["friends"][0]
    ming.post("/api/v1/me/friends/share", json={"id": to_hua["id"], "sections": ["location"], "characters": None})
    assert [p["character_id"] for p in hua.get("/api/v1/feed").json()["posts"]] == ["h1"]


def test_friends_already_sharing_show_their_feed_once_it_is_a_part():
    import sqlite3
    from app import sections
    conn = open_db(":memory:")
    conn.execute("CREATE TABLE friend_shares (sub TEXT, friend TEXT, sections TEXT, characters TEXT)")
    conn.executemany("INSERT INTO friend_shares VALUES (?,?,?,NULL)", [("a", "b", "location,quests"), ("b", "a", None), ("c", "a", "")])
    sections.add_part(conn, "friend_shares", "feed")
    conn.execute("UPDATE friend_shares SET sections='location' WHERE sub='a'")      # taken off afterwards: stays off
    sections.add_part(conn, "friend_shares", "feed")
    assert [r[0] for r in conn.execute("SELECT sections FROM friend_shares ORDER BY sub")] == ["location", None, ""]


def test_a_personal_page_has_a_link_of_its_own_that_is_opened_closed_and_renewed(tmp_path):
    lan, browser = site(tmp_path)
    ming, _ = person(lan, browser, "s-ming", "小明", ["m1", "m2"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    ming.get("/feed")
    posts_for(tmp_path, "m1", "m2", "h1")
    noted(tmp_path, "p-m1", "只有我知道")
    first = ming.get("/api/v1/feed/page").json()
    assert (first["open"], first["path"], first["characters"]) == (False, None, None) and [c["id"] for c in first["choices"]] == ["m1", "m2"]
    page = ming.put("/api/v1/feed/page", json={"open": True}).json()
    slug = page["path"].split("/")[-1]
    anyone = browser("s-zz", "zz@gmail.com", "路人")
    anyone.cookies.clear()
    assert anyone.get(page["path"]).status_code == 200 and "noindex" in anyone.get(page["path"]).headers["x-robots-tag"]
    got = anyone.get(f"/api/v1/feed/public/{slug}").json()
    assert sorted(p["character_id"] for p in got["posts"]) == ["m1", "m2"] and not any(p["own"] or p["angles"] or p["note"] for p in got["posts"])
    side = anyone.get(f"/api/v1/feed/public/{slug}/side").json()
    assert all(c["zone"] is None and c["xp"] is None for c in side["characters"])
    # only the characters chosen; then every one again
    ming.put("/api/v1/feed/page", json={"characters": ["m2"]})
    assert [p["character_id"] for p in anyone.get(f"/api/v1/feed/public/{slug}").json()["posts"]] == ["m2"]
    assert ming.put("/api/v1/feed/page", json={"characters": ["h1"]}).status_code == 404       # not theirs to show
    assert ming.put("/api/v1/feed/page", json={"every": True}).json()["characters"] is None
    # a new link: the old one stops; closed: none works
    new = ming.put("/api/v1/feed/page", json={"renew": True}).json()["path"]
    assert anyone.get(page["path"]).status_code == 404 and anyone.get(f"/api/v1/feed/public/{slug}").status_code == 404
    assert anyone.get(new).status_code == 200
    ming.put("/api/v1/feed/page", json={"open": False})
    assert anyone.get(new).status_code == 404 and anyone.get("/api/v1/feed/public/" + new.split("/")[-1]).status_code == 404
    assert hua.get("/api/v1/feed/page").json()["path"] is None                                 # each has their own


def test_buffs_are_given_to_ones_own_and_friends_posts_one_each_and_kept(tmp_path):
    lan, browser = site(tmp_path)
    ming, ming_token = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    ming.get("/feed")
    posts_for(tmp_path, "m1", "h1")
    assert [b["label"] for b in ming.get("/api/v1/feed/buffs").json()["buffs"]][:2] == ["真言術：韌", "野性印記"]
    assert hua.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "wild"}).status_code == 404          # not friends yet: not theirs to read
    befriend(ming, hua)
    got = hua.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "wild"}).json()
    assert [(b["buff"], b["name"], b["mine"]) for b in got["buffs"]] == [("wild", "小華", True)] and got["can_buff"]
    ming.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "fortitude"})
    hua.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "kings"})                                   # one each: changed, not added
    mine = next(p for p in ming.get("/api/v1/feed").json()["posts"] if p["id"] == "p-m1")
    assert [(b["buff"], b["name"], b["mine"]) for b in mine["buffs"]] == [("wild" if False else "kings", "小華", False), ("fortitude", "小明", True)] \
        or [(b["buff"], b["name"], b["mine"]) for b in mine["buffs"]] == [("kings", "小華", False), ("fortitude", "小明", True)]
    assert "email" not in str(mine["buffs"]) and "s-hua" not in str(mine["buffs"])
    assert hua.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "nope"}).status_code == 422
    # through a token: no one to say it was from; on a 個人頁: who gave it is not said
    t = lan.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "fed"}, headers={"Authorization": f"Bearer {ming_token}"})
    assert t.status_code == 401
    slug = ming.put("/api/v1/feed/page", json={"open": True}).json()["path"].split("/")[-1]
    anyone = browser("s-zz", "zz@gmail.com", "路人")
    anyone.cookies.clear()
    pub = anyone.get(f"/api/v1/feed/public/{slug}").json()["posts"][0]
    assert sorted(b["buff"] for b in pub["buffs"]) == ["fortitude", "kings"] and all(b["name"] is None for b in pub["buffs"]) and not pub["can_buff"]


def test_a_buff_fades_a_day_after_it_was_cast_and_is_lit_again_when_cast_again(tmp_path):
    lan, browser = site(tmp_path)
    ming, _ = person(lan, browser, "s-ming", "小明", ["m1"])
    ming.get("/feed")
    posts_for(tmp_path, "m1")
    kinds = {b["buff"]: b["debuff"] for b in ming.get("/api/v1/feed/buffs").json()["buffs"]}
    assert kinds["sheep"] and kinds["weak"] and not kinds["kings"]
    got = ming.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "sheep"}).json()["buffs"]
    assert [(b["buff"], b["debuff"], b["faded"]) for b in got] == [("sheep", True, False)]
    import sqlite3
    conn = open_db(tmp_path / "f.db")
    conn.execute("UPDATE feed_buffs SET created_at='2020-01-01T00:00:00Z', cast_at='2020-01-01T00:00:00Z'")
    conn.commit()
    mine = next(p for p in ming.get("/api/v1/feed").json()["posts"] if p["id"] == "p-m1")
    assert mine["buffs"][0]["faded"]
    again = ming.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "sheep"}).json()["buffs"]          # cast again: lit
    assert not again[0]["faded"]
    assert conn.execute("SELECT created_at FROM feed_buffs").fetchone()[0] == "2020-01-01T00:00:00Z"  # first given: kept


def test_a_roll_is_thrown_once_each_on_ones_own_or_a_friends_post(tmp_path):
    lan, browser = site(tmp_path)
    ming, ming_token = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    ming.get("/feed")
    posts_for(tmp_path, "m1", "h1")
    assert hua.post("/api/v1/feed/posts/p-m1/roll").status_code == 404                 # not friends yet
    befriend(ming, hua)
    first = hua.post("/api/v1/feed/posts/p-m1/roll").json()["rolls"]
    assert len(first) == 1 and 1 <= first[0]["points"] <= 100 and first[0]["name"] == "小華" and first[0]["mine"]
    assert hua.post("/api/v1/feed/posts/p-m1/roll").json()["rolls"] == first             # no throwing again
    ming.post("/api/v1/feed/posts/p-m1/roll")
    got = next(p for p in ming.get("/api/v1/feed").json()["posts"] if p["id"] == "p-m1")["rolls"]
    assert [(r["name"], r["mine"]) for r in got] == [("小華", False), ("小明", True)] and "s-hua" not in str(got)
    assert lan.post("/api/v1/feed/posts/p-m1/roll", headers={"Authorization": f"Bearer {ming_token}"}).status_code == 401


def test_notices_tell_of_a_friends_new_post_and_of_rolls_and_buffs_on_ones_own(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone
    lan, browser = site(tmp_path)
    ming, ming_token = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    ming.get("/feed")
    posts_for(tmp_path, "m1", "h1")
    now = datetime.now(timezone.utc)
    conn = open_db(tmp_path / "f.db")                       # put up just now (posts_for writes them straight in)
    conn.execute("UPDATE feed_posts SET ready_at=?", ((now - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ"),))
    conn.commit()
    assert hua.get("/api/v1/feed/notices").json() == {"signed_in": True, "items": [], "seen_at": None, "unread": 0}   # no friends: nothing
    by_token = lambda: lan.get("/api/v1/feed/notices", headers={"Authorization": f"Bearer {ming_token}"}).json()
    assert by_token() == {"signed_in": True, "items": [], "seen_at": None, "unread": 0}   # the sync program: the account bound to its token
    befriend(ming, hua)
    got = hua.get("/api/v1/feed/notices").json()
    assert [(x["kind"], x["post_id"], x["who"]) for x in got["items"]] == [("post", "p-m1", "小明")] and got["unread"] == 1
    # ming's own post: hua throws /roll and gives a buff; ming's own roll is not told to ming
    hua.post("/api/v1/feed/posts/p-m1/roll")
    hua.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "wild"})
    ming.post("/api/v1/feed/posts/p-m1/roll")
    mine = ming.get("/api/v1/feed/notices").json()
    kinds = {x["kind"]: x for x in mine["items"]}
    assert set(kinds) == {"roll", "buff", "post"}                    # and hua's post, hua being ming's friend too
    assert kinds["roll"]["who"] == "小華" and 1 <= kinds["roll"]["points"] <= 100 and kinds["buff"]["label"] == "野性印記"
    assert kinds["post"]["post_id"] == "p-h1" and mine["unread"] == 3
    assert "s-hua" not in str(mine) and "gmail" not in str(mine)
    assert by_token() == mine                                        # the same notices, friends' posts too
    # looked at: none unread, until something new comes
    assert ming.post("/api/v1/feed/notices/seen").status_code == 200
    assert ming.get("/api/v1/feed/notices").json()["unread"] == 0
    hua.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "kings"})     # a buff changed is not new (it keeps its place)
    assert ming.get("/api/v1/feed/notices").json()["unread"] == 0
    conn.execute("UPDATE feed_seen SET seen_at=?", ((now - timedelta(minutes=10)).strftime("%Y-%m-%dT%H:%M:%SZ"),))
    conn.commit()                                                    # looked at before all three came: all unread again
    again = ming.get("/api/v1/feed/notices").json()
    assert again["unread"] == 3 and kinds["buff"]["at"] in [x["at"] for x in again["items"]]
    assert lan.post("/api/v1/feed/notices/seen", headers={"Authorization": f"Bearer {ming_token}"}).status_code == 401


def test_one_whose_roll_is_passed_by_a_new_highest_is_told(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone
    lan, browser = site(tmp_path)
    ming, _ = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    kai, _ = person(lan, browser, "s-kai", "阿凱", ["k1"])
    ming.get("/feed")
    posts_for(tmp_path, "m1")
    befriend(ming, hua)
    befriend(ming, kai)
    now = datetime.now(timezone.utc)
    at = lambda m: (now - timedelta(minutes=m)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = open_db(tmp_path / "f.db")                      # the throws, as the server would have kept them
    for giver, name, points, m in (("s-ming", "小明", 50, 30), ("s-hua", "小華", 80, 20), ("s-kai", "阿凱", 70, 10)):
        conn.execute("INSERT INTO feed_rolls (post_id, giver, points, name, picture, created_at) VALUES (?,?,?,?,?,?)", ("p-m1", giver, points, name, None, at(m)))
    conn.commit()
    got = ming.get("/api/v1/feed/notices").json()["items"]
    # 小華's 80 passed 小明's 50 (told as that, not as a plain roll too); 阿凱's 70 was no new highest: a plain roll on 小明's post
    assert [(x["kind"], x["who"], x["points"], x.get("mine")) for x in got] == [("roll", "阿凱", 70, None), ("beat", "小華", 80, 50)]
    assert [x["kind"] for x in hua.get("/api/v1/feed/notices").json()["items"] if x["kind"] in ("beat", "roll")] == []   # still the highest
    assert [x["kind"] for x in kai.get("/api/v1/feed/notices").json()["items"] if x["kind"] in ("beat", "roll")] == []   # threw last
    assert "s-hua" not in str(got)


def test_friends_leave_comments_taken_back_by_the_one_who_left_it_or_the_posts_owner(tmp_path):
    lan, browser = site(tmp_path)
    ming, ming_token = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    kai, _ = person(lan, browser, "s-kai", "阿凱", ["k1"])
    ming.get("/feed")
    posts_for(tmp_path, "m1")
    C = "/api/v1/feed/posts/p-m1/comments"
    assert hua.post(C, json={"text": "嗨"}).status_code == 404                           # not friends: not theirs to read
    befriend(ming, hua)
    befriend(ming, kai)
    assert hua.post(C, json={"text": "   "}).status_code == 422 and hua.post(C, json={"text": "x" * 201}).status_code == 422
    got = hua.post(C, json={"text": " 這隻熊好可憐 "}).json()["comments"]
    assert [(c["name"], c["text"], c["mine"], c["can_delete"]) for c in got] == [("小華", "這隻熊好可憐", True, True)]
    kai.post(C, json={"text": "笑死"})
    ming.post(C, json={"text": "謝謝關心"})
    seen = next(p for p in ming.get("/api/v1/feed").json()["posts"] if p["id"] == "p-m1")["comments"]
    assert [(c["name"], c["mine"], c["can_delete"]) for c in seen] == [("小華", False, True), ("阿凱", False, True), ("小明", True, True)]
    assert "s-hua" not in str(seen) and "gmail" not in str(seen)
    theirs = next(p for p in kai.get("/api/v1/feed").json()["posts"] if p["id"] == "p-m1")["comments"]
    assert [c["can_delete"] for c in theirs] == [False, True, False]                       # 阿凱: only his own
    assert kai.delete(f"/api/v1/feed/comments/{theirs[0]['id']}").status_code == 403
    # told: 小明 of the comments on his post; 小華, of those left after hers
    mine = [(x["kind"], x["who"], x["text"]) for x in ming.get("/api/v1/feed/notices").json()["items"] if x["kind"] in ("comment", "reply")]
    assert sorted(mine) == [("comment", "小華", "這隻熊好可憐"), ("comment", "阿凱", "笑死")]
    hers = [(x["kind"], x["who"]) for x in hua.get("/api/v1/feed/notices").json()["items"] if x["kind"] in ("comment", "reply")]
    assert sorted(hers) == [("reply", "小明"), ("reply", "阿凱")]
    # the owner takes one back; a token is no one to say it was from; a 個人頁 shows none
    assert [c["name"] for c in ming.delete(f"/api/v1/feed/comments/{seen[1]['id']}").json()["comments"]] == ["小華", "小明"]
    assert lan.post(C, json={"text": "x"}, headers={"Authorization": f"Bearer {ming_token}"}).status_code == 401
    slug = ming.put("/api/v1/feed/page", json={"open": True}).json()["path"].split("/")[-1]
    anyone = browser("s-zz", "zz@gmail.com", "路人")
    anyone.cookies.clear()
    assert anyone.get(f"/api/v1/feed/public/{slug}").json()["posts"][0]["comments"] == []


def test_a_character_earns_a_title_from_the_buff_its_posts_are_given_most(tmp_path):
    lan, browser = site(tmp_path)
    ming, _ = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    kai, _ = person(lan, browser, "s-kai", "阿凱", ["k1"])
    ming.get("/feed")
    posts_for(tmp_path, "m1", "h1", "k1")
    befriend(ming, hua)
    befriend(ming, kai)
    title = lambda: next(p for p in ming.get("/api/v1/feed?whose=mine").json()["posts"] if p["id"] == "p-m1")["honor"]
    honor = lambda: {c["id"]: c for c in ming.get("/api/v1/feed/side").json()["characters"]}["m1"]["honor"]
    assert title() is None and honor() is None
    ming.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "fed"})
    hua.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "fed"})
    assert title() is None and honor() == {"title": None, "buff": None, "label": None, "count": None, "total": 2}
    kai.put("/api/v1/feed/posts/p-m1/buff", json={"buff": "fed"})                 # the third of one kind: a title
    assert title() == "吃貨" and honor()["title"] == "吃貨" and honor()["count"] == 3
    assert next(p for p in hua.get("/api/v1/feed").json()["posts"] if p["id"] == "p-m1")["honor"] == "吃貨"   # friends see it too


def test_a_night_comes_as_one_and_what_was_got_has_its_quality(tmp_path):
    """The posts of one stretch (its diary, a dungeon in it, the level) carry the diary's id as their night, and a page
    does not end inside a night; the loot is graded by the items the characters hold."""
    import json, sqlite3
    from datetime import datetime, timezone
    from app import feed as F
    lan, browser = site(tmp_path)
    ming, token = person(lan, browser, "s-ming", "小明", ["m1"])
    r = ming.put("/api/v1/characters/m1/snapshot", headers={"Authorization": f"Bearer {token}"}, json={
        "captured_at": "2026-12-02T10:00:00+08:00", "device_id": "pc", "data": {"name": "m1", "class": "DRUID", "level": 34,
        "equipment": [{"item_id": 5614, "name": "大天使之擊", "quality": 3}], "bags": {"items": [{"item_id": 1, "name": "亞麻布", "quality": 1}]}}})
    assert r.status_code == 200
    ming.get("/feed")
    conn = open_db(tmp_path / "f.db")
    t = lambda h: datetime(2026, 12, 1, h, tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")     # noqa: E731
    f = F.facts([(datetime(2026, 12, 1, 10, tzinfo=timezone.utc), "MOB_KILLED", {"monster_name": "狼", "zone_name": "梣谷", "player_level": 33})], {"name": "m1"})
    f["loot"] = [{"name": "大天使之擊", "price": 6147, "for": "奧薩拉克斯之塔"}, {"name": "怪東西", "price": 1200}]
    for pid, kind, a, b in [("old", "diary", t(6), t(8)), ("d", "diary", t(10), t(14)), ("x", "dungeon", t(11), t(12)), ("u", "level", t(13), t(13))]:
        conn.execute("INSERT INTO feed_posts (id, character_id, kind, started_at, ended_at, title, facts, caption, tags, state, created_at, updated_at) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", (pid, "m1", kind, a, b, kind, json.dumps(f), "…", "[]", "ready", a, a))
    conn.commit()
    got = ming.get("/api/v1/feed?limit=2").json()
    assert [(p["id"], p["night"]) for p in got["posts"]] == [("u", "d"), ("x", "d"), ("d", "d")]        # ran over by one, to the diary
    assert got["next"] == t(10)
    rest = ming.get("/api/v1/feed", params={"limit": 2, "before": got["next"]}).json()
    assert [(p["id"], p["night"]) for p in rest["posts"]] == [("old", "old")] and rest["next"] is None
    assert [(x["name"], x.get("quality")) for x in got["posts"][2]["facts"]["loot"]] == [("大天使之擊", 3), ("怪東西", None)]
    # a dungeon whose diary is not up is a night of its own
    conn.execute("UPDATE feed_posts SET state='draft' WHERE id='d'")
    conn.commit()
    assert [(p["id"], p["night"]) for p in ming.get("/api/v1/feed?limit=5").json()["posts"]] == [("u", "u"), ("x", "x"), ("old", "old")]


def test_a_post_gives_the_way_walked_in_its_main_zone_over_the_map(tmp_path):
    import json, sqlite3
    lan, browser = site(tmp_path)
    ming, token = person(lan, browser, "s-ming", "小明", ["m1"])
    stranger, _ = person(lan, browser, "s-zz", "路人", ["z1"])
    ming.get("/feed")
    conn = open_db(tmp_path / "f.db")
    conn.execute("INSERT INTO feed_posts (id, character_id, kind, started_at, ended_at, title, facts, caption, tags, state, created_at, updated_at) "
                 "VALUES ('d','m1','diary','2026-12-01T10:00:00Z','2026-12-01T12:00:00Z','梣谷','{}','…','[]','ready','x','x')")
    pts = [(1440, 20 + i, 30 + i / 2) for i in range(400)] + [(1439, 50, 50)] * 5 + [(1440, 90, 90)]
    for i, (m, x, y) in enumerate(pts):
        conn.execute("INSERT INTO events (event_id, character_id, event_type, timestamp, payload_json, received_at) VALUES (?,?,?,?,?,?)",
                     (f"e{i}", "m1", "LOCATION_SAMPLE", f"2026-12-01T10:{i // 60 % 60:02d}:{i % 60:02d}Z",
                      json.dumps({"map_id": m, "x": x, "y": y, "zone_name": "梣谷" if m == 1440 else "黑海岸"}), "x"))
    conn.commit()
    assert ming.get("/api/v1/feed/posts/d/track").status_code == 404           # no map of the zone on the server
    (tmp_path / "maps").mkdir(exist_ok=True)
    (tmp_path / "maps" / "1440.jpg").write_bytes(b"\xff\xd8\xff fake")
    t = ming.get("/api/v1/feed/posts/d/track").json()
    assert t["map_id"] == 1440 and t["zone"] == "梣谷" and len(t["points"]) <= 161
    assert t["points"][0] == [20, 30] and t["points"][-1] == [90, 90]
    assert ming.get("/api/v1/feed/maps/1440").content.startswith(b"\xff\xd8\xff")
    assert stranger.get("/api/v1/feed/posts/d/track").status_code == 404        # not theirs to read
    # on an open 個人頁 anyone with the link sees the way and its map; a closed one shows neither
    slug = ming.put("/api/v1/feed/page", json={"open": True}).json()["path"].split("/")[-1]
    stranger.cookies.clear()
    assert stranger.get(f"/api/v1/feed/public/{slug}/posts/d/track").json() == t
    assert stranger.get(f"/api/v1/feed/public/{slug}/maps/1440").content[:3] == bytes([0xFF, 0xD8, 0xFF])
    assert stranger.get(f"/api/v1/feed/public/{slug}/posts/nope/track").status_code == 404
    ming.put("/api/v1/feed/page", json={"open": False})
    assert stranger.get(f"/api/v1/feed/public/{slug}/posts/d/track").status_code == 404
    assert stranger.get(f"/api/v1/feed/public/{slug}/maps/1440").status_code == 404


def test_each_person_switches_their_own_characters_posts_on_and_off(tmp_path):
    lan, browser = site(tmp_path)
    ming, _ = person(lan, browser, "s-ming", "小明", ["m1", "m2"])
    hua, hua_token = person(lan, browser, "s-hua", "小華", ["h1"])
    S = "/api/v1/feed/studio"
    # a person's characters start 手動產生 (nothing is written till asked); each sees only their own
    assert [(c["id"], c["mode"]) for c in ming.get(S).json()["characters"]] == [("m1", "manual"), ("m2", "manual")]
    assert [(c["id"], c["mode"]) for c in hua.get(S).json()["characters"]] == [("h1", "manual")]
    # switched by its owner, off or left to the server; another's never
    assert [(c["id"], c["mode"]) for c in ming.put(S + "/mode", json={"character_id": "m1", "mode": "off"}).json()["characters"]]         == [("m2", "manual"), ("m1", "off")]
    assert [(c["id"], c["mode"]) for c in ming.get(S).json()["characters"]] == [("m2", "manual"), ("m1", "off")]   # off stays off
    assert hua.put(S + "/mode", json={"character_id": "m2", "mode": "auto"}).status_code == 404
    assert lan.put(S + "/mode", headers={"Authorization": f"Bearer {hua_token}"}, json={"character_id": "h1", "mode": "auto"}).status_code == 200
    on = lan.get("/api/v1/admin/feed").json()
    assert sorted(c["id"] for c in on["characters"] if c["on"]) == ["h1", "m2"]
    # the server's own token sees what is told
    assert [(c["id"], c["mode"]) for c in lan.get(S, headers={"Authorization": f"Bearer {TOKEN}"}).json()["characters"]] == [("h1", "auto"), ("m2", "manual")]
    # and switched on again
    assert [(c["id"], c["mode"]) for c in ming.put(S + "/mode", json={"character_id": "m1", "mode": "manual"}).json()["characters"]]         == [("m1", "manual"), ("m2", "manual")]


def test_a_person_edits_only_their_own_posts_even_a_friends_they_can_read(tmp_path):
    import sqlite3
    lan, browser = site(tmp_path)
    ming, _ = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, hua_token = person(lan, browser, "s-hua", "小華", ["h1"])
    befriend(ming, hua)
    S = "/api/v1/feed/studio"
    assert ming.get(S).status_code == 200 and hua.get(S).status_code == 200      # both start 手動產生
    posts_for(tmp_path, "m1", "h1")
    conn = open_db(tmp_path / "f.db")                       # each has a draft and a dropped one too
    for c in ("m1", "h1"):
        for state in ("draft", "dropped"):
            conn.execute("INSERT INTO feed_posts (id, character_id, kind, started_at, ended_at, title, facts, caption, tags, state, created_at, updated_at) "
                         "SELECT ?, character_id, kind, ?, ended_at, title, facts, caption, tags, ?, created_at, updated_at FROM feed_posts WHERE id=?",
                         (f"{state}-{c}", (datetime.now(timezone.utc) - timedelta(days=10 - len(state))).strftime("%Y-%m-%dT10:00:00Z"),
                          state, f"p-{c}"))     # inside the studio's look-back, whenever the test runs
    conn.commit()
    # 製作貼文 (編輯模式): only one's own characters and drafts
    got = hua.get(S).json()["characters"]
    assert [c["id"] for c in got] == ["h1"] and [d["id"] for d in got[0]["drafts"]] == ["draft-h1"] and [d["id"] for d in got[0]["dropped"]] == ["dropped-h1"]
    # a friend's post is read, but not as one's own: no note, no other ways to tell it
    theirs = next(p for p in hua.get("/api/v1/feed").json()["posts"] if p["character_id"] == "m1")
    assert theirs["own"] is False and theirs["note"] is None and theirs["angles"] == []
    assert [p["character_id"] for p in hua.get("/api/v1/feed?whose=mine").json()["posts"]] == ["h1"]
    # nothing of a friend's is changed, signed in or through one's own sync token
    for client, h in ((hua, {}), (lan, {"Authorization": f"Bearer {hua_token}"})):
        assert client.put("/api/v1/feed/posts/p-m1/note", headers=h, json={"text": "x"}).status_code == 404
        for verb, path, body in (("post", "/posts/draft-m1/write", {"text": "x"}), ("post", "/posts/draft-m1/paint", None),
                                 ("post", "/posts/draft-m1/publish", None), ("delete", "/posts/draft-m1", None),
                                 ("post", "/posts/dropped-m1/restore", None), ("put", "/mode", {"character_id": "m1", "mode": "auto"}),
                                 ("post", "/make", {"character_id": "m1"})):
            r = getattr(client, verb)(S + path, headers=h, **({"json": body} if body is not None else {}))
            assert r.status_code == 404, (path, r.status_code)
    assert {r[0]: r[1] for r in conn.execute("SELECT id, state FROM feed_posts WHERE character_id='m1'")} \
        == {"p-m1": "ready", "draft-m1": "draft", "dropped-m1": "dropped"}
    assert conn.execute("SELECT note FROM feed_posts WHERE id='p-m1'").fetchone()[0] is None
    # one's own: changed
    assert hua.post(S + "/posts/draft-h1/publish").json() == {"state": "ready"}


def test_game_screenshots_go_with_ones_own_post_as_copies_of_its_own(tmp_path):
    lan, browser = site(tmp_path)
    ming, ming_token = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, hua_token = person(lan, browser, "s-hua", "小華", ["h1"])
    befriend(ming, hua)
    hua.get("/feed")
    posts_for(tmp_path, "m1", "h1")                               # p-h1 is played at 11:00
    jpeg, thumb = b"\xff\xd8\xff\xe0" + b"1" * 200, b"\xff\xd8\xff\xe0" + b"2" * 50

    def shot(token, sid, cid, at):
        h = {"Authorization": f"Bearer {token}"}
        assert lan.put(f"/api/v1/screenshots/{sid}", content=jpeg, headers=h, params={"character_id": cid, "taken_at": at}).status_code == 200
        assert lan.put(f"/api/v1/screenshots/{sid}/thumb", content=thumb, headers=h).status_code == 200
    shot(hua_token, "h-a", "h1", "2026-12-01T11:05:00+00:00")
    shot(hua_token, "h-b", "h1", "2026-12-01T10:58:00+00:00")
    shot(hua_token, "h-far", "h1", "2026-12-01T20:00:00+00:00")
    shot(hua_token, "h-way", "h1", "2026-12-01T09:00:00+00:00")             # on the way there: two hours before
    shot(ming_token, "m-a", "m1", "2026-12-01T11:01:00+00:00")
    S = "/api/v1/feed/studio/posts"
    # offered: one's own character's, taken while the post was played and a while before or after; the far one only when none was
    got = hua.get(f"{S}/p-h1/shots").json()
    assert [(x["id"], x["during"], x["side"]) for x in got["items"]] == [("h-way", False, "before"), ("h-b", True, None), ("h-a", True, None)]
    assert got["chosen"] == [] and got["max"] == 6
    assert hua.get(got["items"][1]["thumb"]).content == thumb and ming.get(got["items"][0]["thumb"]).status_code == 404
    assert hua.get(got["items"][0]["image"]).content == jpeg and ming.get(got["items"][0]["image"]).status_code == 404   # 放大: as taken
    assert hua.get(f"{S}/p-m1/shots").status_code == 404                                  # a friend's post: not to change
    assert hua.put(f"{S}/p-h1/shots", json={"shots": ["m-a"]}).status_code == 404         # nor another's screenshot
    assert hua.put(f"{S}/p-h1/shots", json={"shots": ["h-a", "h-b", "h-far", "h-a", "x", "y", "z"]}).status_code == 422
    # put with it in the order taken; read by whoever reads the post, and kept when the screenshot itself is gone
    assert hua.put(f"{S}/p-h1/shots", json={"shots": ["h-a", "h-b"]}).json() == {"chosen": ["h-b", "h-a"], "frames": {"h-b": "none", "h-a": "none"}}
    mine = hua.get("/api/v1/feed/posts/p-h1").json()["shots"]
    assert all("frame" not in x and "meta" not in x for x in mine)                           # no frame: as it was taken
    # 框架: one drawn over a screenshot where the post is shown, with what the frame may say of it (never its owner's key)
    assert hua.put(f"{S}/p-h1/shots", json={"shots": ["h-a", "h-b"], "frames": {"h-a": "rm -rf"}}).status_code == 422
    assert hua.put(f"{S}/p-h1/shots", json={"shots": ["h-a", "h-b"], "frames": {"h-a": "news:7"}}).json()["frames"] == {"h-b": "none", "h-a": "news:7"}
    assert hua.get(f"{S}/p-h1/shots").json()["frames"] == {"h-b": "none", "h-a": "news:7"}
    framed = hua.get("/api/v1/feed/posts/p-h1").json()["shots"]
    assert framed[1]["frame"] == "news:7" and framed[1]["meta"]["taken_at"] == "2026-12-01T11:05:00Z" and "frame" not in framed[0]
    assert set(framed[1]["meta"]) <= {"taken_at", "width", "height", "moment", "place", "character", "clean"}
    assert next(p for p in ming.get("/api/v1/feed").json()["posts"] if p["id"] == "p-h1")["shots"][1]["frame"] == "news:7"
    assert hua.put(f"{S}/p-h1/shots", json={"shots": ["h-a", "h-b"]}).json()["frames"]["h-a"] == "news:7"   # left out: kept
    assert [x["taken_at"] for x in mine] == ["2026-12-01T10:58:00Z", "2026-12-01T11:05:00Z"]
    assert hua.get(mine[0]["image"]).content == jpeg and hua.get(mine[0]["thumb"]).content == thumb
    album = hua.get("/api/v1/feed/side").json()["album"]                                  # 相簿: the screenshots too, newest first
    assert [(x["id"], x["shot"], x["started_at"]) for x in album] == [("p-h1", True, "2026-12-01T11:05:00Z"), ("p-h1", True, "2026-12-01T10:58:00Z")]
    assert hua.get(album[0]["image"]).content == thumb
    assert hua.get("/api/v1/feed/side").json()["album_more"] is False
    whole = hua.get("/api/v1/feed/album?posts=1").json()                                   # 相簿・看全部: a page of posts at a time
    assert [x["started_at"] for x in whole["album"]] == ["2026-12-01T11:05:00Z", "2026-12-01T10:58:00Z"]
    assert whole["next"] is not None or [x["id"] for x in whole["album"]] == ["p-h1"] * 2
    if whole["next"]:
        assert all(x["id"] != "p-h1" for x in hua.get(f"/api/v1/feed/album?posts=1&before={whole['next']}").json()["album"])
    pal =next(p for p in ming.get("/api/v1/feed").json()["posts"] if p["id"] == "p-h1")["shots"]
    assert ming.get(pal[1]["image"]).content == jpeg                                      # a friend reads it as the post
    assert lan.delete("/api/v1/screenshots/h-b", headers={"Authorization": f"Bearer {hua_token}"}).status_code == 200
    assert hua.get(mine[0]["image"]).content == jpeg
    assert hua.get(f"{S}/p-h1/shots").json()["chosen"] == ["h-b", "h-a"]
    # one taken off is deleted; the rest stay
    assert hua.put(f"{S}/p-h1/shots", json={"shots": ["h-a"]}).json()["chosen"] == ["h-a"]
    assert hua.get(mine[0]["image"]).status_code == 404 and hua.get(mine[1]["image"]).content == jpeg
    assert hua.put(f"{S}/p-h1/shots", json={"shots": []}).json() == {"chosen": [], "frames": {}}
    assert hua.get("/api/v1/feed/posts/p-h1").json()["shots"] == [] and hua.get(mine[1]["image"]).status_code == 404


def test_the_owner_changes_a_posts_words_by_hand(tmp_path):
    lan, browser = site(tmp_path)
    ming, _ = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, hua_token = person(lan, browser, "s-hua", "小華", ["h1"])
    befriend(ming, hua)
    hua.get("/feed")
    posts_for(tmp_path, "m1", "h1")
    got = hua.put("/api/v1/feed/posts/p-h1/caption", json={"caption": "  我自己改的。\n第二段  ", "tags": ["#森林", "狼", " "]}).json()
    assert (got["caption"], got["tags"]) == ("我自己改的。\n第二段", ["森林", "狼"])
    assert hua.put("/api/v1/feed/posts/p-h1/caption", json={"caption": "只改文字"}).json()["tags"] == ["森林", "狼"]
    assert hua.put("/api/v1/feed/posts/p-h1/caption", json={"caption": "   "}).status_code == 422
    assert hua.put("/api/v1/feed/posts/p-m1/caption", json={"caption": "x"}).status_code == 404       # a friend's: read only
    assert lan.put("/api/v1/feed/posts/p-h1/caption", headers={"Authorization": f"Bearer {READ_TOKEN}"}, json={"caption": "x"}).status_code == 403
    assert next(p for p in ming.get("/api/v1/feed").json()["posts"] if p["id"] == "p-h1")["caption"] == "只改文字"


def test_posts_put_up_late_are_given_as_fresh_since_the_last_look(tmp_path):
    import sqlite3
    from datetime import datetime, timedelta, timezone
    lan, browser = site(tmp_path)
    ming, _ = person(lan, browser, "s-ming", "小明", ["m1"])
    stranger, _ = person(lan, browser, "s-zz", "路人", ["z1"])
    ming.get("/feed")
    first = ming.get("/api/v1/feed/fresh").json()
    assert first["posts"] == [] and first["now"]                           # a first look: nothing, only where to start
    z = lambda h: (datetime.now(timezone.utc) - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")
    conn = open_db(tmp_path / "f.db")
    for pid, played, up in (("old", 30, 29), ("late", 8, 0.01), ("long-ago", 300, 290)):
        conn.execute("INSERT INTO feed_posts (id, character_id, kind, started_at, ended_at, title, facts, caption, tags, state, created_at, updated_at, ready_at) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (pid, "m1", "diary", z(played), z(played - 1), pid, "{}", "…", "[]", "ready", z(up), z(up), z(up)))
    conn.commit()
    got = ming.get("/api/v1/feed/fresh", params={"since": z(1)}).json()
    assert [p["id"] for p in got["posts"]] == ["late"] and got["posts"][0]["ready_at"] and got["now"] > z(1)
    assert [p["id"] for p in ming.get("/api/v1/feed/fresh", params={"since": z(40)}).json()["posts"]] == ["late", "old"]
    assert ming.get("/api/v1/feed/fresh", params={"since": z(1), "character_id": "z1"}).json()["posts"] == []
    assert stranger.get("/api/v1/feed/fresh", params={"since": z(1)}).json()["posts"] == []      # not theirs to read
    slug = ming.put("/api/v1/feed/page", json={"open": True}).json()["path"].split("/")[-1]
    stranger.cookies.clear()
    assert [p["id"] for p in stranger.get(f"/api/v1/feed/public/{slug}/fresh", params={"since": z(1)}).json()["posts"]] == ["late"]


def test_a_token_reads_the_notices_of_the_account_bound_to_it_and_no_one_elses(tmp_path):
    lan, browser = site(tmp_path)
    ming, ming_token = person(lan, browser, "s-ming", "小明", ["m1"])
    hua, _ = person(lan, browser, "s-hua", "小華", ["h1"])
    ming.get("/feed")
    posts_for(tmp_path, "m1")
    befriend(ming, hua)
    hua.post("/api/v1/feed/posts/p-m1/roll")
    got = lan.get("/api/v1/feed/notices", headers={"Authorization": f"Bearer {ming_token}"}).json()
    assert [(x["kind"], x["who"]) for x in got["items"]] == [("roll", "小華")] and got["unread"] == 1
    # a person's token no account is bound to: nobody's notices
    lone = lan.post("/api/v1/admin/tokens", json={"label": "阿凱"}).json()["token"]
    upload(lan, lone, "k1")
    assert lan.get("/api/v1/feed/notices", headers={"Authorization": f"Bearer {lone}"}).json()["signed_in"] is False
    # the server's read-only token reads the feed but is no one's: no notices; a token cannot mark them seen (the browser does)
    assert lan.get("/api/v1/feed/notices", headers={"Authorization": f"Bearer {READ_TOKEN}"}).json()["signed_in"] is False
    assert lan.post("/api/v1/feed/notices/seen", headers={"Authorization": f"Bearer {ming_token}"}).status_code == 401
