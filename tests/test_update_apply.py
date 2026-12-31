"""Installing updates, PR 1: the apply settings, calls over the apply key, and the one-time setup (copy-paste
command or once with an admin password)."""

import json
import subprocess
from pathlib import Path

import pytest
from pydantic import ValidationError

from lanxang.config.models import ApplyConfig, ApplyHost, UpdateHost, UpdatesConfig
from lanxang.updates import apply

READ = "ssh-ed25519 AAAAREAD lanxang-updates"
WRITE = "ssh-ed25519 AAAAWRITE lanxang-apply"
HOST = UpdateHost(name="media-server", host="192.0.2.10", apply=ApplyHost(role="server"))


# --- settings


def test_apply_settings_defaults():

    assert UpdateHost(name="a", host="192.0.2.1").apply is None             # no apply block = read-only
    assert UpdatesConfig().apply == ApplyConfig(enabled=False, window="03:00-05:00", install_timeout_minutes=60,
                                                come_back_minutes=15, missed_nights_alert=3)
    assert ApplyHost() == ApplyHost(role="server", window="", idle=[])


@pytest.mark.parametrize("window", ["23:00-02:00", "03:00-05:00", "00:00-23:59"])
def test_windows_overnight_ok(window):

    assert ApplyHost(window=window).window == window and ApplyConfig(window=window).window == window


@pytest.mark.parametrize("window", ["3:00-5:00", "03:00", "25:00-01:00", "03:00-03:00", "03:00 - 05:00", "x"])
def test_bad_windows_refused(window):

    with pytest.raises(ValidationError):
        ApplyHost(window=window)
    with pytest.raises(ValidationError):
        ApplyConfig(window=window)


def test_roles_and_idle_rules_are_checked():

    assert ApplyHost(role="proxmox", idle=["jellyfin_streams", "uptime_green"]).idle == ["jellyfin_streams", "uptime_green"]
    with pytest.raises(ValidationError):
        ApplyHost(role="laptop")
    with pytest.raises(ValidationError):
        ApplyHost(idle=["nobody_home"])


# --- the setup command


def test_setup_command_carries_both_keys_quoted():

    command = apply.setup_command(READ, WRITE)

    assert command.startswith("curl -fsSL https://raw.githubusercontent.com/Cyb3rRon1n/lanxang/v2.10.0/tools/"
                              "lanxang-updates-setup.sh | sudo sh -s -- ")
    assert f"--read-key '{READ}'" in command and f"--apply-key '{WRITE}'" in command
    assert "--apply-key" not in apply.setup_command(READ)


# --- calls over the apply key


class Run:
    """subprocess.run stand-in: records the call, answers with the given output."""

    def __init__(self, stdout="", returncode=0, stderr=""):
        self.stdout, self.returncode, self.stderr, self.calls = stdout, returncode, stderr, []

    def __call__(self, args, **kwargs):
        self.calls.append((args, kwargs))
        return subprocess.CompletedProcess(args, self.returncode, self.stdout, self.stderr)


@pytest.fixture
def keys(tmp_path, monkeypatch):

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(apply, "get_client", lambda: "/usr/bin/ssh")
    monkeypatch.setattr(apply, "ensure_key", lambda path, comment="": f"ssh-ed25519 AAAA {comment}")


def test_call_signs_in_as_lanxang_apply_with_the_apply_key(keys):

    run = Run('{"state": "unknown"}\n')

    assert apply.call(HOST, "job-status", "probe", run=run) == ({"state": "unknown"}, None)
    args = run.calls[0][0]
    assert args[-1] == "job-status probe" and "lanxang-apply@192.0.2.10" in args
    assert args[args.index("-i") + 1] == str(apply.APPLY_KEY_PATH)


@pytest.mark.parametrize("answer, message", [
    ('{"error": "unknown-verb"}', "refused the request"),
    ('{"error": "unsupported"}', "package manager isn't supported"),
    ('{"error": "job-exists"}', "already has a job with that id"),
    ("uid=0(root)", "isn't pinned to lanxang-apply"),
])
def test_call_explains_refusals(keys, answer, message):

    payload, error = apply.call(HOST, "busy", run=Run(answer, returncode=2))

    assert payload is None and message in error


def test_call_reports_ssh_failures(keys):

    assert apply.call(HOST, "busy", run=Run("", 255, "Permission denied (publickey).")) == \
        (None, "Permission denied (publickey).")


def test_pinned_check_needs_a_refusal_and_an_answer(keys, monkeypatch):

    answers = iter(['{"state": "unknown"}', '{"error": "unknown-verb"}'])
    monkeypatch.setattr(apply, "call", lambda host, verb, job_id=None, **_: (
        (json.loads(next(answers)), None) if verb == "job-status" else (None, "refused the request (unknown-verb)")))

    assert apply.check_pinned(HOST) == (True, "install updates: ready (the key can run lanxang-apply and nothing else)")


# --- setup with an admin password, once


