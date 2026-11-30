import json
import time
from datetime import datetime, timedelta, timezone

from conftest import READ_TOKEN
from test_groups import seed

T0 = datetime(2026, 11, 22, 12, 0, 0, tzinfo=timezone.utc)
at = lambda s: (T0 + timedelta(seconds=s)).strftime("%Y-%m-%dT%H:%M:%SZ")                     # noqa: E731
ms = lambda s: (T0 + timedelta(seconds=s)).timestamp() * 1000                                 # noqa: E731


def a_film():
    """An hour told in 100 seconds: ten minutes of road in 5 seconds, a fight of a minute in 20, the way home in 75."""
    from app.film import Film
    return Film([(ms(0), 0), (ms(600), 5), (ms(660), 25), (ms(3600), 100)], 100)


def test_a_moment_has_its_second_of_the_film_and_back():
    film = a_film()
    assert film.at(at(0)) == 0 and film.at(at(300)) == 2.5 and film.at(at(630)) == 15 and film.at(at(9999)) == 100
    assert film.at(at(-50)) == 0 and film.total == 100
    assert film.real(15) == T0 + timedelta(seconds=630) and film.real(500) == T0 + timedelta(seconds=3600)
    from app.film import Film
    back = Film([(ms(0), 0), (ms(10), 8), (ms(20), 6), (ms(30), 9)])                    # a film never runs backwards
    assert back.sec == [0, 8, 8, 9] and back.total == 9


def test_moments_that_fall_together_on_the_film_are_told_together():
    from app.film import quiet, slots
    film = a_film()
    plan = [{"t": at(60), "what": "出發"}, {"t": at(200), "what": "接任務"}, {"t": at(420), "what": "有人加入"},        # 0.5, 1.7, 3.5: one breath
            {"t": at(606), "by": at(654), "what": "首領戰"},                                                      # 7 to 23
            {"t": at(700), "what": "升級"}, {"t": at(710), "what": "交任務"}]                                       # 26.0, 26.3, then quiet
    got = slots(plan, film)
    assert [x["what"] for x in got] == ["出發；接任務；有人加入", "首領戰", "升級", "交任務"]
    assert got[0]["t"] == at(60) and "by" not in got[0] and got[0]["chars"] == 26          # 6.1 seconds of film before the fight
    assert got[1]["by"] == at(654) and got[1]["chars"] == 55                               # the fight is long enough to be told within
    assert got[2]["t"] == at(700) and got[3]["t"] > at(1100) and got[3]["chars"] == 49     # the second told eleven seconds on, the film being quiet
    spots = quiet(got, film)
    assert len(spots) == 4 and all(s > T0 + timedelta(seconds=1500) for s in spots)        # asides only where the film is silent: on the way home


def test_what_the_replay_has_no_room_for_is_not_kept():
    from app.film import fit, silences, spread
    film = a_film()
    long = "這一句很長" * 10                                                               # fifty characters: ten seconds and more
    lines = [{"t": at(60), "text": long}, {"t": at(200), "text": long},                    # 1.2 seconds apart on the film
             {"t": at(300), "aside": True, "text": long},                                  # no silence for it
             {"t": at(606), "by": at(654), "text": long},
             *({"t": at(900), "aside": True, "text": long} for _ in range(9))]              # seven fit in the way home
    told = spread(lines, film)
    assert [x["i"] for x in told][:3] == [0, 1, 3] and 2 not in {x["i"] for x in told}
    got = fit(lines, film)
    assert got["cut"] == 3 and len(got["lines"]) == 10 and [x[0] for x in got["tight"]] == [0, 1]
    assert got["tight"][0][1] == 14                                                        # a second of room: a few characters
    assert silences(got["lines"], film) == [] and [(round(a, 1), b) for a, b in silences(lines[:4], film)] == [(17.6, 100)]


def test_asides_crowding_one_silence_are_moved_to_the_ones_that_have_room():
    from app.film import fit, settle
    film = a_film()
    talk = "閒聊閒聊" * 10                                                                 # forty characters: 8.7 seconds
    lines = [{"t": at(60), "text": "出發了。"},                                             # 0.5
             *({"t": at(120), "aside": True, "text": f"{n}" + talk} for n in range(4)),     # all four before the fight: room for none there
             {"t": at(606), "by": at(654), "text": "首領戰開打。"},                          # 7 to 23
             {"t": at(2400), "text": "回程。"}]                                             # 69: 46 seconds of silence before it, 29 after
    assert fit(lines, film)["cut"] == 4
    got = settle(lines, film)
    assert fit(got, film)["cut"] == 0 and [x["text"][0] for x in got if x.get("aside")] == ["0", "1", "2", "3"]
    where = [x["t"] for x in got if x.get("aside")]                                        # after the fight, the nearest silence with room;
    assert all(at(654) < t < at(2400) for t in where[:3]) and where[3] > at(2400)          # and one for the way home, silent otherwise
    assert settle(got, film) == got and lines[1]["t"] == at(120)                           # settled once is settled; what was given is untouched
    hasty = settle([{"t": at(606), "by": at(612), "text": "這一句要講十秒" * 7}, {"t": at(2400), "by": at(3000), "text": "回程。"}], film)
    assert "by" not in hasty[0] and hasty[1]["by"] == at(3000)                             # two seconds of film are no room for ten of talk


