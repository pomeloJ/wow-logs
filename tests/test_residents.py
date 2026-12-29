"""虛擬居民 (residents.py): a card for each of the world's people, built on the game data, checked in Notion's 居民卡."""
import json
import sqlite3
from contextlib import contextmanager
from datetime import date

from conftest import AUTH, READ_TOKEN, TOKEN
from test_notion import ROOT, FakeNotion, by_title, prop
from test_world import importer_main, source  # noqa: F401  (the world data fixture)

READ = {"Authorization": f"Bearer {READ_TOKEN}"}
CARD = {"npc_id": 235, "town": "西部荒野", "personality": "熱心、愛操心，覺得沒有一頓熱湯解決不了的事。",
        "speech": "講話直，常用吃的打比方。", "phrases": ["先吃飽再說。", "肝要新鮮的才行。"], "routine": "天亮就在灶前忙。",
        "people": "和農場的人都熟。", "worries": "野豬越來越多。", "topics": ["西部荒野", "薩丁農場"],
        "sources": ["依遊戲任務文字整理（quest:10），個性和作息是推想，未經查核"]}


def make(tmp_path, source, fake=None):  # noqa: F811
    from fastapi.testclient import TestClient
    from app.main import create_app
    world = tmp_path / "world.db"
    assert importer_main(["import", "--source", "norgannondb", "--path", str(source), "--out", str(world)]) == 0
    app = create_app(str(tmp_path / "r.db"), TOKEN, READ_TOKEN, str(world), notion_client=fake,
                     notion_page=ROOT if fake else None)
    return TestClient(app), getattr(app.state, "notion", None)


def test_a_card_is_built_on_the_game_data_and_shows_the_npc_s_own_words(tmp_path, source):  # noqa: F811
    client, _ = make(tmp_path, source)
    assert client.put("/api/v1/residents", json=CARD, headers=READ).status_code in (401, 403)
    card = client.put("/api/v1/residents", json=CARD, headers=AUTH).json()
    assert (card["id"], card["name"], card["name_en"], card["faction"], card["role"], card["level"], card["quests"]) == \
        ("npc:235", "薩爾瑪·薩丁", "Salma Saldean", "聯盟", "廚師", 10, [10])
    assert card["status"] == "draft" and card["version"] == 1 and card["town"] == "region:40"
    got = client.get("/api/v1/residents/npc:235", headers=READ).json()
    assert got["quotes"] == [{"quest_id": 10, "quest": "野豬肝餡餅", "text": "帶八個肝來。"}]
    assert client.get("/api/v1/residents", params={"town": "西部荒野"}, headers=READ).json()["total"] == 1
    assert client.get("/api/v1/residents", params={"q": "salma"}, headers=READ).json()["total"] == 1

    # the same words again: nothing new; other words: a new version, a draft
    assert client.put("/api/v1/residents", json=CARD, headers=AUTH).json()["version"] == 1
    client.post("/api/v1/residents/npc:235/confirm", headers=AUTH)
    assert client.get("/api/v1/residents/npc:235", headers=READ).json()["status"] == "confirmed"
    again = client.put("/api/v1/residents", json={**CARD, "worries": "肝不夠了。"}, headers=AUTH).json()
    assert (again["version"], again["status"], again["confirmed_by"]) == (2, "draft", [])

    assert client.put("/api/v1/residents", json={**CARD, "npc_id": 999999}, headers=AUTH).status_code == 422
    assert client.put("/api/v1/residents", json={**CARD, "town": "沒有這裡"}, headers=AUTH).status_code == 422


