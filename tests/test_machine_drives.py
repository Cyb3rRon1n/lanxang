"""Drives of Linux machines: tools/lanxang-drives run for real against stand-in commands, what Lanxang makes of its
answer, the alerts, and the picture."""

import json
import shutil
import subprocess
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from lanxang.config.models import HealthConfig, LanxangConfig
from lanxang.monitoring import disks, machine_drives
from lanxang.monitoring.machine_drives import parse, zpool_tree
from lanxang.posture.store import PostureStore
from lanxang.proxmox.discovery import pool_members
from lanxang.updates.collect import UpdateError, read_word
from lanxang.web.drives import render_all, render_drives
from lanxang.web.home_page import build_storage

ROOT = Path(__file__).resolve().parent.parent
NOW = datetime(2026, 12, 30, 12, 0)
AT = 1798632000                                      # the same moment


def _block(name, children=(), **more):
    return {"name": name, "path": f"/dev/{name}", "type": "disk", "size": 4 * 10**12, "rota": False, "tran": "sas",
            "model": "EXAMPLE SSD", "serial": f"S-{name}", "wwn": None, "fsavail": None, "fsused": None,
            "children": list(children or []), **more}


def _smart(temp=35, passed=True, **raw):
    return {"model_name": "Example SSD 4TB", "smart_status": {"passed": passed}, "temperature": {"current": temp},
            "ata_smart_attributes": {"table": [{"id": int(k[1:]), "value": 97, "raw": {"string": v}} for k, v in raw.items()]}}


ARRAY = {"name": "md0", "path": "/dev/md0", "type": "raid5", "size": 1, "fsavail": 170, "fsused": 830}


def _data(level="raid5", degraded="0", state="clean", sync="idle", **more):
    names = ("sda", "sdb", "sdc")
    return {"at": AT, "smartctl": True, "lsblk": {"blockdevices": [_block(n, [ARRAY]) for n in names]},
            "smart": {n: _smart(i5="0", i177="3", i199="29 (x)") for n in names},
            "md": {"md0": {"level": level, "disks": "3", "degraded": degraded, "sync": sync, "state": state}},
            "zpool_list": [], "zpool_status": [], **more}


# --- the helper itself

@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_helper_prints_json_and_leaves_sleeping_drives_asleep(tmp_path):
    root, bin_ = tmp_path / "root", tmp_path / "bin"
    bin_.mkdir()
    for tool in ("cat", "cut", "tr", "awk", "date"):
        (bin_ / tool).symlink_to(shutil.which(tool))
    stubs = {"timeout": 'shift; exec "$@"', "lsblk": 'echo \'{"blockdevices": []}\'',
             "zpool": 'if [ "$1" = list ]; then printf "tank\\t100\\t40\\tONLINE\\n"; else printf "  pool: tank\\n\\t\\"odd\\\\\\\\\\n"; fi',
             "smartctl": f'echo "$@" >> {tmp_path}/asked; case "$*" in *sdb*-d*|*-d*sdb*) echo \'{{"smart_status": {{"passed": true}}}}\' ;; '
                         '*sdb*) echo \'{"smartctl": {}}\' ;; *sdc*) echo broken ;; *) echo \'{"power_mode": {"name": "STANDBY"}}\' ;; esac'}
    for name, body in stubs.items():
        (bin_ / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_ / name).chmod(0o755)
    for name, size in (("sda", 9), ("sdb", 9), ("sdc", 9), ("sdd", 0)):
        (root / "sys/block" / name).mkdir(parents=True)
        (root / "sys/block" / name / "size").write_text(f"{size}\n")
    (root / "sys/block/md0/md").mkdir(parents=True)
    (root / "sys/block/md0/md/level").write_text("raid0\n")
    (root / "sys/block/md0/md/raid_disks").write_text("5 (4)\n")
    (root / "sys/block/md0/md/metadata_version").write_text("external:imsm\n")
    result = subprocess.run(["/bin/sh", str(ROOT / "tools/lanxang-drives")], capture_output=True, text=True, timeout=30,
                            env={"LANXANG_TEST_ROOT": str(root), "LANXANG_TEST_BIN": str(bin_)})
    data = json.loads(result.stdout)
    assert result.stderr == "" and set(data["smart"]) == {"sda", "sdb"}        # sdb through its USB case; sdc said nonsense
    assert data["md"] == {"md0": {"level": "raid0", "disks": "5", "degraded": "", "sync": "", "state": "", "metadata": "external:imsm"}}
    assert data["zpool_list"] == ["tank\t100\t40\tONLINE"] and data["zpool_status"][1] == '\t"odd\\'
    asked = (tmp_path / "asked").read_text()
    assert "sdd" not in asked and all("-n standby" in line for line in asked.splitlines())


