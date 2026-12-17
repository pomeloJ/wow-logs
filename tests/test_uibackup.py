"""UI 設定備份: the game's WTF folder kept as zips, and put back."""
import json
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "agent"))
from adventuresync import uibackup  # noqa: E402


def wtf(tmp_path):
    w = tmp_path / "World of Warcraft" / "_forever_" / "WTF"
    files = {"Config.wtf": "SET gxWindow 1", "Account/A#1/SavedVariables/Questie.lua": "QuestieConfig = {a=1}",
             "Account/A#1/SavedVariables/Questie.lua.bak": "old", "Account/A#1/SavedVariables/AdventureCollector.lua": "big",
             "Account/A#1/bindings-cache.wtf": "bind", "Account/A#1/cache.md5": "x",
             "Account/A#1/94/亞克/layout-local.txt": "pos", "Account/A#1/94/亞克/config-cache.old": "old"}
    for name, text in files.items():
        (w / name).parent.mkdir(parents=True, exist_ok=True)
        (w / name).write_text(text, encoding="utf-8")
    return w


def test_a_backup_holds_the_settings_and_leaves_out_copies_and_the_recorded_data(tmp_path):
    w, home = wtf(tmp_path), tmp_path / "home"
    assert uibackup.wtf_of(w.parent / "Interface" / "AddOns") == w
    b = uibackup.backup(w, home, note="打團前")
    assert b["files"] == 4 and b["note"] == "打團前" and b["manual"] and b["key"] == "_forever_"
    with zipfile.ZipFile(b["path"]) as z:
        names = sorted(z.namelist())
    assert names == ["WTF/Account/A#1/94/亞克/layout-local.txt", "WTF/Account/A#1/SavedVariables/Questie.lua",
                     "WTF/Account/A#1/bindings-cache.wtf", "WTF/Config.wtf", "manifest.json"]


def test_one_taken_by_itself_is_not_made_again_when_nothing_changed(tmp_path):
    w, home = wtf(tmp_path), tmp_path / "home"
    first = uibackup.backup(w, home, "update")
    assert uibackup.backup(w, home, "version")["path"] == first["path"]
    (w / "Config.wtf").write_text("SET gxWindow 0", encoding="utf-8")
    assert uibackup.backup(w, home, "update")["path"] != first["path"]
    assert uibackup.backup(w, home, "manual")["manual"]                     # by hand: made anyway
    assert len(uibackup.backups(home)) == 3


def test_only_the_newest_taken_by_themselves_are_kept(tmp_path, monkeypatch):
    w, home = wtf(tmp_path), tmp_path / "home"
    monkeypatch.setattr(uibackup, "AUTO_KEPT", 3)
    mine = uibackup.backup(w, home, "manual", note="留著")
    for i in range(5):
        (w / "Config.wtf").write_text(f"SET n {i}", encoding="utf-8")
        uibackup.backup(w, home, "update")
    held = uibackup.backups(home, "_forever_")
    assert sum(not b["manual"] for b in held) == 3 and any(b["path"] == mine["path"] for b in held)
    assert [b["made_at"] for b in held] == sorted((b["made_at"] for b in held), reverse=True)


def test_a_restore_puts_the_files_back_after_backing_up_what_is_there(tmp_path):
    w, home = wtf(tmp_path), tmp_path / "home"
    b = uibackup.backup(w, home)
    (w / "Account/A#1/SavedVariables/Questie.lua").write_text("QuestieConfig = {a=2}", encoding="utf-8")
    (w / "Account/A#1/SavedVariables/New.lua").write_text("new addon", encoding="utf-8")
    (w / "Account/A#1/bindings-cache.wtf").unlink()
    with pytest.raises(RuntimeError, match="遊戲還開著"):
        uibackup.restore(home, b["path"], w, running=lambda: True)
    assert (w / "Account/A#1/SavedVariables/Questie.lua").read_text(encoding="utf-8") == "QuestieConfig = {a=2}"
    res = uibackup.restore(home, b["path"], w, running=lambda: False)
    assert res["files"] == 4 and res["before"]["reason"] == "restore"
    assert (w / "Account/A#1/SavedVariables/Questie.lua").read_text(encoding="utf-8") == "QuestieConfig = {a=1}"
    assert (w / "Account/A#1/bindings-cache.wtf").exists()
    assert (w / "Account/A#1/SavedVariables/New.lua").exists()             # not in the backup: left
    assert (w / "Account/A#1/SavedVariables/AdventureCollector.lua").read_text(encoding="utf-8") == "big"
    assert not (w.parent / ".WTF.restore").exists()
    with zipfile.ZipFile(res["before"]["path"]) as z:                       # and that restore can be undone
        assert z.read("WTF/Account/A#1/SavedVariables/Questie.lua") == "QuestieConfig = {a=2}".encode()


