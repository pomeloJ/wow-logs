"""The copy to Notion and what is read back from it, against a pretend Notion that keeps what it is sent."""
import copy
import itertools
import json
import re

from fastapi.testclient import TestClient

from conftest import AUTH, READ_TOKEN, TOKEN, open_db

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
        self.bodies = []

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
        self.bodies.append((method, path, body))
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
                            schema=copy.deepcopy(body["properties"]), rows=[])
            return {"id": nid}
        if m := re.fullmatch(r"/databases/(\w+)/query", p):
            since = ((body.get("filter") or {}).get("last_edited_time") or {}).get("on_or_after") or ""
            rows = [r for r in self.blocks[m[1]]["rows"] if not self.blocks[r]["archived"] and self.blocks[r]["edited"] >= since]
            return {"results": [{"id": dashed(r), "properties": self.blocks[r]["props"], "last_edited_time": self.blocks[r]["edited"],
                                 "last_edited_by": {"id": self.blocks[r]["by"]}} for r in rows], "has_more": False}
        if m := re.fullmatch(r"/databases/(\w+)", p):
            db = self.blocks[m[1]]
            if method == "PATCH":
                db["schema"].update(copy.deepcopy(body["properties"]))
            return {"properties": db["schema"]}
        if m := re.fullmatch(r"/pages/(\w+)", p):
            b = self.blocks.get(m[1])
            if not b:
                raise NotionError(404, "object_not_found", "nope")
            if method == "GET":
                return {"id": dashed(m[1]), "properties": b["props"]}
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
    assert len(fake.blocks[ROOT]["kids"]) == 5 and len(fake.rows()) == 2 and len(fake.rows("工作單")) == 7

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


def test_a_check_of_a_version_since_rewritten_is_not_taken_for_the_new_one(tmp_path):
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    note = client.put("/api/v1/lore/notes", json={"title": "提里斯法的大鐘", "text": "洛丹倫廢墟的大鐘。", "about": ["提里斯法林地"]},
                      headers=AUTH).json()
    notion["once"]()
    row = by_title(fake)["提里斯法的大鐘"]
    # rewritten on the server; before the new text reaches Notion, the old one is checked there
    client.put("/api/v1/lore/notes", json={"id": note["id"], "title": "提里斯法的大鐘", "text": "羅德隆廢墟的大鐘。",
                                            "about": ["提里斯法林地"]}, headers=AUTH)
    fake.edit(row, 查核結果="正確", 查核者="阿黑欸")
    got = notion["once"]()
    assert got["checks"] == 0 and got["checks_outdated"] == 1
    seen = client.get(f"/api/v1/lore/notes/{note['id']}/history", headers=AUTH).json()["note"]
    assert seen["status"] == "draft" and seen["version"] == 2
    assert prop(row, "版本") == 2 and prop(row, "查核結果") == "未查核" and "羅德隆廢墟" in fake.text(row)
    assert notion["once"]()["checks"] == 0
    fake.edit(row, 查核結果="正確", 查核者="阿黑欸")                  # checked again, on the text as it is now
    assert notion["once"]()["checks"] == 1
    assert client.get(f"/api/v1/lore/notes/{note['id']}/history", headers=AUTH).json()["note"]["status"] == "confirmed"


def test_notes_not_in_notion_yet_are_sent_before_changed_ones(tmp_path):
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    old = client.put("/api/v1/lore/notes", json={"title": "舊的", "text": "原本的內容。", "about": ["艾爾文森林"]}, headers=AUTH).json()
    notion["once"]()
    client.put("/api/v1/lore/notes", json={"id": old["id"], "title": "舊的", "text": "改過的內容。", "about": ["艾爾文森林"]}, headers=AUTH)
    client.put("/api/v1/lore/notes", json={"title": "新的", "text": "新寫的內容。", "about": ["艾爾文森林"]}, headers=AUTH)
    fake.bodies.clear()
    got = notion["once"]()
    assert got["created"] == 1 and got["updated"] == 1
    said = [(m, json.dumps(b, ensure_ascii=False)) for m, p, b in fake.bodies if b]
    made = next(i for i, (m, b) in enumerate(said) if m == "POST" and "新的" in b)
    patched = next(i for i, (m, b) in enumerate(said) if m == "PATCH" and "舊的" in b)
    assert made < patched


def test_a_round_updates_so_many_changed_notes_and_leaves_the_rest_for_the_next(tmp_path, monkeypatch):
    from app import notion as _n
    monkeypatch.setattr(_n, "LORE_CHANGED", 2)
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    notes = [client.put("/api/v1/lore/notes", json={"title": f"第{i}則", "text": "原本的內容。", "about": ["艾爾文森林"]},
                        headers=AUTH).json() for i in range(3)]
    notion["once"]()
    for n in notes:
        client.put("/api/v1/lore/notes", json={"id": n["id"], "title": n["title"], "text": "改過的內容。", "about": ["艾爾文森林"]},
                   headers=AUTH)
    client.put("/api/v1/lore/notes", json={"title": "新的", "text": "新寫的內容。", "about": ["艾爾文森林"]}, headers=AUTH)
    got = notion["once"]()
    assert (got["created"], got["updated"], got["lore_left"]) == (1, 2, 1)
    got = notion["once"]()
    assert (got["created"], got["updated"], got.get("lore_left", 0)) == (0, 1, 0)
    assert all("改過的內容" in fake.text(r) for t, r in by_title(fake).items() if t != "新的")


