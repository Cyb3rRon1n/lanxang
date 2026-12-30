"""
Installing updates (step 2), the part that reaches the machines: Lanxang's second key, which each machine pins to
tools/lanxang-apply for the user lanxang-apply, and the one-time setup that puts it there - a command to paste, or
once from the Setup tab with an admin password. call() never raises: every answer is (payload, error).

The password path: ssh gets the password through SSH_ASKPASS (a helper that prints one environment variable of
that one ssh process) and sudo gets it as the first line on stdin, read into a shell variable. It is never on a
command line, in a file, in a log or in what this returns.
"""

import json
import os
import secrets
import shlex
import stat
import subprocess
import tempfile
from pathlib import Path

from lanxang import __version__
from lanxang.fleet.manager import _ssh_args, get_client
from lanxang.config.models import ssh_word
from lanxang.updates.collect import KNOWN_HOSTS, ensure_key, ssh_env

APPLY_USER = "lanxang-apply"
APPLY_KEY_PATH = Path("inventory/updates_apply_ed25519")
# this release's script, never main's: it runs as root (its own REF is the same tag)
SETUP_URL = f"https://raw.githubusercontent.com/Cyb3rRon1n/lanxang/v{__version__}/tools/lanxang-updates-setup.sh"
TOOL_NAMES = ("lanxang-update-status", "lanxang-apply", "lanxang-drives", "lanxang-updates-setup.sh")
TOOLS_DIRS = (Path(__file__).resolve().parents[2] / "tools", Path("/app/tools"))   # a source checkout, the image
TIMEOUT = 60
SETUP_TIMEOUT = 300                     # installing sudo on a bare machine can take a while
REFUSALS = {"unknown-verb": "refused the request", "unexpected-argument": "refused the request",
            "bad-job-id": "refused the job id", "not-root": "couldn't become root (check its sudo rule)",
            "unsupported": "this machine's package manager isn't supported (apt, Proxmox and dnf are)",
            "job-exists": "already has a job with that id"}
# Run by the admin's login shell. Reads the password line, then runs the setup program (the rest of stdin) as root:
# directly when signed in as root; through sudo without a password when sudo allows that; otherwise the password is
# checked once (sudo -v reads exactly one line), then given to sudo -k -S - -k makes it read the password every time,
# so the password line can never end up run as a command. printf is a shell builtin: no process shows the password.
REMOTE = ("sh -c 'IFS= read -r pw; if [ \"$(id -u)\" = 0 ]; then exec sh -s; fi; "
          "if sudo -n true 2>/dev/null; then exec sudo -n sh -s; fi; "
          "printf \"%s\\n\" \"$pw\" | sudo -S -p \"\" -v 2>/dev/null || { echo \"sudo refused the password\" >&2; exit 5; }; "
          "{ printf \"%s\\n\" \"$pw\"; cat; } | sudo -k -S -p \"\" sh -s'")


def apply_key():
    """Lanxang's apply public key (made now if there is none), or None when ssh-keygen isn't installed."""

    return ensure_key(APPLY_KEY_PATH, comment=APPLY_USER)


def setup_command(read_key, write_key=None):
    """The one command to paste on a machine, as a user who can sudo."""

    keys = f"--read-key {shlex.quote(read_key)}" + (f" --apply-key {shlex.quote(write_key)}" if write_key else "")
    return f"curl -fsSL {SETUP_URL} | sudo sh -s -- {keys}"


def call(host, verb, job_id=None, timeout=TIMEOUT, run=subprocess.run):
    """(payload, error) for one lanxang-apply request on this updates.hosts machine."""

    ssh = get_client()
    if not ssh:
        return None, "ssh isn't installed on this machine"
    if not apply_key():
        return None, "ssh-keygen isn't installed on this machine"
    target = host.model_copy(update={"user": APPLY_USER, "identity_file": str(APPLY_KEY_PATH)})
    request = verb if job_id is None else f"{verb} {job_id}"
    KNOWN_HOSTS.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = run([ssh, "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={KNOWN_HOSTS}",
                      *_ssh_args(target), request],
                     capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout, env=ssh_env())
    except subprocess.TimeoutExpired:
        return None, f"no answer within {timeout} s"
    except (subprocess.SubprocessError, OSError) as error:
        return None, str(error)[:300]
    try:
        data = json.loads(result.stdout)
    except ValueError:
        data = None
    if not isinstance(data, dict):
        if result.returncode == 255 or not result.stdout.strip():
            reason = (result.stderr or "").strip().splitlines()
            return None, (reason[-1] if reason else f"ssh exited {result.returncode}")[:300]
        return None, "the apply key isn't pinned to lanxang-apply (it answered something else) - check authorized_keys"
    if "error" in data:
        code = str(data["error"])[:40]
        return None, f"{REFUSALS.get(code, 'failed')} ({code})"
    return data, None


