"""The one-way copy to Notion, against a pretend Notion that keeps what it is sent."""
import itertools
import json
import re

from fastapi.testclient import TestClient

from conftest import AUTH, READ_TOKEN, TOKEN

ROOT = "44058956d3fe80858879dd4a52c1cb24"


class FakeNotion:
    """Pages, databases and blocks by ID, answering the few calls the sync makes."""

    def __init__(self):
        self.ids = (f"{i:032x}" for i in itertools.count(1))
        self.blocks = {ROOT: {"type": "page", "kids": [], "props": {}, "archived": False}}
        self.log = []

    def make(self, parent, kind, **data):
        nid = next(self.ids)
        self.blocks[nid] = {"type": kind, "kids": [], "archived": False, "parent": parent, **data}
        if parent in self.blocks and kind in ("child_page", "child_database", "block"):
            self.blocks[parent]["kids"].append(nid)
        return nid

    def kid(self, nid):
        b = self.blocks[nid]
        d = {"id": nid[:8] + "-" + nid[8:12] + "-" + nid[12:16] + "-" + nid[16:20] + "-" + nid[20:], "type": b["block"]
             if b["type"] == "block" else b["type"]}
        if b["type"] in ("child_page", "child_database"):
            d[b["type"]] = {"title": b["title"]}
        return d

    def __call__(self, method, path, body=None):
        self.log.append((method, path))
        p = path.split("?")[0]
        if m := re.fullmatch(r"/blocks/([\w-]+)/children", p):
            nid = m[1].replace("-", "")
            if method == "GET":
                kids = [k for k in self.blocks[nid]["kids"] if not self.blocks[k]["archived"]]
                return {"results": [self.kid(k) for k in kids], "has_more": False}
            for c in body["children"]:
                self.make(nid, "block", block=c["type"], data=c)
            return {}
        if method == "DELETE" and (m := re.fullmatch(r"/blocks/([\w-]+)", p)):
            self.blocks[m[1].replace("-", "")]["archived"] = True
            return {}
        if p == "/pages" and method == "POST":
            parent = body["parent"]
            if "database_id" in parent:
                nid = self.make(parent["database_id"], "row", props=body["properties"])
                self.blocks[parent["database_id"]]["rows"].append(nid)
            else:
                title = body["properties"]["title"]["title"][0]["text"]["content"]
                nid = self.make(parent["page_id"], "child_page", title=title, props={})
            for c in body.get("children", []):
                self.make(nid, "block", block=c["type"], data=c)
            return {"id": nid}
        if p == "/databases" and method == "POST":
            nid = self.make(body["parent"]["page_id"], "child_database", title=body["title"][0]["text"]["content"],
                            schema=dict(body["properties"]), rows=[])
            return {"id": nid}
        if m := re.fullmatch(r"/databases/(\w+)", p):
            db = self.blocks[m[1]]
            if method == "PATCH":
                db["schema"].update(body["properties"])
            return {"properties": db["schema"]}
        if m := re.fullmatch(r"/pages/(\w+)", p):
            b = self.blocks.get(m[1])
            if not b:
                raise_404()
            if b["archived"]:
                from app.notion import NotionError
                raise NotionError(400, "validation_error", "Can't edit block that is archived.")
            b["props"].update(body["properties"])
            return {"id": m[1]}
        raise AssertionError(f"unexpected call {method} {path}")

    def rows(self):
        db = next(b for b in self.blocks.values() if b["type"] == "child_database")
        return [self.blocks[r] for r in db["rows"]]

    def text(self, row):
        return " ".join(t["text"]["content"] for k in row["kids"] if not self.blocks[k]["archived"]
                        for t in self.blocks[k]["data"][self.blocks[k]["block"]]["rich_text"])


def raise_404():
    from app.notion import NotionError
    raise NotionError(404, "object_not_found", "nope")


def prop(row, name):
    v = row["props"][name]
    if "select" in v:
        return v["select"]["name"]
    if "title" in v or "rich_text" in v:
        return "".join(t["text"]["content"] for t in v.get("title", v.get("rich_text")))
    if "multi_select" in v:
        return [o["name"] for o in v["multi_select"]]
    return v


