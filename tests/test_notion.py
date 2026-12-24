"""The copy to Notion and what is read back from it, against a pretend Notion that keeps what it is sent."""
import itertools
import re

from fastapi.testclient import TestClient

from conftest import AUTH, READ_TOKEN, TOKEN

ROOT = "44058956d3fe80858879dd4a52c1cb24"
BOT = "b0" * 16


def dashed(nid):
    return f"{nid[:8]}-{nid[8:12]}-{nid[12:16]}-{nid[16:20]}-{nid[20:]}"


class FakeNotion:
    """Pages, databases and blocks by ID, answering the calls the sync makes; each change stamped with a time and who made it."""

    def __init__(self):
        self.ids = (f"{i:032x}" for i in itertools.count(1))
        self.tick = itertools.count(1)
        self.blocks = {ROOT: {"type": "page", "kids": [], "props": {}, "archived": False}}
        self.log = []

    def stamp(self, b, who=BOT):
        b["edited"] = f"2026-12-24T{next(self.tick):05d}"
        b["by"] = who

    def make(self, parent, kind, **data):
        nid = next(self.ids)
        self.blocks[nid] = b = {"type": kind, "kids": [], "archived": False, "parent": parent, **data}
        self.stamp(b)
        if parent in self.blocks and kind in ("child_page", "child_database", "block"):
            self.blocks[parent]["kids"].append(nid)
        return nid

    def kid(self, nid):
        b = self.blocks[nid]
        d = {"id": dashed(nid), "type": b["block"] if b["type"] == "block" else b["type"]}
        if b["type"] in ("child_page", "child_database"):
            d[b["type"]] = {"title": b["title"]}
        return d

    def __call__(self, method, path, body=None):
        from app.notion import NotionError
        self.log.append((method, path))
        p = path.split("?")[0]
        if p == "/users/me":
            return {"id": dashed(BOT)}
        if m := re.fullmatch(r"/blocks/([\w-]+)/children", p):
            nid = m[1].replace("-", "")
            if method == "GET":
                return {"results": [self.kid(k) for k in self.blocks[nid]["kids"] if not self.blocks[k]["archived"]], "has_more": False}
            for c in body["children"]:
                self.make(nid, "block", block=c["type"], data=c)
            return {}
        if method == "DELETE" and (m := re.fullmatch(r"/blocks/([\w-]+)", p)):
            self.blocks[m[1].replace("-", "")]["archived"] = True
            return {}
        if p == "/pages" and method == "POST":
            parent = body["parent"]
            if "database_id" in parent:
                nid = self.make(parent["database_id"], "row", props=dict(body["properties"]))
                self.blocks[parent["database_id"]]["rows"].append(nid)
            else:
                nid = self.make(parent["page_id"], "child_page", title=body["properties"]["title"]["title"][0]["text"]["content"], props={})
            for c in body.get("children", []):
                self.make(nid, "block", block=c["type"], data=c)
            return {"id": nid}
        if p == "/databases" and method == "POST":
            nid = self.make(body["parent"]["page_id"], "child_database", title=body["title"][0]["text"]["content"],
                            schema=dict(body["properties"]), rows=[])
            return {"id": nid}
        if m := re.fullmatch(r"/databases/(\w+)/query", p):
            since = ((body.get("filter") or {}).get("last_edited_time") or {}).get("on_or_after") or ""
            rows = [r for r in self.blocks[m[1]]["rows"] if not self.blocks[r]["archived"] and self.blocks[r]["edited"] >= since]
            return {"results": [{"id": dashed(r), "properties": self.blocks[r]["props"], "last_edited_time": self.blocks[r]["edited"],
                                 "last_edited_by": {"id": self.blocks[r]["by"]}} for r in rows], "has_more": False}
        if m := re.fullmatch(r"/databases/(\w+)", p):
            db = self.blocks[m[1]]
            if method == "PATCH":
                db["schema"].update(body["properties"])
            return {"properties": db["schema"]}
        if m := re.fullmatch(r"/pages/(\w+)", p):
            b = self.blocks.get(m[1])
            if not b:
                raise NotionError(404, "object_not_found", "nope")
            if b["archived"]:
                raise NotionError(400, "validation_error", "Can't edit block that is archived.")
            b["props"].update(body["properties"])
            self.stamp(b)
            return {"id": m[1]}
        raise AssertionError(f"unexpected call {method} {path}")

    # what a person (or another AI) does in Notion
    def db(self, title):
        return next(b for b in self.blocks.values() if b["type"] == "child_database" and b["title"] == title)

    def rows(self, title="背景知識"):
        return [self.blocks[r] for r in self.db(title)["rows"]]

    def edit(self, row, **values):
        from app.notion import props
        db = next(b for b in self.blocks.values() if b["type"] == "child_database" and any(self.blocks[r] is row for r in b["rows"]))
        row["props"].update(props(db["schema"], values))
        self.stamp(row, "someone")

    def add(self, title, **values):
        from app.notion import props
        db = self.db(title)
        nid = self.make("x", "row", props=props(db["schema"], values))
        self.blocks[nid]["by"] = "someone"
        db["rows"].append(nid)
        return self.blocks[nid]

    def text(self, block):
        return " ".join(t["text"]["content"] for k in block["kids"] if not self.blocks[k]["archived"]
                        for t in self.blocks[k]["data"][self.blocks[k]["block"]]["rich_text"])