def check_pinned(host):
    """(ok, message): the apply key answers lanxang-apply, and lanxang-apply refuses anything else."""

    status, error = call(host, "job-status", "probe")
    if error:
        return False, f"install updates: {error}"
    if status.get("state") != "unknown":
        return False, f"install updates: unexpected answer {json.dumps(status)[:200]}"
    _, refused = call(host, "id")
    if not refused or "refused" not in refused:
        return False, "install updates: the apply key ran something other than lanxang-apply - check authorized_keys"
    return True, "install updates: ready (the key can run lanxang-apply and nothing else)"


def tools_folder():
    """Where the scripts Lanxang ships are: a source checkout's tools/, or /app/tools in the image."""

    return next((folder for folder in TOOLS_DIRS if all((folder / name).is_file() for name in TOOL_NAMES)), None)


def setup_bundle(read_key, write_key, tools, drives=False):
    """A shell program that writes the scripts to a private temp folder and runs the setup from there."""

    parts = ["set -e", "d=$(mktemp -d)", "trap 'rm -rf \"$d\"' EXIT"]
    for name in TOOL_NAMES:
        marker = f"LANXANG_EOF_{secrets.token_hex(6)}"
        parts.append(f"cat > \"$d/{name}\" <<'{marker}'\n{(tools / name).read_text().rstrip()}\n{marker}")
    keys = f"--read-key {shlex.quote(read_key)}" + (f" --apply-key {shlex.quote(write_key)}" if write_key else "")
    parts.append(f'sh "$d/lanxang-updates-setup.sh" --from "$d" {keys}' + (" --drives" if drives else ""))
    return "\n".join(parts) + "\n"


def install_with_password(address, port, admin_user, password, read_key, write_key, run=subprocess.run, tools=None,
                          on_line=None, drives=False):
    """(ok, message): run the setup on a machine once, signing in as an admin with a password (or a key the admin
    user already accepts). The password is used for this one connection and kept nowhere. on_line, when given, gets
    what the machine printed, line by line, with the password scrubbed out."""

    if not str(admin_user or "").strip():
        return False, "Enter the admin user."
    if not ssh_word(admin_user.strip()) or not ssh_word(address):
        return False, "The admin user or the address looks wrong - ssh would read it as something else."
    if not password:
        return False, "Enter the admin password."
    tools = tools or tools_folder()
    if tools is None:
        return False, "Lanxang's setup scripts aren't installed with it - use the command to paste instead."
    ssh = get_client()
    if not ssh:
        return False, "ssh isn't installed on this machine"

    def scrub(text):
        return str(text).replace(password, "•••")[:600]

    folder = Path(tempfile.mkdtemp(prefix="lanxang-askpass-"))
    helper = folder / "askpass"
    helper.write_text('#!/bin/sh\nprintf "%s\\n" "$LANXANG_ASKPASS"\n')
    helper.chmod(stat.S_IRWXU)
    env = {**ssh_env(), "SSH_ASKPASS": str(helper), "SSH_ASKPASS_REQUIRE": "force", "LANXANG_ASKPASS": password,
           "DISPLAY": os.environ.get("DISPLAY", ":0")}
    KNOWN_HOSTS.parent.mkdir(parents=True, exist_ok=True)
    try:
        result = run([ssh, "-o", "BatchMode=no", "-o", "NumberOfPasswordPrompts=1", "-o", "ConnectTimeout=10",
                      "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={KNOWN_HOSTS}",
                      "-p", str(int(port)), f"{admin_user.strip()}@{address}", REMOTE],
                     input=f"{password}\n{setup_bundle(read_key, write_key, tools, drives)}", capture_output=True, text=True,
                     encoding="utf-8", errors="replace", timeout=SETUP_TIMEOUT, env=env)
    except subprocess.TimeoutExpired:
        return False, f"no answer within {SETUP_TIMEOUT} s"
    except (subprocess.SubprocessError, OSError) as error:
        return False, scrub(error)
    finally:
        helper.unlink(missing_ok=True)
        folder.rmdir()
    if on_line:
        for line in ((result.stdout or "") + "\n" + (result.stderr or "")).splitlines()[-200:]:
            if line.strip() and not line.startswith("Warning: Permanently added"):     # ssh's first-visit note
                on_line(scrub(line)[:300])
    said = [line for line in (result.stdout or "").splitlines() if line.startswith("lanxang setup:")]
    if result.returncode != 0:
        reason = ((result.stderr or "").strip().splitlines() or [f"ssh exited {result.returncode}"])[-1]
        return False, scrub(reason)
    return True, scrub(" ".join(said) or "Set up.")