def make(tmp_path, fake):
    from app.main import create_app
    app = create_app(str(tmp_path / "n.db"), TOKEN, READ_TOKEN, lore_fetch=lambda s, t: {
        "title": t, "url": f"https://warcraft.wiki.gg/wiki/{t}", "revision": 1, "revised_at": "2026-01-01T00:00:00Z",
        "text": "A mine."}, notion_client=fake, notion_page=f"https://www.notion.so/x-{ROOT}")
    return TestClient(app), app.state.notion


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
    assert report["created"] == 2 and not report["errors"]
    titles = [fake.blocks[k]["title"] for k in fake.blocks[ROOT]["kids"]]
    assert titles == ["說明與同步狀態", "世界知識", "虛擬居民", "虛擬玩家"]
    rows = {prop(r, "標題"): r for r in fake.rows()}
    mine = rows["死亡礦坑的由來"]
    assert prop(mine, "狀態") == "已確認" and prop(mine, "種類") == "基本"
    assert prop(mine, "關於") == ["死亡礦坑", "迪菲亞， 兄弟會"]          # a comma is not allowed in an option
    assert prop(mine, "來源") == "Warcraft Wiki：Deadmines"
    assert "迪菲亞兄弟會的老巢" in fake.text(mine) and "CC BY-SA" in fake.text(mine)
    assert prop(rows["冬幕節"], "種類") == "活動" and prop(rows["冬幕節"], "日期") == "2026-12"
    assert prop(rows["冬幕節"], "狀態") == "草稿"
    status = next(k for k in fake.blocks[ROOT]["kids"] if fake.blocks[k]["title"] == "說明與同步狀態")
    assert "共 2 筆" in fake.text(fake.blocks[status])

    # nothing changed: the parts are looked at, nothing is written
    fake.log.clear()
    assert notion["once"]() == {"created": 0, "updated": 0, "removed": 0, "errors": [],
                                "lore": {"total": 2, "removed": 0, "confirmed": 1, "draft": 1}}
    assert all(m == "GET" for m, _ in fake.log)
    assert len(fake.blocks[ROOT]["kids"]) == 4 and len(fake.rows()) == 2

    # a change: that row only; only its kind changed, so its text is not sent again
    client.put("/api/v1/lore/notes", json={**{k: b[k] for k in ("id", "title", "text", "about")}, "kind": "basic"}, headers=AUTH)
    fake.log.clear()
    got = notion["once"]()
    assert got and got["updated"] == 1, notion["state"]["last_error"]
    writes = [(m, p) for m, p in fake.log if m != "GET"]
    status_kids = set(fake.blocks[status]["kids"])
    assert writes[0][0] == "PATCH" and writes[0][1].startswith("/pages/")    # the row's properties
    assert all(p.split("/")[2].replace("-", "") in status_kids or p == f"/blocks/{status}/children"
               for _, p in writes[1:])                                         # the rest: the status page only
    assert prop(rows["冬幕節"], "種類") == "基本"

    # removed on the server: kept in Notion, marked
    client.delete(f"/api/v1/lore/notes/{b['id']}", headers=AUTH)
    assert notion["once"]()["removed"] == 1
    assert prop(rows["冬幕節"], "狀態") == "已移除" and len(fake.rows()) == 2
    assert notion["once"]()["removed"] == 0

    # a row thrown away in Notion is made again; a column taken away is put back
    fake.blocks[next(iter(k for k, v in fake.blocks.items() if v is mine))]["archived"] = True
    db = next(b for b in fake.blocks.values() if b["type"] == "child_database")
    del db["schema"]["來源"]
    client.put("/api/v1/lore/notes", json={"id": a["id"], "title": "死亡礦坑的由來", "text": "改過了。", "about": ["死亡礦坑"]},
               headers=AUTH)
    assert notion["once"]()["created"] == 1
    assert "來源" in db["schema"]
    assert "改過了" in fake.text(fake.rows()[-1])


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