def prop(row, name):
    from app.notion import plain
    return plain(row["props"][name])


def make(tmp_path, fake):
    from app.main import create_app
    app = create_app(str(tmp_path / "n.db"), TOKEN, READ_TOKEN, lore_fetch=lambda s, t: {
        "title": t, "url": f"https://warcraft.wiki.gg/wiki/{t}", "revision": 1, "revised_at": "2026-01-01T00:00:00Z",
        "text": "A mine."}, notion_client=fake, notion_page=f"https://www.notion.so/x-{ROOT}")
    return TestClient(app), app.state.notion


def by_title(fake, title="背景知識"):
    return {prop(r, next(k for k, v in r["props"].items() if "title" in v)): r for r in fake.rows(title)}


def test_sync_builds_the_parts_and_sends_only_what_changed(tmp_path):
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    page = client.post("/api/v1/lore/pages/fetch", json={"title": "Deadmines", "about": ["死亡礦坑"]}, headers=AUTH).json()
    a = client.put("/api/v1/lore/notes", json={"title": "死亡礦坑的由來", "text": "西部荒野底下的礦坑。\n\n迪菲亞兄弟會的老巢。",
                                                 "about": ["死亡礦坑", "迪菲亞, 兄弟會"], "sources": [f"page:{page['id']}"]},
                   headers=AUTH).json()
    b = client.put("/api/v1/lore/notes", json={"title": "冬幕節", "text": "冬天的節日。", "about": ["冬幕節"], "kind": "event",
                                                 "on": "2026-12"}, headers=AUTH).json()
    client.post(f"/api/v1/lore/notes/{a['id']}/confirm", headers=AUTH)

    assert client.get("/api/v1/notion").status_code == 401
    assert client.get("/api/v1/notion", headers={"Authorization": f"Bearer {READ_TOKEN}"}).status_code == 403
    report = notion["once"]()
    assert report, notion["state"]["last_error"]
    assert report["created"] == 2 and not report["errors"]
    assert [fake.blocks[k]["title"] for k in fake.blocks[ROOT]["kids"]] == ["說明與同步狀態", "世界知識", "虛擬居民", "虛擬玩家", "協作區"]
    collab = next(k for k in fake.blocks[ROOT]["kids"] if fake.blocks[k]["title"] == "協作區")
    assert [fake.blocks[k]["title"] for k in fake.blocks[collab]["kids"] if fake.blocks[k]["type"] != "block"] == \
        ["給協作者的說明", "工作單", "資料來源", "知識投稿"]
    guide = next(k for k in fake.blocks[collab]["kids"] if fake.blocks[k].get("title") == "給協作者的說明")
    assert "查核結果" in fake.text(fake.blocks[guide])
    assert "Wowhead（繁中）" in by_title(fake, "資料來源") and "驗證資料來源清單" in by_title(fake, "工作單")
    rows = by_title(fake)
    mine = rows["死亡礦坑的由來"]
    assert prop(mine, "狀態") == "已確認" and prop(mine, "確認者") == "站長" and prop(mine, "查核結果") == "未查核"
    assert prop(mine, "關於") == ["死亡礦坑", "迪菲亞， 兄弟會"]          # a comma is not allowed in an option
    assert prop(mine, "來源") == "Warcraft Wiki：Deadmines"
    assert "迪菲亞兄弟會的老巢" in fake.text(mine) and "CC BY-SA" in fake.text(mine)
    assert prop(rows["冬幕節"], "種類") == "活動" and prop(rows["冬幕節"], "日期") == "2026-12" and prop(rows["冬幕節"], "狀態") == "草稿"
    status = next(k for k in fake.blocks[ROOT]["kids"] if fake.blocks[k]["title"] == "說明與同步狀態")
    assert "共 2 筆" in fake.text(fake.blocks[status])

    # nothing changed: looked at, nothing written
    fake.log.clear()
    again = notion["once"]()
    assert (again["created"], again["updated"], again["removed"], again["checks"]) == (0, 0, 0, 0)
    assert all(m == "GET" or p.endswith("/query") for m, p in fake.log)
    assert len(fake.blocks[ROOT]["kids"]) == 5 and len(fake.rows()) == 2 and len(fake.rows("工作單")) == 4

    # a change on the server: that row's columns only, its text left as it was
    client.put("/api/v1/lore/notes", json={**{k: b[k] for k in ("id", "title", "text", "about")}, "kind": "basic"}, headers=AUTH)
    fake.log.clear()
    assert notion["once"]()["updated"] == 1
    assert not any(m == "DELETE" and p.split("/")[2].replace("-", "") in rows["冬幕節"]["kids"] for m, p in fake.log)
    assert prop(rows["冬幕節"], "種類") == "基本"

    # someone changes a server column in Notion: put back; the checker's columns are theirs
    fake.edit(rows["冬幕節"], 標題="亂改的標題", 查核說明="還在查")
    notion["once"]()
    assert prop(rows["冬幕節"], "標題") == "冬幕節" and prop(rows["冬幕節"], "查核說明") == "還在查"

    # removed on the server: kept in Notion, marked
    client.delete(f"/api/v1/lore/notes/{b['id']}", headers=AUTH)
    assert notion["once"]()["removed"] == 1
    assert prop(rows["冬幕節"], "狀態") == "已移除" and len(fake.rows()) == 2
    assert notion["once"]()["removed"] == 0

    # a row thrown away in Notion is made again; a column taken away is put back
    mine["archived"] = True
    del fake.db("背景知識")["schema"]["來源"]
    client.put("/api/v1/lore/notes", json={"id": a["id"], "title": "死亡礦坑的由來", "text": "改過了。", "about": ["死亡礦坑"]},
               headers=AUTH)
    assert notion["once"]()["created"] == 1
    assert "來源" in fake.db("背景知識")["schema"] and "改過了" in fake.text(fake.rows()[-1])


