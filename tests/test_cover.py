"""封面戰報: what a party session's cover shows, which highlight it picks, and that kinds take turns."""
from conftest import READ_TOKEN
from test_groups import seed

from app import cover

READ = {"Authorization": f"Bearer {READ_TOKEN}"}


def run(n, start, minutes, bosses, fail=()):
    end = f"2026-12-05T{start[:2]}:{int(start[3:]) + minutes:02d}:00Z" if int(start[3:]) + minutes < 60 \
        else f"2026-12-05T{int(start[:2]) + 1:02d}:{int(start[3:]) + minutes - 60:02d}:00Z"
    return {"kind": "dungeon", "name": "達拉然城", "run": n, "started_at": f"2026-12-05T{start}:00Z", "ended_at": end,
            "duration": minutes * 60, "bosses": [{"name": b, "success": b not in fail} for b in bosses]}


def session(**over):
    d = {"started_at": "2026-12-05T15:36:00Z", "ended_at": "2026-12-05T19:01:00Z", "duration": 12300,
         "owner": {"name": "亞克", "class": "DRUID", "level": 35},
         "members": [{"name": "戴恩", "class": "DRUID", "level": 36}, {"name": "霍克艾", "class": "HUNTER", "level": 34},
                     {"name": "有事", "class": "MAGE", "level": 38}],
         "meter": {"members": [{"name": "霍克艾", "damage": 3000, "healing": 0, "taken": 60},
                               {"name": "有事", "damage": 2500, "healing": 0, "taken": 120},
                               {"name": "亞克", "damage": 1400, "healing": 10, "taken": 1300},
                               {"name": "戴恩", "damage": 200, "healing": 1500, "taken": 110}],
                   "threats": [{"enemy": "殘渣", "spell": "近戰", "amount": 900}, {"enemy": "哨兵", "spell": "近戰", "amount": 500}]},
         "encounters": [], "highlights": [], "top_monsters": [], "quests_completed": 3,
         "quests": [{"name": "甲"}, {"name": "乙"}, {"name": "丙"}], "zones": ["奧特蘭克山脈"],
         "maps": [{"map_id": 1416, "name": "奧特蘭克山脈", "has_image": True,
                   "points": [["2026-12-05T16:00:00Z", 20.0, 80.0], ["2026-12-05T16:05:00Z", 14.0, 62.0]]}],
         "stats": {"fights": 20, "combat_seconds": 900}}
    d.update(over)
    return d


BOSSES = ["墓地騎士", "秘法異象", "魔化古樹"]


def boss_fights(runs, fail=None):
    out = []
    for r in runs:
        for i, b in enumerate(x["name"] for x in r["bosses"]):
            t = f"{r['started_at'][:14]}{int(r['started_at'][14:16]) + i + 1:02d}:00Z"
            if fail == (r["run"], b):
                out.append({"name": b, "success": False, "timestamp": t})
            out.append({"name": b, "success": True, "timestamp": t})
    return out


def test_roles_are_a_tank_a_healer_and_the_damage():
    roles = cover.roles_of(session()["meter"]["members"])
    assert roles == {"亞克": "坦", "戴恩": "補", "霍克艾": "火力", "有事": "火力"}
    # party frames: tank, healer, then the rest in the group's order
    assert [(p["name"], p["role"]) for p in cover.party_of(session())] == \
        [("亞克", "坦"), ("戴恩", "補"), ("霍克艾", "火力"), ("有事", "火力")]


