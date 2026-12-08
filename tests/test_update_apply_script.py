"""tools/lanxang-apply, run for real against stand-in commands: what Lanxang's apply key may do on a machine."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "tools" / "lanxang-apply"
TOOLS = ("cat", "tr", "sed", "awk", "tail", "mkdir", "chmod", "rm", "basename", "wc", "sort", "id", "printf", "head",
         "grep")

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")

# systemd-run stand-in: drop its options, run the command now (records the unit name).
SYSTEMD_RUN = """while [ $# -gt 0 ]; do
  case $1 in
    --unit) echo "$2" >> "$CALLS/units"; shift 2 ;;
    --*) shift ;;
    *) break ;;
  esac
done
exec "$@\""""


def _stub(folder, name, body):

    path = folder / name
    path.unlink(missing_ok=True)                # a tool linked in from the system: replace the link, not the tool
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(0o755)


def _apply(tmp_path, request, stubs=None, as_root=False):
    """Runs lanxang-apply the way sshd does (request in SSH_ORIGINAL_COMMAND), or the root pass directly."""

    root, bin_, calls = tmp_path / "root", tmp_path / "bin", tmp_path / "calls"
    for folder in (root, bin_, calls):
        folder.mkdir(exist_ok=True)
    for tool in TOOLS:
        if shutil.which(tool) and not (bin_ / tool).exists():
            (bin_ / tool).symlink_to(shutil.which(tool))
    self_ = tmp_path / "lanxang-apply"
    if not self_.exists():
        shutil.copy(SCRIPT, self_)
        self_.chmod(0o755)
    base = {"sudo": 'echo "sudo $*" >> "$CALLS/sudo"\n[ "$1" = -n ] && shift\nexec "$@"',
            "systemd-run": SYSTEMD_RUN, "systemctl": "exit 3", "pgrep": "exit 1"}
    for name, body in {**base, **(stubs or {})}.items():
        if body is None:
            (bin_ / name).unlink(missing_ok=True)
        else:
            _stub(bin_, name, body)
    env = {"LANXANG_TEST_ROOT": str(root), "LANXANG_TEST_BIN": str(bin_), "LANXANG_TEST_SELF": str(self_),
           "CALLS": str(calls), "SSH_ORIGINAL_COMMAND": request}
    args = ["sh", str(self_)] + (["--root", *request.split()] if as_root else [])
    result = subprocess.run(args, capture_output=True, text=True, timeout=60, env=env)

    return result, json.loads(result.stdout), root, calls


@pytest.mark.parametrize("request_", ["", "id", "rm -rf /", "install", "install ../x", "install a;id", "install $(id)",
                                      "install A", "install " + "a" * 41, "busy now", "job-status", "restart 1", "snapshot x",
                                      "install a b", "install *"])
def test_refuses_anything_but_its_verbs_before_sudo(tmp_path, request_):

    result, answer, _, calls = _apply(tmp_path, request_)

    assert result.returncode == 2 and "error" in answer
    assert not (calls / "sudo").exists()


def test_root_pass_checks_again(tmp_path):

    result, answer, _, _ = _apply(tmp_path, "install ../../etc", as_root=True)

    assert result.returncode == 2 and answer == {"error": "bad-job-id"}


def test_install_apt_runs_in_the_background_and_reports(tmp_path):

    stubs = {"apt-get": 'echo "apt-get $*"'}
    result, answer, root, calls = _apply(tmp_path, "install job-1", stubs)

    assert result.returncode == 0 and answer == {"state": "running", "manager": "apt"}
    assert (calls / "sudo").read_text().split()[:3] == ["sudo", "-n", str(tmp_path / "lanxang-apply")]
    assert (calls / "units").read_text().split() == ["lanxang-apply-job-1"]
    log = (root / "var/lib/lanxang-apply/job-1.log").read_text()
    assert "apt-get update" in log and "--with-new-pkgs upgrade" in log and "full-upgrade" not in log
    assert "--force-confold" in log

    _, status, _, _ = _apply(tmp_path, "job-status job-1", stubs)
    assert status["state"] == "done" and status["exit"] == 0 and "apt-get update" in status["log"]


def test_install_proxmox_uses_full_upgrade(tmp_path):

    _, answer, root, _ = _apply(tmp_path, "install j", {"apt-get": 'echo "apt-get $*"', "pveversion": "echo pve-manager/9.3.1"})

    assert answer["manager"] == "proxmox"
    assert "full-upgrade" in (root / "var/lib/lanxang-apply/j.log").read_text()