def test_status_script_hands_over_the_file_only_for_its_one_word(tmp_path):
    from tests.test_updates import SCRIPT
    store = tmp_path / "var/lib/lanxang-drives"
    env = {"LANXANG_TEST_ROOT": str(tmp_path), "PATH": "/usr/bin:/bin"}

    def ask(command):
        return subprocess.run(["/bin/sh", str(SCRIPT)], capture_output=True, text=True, timeout=60,
                              env={**env, "SSH_ORIGINAL_COMMAND": command}).stdout
    assert ask("/usr/local/bin/lanxang-update-status drives") == "{}\n"
    store.mkdir(parents=True)
    (store / "drives.json").write_text('{"at": 1}\n')
    assert ask("/usr/local/bin/lanxang-update-status drives") == '{"at": 1}\n'
    assert json.loads(ask("drives; touch /tmp/x"))["drives"] is True              # anything else: the normal answer


# --- parsing

def test_an_array_becomes_a_pool():
    node = parse("box", _data())
    assert node["zfs"] == [{"name": "md0", "health": "ONLINE", "size": 1000, "alloc": 830, "drives": 3, "lost": 0, "gone": [],
                            "rebuilding": False, "lose": 1}]
    disk = node["disks"][0]
    assert (disk["pool"], disk["type"], disk["life"], disk["temp"], disk["bad"], disk["crc"], disk["health"]) == \
        ("md0", "ssd", 97, 35, 0, 29, "PASSED")
    assert node["at"] == NOW.isoformat()


@pytest.mark.parametrize("level, degraded, state, sync, health, lose", [
    ("raid0", "", "clean", "", "ONLINE", 0), ("raid0", "", "broken", "", "BROKEN", 0), ("raid1", "0", "clean", "idle", "ONLINE", 2),
    ("raid5", "1", "clean", "idle", "DEGRADED", 0), ("raid6", "1", "clean", "recover", "DEGRADED", None),
    ("raid5", "0", "active", "check", "ONLINE", 1), ("raid5", "2", "clean", "idle", "BROKEN", 0)])
def test_array_states(level, degraded, state, sync, health, lose):
    pool = parse("box", _data(level, degraded, state, sync))["zfs"][0]
    assert (pool["health"], pool["lose"]) == (health, lose)


def test_zfs_status_text_becomes_members():
    status = ["  pool: tank", " state: DEGRADED", "  scan: scrub repaired 0B", "config:", "", "\tNAME  STATE READ WRITE CKSUM",
              "\ttank  DEGRADED 0 0 0", "\t  raidz1-0  DEGRADED 0 0 0", "\t    /dev/sda1  ONLINE 0 0 0", "\t    /dev/sdb1  ONLINE 0 0 0",
              "\t    /dev/disk/by-id/ata-Example_GONE-part1  UNAVAIL 0 0 0", "\tcache", "\t  /dev/sdc1  ONLINE 0 0 0", "",
              "errors: No known data errors", "", "  pool: solo", "config:", "\tsolo ONLINE 0 0 0", "\t  /dev/sdd ONLINE 0 0 0"]
    trees = zpool_tree(status)
    assert [c["name"] for c in trees["tank"]["children"]] == ["tank", "cache"] and set(trees) == {"tank", "solo"}
    blocks = [_block(n) for n in ("sda", "sdb", "sdc", "sdd")]
    node = parse("box", _data(lsblk={"blockdevices": blocks}, md={}, zpool_status=status,
                              zpool_list=["tank\t100\t40\tDEGRADED", "solo\t10\t1\tONLINE", "odd"]))
    tank, solo = node["zfs"]
    assert (tank["drives"], tank["lost"], tank["lose"], tank["gone"]) == (3, 1, 0, ["ata-Example_GONE"])
    assert solo["drives"] == 1 and [d.get("pool") for d in node["disks"]] == ["tank", "tank", "tank", "solo"]


def test_odd_answers_never_raise():
    for data in (None, [], {}, {"at": True, "lsblk": {}}, {"at": AT, "lsblk": []}):
        assert parse("box", data) is None
    odd = parse("box", {"at": AT, "lsblk": {"blockdevices": [_block("sda", size="4"), _block("zd0"), _block("sr0"), 3,
                                                             _block("sdb", children=None), _block("nvme0n1", rota=None)]},
                        "smart": {"sdb": [], "nvme0n1": {"nvme_smart_health_information_log": {"percentage_used": 104, "media_errors": 2}}},
                        "md": [], "zpool_list": "x", "zpool_status": [3, None]})
    assert [(d["dev"], d["type"], d["life"], d["bad"]) for d in odd["disks"]] == [("/dev/sdb", "ssd", None, None), ("/dev/nvme0n1", "nvme", 0, 2)]


