"""The other addons (Questie, Z-Perl …) checked against and updated from GitHub, with a GitHub made up here."""
import io
import json
import sys
import zipfile
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
from adventuresync import addons  # noqa: E402
from conftest import open_db

QUESTIE = next(e for e in addons.CATALOG if e["id"] == "questie")
ZPERL = next(e for e in addons.CATALOG if e["id"] == "zperl")


def zipped(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for name, text in files.items():
            z.writestr(name, text)
    return buf.getvalue()


def game(tmp_path, flavor_folder="_forever_"):
    """An AddOns folder of a game, with this project's addon telling the game's interface number."""
    d = tmp_path / "World of Warcraft" / flavor_folder / "Interface" / "AddOns"
    (d / "AdventureCollector").mkdir(parents=True, exist_ok=True)
    (d / "AdventureCollector" / "AdventureCollector.toc").write_text("## Interface: 16001\n", encoding="utf-8")
    return d


def put(d, folder, version, toc_name=None):
    (d / folder).mkdir(parents=True, exist_ok=True)
    (d / folder / (toc_name or f"{folder}.toc")).write_text(f"## Interface: 16001\n## Version: {version}\n", encoding="utf-8")
    (d / folder / "old.lua").write_text("-- old", encoding="utf-8")


def github(releases, downloads, asked=None):
    """repo -> release json; url -> zip bytes."""
    def answer(request):
        url = str(request.url)
        if asked is not None:
            asked.append(url)
        for repo, rel in releases.items():
            if url.endswith(f"/repos/{repo}/releases/latest"):
                return httpx.Response(200, json=rel)
        if url in downloads:
            return httpx.Response(200, content=b"" if request.method == "HEAD" else downloads[url])
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(answer))


def questie_release(tag="v12.19.1", url="https://dl/Questie-v12.19.1.zip"):
    return {"tag_name": tag, "html_url": "https://github.com/Questie/Questie/releases/tag/" + tag,
            "assets": [{"name": "Questie-v12.19.1.zip", "browser_download_url": url, "size": 100}]}


def test_the_flavour_comes_from_the_game_folder(tmp_path):
    assert addons.flavor_of(game(tmp_path)) == "Forever"
    assert addons.game_interface(game(tmp_path)) == 16001


def test_an_addon_installed_by_hand_is_behind_by_its_toc(tmp_path):
    d = game(tmp_path)
    put(d, "Questie", "12.14.0")
    c = github({"Questie/Questie": questie_release()}, {})
    [g] = addons.look([d], tmp_path / "home", client=c)
    row = next(a for a in g["addons"] if a["id"] == "questie")
    assert row["present"] and row["version"] == "12.14.0" and row["behind"]
    assert row["latest"]["tag"] == "v12.19.1"
    assert next(a for a in g["addons"] if a["id"] == "zperl")["present"] is False
    assert g["others"] == []


def test_updating_swaps_in_the_new_folder_and_remembers_the_release(tmp_path):
    d, home = game(tmp_path), tmp_path / "home"
    put(d, "Questie", "12.14.0")
    z = zipped({"Questie/Questie.toc": "## Interface: 11508\n## Version: 12.19.1\n",
                "Questie/Questie-Forever.toc": "## Interface: 16001\n## Version: 12.19.1\n",
                "Questie/new.lua": "-- new", "Questie/run.exe": "MZ"})
    c = github({"Questie/Questie": questie_release()}, {"https://dl/Questie-v12.19.1.zip": z})
    said = []
    res = addons.update([d], home, client=c, progress=said.append)
    assert res["done"] == ["Questie"] and not res["failed"]
    assert (d / "Questie" / "new.lua").exists() and not (d / "Questie" / "old.lua").exists()
    assert not (d / "Questie" / "run.exe").exists()                       # nothing that runs is taken
    assert not any(p.name.startswith(".") for p in d.iterdir())           # nothing left beside
    assert said == ["Questie 12.19.1 下載中…"]
    [g] = addons.look([d], home, client=c)
    row = next(a for a in g["addons"] if a["id"] == "questie")
    assert row["tag"] == "v12.19.1" and not row["behind"]
    assert addons.update([d], home, client=c)["same"] == ["Questie"]     # once up to date, left alone


def test_a_download_not_for_this_game_is_not_put_in(tmp_path):
    d = game(tmp_path)
    put(d, "Questie", "12.14.0")
    z = zipped({"Questie/Questie.toc": "## Interface: 11508\n## Version: 12.19.1\n", "Questie/new.lua": "-- new"})
    c = github({"Questie/Questie": questie_release()}, {"https://dl/Questie-v12.19.1.zip": z})
    res = addons.update([d], tmp_path / "home", client=c)
    assert res["done"] == [] and "不是這個遊戲版本用的" in res["failed"][0][1]
    assert (d / "Questie" / "old.lua").exists()                           # the old one kept as it was
    assert not any(p.name.startswith(".") for p in d.iterdir())


def test_a_release_without_this_games_file_is_a_problem_not_a_crash(tmp_path):
    d = game(tmp_path)
    put(d, "Questie", "12.14.0")
    rel = questie_release()
    rel["assets"] = [{"name": "notes.txt", "browser_download_url": "https://dl/x", "size": 1}]
    [g] = addons.look([d], tmp_path / "home", client=github({"Questie/Questie": rel}, {}))
    row = next(a for a in g["addons"] if a["id"] == "questie")
    assert row["problem"] and row["latest"] is None and not row["behind"]


def test_a_source_zip_gives_every_folder_of_the_addon(tmp_path):
    d, home = game(tmp_path), tmp_path / "home"
    for f in ZPERL["folders"]:
        put(d, f, "8.0.6")
    files = {f"Resike-Z-Perl-abc123/{f}/{f}.toc": "## Interface: 16001, 11508\n## Version: 8.1.2\n" for f in ZPERL["folders"]}
    files["Resike-Z-Perl-abc123/README.md"] = "readme"
    rel = {"tag_name": "8.1.2", "html_url": "https://github.com/Resike/Z-Perl/releases/tag/8.1.2",
           "zipball_url": "https://dl/zperl.zip", "assets": []}
    c = github({"Resike/Z-Perl": rel}, {"https://dl/zperl.zip": zipped(files)})
    assert addons.update([d], home, ids=["zperl"], client=c)["done"] == ["Z-Perl"]
    assert all((d / f / f"{f}.toc").exists() and not (d / f / "old.lua").exists() for f in ZPERL["folders"])
    assert not (d / "README.md").exists()
    assert json.loads((home / "addons.json").read_text(encoding="utf-8"))[str(d)]["zperl"]["tag"] == "8.1.2"


