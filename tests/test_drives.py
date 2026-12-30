import json
import re
import shutil
import subprocess
from unittest.mock import MagicMock

import pytest

from lanxang.proxmox.discovery import discover_node_storage, pool_members
from lanxang.web import drives
from lanxang.web.drives import handle_post, load_bays, render_all, render_drives


def _leaf(name, state="ONLINE"):
    return {"name": name, "state": state, "leaf": 1}


def _status(groups, scan="scrub repaired 0B", extra=()):
    return {"name": "tank", "scan": scan, "children": [
        {"name": "tank", "children": [{"name": n, "children": m} if m else _leaf(n) for n, m in groups]}, *extra]}


def _disks(count, **more):
    return [{"devpath": f"/dev/sd{chr(97 + i)}", "serial": f"SER{i}", **more} for i in range(count)]


def test_pool_members_match_by_device_and_by_serial():
    disks = _disks(3) + [{"devpath": "/dev/nvme0n1", "serial": "N1"}, {"devpath": "/dev/nvme0n10", "serial": "N10"},
                         {"devpath": "/dev/sdaa", "serial": "LAST"}, {"devpath": "/dev/sdq", "wwn": "0x5000c5"}]
    rows = [{} for _ in disks]
    found = pool_members(_status([("raidz1-0", [_leaf("/dev/sda1"), _leaf("/dev/disk/by-id/ata-Example_SER1-part1"),
                                                _leaf("/dev/sdaa1"), _leaf("/dev/disk/by-id/wwn-0x5000c5-part1")])],
                                 extra=[{"name": "cache", "children": [_leaf("/dev/nvme0n10")]}]), disks, rows)
    assert [r.get("pool") for r in rows] == ["tank", "tank", None, None, "tank", "tank", "tank"]
    assert found == {"drives": 4, "lost": 0, "gone": [], "rebuilding": False, "lose": 1}     # the cache isn't a data drive


@pytest.mark.parametrize("groups, scan, lose", [
    ([("raidz2-0", [_leaf(f"/dev/sd{c}") for c in "abcd"])], "", 2),
    ([("raidz2-0", [_leaf("/dev/sda", "UNAVAIL"), _leaf("/dev/sdb"), _leaf("/dev/sdc")])], "", 1),
    ([("raidz2-0", [_leaf("/dev/sda", "FAULTED")]), ("raidz2-1", [_leaf("/dev/sdb")])], "", 1),      # the weakest group
    ([("mirror-0", [_leaf("/dev/sda"), _leaf("/dev/sdb")])], "", 1),
    ([("mirror-0", [_leaf("/dev/sda"), _leaf("/dev/sdb", "REMOVED")])], "", 0),
    ([("/dev/sda", None), ("/dev/sdb", None)], "", 0),                                                # no redundancy
    ([("draid2:4d:7c:1s-0", [_leaf(f"/dev/sd{c}") for c in "abc"])], "", 2),
    ([("raidz1-0", [_leaf("/dev/sda"), {"name": "spare-1", "children": [_leaf("/dev/sdb", "FAULTED"), _leaf("/dev/sdc")]}])], "", 1),
    ([("raidz1-0", [_leaf("/dev/sda"), _leaf("/dev/sdb")])], "resilver in progress since Sun", None),  # not safe to say yet
    ([], "", None)])
def test_how_many_more_drives_can_fail(groups, scan, lose):
    assert pool_members(_status(groups, scan), _disks(3), [{}, {}, {}])["lose"] == lose


def test_scan_reads_each_pool_and_survives_one_that_fails():
    client = MagicMock()
    api = client.nodes.return_value.disks
    api.zfs.get.return_value = [{"name": "tank", "health": "ONLINE"}, {"name": "odd", "health": "ONLINE"}]
    api.zfs.side_effect = lambda name: MagicMock(get=lambda: {"tank": _status([("mirror-0", [_leaf("/dev/sda1"), _leaf("/dev/sdb1")])])}[name])
    api.list.get.return_value = _disks(2)
    found = discover_node_storage(client, "pve")
    assert found["zfs"][0]["lose"] == 1 and found["zfs"][1] == {"name": "odd", "health": "ONLINE", "size": None, "alloc": None}
    assert [d["pool"] for d in found["disks"]] == ["tank", "tank"]


def _node(**changes):
    disks = [{"dev": f"/dev/sd{chr(97 + i)}", "type": "ssd", "model": "Example SSD", "size": 2050 * 10**9, "serial": f"SERIAL{i}",
              "health": "PASSED", "life": 99 - i, "temp": 35, "bad": 0, "pool": "tank", "state": "ONLINE"} for i in range(4)]
    disks.append({"dev": "/dev/nvme0n1", "type": "nvme", "model": "Board NVMe", "size": 512 * 10**9, "serial": "N", "health": "PASSED"})
    return {"name": "pve", "disks": disks,
            "zfs": [{"name": "tank", "health": "ONLINE", "size": 100, "alloc": 88, "drives": 4, "lost": 0, "lose": 2}], **changes}