def test_a_volume_that_fills_a_drive_says_how_full_it_is():
    part = {"name": "sda1", "path": "/dev/sda1", "fsavail": 10**12, "fsused": 3 * 10**12}
    small = {"name": "sdb1", "path": "/dev/sdb1", "fsavail": 0, "fsused": 10**9}
    node = parse("box", _data(lsblk={"blockdevices": [_block("sda", [part]), _block("sdb", [small])]}, md={}))
    assert [d.get("full") for d in node["disks"]] == [75, None]


# --- reading and alerts

def _settings(**proxmox):
    return LanxangConfig(updates={"enabled": True, "hosts": [{"name": "box", "host": "192.0.2.5"}, {"name": "old", "host": "192.0.2.6"},
                                                             {"name": "pve", "host": "192.0.2.7"}]}, proxmox=proxmox)


STATUSES = {"box": {"payload": {"drives": True}}, "old": {"payload": {}}, "pve": {"payload": {"drives": True}}}


def test_only_machines_with_the_helper_are_read_and_the_last_answer_is_kept(temp_db):
    store, sent, asked = PostureStore(temp_db), [], []
    settings = _settings(enabled=True, host="192.0.2.7")

    def once(data, minutes=0):
        def fetch(host):
            asked.append(host.name)
            if data is None:
                raise UpdateError("no answer")
            return json.dumps(data)
        return machine_drives.run(settings, store, NOW + timedelta(minutes=minutes), fetch=fetch, statuses=STATUSES, send=sent.append)
    once(_data())
    assert asked == ["box"] and sent == []                    # no helper on "old"; "pve" comes with the Proxmox scan
    assert once(None)["box"]["disks"] and sent == []
    once(_data(degraded="1"))
    once(_data(degraded="1"))
    once(None)
    once(_data())
    assert [text.split("\n")[0] for text in sent] == ["**💽 box: md0 is DEGRADED**", "**✅ box: md0 is healthy again**"]
    asleep = _data()
    asleep["smart"]["sda"] = {"power_mode": {"name": "STANDBY"}}
    disk = once(asleep)["box"]["disks"][0]
    assert disk["asleep"] and disk["life"] == 97 and disk["health"] == "PASSED" and disk["temp"] is None

    fresh, late = (machine_drives.nodes(store.statuses(), NOW + timedelta(hours=h))[0] for h in (1, 5))
    assert "old" not in fresh and late["old"] == 5
    assert machine_drives.nodes({}, NOW) == [] and machine_drives.run(LanxangConfig(), PostureStore(temp_db), NOW, statuses={}) == {}


def test_growing_connection_errors_are_said_once_a_day(temp_db):
    store, sent = PostureStore(temp_db), []
    for hours, crc in ((0, 29), (1, 29), (2, 31), (3, 35), (30, 35), (31, 35), (32, None), (33, 35)):
        disks.run(LanxangConfig(), store, NOW + timedelta(hours=hours),
                  [{"name": "box", "disks": [{"dev": "/dev/sde", "serial": "S", "health": "PASSED", "crc": crc}]}], send=sent.append)
    assert ["29 to 31" in sent[0], "31 to 35" in sent[1], len(sent)] == [True, True, 2]


def test_read_drives_asks_for_one_word(monkeypatch, isolated_cwd):
    from types import SimpleNamespace

    from lanxang.updates import collect
    monkeypatch.setattr(collect, "get_client", lambda: "ssh")
    monkeypatch.setattr(collect, "ensure_key", lambda *a, **k: "key")
    host, seen = _settings().updates.hosts[0], []

    def ran(args, **_):
        seen.append(args)
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")
    assert read_word(host, "drives", run=ran) == "{}" and seen[0][-2:] == ["/usr/local/bin/lanxang-update-status", "drives"]
    with pytest.raises(UpdateError, match="refused"):
        read_word(host, "drives", run=lambda *a, **k: SimpleNamespace(returncode=255, stdout="", stderr="refused"))


# --- the pages

def test_storage_lists_the_machine_and_drops_its_own_array_row():
    node = parse("Box", _data())
    arrays = [{"name": "md0", "level": "raid5", "disks": 3, "state": "active", "degraded": False, "failed": 0}]
    found = build_storage(arrays, {}, {}, {"nodes": [{"name": "pve"}]}, {"host": "box"}, machines=[node, {**node, "name": "PVE"}])
    assert [r["name"] for r in found["rows"]] == ["Box md0", "Box disks"] and [h for h, _ in found["servers"]] == ["pve", "Box"]
    assert [r["name"] for r in build_storage(arrays, {}, {}, None, {"host": "other"}, machines=[node])["rows"]][0] == "md0"


