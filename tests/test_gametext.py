"""遊戲內文字 (gametext.py): what the game's people say and write, each text kept once, from the events players' addons send."""
import sqlite3

from conftest import AUTH, READ_TOKEN
from test_world import importer_main, source  # noqa: F401  (the world data fixture)

READ = {"Authorization": f"Bearer {READ_TOKEN}"}


def ev(i, etype, payload, cid="char-1", ts="2026-12-24T10:00:00+08:00"):
    return {"event_id": f"inst-g:{i:010d}", "character_id": cid, "event_type": etype, "timestamp": ts,
            "payload": {"map_id": 1436, "zone_name": "西部荒野", **payload}}


def send(client, events):
    r = client.post("/api/v1/events/batch", json={"schema_version": 1, "device_id": "pc", "events": events}, headers=AUTH)
    assert r.status_code == 200, r.text


def test_texts_are_kept_once_with_who_said_them_and_where(tmp_path, source):  # noqa: F811
    from fastapi.testclient import TestClient
    from app.main import create_app
    world = tmp_path / "world.db"
    assert importer_main(["import", "--source", "norgannondb", "--path", str(source), "--out", str(world)]) == 0
    db = tmp_path / "server.db"
    client = TestClient(create_app(str(db), AUTH["Authorization"][7:], READ_TOKEN, str(world)))
    with sqlite3.connect(db) as c:                       # a player's character, whose name is not to be kept
        c.execute("INSERT INTO characters (id, name, created_at, updated_at) VALUES ('char-1', '測試德魯伊', 'x', 'x')")
    send(client, [
        ev(1, "GAME_TEXT", {"kind": "gossip", "text": "你好，測試德魯伊。要來點派嗎？", "npc_id": 235, "npc_name": "薩爾瑪·薩丁",
                            "sub_name": "廚師", "subzone": "薩丁農場"}),
        ev(2, "GAME_TEXT", {"kind": "quest_detail", "text": "去找那尊舊獅子雕像。\n\n\n\n找到雕像。", "quest_id": 9,
                            "quest_name": "第一步", "npc_id": 235, "npc_name": "薩爾瑪·薩丁"}),
        ev(3, "GAME_TEXT", {"kind": "quest_reward", "text": "做得好，測試德魯伊！", "quest_id": 9, "npc_id": 235}),
        ev(4, "GAME_TEXT", {"kind": "book", "text": "第一頁的字。", "item": "西部荒野的歷史", "page": 1}),
        ev(5, "GAME_TEXT", {"kind": "yell", "text": "讓開，你這個測試德魯伊！", "npc_id": 547, "npc_name": "巨型血牙野豬"}),
        ev(6, "NPC_SPEECH", {"kind": "yell", "speaker": "范克里夫", "npc_id": 639, "text": "你們會死在這裡！", "target": "鈴"}),
        ev(7, "QUEST_ACCEPTED", {"quest_id": 9, "quest_name": "第一步", "description": "去找雕像。", "objectives_text": "找到雕像。"}),
        ev(8, "NPC_INTERACTION", {"kind": "merchant", "npc_id": 547, "npc_name": "巨型血牙野豬", "sub_name": "野豬肉商"}),
        ev(9, "LOCATION_SAMPLE", {}),
    ])
    send(client, [ev(10, "GAME_TEXT", {"kind": "gossip", "text": "你好，測試德魯伊。要來點派嗎？", "npc_id": 235,
                                       "npc_name": "薩爾瑪·薩丁"}, cid="char-2", ts="2026-12-25T10:00:00+08:00")])
    s = client.get("/api/v1/gametext/summary", headers=READ).json()
    assert s["total"] == 9 and s["kinds"]["gossip"] == {"name": "對話視窗", "count": 1} and s["kinds"]["title"]["count"] == 2
    assert s["npcs"] == 3 and s["quests"] == 1
    gossip = client.get("/api/v1/gametext?kind=gossip", headers=READ).json()["items"]
    assert len(gossip) == 1 and gossip[0]["text"] == "你好，$N。要來點派嗎？" and gossip[0]["times"] == 2
    assert gossip[0]["subzone"] == "薩丁農場" and gossip[0]["last_at"].startswith("2026-12-25")
    detail = client.get("/api/v1/gametext?quest_id=9&kind=quest_detail", headers=READ).json()["items"][0]
    assert detail["text"] == "去找那尊舊獅子雕像。\n\n找到雕像。" and detail["speaker"] == "薩爾瑪·薩丁"
    assert client.get("/api/v1/gametext?q=范克里夫", headers=READ).json()["items"][0]["text"] == "你們會死在這裡！"
    assert client.get("/api/v1/gametext?q=$N", headers=READ).json()["total"] == 3     # no character's name is kept
    assert client.get("/api/v1/gametext?zone=薩丁農場", headers=READ).json()["total"] == 2    # the window and the title it showed
    assert client.get("/api/v1/gametext?kind=nope", headers=READ).status_code == 422
    assert client.get("/api/v1/gametext").status_code == 401
    # the world's pages fill from it what the game data lacks
    q = client.get("/api/v1/world/quests/9", headers=READ).json()
    assert q["description"] == "去找那尊舊獅子雕像。\n\n找到雕像。"
    assert q["game_text"]["quest_reward"] == "做得好，$N！" and q["game_text"]["quest_log"] == "去找雕像。\n\n找到雕像。"
    npc = client.get("/api/v1/world/npcs/547", headers=READ).json()
    assert npc["title"] == "野豬肉商" and npc["said"][0]["text"] == "讓開，你這個$N！"
    assert "game_text" not in client.get("/api/v1/world/quests/10", headers=READ).json()
    # events already kept when the store is made are read once, at start
    with sqlite3.connect(db) as c:
        c.execute("DELETE FROM game_texts")
        c.execute("DELETE FROM game_text_state")
    client = TestClient(create_app(str(db), AUTH["Authorization"][7:], READ_TOKEN, str(world)))
    assert client.get("/api/v1/gametext/summary", headers=READ).json()["total"] == 9
    send(client, [ev(10, "GAME_TEXT", {"kind": "gossip", "text": "再一次", "npc_id": 235})])   # already sent: nothing new
    assert client.get("/api/v1/gametext/summary", headers=READ).json()["total"] == 9
