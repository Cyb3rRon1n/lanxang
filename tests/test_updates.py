"""Update status: the remote script (run for real against fixture files and stand-in commands), the parser, the
SSH and Home Assistant sources, the store, the alerts, the Hosts page section, the Setup card and the chat tool."""

import gzip
import json
import os
import shutil
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from lanxang.alerts import AlertStore
from lanxang.config.models import HomeAssistantConfig, LanxangConfig, UpdateHost, UpdatesConfig
from lanxang.updates import UpdateStore, alert, overview, run, summary_line
from lanxang.updates.collect import UpdateError, authorized_keys_line, check_homeassistant, check_ssh, parse

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "lanxang-update-status"
FIXTURES = Path(__file__).resolve().parent / "fixtures" / "updates"
TOOLS = ("cat", "cut", "grep", "sed", "awk", "sort", "date", "stat", "head", "tail", "tr", "gzip", "timeout", "xargs")
NOW = datetime(2026, 11, 20, 12, 0)

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")


# --- the script, against fixtures


def _stub(folder, name, body):

    path = folder / name
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)


def _script(tmp_path, files=None, stubs=None):
    """Runs tools/lanxang-update-status with every path under tmp_path/root and only the given commands on PATH."""

    root, bin_ = tmp_path / "root", tmp_path / "bin"
    bin_.mkdir()
    for tool in TOOLS:
        if shutil.which(tool):
            (bin_ / tool).symlink_to(shutil.which(tool))
    _stub(bin_, "uname", 'if [ "$1" = -m ]; then echo x86_64; else echo 6.8.0-40-generic; fi')
    for name, body in (stubs or {}).items():
        _stub(bin_, name, body)
    for name, content in (files or {}).items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if content is None:
            path.mkdir(exist_ok=True)
        elif isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content)
    root.mkdir(exist_ok=True)
    result = subprocess.run(["sh", str(SCRIPT)], capture_output=True, text=True, timeout=60,
                            env={"LANXANG_TEST_ROOT": str(root), "LANXANG_TEST_BIN": str(bin_), "HOME": str(tmp_path),
                                 "TZ": "UTC"})
    assert result.returncode == 0, result.stderr

    return json.loads(result.stdout)                   # valid JSON or the test fails here


APT_STUBS = {
    "apt-get": "exit 0", "dpkg": "exit 0", "unattended-upgrade": "exit 0",
    "dpkg-query": 'for p in "$@"; do case "$p" in -*) ;; bash) printf "S\\tbash\\t\\tGNU Bourne Again SHell\\n" ;; '
                  'openssl) printf "S\\topenssl\\t\\tSecure Sockets Layer toolkit\\n" ;; esac; done',
    "apt": f"cat {FIXTURES / 'apt_upgradable.txt'}",
    "apt-config": 'if [ "$2" = APT::Periodic::Unattended-Upgrade ]; then head -n 1 "$CONFIG"; '
                  'else tail -n +2 "$CONFIG"; fi',
}


def _apt_files(dump=None):

    return {
        "etc/os-release": 'PRETTY_NAME="Ubuntu 24.04.3 LTS"\nNAME="Ubuntu"\n',
        "var/log/apt/history.log": (FIXTURES / "apt_history.txt").read_text(),
        "var/log/apt/history.log.1.gz": gzip.compress((FIXTURES / "apt_history_rotated.txt").read_bytes()),
        "var/run/reboot-required": "*** System restart required ***\n",
        "var/run/reboot-required.pkgs": 'linux-image-6.8.0-41-generic\nweird"name\\with\tstuff\nlinux-image-6.8.0-41-generic\n',
        "var/lib/apt/lists/partial": None,
        "boot/vmlinuz-6.8.0-40-generic": "", "boot/vmlinuz-6.8.0-41-generic": "",
        "proc/sys/kernel/random/boot_id": "5f1c2a9e-0d3b-4e6f-9a7c-1b2d3e4f5a6b\n",
        "config.txt": dump or (FIXTURES / "apt_config_dump.txt").read_text(),
    }


def _apt_stubs(tmp_path):

    return {**APT_STUBS, "apt-config": APT_STUBS["apt-config"].replace("$CONFIG", str(tmp_path / "root" / "config.txt"))}


