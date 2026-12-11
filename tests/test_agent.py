import sys

import httpx
import pytest

from adventuresync import luaparser, update
from adventuresync.core import (Config, Queue, Uploader, epoch_to_iso, find_saved_variables,
                                ingest, load_config, normalize_event, read_stable)
from conftest import AUTH, TOKEN

SAMPLE = r'''
AdventureCollectorDB = {
["schemaVersion"] = 1,
["installationId"] = "abc",
["settings"] = {
["enabled"] = true,
["minMove"] = 0.5,
},
["empty"] = {
},
["events"] = {
{
["event_id"] = "abc:0000000001",
["character_id"] = "Player-1-A",
["event_type"] = "LOCATION_SAMPLE",
["ts"] = 1795000000,
["payload"] = {
["map_id"] = 1439,
["x"] = 53.8,
["zone_name"] = "黑海岸 \"引號\" 反斜線\\ 換行\n \229\141\151",
["neg"] = -1.5e-3,
},
}, -- [1]
},
}
Other = nil
'''


def test_parser_handles_wow_format():
    out = luaparser.loads(SAMPLE)
    db = out["AdventureCollectorDB"]
    assert db["schemaVersion"] == 1 and db["settings"] == {"enabled": True, "minMove": 0.5}
    assert db["empty"] == [] and out["Other"] is None
    p = db["events"][0]["payload"]
    assert p["zone_name"] == '黑海岸 "引號" 反斜線\\ 換行\n 南'
    assert p["neg"] == -0.0015 and p["map_id"] == 1439


def test_parser_misc_syntax():
    assert luaparser.loads("A = { 1, 'two', [3] = true, name = 0x10, }")["A"] == \
        {1: 1, 2: "two", 3: True, "name": 16}
    assert luaparser.loads("A = {1,2,3}")["A"] == [1, 2, 3]


@pytest.mark.parametrize("text", [
    "A = {", 'A = {["x"] = "unterminated', "A = os.execute('x')",
    "A = function() end", "A = {1 2}", "A = {[1] = }",
])
def test_parser_rejects_truncated_or_code(text):
    with pytest.raises(luaparser.LuaParseError):
        luaparser.loads(text)


def test_normalize_event():
    raw = luaparser.loads(SAMPLE)["AdventureCollectorDB"]["events"][0]
    e = normalize_event(raw)
    assert e["timestamp"] == epoch_to_iso(1795000000) and e["timestamp"].endswith("Z")
    assert normalize_event({**raw, "payload": []})["payload"] == {}
    for bad in ({**raw, "ts": "x"}, {**raw, "event_id": ""}, "nope"):
        with pytest.raises(ValueError):
            normalize_event(bad)


def test_discovery_and_stable_read(tmp_path):
    sv = tmp_path / "_forever_" / "WTF" / "Account" / "1234#1" / "SavedVariables"
    sv.mkdir(parents=True)
    f = sv / "AdventureCollector.lua"
    f.write_text(SAMPLE, encoding="utf-8")
    assert find_saved_variables(str(tmp_path)) == [f]
    assert find_saved_variables(str(tmp_path / "_forever_")) == [f]
    assert find_saved_variables(str(tmp_path / "missing")) == []
    assert "AdventureCollectorDB" in read_stable(f, settle=0.01)
    f.write_text(SAMPLE[:200], encoding="utf-8")            # half-written file
    with pytest.raises(RuntimeError):
        read_stable(f, settle=0.01, attempts=2)


def test_usual_places_to_look_for_the_game(monkeypatch):
    from adventuresync import core
    assert core.wow_roots("~/x")[0].name == "x" and len(core.wow_roots("~/x")) == 1     # a chosen folder: only that
    monkeypatch.setattr(core.sys, "platform", "win32")
    monkeypatch.setattr(core, "_windows_drives", lambda: ["C", "D"])
    monkeypatch.setattr(core, "_windows_registry", lambda: [r"D:\Games\World of Warcraft"])
    places = [str(p).replace("\\", "/") for p in core.wow_roots()]
    assert places[0] == "D:/Games/World of Warcraft"                  # what the installer wrote down comes first
    assert "D:/World of Warcraft" in places and "C:/Program Files (x86)/World of Warcraft" in places
    assert len(places) == len(set(p.lower() for p in places))         # each folder once

    def broken():
        raise OSError("no registry")
    monkeypatch.setattr(core, "_windows_registry", broken)
    assert [str(p).replace("\\", "/") for p in core.wow_roots()][1:] == core.DEFAULT_WOW_PATHS[1:]   # still the usual ones


