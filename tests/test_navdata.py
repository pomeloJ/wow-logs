"""Walking maps (navdata.py): routes keep off what the map blocks, and the owner's 圖資 panel.

The real decoder and maps never come with the repository, so a stand-in decoder is written here: a
continent of ground with a wall across Westfall that has a gap only in its east."""
import json
import os

import pytest
from conftest import READ_TOKEN

READ = {"Authorization": f"Bearer {READ_TOKEN}"}

FAKE = '''
class Map:
    cell = 8.0
    def kind(self, x, y):
        if not (-16000 <= x <= 6400 and -7467 <= y <= 4800):
            return None
        if -10600 < x < -10500 and y > 1000:
            return 0                       # the wall
        if -9700 < x < -9600 and y < 0:
            return 2                       # a stream
        return 1
    def bounds(self):
        return (-16000, 6400, -7467, 4800)
    def info(self):
        return {"map": 0, "name": "Eastern Kingdoms", "clusters": 1, "files": 1, "bytes": 2048, "build": "1.2.3",
                "cell_yards": 8.0, "bounds": [-16000, 6400, -7467, 4800]}

def load(folder):
    return {0: Map()}
'''


def install(tmp_path, monkeypatch, version="1.0.0"):
    folder = tmp_path / "nav"
    (folder / "Nav").mkdir(parents=True)
    (folder / "Nav" / "Nav0.lua").write_text("-- a map", encoding="utf-8")
    (folder / "source.json").write_text(json.dumps({"addon": "Shortest Path Forever", "addon_version": version,
                                                     "uploaded_at": "2026-12-06T00:00:00Z"}), encoding="utf-8")
    decoder = tmp_path / "navgrid.py"
    decoder.write_text(FAKE, encoding="utf-8")
    monkeypatch.setenv("AH_NAV_DIR", str(folder))
    monkeypatch.setenv("AH_NAV_DECODER", str(decoder))
    return folder, decoder


def test_a_route_goes_round_what_the_walking_map_blocks(tmp_path, monkeypatch):
    install(tmp_path, monkeypatch)
    import test_navigate
    client = test_navigate.nav.__wrapped__(tmp_path)
    r = client.get("/api/v1/world/route?from_map=1436&from_x=30&from_y=30&to_map=1436&to_x=30&to_y=70", headers=READ).json()
    assert r["verified_passable"] is True and r["confidence"] == "high" and "走路地圖" in r["note"]
    assert r["walking_map"]["cells_guessed"] == 0 and r["walking_map"]["build"] == "1.2.3"
    assert any(w["x"] > 57 for w in r["waypoints"])           # through the gap in the east, not straight across
    assert r["distance_yards"] > r["straight_yards"] * 1.3


def test_without_a_way_through_the_route_is_guessed_and_says_so(tmp_path, monkeypatch):
    _, decoder = install(tmp_path, monkeypatch)
    decoder.write_text(FAKE.replace("and y > 1000", ""), encoding="utf-8")      # the wall closed
    import test_navigate
    client = test_navigate.nav.__wrapped__(tmp_path)
    r = client.get("/api/v1/world/route?from_map=1436&from_x=30&from_y=30&to_map=1436&to_x=30&to_y=70", headers=READ).json()
    assert r["verified_passable"] is False and any("找不到走得到的路" in w for w in r["warnings"])


def test_the_panel_says_what_is_installed_and_whether_the_addon_is_newer(tmp_path):
    from app import navdata
    folder = tmp_path / "nav"
    n = navdata.NavData(str(folder), str(tmp_path / "missing.py"), fetch_latest=lambda: {"version": "1.53.0"})
    st = n.status()
    assert st["installed"] is False and "scripts/upload-nav.sh" in st["problem"]
    (folder / "Nav").mkdir(parents=True)
    (folder / "Nav" / "Nav0.lua").write_text("--", encoding="utf-8")
    assert "decoder" in n.status()["problem"]
    (tmp_path / "navgrid.py").write_text(FAKE, encoding="utf-8")
    (folder / "source.json").write_text(json.dumps({"addon_version": "1.52.3"}), encoding="utf-8")
    n = navdata.NavData(str(folder), str(tmp_path / "navgrid.py"), fetch_latest=lambda: {"version": "1.53.0"})
    st = n.status()
    assert st["installed"] and st["maps"][0]["name"] == "Eastern Kingdoms" and st["upstream"]["newer"] is True
    png = n.continent_png(0, width=60)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    assert navdata.snap(n.get(0), -10590, 2000)[2] > 0      # out of the wall to the nearest ground
    broken = navdata.NavData(str(folder), str(tmp_path / "navgrid.py"), fetch_latest=lambda: 1 / 0)
    assert "ZeroDivisionError" in broken.status()["upstream"]["error"] and broken.status()["upstream"]["newer"] is False


def test_the_panel_answers_only_on_the_local_network(tmp_path, monkeypatch):
    install(tmp_path, monkeypatch)
    import test_navigate
    from fastapi.testclient import TestClient
    app = test_navigate.nav.__wrapped__(tmp_path).app
    client, outside = TestClient(app, client=("192.168.1.5", 1)), TestClient(app, client=("203.0.113.9", 1))
    app.state.nav._fetch_latest = lambda: {"version": "1.0.0"}
    st = client.get("/api/v1/admin/nav").json()
    assert st["installed"] and st["upstream"]["newer"] is False and st["source"]["addon_version"] == "1.0.0"
    assert client.get("/api/v1/admin/nav/continent/0.png").content[:4] == b"\x89PNG"
    assert client.get("/api/v1/admin/nav/continent/7.png").status_code == 404
    assert outside.get("/api/v1/admin/nav").status_code == 404