def test_script_apt_pending_security_history_and_reboot_files(tmp_path):

    out = _script(tmp_path, _apt_files(), _apt_stubs(tmp_path))

    assert out["os"] == "Ubuntu 24.04.3 LTS" and out["package_manager"] == "apt"
    assert out["pending"] == 4 and out["security"] == 2                    # the -security pocket only
    assert out["packages"] == ["bash", "libssl3t64", "openssl", "tzdata"]  # names, for the install plan
    assert out["last_upgrade"] == "2026-11-18T09:30:01Z"                   # newest install/upgrade, not the removal
    assert out["reboot_required"] is True
    assert out["reboot_packages"] == ["linux-image-6.8.0-41-generic", 'weird"name\\withstuff']   # escaped, deduplicated
    assert out["auto_updates"] == "security"                               # no -updates origin allowed
    assert out["cache_age_hours"] == 0
    assert out["running_kernel"] == "6.8.0-40-generic" and out["newest_kernel"] == "6.8.0-41-generic"
    assert out["boot_id"] == "5f1c2a9e-0d3b-4e6f-9a7c-1b2d3e4f5a6b"           # how Lanxang sees a restart happened
    assert out["details"][0] == {"name": "bash", "from": "5.2.21-2ubuntu4", "to": "5.2.21-2ubuntu4.1", "security": False,
                                 "advisory": None, "severity": None, "summary": "GNU Bourne Again SHell"}
    assert [d["name"] for d in out["details"] if d["security"]] == ["libssl3t64", "openssl"]
    assert out["details"][2]["summary"] == "Secure Sockets Layer toolkit" and out["details"][1]["summary"] is None


def test_script_apt_full_auto_updates_and_no_cache(tmp_path):

    dump = (FIXTURES / "apt_config_dump.txt").read_text() + \
        'Unattended-Upgrade::Allowed-Origins:: "${distro_id}:${distro_codename}-updates";\n'
    files = _apt_files(dump)
    del files["var/lib/apt/lists/partial"], files["var/run/reboot-required"]

    out = _script(tmp_path, files, _apt_stubs(tmp_path))

    assert out["auto_updates"] == "full"
    assert out["pending"] is None and out["security"] is None and out["cache_age_hours"] is None   # no lists yet
    assert out["packages"] == []
    assert out["reboot_required"] is True and out["reboot_packages"] == ["kernel"]   # a newer kernel than running


