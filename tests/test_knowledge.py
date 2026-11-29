"""The AI's notebook: notes and pictures kept across conversations, who may read and change them."""
import base64
import io

from conftest import READ_TOKEN, TOKEN
from test_auth import signed_in, upload


def bearer(t):
    return {"Authorization": f"Bearer {t}"}


def picture(fmt="PNG", size=(200, 100), color=(40, 120, 200)):
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, fmt)
    return out.getvalue()


def account(tmp_path):
    """A person with two characters, signed in and bound, with a voice token, plus someone else."""
    web = signed_in(tmp_path)
    mine = web.post("/api/v1/admin/tokens", json={"label": "小明"}).json()["token"]
    other = web.post("/api/v1/admin/tokens", json={"label": "別人"}).json()["token"]
    for cid in ("char-a", "char-b"):
        upload(web, mine, cid)
    upload(web, other, "char-x")
    web.post("/api/v1/me/link", json={"token": mine})
    made = web.post("/api/v1/me/voice-tokens", json={"label": "ChatGPT", "characters": None}).json()
    return web, mine, other, made["made"], made["voice"][0]["id"]


def test_notes_are_kept_changed_with_their_versions_archived_and_brought_back(tmp_path):
    web, mine, _, _, _ = account(tmp_path)
    S = bearer(mine)
    k = web.post("/api/v1/knowledge", headers=S, json={
        "title": "死亡礦坑入口的木橋", "kind": "landmark", "summary": "入口附近的小木橋", "body": "從月溪鎮往南，過了小木橋右轉。",
        "tags": ["死亡礦坑", "導航", "死亡礦坑"], "scope": "world", "status": "experience",
        "refs": [{"type": "instance", "id": "36"}],
        "place": {"system": "map", "ui_map": 1415, "x": 41.213, "y": 79.27, "facing": 265, "source": "ai_screenshot"}}).json()
    assert k["id"].startswith("k_") and k["version"] == 1 and k["tags"] == ["死亡礦坑", "導航"]
    assert k["created_by"] == "同步權杖" and k["place"]["z"] is None and k["place"]["floor"] is None
    # a way to it, pointing at it: it shows up as linked from the landmark
    route = web.post("/api/v1/knowledge", headers=S, json={
        "title": "大木橋那條是死路", "kind": "route", "status": "confirmed", "refs": [{"type": "knowledge", "id": k["id"]}],
        "extra": {"from": k["id"], "dead_end": True, "walked": True}}).json()
    assert web.get(f"/api/v1/knowledge/{k['id']}", headers=S).json()["linked_from"] == [
        {"id": route["id"], "title": "大木橋那條是死路", "kind": "route"}]
    # searching: two Chinese characters are enough; refs, kinds, tags and statuses narrow it
    found = lambda **q: [x["id"] for x in web.get("/api/v1/knowledge", headers=S, params=q).json()["items"]]  # noqa: E731
    assert found(q="木橋") == [route["id"], k["id"]] and found(q="右轉") == [k["id"]]
    assert found(ref="instance:36") == [k["id"]] and found(kind="route") == [route["id"]] and found(tag="導航") == [k["id"]]
    assert found(status="confirmed,refuted") == [route["id"]] and found(q="木橋 右轉") == [k["id"]]
    hit = web.get("/api/v1/knowledge", headers=S, params={"q": "右轉"}).json()["items"][0]
    assert "body" not in hit and "右轉" in hit["snippet"]
    # changing it needs the version read: a change made in between (another conversation) is refused
    changed = web.patch(f"/api/v1/knowledge/{k['id']}", headers=S, json={"version": 1, "status": "confirmed", "note": "玩家確認"}).json()
    assert changed["version"] == 2 and changed["status"] == "confirmed" and changed["title"] == "死亡礦坑入口的木橋"
    late = web.patch(f"/api/v1/knowledge/{k['id']}", headers=S, json={"version": 1, "title": "x"})
    assert late.status_code == 409 and late.json()["detail"]["current_version"] == 2
    # put away when wrong, never deleted; brought back; an old version restored as a new one
    web.post(f"/api/v1/knowledge/{k['id']}/archive", headers=S, json={"reason": "位置不準"})
    assert found(q="右轉") == [] and found(q="右轉", archived="true") == [k["id"]]
    back = web.post(f"/api/v1/knowledge/{k['id']}/restore", headers=S).json()
    assert back["archived"] is False and found(q="右轉") == [k["id"]]
    old = web.post(f"/api/v1/knowledge/{k['id']}/revert", headers=S, json={"version": back["version"], "to": 1}).json()
    assert old["status"] == "experience" and old["version"] == 5
    history = web.get(f"/api/v1/knowledge/{k['id']}/history", headers=S).json()["versions"]
    assert [v["version"] for v in history] == [5, 4, 3, 2, 1]
    assert [v["note"] for v in history] == ["reverted to version 1", "restored", "archived: 位置不準", "玩家確認", "created"]
    assert history[3]["data"]["status"] == "confirmed"
    # what cannot be kept: a percent position out of range, a dungeon position without its map
    bad = [{"system": "map", "ui_map": 1415, "x": 141, "y": 2}, {"system": "world", "x": -50.1, "y": -370.2},
           {"system": "map", "x": 1, "y": 2}]
    for place in bad:
        assert web.post("/api/v1/knowledge", headers=S, json={"title": "x", "place": place}).status_code == 422, place
    world = web.post("/api/v1/knowledge", headers=S, json={"title": "礦坑裡的岔路", "kind": "landmark",
                     "place": {"system": "world", "game_map": 36, "x": -52.7, "y": -368.0, "source": "combat_log"}}).json()
    assert world["place"]["game_map"] == 36 and world["place"]["ui_map"] is None
    assert web.post("/api/v1/knowledge", headers=S, json={"title": "x", "scope": "character"}).status_code == 422
    assert web.post("/api/v1/knowledge", headers=S, json={"title": "x", "scope": "character", "character_id": "char-x"}).status_code == 403
    export = web.get("/api/v1/knowledge/export", headers=S).json()
    assert len(export["knowledge"]) == 3