def test_a_backup_with_a_path_leading_out_is_not_put_back(tmp_path):
    w, home = wtf(tmp_path), tmp_path / "home"
    bad = home / uibackup.FOLDER / "_forever_" / "bad.zip"
    bad.parent.mkdir(parents=True)
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("WTF/../../evil.txt", "x")
        z.writestr(uibackup.MANIFEST, json.dumps({"made_at": 1, "reason": "manual"}))
    with pytest.raises(RuntimeError, match="不對的路徑"):
        uibackup.restore(home, str(bad), w, running=lambda: False)
    assert not (tmp_path / "World of Warcraft" / "evil.txt").exists()


def test_renaming_keeps_it_and_deleting_only_takes_backups(tmp_path):
    w, home = wtf(tmp_path), tmp_path / "home"
    b = uibackup.backup(w, home, "update")
    assert not b["manual"]
    assert uibackup.rename(home, b["path"], "升級前的樣子")
    again, = uibackup.backups(home)
    assert again["note"] == "升級前的樣子" and again["manual"]
    elsewhere = tmp_path / "keep.zip"
    elsewhere.write_bytes(b"x")
    assert not uibackup.delete(home, str(elsewhere)) and elsewhere.exists()
    assert uibackup.delete(home, b["path"]) and uibackup.backups(home) == []


def test_no_wtf_folder_no_backup(tmp_path):
    assert uibackup.backup(tmp_path / "nothing" / "WTF", tmp_path / "home") is None


def test_a_backup_says_what_it_holds_and_what_changed_since_the_one_before(tmp_path):
    w, home = wtf(tmp_path), tmp_path / "home"
    (w / "Account/A#1/macros-cache.txt").write_text('MACRO 1 "a" X\nEND\nMACRO 2 "b" Y\nEND\n', encoding="utf-8")
    (w / "Account/A#1/SavedVariables/ZPerl.lua").write_text("z", encoding="utf-8")
    (w / "Account/A#1/SavedVariables/ZPerl_RaidAdmin.lua").write_text("z", encoding="utf-8")
    (w / "Account/A#1/SavedVariables/Blizzard_CombatLog.lua").write_text("z", encoding="utf-8")
    first = uibackup.backup(w, home, "update")
    assert uibackup.describe(first) == ["帳號：2個插件（Questie、ZPerl）、按鍵、巨集2個", "亞克：視窗位置", "系統：畫面與聲音設定"]
    assert uibackup.compare(None, first) == {"changed": [], "added": [], "gone": []}
    (w / "Account/A#1/SavedVariables/Questie.lua").write_text("QuestieConfig = {a=2}", encoding="utf-8")
    (w / "Account/A#1/94/亞克/layout-local.txt").write_text("moved", encoding="utf-8")
    (w / "Account/A#1/SavedVariables/New.lua").write_text("n", encoding="utf-8")
    (w / "Account/A#1/bindings-cache.wtf").unlink()
    second = uibackup.backup(w, home, "update")
    c = uibackup.compare(first, second)
    assert c == {"changed": ["帳號：Questie", "亞克：視窗位置"], "added": ["帳號：New"], "gone": ["帳號：按鍵"]}
    assert uibackup.changes_text(c) == ["改了　帳號：Questie；亞克：視窗位置", "新增　帳號：New", "少了　帳號：按鍵"]
    assert uibackup.compare(second, second) == {"changed": [], "added": [], "gone": []}


def test_labels_for_the_games_files():
    assert uibackup.label("Account/A#1/94/亞克-斯迪/SavedVariables/Questie.lua") == ("亞克-斯迪", "Questie", True)
    assert uibackup.label("Account/A#1/SavedVariables/ZPerl.lua") == ("帳號", "ZPerl", True)
    assert uibackup.label("Account/A#1/bindings-cache.wtf") == ("帳號", "按鍵", False)
    assert uibackup.label("Account/A#1/94/亞克-斯迪/AddOns.txt") == ("亞克-斯迪", "開啟的插件", False)
    assert uibackup.label("Config.wtf") == ("系統", "畫面與聲音設定", False)


