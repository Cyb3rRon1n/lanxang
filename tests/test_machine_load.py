"""CPU, memory and disk of the machines on the Updates page: the script's answer, the saved sample, the cards, Trends."""

import json
import shutil
import subprocess
from datetime import datetime, timedelta

import pytest

from lanxang.config.models import LanxangConfig
from lanxang.monitoring import machine_load
from lanxang.monitoring.machine_load import latest, parse, without
from lanxang.web.hosts_page import machine_rows
from lanxang.web.trends_page import render_trends_page
from tests.test_updates import SCRIPT

NOW = datetime(2026, 12, 31, 12, 0)
ANSWER = {"cpu": 0.25, "mem": 8, "maxmem": 32, "disk": 60, "maxdisk": 100, "at": 1}


def _settings(**more):
    return LanxangConfig(updates={"enabled": True, "hosts": [{"name": n, "host": f"192.0.2.{i}"} for i, n in enumerate(
        ("mini", "old", "asleep", "pve"), 5)]}, **more)


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")
def test_script_answers_now(tmp_path):
    (tmp_path / "root/proc").mkdir(parents=True)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for tool in ("awk", "date"):
        (bin_ / tool).symlink_to(shutil.which(tool))
    stat = tmp_path / "root/proc/stat"
    stat.write_text("cpu  100 0 100 700 100 0 0 0 0 0\ncpu0 1 1 1 1\n")
    (tmp_path / "root/proc/meminfo").write_text("MemTotal:  4000 kB\nMemFree: 1 kB\nMemAvailable:  1000 kB\n")
    for name, body in {"timeout": 'shift; exec "$@"', "df": 'echo Filesystem; echo "/dev/a 900 300 100 75% /"',
                       "sleep": f'echo "cpu  150 0 125 900 125 0 0 0 0 0" > {stat}'}.items():
        (bin_ / name).write_text(f"#!/bin/sh\n{body}\n")
        (bin_ / name).chmod(0o755)
    env = {"LANXANG_TEST_ROOT": str(tmp_path / "root"), "LANXANG_TEST_BIN": str(bin_), "SSH_ORIGINAL_COMMAND": f"{SCRIPT} now"}

    def ask():
        data = json.loads(subprocess.run(["/bin/sh", str(SCRIPT)], capture_output=True, text=True, timeout=30, env=env).stdout)
        assert data.pop("at") > 0
        return data
    assert ask() == {"cpu": 0.25, "mem": 3000 * 1024, "maxmem": 4000 * 1024, "disk": 300 * 1024, "maxdisk": 400 * 1024}
    stat.unlink()
    (bin_ / "sleep").write_text("#!/bin/sh\n")
    (tmp_path / "root/proc/meminfo").unlink()
    (bin_ / "df").write_text("#!/bin/sh\nexit 1\n")
    assert ask() == {"cpu": None}                          # nothing readable is still JSON


def test_parse_drops_what_it_cannot_use():
    assert parse("mini", ANSWER) == {"name": "mini", "status": "online", "machine": True, "cpu": 0.25, "mem": 8, "maxmem": 32,
                                     "disk": 60, "maxdisk": 100}
    assert "cpu" not in parse("mini", {**ANSWER, "cpu": None}) and "disk" not in parse("mini", {**ANSWER, "maxdisk": 0})
    for bad in (None, [], {}, {"mem": "8", "maxmem": 32}, {"mem": 8, "maxmem": 0}, {"maxmem": 5}):
        assert parse("mini", bad) is None


def test_only_machines_that_know_the_word_are_asked():
    asked, saved = [], []

    def fetch(host):
        asked.append(host.name)
        if host.name == "asleep":
            raise OSError("no route")
        return json.dumps(ANSWER)
    statuses = {n: {"payload": {"now": True}} for n in ("mini", "asleep", "pve")} | {"old": {"payload": {}}}
    nodes = machine_load.run(_settings(proxmox={"enabled": True, "host": "192.0.2.8"}), NOW, fetch=fetch, statuses=statuses, save=saved.append)
    assert sorted(asked) == ["asleep", "mini"] and [n["name"] for n in nodes] == ["mini"]
    assert saved[0].event_type == machine_load.EVENT and list(latest(saved[0].payload, NOW)) == ["mini"]
    assert latest(saved[0].payload, NOW + timedelta(hours=2)) == {} and latest(None, NOW) == {} == latest({"at": "x"}, NOW)
    assert machine_load.run(LanxangConfig(), NOW, save=saved.append) == [] and len(saved) == 1


def test_cards_and_trends_show_the_readings():
    rows = machine_rows(_settings(), lambda check: None, ["pve"], {"mini": parse("mini", ANSWER), "pve": parse("pve", ANSWER)})
    assert rows == [{"name": "mini", "cpu": 25, "mem": 25, "disk": 60, "detail": "", "problems": []}]
    events = [(NOW - timedelta(minutes=15 * i), {"nodes": [parse("mini", ANSWER), parse("Box", ANSWER)]}) for i in range(8, 0, -1)]
    events = without(events, ["box", None])
    assert {n["name"] for _, p in events for n in p["nodes"]} == {"mini"}
    html = render_trends_page([], events, "24h", NOW)
    assert "<h2>mini</h2>" in html and "mini (Proxmox)" not in html


def test_samples_stay_out_of_the_activity_list(temp_db):
    from lanxang.events.event import LanxangEvent
    from lanxang.knowledge.queries import KnowledgeQueries
    from lanxang.knowledge.store import KnowledgeStore
    KnowledgeStore().save_event(LanxangEvent(machine_load.EVENT, "updates", {"at": "x", "nodes": []}))
    assert KnowledgeQueries().recent_events(10) == []
