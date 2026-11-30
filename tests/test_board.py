"""The whiteboard: boards an AI shows the player, who may change them, pins, limits and clean-up."""
import base64
import io

from conftest import READ_TOKEN, TOKEN
from test_knowledge import account, bearer, picture

B = "/api/v1/boards"


def test_the_ai_puts_things_on_a_board_and_the_player_sees_them(tmp_path):
    web, mine, _, voice, vid = account(tmp_path)
    V = bearer(voice)
    # a voice token looks, but changes nothing until its maker allows it
    assert web.get(B + "/current", headers=V).json()["board"] is None
    no = web.post(B, headers=V, json={"title": "路線"})
    assert no.status_code == 403 and no.json()["detail"]["error"] == "read_only"
    assert web.post("/api/v1/me/tokens/board", json={"id": vid, "on": True}).json()["voice"][0]["board"] is True
    v0 = web.get(B, headers=V).json()["version"]
    b = web.post(B, headers=V, json={"title": "去米奈希爾港"}).json()
    assert b["on_show"] and b["blocks"] == [] and b["created_by"].startswith("AI（語音權杖")
    # a marked map by its address, an uploaded picture, text and a table
    m = web.post(f"{B}/current/blocks", headers=V, json={
        "type": "image", "title": "濕地", "src": "/api/v1/world/map/marked?map_id=1437&marker=56.3,40.5"}).json()
    assert m["image_url"] == "/api/v1/world/map/marked?map_id=1437&marker=56.3,40.5" and m["width"] == "full"
    up = web.post(B + "/images", headers=V, json={"data": "data:image/png;base64," + base64.b64encode(picture()).decode()}).json()
    assert up["id"].startswith("bi_") and (up["width"], up["height"]) == (200, 100)
    assert web.get(up["file"], headers=V).content == picture()
    p = web.post(f"{B}/{b['id']}/blocks", headers=V, json={"type": "image", "image_id": up["id"], "text": "截圖",
                                                            "width": "half", "position": 0}).json()
    t = web.post(f"{B}/current/blocks", headers=V, json={"type": "markdown", "title": "怎麼走", "text": "1. 往西\n2. **過橋**"}).json()
    tb = web.post(f"{B}/current/blocks", headers=V, json={"type": "table", "table": {
        "columns": ["地點", "座標"], "rows": [["港口", 10.5], ["橋", None, "多的"]]}}).json()
    assert tb["table"] == {"columns": ["地點", "座標"], "rows": [["港口", 10.5], ["橋", ""]]}
    cur = web.get(B + "/current").json()           # the player's page, signed in
    assert cur["can_write"] and cur["can_pin"] and cur["version"] > v0
    assert [x["id"] for x in cur["board"]["blocks"]] == [p["id"], m["id"], t["id"], tb["id"]]
    # changing one leaves the rest; a stale version is refused with the block as it is now
    ch = web.patch(f"{B}/blocks/{t['id']}", headers=V, json={"text": "往西走", "version": 1}).json()
    assert ch["version"] == 2 and ch["title"] == "怎麼走" and ch["text"] == "往西走"
    late = web.patch(f"{B}/blocks/{t['id']}", headers=V, json={"text": "x", "version": 1})
    assert late.status_code == 409 and late.json()["detail"]["block"]["version"] == 2
    # order and widths; focus brings a block up full screen
    web.post(f"{B}/current/layout", headers=V, json={"order": [t["id"], m["id"]], "widths": {m["id"]: "third"}})
    order = web.get(B + "/current", headers=V).json()["board"]["blocks"]
    assert [x["id"] for x in order] == [t["id"], m["id"], p["id"], tb["id"]] and order[1]["width"] == "third"
    f = web.post(B + "/focus", headers=V, json={"block_id": m["id"]}).json()
    assert f["focus_block_id"] == m["id"] and f["fullscreen"] is True
    assert web.post(B + "/focus", headers=V, json={"block_id": None}).json()["focus_block_id"] is None
    # a new subject: a new board on show, the old one kept; switching back
    b2 = web.post(B, headers=V, json={"title": "裝備"}).json()
    lst = web.get(B, headers=V).json()
    assert lst["current_board_id"] == b2["id"] and [x["id"] for x in lst["boards"]] == [b2["id"], b["id"]]
    assert web.post(f"{B}/{b['id']}/show", headers=V).json()["on_show"] is True
    # removing one block, then clearing
    assert web.delete(f"{B}/blocks/{tb['id']}", headers=V).json()["deleted"] == tb["id"]
    assert len(web.get(B + "/current", headers=V).json()["board"]["blocks"]) == 3


