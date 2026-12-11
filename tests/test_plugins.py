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
    assert res == {"done": [], "failed": [], "same": []} and asked == []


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
    assert client.get("/api/v1/client/addons", headers=AUTH).json() == {"devices": []}
    got = client.put("/api/v1/client/addons", headers=AUTH, json=one).json()["devices"]
    assert got[0]["device_id"] == "desk" and got[0]["games"][0]["addons"][0]["tag"] == "v12.19.1"
    client.put("/api/v1/client/addons", headers=AUTH, json={**one, "device_id": "laptop", "games": []})
    one["games"][0]["addons"] = []
    client.put("/api/v1/client/addons", headers=AUTH, json=one)                  # told again: in place of before
    devices = client.get("/api/v1/client/addons", headers=AUTH).json()["devices"]
    assert sorted(d["device_id"] for d in devices) == ["desk", "laptop"]
    assert next(d for d in devices if d["device_id"] == "desk")["games"][0]["addons"] == []
    # a person's token sees only its own computers; a read token none
    db = sqlite3.connect(tmp_path / "server.db")
    with db:
        db.execute("INSERT INTO upload_tokens VALUES ('person1', 'p', NULL, '2026-11-26T00:00:00Z', NULL, NULL)")
    assert client.get("/api/v1/client/addons", headers={"Authorization": "Bearer person1"}).json() == {"devices": []}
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
    assert cat["offhand"]["page"] == "https://github.com/N4UX-GIT/Offhand-DualMonitor" and len(asked) == 5
    client.get("/api/v1/client/addons/mine", headers=AUTH)
    assert len(asked) == 5                                                      # kept, not asked again
    # the server's read token is the owner's too; a person's token its own computers; no one else
    assert client.get("/api/v1/client/addons/mine", headers={"Authorization": f"Bearer {READ_TOKEN}"}).json()["devices"]
    db = sqlite3.connect(tmp_path / "server.db")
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
    assert told == [{"flavor": "Forever", "others": ["Details"],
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