def test_a_faster_second_run_and_a_clean_sweep():
    parts = [run(1, "16:07", 50, BOSSES), run(2, "16:58", 37, BOSSES)]
    d = session(encounters=boss_fights(parts))
    c = cover.candidates(d, parts)
    kinds = [x["kind"] for x in c]
    assert kinds[0] == "faster" and "oneshot" in kinds and "nemesis" in kinds
    fast = c[0]
    assert (fast["label"], fast["big"]) == ("第二趟快了", "13 分")
    assert [(r["time"], r["best"]) for r in fast["runs"]] == [("50:00", False), ("37:00", True)]
    sweep = next(x for x in c if x["kind"] == "oneshot")
    assert sweep["big"] == "3 個首領" and sweep["note"].startswith("兩趟都")
    f = cover.facts(d, parts, fast, "https://x.example/party/abc")
    assert (f["title"], f["kicker"], f["result"]) == ("達拉然城", "奧特蘭克山脈・地城", ["兩趟", "6 / 6 首領", "零滅團"])
    assert (f["when"], f["hours"], f["link"]) == ("2026.12.05 週六", "23:36 – 03:01", "x.example/party/abc")
    assert f["pick"]["note"] == "首領全數一次過，副本內沒有人倒下。"
    assert f["place"]["map_id"] == 1416 and f["foot"] == "3 小時 25 分・3 個任務"


def test_a_boss_taken_after_wipes_and_the_nemesis():
    parts = [run(1, "16:07", 50, BOSSES)]
    d = session(encounters=boss_fights(parts, fail=(1, "魔化古樹")),
                top_monsters=[{"name": "骷髏", "count": 12}])
    c = {x["kind"]: x for x in cover.candidates(d, parts)}
    assert (c["oneshot"]["label"], c["oneshot"]["big"]) == ("滅了 1 次，終於拿下", "魔化古樹")
    assert (c["nemesis"]["label"], c["nemesis"]["big"]) == ("今晚的苦主", "骷髏")
    assert "faster" not in c
    assert cover.facts(d, parts, c["oneshot"], "http://h/party/t")["result"] == ["一趟", "3 / 3 首領", "滅團 1 次"]


def test_level_ups_and_a_night_outside():
    d = session(highlights=[{"type": "LEVEL_UP", "level": 34, "timestamp": "2026-12-05T17:35:00Z"},
                            {"type": "GROUP_MEMBER_LEVEL_UP", "name": "霍克艾", "level": 35, "timestamp": "2026-12-05T17:36:00Z"}],
                meter={"members": [], "threats": []})
    c = cover.candidates(d, [])
    assert [x["kind"] for x in c] == ["levelup"]
    assert c[0]["big"] == "兩人升了一級" and [(w["name"], w["level"]) for w in c[0]["who"]] == [("亞克", 34), ("霍克艾", 35)]
    f = cover.facts(d, [], c[0], "http://h/party/t")
    assert (f["title"], f["kicker"]) == ("奧特蘭克山脈", "野外")
    assert f["party"][0]["level"] == 34                       # the level reached that night, not today's
    assert f["foot"] == "3 小時 25 分・3 個任務・2 人升級"
    # nothing to pick: what the night did plainly
    assert cover.fallback(session())["big"] == "交了 3 個任務"


def test_kinds_take_turns_and_a_kept_pick_stays():
    c = [{"kind": "faster", "score": 5}, {"kind": "levelup", "score": 3}]
    assert cover.choose(c, None)["kind"] == "faster"
    assert cover.choose(c, "faster")["kind"] == "levelup"          # not the same kind twice running
    assert cover.choose(c[:1], "faster")["kind"] == "faster"       # unless nothing else fits
    assert cover.choose(c, "faster", kept="faster")["kind"] == "faster"
    assert cover.choose([], None) is None