def test_cards_go_to_notion_and_a_check_there_confirms_or_holds_back(tmp_path, source):  # noqa: F811
    fake = FakeNotion()
    client, notion = make(tmp_path, source, fake)
    client.put("/api/v1/residents", json=CARD, headers=AUTH)
    report = notion["once"]()
    assert report and not report["errors"], notion["state"]["last_error"] or report["errors"]
    assert report["residents_created"] == 1
    row = by_title(fake, "居民卡")["薩爾瑪·薩丁"]
    assert (prop(row, "陣營"), prop(row, "身分"), prop(row, "口頭禪"), prop(row, "給的任務"), prop(row, "查核結果")) == \
        ("聯盟", "廚師", "先吃飽再說。／肝要新鮮的才行。", "quest:10", "未查核")
    region = next(r for r in fake.rows("地區") if prop(r, "名稱") == "西部荒野")
    assert prop(row, "城鎮") == [next(k for k, b in fake.blocks.items() if b is region)]
    assert "帶八個肝來" in fake.text(row) and "不要照念" in fake.text(row)
    residents = next(k for k in fake.blocks[ROOT]["kids"] if fake.blocks[k]["title"] == "虛擬居民")
    assert any(fake.blocks[k].get("title") == "居民卡" for k in fake.blocks[residents]["kids"])

    fake.log.clear()
    assert notion["once"]()["residents_updated"] == 0
    assert all(m == "GET" or p.endswith("/query") for m, p in fake.log)

    fake.edit(row, 查核結果="需要修改", 查核說明="口頭禪太像任務原文", 建議改法="換成自己的話", 查核者="阿黑欸")
    assert notion["once"]()["resident_checks"] == 1
    card = client.get("/api/v1/residents/npc:235", headers=READ).json()
    assert card["check"] == "fix" and card["checks"][0]["suggestion"] == "換成自己的話" and card["checks"][0]["version"] == 1
    assert prop(row, "查核結果") == "需要修改"                       # the checker's: not written over

    # put right on the server: a new version, its check in Notion started over
    client.put("/api/v1/residents", json={**CARD, "phrases": ["湯要趁熱喝。"]}, headers=AUTH)
    notion["once"]()
    assert (prop(row, "查核結果"), prop(row, "版本"), prop(row, "口頭禪")) == ("未查核", 2, "湯要趁熱喝。")
    assert notion["once"]()["resident_checks"] == 0                   # its own reset is not read as a check
    fake.edit(row, 查核結果="正確", 查核者="阿黑欸")                     # 正確 with nothing it rests on: not passed
    notion["once"]()
    card = client.get("/api/v1/residents/npc:235", headers=READ).json()
    assert card["status"] == "draft" and "查核依據" in card["check_note"]
    fake.edit(row, 查核結果="正確", 查核依據="quest:10 的任務文字", 查核者="阿黑欸")
    notion["once"]()
    card = client.get("/api/v1/residents/npc:235", headers=READ).json()
    assert card["confirmed_by"] == ["阿黑欸"] and "通過自動檢查" in card["check_note"]
    assert prop(row, "狀態") == "已確認"
    assert json.loads(card["checks"][0]["auto"])["problems"] == []      # what let it pass, kept

    fake.edit(row, 查核結果="需要修改", 查核說明="不像他", 查核者="站長")   # found wrong after it passed: a draft again
    notion["once"]()
    card = client.get("/api/v1/residents/npc:235", headers=READ).json()
    assert (card["status"], card["check"], card["confirmed_by"]) == ("draft", "fix", [])
    assert "改回草稿" in card["check_note"] and prop(row, "狀態") == "草稿"

    fake.edit(row, 名字="亂改")                                        # a server column: put back
    notion["once"]()
    assert prop(row, "名字") == "薩爾瑪·薩丁"


def test_an_event_that_comes_again_has_its_next_day(tmp_path, source):  # noqa: F811
    from app.lore import next_on
    fri = date(2026, 12, 25)
    assert next_on("每週日 14:00", fri) == date(2026, 12, 27) and next_on("每週五", fri) == fri
    assert next_on("每月第1個週日", fri) == date(2027, 1, 3) and next_on("每月第四個週六", fri) == date(2026, 12, 26)
    assert next_on("2027-03", fri) == date(2027, 3, 1) and next_on("每週八", fri) is None
    client, _ = make(tmp_path, source)
    note = {"title": "荊棘谷釣魚大賽", "text": "每週日下午在藏寶海灣。", "about": ["藏寶海灣"], "kind": "event", "on": "每週日 14:00"}
    assert client.put("/api/v1/lore/notes", json=note, headers=AUTH).json()["on"] == "每週日 14:00"
    assert client.put("/api/v1/lore/notes", json={**note, "on": "每週八"}, headers=AUTH).status_code == 422


def test_race_and_class_go_to_the_platform_and_what_a_collaborator_fills_is_kept(tmp_path, source):  # noqa: F811
    """居民卡's 種族 and 職業: a trainer's class from what the game calls it; what someone else fills on the platform is
    read back onto the card, with no new version and the checks left as they are."""
    import sqlite3
    from fastapi.testclient import TestClient
    from app.main import create_app
    from app import residents as R
    from test_mira import WS, FakeMira
    world = tmp_path / "world.db"
    assert importer_main(["import", "--source", "norgannondb", "--path", str(source), "--out", str(world)]) == 0
    fake = FakeMira()
    app = create_app(str(tmp_path / "r.db"), TOKEN, READ_TOKEN, str(world), mira_client=fake, mira_workspace=WS)
    client, mira = TestClient(app), app.state.mira
    card = client.put("/api/v1/residents", json=CARD, headers=AUTH).json()
    assert (card["race"], card["class_name"]) == (None, None)            # a cook: the game data says neither
    report = mira["once"]()
    assert report and not report["errors"], report["errors"]
    row = fake.find("residents", server_id="npc:235")
    assert fake.value("residents", row, "race") in ("", None) and fake.value("residents", row, "class_name") in ("", None)
    fake.edit("residents", row, race="人類", class_name="沒有職業", check_result="正確", check_basis="任務 quest:10", checker="阿黑欸")
    report = mira["once"]()
    assert report.get("resident_kin") == 1 and report["resident_checks"] == 1
    got = client.get("/api/v1/residents/npc:235", headers=READ).json()
    assert (got["race"], got["class_name"], got["version"], got["status"]) == ("人類", "沒有職業", 1, "confirmed")
    mira["once"]()                                                        # sent back as it is: not read again as a change
    assert fake.value("residents", row, "race") == "人類" and fake.value("residents", row, "check_result") == "正確"
    assert client.get("/api/v1/residents/npc:235", headers=READ).json()["race"] == "人類"

    with sqlite3.connect(tmp_path / "r.db") as c:                         # a trainer, its class not said: the game's
        c.row_factory = sqlite3.Row
        c.execute("UPDATE residents SET role_en='Priest Trainer', class_name=NULL")
        R.ensure(c)
        assert c.execute("SELECT class_name FROM residents").fetchone()[0] == "牧師"