def test_install_dnf(tmp_path):

    _, answer, root, _ = _apply(tmp_path, "install j", {"dnf": 'echo "dnf $*"', "apt-get": None})

    assert answer["manager"] == "dnf"
    assert "dnf -y upgrade --refresh" in (root / "var/lib/lanxang-apply/j.log").read_text()


def test_unsupported_machine(tmp_path):

    result, answer, root, _ = _apply(tmp_path, "install j", {"apt-get": None, "dnf": None})

    assert result.returncode == 3 and answer == {"error": "unsupported"}
    assert not (root / "var/lib/lanxang-apply/j.log").exists()


def test_failed_install_and_no_second_run_of_a_job(tmp_path):

    stubs = {"apt-get": 'echo "E: broken \\"quoted\\" \\\\ path"; exit 100'}
    _apply(tmp_path, "install j", stubs)
    _, status, _, _ = _apply(tmp_path, "job-status j", stubs)
    assert status["state"] == "failed" and status["exit"] == 100 and 'broken "quoted"' in status["log"]

    result, again, _, _ = _apply(tmp_path, "install j", stubs)
    assert result.returncode == 2 and again == {"error": "job-exists"}


def test_job_status_unknown_running_and_lost(tmp_path):

    _, unknown, root, _ = _apply(tmp_path, "job-status probe")
    assert unknown == {"state": "unknown"}

    jobs = root / "var/lib/lanxang-apply"
    jobs.mkdir(parents=True)
    (jobs / "j.log").write_text("Reading package lists...\n")
    _, running, _, _ = _apply(tmp_path, "job-status j", {"systemctl": "exit 0"})
    assert running["state"] == "running" and running["exit"] is None
    _, lost, _, _ = _apply(tmp_path, "job-status j", {"systemctl": "exit 3"})
    assert lost["state"] == "lost"


def test_busy_idle_and_each_reason(tmp_path):

    _, idle, _, _ = _apply(tmp_path, "busy")
    assert idle == {"busy": []}

    stubs = {"pgrep": 'case "$*" in *rsync*|*dpkg*) exit 0 ;; esac; exit 1',
             "nvidia-smi": "printf '3\\n55\\n'",
             "loginctl": 'case "$1" in list-sessions) echo "4 1000 adriel seat0";; '
                         'show-session) printf "Type=wayland\\nActive=yes\\n";; esac'}
    _, busy, _, _ = _apply(tmp_path, "busy", stubs)
    assert busy == {"busy": ["installing (dpkg)", "backup running (rsync)", "GPU busy (55%)",
                             "someone is signed in at the desktop"]}


def test_snapshot_lists_what_should_come_back(tmp_path):

    root = tmp_path / "root"
    (root / "proc").mkdir(parents=True)
    (root / "proc" / "mounts").write_text(
        "/dev/sda2 / ext4 rw 0 0\nproc /proc proc rw 0 0\ntmpfs /run tmpfs rw 0 0\n"
        "tank/media /srv/media zfs rw 0 0\n/dev/md0 /srv/pool xfs rw 0 0\n")
    (root / "proc" / "mdstat").write_text(
        "Personalities : [raid6]\nmd0 : active raid6 sdb[0] sdc[1] sdd[2]\n      1 blocks [3/2] [UU_]\n"
        "md1 : active raid1 sde[0] sdf[1]\n      1 blocks [2/2] [UU]\n")
    stubs = {
        "docker": "printf 'jellyfin\\nsonarr\\n'",
        "qm": 'case $1 in list) printf "  VMID NAME STATUS MEM\\n  100 watch running 4096\\n  101 old stopped 1\\n'
              '  102 lab running 1\\n";; config) [ "$2" = 100 ] && echo "onboot: 1"; echo "name: x";; esac',
        "pct": 'case $1 in list) printf "VMID Status Lock Name\\n120 running  ai\\n";; config) echo "onboot: 1";; esac',
        "systemctl": "printf 'smartd.service loaded failed failed SMART\\n'",
        "zpool": "printf 'tank\\tONLINE\\nbackup\\tDEGRADED\\n'",
        "nvidia-smi": "printf 'GPU 0: RTX 4070 (UUID: a)\\nGPU 1: RTX 3060 Ti (UUID: b)\\n'",
    }

    result, snap, _, _ = _apply(tmp_path, "snapshot", stubs)

    assert result.returncode == 0
    assert snap == {"containers": ["jellyfin", "sonarr"], "guests": ["vm 100", "ct 120"],
                    "failed_units": ["smartd.service"], "mounts": ["/", "/srv/media", "/srv/pool"],
                    "degraded": ["md0"], "pools": ["backup DEGRADED"], "gpus": 2}

    _, bare, _, _ = _apply(tmp_path, "snapshot", {name: None for name in stubs} | {"systemctl": "exit 0"})
    assert bare["containers"] == [] and bare["guests"] == [] and bare["gpus"] is None

    for bus in ("0000:01:00.0", "0000:02:00.0", "0000:03:00.0"):     # the module's view wins over nvidia-smi
        (root / "proc" / "driver" / "nvidia" / "gpus" / bus).mkdir(parents=True)
    _, module, _, _ = _apply(tmp_path, "snapshot", {**stubs, "nvidia-smi": "echo 'Failed: version mismatch'; exit 18"})
    assert module["gpus"] == 3


