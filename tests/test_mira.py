"""The sync with the self-hosted platform, against a pretend one that keeps what it is sent and says who changed what."""
import itertools
import json
import sqlite3
import uuid

from fastapi.testclient import TestClient

from conftest import AUTH, READ_TOKEN, TOKEN, open_db

WS = "01a2abf5-6abc-774b-a88f-d1262073e208"


class FakeMira:
    """Pages, tables and rows, answering the calls the sync makes; each change logged with who made it ("me": the server's key)."""

    def __init__(self):
        self.pages, self.tables, self.records, self.fields, self.log = {}, {}, {}, {}, []
        self.seq = itertools.count(1)

    def new(self):
        return str(uuid.uuid4())

    # what a test does as someone else (a collaborator) or looks at
    def table(self, key):
        return next(t for t in self.tables.values() if t["key"] == key)

    def rows(self, key):
        t = self.table(key)
        return [r for r in self.records.values() if r["table_id"] == t["id"] and not r["deleted_at"]]

    def find(self, key, **want):
        return next(r for r in self.rows(key) if all(self.value(key, r, k) == v for k, v in want.items()))

    def value(self, key, rec, k):
        f = next(x for x in self.table(key)["fields"] if x["key"] == k)
        v = rec["fields"].get(k)
        if f["type"] == "select":
            return next((o["name"] for o in f["options"] if o["key"] == v), v)
        if f["type"] == "multi_select":
            return [next((o["name"] for o in f["options"] if o["key"] == x), x) for x in v or []]
        return v

    def edit(self, key, rec, who="other", **values):
        self.write(self.table(key), rec, values, who)

    def add(self, key, who="other", **values):
        t = self.table(key)
        rec = {"id": self.new(), "table_id": t["id"], "version": 0, "fields": {}, "deleted_at": None, "content": ""}
        self.records[rec["id"]] = rec
        self.write(t, rec, values, who, create=True)
        return rec

    # the platform's rules
    def write(self, t, rec, values, who, create=False):
        for k, v in values.items():
            f = next((x for x in t["fields"] if x["key"] == k), None)
            if f is None:
                raise Exception(f"no field {k}")
            if f["type"] in ("select", "multi_select") and v not in (None, []):
                names = {o["name"]: o["key"] for o in f["options"]}
                vals = [v] if f["type"] == "select" else v
                missing = [x for x in vals if x not in names and x not in names.values()]
                if missing:
                    raise ValueError(f"選項「{missing[0]}」不存在")
                vals = [names.get(x, x) for x in vals]
                v = vals[0] if f["type"] == "select" else vals
            if f["type"] == "relation" and v is not None:
                v = [x if isinstance(x, str) else x["id"] for x in v]
            rec["fields"][k] = v
        if not create and not values:
            return
        rec["version"] += 1
        self.log.append((next(self.seq), t["id"], rec["id"], who, ["create" if create else "update"]))

    def out(self, rec):
        t = self.tables[rec["table_id"]]
        f = dict(rec["fields"])
        for x in t["fields"]:
            if x["type"] == "relation" and f.get(x["key"]) is not None:
                f[x["key"]] = [{"id": i, "title": "", "table_id": x["target_table_id"], "trashed": False} for i in f[x["key"]]]
        return {"id": rec["id"], "table_id": rec["table_id"], "version": rec["version"], "fields": f,
                "updated_at": "2026-12-25T00:00:00Z", "deleted_at": rec["deleted_at"]}

    def __call__(self, method, path, body=None):
        from app.mira import MiraError
        p, _, q = path.partition("?")
        query = dict(x.split("=", 1) for x in q.split("&") if x)
        parts = p.strip("/").split("/")
        if parts[:2] == ["workspaces", WS]:
            if parts[2] == "tree":
                return {"pages": [{"id": i, "title": x["title"], "parent_id": x.get("parent_id")} for i, x in self.pages.items()],
                        "tables": [{"id": i, "key": t["key"], "name": t["name"]} for i, t in self.tables.items()]}
            if parts[2] == "pages":
                i = self.new()
                self.pages[i] = {**body, "version": 1}
                return {"id": i, **self.pages[i]}
            if parts[2] == "tables":
                i = self.new()
                fields = []
                for f in body["fields"]:
                    fields.append({**f, "id": self.new(), "options": [{"name": o["name"], "key": f"opt_{self.new()[:8]}", "id": self.new()}
                                                                      for o in f.get("options") or []]})
                self.tables[i] = {"id": i, "key": body["key"], "name": body["name"], "fields": fields, "unique": body.get("unique_fields") or []}
                return self.tables[i]
        if parts[0] == "pages":
            pg = self.pages[parts[1]]
            if method == "GET":
                return {"id": parts[1], **pg}
            if body["version"] != pg["version"]:
                raise MiraError(409, "version_conflict")
            pg.update(content=body["content"], version=pg["version"] + 1)
            return {"id": parts[1], **pg}
        if parts[0] == "tables":
            t = self.tables[parts[1]]
            if len(parts) == 2:
                return t
            if parts[2] == "fields":
                f = {**body, "id": self.new(), "options": []}
                t["fields"].append(f)
                return f
            if parts[2] == "records" and len(parts) == 3:
                return {"items": [self.out(r) for r in self.records.values() if r["table_id"] == t["id"] and not r["deleted_at"]],
                        "next_cursor": None}
            if parts[2:] == ["records", "batch"]:
                results = []
                for i, r in enumerate(body["records"]):
                    sid = r["fields"].get("server_id")
                    was = next((x for x in self.records.values() if x["table_id"] == t["id"] and "server_id" in t["unique"]
                                and sid and x["fields"].get("server_id") == sid), None)
                    if "server_id" in t["unique"] and not sid:
                        results.append({"index": i, "status": "failed", "error": "unique_key_missing"})
                        continue
                    try:
                        if was:
                            self.write(t, was, r["fields"], "me")
                            rec, status = was, "updated"
                        else:
                            rec = {"id": self.new(), "table_id": t["id"], "version": 0, "fields": {}, "deleted_at": None, "content": ""}
                            self.write(t, rec, r["fields"], "me", create=True)
                            self.records[rec["id"]] = rec
                            status = "created"
                        if r.get("content") is not None:
                            rec["content"] = r["content"]
                        results.append({"index": i, "status": status, "id": rec["id"], "version": rec["version"]})
                    except ValueError as e:
                        results.append({"index": i, "status": "failed", "error": str(e)})
                return {"results": results}
            if parts[2] == "changes":
                if "cursor" not in query:
                    return {"items": [], "next_cursor": str(len(self.log)), "has_more": False}
                seen = {}
                for n, tid, rid, who, acts in self.log[int(query["cursor"]):]:
                    if tid != t["id"]:
                        continue
                    seen.setdefault(rid, []).append({"me": who == "me", "actions": acts, "api_key": None, "user": {"username": who}})
                items = [{"record_id": rid, "actions": [a for w in ws for a in w["actions"]], "changed_by": ws,
                          "record": self.out(self.records[rid])} for rid, ws in seen.items()]
                return {"items": items, "next_cursor": str(len(self.log)), "has_more": False}
        if parts[0] == "fields" and parts[2] == "options":
            f = next(f for t in self.tables.values() for f in t["fields"] if f["id"] == parts[1])
            o = {"name": body["name"], "key": f"opt_{self.new()[:8]}", "id": self.new()}
            f["options"].append(o)
            return o
        if parts[0] == "records":
            rec = self.records.get(parts[1])
            if not rec:
                raise MiraError(404, "not_found")
            if method == "GET":
                return self.out(rec)
            if body["version"] != rec["version"]:
                raise MiraError(409, "version_conflict")
            try:
                self.write(self.tables[rec["table_id"]], rec, body["fields"], "me")
            except ValueError as e:
                raise MiraError(422, "field_invalid", str(e))
            return self.out(rec)
        raise Exception(f"not faked: {method} {path}")