def test_a_collaborator_adds_a_card_and_changes_a_draft_on_the_platform(tmp_path, source):  # noqa: F811
    """A row a collaborator adds to 居民卡 becomes a card (the game's part from the game data), her row its own; a draft
    she changes there is a new version; one not taken is left as written, with why in 查核紀錄. 性別, 推想 and
    人際關係 go both ways."""
    from fastapi.testclient import TestClient
    from app.main import create_app
    from test_mira import WS, FakeMira
    world = tmp_path / "world.db"
    assert importer_main(["import", "--source", "norgannondb", "--path", str(source), "--out", str(world)]) == 0
    fake = FakeMira()
    app = create_app(str(tmp_path / "r.db"), TOKEN, READ_TOKEN, str(world), mira_client=fake, mira_workspace=WS)
    client, mira = TestClient(app), app.state.mira
    client.put("/api/v1/residents", json=CARD, headers=AUTH)
    assert not mira["once"]()["errors"]

    no_id = fake.add("residents", name="誰", personality="很兇。")
    again = fake.add("residents", name="薩爾瑪", npc_id=235, personality="很兇。")
    bad_tie = fake.add("residents", npc_id=547, personality="很兇。", relations="薩爾瑪·薩丁｜好朋友｜任務")
    nowhere = fake.add("residents", npc_id=999999, personality="很兇。")
    report = mira["once"]()
    assert not report["errors"], report["errors"]
    assert report["residents_refused"] == 4 and client.get("/api/v1/residents", headers=READ).json()["total"] == 1
    said = {k: fake.value("residents", r, "check_log") for k, r in
            (("no_id", no_id), ("again", again), ("bad_tie", bad_tie), ("nowhere", nowhere))}
    assert "NPC ID" in said["no_id"] and "npc:235" in said["again"] and "關係要是" in said["bad_tie"] and "999999" in said["nowhere"]
    assert fake.value("residents", bad_tie, "relations") == "薩爾瑪·薩丁｜好朋友｜任務"      # left as she wrote it
    assert len(fake.rows("residents")) == 5

    fake.edit("residents", bad_tie, relations="薩爾瑪·薩丁｜仇人｜推想：牠吃了她的豬", name="大野豬", gender="不明",
              phrases="呼嚕。／哼！", topics="西部荒野、豬", guesses="牠其實怕火。", written_by="阿黑欸")
    report = mira["once"]()
    assert not report["errors"], report["errors"]
    assert report.get("residents_taken") == 1 and report["residents_created"] == 1
    got = client.get("/api/v1/residents/npc:547", headers=READ).json()
    assert (got["name"], got["status"], got["version"], got["written_by"], got["gender"], got["phrases"], got["topics"]) == \
        ("巨型血牙野豬", "draft", 1, "阿黑欸", "不明", ["呼嚕。", "哼！"], ["西部荒野", "豬"])
    assert (got["guesses"], got["relations"]) == ("牠其實怕火。", "薩爾瑪·薩丁｜仇人｜推想：牠吃了她的豬")
    assert len(fake.rows("residents")) == 5                               # her row is the card's, none made beside it
    assert fake.value("residents", bad_tie, "server_id") == "npc:547" and fake.value("residents", bad_tie, "name") == "巨型血牙野豬"
    mira["once"]()
    assert client.get("/api/v1/residents/npc:547", headers=READ).json()["version"] == 1      # sent back: not a change

    fake.edit("residents", bad_tie, worries="冬天快到了。")               # a draft changed there: a new version
    report = mira["once"]()
    got = client.get("/api/v1/residents/npc:547", headers=READ).json()
    assert report.get("residents_changed") == 1 and (got["version"], got["worries"], got["written_by"]) == (2, "冬天快到了。", "阿黑欸")
    assert fake.value("residents", bad_tie, "version") == 2

    salma = fake.find("residents", server_id="npc:235")                  # a confirmed card: only through its checks
    client.post("/api/v1/residents/npc:235/confirm", headers=AUTH)
    mira["once"]()
    fake.edit("residents", salma, worries="沒有了。")
    mira["once"]()
    assert client.get("/api/v1/residents/npc:235", headers=READ).json()["version"] == 1
    assert fake.value("residents", salma, "worries") == "野豬越來越多。"
    fake.edit("residents", salma, gender="女")                            # who it is: kept, no new version
    mira["once"]()
    got = client.get("/api/v1/residents/npc:235", headers=READ).json()
    assert (got["gender"], got["version"], got["status"]) == ("女", 1, "confirmed")