def test_a_change_of_sources_only_keeps_the_note_as_checked(tmp_path):
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    body = {"title": "阿庫麥爾", "text": "黑暗深淵深處的九頭蛇。", "about": ["阿庫麥爾"], "sources": ["人工查閱 Warcraft Wiki https://warcraft.wiki.gg/wiki/Aku'mai"]}
    note = client.put("/api/v1/lore/notes", json=body, headers=AUTH).json()
    notion["once"]()
    row = by_title(fake)["阿庫麥爾"]
    fake.edit(row, 查核結果="正確", 查核者="阿黑欸")
    notion["once"]()
    said = ["依 Warcraft Wiki「Aku'mai」頁整理，未逐則核對。 https://warcraft.wiki.gg/wiki/Aku'mai"]
    got = client.put("/api/v1/lore/notes", json={**body, "id": note["id"], "sources": said}, headers=AUTH).json()
    assert (got["status"], got["version"], got["sources"]) == ("confirmed", 1, said)
    assert notion["once"]()["checks_reset"] == 0
    assert prop(row, "查核結果") == "正確" and prop(row, "狀態") == "已確認" and "未逐則核對" in prop(row, "來源")
    assert "未逐則核對" in fake.text(row)
    history = client.get(f"/api/v1/lore/notes/{note['id']}/history", headers=AUTH).json()
    assert any(f["field"] == "sources" for f in history["filings"]) and not history["versions"]


def test_a_held_back_note_is_not_told(tmp_path):
    from app import lore, narration
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    n = client.put("/api/v1/lore/notes", json={"title": "x", "text": "錯的內容", "about": ["艾爾文森林"]}, headers=AUTH).json()
    import sqlite3
    conn = open_db(str(tmp_path / "n.db"))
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
    kept = open_db(str(tmp_path / "n.db")).execute("SELECT COUNT(*) FROM notion_rows WHERE db='submissions'").fetchone()[0]
    assert kept == 3


def test_a_submission_read_by_a_round_that_stopped_is_taken_by_the_next(tmp_path):
    """The look at 知識投稿 moves on once it has read the rows: a round that stopped after it must not leave them behind."""
    from app.notion import NotionError
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    notion["once"]()
    row = fake.add("知識投稿", 標題="焚木村", 內容="入夜就變狼人。", 關於=["銀松森林"], 來源說明="Warcraft Wiki", 投稿者="阿黑欸", 送出=True)
    rid, call = next(k for k, b in fake.blocks.items() if b is row), FakeNotion.__call__

    def stops(self, method, path, body=None):
        if method == "PATCH" and path == f"/pages/{rid}":
            raise NotionError(502, "bad_gateway", "down")
        return call(self, method, path, body)
    FakeNotion.__call__ = stops
    try:
        assert notion["once"]() is None                  # the round stopped
    finally:
        FakeNotion.__call__ = call
    got = notion["once"]()
    assert prop(row, "處理狀態") == "已收成草稿" and got["submissions"] == 0   # taken by the stopped round, said now
    assert notion["once"]()["submissions"] == 0


def test_a_submission_deleted_in_notion_before_it_was_told_does_not_stop_the_round(tmp_path):
    from app.notion import NotionError
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    notion["once"]()
    row = fake.add("知識投稿", 標題="焚木村", 內容="入夜就變狼人。", 關於=["銀松森林"], 來源說明="Warcraft Wiki", 投稿者="阿黑欸", 送出=True)
    rid, call = next(k for k, b in fake.blocks.items() if b is row), FakeNotion.__call__

    def stops(self, method, path, body=None):
        if method == "PATCH" and path == f"/pages/{rid}":
            raise NotionError(502, "bad_gateway", "down")
        return call(self, method, path, body)
    FakeNotion.__call__ = stops
    try:
        assert notion["once"]() is None
    finally:
        FakeNotion.__call__ = call
    row["archived"] = True                               # deleted by the collaborator meanwhile
    got = notion["once"]()
    assert got and not got["errors"], notion["state"]["last_error"]
    fake.log.clear()
    notion["once"]()
    assert not any(m == "PATCH" and p == f"/pages/{rid}" for m, p in fake.log)   # not tried again