def make(tmp_path, fake, notion=None, world_db=None):
    from app.main import create_app
    app = create_app(str(tmp_path / "m.db"), TOKEN, READ_TOKEN, mira_client=fake, mira_workspace=WS, world_db=world_db,
                     notion_client=notion, notion_page="https://www.notion.so/x-44058956d3fe80858879dd4a52c1cb24" if notion else None)
    return TestClient(app), app.state.mira, app


def note(client, **body):
    return client.put("/api/v1/lore/notes", json={"about": ["閃金鎮"], "sources": ["依 Warcraft Wiki 整理"], **body}, headers=AUTH).json()


def test_the_first_round_builds_the_parts_and_moves_what_notion_held(tmp_path):
    fake = FakeMira()
    client, mira, app = make(tmp_path, fake)
    a = note(client, title="閃金鎮的旅店", text="獅王之傲旅店在鎮中心。", about=["閃金鎮", "旅店老闆法雷"])
    conn = open_db(str(tmp_path / "m.db"))
    with conn:                                          # what the server kept of Notion's own tables
        from app.notion import SCHEMA
        conn.executescript(SCHEMA)
        conn.execute("INSERT INTO notion_rows VALUES ('sources','s1',?,NULL,'x')", (json.dumps({"名稱": "Warcraft Wiki", "狀態": "可用", "網址": "https://warcraft.wiki.gg"}),))
        conn.execute("INSERT INTO notion_rows VALUES ('tasks','t1',?,NULL,'x')", (json.dumps({"標題": "補地區的描述", "狀態": "待處理", "派給": "協作者"}),))
        conn.execute("INSERT INTO notion_rows VALUES ('submissions','u1',?,NULL,'x')", (json.dumps(
            {"標題": "永恆的時間線", "內容": "停在第一年。", "關於": ["魔獸世界：永恆", "時間線"], "時代": "永恆第一年（25年）",
             "資料來源": ["s1"], "送出": True, "處理狀態": "已收成草稿", "伺服器筆記ID": a["id"]}),))
        conn.execute("INSERT INTO lore_submissions VALUES ('u1', ?, '{}', 'x')", (a["id"],))
    assert client.get("/api/v1/mira").status_code == 401
    got = mira["once"]()
    assert got and not got["errors"], (got, mira["state"]["last_error"])
    assert {t["key"] for t in fake.tables.values()} >= {"tasks", "sources", "submissions", "region", "lore", "gametext", "residents",
                                                        "messages"}
    msgs = fake.table("messages")                       # 交辦與回報, linked to 工作單
    assert {f["key"] for f in msgs["fields"]} >= {"title", "to", "opened_by", "status", "detail", "reply", "rel_task"}
    assert {p["title"] for p in fake.pages.values()} >= {"說明與同步狀態", "世界知識", "協作區", "給協作者的說明"}
    guide = next(p["content"] for p in fake.pages.values() if p["title"] == "給協作者的說明")
    assert "用「、」分開" in guide and "交辦與回報" in guide
    row = fake.find("lore", server_id=a["id"])
    assert fake.value("lore", row, "about") == ["閃金鎮", "旅店老闆法雷"]      # choices made as they are needed
    assert fake.value("lore", row, "check_result") == "未查核" and "獅王之傲旅店" in row["content"]
    src = fake.find("sources", notion_id="s1")
    sub = fake.find("submissions", notion_id="u1")
    assert sub["fields"]["about"] == "魔獸世界：永恆、時間線" and fake.value("submissions", sub, "era") == "永恆第一年"
    assert sub["fields"]["sources_rel"] == [src["id"]]
    assert fake.value("tasks", fake.rows("tasks")[0], "assignee") == "協作者"
    assert got["moved"] == 3 and got["created"] == 1
    # nothing changed: nothing sent, and the moved submission is not taken in again
    before = len(fake.log)
    again = mira["once"]()
    assert (again["created"], again["updated"], again["submissions"], again["moved"]) == (0, 0, 0, 0)
    assert len(fake.log) == before
    assert app.state.notion["sync"] is None


