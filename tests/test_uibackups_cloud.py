"""UI 設定備份 in the cloud: each computer's newest three, listed and fetched only by the token that sent them."""
import io
import json
import zipfile

from conftest import AUTH, open_db


def zipped(made_at, note=""):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("WTF/Account/A/SavedVariables/Questie.lua", "QuestieConfig = {}")
        z.writestr("manifest.json", json.dumps({"made_at": made_at, "reason": "manual", "note": note, "files": 1,
                                                "index": {"Account/A/SavedVariables/Questie.lua": [18, "x"]}}))
    return buf.getvalue()


def send(client, bid, made_at, device="mac-main", headers=AUTH):
    return client.put(f"/api/v1/client/ui-backups/{bid}", params={"device": device, "game": "_forever_"},
                      content=zipped(made_at), headers=headers)


def test_each_computer_keeps_its_newest_three_and_another_computer_can_fetch_them(client):
    for i in range(4):
        assert send(client, f"backup-{i}", 1800000000 + i).status_code == 200
    send(client, "pc-0001", 1800000500, device="windows-pc")
    got = client.get("/api/v1/client/ui-backups", headers=AUTH).json()
    mac = [b["id"] for b in got["backups"] if b["device"] == "mac-main"]
    assert mac == ["backup-3", "backup-2", "backup-1"] and got["kept"] == 3          # the oldest went
    assert [b["id"] for b in got["backups"] if b["device"] == "windows-pc"] == ["pc-0001"]
    first = next(b for b in got["backups"] if b["id"] == "backup-3")
    assert first["taken_at"] == "2027-01-15T08:00:03Z" and first["manifest"]["reason"] == "manual"
    assert "Account/A/SavedVariables/Questie.lua" in first["manifest"]["index"]
    z = client.get("/api/v1/client/ui-backups/backup-3", headers=AUTH)
    assert z.status_code == 200 and "manifest.json" in zipfile.ZipFile(io.BytesIO(z.content)).namelist()
    assert client.get("/api/v1/client/ui-backups/backup-0", headers=AUTH).status_code == 404


def test_another_token_sees_none_of_them_and_a_bad_upload_is_refused(client, tmp_path):
    db = open_db(tmp_path / "server.db")
    with db:
        db.execute("INSERT INTO upload_tokens VALUES ('person1', 'p', NULL, '2026-11-26T00:00:00Z', NULL, NULL)")
    send(client, "owner-backup", 1800000000)
    other = {"Authorization": "Bearer person1"}
    assert client.get("/api/v1/client/ui-backups", headers=other).json()["backups"] == []
    assert client.get("/api/v1/client/ui-backups/owner-backup", headers=other).status_code == 404
    assert send(client, "owner-backup", 1800000001, headers=other).status_code == 409   # not theirs to replace
    assert client.put("/api/v1/client/ui-backups/bad-one1", params={"device": "pc", "game": "_forever_"},
                      content=b"not a zip", headers=AUTH).status_code == 422
    assert client.get("/api/v1/client/ui-backups").status_code in (401, 403)
