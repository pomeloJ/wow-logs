"""虛擬居民 (residents.py): a card for each of the world's people, built on the game data, checked in Notion's 居民卡."""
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
    fake.edit(row, 查核結果="正確", 查核者="阿黑欸")
    notion["once"]()
    assert client.get("/api/v1/residents/npc:235", headers=READ).json()["confirmed_by"] == ["阿黑欸"]
    assert prop(row, "狀態") == "已確認"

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
    fake.edit("residents", row, race="人類", class_name="沒有職業", check_result="正確", checker="阿黑欸")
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