def test_a_check_by_someone_else_is_read_back_and_one_on_an_old_version_is_not(tmp_path):
    fake = FakeMira()
    client, mira, _ = make(tmp_path, fake)
    a = note(client, title="杜漢的煩惱", text="狗頭人佔了礦坑。")
    b = note(client, title="法雷的旅店", text="洛丹倫廢墟的旅店。")
    mira["once"]()
    ra, rb = fake.find("lore", server_id=a["id"]), fake.find("lore", server_id=b["id"])
    fake.edit("lore", ra, check_result="正確", checker="阿黑欸")
    client.put("/api/v1/lore/notes", json={"id": b["id"], "title": "法雷的旅店", "text": "羅德隆廢墟的旅店。", "about": ["閃金鎮"]}, headers=AUTH)
    fake.edit("lore", rb, check_result="正確", checker="阿黑欸")       # the old text, before the new reached the platform
    got = mira["once"]()
    assert got["checks"] == 1 and got["checks_outdated"] == 1
    hist = lambda n: client.get(f"/api/v1/lore/notes/{n['id']}/history", headers=AUTH).json()["note"]   # noqa: E731
    assert hist(a)["status"] == "confirmed" and hist(a)["confirmed_by"] == ["阿黑欸"]
    assert hist(b)["status"] == "draft"
    assert fake.value("lore", rb, "check_result") == "未查核" and rb["fields"]["version"] == 2 and "羅德隆廢墟" in rb["content"]
    checks = client.get(f"/api/v1/lore/notes/{a['id']}/checks", headers=AUTH).json()["items"]
    assert checks[0]["via"] == "mira"
    # filed by someone else: kept on the note; the same answer read again is not a new check
    fake.edit("lore", ra, era="永恆第一年", checker="阿黑欸")
    got = mira["once"]()
    assert got["checks"] == 0 and got["filings"] == 1 and hist(a)["era"] == "永恆第一年"


