from datetime import datetime


import pytest

from lanxang.config.models import LanxangConfig
from lanxang.wiring import WiringError
from lanxang.wiring.scan import WiringBusy, run_scan, _LOCK
from lanxang.wiring.store import WiringStore

SWITCH_RESULT = {"name": "core-switch", "host": "192.0.2.2", "sys_name": "core-switch",
                 "chassis_mac": "02:00:00:00:00:10", "weak_privacy": True,
                 "ports": {"gi5": {"index": 53, "up": True, "speed": 1000, "alias": ""}},
                 "neighbors": [], "fdb": [{"port": "gi5", "mac": "00:00:5e:00:53:01", "vlan": 1}]}


def _settings(tmp_path):
    return LanxangConfig(wiring={"enabled": True, "cabling_file": str(tmp_path / "cabling.yaml"),
                               "switches": [{"name": "core-switch", "host": "192.0.2.2", "priv": "des"}]})


def test_scan_saves_and_marks_des(temp_db, tmp_path):
    result = run_scan(_settings(tmp_path), WiringStore(), [], env={}, collect=lambda *a, **k: SWITCH_RESULT)
    assert result["sources"]["core-switch"] == {"ok": True, "error": "", "stale": False, "note": "weak privacy (DES)"}
    assert len(WiringStore().latest(5)) == 1


def test_failed_source_reuses_previous_raw(temp_db, tmp_path):
    settings = _settings(tmp_path)
    run_scan(settings, WiringStore(), [], env={}, collect=lambda *a, **k: SWITCH_RESULT)

    def broken(*a, **k):
        raise WiringError("core-switch: Timeout: No Response from 192.0.2.2")

    result = run_scan(settings, WiringStore(), [], env={}, collect=broken)
    source = result["sources"]["core-switch"]
    assert source["ok"] is False and source["stale"] is True and "Timeout" in source["error"]
    assert any(n["name"] == "00:00:5e:00:53:01" for n in result["snapshot"]["nodes"])


def test_busy(temp_db, tmp_path):
    assert _LOCK.acquire(blocking=False)
    try:
        with pytest.raises(WiringBusy):
            run_scan(_settings(tmp_path), WiringStore(), [], env={}, collect=lambda *a, **k: SWITCH_RESULT)
    finally:
        _LOCK.release()

def test_cli_wiring_scan_disabled(isolated_cwd):
    from typer.testing import CliRunner

    from lanxang.cli.main import app

    result = CliRunner().invoke(app, ["wiring", "scan"])
    assert result.exit_code == 0 and "wiring.enabled is false" in result.output


def test_scan_reports_cable_health_and_alerts_once(temp_db, tmp_path):
    settings = _settings(tmp_path)

    def switch(fcs, packets):
        port = {"index": 53, "up": True, "speed": 1000, "alias": "",
                "counters": {"in_errors": 0, "out_errors": 0, "fcs": fcs, "align": 0, "late": 0,
                             "packets": packets, "duplex": "full", "last_change": 1}}
        return {**SWITCH_RESULT, "ports": {"gi5": port}}

    sent = []
    first = run_scan(settings, WiringStore(), [], env={}, collect=lambda *a, **k: switch(0, 1000), send=sent.append)
    assert first["snapshot"]["health"] == [] and sent == []
    bad = run_scan(settings, WiringStore(), [], env={}, collect=lambda *a, **k: switch(400, 50_000), send=sent.append)
    assert [i["kind"] for i in bad["snapshot"]["health"]] == ["crc"] and len(sent) == 1
    run_scan(settings, WiringStore(), [], env={}, collect=lambda *a, **k: switch(800, 100_000), send=sent.append)
    assert len(sent) == 1                                     # still bad: no repeat alert
    run_scan(settings, WiringStore(), [], env={}, collect=lambda *a, **k: switch(800, 200_000), send=sent.append)
    assert len(sent) == 2 and "healthy again" in sent[-1]


def test_a_switch_not_read_keeps_its_cable_problems(temp_db, tmp_path):
    settings = _settings(tmp_path)
    half = {**SWITCH_RESULT, "ports": {"gi5": {"index": 53, "up": True, "speed": 1000, "alias": "",
                                               "counters": {"duplex": "half", "packets": 1}}}}

    def broken(*a, **k):
        raise WiringError("core-switch: Timeout: No Response from 192.0.2.2")

    sent = []
    run_scan(settings, WiringStore(), [], env={}, collect=lambda *a, **k: SWITCH_RESULT, send=sent.append)
    for collect in (lambda *a, **k: half, broken, lambda *a, **k: half):
        result = run_scan(settings, WiringStore(), [], env={}, collect=collect, send=sent.append)
        assert [i["kind"] for i in result["snapshot"]["health"]] == ["duplex"]
    assert len(sent) == 1 and "healthy again" not in sent[0]


def test_scan_passes_update_ports_to_the_map(temp_db, tmp_path, monkeypatch):
    from lanxang.updates import UpdateStore

    def port(name, mac):
        return {"name": name, "mac": mac, "perm_mac": None, "speed": 1000, "up": True, "bus": None,
                "master": None, "master_mac": None}

    UpdateStore().save("pve1", "ssh", {"ports": [port("eno1", "00:00:5e:00:53:01")]}, "", datetime(2026, 1, 1))
    settings = LanxangConfig(wiring=_settings(tmp_path).wiring, updates={"hosts": [{"name": "pve1", "host": "192.0.2.11"}]})
    result = run_scan(settings, WiringStore(), [], env={}, collect=lambda *a, **k: SWITCH_RESULT)
    server = next(n for n in WiringStore().latest(1)[0]["snapshot"]["nodes"] if n["id"] == "srv:upd:pve1")
    assert server["ip"] == "192.0.2.11" and result["snapshot"]["links"][0]["b_port"] == "eno1"

    def broken(*a, **k):
        raise RuntimeError("database locked")

    monkeypatch.setattr("lanxang.updates.UpdateStore.rows", broken)
    run_scan(settings, WiringStore(), [], env={}, collect=lambda *a, **k: SWITCH_RESULT)
    latest = WiringStore().latest(5)
    assert len(latest) == 2 and not [n for n in latest[0]["snapshot"]["nodes"] if n["id"].startswith("srv:")]