def test_only_asked_ones_are_installed_when_missing(tmp_path):
    d = game(tmp_path)
    asked = []
    c = github({}, {}, asked)
    res = addons.update([d], tmp_path / "home", client=c)       # nothing installed, nothing named: nothing done
    assert res == {"done": [], "failed": [], "same": [], "pinned": [], "locked": []} and asked == []


def test_folders_not_in_the_catalog_are_listed_as_others(tmp_path):
    d = game(tmp_path)
    put(d, "Details", "1.0")
    (d / ".Questie.old").mkdir()
    assert addons.others(d) == ["Details"]


@pytest.mark.parametrize("tag,name", [("bundle/v12.19.1+v1.1.13", "12.19.1"), ("v2.1.5-beta.49", "2.1.5-beta.49"), ("8.1.2", "8.1.2")])
def test_release_names(tag, name):
    assert addons.release_name(tag) == name


# ------------------------------------------------------------------ the server keeps each computer's list
def test_the_server_keeps_each_computers_addons_per_token(make_client, tmp_path):
    import sqlite3
    from conftest import AUTH, READ_TOKEN
    client = make_client()
    one = {"device_id": "desk", "program": "0.2.22", "games": [{"flavor": "Forever", "others": ["Details"], "addons": [
        {"id": "questie", "name": "Questie", "version": "12.19.1", "tag": "v12.19.1"}]}]}
    assert client.get("/api/v1/client/addons", headers=AUTH).json()["devices"] == []
    got = client.put("/api/v1/client/addons", headers=AUTH, json=one).json()["devices"]
    assert got[0]["device_id"] == "desk" and got[0]["games"][0]["addons"][0]["tag"] == "v12.19.1"
    client.put("/api/v1/client/addons", headers=AUTH, json={**one, "device_id": "laptop", "games": []})
    one["games"][0]["addons"] = []
    client.put("/api/v1/client/addons", headers=AUTH, json=one)                  # told again: in place of before
    devices = client.get("/api/v1/client/addons", headers=AUTH).json()["devices"]
    assert sorted(d["device_id"] for d in devices) == ["desk", "laptop"]
    assert next(d for d in devices if d["device_id"] == "desk")["games"][0]["addons"] == []
    # a person's token sees only its own computers; a read token none
    db = open_db(tmp_path / "server.db")
    with db:
        db.execute("INSERT INTO upload_tokens VALUES ('person1', 'p', NULL, '2026-11-26T00:00:00Z', NULL, NULL)")
    assert client.get("/api/v1/client/addons", headers={"Authorization": "Bearer person1"}).json()["devices"] == []
    # other people's computers are told only as counts: how many have each addon, never whose or their names
    theirs = {"device_id": "Someones Name", "program": "0.2.38", "games": [{"flavor": "Forever", "others": [], "addons": [
        {"id": "decursive", "name": "Decursive", "version": "2.9", "tag": "2.9"}]}]}
    seen = client.put("/api/v1/client/addons", headers={"Authorization": "Bearer person1"}, json=theirs).json()
    assert seen["elsewhere"] == {"Forever": {}}                                   # not counting its own
    mine = client.get("/api/v1/client/addons", headers=AUTH).json()
    assert mine["elsewhere"] == {"Forever": {"decursive": 1}} and "Someones Name" not in str(mine)
    assert client.get("/api/v1/client/addons", headers={"Authorization": f"Bearer {READ_TOKEN}"}).status_code == 403
    assert client.put("/api/v1/client/addons", headers=AUTH, json={"device_id": "", "games": []}).status_code == 422



def test_the_website_shows_ones_computers_addons_with_the_newest_releases(make_client, tmp_path, monkeypatch):
    """The setup page's 我的電腦與插件: the same list as the sync program's, for the one asking (its token or its
    Google account), and each addon's newest release from GitHub, asked now and then (kept; a failure is null)."""
    import sqlite3
    from app import plugins
    from conftest import AUTH, READ_TOKEN
    asked = []

    def fake(repo):
        asked.append(repo)
        if repo == "Resike/Z-Perl":
            raise OSError("GitHub away")
        return {"tag": "bundle/v12.20.0+v1.1.14", "name": plugins.release_name("bundle/v12.20.0+v1.1.14"), "published": None, "page": None}
    monkeypatch.setattr(plugins, "github_latest", fake)
    monkeypatch.setattr(plugins, "_latest", {})
    client = make_client()
    one = {"device_id": "desk", "program": "0.2.23", "games": [{"flavor": "Forever", "others": [], "addons": [
        {"id": "questie", "name": "Questie", "version": "12.19.1", "tag": "v12.19.1"}]}]}
    client.put("/api/v1/client/addons", headers=AUTH, json=one)
    got = client.get("/api/v1/client/addons/mine", headers=AUTH).json()
    assert [d["device_id"] for d in got["devices"]] == ["desk"]
    cat = {c["id"]: c for c in got["catalog"]}
    assert cat["questie"]["latest"]["name"] == "12.20.0" and cat["zperl"]["latest"] is None
    assert cat["offhand"]["page"] == "https://github.com/N4UX-GIT/Offhand-DualMonitor" and len(asked) == len(plugins.CATALOG)
    client.get("/api/v1/client/addons/mine", headers=AUTH)
    assert len(asked) == len(plugins.CATALOG)                                                     # kept, not asked again
    # the server's read token is the owner's too; a person's token its own computers; no one else
    assert client.get("/api/v1/client/addons/mine", headers={"Authorization": f"Bearer {READ_TOKEN}"}).json()["devices"]
    db = open_db(tmp_path / "server.db")
    with db:
        db.execute("INSERT INTO upload_tokens VALUES ('person1', 'p', NULL, '2026-11-26T00:00:00Z', NULL, NULL)")
    assert client.get("/api/v1/client/addons/mine", headers={"Authorization": "Bearer person1"}).json()["devices"] == []
    assert client.get("/api/v1/client/addons/mine").status_code == 401
    assert client.get("/api/v1/client/addons/mine", headers={"Authorization": "Bearer nope"}).status_code == 403
    assert client.get("/api/v1/client/addons/mine", headers={**AUTH, "X-Friend": "f"}).status_code == 403