def test_the_owners_word_on_a_check_goes_into_the_check_columns(tmp_path):
    fake = FakeMira()
    client, mira, app = make(tmp_path, fake)
    a = note(client, title="專家級製皮", text="辛特蘭和菲拉斯有專家級的製皮師傅。")
    mira["once"]()
    row = fake.find("lore", server_id=a["id"])
    fake.edit("lore", row, check_result="需要修改", check_note="應為大師級", checker="阿黑欸")
    mira["once"]()
    assert fake.value("lore", row, "check_result") == "需要修改"
    from app import lore
    with open_db(str(tmp_path / "m.db")) as conn:   # the owner keeps the text as it is: it is right
        conn.row_factory = sqlite3.Row
        lore.check(conn, a["id"], "正確", "專家級＝Artisan", "", "", "站長", via="owner")
    got = mira["once"]()
    assert fake.value("lore", row, "check_result") == "正確" and row["fields"]["checker"] == "站長"
    assert row["fields"]["check_note"] == "專家級＝Artisan" and got["checks"] == 0      # not read back as a checker's
    before = len(fake.log)
    again = mira["once"]()                                   # sent once
    assert again["updated"] == 0 and len(fake.log) == before
    hist = client.get(f"/api/v1/lore/notes/{a['id']}/history", headers=AUTH).json()["note"]
    assert hist["status"] == "confirmed"
    fake.edit("lore", row, check_result="有疑問", checker="阿黑欸")   # a checker's word after it is theirs again
    assert mira["once"]()["checks"] == 1
    assert fake.value("lore", row, "check_result") == "有疑問"


def test_a_submission_is_taken_in_and_a_row_added_to_the_five_tables_is_kept(tmp_path):
    fake = FakeMira()
    client, mira, _ = make(tmp_path, fake)
    mira["once"]()
    sub = fake.add("submissions", title="旅店老闆法雷", text="閃金鎮獅王之傲旅店的老闆。", about="閃金鎮、旅店老闆法雷",
                   source_url="https://warcraft.wiki.gg/wiki/Innkeeper_Farley", send=True, handled="待處理", era="永恆第一年")
    place = fake.add("region", name="沉沒之城", level="副本", filled_by="阿黑欸")
    got = mira["once"]()
    assert got["submissions"] == 1 and got["entities_added"] == 1, got
    assert fake.value("submissions", sub, "handled") == "已收成草稿" and sub["fields"]["server_id"] == sub["id"].replace("-", "")
    nid = sub["fields"]["note_id"]
    n = client.get(f"/api/v1/lore/notes/{nid}/history", headers=AUTH).json()["note"]
    assert n["about"] == ["閃金鎮", "旅店老闆法雷"] and n["status"] == "draft" and n["era"] == "永恆第一年"
    assert fake.find("lore", server_id=nid)                       # and it is in 背景知識 in the same round
    regions = {e["name"]: e for e in client.get("/api/v1/entities?kind=region", headers=AUTH).json()["items"]}
    assert regions["沉沒之城"]["origin"] == "notion"
    assert place["fields"]["server_id"] == "region:n" + place["id"].replace("-", "")


def test_notion_is_one_way_once_the_platform_is_set_up(tmp_path):
    from test_notion import FakeNotion, by_title
    fake, notion_fake = FakeMira(), FakeNotion()
    client, mira, app = make(tmp_path, fake, notion_fake)
    a = note(client, title="杜漢的煩惱", text="狗頭人佔了礦坑。")
    notion = app.state.notion
    assert notion["sync"].one_way
    notion["once"]()
    notion_fake.edit(by_title(notion_fake)["杜漢的煩惱"], 查核結果="正確", 查核者="阿黑欸")
    assert notion["once"]()["checks"] == 0
    assert client.get(f"/api/v1/lore/notes/{a['id']}/history", headers=AUTH).json()["note"]["status"] == "draft"