def test_filing_is_read_back_kept_with_who_and_never_written_over(tmp_path):
    import sqlite3
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    page = client.post("/api/v1/lore/pages/fetch", json={"title": "Onyxia", "about": ["奧妮克希亞"]}, headers=AUTH).json()
    note = client.put("/api/v1/lore/notes", json={"title": "奧妮克希亞", "text": "黑龍公主。", "about": ["奧妮克希亞"],
                                                    "sources": [f"page:{page['id']}"]}, headers=AUTH).json()
    client.post(f"/api/v1/lore/notes/{note['id']}/confirm", headers=AUTH)
    assert note["filed"] == "未分類" and note["source_names"] is None
    notion["once"]()
    row = by_title(fake)["奧妮克希亞"]
    src = {prop(r, "名稱"): fake.blocks[r_id]["props"] and r_id for r_id, r in zip(fake.db("資料來源")["rows"], fake.rows("資料來源"))}
    assert prop(row, "分類狀態") == "未分類" and prop(row, "來源網址") == "https://warcraft.wiki.gg/wiki/Onyxia"
    assert prop(row, "資料來源") == [src["Warcraft Wiki"]]                 # guessed from the page's address
    got = client.get(f"/api/v1/lore/notes/{note['id']}/history", headers=AUTH).json()
    assert got["note"]["source_names"] == ["Warcraft Wiki"] and got["filings"][0]["by"] == "伺服器（依網址比對）"

    # the collaborator files it in Notion: kept on the note with who did it; what the note says stays as checked
    deep = "https://warcraft.wiki.gg/wiki/Onyxia#History"
    fake.edit(row, 類型="首領", 時代="大戰之後", 誰會知道="在地", 永恆="經典舊有", 年份=-5, 結束年份=5, 年份確定性="大約",
              資料來源=[src["Warcraft Wiki"], src["NorgannonDB（永恆版）"]], 來源網址=deep, 查核者="ChatGPT")
    report = notion["once"]()
    assert report["filings"] == 9 and report["checks"] == 0, report
    n = client.get(f"/api/v1/lore/notes/{note['id']}/history", headers=AUTH).json()
    assert (n["note"]["topic"], n["note"]["era"], n["note"]["known_by"], n["note"]["forever"]) == ("首領", "大戰之後", "在地", "經典舊有")
    assert (n["note"]["year_from"], n["note"]["year_to"], n["note"]["year_sure"]) == (-5, 5, "大約")
    assert n["note"]["source_names"] == ["Warcraft Wiki", "NorgannonDB（永恆版）"] and n["note"]["source_url"] == deep
    assert n["note"]["status"] == "confirmed" and n["note"]["version"] == 1 and n["note"]["filed"] == "已分類"
    assert {f["field"]: f["by"] for f in n["filings"]}["topic"] == "ChatGPT"
    assert prop(row, "分類狀態") == "已分類" and prop(row, "分類者") == "ChatGPT" and prop(row, "類型") == "首領"

    # read again: nothing written
    fake.log.clear()
    assert notion["once"]()["filings"] == 0
    assert all(m == "GET" or p.endswith("/query") for m, p in fake.log)

    # the server changes the text: the filled columns are not sent again (so never written over)
    client.put("/api/v1/lore/notes", json={"id": note["id"], "title": "奧妮克希亞", "text": "黑龍公主，死亡之翼的女兒。",
                                           "about": ["奧妮克希亞"]}, headers=AUTH)
    fake.bodies.clear()
    notion["once"]()
    sent = [b for m, p, b in fake.bodies if m == "PATCH" and p.startswith("/pages/") and "版本" in (b or {}).get("properties", {})]
    assert sent and not any("類型" in b["properties"] or "資料來源" in b["properties"] for b in sent)
    assert prop(row, "類型") == "首領" and prop(row, "版本") == 2

    # the owner refiles it on the server: that column is sent, the others are left as they are
    client.put("/api/v1/lore/notes", json={"id": note["id"], "title": "奧妮克希亞", "text": "黑龍公主，死亡之翼的女兒。",
                                           "about": ["奧妮克希亞"], "known_by": "常識"}, headers=AUTH)
    notion["once"]()
    assert prop(row, "誰會知道") == "常識" and prop(row, "時代") == "大戰之後"

    # what it may not be is put back; an end before the start is refused
    fake.edit(row, 年份=99999)
    notion["once"]()
    assert prop(row, "年份") == -5
    fake.edit(row, 結束年份=-50)
    notion["once"]()
    assert prop(row, "結束年份") == 5 and client.get(f"/api/v1/lore/notes/{note['id']}/history", headers=AUTH).json()["note"]["year_to"] == 5

    # sources taken away: none, and not guessed again
    fake.edit(row, 資料來源=[], 來源網址=None)
    notion["once"]()
    n = client.get(f"/api/v1/lore/notes/{note['id']}/history", headers=AUTH).json()["note"]
    assert n["source_names"] == [] and n["source_url"] == ""
    assert prop(row, "資料來源") == [] and prop(row, "來源網址") is None

    # a source renamed in Notion: renamed on the notes that name it
    fake.edit(row, 資料來源=[src["NorgannonDB（永恆版）"]])
    notion["once"]()
    fake.edit(fake.blocks[src["NorgannonDB（永恆版）"]], 名稱="NorgannonDB")
    notion["once"]()
    assert client.get(f"/api/v1/lore/notes/{note['id']}/history", headers=AUTH).json()["note"]["source_names"] == ["NorgannonDB"]
    assert prop(row, "資料來源") == [src["NorgannonDB（永恆版）"]]

    # a choice taken away from a column is put back
    opts = fake.db("背景知識")["schema"]["類型"]["select"]["options"]
    fake.db("背景知識")["schema"]["類型"]["select"]["options"] = [o for o in opts if o["name"] != "專業技能"]
    notion["once"]()
    assert "專業技能" in [o["name"] for o in fake.db("背景知識")["schema"]["類型"]["select"]["options"]]

    # a note filed on the server is checked: a choice it does not have is refused
    bad = client.put("/api/v1/lore/notes", json={"id": note["id"], "title": "奧妮克希亞", "text": "黑龍公主，死亡之翼的女兒。",
                                                 "about": ["奧妮克希亞"], "known_by": "大概"}, headers=AUTH)
    assert bad.status_code == 422
    kept = open_db(str(tmp_path / "n.db")).execute("SELECT COUNT(*) FROM lore_meta_log WHERE note_id=?", (note["id"],)).fetchone()[0]
    assert kept >= 12