def test_picture_small_card_old_reading_and_many_bad_sectors():
    one = parse("mini", _data(lsblk={"blockdevices": [_block("nvme0n1")]}, md={}))
    html = render_drives("mini", one)
    assert 'class="dv small"' in html and "all 1 healthy" not in html and 'class="dedit" style="display:none"' in html
    assert "last read 5 hours ago" in render_drives("mini", {**one, "old": 5})
    assert "smartmontools is missing" in render_drives("mini", {**one, "smart": False})
    node = parse("box", _data())
    node["disks"][0]["bad"], node["disks"][1]["asleep"] = 693, True
    html = render_all([("box", node)], {}, HealthConfig())
    assert "1 drive to watch" in html and "693 so far - copy what matters" in html and "asleep" in html and "29 so far" in html


# --- what goes wrong later

def _watch(temp_db):
    store, sent = PostureStore(temp_db), []

    def once(data, minutes=0, settings=None):
        return machine_drives.run(settings or _settings(), store, NOW + timedelta(minutes=minutes), fetch=lambda host: json.dumps(data),
                                  statuses={"box": STATUSES["box"]}, send=sent.append)
    return store, sent, once


def test_an_array_that_gets_worse_is_said_again(temp_db):
    _, sent, once = _watch(temp_db)
    for degraded in ("0", "1", "1", "2", "2"):
        once(_data(degraded=degraded))
    assert [t.split("\n")[0] for t in sent] == ["**💽 box: md0 is DEGRADED**", "**💽 box: md0 is BROKEN**"]


def test_an_array_that_vanishes_is_said_once_and_forgotten_after_a_week(temp_db):
    _, sent, once = _watch(temp_db)
    once(_data())
    assert once(_data(md={}), 15)["box"]["zfs"][0]["health"] == "ONLINE" and not sent           # one odd read says nothing
    for minutes in (40, 55, 70):
        assert once(_data(md={}), minutes)["box"]["zfs"][0]["health"] == "MISSING"
    assert len(sent) == 1 and "md0 is MISSING" in sent[0]
    assert once(_data(md={}), 60 * 24 * 8)["box"]["zfs"] == [] and len(sent) == 1


def test_a_sleeping_drive_in_a_usb_case_keeps_its_identity(temp_db):
    store, sent, once = _watch(temp_db)
    awake, asleep = _data(), _data()
    awake["smart"]["sda"] |= {"serial_number": "REAL", "smart_status": {"passed": False}}
    asleep["smart"]["sda"] = {"power_mode": {"name": "STANDBY"}}
    for data in (awake, asleep, awake, asleep):
        assert once(data)["box"]["disks"][0]["serial"] == "REAL"
    assert len(sent) == 1 and store.statuses()["machine-disks"]["detail"]["disks"]["box:REAL"]["problems"] == ["failed"]


def test_a_machine_that_is_taken_off_the_list_takes_its_alerts_with_it(temp_db):
    store, _, once = _watch(temp_db)
    failing = _data()
    failing["smart"]["sda"]["smart_status"]["passed"] = False
    once(failing)
    assert store.statuses()["machine-disks"]["ok"] is False
    once(failing, 15, LanxangConfig())
    assert store.statuses()["machine-disks"]["ok"] is True and machine_drives.nodes(store.statuses(), NOW) == []


def test_motherboard_raid_holder_and_multipath_drives():
    data = _data(lsblk={"blockdevices": [_block(n, [{"name": "mpatha", "type": "mpath"}]) for n in ("sda", "sdb")] + [_block("sdc")]})
    data["md"] = {"md127": {"level": "", "disks": "0", "state": "inactive", "metadata": "external:imsm"}}
    node = parse("box", data)
    assert node["zfs"] == [] and [d["dev"] for d in node["disks"]] == ["/dev/sda", "/dev/sdc"]


def test_a_pool_named_cache_still_shows_its_failed_drive():
    rows = [{}, {}]
    found = pool_members({"name": "cache", "children": [{"name": "cache", "children": [{"name": "mirror-0", "children": [
        {"name": "/dev/sda1", "state": "ONLINE"}, {"name": "/dev/sdb1", "state": "FAULTED"}]}]}]},
        [{"devpath": "/dev/sda"}, {"devpath": "/dev/sdb"}], rows)
    assert (found["drives"], found["lost"], rows[1]["state"]) == (2, 1, "FAULTED")


def test_card_never_says_healthy_over_a_degraded_array():
    node = parse("box", _data(degraded="1"))
    assert "md0 is degraded" in render_drives("box", node) and "healthy" not in render_drives("box", node)
    node["disks"], saved = node["disks"][:1], {"order": ["S-sda", "S-sdb"], "columns": 2}
    html = render_drives("box", node, saved)
    assert 'class="dv small"' not in html and "Not seen" in html