def _tiles(html):
    return re.findall(r'class="bay ([^"]*)" data-key="([^"]*)".*?class="bn">([^<]*)<', html)


def test_healthy_server_shows_serials_until_the_bays_are_ordered():
    html = render_drives("attic", _node())
    assert "all 5 healthy" in html and "4 drives · can lose 2" in html and "88% full" in html
    assert "<span>Example</span><span>2 TB · 35°C</span><span>99% life</span>" in html and "Inside: Board NVMe 512 GB" in html and 'id="drives-attic"' in html
    assert [t[2] for t in _tiles(html)] == ["…RIAL0", "…RIAL1", "…RIAL2", "…RIAL3"] and "Put them in the order" in html
    assert [t[1] for t in _tiles(html) if "sel" in t[0]] == ["SERIAL3"]              # the most worn is picked
    html = render_drives("attic", _node(), {"order": ["SERIAL2", "", "SERIAL0", "SERIAL1"], "columns": 2})
    assert [t[2] for t in _tiles(html)] == ["Bay 1", "Bay 2", "Bay 3", "Bay 4", "…RIAL3"] and "--cols:2" in html


def test_a_bad_or_missing_drive_stands_out_in_its_bay():
    node = _node()
    node["disks"][1]["health"] = "FAILED"
    del node["disks"][2]
    node["zfs"][0].update(health="DEGRADED", lost=1, lose=1, gone=["ata-Example_SSD_SERIAL2"])
    order = {"order": ["SERIAL0", "SERIAL1", "SERIAL2", "SERIAL3"], "columns": 4}
    html = render_drives("attic", node, order)
    assert "2 drives need replacing or checking" in html and "3 of 4 drives · can lose 1 more · degraded" in html
    tiles = _tiles(html)
    assert [("bad" in t[0], t[2]) for t in tiles] == [(False, "Bay 1"), (True, "Bay 2"), (True, "Bay 3"), (False, "Bay 4")]
    assert "gone" in tiles[2][0] and "sel" in tiles[1][0] and "Match the serial" in html
    unordered = _tiles(render_drives("attic", node))                                 # shown even before any order was saved
    assert len(unordered) == 4 and "gone" in unordered[3][0]


def test_old_scans_and_small_servers():
    old = _node(zfs=[{"name": "tank", "health": "ONLINE", "size": 100, "alloc": 50}])
    for disk in old["disks"]:
        disk.pop("pool", None), disk.pop("state", None)
    assert "50% full" in render_drives("attic", old) and "can lose" not in render_drives("attic", old)
    assert render_all([("a", {"name": "a"}), ("b", {"name": "b", "disks": []})]) == ""
    assert 'class="dv small"' in render_all([("b", {"name": "b", "disks": old["disks"][4:]})])


def test_names_are_escaped():
    node = _node()
    node["disks"][0].update(model='<b>"x', serial='"><i>')
    html = render_drives("<u>", node)
    assert "<b>\"x" not in html and '"><i>' not in html and "<u>" not in html


def test_saving_the_bay_order(isolated_cwd):
    nodes, good = [_node()], {"node": "pve", "order": ["SERIAL1", "", "SERIAL0"], "columns": 3}
    for bad in ([], {}, {**good, "node": "other"}, {**good, "columns": 0}, {**good, "columns": True}, {**good, "order": []},
                {**good, "order": ["SERIAL1", "SERIAL1"]}, {**good, "order": ["nope"]}, {**good, "order": [1]},
                {**good, "order": [""] * (drives.MAX_BAYS + 1)}):
        assert handle_post(bad, nodes)[0] == 400, bad
    assert load_bays() == {}
    assert handle_post(good, nodes) == (200, {"ok": True})
    assert load_bays() == {"pve": {"order": ["SERIAL1", "", "SERIAL0"], "columns": 3}}
    assert handle_post({**good, "order": ["SERIAL0"]}, nodes)[0] == 200 and load_bays()["pve"]["order"] == ["SERIAL0"]
    from lanxang.config import load_config
    load_config()                                                                    # the setting doesn't upset the config


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_script_parses(tmp_path):
    path = tmp_path / "drives.js"
    path.write_text(re.search(r"<script>(.*)</script>", drives.DRIVES_SCRIPT, re.S).group(1))
    assert subprocess.run(["node", "--check", str(path)], capture_output=True).returncode == 0
    facts = re.search(r'data-facts="([^"]*)"', render_drives("attic", _node())).group(1)
    assert json.loads(facts.replace("&quot;", '"'))["rows"]