def test_a_submission_is_filed_as_it_said(tmp_path):
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    notion["once"]()
    src = dict(zip([prop(r, "名稱") for r in fake.rows("資料來源")], fake.db("資料來源")["rows"]))
    sub = fake.add("知識投稿", 標題="第二次大戰", 內容="獸人和人類的第二次戰爭。", 關於=["第二次大戰"], 類型="歷史事件", 時代="第一次與第二次戰爭",
                   誰會知道="常識", 永恆="經典舊有", 年份=6, 結束年份=10, 年份確定性="確定", 資料來源=[src["Warcraft Wiki"]],
                   來源網址="https://warcraft.wiki.gg/wiki/Second_War", 來源說明="Warcraft Wiki", 投稿者="ChatGPT", 送出=True)
    assert notion["once"]()["submissions"] == 1
    n = client.get(f"/api/v1/lore/notes/{prop(sub, '伺服器筆記ID')}/history", headers=AUTH).json()
    assert (n["note"]["topic"], n["note"]["known_by"], n["note"]["year_from"], n["note"]["year_to"]) == ("歷史事件", "常識", 6, 10)
    assert n["note"]["source_names"] == ["Warcraft Wiki"] and n["note"]["source_url"] == "https://warcraft.wiki.gg/wiki/Second_War"
    assert n["note"]["filed"] == "已分類" and {f["by"] for f in n["filings"]} == {"ChatGPT"}
    row = by_title(fake)["第二次大戰"]
    assert prop(row, "類型") == "歷史事件" and prop(row, "年份") == 6 and prop(row, "資料來源") == [src["Warcraft Wiki"]]


def test_notes_taken_in_before_are_filed_from_their_submission(tmp_path):
    import json
    import sqlite3
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    n = client.put("/api/v1/lore/notes", json={"title": "x", "text": "y", "about": ["z"]}, headers=AUTH).json()
    conn = open_db(str(tmp_path / "n.db"))
    conn.row_factory = sqlite3.Row
    with conn:
        conn.execute("INSERT INTO lore_submissions VALUES (?,?,?,?)", ("abc", n["id"], json.dumps(
            {"類型": "首領", "誰會知道": "在地", "永恆": "永恆新增", "時代": "", "投稿者": "ChatGPT"}, ensure_ascii=False), "2026-12-24T00:00:00Z"))
        notion["sync"].refile(conn)
    got = client.get(f"/api/v1/lore/notes/{n['id']}/history", headers=AUTH).json()
    assert (got["note"]["topic"], got["note"]["known_by"], got["note"]["forever"], got["note"]["filed"]) == ("首領", "在地", "永恆新增", "部分分類")
    assert got["filings"][0]["via"] == "submission" and got["filings"][0]["by"] == "ChatGPT"


def test_the_ages_are_fixed_choices(tmp_path):
    import sqlite3
    from app import lore
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    n = client.put("/api/v1/lore/notes", json={"title": "x", "text": "y", "about": ["z"], "era": "永恆第一年（25年）"}, headers=AUTH).json()
    assert n["era"] == "永恆第一年"                                  # as it was written before the ages were fixed
    assert client.put("/api/v1/lore/notes", json={"title": "x", "text": "y", "about": ["z"], "era": "很久以前"},
                      headers=AUTH).status_code == 422
    notion["once"]()
    row = by_title(fake)["x"]
    assert prop(row, "時代") == "永恆第一年" and "select" in fake.db("背景知識")["schema"]["時代"]

    # a column still in words (as 時代 was), its value lost when Notion turns it: made a choice, and sent again
    fake.db("背景知識")["schema"]["時代"] = {"rich_text": {}}
    row["props"]["時代"] = {"rich_text": []}
    notion["once"]()
    assert "select" in fake.db("背景知識")["schema"]["時代"] and prop(row, "時代") == "永恆第一年"
    assert [o["name"] for o in fake.db("知識投稿")["schema"]["時代"]["select"]["options"]] == list(lore.ERAS)

    # a choice it does not have, filled in Notion: put back
    fake.edit(row, 時代="很久以前")
    notion["once"]()
    assert prop(row, "時代") == "永恆第一年"

    # an age kept in words before: as the list has it, the change kept
    conn = open_db(str(tmp_path / "n.db"))
    conn.row_factory = sqlite3.Row
    with conn:
        conn.execute("UPDATE lore_notes SET era='永恆第一年（25年）' WHERE id=?", (n["id"],))
        lore.ensure(conn)
    got = client.get(f"/api/v1/lore/notes/{n['id']}/history", headers=AUTH).json()
    assert got["note"]["era"] == "永恆第一年" and got["filings"][0]["via"] == "eras"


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


