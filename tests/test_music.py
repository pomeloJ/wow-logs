import json
import time

from conftest import READ_TOKEN
from test_groups import seed


def test_tracks_are_described_and_a_model_says_which_plays_from_when(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from conftest import TOKEN
    asked = []

    def llm(cfg, system, user):
        asked.append((system, user))
        if len(asked) == 1:
            return "讓我想想"                         # not JSON: asked once more
        return json.dumps({"cues": [
            {"t": "2026-11-22T12:09:00Z", "track": ids["fight"], "why": "有人倒下"},
            {"t": "2026-11-22T12:02:00Z", "track": ids["road"], "why": "集合"},
            {"t": "2026-11-22T12:03:00Z", "track": ids["road"], "why": "還是趕路"},          # changes nothing
            {"t": "2026-11-22T12:05:00Z", "track": 999, "why": "沒有這首"},
            {"t": "不是時間", "track": ids["road"]},
            {"t": "2030-01-01T00:00:00Z", "track": ids["road"], "why": "收尾" + "很長" * 60}]})    # after the end: at the end
    app = create_app(str(tmp_path / "music.db"), TOKEN, READ_TOKEN, narration_llm=llm)
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    seed(lan)
    A = "/api/v1/admin/narration"
    tok = lan.get(A + "/sessions").json()["items"][0]["token"]
    span = lan.get(f"{A}/sessions/{tok}").json()

    # a track says what it is for, in tags and a few words
    road = lan.post(A + "/music", params={"name": "Road", "moods": "calm,town", "tags": "魯特琴， 慢 、慢,", "about": " 溫暖  的 營火 "}, content=b"ID3" + b"\x00" * 64).json()
    assert (road["moods"], road["tags"], road["about"]) == (["calm", "town"], ["魯特琴", "慢"], "溫暖 的 營火")
    fight = lan.post(A + "/music", params={"name": "Fight", "moods": "boss"}, content=b"\xff\xfb" + b"\x01" * 40).json()
    assert (fight["tags"], fight["about"]) == ([], "")
    fight = lan.put(f"{A}/music/{fight['id']}", json={"name": "Fight", "moods": ["boss", "danger"], "volume": 0.3, "tags": ["戰鼓", "快", "戰鼓"], "about": "一百四十拍"}).json()
    assert (fight["moods"], fight["tags"], fight["about"]) == (["boss", "danger"], ["戰鼓", "快"], "一百四十拍")
    ids = {"road": road["id"], "fight": fight["id"]}

    # nothing chosen yet: the replay goes by the mood of the moment
    lan.put(f"{A}/sessions/{tok}/music", params={"on": True})
    got = web.get(f"/api/v1/shared/party/{tok}/music").json()
    assert [t["id"] for t in got["tracks"]] == [road["id"], fight["id"]] and got["cues"] == []
    assert lan.get(f"{A}/sessions/{tok}/score").json() == {"cues": [], "author": None, "updated_at": None}
    assert web.get(f"{A}/sessions/{tok}/score").status_code == 404 and web.post(f"{A}/sessions/{tok}/score").status_code == 404
    assert lan.post(f"{A}/sessions/{tok}/score").status_code == 409                      # no model set

    # the model chooses, told the library; what it answers is read as data
    lan.put(A + "/settings", json={"llm_key": "sk-secret-0123456789", "llm_model": "M"})
    lan.post(f"{A}/sessions/{tok}/score")
    for _ in range(300):
        job = lan.get(f"{A}/sessions/{tok}").json()["jobs"].get("score|all")
        if job and job["state"] != "running":
            break
        time.sleep(0.02)
    assert job["state"] == "done" and "3 段" in job["message"] and "2 首" in job["message"], job
    assert len(asked) == 2 and "曲庫" in asked[1][1] and f"- {road['id']}｜Road｜趕路、野外、飛行、城鎮、休息、交任務｜魯特琴、慢｜溫暖 的 營火" in asked[1][1]
    assert f"- {fight['id']}｜Fight｜首領戰、危機（有人倒下、被圍）｜戰鼓、快｜一百四十拍" in asked[1][1] and "排背景音樂" in asked[1][1]
    kept = lan.get(f"{A}/sessions/{tok}/score").json()
    assert kept["author"] == "M" and [(c["track"], c["name"]) for c in kept["cues"]] == [(road["id"], "Road"), (fight["id"], "Fight"), (road["id"], "Road")]
    assert kept["cues"][0]["t"] == span["started_at"][:19] + "Z" and kept["cues"][1]["t"] == "2026-11-22T12:09:00Z" and kept["cues"][0]["why"] == "集合"
    assert kept["cues"][2]["t"] == span["ended_at"][:19] + "Z" and len(kept["cues"][2]["why"]) == 80
    assert web.get(f"/api/v1/shared/party/{tok}/music").json()["cues"] == [{"t": c["t"], "track": c["track"]} for c in kept["cues"]]

    # by hand; a track that is gone takes its cues with it; and back to the mood of the moment
    assert lan.put(f"{A}/sessions/{tok}/score", json={"cues": [{"t": "2026-11-22T12:10:00Z", "track": fight["id"]}, {"t": "2026-11-22T12:12:00Z", "track": road["id"]}]}
                   ).json()["author"] == "後台"
    lan.delete(f"{A}/music/{fight['id']}")
    assert [c["track"] for c in web.get(f"/api/v1/shared/party/{tok}/music").json()["cues"]] == [road["id"]]
    assert lan.delete(f"{A}/sessions/{tok}/score").json() == {"removed": True} and web.get(f"/api/v1/shared/party/{tok}/music").json()["cues"] == []
    page, replay = lan.get("/admin/narration").text, web.get("/assets/replay.js").text
    assert "排配樂" in page and "musicTags" in page and "CUES" in replay and "dangerTill" in replay