def test_who_may_read_and_write_the_notebook(tmp_path):
    web, mine, other, voice, voice_id = account(tmp_path)
    k = web.post("/api/v1/knowledge", headers=bearer(mine), json={"title": "喜歡先做採礦"}).json()
    V = bearer(voice)
    # the account's voice token reads the same notebook, and writes only once allowed
    assert web.get(f"/api/v1/knowledge/{k['id']}", headers=V).json()["title"] == "喜歡先做採礦"
    refused = web.post("/api/v1/knowledge", headers=V, json={"title": "x"})
    assert refused.status_code == 403 and refused.json()["detail"]["error"] == "read_only"
    tokens = web.post("/api/v1/me/tokens/notes", json={"id": voice_id, "on": True}).json()
    assert tokens["voice"][0]["notes"] is True
    made = web.post("/api/v1/knowledge", headers=V, json={"title": "目標：先到 30 級"}).json()
    assert made["created_by"] == "語音權杖「ChatGPT」"
    web.post("/api/v1/me/tokens/notes", json={"id": voice_id, "on": False})
    assert web.patch(f"/api/v1/knowledge/{made['id']}", headers=V, json={"version": 1, "title": "y"}).status_code == 403
    # a signed-in browser reads it
    assert len(web.get("/api/v1/knowledge").json()["items"]) == 2
    # someone else's notebook is apart; a sharing link has none; the server's tokens have their own
    assert web.get(f"/api/v1/knowledge/{k['id']}", headers=bearer(other)).status_code == 404
    assert web.get("/api/v1/knowledge", headers=bearer(other)).json()["total"] == 0
    share = web.post("/api/v1/me/tokens", json={"label": "朋友"}).json()["made"]
    assert web.get("/api/v1/knowledge", headers=bearer(share)).status_code == 403
    assert web.post("/api/v1/knowledge", headers=bearer(READ_TOKEN), json={"title": "x"}).status_code == 403
    assert web.post("/api/v1/knowledge", headers=bearer(TOKEN), json={"title": "伺服器的筆記"}).status_code == 200
    assert web.get("/api/v1/knowledge", headers=bearer(mine)).json()["total"] == 2
    assert web.get("/api/v1/knowledge").status_code == 200 and web.get(
        "/api/v1/knowledge", headers=bearer("nonsense")).status_code == 403


