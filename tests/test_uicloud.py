"""UI 設定備份 across computers: each computer's newest backups sent to the server (the account's name left out of
Config.wtf), and another computer's fetched and put back here, into this computer's account folder."""
import io
import zipfile

from conftest import TOKEN

from adventuresync import uibackup, uicloud
from adventuresync.core import Config, Uploader


def game(root, account="A#1", config="SET gxWindow 1\nSET accountName \"someone@example.com\"\nSET portal \"TW\"\n"):
    w = root / "World of Warcraft" / "_forever_" / "WTF"
    files = {"Config.wtf": config, f"Account/{account}/SavedVariables/Questie.lua": "QuestieConfig = {a=1}",
             f"Account/{account}/bindings-cache.wtf": "bind", f"Account/{account}/94/亞克/layout-local.txt": "pos"}
    for name, text in files.items():
        (w / name).parent.mkdir(parents=True, exist_ok=True)
        (w / name).write_text(text, encoding="utf-8")
    return w


def uploader(client, device):
    return Uploader(Config(url="http://testserver", api_token=TOKEN, device_id=device), None, client)


def test_a_computers_backups_go_to_the_cloud_once_without_the_account_name(client, tmp_path):
    home, w = tmp_path / "home", game(tmp_path)
    for i in range(4):
        (w / "Account/A#1/bindings-cache.wtf").write_text(f"bind {i}", encoding="utf-8")
        uibackup.backup(w, home, "manual", note=f"第{i}份")
    up = uploader(client, "mac-main")
    assert uicloud.send_new(up, home) == {"sent": 3, "problems": []}         # the newest three
    assert uicloud.send_new(up, home) == {"sent": 0, "problems": []}         # not sent twice
    got = uicloud.listed(up)
    assert [b["note"] for b in got] == ["第3份", "第2份", "第1份"] and all(b["mine"] for b in got)
    assert got[0]["device"] == "mac-main" and got[0]["key"] == "_forever_" and got[0]["words"] == "手動"
    assert got[0]["summary"]["帳號"]["addons"] == ["Questie"]
    z = zipfile.ZipFile(io.BytesIO(up.ui_backup_get(got[0]["id"])))
    config = z.read("WTF/Config.wtf")
    assert b"accountName" not in config and b"gxWindow" in config and b"portal" in config
    assert "game" not in z.read("manifest.json").decode("utf-8")              # no path of this computer


def test_another_computers_backup_is_put_back_in_this_computers_account_folder(client, tmp_path):
    mac_home, mac = tmp_path / "mac", game(tmp_path / "m", account="111#1")
    uibackup.backup(mac, mac_home, "manual")
    uicloud.send_new(uploader(client, "mac-main"), mac_home)

    pc_home = tmp_path / "pc"
    pc = game(tmp_path / "p", account="222#1", config="SET gxWindow 0\nSET accountName \"me@pc\"\n")
    (pc / "Account/222#1/SavedVariables/Questie.lua").write_text("QuestieConfig = {pc=1}", encoding="utf-8")
    up = uploader(client, "windows-pc")
    theirs = [b for b in uicloud.listed(up) if not b["mine"]]
    assert [b["device"] for b in theirs] == ["mac-main"]
    path = uicloud.fetch(up, pc_home, theirs[0]["id"])
    assert uibackup.backups(pc_home) == []                                    # a fetched one is not one of this computer's
    res = uibackup.restore(pc_home, path, pc, running=lambda: False, only="addons")
    assert res["account"] == "111#1 → 222#1" and res["addons"] == ["Questie"]
    assert (pc / "Account/222#1/SavedVariables/Questie.lua").read_text(encoding="utf-8") == "QuestieConfig = {a=1}"
    assert not (pc / "Account/111#1").exists()
    assert "gxWindow 0" in (pc / "Config.wtf").read_text(encoding="utf-8")   # only addons: the display is left
    res = uibackup.restore(pc_home, path, pc, running=lambda: False)          # everything: its display, this account
    config = (pc / "Config.wtf").read_text(encoding="utf-8")
    assert "gxWindow 1" in config and 'accountName "me@pc"' in config and "someone@example.com" not in config


def test_the_account_folder_is_moved_only_when_it_is_plain_which():
    assert uibackup.account_moved(["Account/X/a.lua"], _wtf_with()) is None              # no account here
    assert uicloud.keep_private(b"SET a 1", b"SET accountName \"x\"\r\n") == b"SET a 1\nSET accountName \"x\"\r\n"
    assert uicloud.keep_private(b"SET a 1\n", None) == b"SET a 1\n"
    assert uicloud.device_name("我的 PC/1") == "我的 PC_1" and uicloud.device_name("") == "device"


def _wtf_with(*accounts):
    import tempfile
    from pathlib import Path
    w = Path(tempfile.mkdtemp()) / "WTF"
    for a in accounts:
        (w / "Account" / a).mkdir(parents=True)
    return w


def test_two_account_folders_here_are_not_guessed_between(tmp_path):
    w = _wtf_with("A#1", "B#1")
    assert uibackup.account_moved(["Account/X#1/SavedVariables/Q.lua"], w) is None
    one = _wtf_with("A#1")
    assert uibackup.account_moved(["Account/A#1/SavedVariables/Q.lua"], one) is None     # the same folder
    assert uibackup.account_moved(["Account/X#1/SavedVariables/Q.lua"], one) == ("X#1", "A#1")


def test_the_days_backup_is_due_once_a_day(tmp_path):
    assert uicloud.daily_due(tmp_path, "_forever_", "2026-12-30")
    uicloud.daily_done(tmp_path, "_forever_", "2026-12-30")
    assert not uicloud.daily_due(tmp_path, "_forever_", "2026-12-30")
    assert uicloud.daily_due(tmp_path, "_forever_", "2026-12-31") and uicloud.daily_due(tmp_path, "_classic_", "2026-12-30")