def test_the_sync_program_tells_the_server_its_addons_and_hears_the_other_computers(tmp_path):
    from fastapi.testclient import TestClient
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
    from app.main import create_app
    from adventuresync.core import Config, Queue, Uploader
    app = create_app(db_path=str(tmp_path / "s.db"), write_token="owner", read_token="r")
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    ming = lan.post("/api/v1/admin/tokens", json={"label": "小明"}).json()["token"]
    d = game(tmp_path)
    put(d, "Questie", "12.14.0")
    put(d, "Details", "1.0")
    games = addons.look([d], tmp_path / "home", ask=False)
    told = addons.for_cloud(games)
    assert [x["folder"] for x in told[0]["details"]] == ["Details"]             # what its .toc says (sync program 0.2.39)
    assert [{k: v for k, v in g.items() if k != "details"} for g in told] == [{"flavor": "Forever", "others": ["Details"],
                     "addons": [{"id": "questie", "name": "Questie", "version": "12.14.0", "tag": None}]}]
    desk = Uploader(Config(url="http://testserver", api_token=ming, device_id="desk", db_path=str(tmp_path / "a.db")),
                    Queue(str(tmp_path / "a.db")), web)
    laptop = Uploader(Config(url="http://testserver", api_token=ming, device_id="laptop", db_path=str(tmp_path / "b.db")),
                      Queue(str(tmp_path / "b.db")), web)
    desk.client_addons(told, "0.2.22")
    seen = laptop.client_addons([], "0.2.22")
    assert {pc["device_id"] for pc in seen} == {"laptop", "desk"}
    assert next(pc for pc in seen if pc["device_id"] == "desk")["games"] == told
    assert laptop.client_addons() == seen                                       # only asking
    # the sync program chooses its own list too (the 插件 tab's 套用), and hears the default with the computers
    state = laptop.client_addon_plan("desk")
    assert next(pc for pc in state["devices"] if pc["device_id"] == "laptop")["follow"] == "desk"
    assert laptop.client_addons_state()["default"] == "self"
    assert laptop.client_addon_plan("default")["devices"][0]["choice"] in ("default",)
    with pytest.raises(RuntimeError):
        laptop.client_addon_plan("nobody")
    with pytest.raises(RuntimeError):
        Uploader(Config(url="http://testserver", api_token="nope", device_id="x", db_path=str(tmp_path / "c.db")),
                 Queue(str(tmp_path / "c.db")), web).client_addons()


def test_a_pre_release_kept_on_a_line_of_its_own_counts(tmp_path):
    d = game(tmp_path)
    (d / "Offhand").mkdir()
    (d / "Offhand" / "Offhand.toc").write_text("## Interface: 16001\n## Version: 2.1.5\n## X-Offhand-Release: beta.28\n", encoding="utf-8")
    entry = next(e for e in addons.CATALOG if e["id"] == "offhand")
    have = addons.installed(d, entry, {})
    assert have["version"] == "2.1.5-beta.28"
    assert addons.behind(have, {"tag": "v2.1.5-beta.49"}) and not addons.behind(have, {"tag": "v2.1.5-beta.28"})


