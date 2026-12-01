from datetime import datetime

from lanxang.web import api
from lanxang.wiring import layouts
from lanxang.wiring.store import WiringStore


def _scan(servers):
    WiringStore().save({"nodes": [], "links": [], "warnings": [], "panels": []}, {"switches": {}, "unifi": None,
                       "servers": servers}, {}, datetime(2026, 1, 1, 12), keep=2)


def _post(body, path="/api/cabling/layout"):
    return api.handle("POST", path, body)


PVE = {"upd:pve1": {"name": "pve1", "host": "", "ports": [{"name": "eno1", "mac": "aa:bb:cc:00:00:01"},
                                                         {"name": "eno2", "mac": "aa:bb:cc:00:00:02"}]}}


def test_save_valid_layout(isolated_cwd, temp_db):
    _scan(PVE)
    body = {"box": "upd:pve1", "name": "pve1", "rows": [["eno2", "-", "eno1", "extra:m"]],
            "extras": {"m": {"label": "IPMI", "device_id": ""}}}
    assert _post(body) == (200, {"ok": True, "box": "upd:pve1"})
    assert layouts.load()["upd:pve1"]["rows"] == [["eno2", "-", "eno1", "extra:m"]]


def test_create_hand_made_box(isolated_cwd, temp_db):
    status, result = _post({"box": None, "name": "Attic NAS", "rows": [["extra:a"]],
                            "extras": {"a": {"label": "eth0", "device_id": "7"}}})
    assert status == 200 and result["box"] == "box:attic-nas"
    assert layouts.load()["box:attic-nas"]["extras"]["a"] == {"label": "eth0", "device_id": "7"}
    assert _post({"box": None, "name": "Attic NAS", "rows": [], "extras": {}})[1]["box"] == "box:attic-nas-2"


def test_invalid_and_unknown_are_400(isolated_cwd, temp_db):
    _scan(PVE)
    for body in [["not", "a", "dict"], None, "x",
                 {"box": "upd:pve1", "name": "pve1", "rows": [["bad name!"]], "extras": {}},
                 {"box": "upd:pve1", "name": "pve1", "rows": "x", "extras": {}},
                 {"box": "upd:ghost", "name": "ghost", "rows": [], "extras": {}},
                 {"box": 5, "name": "x", "rows": [], "extras": {}},
                 {"box": None, "name": ["x"], "rows": [], "extras": {}},
                 {"box": "upd:pve1", "name": {"a": 1}, "rows": [], "extras": []},
                 {"box": "upd:pve1", "name": "pve1", "rows": [["extra:a"]],
                  "extras": {"a": {"label": "eno1", "device_id": ""}}}]:
        status, result = _post(body)
        assert status == 400 and result["error"], body
    assert _post(["x"], "/api/cabling/layout/delete")[0] == 400
    assert _post({"box": "box:nothing"}, "/api/cabling/layout/delete")[0] == 400
    assert layouts.load() == {}


def test_yaml_faceplate_locks_the_box(isolated_cwd, temp_db):
    _scan(PVE)
    (isolated_cwd / "cabling.yaml").write_text("faceplates:\n  pve1:\n    - [eno1, eno2]\n")
    status, result = _post({"box": "upd:pve1", "name": "pve1", "rows": [["eno2"]], "extras": {}})
    assert status == 409 and "cabling.yaml" in result["error"]


def test_delete_saved_layout(isolated_cwd, temp_db):
    _scan(PVE)
    _post({"box": "upd:pve1", "name": "pve1", "rows": [["eno2", "eno1"]], "extras": {}})
    assert _post({"box": "upd:pve1"}, "/api/cabling/layout/delete") == (200, {"ok": True, "box": "upd:pve1"})
    assert layouts.load() == {}
