"""tools/lanxang-updates-setup.sh: the argument and key checks (everything before it needs root). The setup itself
is checked against real machines and containers before a release (docs/configuration.md, "Installing updates")."""

import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "tools" / "lanxang-updates-setup.sh"
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIA47COarI+EwKZPtkINnJuNvVFXfkS+lA90tt5grfELD lanxang-updates"

pytestmark = pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX sh")


def _setup(*args):

    return subprocess.run(["sh", str(SCRIPT), *args], capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin", "LANXANG_TEST_CHECK_ONLY": "1"})


@pytest.mark.parametrize("args", [
    ["--read-key", KEY], ["--read-key", KEY, "--apply-key", KEY.replace("updates", "apply")], ["--remove-apply"],
    ["--read-key", "ssh-ed25519 AAAA"], ["--read-key", KEY, "--from", "/tmp/x"], ["--drives"], ["--remove-drives"],
    ["--read-key", KEY, "--drives"]])
def test_accepts_keys_and_options(args):

    result = _setup(*args)

    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("args, message", [
    ([], "give --read-key"),
    (["--read-key"], "needs a key"),
    (["--read-key", "ssh-rsa AAAA x"], "isn't one ssh-ed25519"),
    (["--read-key", 'ssh-ed25519 AAAA x",command="/bin/sh'], "isn't one ssh-ed25519"),
    (["--read-key", "ssh-ed25519 AAAA\nssh-ed25519 BBBB"], "isn't one ssh-ed25519"),
    (["--read-key", 'command="/bin/sh" ssh-ed25519 AAAA'], "isn't one ssh-ed25519"),
    (["--read-key", KEY, "--apply-key", "nope"], "--apply-key isn't"),
    (["--apply-key", KEY], "needs --read-key"),
    (["--read-key", KEY, "--yes"], "unknown option"),
    (["--drives", "--remove-drives"], "don't go together"),
])
def test_refuses_bad_arguments(args, message):

    result = _setup(*args)

    assert result.returncode == 2 and message in result.stderr