@pytest.fixture
def tools(tmp_path):

    folder = tmp_path / "tools"
    folder.mkdir()
    for name in apply.TOOL_NAMES:
        (folder / name).write_text(f"#!/bin/sh\necho {name}\n")
    return folder


def test_password_setup_never_puts_the_password_on_a_command_line(keys, tools):

    run = Run("lanxang setup: read-only access ready on box\nlanxang setup: installing updates allowed on box\n")

    ok, message = apply.install_with_password("192.0.2.10", 22, "admin", "hunter2-secret", READ, WRITE,
                                              run=run, tools=tools)

    assert ok and "installing updates allowed" in message
    args, kwargs = run.calls[0]
    assert all("hunter2-secret" not in arg for arg in args)
    assert kwargs["env"]["LANXANG_ASKPASS"] == "hunter2-secret" and kwargs["env"]["SSH_ASKPASS_REQUIRE"] == "force"
    assert not Path(kwargs["env"]["SSH_ASKPASS"]).exists()                 # the helper is gone afterwards
    assert "admin@192.0.2.10" in args and "BatchMode=no" in args
    stdin = kwargs["input"]
    assert stdin.startswith("hunter2-secret\n")
    assert stdin.count("hunter2-secret") == 1
    for name in apply.TOOL_NAMES:
        assert f"echo {name}" in stdin
    assert f"--read-key '{READ}' --apply-key '{WRITE}'" in stdin and '--from "$d"' in stdin


def test_password_setup_scrubs_the_password_from_errors(keys, tools):

    run = Run("", 5, "sudo: hunter2-secret: incorrect password\n")

    ok, message = apply.install_with_password("192.0.2.10", 22, "admin", "hunter2-secret", READ, WRITE,
                                              run=run, tools=tools)

    assert not ok and "hunter2-secret" not in message and "•••" in message


def test_password_setup_reports_what_the_machine_printed_without_the_password(keys, tools):

    run = Run("Reading package lists...\nlanxang setup: read-only access ready on box\n", 5,
              "sudo: hunter2-secret: incorrect password\n")
    lines = []

    apply.install_with_password("192.0.2.10", 22, "admin", "hunter2-secret", READ, WRITE, run=run, tools=tools,
                                on_line=lines.append)

    assert lines == ["Reading package lists...", "lanxang setup: read-only access ready on box",
                     "sudo: •••: incorrect password"]


def test_password_setup_timeout_and_blank_password(keys, tools):

    def slow(args, **kwargs):
        raise subprocess.TimeoutExpired(args, 1)

    assert apply.install_with_password("192.0.2.10", 22, "admin", "pw", READ, WRITE, run=slow, tools=tools)[0] is False
    assert apply.install_with_password("192.0.2.10", 22, "admin", "", READ, WRITE, tools=tools) == \
        (False, "Enter the admin password.")
    assert apply.install_with_password("192.0.2.10", 22, "", "pw", READ, WRITE, tools=tools) == \
        (False, "Enter the admin user.")


def test_bundle_takes_the_scripts_lanxang_ships():

    tools = apply.tools_folder()

    assert tools is not None and all((tools / name).is_file() for name in apply.TOOL_NAMES)


# --- the Setup tab


@pytest.fixture
def setup_env(isolated_cwd, monkeypatch):

    import os

    from lanxang.config import local

    monkeypatch.setattr(os, "environ", {k: v for k, v in os.environ.items() if not k.startswith(("LANXANG_", "ANTHROPIC_"))})
    monkeypatch.setattr(local, "_APPLIED", set())
    monkeypatch.setattr(apply, "apply_key", lambda: WRITE)
    import lanxang.updates.collect as collect
    monkeypatch.setattr(collect, "ensure_key", lambda path=None, comment="": READ)


def test_setup_page_shows_both_commands_and_the_new_buttons(setup_env):

    from lanxang.web.settings_page import render_settings_page

    page = render_settings_page()

    assert "lanxang-updates-setup.sh | sudo sh -s -- --read-key" in page
    assert "--apply-key &#x27;ssh-ed25519 AAAAWRITE lanxang-apply&#x27;" in page
    assert 'data-act="install"' in page and 'name="admin_password" type="password"' in page
    assert 'data-act="revoke"' not in page                                # nothing to revoke yet


def test_save_with_a_role_adds_an_apply_block_and_keeps_its_window(setup_env):

    from lanxang.config import local
    from lanxang.config.loader import load_config
    from lanxang.web.settings_page import handle_post, render_settings_page

    assert handle_post("/api/settings/updates/save", {"name": "media", "host": "192.0.2.10", "role": "proxmox"})[0] == 200
    config = load_config().updates
    assert config.apply.enabled and config.hosts[0].apply == ApplyHost(role="proxmox")

    hosts = local.read_settings()["updates"]["hosts"]
    hosts[0]["apply"]["window"] = "01:00-02:00"                           # set by hand in settings.yaml
    local.save_settings({"updates": {"hosts": hosts}})
    assert handle_post("/api/settings/updates/save", {"name": "media", "host": "192.0.2.10", "role": "server"})[0] == 200
    assert load_config().updates.hosts[0].apply == ApplyHost(role="server", window="01:00-02:00")
    assert 'data-act="revoke"' in render_settings_page()

    assert handle_post("/api/settings/updates/save", {"name": "media", "host": "192.0.2.10", "role": "no - read only"})[0] == 200
    config = load_config().updates
    assert config.hosts[0].apply is None and not config.apply.enabled
    assert handle_post("/api/settings/updates/save", {"name": "media", "host": "192.0.2.10", "role": "laptop"})[0] == 400