def world_db(path):
    import sqlite3
    conn = sqlite3.connect(str(path))
    conn.executescript("""
        CREATE TABLE world_maps (area_id INTEGER PRIMARY KEY, ui_map_id INTEGER, parent_area_id INTEGER, name TEXT, name_zh TEXT, source_id INTEGER);
        CREATE TABLE world_recipes (spell_id INTEGER PRIMARY KEY, name TEXT, skill_id INTEGER, skill TEXT, skill_zh TEXT, item_id INTEGER,
            makes INTEGER, learn INTEGER, levels TEXT, reagents TEXT, source TEXT, source_id INTEGER);
        CREATE TABLE world_npcs (npc_id INTEGER PRIMARY KEY, name TEXT, name_zh TEXT);
        CREATE TABLE world_quests (quest_id INTEGER PRIMARY KEY, name TEXT, name_zh TEXT);
        INSERT INTO world_maps VALUES (10089, 947, NULL, 'Azeroth', NULL, 1), (10074, 1415, NULL, 'Eastern Kingdoms', NULL, 1),
            (12, 1429, NULL, 'Elwynn Forest', '艾爾文森林', 1), (40, 1436, NULL, 'Westfall', '西部荒野', 1),
            (1581, 291, NULL, 'The Deadmines', '死亡礦坑', 1), (1519, 1453, NULL, 'Stormwind City', '暴風城', 1),
            (2717, 232, NULL, 'Molten Core', '熔火之心', 1), (17044, 1429, NULL, NULL, NULL, 1), (87, 1429, 12, 'Goldshire', '閃金鎮', 1);
        INSERT INTO world_recipes (spell_id, skill_id, skill, skill_zh) VALUES (1, 185, 'Cooking', '烹飪');
        INSERT INTO world_npcs VALUES (4829, 'Aku''mai', '阿庫麥爾'), (1, 'Guard', '暴風城衛兵'), (2, 'Guard', '暴風城衛兵'),
            (3, 'Guard', '暴風城衛兵'), (4, 'Guard', '暴風城衛兵');
        INSERT INTO world_quests VALUES (10, 'x', '死亡礦坑');
    """)
    conn.commit()
    conn.close()
    return str(path)