def test_a_check_confirms_or_holds_back_and_starts_again_when_the_text_changes(tmp_path):
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    note = client.put("/api/v1/lore/notes", json={"title": "阿庫麥爾", "text": "黑澗深淵深處的九頭蛇。", "about": ["阿庫麥爾"],
                                                    "sources": ["AI 自己的知識"]}, headers=AUTH).json()
    other = client.put("/api/v1/lore/notes", json={"title": "暮光領主克爾里斯", "text": "暮光之錘的領主。", "about": ["暮光領主克爾里斯"]},
                       headers=AUTH).json()
    notion["once"]()
    rows = by_title(fake)

    fake.edit(rows["阿庫麥爾"], 查核結果="正確", 查核依據="https://warcraft.wiki.gg/wiki/Aku'mai", 查核者="ChatGPT")
    fake.edit(rows["暮光領主克爾里斯"], 查核結果="需要修改", 查核說明="他是暮光之錘的祭司，不是領主", 建議改法="暮光之錘的高階祭司。", 查核者="ChatGPT")
    got = notion["once"]()
    assert got["checks"] == 2
    seen = {n["id"]: n for n in client.get("/api/v1/lore/notes", headers=AUTH).json()["items"]}
    assert seen[note["id"]]["status"] == "confirmed" and seen[note["id"]]["confirmed_by"] == ["ChatGPT"]
    assert seen[other["id"]]["status"] == "draft" and seen[other["id"]]["check"] == "fix"
    checks = client.get(f"/api/v1/lore/notes/{other['id']}/checks", headers=AUTH).json()["items"]
    assert checks[0]["result"] == "需要修改" and checks[0]["suggestion"] == "暮光之錘的高階祭司。" and checks[0]["note_version"] == 1
    assert prop(rows["阿庫麥爾"], "狀態") == "已確認" and prop(rows["阿庫麥爾"], "確認者") == "ChatGPT"
    assert "需要修改" in prop(rows["暮光領主克爾里斯"], "查核紀錄")

    # the same answer read again is not a new check
    assert notion["once"]()["checks"] == 0

    # the owner confirms as well: both named
    client.post(f"/api/v1/lore/notes/{note['id']}/confirm", headers=AUTH)
    assert client.get(f"/api/v1/lore/notes/{note['id']}/history", headers=AUTH).json()["note"]["confirmed_by"] == ["站長", "ChatGPT"]

    # put right on the server: a new draft, no longer held back; the check in Notion starts again
    client.put("/api/v1/lore/notes", json={"id": other["id"], "title": "暮光領主克爾里斯", "text": "暮光之錘的高階祭司。",
                                            "about": ["暮光領主克爾里斯"]}, headers=AUTH)
    got = notion["once"]()
    assert got["checks_reset"] == 1
    r = rows["暮光領主克爾里斯"]
    assert prop(r, "查核結果") == "未查核" and prop(r, "查核說明") == "" and prop(r, "版本") == 2
    assert client.get(f"/api/v1/lore/notes/{other['id']}/history", headers=AUTH).json()["note"]["check"] is None
    assert notion["once"]()["checks"] == 0                        # its own reset is not read as a check