def test_busy_ignores_the_unattended_upgrades_shutdown_helper(tmp_path):

    helper = "/usr/bin/python3 /usr/share/unattended-upgrades/unattended-upgrade-shutdown --wait-for-signal"
    run = "/usr/bin/python3 /usr/bin/unattended-upgrade"
    pgrep = 'if [ "$1" = -f ]; then printf "%s\\n" "$PROCS" | grep -Eq -- "$2"; exit $?; fi; exit 1'

    for procs, expected in ((helper, []), (f"{helper}\n{run}", ["installing (unattended-upgrades)"])):
        _, busy, _, _ = _apply(tmp_path, "busy", {"pgrep": f"PROCS='{procs}'\n{pgrep}", "grep": f'exec {shutil.which("grep")} "$@"'})
        assert busy == {"busy": expected}


def test_busy_counts_a_running_lanxang_install(tmp_path):

    _, _, root, _ = _apply(tmp_path, "busy")
    jobs = root / "var/lib/lanxang-apply"
    jobs.mkdir(parents=True)
    (jobs / "old.log").write_text("")
    (jobs / "old.exit").write_text("0\n")
    (jobs / "now.log").write_text("")

    _, busy, _, _ = _apply(tmp_path, "busy", {"systemctl": "exit 0"})

    assert busy == {"busy": ["Lanxang install now"]}


def test_revoke_retries_while_the_user_is_still_in_use(tmp_path):

    stubs = {"pkill": "exit 0", "sleep": "exit 0",
             "userdel": 'echo x >> "$CALLS/tries"; [ "$(wc -l < "$CALLS/tries")" -ge 3 ]'}
    _apply(tmp_path, "busy")

    _, answer, _, calls = _apply(tmp_path, "revoke", stubs)

    assert answer == {"state": "revoked"} and (calls / "tries").read_text().count("x") == 3


def test_restart_in_one_minute(tmp_path):

    _, answer, _, calls = _apply(tmp_path, "restart", {"shutdown": 'echo "$*" > "$CALLS/shutdown"'})

    assert answer == {"state": "restarting"}
    assert (calls / "shutdown").read_text().startswith("-r +1 ")


def test_revoke_removes_rule_user_and_itself(tmp_path):

    stubs = {"pkill": 'echo "pkill $*" >> "$CALLS/removed"', "userdel": 'echo "userdel $*" >> "$CALLS/removed"'}
    _, _, root, _ = _apply(tmp_path, "busy")
    (root / "etc/sudoers.d").mkdir(parents=True)
    (root / "etc/sudoers.d/lanxang-apply").write_text("rule\n")

    (root / "var/lib/lanxang-apply").mkdir(parents=True)
    (root / "var/lib/lanxang-apply/j.log").write_text("")
    _, answer, _, calls = _apply(tmp_path, "revoke", stubs)

    assert answer == {"state": "revoked"} and not (root / "var/lib/lanxang-apply").exists()
    assert not (root / "etc/sudoers.d/lanxang-apply").exists() and not (tmp_path / "lanxang-apply").exists()
    assert (calls / "removed").read_text().split("\n")[:2] == ["pkill -u lanxang-apply", "userdel -r lanxang-apply"]