def test_the_five_tables_are_built_from_the_game_data_and_filled_by_a_collaborator(tmp_path):
    from app.main import create_app
    fake = FakeNotion()
    app = create_app(str(tmp_path / "n.db"), TOKEN, READ_TOKEN, world_db=world_db(tmp_path / "world.db"),
                     notion_client=fake, notion_page=ROOT)
    client, notion = TestClient(app), app.state.notion
    note = client.put("/api/v1/lore/notes", json={"title": "死亡礦坑的首領", "text": "深處有……", "about": ["死亡礦坑", "阿庫麥爾", "暴風城衛兵"]},
                      headers=AUTH).json()
    report = notion["once"]()
    assert report and not report["errors"], notion["state"]["last_error"] or report["errors"]
    world = next(k for k in fake.blocks[ROOT]["kids"] if fake.blocks[k]["title"] == "世界知識")
    assert [fake.blocks[k]["title"] for k in fake.blocks[world]["kids"] if fake.blocks[k]["type"] == "child_database"] == \
        ["地區", "陣營", "種族", "職業", "專業技能", "背景知識", "遊戲內文字"]
    region, race, klass = by_title(fake, "地區"), by_title(fake, "種族"), by_title(fake, "職業")
    nid = {t: next(k for k in fake.db(db)["rows"] if fake.blocks[k] is row) for db in ("地區", "陣營", "種族", "職業")
           for t, row in by_title(fake, db).items()}
    assert set(region) == {"艾澤拉斯", "東部王國", "艾爾文森林", "西部荒野", "死亡礦坑", "暴風城", "熔火之心"}    # a town is not a row
    assert prop(region["艾爾文森林"], "層級") == "區域" and prop(region["艾爾文森林"], "上層") == [nid["東部王國"]]
    assert prop(region["東部王國"], "上層") == [nid["艾澤拉斯"]] and prop(region["暴風城"], "層級") == "主城"
    assert prop(region["死亡礦坑"], "層級") == "副本" and prop(region["熔火之心"], "層級") == "團隊副本" and prop(region["死亡礦坑"], "上層") == []
    assert prop(region["艾爾文森林"], "遊戲ID") == 12 and prop(region["艾爾文森林"], "出處") == "遊戲資料"
    assert prop(race["人類"], "陣營") == [nid["聯盟"]] and prop(race["人類"], "出生地") == [nid["艾爾文森林"]]
    assert nid["聖騎士"] in prop(race["人類"], "可選職業") and prop(klass["聖騎士"], "陣營限制") == [nid["聯盟"]]
    assert sorted(prop(klass["聖騎士"], "可選種族")) == sorted([nid["人類"], nid["矮人"]])
    assert prop(by_title(fake, "專業技能")["烹飪"], "類別") == "次要"
    row = by_title(fake)["死亡礦坑的首領"]                   # what the note is about, guessed from its names
    assert prop(row, "相關地區") == [nid["死亡礦坑"]] and prop(row, "遊戲ID") == "quest:10、npc:4829"   # four guards: too many to tell

    # nothing changed: nothing written
    fake.log.clear()
    notion["once"]()
    assert all(m == "GET" or p.endswith("/query") for m, p in fake.log)

    # a collaborator fills a row in: kept, with who; a server column changed is put back
    fake.edit(region["死亡礦坑"], 上層=[nid["西部荒野"]], 描述="西部荒野底下的礦坑。", 永恆="經典舊有", 填寫者="ChatGPT", 名稱="亂改")
    got = notion["once"]()
    assert got["entity_changes"] == 3
    e = client.get("/api/v1/entities/region:1581", headers=AUTH).json()
    assert e["parent"] == ["region:40"] and e["about"] == "西部荒野底下的礦坑。" and e["forever"] == "經典舊有"
    assert {c["field"]: c["by"] for c in e["log"]}["parent"] == "ChatGPT" and e["name"] == "死亡礦坑"
    assert prop(region["死亡礦坑"], "名稱") == "死亡礦坑" and prop(region["死亡礦坑"], "上層") == [nid["西部荒野"]]

    # a row added in Notion: taken in as the collaborator's, its name theirs to change; links to it read
    sunk = fake.add("地區", 名稱="沉沒之城", 層級="副本", 上層=[nid["西部荒野"]], 永恆="永恆新增", 填寫者="ChatGPT")
    got = notion["once"]()
    assert got["entities_added"] == 1
    mine = [x for x in client.get("/api/v1/entities?kind=region", headers=AUTH).json()["items"] if x["origin"] == "notion"]
    assert len(mine) == 1 and mine[0]["name"] == "沉沒之城" and mine[0]["parent"] == ["region:40"] and mine[0]["level"] == "副本"
    assert prop(sunk, "出處") == "協作者新增" and prop(sunk, "伺服器ID") == mine[0]["id"]
    fake.edit(sunk, 名稱="沉沒之城（永恆）", 填寫者="ChatGPT")
    notion["once"]()
    assert client.get(f"/api/v1/entities/{mine[0]['id']}", headers=AUTH).json()["name"] == "沉沒之城（永恆）"
    assert prop(sunk, "名稱") == "沉沒之城（永恆）"

    # a race's classes changed: the class's races follow
    fake.edit(race["矮人"], 可選職業=[k for k in prop(race["矮人"], "可選職業") if k != nid["聖騎士"]], 填寫者="ChatGPT")
    notion["once"]()
    assert prop(klass["聖騎士"], "可選種族") == [nid["人類"]]

    # a note linked to rows by a collaborator, and to one they added
    fake.edit(row, 相關職業=[nid["戰士"]], 相關地區=[nid["死亡礦坑"], fake.db("地區")["rows"][-1]], 遊戲ID="npc:4829", 查核者="ChatGPT")
    notion["once"]()
    n = client.get(f"/api/v1/lore/notes/{note['id']}/history", headers=AUTH).json()["note"]
    assert n["rel_class"] == ["class:1"] and n["rel_region"] == ["region:1581", mine[0]["id"]] and n["game_ids"] == ["npc:4829"]

    # a submission linked to the tables: the note has the links
    sub = fake.add("知識投稿", 標題="閃金鎮", 內容="艾爾文森林的小鎮。", 關於=["閃金鎮"], 相關地區=[nid["艾爾文森林"]], 相關陣營=[nid["聯盟"]],
                   來源說明="遊戲裡", 投稿者="ChatGPT", 送出=True)
    notion["once"]()
    n = client.get(f"/api/v1/lore/notes/{prop(sub, '伺服器筆記ID')}/history", headers=AUTH).json()["note"]
    assert n["rel_region"] == ["region:12"] and n["rel_faction"] == ["faction:469"]

    # the tables to read from the server
    got = client.get("/api/v1/entities?kind=race&q=Human", headers={"Authorization": f"Bearer {READ_TOKEN}"}).json()
    assert [r["name"] for r in got["items"]] == ["人類"] and got["items"][0]["start"] == ["region:12"]