def test_the_back_office_writes_and_speaks_to_the_room_the_film_has(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from conftest import TOKEN
    asked, spoken = [], []

    def llm(cfg, system, user):
        asked.append(user)
        return json.dumps({"overview": "概況", "lines": [{"t": span["started_at"], "text": "開場，隊伍出發了。"},
                                                         *({"t": span["started_at"], "aside": True, "text": "閒聊" * 20} for _ in range(6))]})

    def tts(cfg, text):
        spoken.append(text)
        return b"ID3" + text.encode()
    app = create_app(str(tmp_path / "film.db"), TOKEN, READ_TOKEN, narration_llm=llm, narration_tts=tts)
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    seed(lan)
    A = "/api/v1/admin/narration"
    tok = lan.get(A + "/sessions").json()["items"][0]["token"]
    span = lan.get(f"{A}/sessions/{tok}").json()
    assert span["film"] is None and "影片" not in lan.get(f"{A}/sessions/{tok}/brief").text

    def done(kind):
        for _ in range(300):
            job = lan.get(f"{A}/sessions/{tok}").json()["jobs"].get(kind)
            if job and job["state"] != "running":
                return job
            time.sleep(0.02)

    # lines written by hand before the film is known: all are kept
    lan.put(A + "/settings", json={"llm_key": "sk-secret-0123456789", "llm_model": "M", "tts_provider": "elevenlabs", "eleven_key": "k" * 20, "eleven_voice": "V1"})
    old = [{"t": span["started_at"], "text": "開場，隊伍出發了。"}, *({"t": span["started_at"], "aside": True, "text": f"第{n}句" + "閒聊" * 20} for n in range(6))]
    assert lan.put(f"{A}/sessions/{tok}/lines", json={"lines": old}).json() == {"lines": 7}

    # the page says where the session's moments fall in its replay: thirty seconds of film
    a, b = (datetime.fromisoformat(span[k].replace("Z", "+00:00")).timestamp() * 1000 for k in ("started_at", "ended_at"))
    assert web.put(f"{A}/sessions/{tok}/film", json={"total": 30, "points": [[a, 0], [b, 30]]}).status_code == 404
    assert lan.put(f"{A}/sessions/{tok}/film", json={"total": 30, "points": [[a, 0]]}).status_code == 422
    assert lan.put(f"{A}/sessions/{tok}/film", json={"total": 30, "points": [[a, 0], [b, 30]]}).json() == {"total": 30.0, "points": 2}
    now = lan.get(f"{A}/sessions/{tok}").json()
    assert now["film"] == 30.0 and now["narrations"][0]["film"] == {"cut": 3, "tight": 0}
    brief = lan.get(f"{A}/sessions/{tok}/brief").text
    assert "## 影片時間" in brief and "壓成 30 秒" in brief and "｜影片 3 秒｜" in brief and "句閒聊句（全部最多" not in brief

    # only what the replay will tell is spoken
    lan.post(f"{A}/sessions/{tok}/voice")
    job = done("voice|story")
    assert job["state"] == "done" and "新唸了 4 句" in job["message"] and "3 句閒聊句在影片裡放不下" in job["message"], job
    assert len(spoken) == 4

    # and what a model writes beyond the film's room is not kept
    lan.post(f"{A}/sessions/{tok}/generate")
    job = done("write|story")
    assert job["state"] == "done" and "寫好了，4 句" in job["message"] and "3 句閒聊句在影片裡放不下" in job["message"], job
    assert "## 影片時間" in asked[0]
    assert len(lan.get(f"{A}/sessions/{tok}").json()["narrations"][0]["lines"]) == 4


def test_a_death_the_member_stands_up_from_is_feigned():
    from app.narration import feigned
    deaths = [(1000, "霍克艾"), (50000, "霍克艾"), (90000, "戴恩"), (130000, "亞克")]
    casts = [(3400, "霍克艾"), (52000, "戴恩"), (70000, "霍克艾"), (96000, "戴恩"), (135000, "亞克")]
    # the first is followed by the hunter's own cast; the second only by another's; the third by a cast after
    # being raised; the fourth by a cast nobody's resurrection came before
    assert feigned(deaths, casts, [94000]) == [True, False, False, True]
    assert feigned([], casts, []) == []