def test_pictures_uploaded_kept_from_screenshots_and_made_by_the_server(tmp_path):
    from PIL import Image
    web, mine, other, _, _ = account(tmp_path)
    S = bearer(mine)
    png = picture()
    up = web.post("/api/v1/images", headers=S, json={"data_base64": "data:image/png;base64," + base64.b64encode(png).decode(),
                                                     "title": "AI 畫的導航圖", "source": "ai_generated", "tags": ["導航"]}).json()
    assert up["id"].startswith("img_") and (up["width"], up["height"], up["mime"], up["bytes"]) == (200, 100, "image/png", len(png))
    import hashlib
    assert up["sha256"] == hashlib.sha256(png).hexdigest()
    again = web.post("/api/v1/images", headers=S, json={"data_base64": base64.b64encode(png).decode()}).json()
    assert again["id"] == up["id"] and again["duplicate"] is True
    assert web.get(up["file"], headers=S).content == png
    assert web.post("/api/v1/images", headers=S, json={"data_base64": base64.b64encode(b"not a picture").decode()}).status_code == 400
    # the player's screenshots: the sync program keeps the newest one only, except one the notebook uses
    web.put("/api/v1/sync-settings", headers=S, json={"upload_screenshots": True, "keep_screenshots": 1})
    jpeg = picture("JPEG", (320, 180), (90, 60, 30))
    for n, shot in enumerate(("WoWScrnShot_112926_163612", "WoWScrnShot_112926_163615")):
        r = web.put(f"/api/v1/screenshots/{shot}", headers=S, content=jpeg, params={
            "character_id": "char-a", "taken_at": f"2026-11-29T08:36:1{n}+00:00", "width": 320, "height": 180})
        assert r.status_code == 200
        if n == 0:
            kept = web.post("/api/v1/images/from-screenshot", headers=S, json={"screenshot_id": shot, "title": "小木橋"}).json()
    assert kept["source"] == "screenshot" and kept["title"] == "小木橋"
    shots = [s["id"] for s in web.get("/api/v1/screenshots", headers=S).json()["items"]]
    assert set(shots) == {"WoWScrnShot_112926_163612", "WoWScrnShot_112926_163615"}      # the used one stayed
    assert web.get(kept["file"], headers=S).content == jpeg
    # a note naming a screenshot directly gets it as a picture (and keeps it)
    note = web.post("/api/v1/knowledge", headers=S, json={"title": "關鍵地標", "image_ids": ["WoWScrnShot_112926_163615", up["id"]]}).json()
    assert [i["source"] for i in note["images"]] == ["screenshot", "ai_generated"]
    assert web.post("/api/v1/knowledge", headers=bearer(other), json={"title": "x", "image_ids": [up["id"]]}).status_code == 404
    assert web.post("/api/v1/images/from-screenshot", headers=bearer(other), json={"screenshot_id": "WoWScrnShot_112926_163615"}).status_code == 404
    # the server makes new pictures: two stitched, cropped, drawn on; the originals stay as they were
    made = web.post("/api/v1/images/process", headers=S, json={
        "source_ids": [kept["id"], "WoWScrnShot_112926_163615"], "layout": "horizontal", "gap": 10,
        "ops": [{"op": "crop", "x": 0, "y": 0, "w": 500, "h": 150},
                {"op": "arrow", "points": [[20, 20], [200, 100]], "color": "yellow"},
                {"op": "marker", "x": 300, "y": 60, "text": "傳送門"},
                {"op": "line", "points": [[0, 140], [250, 140], [400, 100]], "dashed": True},
                {"op": "rect", "x": 10, "y": 10, "w": 40, "h": 30}, {"op": "circle", "x": 100, "y": 50, "r": 20},
                {"op": "text", "x": 10, "y": 110, "text": "往南走", "size": 24, "color": "#00ff00"}],
        "title": "入口路線"}).json()
    assert (made["width"], made["height"], made["source"], made["origin_id"]) == (500, 150, "processed", kept["id"])
    assert made["recipe"]["source_ids"] == [kept["id"], note["images"][0]["id"]]
    pic = Image.open(io.BytesIO(web.get(made["file"], headers=S).content))
    assert pic.size == (500, 150) and pic.getpixel((150, 77))[:3] != (90, 60, 30)        # the arrow went over it
    assert web.get(kept["file"], headers=S).content == jpeg
    small = Image.open(io.BytesIO(web.get(made["file"], headers=S, params={"max_width": 100}).content))
    assert small.size == (100, 30)
    frac = web.post("/api/v1/images/process", headers=S, json={"source_ids": [up["id"]], "units": "fraction",
                                                              "ops": [{"op": "crop", "x": 0.5, "y": 0, "w": 0.5, "h": 1}]}).json()
    assert (frac["width"], frac["height"], frac["mime"]) == (100, 100, "image/png")
    for ops in ([{"op": "crop", "x": 0, "y": 0}], [{"op": "arrow", "points": [[0, 0]]}], [{"op": "text", "x": 1, "y": 1}],
                [{"op": "circle", "x": 1, "y": 1, "color": "notacolour"}]):
        assert web.post("/api/v1/images/process", headers=S, json={"source_ids": [up["id"]], "ops": ops}).status_code == 422, ops
    # listing and details: which notes use a picture; archived ones leave the list
    info = web.get(f"/api/v1/images/{up['id']}", headers=S).json()
    assert info["knowledge"] == [{"id": note["id"], "title": "關鍵地標"}]
    assert {i["id"] for i in web.get("/api/v1/images", headers=S, params={"knowledge_id": note["id"]}).json()["items"]} == \
        {up["id"], note["images"][0]["id"]}
    web.patch(f"/api/v1/images/{up['id']}", headers=S, json={"archived": True, "description": "舊的"})
    listed = [i["id"] for i in web.get("/api/v1/images", headers=S).json()["items"]]
    assert up["id"] not in listed and made["id"] in listed
    assert web.get("/api/v1/images", headers=bearer(other)).json()["total"] == 0


def test_the_notebook_is_its_own_part_of_the_api_description(client):
    spec = client.get("/openapi.json").json()
    assert spec["paths"]["/api/v1/knowledge"]["post"]["tags"] == ["知識庫 Knowledge"]
    assert spec["paths"]["/api/v1/images/process"]["post"]["tags"] == ["知識庫 Knowledge"]
    assert spec["paths"]["/api/v1/knowledge"]["get"]["tags"] == ["知識庫 Knowledge"]
    assert "/knowledge" in spec["info"]["description"]