def test_a_name_the_game_data_does_not_have_keeps_a_submission_out_until_it_is_confirmed(tmp_path):
    from test_notion import world_db
    fake = FakeMira()
    client, mira, _ = make(tmp_path, fake, world_db=world_db(tmp_path / "world.db"))
    a = note(client, title="微風島的傳說", text="閃金鎮的老人說海上有座微風島。", about=["閃金鎮", "微風島"])
    got = mira["once"]()
    assert got and not got["errors"], (got, mira["state"]["last_error"])
    isle = fake.find("names", server_id="微風島")                   # every note's 關於 looked over
    assert fake.value("names", isle, "status") == "待查" and a["id"] in isle["fields"]["uses"]
    assert not [r for r in fake.rows("names") if r["fields"]["server_id"] == "閃金鎮"]     # the game's own name
    guide = next(p["content"] for p in fake.pages.values() if p["title"] == "給協作者的說明")
    assert "譯名查證" in guide and "不要自己翻譯" in guide
    # a submission about a name not known is turned back saying which, and the name is listed
    sub = fake.add("submissions", title="幽暗城的藥劑師", text="閃金鎮來的信提到瑟格雷德。", about="閃金鎮、瑟格雷德",
                   source_url="https://warcraft.wiki.gg/wiki/Undercity", send=True, handled="待處理", era="永恆第一年")
    got = mira["once"]()
    assert got["submissions"] == 0 and got["turned_back"] == 1, got
    assert fake.value("submissions", sub, "handled") == "退回" and "「瑟格雷德」" in sub["fields"]["handled_note"]
    row = fake.find("names", server_id="瑟格雷德")
    assert "投稿〈幽暗城的藥劑師〉" in row["fields"]["uses"] and got["names_waiting"] == 2
    # 確認 without where it comes from is not kept: said why, set back to 待查
    fake.edit("names", row, status="確認")
    got = mira["once"]()
    assert got["names_read"] == 1 and fake.value("names", row, "status") == "待查" and "出處" in row["fields"]["server_note"]
    # confirmed with its source, the submission sent again: taken in the same round
    fake.edit("names", row, status="確認", origin="任務〈幽暗城的信〉裡的 NPC 名字")
    fake.edit("submissions", sub, handled="待處理")
    got = mira["once"]()
    assert got["submissions"] == 1, got
    assert fake.value("submissions", sub, "handled") == "已收成草稿" and not row["fields"]["server_note"]
    # 改用: a submission with the wrong name is told the one to use
    fake.edit("names", isle, status="改用", use="閃金鎮")
    sub2 = fake.add("submissions", title="微風島的漁夫", text="住在微風島。", about="微風島", source_url="https://warcraft.wiki.gg/wiki/x",
                    send=True, handled="待處理", era="永恆第一年")
    got = mira["once"]()
    assert fake.value("submissions", sub2, "handled") == "退回" and "請改用「閃金鎮」" in sub2["fields"]["handled_note"]
    # nothing changed: nothing sent
    mira["once"]()
    before = len(fake.log)
    again = mira["once"]()
    assert (again["names_read"], again["names_sent"], again["submissions"]) == (0, 0, 0) and len(fake.log) == before