def test_githubs_answers_are_kept_across_restarts_asked_again_as_unchanged_and_kept_while_refused(tmp_path, monkeypatch):
    seen = []
    replies = []

    def answer(request):
        seen.append(request.headers.get("if-none-match"))
        return replies.pop(0)
    monkeypatch.setattr(addons, "_client", lambda c: httpx.Client(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(addons, "_recent", {})
    monkeypatch.setattr(addons, "_loaded", set())
    home = tmp_path / "home"
    replies.append(httpx.Response(200, json=questie_release(), headers={"etag": '"v1"'}))
    assert addons.latest(QUESTIE, "Forever", home=home)["tag"] == "v12.19.1"
    assert (home / addons.REMEMBERED).exists()
    # a restart within ten minutes: not asked at all
    monkeypatch.setattr(addons, "_recent", {})
    monkeypatch.setattr(addons, "_loaded", set())
    assert addons.latest(QUESTIE, "Forever", home=home)["tag"] == "v12.19.1" and seen == [None]
    # later: asked whether it changed (a 304 does not count against GitHub's 60 an hour)
    addons._recent[f"{QUESTIE['repo']}|Forever"]["at"] -= addons.RECENT_FOR + 1
    replies.append(httpx.Response(304))
    assert addons.latest(QUESTIE, "Forever", home=home)["tag"] == "v12.19.1" and seen[-1] == '"v1"'
    # GitHub refusing: the last answer stands
    addons._recent[f"{QUESTIE['repo']}|Forever"]["at"] -= addons.RECENT_FOR + 1
    replies.append(httpx.Response(403, text="API rate limit exceeded", headers={"x-ratelimit-remaining": "0"}))
    assert addons.latest(QUESTIE, "Forever", home=home)["tag"] == "v12.19.1"
    # refused with nothing known yet: said so
    replies.append(httpx.Response(403, text="API rate limit exceeded"))
    with pytest.raises(RuntimeError, match="60"):
        addons.latest(ZPERL, "Forever", home=home)


def test_a_computer_can_be_told_to_follow_another_or_all_of_them_merged(make_client, tmp_path, monkeypatch):
    """跨電腦同步 on the setup page: a computer follows another's list or all of them merged (same game); its plan
    is the catalog's addons it lacks (its sync program puts them in), the others by hand, what it has more only shown."""
    from app import plugins
    from conftest import AUTH
    monkeypatch.setattr(plugins, "github_latest", lambda repo: None)
    monkeypatch.setattr(plugins, "_latest", {})
    client = make_client()
    q = {"id": "questie", "name": "Questie", "version": "12.19.1", "tag": "v12.19.1"}
    z = {"id": "zperl", "name": "Z-Perl", "version": "8.1.2", "tag": None}
    client.put("/api/v1/client/addons", headers=AUTH, json={"device_id": "desk", "program": "0.2.25", "games": [
        {"flavor": "Forever", "addons": [q, z], "others": ["Details", "Bagnon"]}]})
    client.put("/api/v1/client/addons", headers=AUTH, json={"device_id": "laptop", "program": "0.2.25", "games": [
        {"flavor": "Forever", "addons": [{**q, "id": "offhand", "name": "Offhand"}], "others": ["Details", "WeakAuras"]}]})
    got = client.get("/api/v1/client/addons/mine", headers=AUTH).json()
    assert all(d["follow"] == "self" and d["plan"] is None for d in got["devices"])
    got = client.put("/api/v1/client/addons/mine/plan", headers=AUTH, json={"device_id": "laptop", "follow": "desk"}).json()
    lap = next(d for d in got["devices"] if d["device_id"] == "laptop")
    assert lap["follow"] == "desk"
    assert lap["plan"]["games"] == [{"flavor": "Forever", "install": [{"id": "questie", "name": "Questie"}, {"id": "zperl", "name": "Z-Perl"}],
                                     "manual": ["Bagnon"], "extra": ["Offhand", "WeakAuras"]}]
    assert lap["plan"]["in_step"] is False and len(got["catalog"]) == len(plugins.CATALOG)
    # the laptop's sync program hears its plan when it tells its addons
    told = client.put("/api/v1/client/addons", headers=AUTH, json={"device_id": "laptop", "program": "0.2.25", "games": [
        {"flavor": "Forever", "addons": [q, z], "others": ["Details", "Bagnon", "WeakAuras"]}]}).json()
    assert told["plan"]["in_step"] is True and told["plan"]["games"][0]["extra"] == ["WeakAuras"]
    # merged: the desk lacks what the laptop has more
    client.put("/api/v1/client/addons/mine/plan", headers=AUTH, json={"device_id": "desk", "follow": "merge"})
    desk = next(d for d in client.get("/api/v1/client/addons", headers=AUTH).json()["devices"] if d["device_id"] == "desk")
    assert desk["plan"]["games"][0]["manual"] == ["WeakAuras"] and desk["plan"]["games"][0]["install"] == []
    # wrong choices refused; back to its own
    assert client.put("/api/v1/client/addons/mine/plan", headers=AUTH, json={"device_id": "desk", "follow": "desk"}).status_code == 400
    assert client.put("/api/v1/client/addons/mine/plan", headers=AUTH, json={"device_id": "desk", "follow": "nope"}).status_code == 400
    assert client.put("/api/v1/client/addons/mine/plan", headers=AUTH, json={"device_id": "nope", "follow": "merge"}).status_code == 404
    client.put("/api/v1/client/addons/mine/plan", headers=AUTH, json={"device_id": "desk", "follow": "self"})
    assert next(d for d in client.get("/api/v1/client/addons", headers=AUTH).json()["devices"] if d["device_id"] == "desk")["plan"] is None
    # forgetting a computer drops it and the plans following it
    assert client.delete("/api/v1/client/addons/mine/desk", headers=AUTH).json() == {"ok": True}
    devices = client.get("/api/v1/client/addons", headers=AUTH).json()["devices"]
    assert [d["device_id"] for d in devices] == ["laptop"] and devices[0]["follow"] == "self"
    assert client.delete("/api/v1/client/addons/mine/desk", headers=AUTH).status_code == 404
    assert client.put("/api/v1/client/addons/mine/plan", json={"device_id": "laptop", "follow": "merge"}).status_code == 401


def test_a_plan_only_looks_at_the_same_game():
    from app.plugins import plan_for
    devices = [{"device_id": "a", "games": [{"flavor": "Forever", "addons": [], "others": []}]},
               {"device_id": "b", "games": [{"flavor": "Vanilla", "addons": [{"id": "questie"}], "others": ["X"]}]}]
    assert plan_for(devices, "a", "b") == {"follow": "b", "games": [], "in_step": True}
    assert plan_for(devices, "a", "gone") is None and plan_for(devices, "a", "self") is None


def test_the_read_only_token_may_look_at_the_computers_addons_but_not_change_their_plans(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app import plugins
    from app.main import create_app
    monkeypatch.setattr(plugins, "github_latest", lambda repo: None)
    app = create_app(db_path=str(tmp_path / "t.db"), write_token="w-test", read_token="r-test")
    c = TestClient(app)
    W, R = {"Authorization": "Bearer w-test"}, {"Authorization": "Bearer r-test"}
    for dev in ("desk", "laptop"):
        assert c.put("/api/v1/client/addons", headers=W, json={"device_id": dev, "games": [{"flavor": "Forever"}]}).status_code == 200
    assert c.get("/api/v1/client/addons/mine", headers=W).json()["can_change"] is True
    seen = c.get("/api/v1/client/addons/mine", headers=R)
    assert seen.status_code == 200 and seen.json()["can_change"] is False and len(seen.json()["devices"]) == 2
    assert c.put("/api/v1/client/addons/mine/plan", headers=R, json={"device_id": "laptop", "follow": "desk"}).status_code == 403
    assert c.delete("/api/v1/client/addons/mine/laptop", headers=R).status_code == 403
    assert c.put("/api/v1/client/addons/mine/plan", headers=W, json={"device_id": "laptop", "follow": "desk"}).status_code == 200
    assert c.delete("/api/v1/client/addons/mine/laptop", headers=W).status_code == 200


def test_newest_releases_held_but_due_are_given_at_once_and_asked_behind(monkeypatch):
    import threading, time
    from app import plugins
    gate, asked = threading.Event(), []

    def slow(repo):
        asked.append(repo)
        gate.wait(5)
        return {"tag": "v2", "name": "2"}
    old = time.monotonic() - plugins.KEEP_FOR - 1
    monkeypatch.setattr(plugins, "_latest", {e["repo"]: (old, {"tag": "v1", "name": "1"}) for e in plugins.CATALOG})
    monkeypatch.setattr(plugins, "_asking", set())
    t = time.monotonic()
    got = plugins.latest_all(slow)
    assert time.monotonic() - t < 1 and got["questie"]["name"] == "1"            # not waited for
    plugins.latest_all(slow)                                                     # already being asked: not again
    gate.set()
    for _ in range(50):
        if all(v[1]["name"] == "2" for v in plugins._latest.values()):
            break
        time.sleep(0.05)
    assert plugins.latest_all(slow)["questie"]["name"] == "2" and len(asked) == len(plugins.CATALOG)


def test_a_default_list_for_every_computer_without_its_own_choice_new_ones_too(make_client):
    from conftest import AUTH
    client = make_client()
    tell = lambda dev, others: client.put("/api/v1/client/addons", headers=AUTH, json={"device_id": dev, "games": [
        {"flavor": "Forever", "addons": [], "others": others}]})
    tell("desk", ["Details", "Bagnon"]), tell("laptop", ["Details"]), tell("den", [])
    plan = lambda dev, follow: client.put("/api/v1/client/addons/mine/plan", headers=AUTH, json={"device_id": dev, "follow": follow})
    got = client.get("/api/v1/client/addons/mine", headers=AUTH).json()
    assert got["default"] == "self" and all(d["choice"] == "default" and d["follow"] == "self" for d in got["devices"])
    assert plan("*", "desk").status_code == 200
    plan("den", "self")                                                           # its own, whatever the default
    devs = {d["device_id"]: d for d in client.get("/api/v1/client/addons/mine", headers=AUTH).json()["devices"]}
    assert devs["laptop"]["follow"] == "desk" and devs["laptop"]["plan"]["games"][0]["manual"] == ["Bagnon"]
    assert devs["desk"]["follow"] == "self" and devs["desk"]["plan"] is None       # the default's own computer: its own
    assert devs["den"]["choice"] == "self" and devs["den"]["plan"] is None
    tell("new", [])                                                               # a computer told later follows it too
    out = tell("new", []).json()
    assert out["plan"]["follow"] == "desk" and out["plan"]["games"][0]["manual"] == ["Bagnon", "Details"]
    plan("den", "default")
    assert {d["device_id"]: d["follow"] for d in client.get("/api/v1/client/addons/mine", headers=AUTH).json()["devices"]}["den"] == "desk"
    assert plan("*", "default").status_code == 400 and plan("*", "nope").status_code == 400
    assert client.put("/api/v1/client/addons", headers=AUTH, json={"device_id": "*", "games": []}).status_code == 422
    client.delete("/api/v1/client/addons/mine/desk", headers=AUTH)                # forgetting it drops the default following it
    assert client.get("/api/v1/client/addons/mine", headers=AUTH).json()["default"] == "self"
    plan("*", "merge")
    assert client.get("/api/v1/client/addons/mine", headers=AUTH).json()["default"] == "merge"
    plan("*", "self")
    assert client.get("/api/v1/client/addons/mine", headers=AUTH).json()["default"] == "self"


def test_addons_taken_out_are_moved_aside_never_deleted(tmp_path):
    d, home = game(tmp_path), tmp_path / "home"
    put(d, "Questie", "12.14.0")
    for f in ("ZPerl", "ZPerl_Options"):
        put(d, f, "8.1")
    put(d, "Details", "1.0")
    res = addons.remove(d, home, ["zperl", "Details", "AdventureCollector", "../x", "Nope"])
    assert res["done"] == ["Z-Perl", "Details"]
    assert [n for n, _ in res["failed"]] == ["AdventureCollector", "../x", "Nope"]
    kept = Path(res["kept_in"])
    assert kept.parent.parent.name == addons.REMOVED and kept.name == "_forever_"
    assert sorted(p.name for p in kept.iterdir()) == ["Details", "ZPerl", "ZPerl_Options"]
    assert (kept / "Details" / "old.lua").read_text(encoding="utf-8") == "-- old"           # moved whole, to be put back
    assert sorted(p.name for p in d.iterdir()) == ["AdventureCollector", "Questie"]
    assert addons.remove(d, home, ["Details"]) == {"done": [], "failed": [("Details", "找不到")], "kept_in": None}


def test_a_plan_never_asks_for_or_counts_this_projects_own_addon():
    from app.plugins import plan_for
    devices = [{"device_id": "a", "games": [{"flavor": "Forever", "addons": [], "others": ["Bagnon"]}]},
               {"device_id": "b", "games": [{"flavor": "Forever", "addons": [], "others": ["AdventureCollector", "Details"]}]}]
    g = plan_for(devices, "a", "b")["games"][0]
    assert g["manual"] == ["Details"] and g["extra"] == ["Bagnon"]


def test_an_addon_whose_toc_names_its_github_is_found_checked_and_added_only_when_asked(tmp_path):
    d, home = game(tmp_path), tmp_path / "home"
    for f, extra in (("Pathy", "## X-Website: https://github.com/someone/pathy-forever\n## X-Donate: https://github.com/sponsors/someone\n"),
                     ("Pathy_Data", "## X-Website: https://github.com/someone/pathy-forever.git\n"),
                     ("Wrongy", "## X-Website: https://github.com/other/wrongy\n"),
                     ("Plain", "")):
        (d / f).mkdir()
        (d / f / f"{f}.toc").write_text(f"## Interface: 16001\n## Version: 1.0\n{extra}", encoding="utf-8")
    good = zipped({"Pathy/Pathy.toc": "## Interface: 16001\n## Version: 2.0\n", "Pathy/a.lua": "x",
                   "Pathy_Data/Pathy_Data.toc": "## Interface: 16001\n"})
    retail = zipped({"Pathy/Pathy.toc": "## Interface: 110000\n", "Pathy_Data/Pathy_Data.toc": "## Interface: 110000\n"})
    wrong = zipped({"Wrongy/Wrongy.toc": "## Interface: 11507\n"})
    c = github({"someone/pathy-forever": {"tag_name": "v2.0", "assets": [
                    {"name": "Pathy-v2.0-retail.zip", "browser_download_url": "https://dl/r.zip"},
                    {"name": "Pathy-v2.0-forever.zip", "browser_download_url": "https://dl/f.zip"}]},
                "other/wrongy": {"tag_name": "v1", "assets": [{"name": "Wrongy-v1.zip", "browser_download_url": "https://dl/w.zip"}]}},
               {"https://dl/f.zip": good, "https://dl/r.zip": retail, "https://dl/w.zip": wrong})
    rows = addons.discover(d, home, client=c)
    found = {r["repo"]: r for r in rows if r["repo"]}
    assert set(found) == {"someone/pathy-forever", "other/wrongy"}
    [plain] = [r for r in rows if not r["repo"]]                                          # Plain names no home: searched, none
    assert plain["folders"] == ["Plain"] and plain["searched"] and not plain["ok"]
    p = found["someone/pathy-forever"]
    assert p["ok"] and p["folders"] == ["Pathy", "Pathy_Data"] and p["asset"] == "Pathy-v2.0-forever.zip"
    assert p["entry"]["folders"] == ["Pathy", "Pathy_Data"] and p["entry"]["asset"] == r"^Pathy\-v.+\-forever\.zip$"
    assert not found["other/wrongy"]["ok"] and found["other/wrongy"]["why"] == "最新版不是這個遊戲版本用的"
    assert not any(e["id"] == p["entry"]["id"] for e in addons.CATALOG)                   # nothing added by itself
    try:
        assert addons.add_found(home, p["entry"])
        [g] = addons.look([d], home, client=c)
        row = next(a for a in g["addons"] if a["id"] == p["entry"]["id"])
        assert row["present"] and row["behind"] and row["latest"]["tag"] == "v2.0"
        assert "Pathy" not in g["others"] and "Pathy_Data" not in g["others"]
        assert addons.for_cloud([g])[0]["addons"][-1]["repo"] == "someone/pathy-forever"   # another computer can put it in
        assert addons.update([d], home, [p["entry"]["id"]], client=c)["done"] == ["Pathy"]
        assert (d / "Pathy" / "a.lua").read_text() == "x"
        assert json.loads((home / addons.FOUND).read_text(encoding="utf-8"))[0]["repo"] == "someone/pathy-forever"
        assert not addons.add_found(home, {**p["entry"], "folders": ["Questie"]})          # never the catalog's folders
    finally:
        addons.forget_found(home, p["entry"]["id"])
    assert not any(e.get("found") for e in addons.CATALOG)


def test_an_addon_one_computer_found_on_github_can_be_put_in_on_another():
    from app.plugins import catalog_for, found_id, plan_for
    rid = found_id("someone/pathy-forever")
    found = {"id": rid, "name": "Pathy", "repo": "someone/pathy-forever", "folders": ["Pathy"], "asset": "^Pathy.+\\.zip$"}
    bogus = {"id": "gh-x", "name": "Bad", "repo": "../../etc"}
    devices = [{"device_id": "a", "games": [{"flavor": "Forever", "addons": [], "others": []}]},
               {"device_id": "b", "games": [{"flavor": "Forever", "addons": [found, bogus], "others": []}]}]
    assert [e["id"] for e in catalog_for(devices) if e.get("found")] == [rid]
    assert plan_for(devices, "a", "b")["games"][0]["install"] == [{"id": rid, "name": "Pathy"}]


def test_a_found_addons_source_is_kept_by_the_server(make_client, monkeypatch):
    from app import plugins
    from conftest import AUTH
    monkeypatch.setattr(plugins, "github_latest", lambda repo: {"tag": "v2", "name": "2", "published": None, "page": None})
    monkeypatch.setattr(plugins, "_latest", {})
    client = make_client()
    a = {"id": plugins.found_id("someone/pathy"), "name": "Pathy", "version": "1", "repo": "someone/pathy",
         "folders": ["Pathy"], "asset": "^Pathy.+\\.zip$"}
    client.put("/api/v1/client/addons", headers=AUTH, json={"device_id": "desk", "games": [
        {"flavor": "Forever", "addons": [a], "others": []}]})
    got = client.get("/api/v1/client/addons/mine", headers=AUTH).json()
    assert got["devices"][0]["games"][0]["addons"][0]["folders"] == ["Pathy"]
    cat = {c["id"]: c for c in got["catalog"]}
    assert cat[a["id"]]["found"] and cat[a["id"]]["latest"]["name"] == "2" and cat[a["id"]]["page"] == "https://github.com/someone/pathy"


# ------------------------------------------------------------------ 版本: choosing a release, going back to one
def questie_zip(version):
    return zipped({"Questie/Questie-Forever.toc": f"## Interface: 16001\n## Version: {version}\n", "Questie/v.lua": version})


def questie_github():
    def rel(tag, file=True, **more):
        name = f"Questie-{tag}.zip"
        return {"tag_name": tag, "html_url": f"https://github.com/Questie/Questie/releases/tag/{tag}",
                "published_at": "2026-12-01T00:00:00Z", "prerelease": False, "draft": False,
                "assets": [{"name": name if file else "notes.txt", "browser_download_url": f"https://dl/{name}", "size": 9}], **more}
    listed = [rel("v12.20.0-beta.1", prerelease=True), rel("v12.19.1"), rel("v12.19.0", file=False), rel("v12.18.0"),
              rel("v12.21.0", draft=True)]
    files = {f"https://dl/Questie-{v}.zip": questie_zip(v[1:]) for v in ("v12.20.0-beta.1", "v12.19.1", "v12.18.0")}

    def answer(request):
        url = str(request.url)
        if url.startswith("https://api.github.com/repos/Questie/Questie/releases?"):
            assert request.url.params["per_page"] == str(addons.RELEASES_SHOWN)
            return httpx.Response(200, json=listed)
        if url.endswith("/repos/Questie/Questie/releases/latest"):
            return httpx.Response(200, json=listed[1])
        if url in files:
            return httpx.Response(200, content=b"" if request.method == "HEAD" else files[url])
        return httpx.Response(404)
    return httpx.Client(transport=httpx.MockTransport(answer))


def test_the_releases_to_choose_from_have_this_games_file(tmp_path):
    got = addons.releases(QUESTIE, "Forever", client=questie_github())
    assert [r["name"] for r in got["releases"]] == ["12.20.0-beta.1", "12.19.1", "12.18.0"]    # no draft
    assert got["skipped"] == 1                                                                 # 12.19.0 has no file
    assert [r["prerelease"] for r in got["releases"]] == [True, False, False]
    assert got["releases"][2]["url"] == "https://dl/Questie-v12.18.0.zip"


def test_going_back_to_an_older_version_keeps_it_there_until_its_own_update(tmp_path):
    d, home, c = game(tmp_path), tmp_path / "home", questie_github()
    put(d, "Questie", "12.19.1")
    older = next(r for r in addons.releases(QUESTIE, "Forever", client=c)["releases"] if r["name"] == "12.18.0")
    assert addons.install_release(d, home, "questie", older, newest="v12.19.1", client=c) == "Questie"
    assert (d / "Questie" / "v.lua").read_text() == "12.18.0"
    [g] = addons.look([d], home, client=c)
    row = next(a for a in g["addons"] if a["id"] == "questie")
    assert row["pinned"] and row["tag"] == "v12.18.0" and row["behind"]
    res = addons.update([d], home, client=c)                       # 更新全部 leaves it
    assert res["pinned"] == ["Questie"] and res["done"] == []
    assert (d / "Questie" / "v.lua").read_text() == "12.18.0"
    assert addons.update([d], home, ids=["questie"], client=c)["done"] == ["Questie"]    # its own button: newest, not kept
    assert (d / "Questie" / "v.lua").read_text() == "12.19.1"
    assert not addons.installed(d, QUESTIE, addons.read_state(home))["pinned"]


def test_choosing_the_newest_does_not_keep_it(tmp_path):
    d, home, c = game(tmp_path), tmp_path / "home", questie_github()
    put(d, "Questie", "12.18.0")
    newest = next(r for r in addons.releases(QUESTIE, "Forever", client=c)["releases"] if r["name"] == "12.19.1")
    addons.install_release(d, home, "questie", newest, newest="v12.19.1", client=c)
    have = addons.installed(d, QUESTIE, addons.read_state(home))
    assert have["tag"] == "v12.19.1" and not have["pinned"]
    with pytest.raises(RuntimeError):
        addons.install_release(d, home, "no-such", newest, client=c)


def test_the_versions_list_is_kept_too_and_shown_old_while_github_refuses(tmp_path, monkeypatch):
    """版本: opening it again (or after a restart) within ten minutes does not ask GitHub; later it asks whether
    the list changed (a 304 is free), and while GitHub refuses, the last list is shown with how old it is."""
    seen, replies = [], []
    listed = [{"tag_name": "v12.19.1", "html_url": "x", "published_at": "2026-12-01T00:00:00Z", "prerelease": False,
               "draft": False, "assets": [{"name": "Questie-v12.19.1.zip", "browser_download_url": "https://dl/q", "size": 9}]}]

    def answer(request):
        seen.append(request.headers.get("if-none-match"))
        return replies.pop(0)
    monkeypatch.setattr(addons, "_client", lambda c: httpx.Client(transport=httpx.MockTransport(answer)))
    monkeypatch.setattr(addons, "_recent", {})
    monkeypatch.setattr(addons, "_loaded", set())
    home = tmp_path / "home"
    replies.append(httpx.Response(200, json=listed, headers={"etag": '"r1"'}))
    assert [r["name"] for r in addons.releases(QUESTIE, "Forever", home=home)["releases"]] == ["12.19.1"]
    monkeypatch.setattr(addons, "_recent", {})
    monkeypatch.setattr(addons, "_loaded", set())
    assert addons.releases(QUESTIE, "Forever", home=home)["releases"] and seen == [None]
    key = f"releases|{QUESTIE['repo']}|Forever"
    addons._recent[key]["at"] -= addons.RECENT_FOR + 1
    replies.append(httpx.Response(304))
    got = addons.releases(QUESTIE, "Forever", home=home)
    assert got["releases"] and seen[-1] == '"r1"' and "old" not in got
    addons._recent[key]["at"] -= addons.RECENT_FOR + 1
    replies.append(httpx.Response(403, text="API rate limit exceeded", headers={"x-ratelimit-remaining": "0"}))
    got = addons.releases(QUESTIE, "Forever", home=home)
    assert got["releases"] and got["old"] >= addons.RECENT_FOR


def test_the_three_with_a_forever_zip_take_that_zip_and_the_website_lists_them():
    """DBM-Vanilla, Decursive and ThreatClassic2 release a zip of Forever's own beside the other games' (names as
    on GitHub, 2026-12-31); that one is taken, Decursive's whole one rather than -nolib. The server's list, for
    the website, has every addon the sync program looks after."""
    from app import plugins
    released = {"dbmvanilla": ["DBM-Vanilla_Vanilla-r847.zip", "DBM-Vanilla_Forever-r847.zip", "DBM-Vanilla_Mists-r847.zip"],
                "decursive": ["Decursive-2.9.0-RC6-nolib-forever.zip", "Decursive-2.9.0-RC6-forever.zip",
                              "Decursive-2.9.0-RC6-nolib.zip", "Decursive-2.9.0-RC6.zip", "Decursive-2.9.0-RC6-titan.zip"],
                "threatclassic2": ["ThreatClassic2-2.81-bcc.zip", "ThreatClassic2-2.81-classic.zip", "ThreatClassic2-2.81-forever.zip",
                                   "ThreatClassic2-2.81-retail.zip"]}
    want = {"dbmvanilla": "DBM-Vanilla_Forever-r847.zip", "decursive": "Decursive-2.9.0-RC6-forever.zip",
            "threatclassic2": "ThreatClassic2-2.81-forever.zip"}
    for aid, names in released.items():
        entry = next(e for e in addons.CATALOG if e["id"] == aid)
        rel = {"tag_name": "x", "assets": [{"name": n, "browser_download_url": "https://example.invalid/" + n} for n in names]}
        assert addons._release_out(rel, entry, "Forever")["url"].endswith("/" + want[aid])
    assert {e["id"] for e in addons.CATALOG if not e.get("found")} == {e["id"] for e in plugins.CATALOG}


def test_dbm_core_takes_only_its_folders_made_for_forever():
    """DBM-Core's one zip is for every game; only the folders listing Forever's interface are looked after."""
    entry = next(e for e in addons.CATALOG if e["id"] == "dbmcore")
    assert entry["folders"] == ["DBM-Core", "DBM-GUI", "DBM-StatusBarTimers", "DBM-VPVEM"]
    rel = {"tag_name": "12.1.30", "assets": [{"name": "DBM-Core-12.1.30.zip", "browser_download_url": "https://example.invalid/z"}]}
    assert addons._release_out(rel, entry, "Forever")["url"] == "https://example.invalid/z"


def test_what_each_other_folder_says_of_itself_is_told_to_the_server(tmp_path):
    """The folders not looked after are told with what their .toc says: a known addon's ids and home, one made for
    another game (does not load), one with its own flavour's .toc, a part needing another, and a folder left behind."""
    d = game(tmp_path)
    (d / "Bartender4").mkdir()
    (d / "Bartender4" / "Bartender4.toc").write_text(
        "## Interface: 11508, 16001, 120000\n## Title: |cff33ff99Bartender4|r\n## Version: 4.19.3\n## Author: Nevcairiel\n"
        "## X-Website: https://www.wowace.com/projects/bartender4/\n## X-Curse-Project-ID: 13501\n## X-WoWI-ID: 11190\n"
        "## Notes: Action bars\n## Notes-zhTW: 快捷列\n", encoding="utf-8")
    (d / "DBM-Midnight").mkdir()
    (d / "DBM-Midnight" / "DBM-Midnight.toc").write_text("## Interface: 120107, 120200\n## Version: @project-version@\n"
                                                         "## RequiredDeps: DBM-Core\n## LoadOnDemand: 1\n", encoding="utf-8")
    (d / "Dominos").mkdir()
    (d / "Dominos" / "Dominos_Forever.toc").write_text("## Interface: 16001\n## X-Website: https://github.com/tullamods/Dominos\n",
                                                      encoding="utf-8")
    (d / "ZPerl_Party").mkdir()
    (d / "ZPerl_Party" / "ZPerl_Party.lua").write_text("--", encoding="utf-8")
    [g] = addons.look([d], tmp_path / "home", ask=False)
    told = {x["folder"]: x for x in addons.for_cloud([g])[0]["details"]}
    bt = told["Bartender4"]
    assert (bt["loads"], bt["title"], bt["version"], bt["author"], bt["curse"], bt["wowi"], bt["notes"]) == \
        (True, "Bartender4", "4.19.3", "Nevcairiel", "13501", "11190", "快捷列")
    assert bt["interface"] == [11508, 16001, 120000] and "github" not in bt
    mid = told["DBM-Midnight"]
    assert mid["loads"] is False and mid["deps"] == ["DBM-Core"] and mid["lod"] is True and "version" not in mid
    assert told["Dominos"]["toc"] == "Dominos_Forever.toc" and told["Dominos"]["loads"] is True
    assert told["Dominos"]["github"] == "tullamods/Dominos"
    assert told["ZPerl_Party"]["toc"] is None and told["ZPerl_Party"]["loads"] is False
    assert all("\\" not in str(v) and "World of Warcraft" not in str(v) for x in told.values() for v in x.values())


def test_the_server_keeps_what_each_other_folder_says(make_client, monkeypatch):
    from app import plugins
    from conftest import AUTH
    monkeypatch.setattr(plugins, "github_latest", lambda repo: None)
    monkeypatch.setattr(plugins, "_latest", {})
    client = make_client()
    body = {"device_id": "desk", "program": "0.2.39", "games": [{"flavor": "Forever", "others": ["Bartender4"], "addons": [],
            "details": [{"folder": "Bartender4", "toc": "Bartender4.toc", "loads": True, "interface": [16001],
                         "curse": "13501", "title": "Bartender4", "deps": []}]}]}
    assert client.put("/api/v1/client/addons", headers=AUTH, json=body).status_code == 200
    [dev] = client.get("/api/v1/client/addons", headers=AUTH).json()["devices"]
    assert dev["games"][0]["details"] == [{"folder": "Bartender4", "toc": "Bartender4.toc", "loads": True, "interface": [16001],
                                           "curse": "13501", "title": "Bartender4", "deps": []}]
    older = {"device_id": "old", "games": [{"flavor": "Forever", "others": ["X"], "addons": []}]}     # 0.2.38 and before
    assert client.put("/api/v1/client/addons", headers=AUTH, json=older).status_code == 200


def test_an_addon_naming_no_home_is_searched_for_by_name_and_taken_only_with_the_same_title(tmp_path):
    """尋找下載來源 for an addon whose files name no GitHub: GitHub is searched for its folder's name; a repo is
    taken only when its release holds that folder with the same .toc title, for this game (a same-named other
    addon is not); its parts (Charty_Options) go with it."""
    d, home = game(tmp_path), tmp_path / "home"
    for f, title in (("Charty", "Charty"), ("Charty_Options", "Charty Options")):
        (d / f).mkdir()
        (d / f / f"{f}.toc").write_text(f"## Interface: 16001\n## Title: |cff33ff99{title}|r\n## Version: 1.0\n", encoding="utf-8")
    other = zipped({"Charty/Charty.toc": "## Interface: 16001\n## Title: Charty Retail Fork\n"})
    good = zipped({"Charty/Charty.toc": "## Interface: 16001\n## Title: Charty\n", "Charty_Options/Charty_Options.toc": "## Interface: 16001\n"})
    asked = []
    releases = {"zed/charty": {"tag_name": "v9", "assets": [{"name": "Charty-v9.zip", "browser_download_url": "https://dl/o.zip"}]},
                "maker/Charty": {"tag_name": "v1.8.0", "assets": [{"name": "Charty-1.8.0.zip", "browser_download_url": "https://dl/g.zip"}]}}
    downloads = {"https://dl/o.zip": other, "https://dl/g.zip": good}

    def answer(request):
        url = str(request.url)
        asked.append(url)
        if "/search/repositories" in url:
            assert request.url.params["q"].startswith("Charty")
            return httpx.Response(200, json={"items": [{"full_name": "zed/charty"}, {"full_name": "maker/Charty"}]})
        for repo, rel in releases.items():
            if url.endswith(f"/repos/{repo}/releases/latest"):
                return httpx.Response(200, json=rel)
        if url in downloads:
            return httpx.Response(200, content=b"" if request.method == "HEAD" else downloads[url])
        return httpx.Response(404)
    [row] = addons.discover(d, home, client=httpx.Client(transport=httpx.MockTransport(answer)))
    assert row["ok"] and row["searched"] and row["repo"] == "maker/Charty"
    assert row["folders"] == ["Charty", "Charty_Options"] and row["entry"]["folders"] == ["Charty", "Charty_Options"]
    assert sum("/search/repositories" in u for u in asked) == 2                          # the addon and its part looked for together
    assert addons.search_words("WaypointTracker", "Forever") == ["Waypoint Tracker Forever", "WaypointTracker in:name"]
    assert addons.search_words("ShortestPathForever", "Forever") == ["Shortest Path Forever", "ShortestPathForever in:name"]
    assert addons.search_words("Questie-v12.15.0") == ["Questie in:name"]


def test_a_locked_addon_is_never_updated_until_unlocked(tmp_path):
    """鎖定: an installed addon locked at its version is left by 更新全部, by its own button and by 版本; unlocked, it
    is updated again. Only one that is there can be locked."""
    d, home, c = game(tmp_path), tmp_path / "home", questie_github()
    put(d, "Questie", "12.18.0")
    assert addons.lock(d, home, "questie", True) and not addons.lock(d, home, "questie", True)
    [g] = addons.look([d], home, client=c)
    assert next(a for a in g["addons"] if a["id"] == "questie")["locked"]
    assert addons.update([d], home, client=c)["locked"] == ["Questie"]
    res = addons.update([d], home, ids=["questie"], client=c)
    assert res["locked"] == ["Questie"] and res["done"] == []
    newest = next(r for r in addons.releases(QUESTIE, "Forever", client=c)["releases"] if r["name"] == "12.19.1")
    with pytest.raises(RuntimeError, match="鎖定"):
        addons.install_release(d, home, "questie", newest, newest="v12.19.1", client=c)
    assert (d / "Questie" / "Questie.toc").read_text().find("12.18.0") >= 0
    assert addons.lock(d, home, "questie", False)
    assert addons.update([d], home, ids=["questie"], client=c)["done"] == ["Questie"]
    assert not addons.lock(d, home, "zperl", True)                                       # not there: nothing to lock