def test_pinned_things_are_the_players(tmp_path):
    web, mine, _, voice, vid = account(tmp_path)
    V = bearer(voice)
    web.post("/api/v1/me/tokens/board", json={"id": vid, "on": True})
    b = web.post(B, headers=V, json={"title": "重要"}).json()
    k = web.post(f"{B}/current/blocks", headers=V, json={"type": "markdown", "text": "別刪"}).json()
    other = web.post(f"{B}/current/blocks", headers=V, json={"type": "markdown", "text": "可以刪"}).json()
    assert web.post(f"{B}/current/blocks", headers=V, json={"type": "markdown", "text": "x", "pinned": True}).status_code == 403
    assert web.patch(f"{B}/blocks/{k['id']}", headers=V, json={"pinned": True}).status_code == 403
    # the player pins on the page (the sign-in cookie)
    assert web.patch(f"{B}/blocks/{k['id']}", json={"pinned": True}).json()["pinned"] is True
    assert web.patch(f"{B}/blocks/{k['id']}", headers=V, json={"text": "改"}).status_code == 403
    assert web.delete(f"{B}/blocks/{k['id']}", headers=V).status_code == 403
    cleared = web.post(f"{B}/{b['id']}/clear", headers=V).json()
    assert cleared["removed"] == 1 and [x["id"] for x in cleared["blocks"]] == [k["id"]]
    assert other["id"] not in [x["id"] for x in cleared["blocks"]]
    # a pinned board cannot be removed by the AI
    web.patch(f"{B}/{b['id']}", json={"pinned": True})
    assert web.delete(f"{B}/{b['id']}", headers=V).status_code == 403
    assert web.delete(f"{B}/{b['id']}").json()["deleted"] == b["id"]
    # a form on another site cannot use the cookie
    assert web.post(B, json={"title": "x"}, headers={"Origin": "https://evil.example"}).status_code == 403


def test_limits_and_who_has_a_board(tmp_path):
    web, mine, other, voice, vid = account(tmp_path)
    S = bearer(mine)                                   # a sync token writes
    first = web.post(B, headers=S, json={"title": "最早"}).json()
    web.patch(f"{B}/{first['id']}", json={"pinned": True})
    second = web.post(B, headers=S, json={"title": "第二"}).json()
    for i in range(18):
        web.post(B, headers=S, json={"title": f"板 {i}"})
    assert len(web.get(B, headers=S).json()["boards"]) == 20
    made = web.post(B, headers=S, json={"title": "第 21"}).json()      # the oldest unpinned one makes room
    assert made["removed"] == {"id": second["id"], "title": "第二"}
    ids = [x["id"] for x in web.get(B, headers=S).json()["boards"]]
    assert len(ids) == 20 and first["id"] in ids and second["id"] not in ids
    for i in range(20):
        assert web.post(f"{B}/current/blocks", headers=S, json={"type": "markdown", "text": str(i)}).status_code == 200
    full = web.post(f"{B}/current/blocks", headers=S, json={"type": "markdown", "text": "21"})
    assert full.status_code == 409 and full.json()["detail"]["error"] == "board_full"
    # bad blocks
    bad = [{"type": "image"}, {"type": "image", "src": "https://evil.example/x.png"}, {"type": "image", "src": "//evil/x"},
           {"type": "image", "image_id": "bi_000000000000"}, {"type": "markdown", "text": " "}, {"type": "table"}]
    b2 = web.post(B, headers=S, json={"title": "空"}).json()
    for body in bad:
        assert web.post(f"{B}/{b2['id']}/blocks", headers=S, json=body).status_code in (404, 422), body
    assert web.post(B + "/images", headers=S, json={"data": base64.b64encode(b"not a picture").decode()}).status_code == 422
    # someone else's board is not reachable; sharing and read-only server tokens
    assert web.get(f"{B}/{b2['id']}", headers=bearer(other)).status_code == 404
    assert web.post(B, headers=bearer(READ_TOKEN), json={"title": "x"}).status_code == 403
    assert web.post(B, headers=bearer(TOKEN), json={"title": "x"}).status_code == 200


def test_old_boards_go_after_thirty_days(tmp_path):
    web, mine, _, _, _ = account(tmp_path)
    S = bearer(mine)
    old = web.post(B, headers=S, json={"title": "舊"}).json()
    up = web.post(B + "/images", headers=S, json={"data": base64.b64encode(picture("JPEG")).decode()}).json()
    web.post(f"{B}/current/blocks", headers=S, json={"type": "image", "image_id": up["id"]})
    new = web.post(B, headers=S, json={"title": "新"}).json()
    import sqlite3
    db = sqlite3.connect(str(tmp_path / "b.db"))
    db.execute("UPDATE boards SET updated_at='2020-01-01T00:00:00Z' WHERE id=?", (old["id"],))
    db.execute("UPDATE board_images SET created_at='2020-01-01T00:00:00Z'")
    db.commit()
    db.close()
    boards = web.get(B, headers=S).json()["boards"]
    assert [x["id"] for x in boards] == [new["id"]]
    assert web.get(up["file"], headers=S).status_code == 404


def test_the_page_and_the_docs(client):
    page = client.get("/board")
    assert page.status_code == 200 and "AI 白板" in page.text
    spec = client.get("/openapi.json").json()
    assert {"/api/v1/boards", "/api/v1/boards/current", "/api/v1/boards/{board_id}/blocks",
            "/api/v1/boards/blocks/{block_id}", "/api/v1/boards/focus", "/api/v1/boards/images"} <= set(spec["paths"])
    assert spec["paths"]["/api/v1/boards"]["get"]["tags"] == ["白板 Whiteboard"]
    assert "whiteboard" in spec["info"]["description"]
