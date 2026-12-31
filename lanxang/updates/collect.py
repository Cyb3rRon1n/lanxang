"""
Reading one machine's update status. Never raises: every source returns (payload, error).

  ssh            runs tools/lanxang-update-status on a Linux machine over SSH, the same way the fleet collectors
                 do (BatchMode, ConnectTimeout, a bounded timeout). The key is pinned to that script with a forced
                 command on the machine, so it can run nothing else; the command sent here is only a fallback.
  homeassistant  Home Assistant's own update entities (Core, OS, Supervisor, add-ons, HACS), from the
                 homeassistant: settings - no new setting.
"""

import json
import os
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from lanxang import __version__
from lanxang.fleet.manager import _ssh_args, get_client
from lanxang.wiring import normalize_mac

SCRIPT = "/usr/local/bin/lanxang-update-status"
KEY_PATH = Path("inventory/updates_ed25519")            # Lanxang's own key, made on first use
KNOWN_HOSTS = Path("inventory/updates_known_hosts")     # a machine's host key is learned on the first check
SCRIPT_URL = f"https://raw.githubusercontent.com/Cyb3rRon1n/lanxang/v{__version__}/tools/lanxang-update-status"
INSTALL = f"curl -fsSL {SCRIPT_URL} | sudo install -m 755 /dev/stdin {SCRIPT}"
MANAGERS = ("apt", "dnf", "unsupported")
AUTO = ("full", "security", "off")
TIMEOUT = 90                                            # the script's own commands stop at 60 s each


class UpdateError(Exception):
    pass


def ssh_env(environ=None, getpwuid=None, wrapper=None, tmp=None):
    """Environment for ssh/ssh-keygen. Both refuse to run as a uid with no user entry ("No user exists for uid
    1000" - compose runs the container as 1000:1000, the image's user is 10001), so when there is none and
    libnss_wrapper is installed, hand them a one-line passwd/group file through it."""

    import glob
    import pwd
    import tempfile

    env = dict(os.environ if environ is None else environ)
    uid, gid = os.getuid(), os.getgid()
    try:
        (getpwuid or pwd.getpwuid)(uid)
        return env
    except KeyError:
        pass
    found = [wrapper] if wrapper else glob.glob("/usr/lib/*/libnss_wrapper.so") + glob.glob("/usr/lib/libnss_wrapper.so")
    if not found or not found[0]:
        return env
    folder = Path(tmp or tempfile.gettempdir())
    home = env.get("HOME") if env.get("HOME") not in (None, "", "/") else str(folder)
    passwd, group = folder / "lanxang-ssh-passwd", folder / "lanxang-ssh-group"
    passwd.write_text(f"lanxang:x:{uid}:{gid}:Lanxang:{home}:/bin/sh\n")
    group.write_text(f"lanxang:x:{gid}:\n")
    env.update(LD_PRELOAD=found[0], NSS_WRAPPER_PASSWD=str(passwd), NSS_WRAPPER_GROUP=str(group), HOME=home)
    return env


def ensure_key(path=KEY_PATH, comment="lanxang-updates"):
    """Lanxang's public key (made now if there is none), or None when ssh-keygen isn't installed."""

    path = Path(path)
    if not path.exists():
        keygen = shutil.which("ssh-keygen")
        if not keygen:
            return None
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run([keygen, "-q", "-t", "ed25519", "-N", "", "-C", comment, "-f", str(path)],
                           capture_output=True, timeout=30, check=True, env=ssh_env())
        except (subprocess.SubprocessError, OSError):
            return None
    try:
        return Path(f"{path}.pub").read_text().strip() or None
    except OSError:
        return None


def public_key(host=None):
    """The public key a host is checked with: its own identity_file's .pub, or Lanxang's own key."""

    if host is not None and host.identity_file:
        try:
            return Path(f"{host.identity_file}.pub").read_text().strip() or None
        except OSError:
            return None

    return ensure_key()


def authorized_keys_line(key):
    """The line to paste into ~/.ssh/authorized_keys: this key may run the status script and nothing else."""

    return f'command="{SCRIPT}",restrict {key or "ssh-ed25519 AAAA... lanxang-updates"}'


def _int(value):

    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _text(value, size=120):

    return str(value)[:size] if isinstance(value, (str, int, float)) and str(value).strip() else None


def _time(value):
    """An ISO time from the script, as UTC ISO text; None when missing or not a time."""

    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc).replace(tzinfo=None)

    return moment.isoformat(timespec="seconds")


def parse_hardware(value):
    """The script's hardware object, cleaned; None when missing or not an object."""

    if not isinstance(value, dict):
        return None
    gpus = value.get("gpus")

    return {
        "gpus": [{"name": _text(g.get("name"), 80), "memory_mb": _int(g.get("memory_mb")),
                  "used_mb": _int(g.get("used_mb"))}
                 for g in [g for g in gpus if isinstance(g, dict) and _text(g.get("name"))][:8]]
                if isinstance(gpus, list) else [],
        "ram_mb": _int(value.get("ram_mb")),
        "arch": _text(value.get("arch"), 80),
    }


def parse_ports(value):
    """The script's wired ports, cleaned: entries without a name and a valid MAC are dropped, at most 32."""

    ports = []
    for item in value if isinstance(value, list) else []:
        if not isinstance(item, dict):
            continue
        name, mac = _text(item.get("name"), 40), normalize_mac(item.get("mac"))
        if not name or not mac:
            continue
        ports.append({"name": name, "mac": mac, "perm_mac": normalize_mac(item.get("perm_mac")),
                      "speed": _int(item.get("speed")), "up": item.get("up") is True,
                      "bus": _text(item.get("bus"), 40), "master": _text(item.get("master"), 40),
                      "master_mac": normalize_mac(item.get("master_mac"))})

    return ports[:32]