def test_party_page_preview_and_the_picture(make_client, monkeypatch):
    monkeypatch.setenv("AH_CHROME", "chrome-for-the-test")
    client = make_client()
    seed(client)
    tok = client.get("/api/v1/groups?character_id=c1", headers=READ).json()["items"][0]["token"]
    shots = []

    def fake(chrome, html_text, w, h):
        shots.append((w, h, html_text))
        return b"\x89PNG fake"
    monkeypatch.setattr(cover, "photograph", fake)
    page = client.get(f"/party/{tok}", headers={"x-forwarded-proto": "https", "host": "hub.example"})
    assert 'property="og:title"' in page.text and "https://hub.example/party/" + tok in page.text
    html = client.get(f"/party/{tok}/cover.html?size=tall").text
    r = client.get(f"/party/{tok}/news.html")                          # 號外: the tabloid, its stories in it
    assert r.headers["x-frame-options"] == "SAMEORIGIN"                  # the party page frames it; no one else
    paper = r.text
    assert "冒險小報" in paper and "/*NEWS*/" not in paper and '"paras"' in paper
    assert "小德" in html and "/*COVER*/" not in html and "3D" not in html
    assert f"/party/{tok}/cover.png?v=" in page.text and "summary_large_image" in page.text
    r = client.get(f"/party/{tok}/cover.png")
    assert r.content == b"\x89PNG fake" and shots[0][:2] == (1200, 630)
    client.get(f"/party/{tok}/cover.png")
    assert len(shots) == 1                                      # kept until the facts change
    assert client.get(f"/party/{tok}/cover.png?size=huge").status_code == 404
    head = client.get(f"/party/{tok}/cover.json").json()        # the page's head: the picture's own facts
    assert head["title"] and head["pick"]["big"] and head["key"] and len(shots) == 1
    # a part of the session, as the party page's ?part= names it: its own cover, title and link
    from test_groups import T0
    t0 = int(T0.timestamp())
    part = f"{t0}-{t0 + 300}"
    page = client.get(f"/party/{tok}?part={part}", headers={"host": "hub.example"}).text
    assert f'og:url" content="http://hub.example/party/{tok}?part={part}"' in page
    assert f"/party/{tok}/cover.png?part={part}&amp;v=" in page
    assert '"hours": "20:00 – 20:05"' in client.get(f"/party/{tok}/cover.html?part={part}").text
    assert client.get(f"/party/{tok}/cover.png?part={part}").content == r.content and len(shots) == 2
    client.get(f"/party/{tok}/cover.png")
    assert len(shots) == 2                                      # the whole session's cover is still kept
    # the 號外 as a picture: 1080 wide, photographed tall and cut where it ends; kept until its stories change
    monkeypatch.setattr(cover, "fit_page", lambda png: png)
    assert client.get(f"/party/{tok}/news.png").content == b"\x89PNG fake" and shots[-1][:2] == (1080, 3000)
    assert "冒險小報" in shots[-1][2]
    client.get(f"/party/{tok}/news.png")
    assert len(shots) == 3


def test_a_part_that_starts_inside_the_dungeon_still_has_a_place():
    parts = [run(1, "16:07", 50, BOSSES)]
    inside = [{"map_id": 1414, "name": "達拉然城", "has_image": True, "points": [["2026-12-05T16:20:00Z", 40.0, 60.0]]}]
    f = cover.facts(session(maps=inside), parts, cover.fallback(session()), "http://h/party/t")
    assert f["place"]["map_id"] == 1414 and f["kicker"] == "地城"     # the dungeon's own map, not named twice


def test_a_healer_beside_hard_hitters_is_still_the_healer():
    meter = [{"name": "鈴鳴綴", "damage": 192309, "healing": 0, "taken": 1484},
             {"name": "霍克艾", "damage": 175061, "healing": 0, "taken": 1651},
             {"name": "戴恩", "damage": 140281, "healing": 1259, "taken": 47599},
             {"name": "亞克", "damage": 1191, "healing": 45659, "taken": 1984}]
    assert cover.roles_of(meter) == {"戴恩": "坦", "亞克": "補", "鈴鳴綴": "火力", "霍克艾": "火力"}
    # one who deals more than they heal is not taken for the healer
    meter[3] = {"name": "亞克", "damage": 90000, "healing": 45659, "taken": 1984}
    assert cover.roles_of(meter)["亞克"] == "火力"