def test_test_checks_the_apply_key_too(setup_env, monkeypatch):

    import lanxang.updates.collect as collect
    from lanxang.web.settings_page import handle_post

    monkeypatch.setattr(collect, "check_ssh", lambda host: ({"package_manager": "apt", "pending": 1}, None))
    monkeypatch.setattr(apply, "check_pinned", lambda host: (False, "install updates: Permission denied (publickey)."))
    body = {"name": "media", "host": "192.0.2.10", "role": "server"}

    status, data = handle_post("/api/settings/updates/test", body)
    assert status == 400 and "media answered" in data["error"] and "Permission denied" in data["error"]

    monkeypatch.setattr(apply, "check_pinned", lambda host: (True, "install updates: ready"))
    status, data = handle_post("/api/settings/updates/test", body)
    assert status == 200 and data["message"].endswith("install updates: ready")
    status, data = handle_post("/api/settings/updates/test", {**body, "role": "no - read only"})
    assert status == 200 and "install updates" not in data["message"]


def test_set_up_with_password_saves_only_when_it_worked(setup_env, monkeypatch):

    from lanxang.config.loader import load_config
    from lanxang.web.settings_page import handle_post

    seen = []
    monkeypatch.setattr(apply, "install_with_password", lambda *args, **kwargs: (seen.append(args), (False, "sudo refused the password"))[1])
    body = {"name": "media", "host": "192.0.2.10", "port": "", "role": "server", "admin_user": "admin",
            "admin_password": "hunter2-secret"}

    status, data = handle_post("/api/settings/updates/install", body)
    assert status == 400 and data["error"] == "sudo refused the password" and load_config().updates.hosts == []
    assert seen[0] == ("192.0.2.10", 22, "admin", "hunter2-secret", READ, WRITE)

    monkeypatch.setattr(apply, "install_with_password", lambda *args, **kwargs: (seen.append(args), (True, "lanxang setup: ready"))[1])
    status, data = handle_post("/api/settings/updates/install", {**body, "role": "no - read only"})
    assert status == 200 and "lanxang setup: ready" in data["message"] and "Saved" in data["message"]
    assert seen[-1][5] is None                                            # read only: no apply key sent
    assert [h.name for h in load_config().updates.hosts] == ["media"]
    from lanxang.config import local
    assert "hunter2" not in json.dumps(local.read_settings())


def test_revoke(setup_env, monkeypatch):

    from lanxang.config.loader import load_config
    from lanxang.web.settings_page import handle_post

    assert handle_post("/api/settings/updates/revoke", {"name": "media"})[0] == 400                 # no such machine
    handle_post("/api/settings/updates/save", {"name": "media", "host": "192.0.2.10", "role": "server"})

    monkeypatch.setattr(apply, "call", lambda host, verb, job_id=None, **_: (None, "no answer within 60 s"))
    status, data = handle_post("/api/settings/updates/revoke", {"name": "media"})
    assert status == 400 and "--remove-apply" in data["error"] and load_config().updates.hosts[0].apply

    monkeypatch.setattr(apply, "call", lambda host, verb, job_id=None, **_: ({"state": "revoked"}, None))
    status, data = handle_post("/api/settings/updates/revoke", {"name": "media"})
    assert status == 200 and load_config().updates.hosts[0].apply is None


def test_new_actions_belong_to_the_updates_card_only(setup_env):

    from lanxang.web.settings_page import handle_post

    assert handle_post("/api/settings/ups/install", {})[0] == 404
    assert handle_post("/api/settings/ups/revoke", {})[0] == 404


def test_the_setup_script_downloads_its_own_release():
    """Both the pasted command and what that script fetches come from this version's tag, never from main."""

    from pathlib import Path

    from lanxang import __version__

    script = (Path(__file__).parents[1] / "tools" / "lanxang-updates-setup.sh").read_text()
    assert f"\nREF=v{__version__} " in script and "/main/tools" not in script


@pytest.mark.parametrize("field, value", [("host", "-oProxyCommand=x"), ("user", "-oProxyCommand=x"), ("host", "a b")])
def test_ssh_never_gets_an_address_it_would_read_as_an_option(field, value):

    with pytest.raises(ValueError):
        UpdateHost(**{"name": "m", "host": "192.0.2.10", field: value})
    address, user = (value, "admin") if field == "host" else ("192.0.2.10", value)
    ok, message = apply.install_with_password(address, 22, user, "pw", "k", None, run=None)
    assert not ok and "looks wrong" in message