def test_rows_added_in_notion_that_fell_together_are_taken_apart(tmp_path):
    """Rows a collaborator added were once kept by the start of their ID, the same for a whole workspace: one row on the
    server stood for all of them. Once, that row is taken away, each is taken in by its whole ID, and notes linked to the
    one are linked to what their submission or their row in Notion links to."""
    import json
    import sqlite3
    from app.main import create_app
    fake = FakeNotion()
    app = create_app(str(tmp_path / "n.db"), TOKEN, READ_TOKEN, world_db=world_db(tmp_path / "world.db"),
                     notion_client=fake, notion_page=ROOT)
    client, notion = TestClient(app), app.state.notion
    a = client.put("/api/v1/lore/notes", json={"title": "鹽脊", "text": "鱷魚。", "about": ["鹽脊"]}, headers=AUTH).json()
    b = client.put("/api/v1/lore/notes", json={"title": "聖物守護者", "text": "守著聖物。", "about": ["聖物守護者"]}, headers=AUTH).json()
    notion["once"]()
    one = fake.add("地區", 名稱="挖掘場：濕地", 層級="副本", 填寫者="阿黑欸")
    two = fake.add("地區", 名稱="沉沒之城", 層級="副本", 填寫者="阿黑欸")
    nid = {id(fake.blocks[k]): k for k in fake.db("地區")["rows"]}
    one_id, two_id = nid[id(one)], nid[id(two)]
    fake.edit(by_title(fake)["聖物守護者"], 相關地區=[one_id])     # linked in Notion by the collaborator
    conn = open_db(str(tmp_path / "n.db"))
    with conn:                                                  # as the old way left it
        conn.execute("DELETE FROM notion_state WHERE key IN ('repair:ids', 'read:region', 'read:lore')")
        conn.execute("INSERT INTO entities VALUES ('region:n000000000000', 'region', '沉沒之城', NULL, NULL, 'notion', '{}', 'x', 'x')")
        conn.execute("INSERT INTO notion_sync (kind, local_id, notion_id, props_hash, body_hash, synced_at, shared) "
                     "VALUES ('entity', 'region:n000000000000', ?, '', '', 'x', '{}')", (two_id,))
        for n in (a, b):
            conn.execute("UPDATE lore_notes SET rel_region='[\"region:n000000000000\"]' WHERE id=?", (n["id"],))
        conn.execute("UPDATE notion_sync SET shared=? WHERE kind='lore' AND local_id=?",
                     (json.dumps({"相關地區": [one_id]}), b["id"]))     # the link was read then (to the one row)
        conn.execute("INSERT INTO lore_submissions VALUES ('s1', ?, ?, 'x')", (a["id"], json.dumps({"相關地區": [one_id]})))
    report = notion["once"]()
    assert report["entities_added"] == 2 and report["repaired"] == 2, report
    rows = {r["name"]: r["id"] for r in client.get("/api/v1/entities?kind=region", headers=AUTH).json()["items"] if r["origin"] == "notion"}
    assert rows == {"挖掘場：濕地": f"region:n{one_id}", "沉沒之城": f"region:n{two_id}"}
    for n in (a, b):
        assert client.get(f"/api/v1/lore/notes/{n['id']}/history", headers=AUTH).json()["note"]["rel_region"] == [f"region:n{one_id}"]
    assert prop(by_title(fake)["鹽脊"], "相關地區") == [one_id] and prop(two, "伺服器ID") == f"region:n{two_id}"
    assert notion["once"]()["repaired"] == 0