def test_the_tabloid_tells_what_the_night_had():
    from app import news
    parts = [run(1, "16:07", 50, BOSSES)]
    d = session(encounters=boss_fights(parts), top_monsters=[{"name": "骷髏", "count": 12}],
                kills_by=[{"name": "霍克艾", "kills": 14}], deaths_by=[],
                highlights=[{"type": "INSTANCE_ENTERED", "name": "達拉然城", "timestamp": "2026-12-05T16:07:00Z"},
                            {"type": "INSTANCE_ENTERED", "name": "達拉然城", "timestamp": "2026-12-05T16:20:00Z"}])
    c = cover.candidates(d, parts)
    f = cover.facts(d, parts, next(x for x in c if x["kind"] == "oneshot"), "http://h/party/t")
    p = news.paper(d, parts, f, "seed", "http://h/party/t")
    assert p["deck"] == "三首領全數一次過　全隊無人倒地"
    assert p["paras"][0].startswith("【本報訊】六日凌晨零點七分，亞克、戴恩、霍克艾、有事一行四人踏入達拉然城")
    assert "相繼落敗" in p["paras"][1] or "接連倒下" in p["paras"][1]
    assert p["wanted"]["name"] == "骷髏" and p["odd"]["tag"] == "怪談"          # went in again: odd
    assert p["obit"]["empty"] and "補刀王霍克艾 14 刀" in p["flash"]
    assert news.paper(d, parts, f, "seed", "http://h/party/t") == p          # the same page each time it opens
    # someone fell: the obituaries carry them
    d2 = {**d, "deaths_by": [{"name": "戴恩", "deaths": 2}]}
    p2 = news.paper(d2, parts, f, "seed", "http://h/party/t")
    assert p2["obit"]["lines"][0] == "沉痛哀悼　戴恩　倒下 2 次" and "陣亡 2 次" in p2["flash"]
    notes = {news.paper(d2, parts, f, f"o{i}", "http://h/party/t")["obit"]["note"] for i in range(20)}
    assert len(notes) >= 4                                                  # the obituary's last line is not always the same
    assert (news.cnum(35), news.cnum(10), news.cnum(12), news.long(2105)) == ("三十五", "十", "十二", "三十五分鐘")
    # each session is dressed its own way (layout, ink, masthead), the same each time it opens
    looks = {(x["layout"], x["ink"], x["mast"], x["tone"]) for x in (news.paper(d, parts, f, f"s{i}", "http://h/party/t") for i in range(12))}
    assert len(looks) >= 4 and {l[0] for l in looks} <= {"tower", "banner", "photo", "wanted"}
    assert p["editorial"]["title"] in ("零失誤不是運氣", "乾淨，是一種實力", "太順了，本報不太習慣")
    # some nights in a joking mood, some not; a joke never says someone was lost who was not
    moods = [news.paper(d, parts, f, f"m{i}", "http://h/party/t") for i in range(12)]
    assert len({m["editorial"]["title"] for m in moods}) >= 2 and all(m["obit"]["empty"] for m in moods)
    assert p["figures"][0] == {"n": "3", "unit": "名", "label": "首領倒下"}
    # one run kept by two (or three) of the party: their papers never share a layout or a masthead
    for crew in (["亞克", "戴恩"], ["亞克", "霍克艾"], ["亞克", "戴恩", "霍克艾"]):
        for seed in range(8):
            pages = []
            for who in crew:
                dd = {**d, "owner": {**d["owner"], "name": who},
                      "members": [{"name": n} for n in ["亞克", "戴恩", "霍克艾", "有事"] if n != who]}
                pages.append(news.paper(dd, parts, f, f"{who}{seed}", "http://h/party/t", crew=crew))
            assert len({x["layout"] for x in pages}) == len(crew) and len({x["mast"] for x in pages}) == len(crew), crew
    # alone: no 全隊 / 全員, the paper speaks of the one who went
    solo = news.paper({**d, "members": [], "meter": {"members": []}}, parts, f, "seed", "http://h/party/t")
    assert "全員" not in solo["obit"]["note"] and "全隊" not in solo["deck"] + "".join(solo["flash"])


def test_a_page_photographed_tall_is_cut_where_it_ends():
    import io
    from PIL import Image
    im = Image.new("RGB", (50, 300), (42, 37, 32))
    im.paste((239, 231, 214), (0, 0, 50, 120))
    buf = io.BytesIO(); im.save(buf, "PNG")
    assert Image.open(io.BytesIO(cover.fit_page(buf.getvalue()))).size == (50, 120)