SEVERITIES = ("Critical", "Important", "Moderate", "Low")


def parse_details(value):
    """The script's per-package details, cleaned: name, from/to version, security, advisory, severity, summary."""

    if not isinstance(value, list):
        return []
    out = []
    for item in value[:300]:
        if not isinstance(item, dict) or not _text(item.get("name"), 80):
            continue
        out.append({"name": _text(item.get("name"), 80), "from": _text(item.get("from"), 80),
                    "to": _text(item.get("to"), 80), "security": item.get("security") is True,
                    "advisory": _text(item.get("advisory"), 60),
                    "severity": item.get("severity") if item.get("severity") in SEVERITIES else None,
                    "summary": _text(item.get("summary"), 200)})
    return out


def parse(text):
    """The script's JSON, checked field by field: anything missing or odd becomes None, never an exception later.
    Raises UpdateError when it isn't the script's JSON at all."""

    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        raise UpdateError("the answer isn't JSON - is lanxang-update-status installed there, and is the key pinned "
                          "to it?")
    if not isinstance(data, dict) or "package_manager" not in data:
        raise UpdateError("the answer isn't lanxang-update-status output")
    manager = data.get("package_manager")
    packages = data.get("reboot_packages")
    names = data.get("packages")            # what is waiting, by name (scripts before 2.1 don't send it)
    reboot = data.get("reboot_required")

    return {
        "os": _text(data.get("os")),
        "package_manager": manager if manager in MANAGERS else "unsupported",
        "pending": _int(data.get("pending")),
        "packages": [p for p in (_text(p, 80) for p in names[:300]) if p] if isinstance(names, list) else [],
        "details": parse_details(data.get("details")),     # versions, security, what it is (scripts before 2.2: [])
        "security": _int(data.get("security")),
        "last_upgrade": _time(data.get("last_upgrade")) if data.get("last_upgrade") else None,
        "reboot_required": reboot if isinstance(reboot, bool) else None,
        "reboot_packages": [p for p in (_text(p, 80) for p in packages[:50]) if p] if isinstance(packages, list) else [],
        "auto_updates": data.get("auto_updates") if data.get("auto_updates") in AUTO else None,
        "cache_age_hours": _int(data.get("cache_age_hours")),
        "running_kernel": _text(data.get("running_kernel")),
        "boot_id": _text(data.get("boot_id"), 40),          # changes on every restart (scripts before 2.2: None)
        "newest_kernel": _text(data.get("newest_kernel")),
        "hardware": parse_hardware(data.get("hardware")),
        "ports": parse_ports(data.get("ports")),
        "now": data.get("now") is True,                     # it answers "now" (lanxang.monitoring.machine_load)
        "drives": data.get("drives") is True,               # the drives helper is there (lanxang.monitoring.machine_drives)
    }


def _ask(host, words, timeout, run):
    """(what the status script printed, error) for one updates.hosts entry."""

    ssh = get_client()
    if not ssh:
        return None, "ssh isn't installed on this machine"
    if not host.identity_file:
        ensure_key()
        host = host.model_copy(update={"identity_file": str(KEY_PATH)})
    KNOWN_HOSTS.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = run([ssh, "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={KNOWN_HOSTS}",
                      *_ssh_args(host), *words],
                     capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                     env=ssh_env())
    except subprocess.TimeoutExpired:
        return None, f"no answer within {timeout} s"
    except (subprocess.SubprocessError, OSError) as error:
        return None, str(error)[:300]
    if result.returncode != 0 and not result.stdout.strip():
        reason = (result.stderr or "").strip().splitlines()
        return None, (reason[-1] if reason else f"ssh exited {result.returncode}")[:300]
    return result.stdout, None


def check_ssh(host, timeout=TIMEOUT, run=subprocess.run):
    """(payload, error) for one updates.hosts entry."""

    text, error = _ask(host, [SCRIPT], timeout, run)
    if error:
        return None, error
    try:
        return parse(text), None
    except UpdateError as failure:
        return None, str(failure)


def read_word(host, word, timeout=30, run=subprocess.run):
    """What a machine's status script answers to one word: "drives" (what the drives helper last wrote) or "now" (how
    busy it is), as text. Raises UpdateError when it can't be read."""

    text, error = _ask(host, [SCRIPT, word], timeout, run)
    if error:
        raise UpdateError(error)
    return text


def check_homeassistant(config, fetch=None):
    """(payload, error) from Home Assistant's update entities; each available update listed by name."""

    from lanxang.monitoring import homeassistant

    try:
        info = (fetch or homeassistant.fetch)(config)
    except homeassistant.HomeAssistantError as error:
        return None, str(error)
    except Exception as error:                  # never raises: a broken answer is a failed check
        return None, f"{type(error).__name__}: {error}"[:300]
    updates = [{"title": _text(u.get("title")) or "update", "installed": _text(u.get("installed")),
                "latest": _text(u.get("latest")), "entity_id": _text(u.get("entity_id")),
                "can_install": bool(u.get("can_install")), "backup": bool(u.get("backup"))}
               for u in info.get("updates") or []]

    return {"os": f"Home Assistant {info.get('version') or ''}".strip(), "package_manager": "homeassistant",
            "pending": len(updates), "updates": updates}, None