class _World:
    """A world database of a few rows, for lint."""
    def __init__(self, path):
        self.path = path
        with self.conn() as c:
            c.execute("CREATE TABLE world_quests (quest_id INTEGER, name_zh TEXT, text_zh TEXT)")
            c.execute("CREATE TABLE world_npcs (npc_id INTEGER, name_zh TEXT, quest_starts TEXT, quest_ends TEXT)")
            c.execute("INSERT INTO world_quests VALUES (10, '野豬肝餡餅', ?)",
                      (json.dumps({"description": "我丈夫最愛吃野豬肝餡餅了，可是我們家的肝早就用完了，請幫我帶八個肝來。"}),))
            c.execute("INSERT INTO world_quests VALUES (11, '別人的事', '{}')")
            c.executemany("INSERT INTO world_npcs VALUES (?,?,?,?)",
                          [(235, "薩爾瑪·薩丁", "[10]", "[]"), (236, "法默·薩丁", "[]", "[10]"), (300, "路人", "[11]", "[]")])

    def available(self):
        return True

    @contextmanager
    def conn(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        finally:
            c.close()


def test_the_server_s_own_look_at_a_card_finds_only_what_has_one_answer(tmp_path):
    from app import residents
    world = _World(str(tmp_path / "w.db"))
    db = sqlite3.connect(str(tmp_path / "r.db"))
    db.row_factory = sqlite3.Row
    residents.ensure(db)
    good = {"npc_id": 235, "quests": [10], "gender": "女", "personality": "熱心，愛操心。", "speech": "講話直。",
            "phrases": ["先吃飽再說。"], "relations": "法默·薩丁｜家人｜任務 quest:10\n路過的旅人｜客人｜推想：常來"}
    got = residents.lint(db, world, good)
    assert got["problems"] == [] and len(got["passed"]) == 3

    bad = {**good, "phrases": ["我們家的肝早就用完了，請幫我帶八個肝來！"], "speech": "叫 $N 過來。",
           "worries": "譯名未確認的事", "gender": "不明", "personality": "她很熱心，其他人都喜歡。",
           "relations": "法莫｜家人｜任務\n路人｜鄰居｜任務 quest:12\n冒險者｜客人｜遊戲內文字"}
    found = "\n".join(residents.lint(db, world, bad)["problems"])
    assert "口頭禪跟〈野豬肝餡餅〉的原文" in found and "說話方式" in found and "譯名未確認" in found
    assert "「法莫｜家人｜任務」的對象" in found and "quest:12" in found and "「冒險者｜" not in found
    assert "個性" in found and "不要用「他」「她」" in found
    assert residents.lint(db, world, {**good, "gender": "不明", "personality": "其他人都喜歡薩爾瑪。"})["problems"] == []


def test_a_week_s_sample_of_passed_cards_is_a_work_order_for_the_owner(tmp_path, source):  # noqa: F811
    from fastapi.testclient import TestClient
    from app.main import create_app
    from test_mira import WS, FakeMira
    world = tmp_path / "world.db"
    assert importer_main(["import", "--source", "norgannondb", "--path", str(source), "--out", str(world)]) == 0
    fake = FakeMira()
    app = create_app(str(tmp_path / "r.db"), TOKEN, READ_TOKEN, str(world), mira_client=fake, mira_workspace=WS)
    client, mira = TestClient(app), app.state.mira
    client.put("/api/v1/residents", json=CARD, headers=AUTH)
    assert mira["once"]().get("resident_sample") is None                 # nothing passed yet: none
    client.post("/api/v1/residents/npc:235/confirm", headers=AUTH)
    report = mira["once"]()
    assert not report["errors"], report["errors"] and report["resident_sample"] == 1
    task = next(r for r in fake.rows("tasks") if fake.value("tasks", r, "title").startswith("居民卡抽查"))
    assert "薩爾瑪·薩丁" in fake.value("tasks", task, "detail")
    assert mira["once"]().get("resident_sample") is None                 # once a week
    assert client.get("/api/v1/residents/npc:235", headers=READ).json()["guess_voice"].startswith("「推想」")