def test_newer_version_is_found_fetched_and_named_after_its_version(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from adventuresync import __version__, update
    assert update.as_numbers("0.10.2") > update.as_numbers("0.9") and update.as_numbers("v1.2") == (1, 2)
    assert update.as_numbers("1.2-beta") == () and update.as_numbers(None) == ()
    web = TestClient(create_app(db_path=str(tmp_path / "s.db"), write_token="w", read_token="r"))
    # run from source: only the source's own version counts, and the server has the same one
    assert update.check("http://hub", web) is None
    found = update.check("http://hub/", web, current="0.0.1")
    assert (found["kind"], found["version"], found["url"]) == ("source", __version__, f"http://hub/download/client-source.zip?v={__version__}")
    assert not update.can_fetch(found)
    # as the one-file Windows program: the build for this kind of computer, when it is newer
    monkeypatch.setattr(update.sys, "frozen", True, raising=False)
    monkeypatch.setattr(update.sys, "platform", "win32")
    monkeypatch.setattr(update.platform, "system", lambda: "Windows")
    monkeypatch.setattr(update.platform, "machine", lambda: "AMD64")
    put = lambda name, version, body: web.put(f"/api/v1/builds/{name}", content=body, headers={"Authorization": "Bearer w"},   # noqa: E731
                                              params={"version": version} if version else {})
    put("AdventureSync-windows-x64.exe", None, b"MZ old")                      # no version known: never offered
    put("AdventureSync-macos-arm64.zip", "9.9.9", b"PK")                       # another kind of computer
    assert update.check("http://hub", web, current="0.2.0") is None
    put("AdventureSync-windows-x64.exe", "0.10.0", b"MZ" + b"n" * 70000)
    assert update.check("http://hub", web, current="0.10.0") is None and update.check("http://hub", web, current="0.11") is None
    found = update.check("http://hub", web, current="0.9.5")
    assert (found["kind"], found["version"], found["size"]) == ("build", "0.10.0", 70002) and update.can_fetch(found)
    # the address names the version, so a copy of an older one kept along the way is never what arrives
    assert found["url"] == "http://hub/download/builds/AdventureSync-windows-x64.exe?v=0.10.0-70002"
    seen = []
    path = update.fetch(found, tmp_path, lambda got, size: seen.append((got, size)), client=web)
    assert path == tmp_path / "AdventureSync-windows-x64-0.10.0.exe" and path.read_bytes() == b"MZ" + b"n" * 70000
    assert seen[-1] == (70002, 70002) and not list(tmp_path.glob("*.part"))
    # a download that is cut short leaves nothing behind that looks like the program
    path.unlink()
    with pytest.raises(RuntimeError):
        update.fetch({**found, "size": 99999}, tmp_path, client=web)
    assert not path.exists() and not list(tmp_path.glob("*.part"))
    with pytest.raises(RuntimeError):
        update.fetch({**found, "url": "http://hub/download/builds/nope.exe"}, tmp_path, client=web)


def test_config(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[server]\nurl = "http://x:1/"\napi_token = "t"\n[client]\ndevice_id = "d"\n')
    cfg = load_config(p)
    assert cfg.url == "http://x:1" and cfg.batch_size == 100 and cfg.device_id == "d"
    p.write_text('[server]\nurl = "http://x"\n')
    with pytest.raises(ValueError):
        load_config(p)


def cfg(**kw):
    return Config(url="http://testserver", api_token=TOKEN, device_id="mac-test", **kw)


def test_queue_dedup_and_ingest():
    q = Queue(":memory:")
    parsed = luaparser.loads(SAMPLE)
    assert ingest(parsed, q)[0] == 1
    assert ingest(parsed, q)[0] == 0                         # re-reading adds nothing
    assert q.counts()["pending"] == 1


def test_bad_event_is_isolated_not_blocking(client):
    q = Queue(":memory:")
    good = [{"event_id": f"a:{i}", "character_id": "c", "event_type": "LOCATION_SAMPLE",
             "timestamp": "2026-11-21T02:00:00Z", "payload": {}} for i in range(3)]
    bad = {**good[0], "event_id": "a:bad", "event_type": "lower case!"}
    q.add_events(good[:2] + [bad] + good[2:])
    res = Uploader(cfg(), q, client).sync_once()
    assert res["uploaded"] == 3 and res["rejected"] == 1 and res["error"] is None
    assert q.counts() == {"pending": 0, "uploaded": 3, "rejected": 1, "pending_snapshots": 0}
    assert len(client.get("/api/v1/events", headers=AUTH).json()["items"]) == 3


def test_network_and_auth_failures_keep_data_pending(client):
    q = Queue(":memory:")
    q.add_events([{"event_id": "a:1", "character_id": "c", "event_type": "X",
                   "timestamp": "2026-11-21T02:00:00Z", "payload": {}}])

    def down(request):
        raise httpx.ConnectError("offline")
    offline = httpx.Client(transport=httpx.MockTransport(down), base_url="http://testserver")
    res = Uploader(cfg(), q, offline).sync_once()
    assert res["error"] and q.counts()["pending"] == 1

    wrong = Config(url="http://testserver", api_token="wrong", device_id="d")
    res = Uploader(wrong, q, client).sync_once()
    assert "403" in res["error"] and q.counts()["pending"] == 1   # never dropped as 'rejected'

    assert Uploader(cfg(), q, client).sync_once()["uploaded"] == 1


def test_answers_from_something_in_front_of_the_server_never_reject_data():
    import httpx
    from adventuresync.core import USER_AGENT, _outcome
    assert _outcome(httpx.Response(200, json={"success": True})) == ("ok", "")
    # the server's own verdicts
    assert _outcome(httpx.Response(422, json={"detail": "bad row"}))[0] == "invalid"
    state, detail = _outcome(httpx.Response(403, json={"detail": "invalid token"}))
    assert state == "retry" and "invalid token" in detail
    # a block page, a size limit or an outage page written by a proxy: say so, keep the data
    for status, body in ((403, "<html>Attention Required</html>"), (413, "<html>too large</html>"), (502, ""), (403, '["x"]')):
        state, detail = _outcome(httpx.Response(status, text=body))
        assert state == "retry" and "did not come from the Adventure Hub server" in detail and USER_AGENT in detail


def test_settings_file_round_trip_and_addon_install(tmp_path):
    from adventuresync import gui
    from adventuresync.core import Config, load_config, save_config
    cfg = Config(url="https://hub.example", api_token='se"cret\\x', device_id="windows-pc",
                 wow_path=r"D:\Games\World of Warcraft", db_path=str(tmp_path / "q.db"))
    path = tmp_path / "nested" / "config.toml"
    save_config(path, cfg)
    assert load_config(path) == cfg                                 # quotes and backslashes survive
    assert gui.read_settings(tmp_path / "missing.toml").url == ""  # no file yet: an empty form, not a crash
    # the addon goes into every game version under the chosen folder
    game = tmp_path / "World of Warcraft"
    (game / "_forever_" / "Interface" / "AddOns" / "AdventureCollector").mkdir(parents=True)
    (game / "_forever_" / "Interface" / "AddOns" / "AdventureCollector" / "old.lua").write_text("stale")
    (game / "_classic_" / "Interface" / "AddOns").mkdir(parents=True)
    (game / "Data").mkdir()
    done = gui.install_addon(str(game))
    assert sorted(p.parent.parent.parent.name for p in done) == ["_classic_", "_forever_"]
    assert (done[0] / "AdventureCollector.toc").is_file() and (done[0] / "Core.lua").is_file()
    assert not (game / "_forever_" / "Interface" / "AddOns" / "AdventureCollector" / "old.lua").exists()
    import pytest
    with pytest.raises(RuntimeError):
        gui.install_addon(str(tmp_path / "nowhere"))


def test_one_token_covers_every_character_on_a_computer(tmp_path):
    """Three characters, one personal token: all go up. A second person's token on the same
    computer covers only what is filled in for it, and a character that is someone else's waits."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
    from fastapi.testclient import TestClient
    from app.main import create_app
    from adventuresync.core import Config, Queue, Uploader, load_config, save_config
    app = create_app(db_path=str(tmp_path / "s.db"), write_token="owner", read_token="r")
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    token = lambda **body: lan.post("/api/v1/admin/tokens", json=body).json()["token"]      # noqa: E731
    ming, hua = token(label="小明"), token(label="小華")

    def fill(q, who):
        q.add_events([{"event_id": f"{c}:{i}", "character_id": c, "event_type": "LEVEL_UP", "timestamp": "2026-11-22T12:00:00Z",
                       "payload": {}} for c in who for i in range(3)])
        for c in who:
            q.add_snapshot(c, "2026-11-22T12:00:00Z", {"name": "角色" + c, "level": 5})

    cfg = Config(url="http://testserver", api_token=ming, device_id="pc", db_path=str(tmp_path / "q.db"))
    q = Queue(cfg.db_path)
    fill(q, "ABC")
    up = Uploader(cfg, q, web)
    res = up.sync_once()
    assert (res["uploaded"], res["snapshots"], res["rejected"], res["error"], res["waiting"]) == (9, 3, 0, None, [])
    held, = [t for t in lan.get("/api/v1/admin/overview").json()["tokens"] if t["label"] == "小明"]
    assert sorted(c["id"] for c in held["characters"]) == ["A", "B", "C"]
    check, = up.test_connection()["tokens"]
    assert check["ok"] and check["kind"] == "personal" and sorted(c["name"] for c in check["characters"]) == ["角色A", "角色B", "角色C"]
    # a second person plays on the same computer: their character gets their own token
    shared = Config(**{**cfg.__dict__, "tokens": {"D": hua, "A": hua}})
    path = tmp_path / "config.toml"
    save_config(path, shared)
    assert load_config(path) == shared and "[characters]" in path.read_text()        # the extra tokens survive a save
    fill(q, "D")
    q.add_events([{"event_id": "A:late", "character_id": "A", "event_type": "LEVEL_UP", "timestamp": "2026-11-22T12:00:00Z", "payload": {}}])
    two = Uploader(shared, q, web)
    res = two.sync_once()
    # D is new and becomes 小華's; A is 小明's, so 小華's token is refused for it: kept and reported, not lost
    assert (res["uploaded"], res["snapshots"], res["rejected"], res["waiting"]) == (3, 1, 0, ["A"]) and q.counts()["pending"] == 1
    judged = {t["character_id"]: t["ok"] for t in two.test_connection()["tokens"]}
    assert judged == {None: True, "A": False, "D": True}
    assert two.upload_hits("A", "log", [[1, 1, "cast", "x", 0] + [None] * 23])[0] == "skip"
    assert Uploader(cfg, q, web).sync_once()["uploaded"] == 1 and q.counts()["pending"] == 0     # the right token again: it goes up
    # no token at all for a character: it waits
    none = Uploader(Config(**{**cfg.__dict__, "api_token": "", "tokens": {"D": hua}}), q, web)
    fill(q, "E")
    res = none.sync_once()
    assert (res["uploaded"], res["waiting"]) == (0, ["E"]) and q.counts()["pending"] == 3
    assert web.get("/api/v1/token", headers={"Authorization": "Bearer owner"}).json()["kind"] == "owner"
    assert web.get("/api/v1/token", headers={"Authorization": "Bearer nope"}).status_code == 403


def test_a_new_version_with_an_odd_name_is_not_taken(tmp_path, monkeypatch):
    """The file name comes from the server and is used in a path here: only a plain name will do."""
    import pytest
    from adventuresync import update
    monkeypatch.setattr(update.sys, "frozen", True, raising=False)
    monkeypatch.setattr(update, "build_prefix", lambda: "AdventureSync-windows-x64")

    class Web:
        def __init__(self, builds):
            self.builds = builds

        def get(self, path):
            import httpx
            return httpx.Response(200, json={"builds": self.builds, "source_version": None})

    good = {"name": "AdventureSync-windows-x64.exe", "version": "9.0", "size": 3}
    for bad in ("AdventureSync-windows-x64/../../evil.exe", "AdventureSync-windows-x64\\..\\evil.exe",
                "AdventureSync-windows-x64.exe/x", "AdventureSync-windows-x64 .exe", "AdventureSync-windows-x64.sh"):
        assert update.check("http://hub", Web([{**good, "name": bad}]), current="0.1") is None, bad
        with pytest.raises(RuntimeError):
            update.target({**good, "name": bad}, tmp_path)
    with pytest.raises(RuntimeError):
        update.target({**good, "version": "../9"}, tmp_path)
    found = update.check("http://hub", Web([good]), current="0.1")
    assert found["name"] == good["name"] and update.target(found, tmp_path).parent == tmp_path


def test_the_addon_in_the_game_is_updated_from_the_server(tmp_path):
    """The server has a newer addon than the game: it is offered, fetched and swapped in, in
    every game version that has an older copy, and nowhere else."""
    import io
    import sys
    import zipfile
    from pathlib import Path
    import pytest
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
    from fastapi.testclient import TestClient
    from app.main import create_app
    from adventuresync import update
    web = TestClient(create_app(db_path=str(tmp_path / "s.db"), write_token="w", read_token="r"))
    offered = web.get("/api/v1/setup").json()["addon_version"]
    assert update.as_numbers(offered)

    def install(flavor, version):
        folder = tmp_path / "game" / flavor / "Interface" / "AddOns"
        (folder / "AdventureCollector").mkdir(parents=True)
        (folder / "AdventureCollector" / "AdventureCollector.toc").write_text(f"## Interface: 1\n## Version: {version}\n")
        (folder / "AdventureCollector" / "Old.lua").write_text("-- from the old version")
        return folder

    old, same = install("_forever_", "0.0.9"), install("_ptr_", offered)
    empty = tmp_path / "game" / "_classic_" / "Interface" / "AddOns"
    empty.mkdir(parents=True)
    dirs = [old, same, empty]
    assert [(Path(a["folder"]).parent.parent.name, a["version"]) for a in update.installed_addons(dirs)] == \
        [("_forever_", "0.0.9"), ("_ptr_", offered)]
    found = update.check_addon("http://hub", dirs, web)
    assert (found["version"], found["installed"], found["folders"]) == (offered, "0.0.9", [str(old)])
    assert update.check_addon("http://hub", [same, empty], web) is None           # up to date, or not installed: nothing to offer
    done = update.fetch_addon(found, web)
    assert done == [old / "AdventureCollector"] and update.toc_version(done[0]) == offered
    assert (done[0] / "Core.lua").is_file() and not (done[0] / "Old.lua").exists()   # replaced whole, not mixed with the old
    assert not (old / ".AdventureCollector.new").exists() and not (empty / "AdventureCollector").exists()
    assert update.check_addon("http://hub", dirs, web) is None
    assert update.toc_version(tmp_path) is None

    # a download that is not the addon is refused before anything in the game is touched
    def zipped(names):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for name in names:
                z.writestr(name, "x")
        return out.getvalue()
    good = ["AdventureCollector/AdventureCollector.toc", "AdventureCollector/Core.lua"]
    assert sorted(update.addon_files(zipped(good + ["AdventureCollector/Bindings.xml", "AdventureCollector/sub/x.lua"]))) == \
        ["AdventureCollector.toc", "Bindings.xml", "Core.lua", "sub/x.lua"]
    for bad in (["AdventureCollector/../evil.lua"], ["../AdventureCollector/Core.lua"], ["Other/Core.lua"], ["AdventureCollector/run.exe"],
                ["AdventureCollector/C:/x.lua"], ["AdventureCollector\\\\evil.lua"], ["/AdventureCollector/Core.lua"]):
        with pytest.raises(RuntimeError):
            update.addon_files(zipped(good + bad))
    with pytest.raises(RuntimeError):
        update.addon_files(zipped(["AdventureCollector/Core.lua"]))                # no .toc: not the addon

    class Broken:
        def get(self, path):
            import httpx
            return httpx.Response(200, content=b"<html>not a zip</html>")
    install("_broken_", "0.0.1")
    target = tmp_path / "game" / "_broken_" / "Interface" / "AddOns"
    with pytest.raises(RuntimeError):
        update.fetch_addon({"version": offered, "folders": [str(target)], "url": "x"}, Broken())
    assert (target / "AdventureCollector" / "Old.lua").is_file()                  # the old addon is still there


def test_screenshot_setting_is_read_from_and_written_to_the_server(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from adventuresync.core import Config, Queue, Uploader
    web = TestClient(create_app(db_path=str(tmp_path / "s.db"), write_token="w", read_token="r"))
    up = Uploader(Config(url="http://hub", api_token="w"), Queue(":memory:"), client=web)
    assert up.screenshots_on() is False
    assert up.set_screenshots(True) == [] and up.screenshots_on() is True
    # changed from another computer: noticed once the minute is up
    other = Uploader(Config(url="http://hub", api_token="w"), Queue(":memory:"), client=web)
    other.set_screenshots(False)
    assert up.screenshots_on() is True and up.settings(fresh=True)["upload_screenshots"] is False
    # a token the server refuses changes nothing, and says so
    bad = Uploader(Config(url="http://hub", api_token="nope"), Queue(":memory:"), client=web)
    assert bad.set_screenshots(True) and bad.screenshots_on() is False


def test_how_many_screenshots_to_keep_is_set_from_the_sync_program(tmp_path):
    from fastapi.testclient import TestClient
    from app.main import create_app
    from adventuresync.core import Config, Queue, Uploader
    web = TestClient(create_app(db_path=str(tmp_path / "s.db"), write_token="w", read_token="r"))
    up = Uploader(Config(url="http://hub", api_token="w"), Queue(":memory:"), client=web)
    assert up.settings()["keep_screenshots"] == 50
    assert up.set_settings(keep_screenshots=20) == [] and up.settings()["keep_screenshots"] == 20
    assert up.settings()["upload_screenshots"] is False                   # the other choice untouched
    assert up.set_settings(keep_screenshots=9999)                         # refused by the server, and said so


def test_the_window_shows_the_servers_copy_of_a_character_when_it_is_newer(tmp_path):
    """A personal token brings every character it holds, played on this computer or another;
    the server's own token only the ones here. The cards show the newer copy, and either can be picked."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
    from fastapi.testclient import TestClient
    from app.main import create_app
    from adventuresync.core import Config, Queue, Uploader, epoch_of
    from adventuresync.gui import merge_cards
    app = create_app(db_path=str(tmp_path / "s.db"), write_token="owner", read_token="r")
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    ming = lan.post("/api/v1/admin/tokens", json={"label": "小明"}).json()["token"]
    # the mac uploaded A (level 12, later) and B (only played there)
    mac = Config(url="http://testserver", api_token=ming, device_id="mac", db_path=str(tmp_path / "mac.db"))
    q = Queue(mac.db_path)
    q.add_snapshot("A", "2026-11-26T20:00:00Z", {"name": "小明德", "level": 12, "money": 500})
    q.add_snapshot("B", "2026-11-26T19:00:00Z", {"name": "小明法", "level": 3})
    assert Uploader(mac, q, web).sync_once()["snapshots"] == 2
    pc = Config(url="http://testserver", api_token=ming, device_id="windows-pc", db_path=str(tmp_path / "pc.db"))
    cloud = {c["id"]: c for c in Uploader(pc, Queue(pc.db_path), web).cloud_characters(["A"])}
    assert set(cloud) == {"A", "B"} and cloud["A"]["device_id"] == "mac" and cloud["A"]["data"]["level"] == 12
    assert cloud["A"]["captured_at"] == epoch_of("2026-11-26T20:00:00Z")
    # the server's own token: only what is on this computer, never everyone's
    owner = Config(**{**pc.__dict__, "api_token": "owner"})
    assert [c["id"] for c in Uploader(owner, Queue(pc.db_path), web).cloud_characters(["A"])] == ["A"]
    assert Uploader(Config(**{**pc.__dict__, "api_token": "nope"}), Queue(pc.db_path), web).cloud_characters(["A"]) == []

    # this computer last saved A at level 10, three hours earlier
    local = [{"id": "A", "name": "小明德", "level": 10, "captured_at": epoch_of("2026-11-26T17:00:00Z")}]
    shown = {e["id"]: e for e in merge_cards(local, list(cloud.values()), {})}
    assert shown["A"]["view"] == "cloud" and shown["A"]["card"]["level"] == 12 and shown["A"]["local"]["level"] == 10
    assert shown["B"]["view"] == "cloud" and shown["B"]["local"] is None
    picked = {e["id"]: e for e in merge_cards(local, list(cloud.values()), {"A": "local"})}
    assert picked["A"]["view"] == "local" and picked["A"]["card"]["level"] == 10                  # picked by hand
    # saved here after the mac: this computer's copy, until it goes up
    later = [{**local[0], "level": 13, "captured_at": epoch_of("2026-11-26T21:00:00Z")}]
    assert {e["id"]: e["view"] for e in merge_cards(later, list(cloud.values()), {})}["A"] == "local"
    assert merge_cards([], [], {}) == []


def test_the_window_shows_full_names_and_remembers_syncing(tmp_path):
    from adventuresync.gui import card_of, merge_cards, remember, remembered
    assert card_of("A", {"name": "亞克", "full_name": "亞克 斯迪"}, 1)["name"] == "亞克 斯迪"
    assert card_of("A", {"name": "亞克"}, 1)["name"] == "亞克" and card_of("A", {}, 1)["name"] == "A"
    # a file from an older addon lacks the full name: the server's copy has it
    here = card_of("A", {"name": "亞克", "level": 10}, 200)
    there = {"id": "A", "captured_at": 100, "device_id": "pc", "data": {"name": "亞克", "full_name": "亞克 斯迪", "level": 9}}
    shown, = merge_cards([here], [there], {})
    assert shown["view"] == "local" and shown["card"]["name"] == "亞克 斯迪" and shown["card"]["level"] == 10
    other = {**there, "data": {"name": "別人", "full_name": "別人 名字"}}       # a renamed character keeps its own name
    assert merge_cards([here], [other], {})[0]["card"]["name"] == "亞克"
    # whether syncing was on, beside the settings file
    path = tmp_path / "config.toml"
    assert remembered(path) == {}
    remember(path, auto=True)
    assert remembered(path) == {"auto": True}
    remember(path, auto=False)
    assert remembered(path)["auto"] is False
    (tmp_path / "window.json").write_text("not json", encoding="utf-8")
    assert remembered(path) == {}


def test_the_browser_is_loaded_when_the_program_starts():
    # A one-file program reads a module from its own file the first time it is imported. Built
    # again in place while it runs, that file is another program by the time 更新 is pressed, so
    # the browser has to be at hand from the start.
    from adventuresync import gui
    assert "webbrowser" in vars(gui)


def test_one_program_at_a_time_opened_again_shows_the_running_one_and_a_newer_one_takes_over(tmp_path):
    import threading
    from adventuresync import tray
    first = tray.Instance(tmp_path, "0.2.18")
    shown, quit_ = threading.Event(), threading.Event()
    first.on_show, first.on_quit = shown.set, lambda: (quit_.set(), first.release())
    assert first.claim()
    assert not tray.Instance(tmp_path, "0.2.18").claim()              # the same version opened again: shows the first, stops
    assert shown.wait(3) and not quit_.is_set()
    assert not tray.Instance(tmp_path, "0.2.9").claim()               # an older one too
    newer = tray.Instance(tmp_path, "0.2.19")
    assert newer.claim() and quit_.is_set()                          # a newer one: the first is asked to quit, it takes over
    assert not tray.Instance(tmp_path, "0.2.19").claim()
    newer.release()
    assert not (tmp_path / "instance.json").exists()
    alone = tray.Instance(tmp_path, "0.2.19")
    assert alone.claim()                                             # none running: this one runs
    alone.release()


def test_an_update_keeps_the_program_s_file_name_so_a_shortcut_still_opens_it(tmp_path):
    current = tmp_path / "AdventureSync-windows-x64.exe"
    current.write_bytes(b"MZ old")
    new = tmp_path / "AdventureSync-windows-x64-0.2.20.exe"
    new.write_bytes(b"MZ new")
    assert update.swap(new, current) == current
    assert current.read_bytes() == b"MZ new" and not new.exists()
    aside = tmp_path / "AdventureSync-windows-x64.exe.old"
    assert aside.read_bytes() == b"MZ old"                          # the running one, moved aside
    assert update.tidy(current, running=current, tries=1) and not aside.exists()   # gone once it has closed
    assert update.tidy(current, running=current, tries=1)                            # nothing to remove: fine


def test_an_update_left_aside_from_before_is_replaced(tmp_path):
    current = tmp_path / "AdventureSync-windows-x64.exe"
    current.write_bytes(b"MZ 2")
    (tmp_path / "AdventureSync-windows-x64.exe.old").write_bytes(b"MZ 1")
    new = tmp_path / "AdventureSync-windows-x64-0.2.21.exe"
    new.write_bytes(b"MZ 3")
    assert update.swap(new, current) == current and current.read_bytes() == b"MZ 3"
    assert (tmp_path / "AdventureSync-windows-x64.exe.old").read_bytes() == b"MZ 2"


@pytest.mark.skipif(not sys.platform.startswith("win"), reason="Windows keeps an open file from being renamed")
def test_when_the_program_cannot_be_moved_aside_the_new_one_keeps_its_own_name(tmp_path):
    current = tmp_path / "AdventureSync-windows-x64.exe"
    current.write_bytes(b"MZ old")
    new = tmp_path / "AdventureSync-windows-x64-0.2.20.exe"
    new.write_bytes(b"MZ new")
    with open(current, "rb"):                                       # held open without letting it be renamed
        assert update.swap(new, current) == new
    assert current.read_bytes() == b"MZ old" and new.read_bytes() == b"MZ new"


def test_the_tray_notice_is_not_said_again_after_the_first_close_window():
    from adventuresync import tray
    t = tray.Tray.__new__(tray.Tray)
    t.icon, t.ok, t._told = None, False, False
    t.hidden(tell=False)
    assert t._told is True


def test_a_program_an_older_version_fetched_takes_the_shortcut_s_name_back(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(update, "_home", None)
    plain = tmp_path / "AdventureSync-windows-x64.exe"
    plain.write_bytes(b"MZ 0.2.19")
    os.utime(plain, (1000, 1000))
    mine = tmp_path / "AdventureSync-windows-x64-0.2.20.exe"     # how 0.2.19 named what it fetched
    mine.write_bytes(b"MZ 0.2.20")
    # a copy goes under the shortcut's name; the running file keeps its own (it reads itself)
    assert update.settle(mine) == plain and update.program() == plain
    assert plain.read_bytes() == b"MZ 0.2.20" and mine.exists()
    assert not list(tmp_path.glob("*.part"))
    # still running from the versioned file: only the old program moved aside goes
    assert update.tidy(running=mine, tries=1)
    assert not (tmp_path / "AdventureSync-windows-x64.exe.old").exists() and mine.exists()
    # opened from the shortcut next time: the versioned copy goes too
    assert update.tidy(plain, running=plain, tries=1) and not mine.exists()
    # the next update is put under that name
    new = tmp_path / "AdventureSync-windows-x64-0.2.21.exe"
    new.write_bytes(b"MZ 0.2.21")
    assert update.swap(new) == plain and plain.read_bytes() == b"MZ 0.2.21"


def test_a_versioned_name_is_kept_when_there_is_nothing_older_to_take_over(tmp_path, monkeypatch):
    import os
    monkeypatch.setattr(update, "_home", None)
    mine = tmp_path / "AdventureSync-windows-x64-0.2.20.exe"
    mine.write_bytes(b"MZ 0.2.20")
    assert update.settle(mine) == mine                              # no plain one beside it
    plain = tmp_path / "AdventureSync-windows-x64.exe"
    plain.write_bytes(b"MZ newer")
    os.utime(mine, (1000, 1000))
    assert update.settle(mine) == mine and plain.read_bytes() == b"MZ newer"   # the plain one is newer
    plain_only = tmp_path / "AdventureSync-windows-x64.exe"
    assert update.settle(plain_only) == plain_only                  # already the plain name


def test_the_bags_and_bank_window_lists_items_best_first_with_what_they_sell_for():
    from adventuresync.gui import card_of, coins_text, stash_label, store_rows, store_summary
    bags = {"slots": 80, "free": 52, "items": {
        1: {"item_id": 2589, "name": "亞麻布", "quality": 1, "count": 23, "sell_price": 13, "item_type": "商品", "item_subtype": "布料"},
        2: {"item_id": 9999, "name": "碎骨頭", "quality": 0, "count": 3, "sell_price": 5},
        3: {"item_id": 2140, "name": "匕首", "quality": 3, "item_level": 21, "sell_price": 4520},
        4: {"item_id": 777, "quality": 2}}}                      # a Lua table: a dict keyed 1, 2, ...
    rows = store_rows(bags)
    assert [r["name"] for r in rows] == ["匕首", "物品 777", "亞麻布", "碎骨頭"]
    linen = rows[2]
    assert linen["count"] == 23 and linen["value"] == 299 and linen["type"] == "商品・布料"
    assert rows[1]["value"] is None and rows[1]["count"] == 1
    assert store_summary(bags) == "已用 28 / 80 格（空 52）　·　4 種物品　·　全部賣給商人約 48 銀 34 銅"
    assert stash_label(bags, "bags") == "背包　已用 28/80"
    assert stash_label(None, "bank") == "銀行　還沒記錄"
    assert coins_text(299) == "2 銀 99 銅" and coins_text(10000) == "1 金" and coins_text(0) == "0 銅"
    card = card_of("Player-1", {"name": "亞克", "bags": bags, "bank": {"seen_at": 1, "items": []}}, 5)
    assert card["bags"] is bags and card["bank"]["seen_at"] == 1


def test_the_bank_shown_is_the_one_seen_last_whichever_computer_saw_it():
    from adventuresync.gui import card_of, merge_cards
    local = [card_of("P-1", {"name": "亞克", "bank": {"seen_at": 100, "items": []}, "bags": {"slots": 4}}, 5000)]
    cloud = [{"id": "P-1", "captured_at": 4000, "device_id": "mac-main",
              "data": {"name": "亞克", "bank": {"seen_at": 3000, "items": [{"item_id": 1}]}, "bags": {"slots": 9}}}]
    e = merge_cards(local, cloud, {})[0]
    assert e["view"] == "local" and e["card"]["bags"]["slots"] == 4        # the card: this computer's newer save
    assert e["card"]["bank"]["seen_at"] == 3000 and e["card"]["bank_from"] == "cloud"   # the bank: seen later elsewhere
    assert e["local"]["bank"]["seen_at"] == 100                            # the copies themselves untouched
    only_here = merge_cards(local, [], {})[0]
    assert only_here["card"]["bank_from"] == "local"


def test_the_personal_page_button_opens_only_the_site_s_address():
    from adventuresync.gui import personal_page
    assert personal_page("https://hub.example.com") == "https://hub.example.com/"
    assert personal_page("http://192.168.1.5:8080/") == "http://192.168.1.5:8080/"
    # nothing to sign in by goes into the browser's address, whatever was typed
    assert personal_page("https://me:secret@hub.example.com/hub/?token=abc#token=xyz") == "https://hub.example.com/hub/"
    assert personal_page("") is None and personal_page("hub.example.com") is None and personal_page(None) is None


def test_a_saved_data_path_is_cut_to_fit_one_line_keeping_the_game_version_and_account():
    import sys as _sys
    from adventuresync.gui import short_save_path
    if _sys.platform.startswith("win"):
        long = r"C:\Program Files (x86)\World of Warcraft\_forever_\WTF\Account\709922277#1\SavedVariables\AdventureCollector.lua"
        assert short_save_path(long) == r"…\_forever_\WTF\Account\709922277#1\SavedVariables\AdventureCollector.lua"
    assert short_save_path("a/b.lua") == "a/b.lua" or short_save_path("a/b.lua") == r"a\b.lua"


def test_the_window_sets_how_each_characters_posts_are_made_with_the_servers_own_styles(tmp_path):
    """冒險: what the website's 製作貼文 shows, through the sync token: each character's mode, how many wait, and its
    styles, the choices being whatever the server offers now."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "server"))
    from fastapi.testclient import TestClient
    from app.main import create_app
    from adventuresync.core import Config, Queue, Uploader
    app = create_app(db_path=str(tmp_path / "s.db"), write_token="owner", read_token="r")
    lan, web = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    ming = lan.post("/api/v1/admin/tokens", json={"label": "小明"}).json()["token"]
    cfg = Config(url="http://testserver", api_token=ming, device_id="pc", db_path=str(tmp_path / "q.db"))
    q = Queue(cfg.db_path)
    q.add_snapshot("A", "2026-11-22T12:00:00Z", {"name": "亞克", "level": 5, "class": "MAGE"})
    up = Uploader(cfg, q, web)
    up.sync_once()
    got = up.feed_studio()
    a, = got["characters"]
    assert (a["id"], a["name"], a["mode"], a["token"]) == ("A", "亞克", "manual", ming)        # new ones start 手動產生
    assert got["tones"] and got["looks"] and got["site"]["tone"]
    assert up.feed_mode("A", "auto", ming) is None and up.feed_studio()["characters"][0]["mode"] == "auto"
    tone, look = got["tones"][-1]["id"], got["looks"][0]["id"]
    assert up.feed_style("A", ming, tone=tone) is None and up.feed_style("A", ming, look="random") is None
    a, = up.feed_studio()["characters"]
    assert (a["tone"], a["look"]) == (tone, "random")
    assert up.feed_style("A", ming, tone="") is None and up.feed_studio()["characters"][0]["tone"] == ""   # back to the site's
    assert up.feed_style("A", ming, tone="no-such") is not None                                        # refused, and said
    assert up.feed_mode("B", "off", ming) is not None                                                  # not this person's
    # no Google account bound to the token: no notices, said as such
    assert up.feed_notices() == {"signed_in": False, "items": []}
    gone = Uploader(Config(**{**cfg.__dict__, "api_token": "nope"}), q, web)
    with pytest.raises(RuntimeError):
        gone.feed_studio()


def test_notices_are_told_in_words_and_only_the_new_ones_count():
    from adventuresync.gui import feed_page, fresh_notices, notice_text, style_choices
    assert feed_page("https://me:pw@hub.example.com/?token=x") == "https://hub.example.com/feed"
    assert feed_page("") is None
    assert notice_text({"kind": "roll", "who": "小華", "title": "夜裡的森林", "points": 87}) == "小華 在你的「夜裡的森林」擲出 87 點"
    assert "超過你的 50 點" in notice_text({"kind": "beat", "who": "小華", "title": "t", "points": 80, "mine": 50})
    assert notice_text({"kind": "post", "who": "小明", "character": "亞克", "title": "t"}) == "小明的 亞克 發了新貼文「t」"
    assert notice_text({"kind": "comment", "who": "阿凱", "title": "t", "text": "好帥"}).endswith("留言：好帥")
    items = [{"at": "2026-12-11T10:00:00Z"}, {"at": "2026-12-11T09:00:00Z"}]
    assert fresh_notices(items, "2026-12-11T09:00:00Z") == items[:1]
    assert fresh_notices(items, None) == items and fresh_notices(items, "2026-12-11T10:00:00Z") == []
    assert style_choices([{"id": "funny", "name": "搞笑"}], "搞笑") == [("", "網站預設（搞笑）"), ("random", "每篇隨機"), ("funny", "搞笑")]


def test_a_friends_posts_are_one_row_and_a_notice_opens_its_post():
    from adventuresync.gui import feed_page, group_notices, notice_parts
    assert feed_page("https://hub.example.com", post="p-1 2") == "https://hub.example.com/feed?post=p-1+2"
    assert feed_page("https://hub.example.com/", make="Player-1-A") == "https://hub.example.com/feed?make=Player-1-A"
    posts = [{"kind": "post", "who": "陳奕愷", "character": "霍克艾", "title": f"第{i}篇", "post_id": f"p{i}"} for i in range(5)]
    roll = {"kind": "roll", "who": "小華", "title": "夜裡", "points": 87, "post_id": "r"}
    other = {"kind": "post", "who": "陳奕愷", "character": "銀月", "title": "別隻", "post_id": "o"}
    rows = group_notices([posts[0], roll, *posts[1:], other])
    assert [(r["kind"], len(r["items"])) for r in rows] == [("post", 5), ("roll", 1), ("post", 1)]   # where its newest is
    assert rows[0]["items"][0]["post_id"] == "p0"
    assert notice_parts(rows[0]) == ("陳奕愷的 霍克艾", "發了 5 篇新貼文", "「第0篇」「第1篇」「第2篇」 等 5 篇")
    assert notice_parts(rows[1]) == ("小華", "擲出 87 點", "在你的「夜裡」")
    assert notice_parts(rows[2])[1] == "發了新貼文"


def test_each_character_has_a_way_to_the_website_where_posts_are_put_up():
    from adventuresync.gui import post_button
    assert post_button({"mode": "auto", "drafts": [{}, {}], "waiting": 3}) == ("到網站發文（2 篇草稿）↗", True)
    assert post_button({"mode": "manual", "drafts": [], "waiting": 4}) == ("到網站製作（4 則可以做）↗", True)
    assert post_button({"mode": "auto", "drafts": [], "waiting": 4}) == ("到網站看製作貼文 ↗", False)   # written by itself
    assert post_button({"mode": "off"}) == ("到網站看製作貼文 ↗", False)
