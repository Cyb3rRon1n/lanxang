from datetime import datetime, timedelta

from lanxang.wiring.store import WiringStore, diff_snapshots


def _snap(port="gi5", speed=1000, up=True):
    return {"nodes": [{"id": "s:core", "name": "core-switch", "kind": "switch"},
                      {"id": "h:1", "name": "nas", "kind": "host"}],
            "links": [{"id": f"s:core|{port}|h:1|", "a": "s:core", "a_port": port, "b": "h:1", "b_port": "",
                       "speed": speed, "up": up}], "panels": [], "warnings": []}


def test_save_latest_prune(temp_db):
    store = WiringStore()
    t0 = datetime(2026, 1, 1)
    for i in range(4):
        store.save(_snap(), {"switches": {}}, {"core-switch": {"ok": True}}, t0 + timedelta(minutes=i), keep=3)
    rows = store.latest(10)
    assert len(rows) == 3 and rows[0]["taken_at"] == t0 + timedelta(minutes=3)
    assert rows[0]["sources"] == {"core-switch": {"ok": True}} and rows[0]["raw"] == {"switches": {}}


def test_diff():
    assert diff_snapshots(None, _snap()) == []
    moved = diff_snapshots(_snap("gi5"), _snap("gi7"))
    assert {"type": "moved", "text": "nas moved: core-switch gi5 → core-switch gi7"} in moved
    assert diff_snapshots(_snap(speed=1000), _snap(speed=100))[0]["type"] == "speed"
    assert diff_snapshots(_snap(up=True), _snap(up=False))[0]["type"] == "down"
    gone = dict(_snap(), links=[])
    assert diff_snapshots(_snap(), gone)[0]["type"] == "removed"
    assert diff_snapshots(gone, _snap())[0]["type"] == "added"

def _server_snap(eno2_port="15"):
    return {"nodes": [{"id": "s:core", "name": "core-switch", "kind": "switch"},
                      {"id": "srv:upd:pve1", "name": "pve1", "kind": "server", "macs": ["aa:bb:cc:00:00:01", "aa:bb:cc:00:00:02"]}],
            "links": [{"id": f"s:core|{port}|srv:upd:pve1|{name}", "a": "s:core", "a_port": port, "b": "srv:upd:pve1",
                       "b_port": name, "speed": 1000, "up": True}
                      for port, name in (("14", "eno1"), (eno2_port, "eno2"))], "panels": [], "warnings": []}


def test_two_cables_to_one_server_are_tracked_per_port():
    assert diff_snapshots(_server_snap(), _server_snap()) == []
    assert diff_snapshots(_server_snap("15"), _server_snap("16")) == \
        [{"type": "moved", "text": "pve1 eno2 moved: core-switch 15 → core-switch 16"}]


def test_upgrade_to_server_boxes_is_quiet():
    old = {"nodes": [{"id": "s:core", "name": "core-switch", "kind": "switch"},
                     {"id": "h:aa:bb:cc:00:00:01", "name": "pve1", "kind": "host"},
                     {"id": "h:aa:bb:cc:00:00:02", "name": "pve1", "kind": "host"}],
           "links": [{"id": f"s:core|{port}|h:{mac}|", "a": "s:core", "a_port": port, "b": f"h:{mac}", "b_port": "",
                      "speed": 1000, "up": True}
                     for port, mac in (("14", "aa:bb:cc:00:00:01"), ("15", "aa:bb:cc:00:00:02"))],
           "panels": [], "warnings": []}
    assert diff_snapshots(old, _server_snap()) == []