def test_game_texts_go_to_a_table_of_their_own_slowly_and_read_only(tmp_path):
    import sqlite3
    from app import gametext, notion as n
    fake = FakeNotion()
    client, notion = make(tmp_path, fake)
    with open_db(tmp_path / "n.db") as c:
        c.row_factory = sqlite3.Row
        c.execute("INSERT INTO characters (id, name, created_at, updated_at) VALUES ('c1', '測試德魯伊', 'x', 'x')")
        for i in range(5):
            gametext.take(c, "NPC_SPEECH", {"kind": "say", "speaker": "衛兵", "npc_id": 68, "text": f"第 {i} 句話。",
                                            "zone_name": "暴風城", "subzone": "貿易區"}, "2026-12-24T10:00:00+08:00")
        gametext.take(c, "GAME_TEXT", {"kind": "book", "text": "很長的書。" * 600, "item": "暴風城的歷史", "page": 2},
                      "2026-12-24T23:30:00Z")
        gametext.take(c, "NPC_SPEECH", {"kind": "say", "speaker": "測試德魯伊", "text": "玩家自己說的。"}, "2026-12-24T10:00:00Z")
    was = n.GT_NEW
    n.GT_NEW = 4
    try:
        r = notion["once"]()
        assert r and not r["errors"], notion["state"]["last_error"]
        assert r["gametext_created"] == 4 and r["gametext"] == {"total": 6, "sent": 4}
        assert len(fake.rows("遊戲內文字")) == 4
        status = next(k for k in fake.blocks[ROOT]["kids"] if fake.blocks[k]["title"] == "說明與同步狀態")
        assert "已送到這裡 4 段" in fake.text(fake.blocks[status])
        r = notion["once"]()
        assert r["gametext_created"] == 2 and r["gametext"]["sent"] == 6
    finally:
        n.GT_NEW = was
    rows = by_title(fake, "遊戲內文字")
    assert "玩家自己說的。" not in rows                       # a player's character never goes
    guard = rows["第 0 句話。"]
    assert (prop(guard, "種類"), prop(guard, "說法"), prop(guard, "誰說的"), prop(guard, "NPC ID"), prop(guard, "小地區")) == \
        ("NPC 說的話", "說", "衛兵", 68, "貿易區")
    assert prop(guard, "第一次看到") == "2026-12-24" and prop(guard, "看到次數") == 1
    book = next(r for t, r in rows.items() if t.startswith("很長的書"))
    assert len(prop(book, "文字")) == 3000 and prop(book, "書名") == "暴風城的歷史" and prop(book, "最後看到") == "2026-12-25"
    guide = next(b for b in fake.blocks.values() if b.get("title") == "給協作者的說明")
    assert "遊戲內文字 #" in fake.text(guide)

    # seen again: sent again only once the count doubles
    with open_db(tmp_path / "n.db") as c:
        c.row_factory = sqlite3.Row
        gametext.take(c, "NPC_SPEECH", {"kind": "say", "speaker": "衛兵", "npc_id": 68, "text": "第 0 句話。"}, "2026-12-26T10:00:00Z")
    assert notion["once"]()["gametext_updated"] == 1 and prop(guard, "看到次數") == 2
    with open_db(tmp_path / "n.db") as c:
        c.row_factory = sqlite3.Row
        gametext.take(c, "NPC_SPEECH", {"kind": "say", "speaker": "衛兵", "npc_id": 68, "text": "第 0 句話。"}, "2026-12-27T10:00:00Z")
    fake.log.clear()
    assert notion["once"]()["gametext_updated"] == 0
    assert all(m == "GET" or p.endswith("/query") for m, p in fake.log)

    # thrown away in Notion: made again when it is next sent
    guard["archived"] = True
    with open_db(tmp_path / "n.db") as c:
        c.row_factory = sqlite3.Row
        gametext.take(c, "NPC_SPEECH", {"kind": "say", "speaker": "衛兵", "npc_id": 68, "text": "第 0 句話。"}, "2026-12-28T10:00:00Z")
    assert notion["once"]()["gametext_created"] == 1


def test_a_zone_the_game_data_names_in_english_only_takes_the_name_players_saw(tmp_path):
    from app.main import create_app
    path = tmp_path / "world.db"
    world_db(path)
    import sqlite3
    w = sqlite3.connect(str(path))
    w.execute("INSERT INTO world_maps VALUES (16591, 2548, NULL, 'Riverglades', NULL, 1), (16593, 2521, NULL, 'Zephras Isle', NULL, 1)")
    w.commit()
    w.close()
    client = TestClient(create_app(str(tmp_path / "n.db"), TOKEN, READ_TOKEN, world_db=str(path)))
    name = lambda eid: client.get(f"/api/v1/entities/{eid}", headers=AUTH).json()["name"]   # noqa: E731
    assert name("region:16591") == "Riverglades"             # no one has been there yet
    seen = [{"event_id": f"c1:{i}", "character_id": "c1", "event_type": "ZONE_CHANGED", "timestamp": f"2026-12-30T01:0{i}:00+00:00",
             "payload": {"map_id": 2548 if i < 4 else 2521, "zone_name": "大河林地" if i < 4 else ("澤弗拉斯島" if i == 4 else "別處")}}
            for i in range(6)]
    client.post("/api/v1/events/batch", headers=AUTH, json={"schema_version": 1, "device_id": "mac", "events": seen})
    client.close()
    client = TestClient(create_app(str(tmp_path / "n.db"), TOKEN, READ_TOKEN, world_db=str(path)))   # the next start
    name = lambda eid: client.get(f"/api/v1/entities/{eid}", headers=AUTH).json()  # noqa: E731
    r = name("region:16591")
    assert r["name"] == "大河林地" and r["name_en"] == "Riverglades"
    assert name("region:16593")["name"] == "Zephras Isle"    # two sightings that do not agree: not enough to go on


def test_a_name_is_taken_only_when_the_sightings_agree():
    from app.entities import _agreed
    assert _agreed(["大河林地"] * 3) == "大河林地"
    assert _agreed(["大河林地"] * 2) is None
    assert _agreed(["大河林地"] * 4 + ["黑澗深淵"] * 2) is None
    assert _agreed(["大河林地"] * 8 + ["黑澗深淵"] * 2) == "大河林地"
    assert _agreed([]) is None