def test_a_held_back_note_is_not_told(tmp_path):
    from app import lore, narration
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    n = client.put("/api/v1/lore/notes", json={"title": "x", "text": "錯的內容", "about": ["艾爾文森林"]}, headers=AUTH).json()
    import sqlite3
    conn = sqlite3.connect(str(tmp_path / "n.db"))
    conn.row_factory = sqlite3.Row
    with conn:
        lore.check(conn, n["id"], "有疑問", "不確定", checker="某 AI")
    got = lore.about(conn, ["艾爾文森林"])["notes"]
    assert got[0]["check"] == "doubt"
    src = open(narration.__file__, encoding="utf-8").read()
    assert 'if n.get("check"):' in src


def test_a_submission_becomes_a_draft_or_is_turned_back(tmp_path):
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    notion["once"]()
    good = fake.add("知識投稿", 標題="聖蛇米洛斯", 內容="沉沒之城的首領之一。", 關於=["聖蛇米洛斯", "沉沒之城"], 類型="首領",
                    誰會知道="在地", 永恆="永恆新增", 來源說明="遊戲內台詞", 來源網址="https://example.org/mylos", 投稿者="ChatGPT", 送出=True)
    unsent = fake.add("知識投稿", 標題="還沒寫完", 內容="…", 來源說明="x")
    bare = fake.add("知識投稿", 標題="沒有來源", 內容="一些內容", 送出=True)
    got = notion["once"]()
    assert got["submissions"] == 1 and got["turned_back"] == 1
    assert prop(good, "處理狀態") == "已收成草稿" and prop(good, "伺服器筆記ID")
    assert prop(bare, "處理狀態") == "退回" and "沒有來源" in prop(bare, "處理說明")
    assert "處理狀態" not in unsent["props"] or not prop(unsent, "處理狀態")
    made = client.get(f"/api/v1/lore/notes/{prop(good, '伺服器筆記ID')}/history", headers=AUTH).json()["note"]
    assert made["status"] == "draft" and made["written_by"] == "ChatGPT" and made["about"] == ["聖蛇米洛斯", "沉沒之城"]
    assert made["sources"] == ["遊戲內台詞 https://example.org/mylos"]
    assert prop(by_title(fake)["聖蛇米洛斯"], "寫的人") == "ChatGPT"     # and it is in 背景知識 by the same round

    # read again: not taken twice; put right and asked again: taken
    assert notion["once"]()["submissions"] == 0
    fake.edit(bare, 來源說明="遊戲內任務文字", 處理狀態="待處理")
    assert notion["once"]()["submissions"] == 1
    import sqlite3
    kept = sqlite3.connect(str(tmp_path / "n.db")).execute("SELECT COUNT(*) FROM notion_rows WHERE db='submissions'").fetchone()[0]
    assert kept == 3


def test_sync_is_off_without_settings(client):
    got = client.get("/api/v1/notion", headers=AUTH).json()
    assert got["enabled"] is False and got["why_not"]
    assert client.post("/api/v1/notion/sync", headers=AUTH).json()["started"] is False


def test_client_waits_between_calls_and_when_told_to():
    from app.notion import Client, NotionError
    slept, now = [], [0.0]
    answers = iter([(429, {"Retry-After": "7"}, {}), (200, {}, {"ok": 1}), (200, {}, {"ok": 2}),
                    (400, {}, {"code": "validation_error", "message": "bad"})])
    seen = []

    def send(method, url, headers, body):
        seen.append(headers["Authorization"])
        return next(answers)

    def sleep(s):
        slept.append(s)
        now[0] += s
    c = Client("ntn_x", gap=3, send=send, sleep=sleep, clock=lambda: now[0])
    assert c("GET", "/users/me") == {"ok": 1}
    assert c("GET", "/users/me") == {"ok": 2}
    assert slept == [7, 3]                          # the wait Notion asked for (longer than the gap), then the gap
    try:
        c("GET", "/x")
        raise AssertionError("an error should be raised")
    except NotionError as e:
        assert e.status == 400 and e.code == "validation_error"
    assert set(seen) == {"Bearer ntn_x"}


def test_page_id_from_a_link():
    from app.notion import page_id
    assert page_id("https://www.notion.so/me/44058956d3fe80858879dd4a52c1cb24?pvs=4") == ROOT
    assert page_id("44058956-d3fe-8085-8879-dd4a52c1cb24") == ROOT
    assert page_id("") is None