def test_a_restore_refuses_a_backslash_in_a_path(tmp_path):
    home, w = tmp_path / "home", tmp_path / "World of Warcraft" / "_forever_" / "WTF"
    w.mkdir(parents=True)
    (home / uibackup.FOLDER / "_forever_").mkdir(parents=True)
    bad = home / uibackup.FOLDER / "_forever_" / "bad.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("WTF/Account/..\\..\\..\\evil.txt", "x")
        z.writestr(uibackup.MANIFEST, json.dumps({"made_at": 1, "reason": "manual"}))
    with pytest.raises(RuntimeError, match="不對的路徑"):
        uibackup.restore(home, str(bad), w, running=lambda: False)
    assert not list(tmp_path.rglob("evil.txt"))


def test_the_game_is_told_running_on_macos_too():
    assert uibackup.running_in(["/sbin/launchd", "/Applications/World of Warcraft/_classic_era_/World of Warcraft Classic.app/Contents/MacOS/World of Warcraft Classic"])
    assert uibackup.running_in(["/Applications/World of Warcraft/_retail_/World of Warcraft.app/Contents/MacOS/World of Warcraft"])
    assert uibackup.running_in(["Wow"]) and uibackup.running_in(["/x/Wow.app/Contents/MacOS/Wow"])
    assert not uibackup.running_in(["/usr/bin/ssh", "/Applications/Battle.net.app/Contents/MacOS/Battle.net", "WowUp", "/a/AdventureSync"])


def test_only_addons_settings_can_be_put_back_while_the_game_runs(tmp_path):
    w, home = wtf(tmp_path), tmp_path / "home"
    (w / "Account/A#1/SavedVariables/ZPerl.lua").write_text("z1", encoding="utf-8")
    (w / "Account/A#1/SavedVariables/ZPerl_RaidAdmin.lua").write_text("r1", encoding="utf-8")
    (w / "Account/A#1/SavedVariables/Blizzard_CombatLog.lua").write_text("b1", encoding="utf-8")
    (w / "Account/A#1/94/亞克/SavedVariables").mkdir(parents=True)
    (w / "Account/A#1/94/亞克/SavedVariables/Questie.lua").write_text("c1", encoding="utf-8")
    b = uibackup.backup(w, home)
    assert uibackup.addons_in(b) == ["Questie", "ZPerl"]
    for rel in ("Account/A#1/SavedVariables/Questie.lua", "Account/A#1/SavedVariables/ZPerl.lua",
                "Account/A#1/SavedVariables/ZPerl_RaidAdmin.lua", "Account/A#1/SavedVariables/Blizzard_CombatLog.lua",
                "Account/A#1/94/亞克/SavedVariables/Questie.lua", "Account/A#1/bindings-cache.wtf", "Config.wtf"):
        (w / rel).write_text("now", encoding="utf-8")
    with pytest.raises(RuntimeError, match="角色選擇畫面"):                 # everything: the game must be closed
        uibackup.restore(home, b["path"], w, running=lambda: True)
    res = uibackup.restore(home, b["path"], w, running=lambda: True, only=["ZPerl"])   # one addon, with its parts
    assert res["addons"] == ["ZPerl"] and res["files"] == 2
    assert (w / "Account/A#1/SavedVariables/ZPerl_RaidAdmin.lua").read_text(encoding="utf-8") == "r1"
    assert (w / "Account/A#1/SavedVariables/Questie.lua").read_text(encoding="utf-8") == "now"
    res = uibackup.restore(home, b["path"], w, running=lambda: True, only="addons")    # every addon, account and characters
    assert res["addons"] == ["Questie", "ZPerl"] and res["files"] == 4
    assert (w / "Account/A#1/94/亞克/SavedVariables/Questie.lua").read_text(encoding="utf-8") == "c1"
    for rel in ("Account/A#1/SavedVariables/Blizzard_CombatLog.lua", "Account/A#1/bindings-cache.wtf", "Config.wtf"):
        assert (w / rel).read_text(encoding="utf-8") == "now"                # the game's own: left
    with pytest.raises(RuntimeError, match="沒有選的插件"):
        uibackup.restore(home, b["path"], w, running=lambda: True, only=["NoSuch"])