def quest_world(path):
    import sqlite3
    conn = sqlite3.connect(str(path))
    conn.executescript("""
        CREATE TABLE world_maps (area_id INTEGER PRIMARY KEY, ui_map_id INTEGER, parent_area_id INTEGER, name TEXT, name_zh TEXT, source_id INTEGER);
        CREATE TABLE world_npcs (npc_id INTEGER PRIMARY KEY, name TEXT, name_zh TEXT, sub_name TEXT, sub_name_zh TEXT,
            quest_starts TEXT, quest_ends TEXT);
        CREATE TABLE world_objects (object_id INTEGER PRIMARY KEY, name TEXT, name_zh TEXT, area_id INTEGER, quest_starts TEXT,
            quest_ends TEXT);
        CREATE TABLE world_quests (quest_id INTEGER PRIMARY KEY, name TEXT, name_zh TEXT, level INTEGER, area_id INTEGER,
            hidden INTEGER, next_quest INTEGER, data TEXT, text_zh TEXT);
        INSERT INTO world_maps VALUES (14, 1411, NULL, 'Durotar', '杜洛塔', 1), (12, 1429, NULL, 'Elwynn Forest', '艾爾文森林', 1);
        INSERT INTO world_npcs VALUES (3143, 'Gornek', '戈內克', NULL, NULL, '[788]', '[4641]'),
            (3287, 'Hana''zua', '哈納祖亞', NULL, NULL, NULL, '[788]'),
            (197, 'Marshal McBride', '麥克布萊德元帥', 'Marshal', '元帥', '[783]', NULL);
        INSERT INTO world_objects VALUES (1, 'Wanted Poster', '通緝令', 12, '[999]', NULL);
        INSERT INTO world_quests VALUES
            (4641, 'Your Place In The World', '你在世界上的位置', 1, 14, 0, 788, '{"races": 8589934770}', '{"description":"你好，$N。$B去找戈內克。","objectives":["和戈內克談談。"]}'),
            (788, 'Cutting Teeth', '磨練利齒', 2, 14, 0, NULL, '{"races": 8589934770}', NULL),
            (783, 'A Threat Within', '內部的威脅', 1, 12, 0, NULL, '{"races": 4294967373, "text": {"description": "We are glad you are here."}}', '{"description":"We are glad you are here.","objectives":[]}'),
            (999, 'Wanted', '通緝', 5, 12, 0, NULL, '{}', '{"description":"殺掉豺狼人。"}'),
            (1, 'Test', 'Test', 1, 12, 1, NULL, '{}', '{"description":"x"}');
    """)
    conn.commit()
    conn.close()
    return str(path)


def test_the_game_datas_quests_are_a_read_only_table_with_who_gives_and_takes_them(tmp_path):
    fake = FakeMira()
    client, mira, _ = make(tmp_path, fake, world_db=quest_world(tmp_path / "world.db"))
    note(client, title="磨練利齒", text="試煉谷的新兵要去殺野豬。", about=["磨練利齒", "試煉谷"])
    got = mira["once"]()
    assert got and not got["errors"], (got, mira["state"]["last_error"])
    assert got["quests"] == {"total": 4, "sent": 4} and got["quests_sent"] == 4     # the hidden one left out
    first = fake.find("quests", server_id="quest:4641")
    assert fake.value("quests", first, "faction") == "部落" and first["fields"]["zone"] == "杜洛塔"
    assert first["fields"]["description"] == "你好，$N。\n去找戈內克。" and first["fields"]["objectives"] == "和戈內克談談。"
    assert first["fields"]["finishers"] == "戈內克（NPC 3143）" and first["fields"]["next"] == "磨練利齒（quest:788）"
    teeth = fake.find("quests", server_id="quest:788")
    assert teeth["fields"]["starters"] == "戈內克（NPC 3143）" and teeth["fields"]["finishers"] == "哈納祖亞（NPC 3287）"
    assert teeth["fields"]["prev"] == "你在世界上的位置（quest:4641）" and fake.value("quests", teeth, "lang") == "沒有"
    assert teeth["fields"]["lore_count"] == 1 and not teeth["fields"]["accepted"]
    threat = fake.find("quests", server_id="quest:783")
    assert fake.value("quests", threat, "faction") == "聯盟" and fake.value("quests", threat, "lang") == "只有英文"
    assert threat["fields"]["starters"] == "麥克布萊德元帥（NPC 197，元帥）" and threat["fields"]["description"] == "We are glad you are here."
    wanted = fake.find("quests", server_id="quest:999")
    assert fake.value("quests", wanted, "faction") == "共用" and wanted["fields"]["starters"] == "物件：通緝令"
    guide = next(p["content"] for p in fake.pages.values() if p["title"] == "給協作者的說明")
    assert "遊戲任務" in guide and "quest:任務ID" in guide
    # nothing changed: nothing sent; a player taking a quest sends its row again
    before = len(fake.log)
    assert mira["once"]()["quests_sent"] == 0 and len(fake.log) == before
    conn = open_db(str(tmp_path / "m.db"))
    with conn:
        conn.execute("INSERT INTO events (event_id, character_id, event_type, timestamp, payload_json, received_at) VALUES "
                     "('e1', 'c1', 'QUEST_ACCEPTED', '2027-01-02T00:00:00Z', ?, '2027-01-02T00:00:00Z')", (json.dumps({"quest_id": 788}),))
    again = mira["once"]()
    assert again["quests_sent"] == 1 and fake.find("quests", server_id="quest:788")["fields"]["accepted"] is True