def test_script_dnf(tmp_path):

    now = int(time.time())
    stubs = {
        "dnf": f'case "$*" in *check-update*) cat {FIXTURES / "dnf_check_update.txt"}; exit 100 ;; '
               f'*updateinfo*--updates*) cat {FIXTURES / "dnf_updateinfo.txt"} ;; esac',
        "rpm": f'case "$1" in -qa) printf "1700000000\\n1763380800\\n1600000000\\n" ;; '
               f'-q) case "$*" in *SUMMARY*) printf "S\\037pcre2\\03710.46-1.fc44\\037Perl-compatible regular '
               f'expressions\\n" ;; *) echo "kernel-core 1000"; echo "glibc {now - 10}"; '
               f'echo "package systemd is not installed" ;; esac ;; esac',
    }
    files = {
        "etc/os-release": 'PRETTY_NAME="Fedora Linux 44 (Workstation Edition)"\n',
        "proc/uptime": "100.25 300.00\n",
        "var/cache/libdnf5/updates-0123/repodata/repomd.xml": "<repomd/>",
        "etc/systemd/system/timers.target.wants/dnf5-automatic.timer": "",
        "usr/share/dnf5/dnf5-plugins/automatic.conf": "[commands]\napply_updates = no\n",
        "etc/dnf/dnf5-plugins/automatic.conf": "[commands]\napply_updates = yes\nupgrade_type = security\n",
    }

    out = _script(tmp_path, files, stubs)

    assert out["package_manager"] == "dnf" and out["os"].startswith("Fedora")
    assert out["pending"] == 5 and out["security"] == 3
    assert out["packages"] == ["dnf5", "dnf5-plugins", "pcre2", "pcre2-syntax", "tpm2-tss"]   # without the arch
    pcre2 = next(d for d in out["details"] if d["name"] == "pcre2")
    assert pcre2 == {"name": "pcre2", "from": "10.46-1.fc44", "to": "10.49-1.fc44", "security": True,
                     "advisory": "FEDORA-2026-450395b11f", "severity": "Important",
                     "summary": "Perl-compatible regular expressions"}
    assert [d["name"] for d in out["details"] if d["security"]] == ["pcre2", "pcre2-syntax", "tpm2-tss"]
    assert next(d for d in out["details"] if d["name"] == "dnf5")["advisory"] is None
    assert out["last_upgrade"] == datetime.fromtimestamp(1763380800, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    assert out["reboot_required"] is True and out["reboot_packages"] == ["glibc"]     # installed after boot
    assert out["auto_updates"] == "security"                               # the machine's own file wins
    assert out["cache_age_hours"] == 0


def test_script_unsupported(tmp_path):

    out = _script(tmp_path, {"etc/os-release": 'PRETTY_NAME="Alpine Linux v3.20"\n'})

    assert out["package_manager"] == "unsupported" and out["os"] == "Alpine Linux v3.20"
    assert out["pending"] is None and out["reboot_required"] is None and out["auto_updates"] is None


def test_script_reports_nvidia_gpus_and_ram(tmp_path):

    smi = "printf 'NVIDIA GeForce RTX 4070, 12282, 7838\\nNVIDIA GeForce RTX 3060 Ti, 8192, 0\\n'"
    out = _script(tmp_path, {"proc/meminfo": "MemTotal:       32768000 kB\nMemFree: 1 kB\n"}, {"nvidia-smi": smi})

    assert out["hardware"] == {"gpus": [{"name": "NVIDIA GeForce RTX 4070", "memory_mb": 12282, "used_mb": 7838},
                                        {"name": "NVIDIA GeForce RTX 3060 Ti", "memory_mb": 8192, "used_mb": 0}],
                               "ram_mb": 32000, "arch": "x86_64"}


def test_script_reads_amd_vram_from_sysfs(tmp_path):

    out = _script(tmp_path, {"sys/class/drm/card0/device/mem_info_vram_total": "17163091968\n",
                             "sys/class/drm/card0/device/mem_info_vram_used": "1073741824\n"})

    assert out["hardware"]["gpus"] == [{"name": "AMD GPU", "memory_mb": 16368, "used_mb": 1024}]


@pytest.mark.parametrize("output", ["NVIDIA-SMI has failed because it couldn't communicate with the NVIDIA driver.",
                                    "No devices were found", "NVIDIA GeForce RTX 4070, [N/A], [N/A]"])
def test_script_ignores_nvidia_smi_failures(tmp_path, output):

    out = _script(tmp_path, stubs={"nvidia-smi": f'printf "%s\\n" "{output}"; exit 9'})

    assert out["hardware"]["gpus"] == []


def test_script_keeps_a_unified_chip_without_a_vram_figure(tmp_path):

    smi = "printf 'NVIDIA GB10, [N/A], [N/A]\\n'"
    out = _script(tmp_path, {"proc/meminfo": "MemTotal:       131072000 kB\n"}, {"nvidia-smi": smi})

    assert out["hardware"]["gpus"] == [{"name": "NVIDIA GB10", "memory_mb": None, "used_mb": None}]

    from lanxang.intelligence import advisor

    hw = parse(json.dumps({"package_manager": "apt", **out}))["hardware"]
    hardware = advisor._hardware(hw["gpus"], hw["ram_mb"], "ssh", "spark", datetime(2026, 12, 1))
    assert hardware["unified"] is True and advisor.usable_gb(hardware) == 0.75 * 128000 / 1024


def test_script_no_gpu(tmp_path):

    out = _script(tmp_path)

    assert out["hardware"]["gpus"] == [] and out["hardware"]["ram_mb"] is None


def test_parse_hardware_cleans_odd_values():

    base = {"package_manager": "apt"}
    odd = parse(json.dumps({**base, "hardware": {"gpus": [{"name": "GPU", "memory_mb": "big", "used_mb": -1}]
                                                 + [{"name": "g", "memory_mb": 1}] * 19,
                                                 "ram_mb": "lots", "arch": 5}}))["hardware"]

    assert len(odd["gpus"]) == 8 and odd["gpus"][0] == {"name": "GPU", "memory_mb": None, "used_mb": None}
    assert odd["ram_mb"] is None and odd["arch"] == "5"
    nameless = parse(json.dumps({**base, "hardware": {"gpus": [{"name": None, "memory_mb": 1}, {"name": " "}]}}))
    assert nameless["hardware"]["gpus"] == []
    assert parse(json.dumps({**base, "hardware": "x"}))["hardware"] is None
    assert parse(json.dumps(base))["hardware"] is None


# --- the parser and the sources


def test_parse_checks_every_field():

    payload = parse(json.dumps({"os": "Debian GNU/Linux 12", "package_manager": "apt", "pending": 3, "security": -1,
                                "last_upgrade": "2026-11-18T09:30:01Z", "reboot_required": "yes",
                                "reboot_packages": ["a", 5, None, "x" * 500], "auto_updates": "sometimes",
                                "cache_age_hours": 7, "running_kernel": "6.1.0-27-amd64", "newest_kernel": None}))

    assert payload["pending"] == 3 and payload["security"] is None
    assert payload["last_upgrade"] == "2026-11-18T09:30:01"                # naive UTC, like every stored time
    assert payload["reboot_required"] is None and payload["auto_updates"] is None
    assert payload["reboot_packages"] == ["a", "5", "x" * 80]
    assert parse('{"package_manager": "pacman"}')["package_manager"] == "unsupported"


@pytest.mark.parametrize("garbage", ["", "Permission denied", "[1, 2]", '{"os": "Debian"}', "{broken"])
def test_parse_refuses_garbage(garbage):

    with pytest.raises(UpdateError):
        parse(garbage)


def test_check_ssh_uses_batch_mode_and_the_pinned_script(isolated_cwd, monkeypatch):

    import lanxang.updates.collect as collect

    monkeypatch.setattr(collect, "get_client", lambda: "/usr/bin/ssh")
    monkeypatch.setattr(collect, "ensure_key", lambda path=None: None)
    calls = []

    def fake(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, stdout='{"package_manager": "apt", "pending": 2}', stderr="")

    payload, error = check_ssh(UpdateHost(name="media", host="192.0.2.10"), run=fake)

    assert error is None and payload["pending"] == 2
    args = calls[0]
    assert "BatchMode=yes" in args and "StrictHostKeyChecking=accept-new" in args
    assert args[-2:] == ["lanxang-updates@192.0.2.10", "/usr/local/bin/lanxang-update-status"]
    assert args[args.index("-i") + 1] == "inventory/updates_ed25519"        # Lanxang's own key by default

    def refused(args, **kwargs):
        return subprocess.CompletedProcess(args, 255, stdout="", stderr="lanxang-updates@192.0.2.10: Permission denied (publickey).")

    def slow(args, **kwargs):
        raise subprocess.TimeoutExpired(args, 90)

    assert check_ssh(UpdateHost(name="media", host="192.0.2.10"), run=refused) == \
        (None, "lanxang-updates@192.0.2.10: Permission denied (publickey).")
    assert check_ssh(UpdateHost(name="media", host="192.0.2.10"), run=slow)[1] == "no answer within 90 s"


def test_check_homeassistant_lists_each_update_by_name():

    from lanxang.monitoring.homeassistant import HomeAssistantError, summarize

    states = json.loads((FIXTURES / "ha_states.json").read_text())
    config = HomeAssistantConfig(enabled=True, url="http://192.0.2.30:8123")

    payload, error = check_homeassistant(config, fetch=lambda c: {"version": "2026.11.3",
                                                                   **summarize(states, {}, c, NOW)})

    assert error is None and payload["os"] == "Home Assistant 2026.11.3" and payload["pending"] == 2
    assert [(u["title"], u["installed"], u["latest"], u["can_install"], u["backup"]) for u in payload["updates"]] == [
        ("Home Assistant Core", "2026.11.3", "2026.11.4", True, True), ("Example add-on", "1.2.0", "1.3.0", True, False)]
    assert payload["updates"][0]["entity_id"] == "update.home_assistant_core_update"

    def down(c):
        raise HomeAssistantError("No answer from http://192.0.2.30:8123: ConnectTimeout")

    assert check_homeassistant(config, fetch=down) == (None, "No answer from http://192.0.2.30:8123: ConnectTimeout")


def test_config_defaults():

    config = LanxangConfig().updates

    assert config == UpdatesConfig()
    assert (config.enabled, config.interval_hours, config.security_days, config.stale_days, config.reboot_days) == \
        (False, 6, 3, 14, 7)
    host = UpdateHost(name="media", host="192.0.2.10")
    assert (host.user, host.port, host.identity_file) == ("lanxang-updates", 22, "")


# --- store, timing and alerts


def _settings(**updates):

    settings = LanxangConfig()
    settings.updates = UpdatesConfig(enabled=True, hosts=[UpdateHost(name="media", host="192.0.2.10")], **updates)
    return settings


def _payload(**fields):

    return {"os": "Ubuntu 26.04 LTS", "package_manager": "apt", "pending": 0, "security": 0,
            "last_upgrade": (NOW - timedelta(days=1)).isoformat(), "reboot_required": False, "reboot_packages": [],
            "auto_updates": "full", "cache_age_hours": 5, "running_kernel": "7.0.0-10-generic",
            "newest_kernel": "7.0.0-10-generic", **fields}


def test_checks_at_most_every_interval(isolated_cwd, temp_db):

    calls = []

    def ssh(host):
        calls.append(host.name)
        return _payload(), None

    settings = _settings()
    run(settings, NOW, ssh=ssh, send=lambda text: None)
    run(settings, NOW + timedelta(hours=5), ssh=ssh, send=lambda text: None)
    assert calls == ["media"]
    run(settings, NOW + timedelta(hours=6), ssh=ssh, send=lambda text: None)
    run(settings, NOW + timedelta(hours=7), force=True, ssh=ssh, send=lambda text: None)
    assert calls == ["media"] * 3

    settings.updates.hosts = []                                           # taken off the list: forgotten
    run(settings, NOW + timedelta(hours=8), force=True, ssh=ssh, send=lambda text: None)
    assert UpdateStore().rows() == {}


def test_alerts_fire_once_when_they_start_and_once_when_they_clear(isolated_cwd, temp_db):

    sent, answer = [], {"payload": _payload(security=2, pending=5, reboot_required=True,
                                            reboot_packages=["linux-image-7.0.0-11-generic"], auto_updates="off")}
    settings = _settings()

    def check(at):
        run(settings, at, force=True, ssh=lambda host: (answer["payload"], None), send=sent.append)
        return [text.splitlines()[0] for text in sent[-10:]]

    check(NOW)
    assert sent == [sent[0]] and "automatic updates are off" in sent[0]   # security/restart: only just seen
    check(NOW + timedelta(days=1))
    assert len(sent) == 1                                                 # still off: not repeated

    check(NOW + timedelta(days=4))                                       # security fixes waited > 3 days
    assert len(sent) == 2 and "security fixes have waited 4 days" in sent[1]
    open_titles = {a["title"] for a in AlertStore().listing(NOW + timedelta(days=4))["open"]}
    assert open_titles == {"media: security fixes waiting"}

    check(NOW + timedelta(days=8))                                       # restart needed > 7 days
    assert len(sent) == 3 and "needed a restart for 8 days" in sent[2]

    answer["payload"] = _payload(last_upgrade=(NOW + timedelta(days=9)).isoformat())
    check(NOW + timedelta(days=9))
    assert {line.splitlines()[0] for line in sent[3:]} == {"**✅ media: security fixes installed**",
                                                           "**✅ media was restarted**"}
    listing = AlertStore().listing(NOW + timedelta(days=9))
    assert listing["open"] == [] and listing["watch"] == []


def test_stale_and_unreachable(isolated_cwd, temp_db):

    sent, answer = [], {"result": (_payload(pending=3, last_upgrade=(NOW - timedelta(days=20)).isoformat()), None)}
    settings = _settings()

    def check(at):
        run(settings, at, force=True, ssh=lambda host: answer["result"], send=sent.append)

    check(NOW)
    assert len(sent) == 1 and "nothing installed for 20 days" in sent[0]
    row = overview(settings, NOW)[0]
    assert row["state"]["stale"] and not row["state"]["security"]

    answer["result"] = (None, "ssh: connect to host 192.0.2.10 port 22: No route to host")
    check(NOW + timedelta(hours=1))
    assert len(sent) == 1                                                # one failure is not yet an alert
    check(NOW + timedelta(hours=2))
    assert len(sent) == 2 and "Can't check updates on media" in sent[1] and "No route to host" in sent[1]
    row = UpdateStore().rows()["media"]
    assert row["failures"] == 2 and row["payload"]["pending"] == 3       # the last good answer is kept

    answer["result"] = (_payload(), None)
    check(NOW + timedelta(hours=3))
    assert {text.splitlines()[0] for text in sent[2:]} == {"**✅ media: update check works again**",
                                                           "**✅ media: updates installed again**"}


def test_turned_off_resolves_its_alerts(isolated_cwd, temp_db):

    settings = _settings()
    run(settings, NOW, ssh=lambda host: (_payload(auto_updates="off"), None), send=lambda text: None)
    assert AlertStore().listing(NOW)["watch"]

    settings.updates.enabled = False
    assert run(settings, NOW + timedelta(hours=1)) is None
    assert AlertStore().listing(NOW + timedelta(hours=1))["watch"] == []


def test_home_assistant_is_a_row_when_its_card_is_on(isolated_cwd, temp_db):

    settings = _settings()
    settings.homeassistant.enabled = True
    ha = {"os": "Home Assistant 2026.11.3", "package_manager": "homeassistant", "pending": 1,
          "updates": [{"title": "Home Assistant Core", "installed": "2026.11.3", "latest": "2026.11.4"}]}

    rows = run(settings, NOW, ssh=lambda host: (_payload(), None), homeassistant=lambda config: (ha, None),
               send=lambda text: None)

    assert set(rows) == {"media", "Home Assistant"} and rows["Home Assistant"]["source"] == "homeassistant"


def test_summary_line():

    def row(**payload):
        return {"payload": payload}

    assert summary_line([row(pending=0)]) is None
    assert summary_line([row(pending=4, security=1), row(pending=2, security=0), row(pending=0, reboot_required=True)]) \
        == "Updates: 2 machines waiting (1 with security fixes), 1 needs a restart."


def test_daily_summary_adds_the_updates_line_only_to_a_summary_with_news():

    from lanxang.monitoring import summary

    base = {"alerts": lambda at, days: {"open": [], "watch": [], "resolved": []}, "devices": lambda: [],
            "changes": lambda since: [], "routes": lambda moment: [],
            "updates": lambda: "Updates: 1 machine waiting."}
    assert summary.build_daily(LanxangConfig(), NOW, base, [])[0] is None

    news = {**base, "alerts": lambda at, days: {"open": [{"opened_at": NOW - timedelta(hours=1), "level": "problem",
                                                         "title": "Printer is offline"}], "watch": [], "resolved": []}}
    text, _ = summary.build_daily(LanxangConfig(), NOW, news, [])
    assert text.endswith("• Updates: 1 machine waiting.")


# --- the pages, the Setup card and the chat tool


def _rows(now):

    return [
        {"host": "media", "source": "ssh", "checked_at": now - timedelta(hours=1), "error": "", "failures": 0,
         "payload": _payload(pending=7, security=2, reboot_required=True, reboot_packages=["kernel"],
                             auto_updates="security", last_upgrade=(now - timedelta(days=2)).isoformat()),
         "state": {"waiting": True, "security": True, "stale": False, "reboot": False, "auto_off": False,
                   "unreachable": False}},
        {"host": "Home Assistant", "source": "homeassistant", "checked_at": now, "error": "", "failures": 0,
         "payload": {"os": "Home Assistant 2026.11.3", "package_manager": "homeassistant", "pending": 1,
                     "updates": [{"title": "Home Assistant Core", "installed": "2026.11.3", "latest": "2026.11.4"}]},
         "state": {"waiting": True, "security": False, "stale": False, "reboot": False, "auto_off": False,
                   "unreachable": False}},
        {"host": "backup-<box>", "source": "ssh", "checked_at": now, "error": "Permission denied (publickey).",
         "failures": 2, "payload": {},
         "state": {"waiting": False, "security": False, "stale": False, "reboot": False, "auto_off": False,
                   "unreachable": True}},
    ]


def test_overview_updates_box_points_to_the_updates_page():

    from lanxang.web.hosts_page import render_hosts_summary, render_updates

    html = render_updates(_rows(NOW), NOW)
    assert "2 machines waiting (1 with security fixes), 1 needs a restart. 1 couldn&#x27;t be checked." in html
    assert 'href="/updates"' in html

    hosts, storage = {"rows": []}, {"rows": []}
    assert 'id="updates"' not in render_hosts_summary(hosts, storage, None)                # off: no section
    assert 'id="updates"' in render_hosts_summary(hosts, storage, None, updates=[])
    assert "No machines checked yet" in render_updates([], NOW)


def test_updates_page_cards(isolated_cwd, temp_db):

    from lanxang.web.updates_page import render_updates_page

    settings = _settings()
    html = render_updates_page(settings, _rows(NOW), [], NOW)

    assert "3 machines need attention" in html and "1 with security fixes" in html
    assert html.index("backup-&lt;box&gt;") < html.index(">media<")                         # trouble first
    assert "Couldn&#x27;t check" in html and "Permission denied" in html
    assert "7 updates · 2 security" in html and "last installed 2 days ago" in html
    assert "auto-updates: security fixes only" in html and "restart needed</span> for kernel" in html
    assert "Home Assistant Core 2026.11.3 → 2026.11.4" in html
    assert "Installing from here is off" in html and 'data-approve=' not in html             # no apply: no button
    assert "Installing updates is turned off" not in html                                   # not on every card
    assert "/api/updates/refresh" in html and "Which machines need updates?" in html
    assert 'href="/updates" aria-current="page"' in html                                   # Servers > Updates tab


def test_refresh_route(isolated_cwd, temp_db, monkeypatch):

    from lanxang.web import api

    assert api.handle("POST", "/api/updates/refresh", {})[0] == 400                    # off

    monkeypatch.setattr(api, "load_config", lambda: _settings())
    import lanxang.updates.collect as collect
    monkeypatch.setattr(collect, "check_ssh", lambda host: (None, "No route to host"))

    status, body = api.handle("POST", "/api/updates/refresh", {})
    assert status == 200 and body == {"ok": True, "machines": 1, "failed": ["media"]}


@pytest.fixture
def env(isolated_cwd, monkeypatch):

    from lanxang.config import local

    environ = {k: v for k, v in os.environ.items() if not k.startswith(("LANXANG_", "ANTHROPIC_"))}
    monkeypatch.setattr(os, "environ", environ)
    monkeypatch.setattr(local, "_APPLIED", set())
    return environ


def test_setup_card_save_test_and_remove(env, isolated_cwd, monkeypatch):

    import lanxang.updates.collect as collect
    from lanxang.config.loader import load_config
    from lanxang.web.settings_page import handle_post, render_settings_page

    page = render_settings_page()
    assert 'id="updates"' in page and "curl -fsSL" in page
    assert "command=&quot;/usr/local/bin/lanxang-update-status&quot;,restrict " in page

    seen = []
    monkeypatch.setattr(collect, "check_ssh", lambda host: (seen.append(host), (_payload(pending=3), None))[1])
    status, data = handle_post("/api/settings/updates/test", {"name": "media", "host": "192.0.2.10", "user": "",
                                                              "port": ""})
    assert status == 200 and '"pending": 3' in data["message"]
    assert seen[0].user == "lanxang-updates" and load_config().updates.hosts == []        # a test saves nothing

    assert handle_post("/api/settings/updates/save", {"name": "media", "host": "192.0.2.10", "port": "2222"})[0] == 200
    config = load_config().updates
    assert config.enabled and [(h.name, h.host, h.port) for h in config.hosts] == [("media", "192.0.2.10", 2222)]
    assert "media" in render_settings_page() and "Remove this machine" in render_settings_page()

    assert handle_post("/api/settings/updates/save", {"name": "media", "host": ""})[0] == 400
    assert handle_post("/api/settings/updates/off", {"name": "media"})[0] == 200
    assert load_config().updates.hosts == [] and not load_config().updates.enabled


def test_authorized_keys_line():

    assert authorized_keys_line("ssh-ed25519 AAAAC3Nza lanxang-updates") == \
        'command="/usr/local/bin/lanxang-update-status",restrict ssh-ed25519 AAAAC3Nza lanxang-updates'


def test_chat_tool(isolated_cwd, temp_db):

    from lanxang.intelligence.tools import build_tools, execute_tool

    assert "get_update_status" not in build_tools(LanxangConfig())
    settings = _settings()
    assert execute_tool(build_tools(settings), "get_update_status", {})["status"] == "not set up"

    run(settings, NOW, ssh=lambda host: (_payload(pending=4, security=1, auto_updates="off"), None),
        send=lambda text: None)
    item = execute_tool(build_tools(settings), "get_update_status", {})["items"][0]
    assert item["machine"] == "media" and item["waiting"] == 4 and item["security"] == 1
    assert "auto_off" in item["problems"]


def test_alert_skips_without_rows(isolated_cwd, temp_db):

    assert alert(_settings(), UpdateStore(), NOW) == []


def test_ssh_env_adds_a_user_entry_only_when_the_uid_has_none(tmp_path):
    from lanxang.updates.collect import ssh_env

    def missing(uid):
        raise KeyError(uid)

    env = ssh_env({"HOME": "/"}, getpwuid=missing, wrapper="/usr/lib/x/libnss_wrapper.so", tmp=tmp_path)
    assert env["LD_PRELOAD"] == "/usr/lib/x/libnss_wrapper.so"
    assert (tmp_path / "lanxang-ssh-passwd").read_text().startswith("lanxang:x:")
    assert env["HOME"] == str(tmp_path)           # "/" is no home for ssh

    plain = ssh_env({"HOME": "/home/x"}, getpwuid=lambda uid: object(), wrapper="/w.so", tmp=tmp_path)
    assert "LD_PRELOAD" not in plain and plain["HOME"] == "/home/x"

    none = ssh_env({}, getpwuid=missing, wrapper="", tmp=tmp_path)
    assert "LD_PRELOAD" not in none


def test_script_reports_wired_ports(tmp_path):
    out = _script(tmp_path, {
        "sys/class/net/eno1/address": "AA:BB:CC:00:00:01\n", "sys/class/net/eno1/carrier": "1\n",
        "sys/class/net/eno1/speed": "1000\n", "sys/class/net/eno1/device/uevent": "PCI_SLOT_NAME=0000:00:1f.6\n",
        "sys/class/net/eno1/master/uevent": "DEVTYPE=bridge\nINTERFACE=vmbr0\n",
        "sys/class/net/eno1/master/address": "aa:bb:cc:00:00:01\n",
        "sys/class/net/enp3s0f1/address": "aa:bb:cc:00:00:03\n", "sys/class/net/enp3s0f1/carrier": "0\n",
        "sys/class/net/enp3s0f1/speed": "-1\n", "sys/class/net/enp3s0f1/device/uevent": "PCI_SLOT_NAME=0000:03:00.1\n",
        "sys/class/net/wlp2s0/address": "aa:bb:cc:00:00:09\n", "sys/class/net/wlp2s0/device/uevent": "x\n",
        "sys/class/net/wlp2s0/wireless/x": "", "sys/class/net/lo/address": "00:00:00:00:00:00\n",
        "sys/class/net/vmbr0/address": "aa:bb:cc:00:00:01\n"})
    assert out["ports"] == [
        {"name": "eno1", "mac": "aa:bb:cc:00:00:01", "perm_mac": None, "speed": 1000, "up": True,
         "bus": "0000:00:1f.6", "master": "vmbr0", "master_mac": "aa:bb:cc:00:00:01"},
        {"name": "enp3s0f1", "mac": "aa:bb:cc:00:00:03", "perm_mac": None, "speed": None, "up": False,
         "bus": "0000:03:00.1", "master": None, "master_mac": None}]


def test_script_reports_bond_slaves_with_their_own_mac(tmp_path):
    out = _script(tmp_path, {
        "sys/class/net/eno1/address": "aa:bb:cc:00:00:10\n", "sys/class/net/eno1/bonding_slave/perm_hwaddr": "aa:bb:cc:00:00:11\n",
        "sys/class/net/eno1/device/uevent": "PCI_SLOT_NAME=0000:01:00.0\n", "sys/class/net/eno1/master/uevent": "INTERFACE=bond0\n"})
    assert out["ports"][0]["perm_mac"] == "aa:bb:cc:00:00:11" and out["ports"][0]["master"] == "bond0"


def test_script_skips_wifi_known_only_by_phy80211_and_keeps_bond_slaves_without_a_device(tmp_path):
    out = _script(tmp_path, {
        "sys/class/net/wlan0/address": "aa:bb:cc:00:00:09\n", "sys/class/net/wlan0/device/uevent": "x\n",
        "sys/class/net/wlan0/phy80211/name": "phy0\n",
        "sys/class/net/eth1/address": "aa:bb:cc:00:00:12\n", "sys/class/net/eth1/bonding_slave/perm_hwaddr": "aa:bb:cc:00:00:13\n",
        "sys/class/net/eth1/master/uevent": "INTERFACE=bond0\n"})
    assert [(p["name"], p["perm_mac"], p["bus"], p["master"]) for p in out["ports"]] == \
        [("eth1", "aa:bb:cc:00:00:13", None, "bond0")]


def test_script_without_sysfs_reports_no_ports(tmp_path):
    assert _script(tmp_path, {})["ports"] == []


def test_parse_ports_cleans_odd_values():
    base = {"package_manager": "apt"}
    assert parse(json.dumps(base))["ports"] == []
    ports = parse(json.dumps({**base, "ports": [
        {"name": "eno1", "mac": "AA-BB-CC-00-00-01", "speed": "fast", "up": "yes"},
        {"name": "", "mac": "aa:bb:cc:00:00:02"}, {"name": "eno3", "mac": "nope"}, "junk"] + [
        {"name": f"p{i}", "mac": f"aa:bb:cc:00:01:{i:02x}"} for i in range(40)]}))["ports"]
    assert ports[0] == {"name": "eno1", "mac": "aa:bb:cc:00:00:01", "perm_mac": None, "speed": None, "up": False,
                        "bus": None, "master": None, "master_mac": None}
    assert len(ports) == 32 and all(p["name"] for p in ports)
