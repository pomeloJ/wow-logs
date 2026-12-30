"""自動截圖 (BETA) kept the same on every computer: the newest of the game's choice and the server's wins."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))
from adventuresync import autoshot  # noqa: E402


class FakeUploader:
    def __init__(self, held=None):
        self.held, self.sent = held, []

    def settings(self, character_id=None, fresh=False):
        return {"upload_screenshots": False, "auto_shot": self.held}

    def set_settings(self, **changes):
        self.sent.append(changes)
        if changes["auto_shot"]["at"] > (self.held or {}).get("at", 0):
            self.held = changes["auto_shot"]
        return []


def game(tmp_path, name="_forever_"):
    g = tmp_path / name
    (g / "Interface" / "AddOns" / "AdventureCollector").mkdir(parents=True)
    return g


def saved(on, level, clean, at):
    return {"settings": {"autoShot": on, "autoShotLevel": level, "autoShotClean": clean, "autoShotAt": at}}


def test_the_games_newer_choice_goes_to_the_server(tmp_path):
    up = FakeUploader({"on": False, "level": "some", "clean": "auto", "at": 100})
    held = autoshot.reconcile(up, [(game(tmp_path), saved(True, "often", "ui", 200))])
    assert held == {"on": True, "level": "often", "clean": "ui", "at": 200}
    assert up.sent == [{"auto_shot": held}]


def test_the_servers_newer_choice_is_written_for_the_addon(tmp_path):
    g = game(tmp_path)
    up = FakeUploader({"on": True, "level": "big", "clean": "clean", "at": 300})
    autoshot.reconcile(up, [(g, saved(False, "some", "auto", 200))])
    text = (g / "Interface" / "AddOns" / "AdventureCollector" / "Settings.lua").read_text(encoding="utf-8")
    assert 'autoShot = { on = true, level = "big", clean = "clean", at = 300 }' in text
    assert up.sent == []


def test_a_never_chosen_addon_sends_nothing_and_an_old_addon_is_left_alone(tmp_path):
    up = FakeUploader(None)
    assert autoshot.reconcile(up, [(game(tmp_path), saved(False, "some", "auto", 0)),
                                   (game(tmp_path, "_classic_"), {"settings": {}})]) is None
    assert up.sent == []


def test_a_choice_made_in_the_sync_program_is_sent_and_written_at_once(tmp_path):
    g = game(tmp_path)
    up = FakeUploader(None)
    assert autoshot.choose(up, [g], True, "big", "ui") == []
    assert up.held["on"] is True and up.held["level"] == "big" and up.held["at"] > 0
    assert 'level = "big"' in (g / "Interface" / "AddOns" / "AdventureCollector" / "Settings.lua").read_text(encoding="utf-8")


def test_settings_lua_is_kept_through_an_addon_update(tmp_path):
    folder = game(tmp_path) / "Interface" / "AddOns" / "AdventureCollector"
    (folder / "Settings.lua").write_text("AdventureCollectorRemote = { x = 1 }", encoding="utf-8")
    assert autoshot.kept(folder) == b"AdventureCollectorRemote = { x = 1 }"
    assert autoshot.kept(tmp_path / "nowhere") is None
