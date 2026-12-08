"""Servers > Updates > Add a machine: the form's checks, the steps and their log, nothing saved on a failure, the
password never shown."""

import pytest

from lanxang.web.add_machine import READ_ONLY, AddMachine

SECRET = "hunter2-secret"
STATUS = {"os": "Ubuntu 26.04 LTS", "package_manager": "apt", "pending": 3, "security": 1}


class Now:
    """Runs the thread's target straight away, so a test sees the finished log."""

    def __init__(self, target, args, daemon):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


def _adder(**overrides):

    calls = {"install": [], "save": [], "status": []}

    def install(host, port, admin_user, password, write, on_line):
        calls["install"].append((host, port, admin_user, password, write))
        on_line("Reading package lists...")
        on_line(f"sudo: {password}: something echoed it")
        return True, "lanxang setup: read-only access ready on box"

    parts = {"thread_factory": Now, "connect": lambda host, port: (True, None), "install": install,
             "check": lambda host: (STATUS, None), "pinned": lambda host: (True, "install updates: ready"),
             "save": lambda form: calls["save"].append(form),
             "status_save": lambda name, payload, now: calls["status"].append(name), "locked": lambda: False}
    parts.update(overrides)
    return AddMachine(**parts), calls


FORM = {"name": "media", "host": "192.0.2.10", "role": "server", "method": "password", "admin_user": "admin",
        "admin_password": SECRET}


def test_adds_a_machine_step_by_step():

    adder, calls = _adder()

    assert adder.start(FORM) == (True, None)

    state = adder.state()
    assert state["ok"] is True and not state["running"] and state["finished_at"]
    kinds = [line["kind"] for line in state["lines"]]
    assert kinds == ["step", "ok", "step", "out", "out", "ok", "step", "ok", "step", "ok", "step", "ok"]
    text = "\n".join(line["text"] for line in state["lines"])
    assert "Ubuntu 26.04 LTS answered: 3 updates waiting, 1 security." in text
    assert "media is added and can install updates (server)." in text
    assert SECRET not in text and "sudo: •••: something echoed it" in text
    assert calls["install"] == [("192.0.2.10", 22, "admin", SECRET, True)]
    assert calls["save"] == [{"name": "media", "host": "192.0.2.10", "port": "22", "role": "server",
                              "method": "password", "admin_user": "admin", "user": "lanxang-updates"}]
    assert calls["status"] == ["media"]                                    # its card shows straight away


def test_show_only_with_the_pasted_command():

    adder, calls = _adder()

    adder.start({"name": "nas", "host": "192.0.2.11", "role": READ_ONLY, "method": "command", "port": "2222"})

    state = adder.state()
    assert state["ok"] and calls["install"] == []                         # nothing signs in: the owner ran setup
    assert "Using the setup command you ran" in state["lines"][2]["text"]
    assert not any("install key" in line["text"] for line in state["lines"])
    assert state["lines"][-1]["text"] == "nas is added (shows updates only). Its card is on this page."


@pytest.mark.parametrize("overrides, words", [
    ({"connect": lambda host, port: (False, "Connection refused")}, "Nothing answered on 192.0.2.10:22"),
    ({"install": lambda *args: (False, "sudo refused the password")}, "The setup didn't finish: sudo refused"),
    ({"check": lambda host: (None, "Permission denied (publickey)")}, "Couldn't read it: Permission denied"),
    ({"pinned": lambda host: (False, "install updates: refused the request")}, "Nothing was saved"),
    ({"check": lambda host: 1 / 0}, "Something went wrong: ZeroDivisionError"),
])
def test_a_failed_step_stops_and_saves_nothing(overrides, words):

    adder, calls = _adder(**overrides)

    adder.start(FORM)

    state = adder.state()
    assert state["ok"] is False and not state["running"] and words in state["lines"][-1]["text"]
    assert calls["save"] == [] and calls["status"] == []


def test_the_pasted_command_failing_says_what_to_do():

    adder, _ = _adder(check=lambda host: (None, "Permission denied (publickey)"))

    adder.start({**FORM, "method": "command"})

    assert "Run it again, then press Add machine." in adder.state()["lines"][-1]["text"]


@pytest.mark.parametrize("change, words", [
    ({"name": ""}, "name"),
    ({"host": ""}, "address"),
    ({"host": "-oProxyCommand=x"}, "address looks wrong"),
    ({"host": "192.0.2.10 extra"}, "address looks wrong"),
    ({"port": "ssh"}, "port"),
    ({"role": "root"}, "Pick what Lanxang may do"),
    ({"method": "telnet"}, "Pick how Lanxang gets in"),
    ({"admin_password": ""}, "admin user and its password"),
])
def test_form_checks(change, words):

    adder, calls = _adder()

    ok, error = adder.start({**FORM, **change})

    assert not ok and words in error and adder.state()["lines"] == [] and calls["install"] == []


def test_machines_from_the_config_file_and_one_at_a_time():

    adder, _ = _adder(locked=lambda: True)
    ok, error = adder.start(FORM)
    assert not ok and "lanxang.yaml" in error

    class Later(Now):
        def start(self):
            pass                                                           # still running

    adder, _ = _adder(thread_factory=Later)
    assert adder.start(FORM) == (True, None)
    assert adder.start({**FORM, "name": "other"}) == (False, "Already adding media - wait for it to finish.")
    assert SECRET not in str(adder.state())


# --- on the page


def test_page_has_the_form_and_both_commands(isolated_cwd, temp_db):

    from lanxang.config.models import LanxangConfig
    from lanxang.web.updates_page import render_updates_page

    html = render_updates_page(LanxangConfig(), [], [])

    assert 'data-show="u-add"' in html and ">Add a machine</button>" in html and 'id="u-add-form"' in html
    assert html.count('name="role"') == 5 and 'value="server" checked' in html
    assert 'name="admin_password" type="password"' in html and "never stored" in html
    assert 'data-for="read"' in html and 'data-for="install"' in html and "--apply-key" in html
    assert "lanxang.yaml" not in html                                       # nothing locked here
    assert 'role="log"' in html


def test_routes_start_and_read_the_log(isolated_cwd, temp_db, monkeypatch):

    from lanxang.web import add_machine, api

    adder, calls = _adder()
    monkeypatch.setattr(add_machine, "ADD", adder)

    status, data = api.handle("POST", "/api/updates/add", FORM)
    assert status == 200 and data == {"ok": True}
    status, state = api.handle("GET", "/api/updates/add")
    assert status == 200 and state["ok"] is True and SECRET not in str(state)

    status, data = api.handle("POST", "/api/updates/add", {**FORM, "name": ""})
    assert status == 400 and "name" in data["error"]


def test_picker_lists_known_machines_and_network_finds():

    from lanxang.config.models import ApplyHost, LanxangConfig, UpdateHost
    from lanxang.web.updates_page import _known_machines

    settings = LanxangConfig()
    settings.homeassistant.url = "http://192.0.2.60:8123"
    settings.updates.hosts = [UpdateHost(name="media", host="192.0.2.10", apply=ApplyHost(role="proxmox")),
                              UpdateHost(name="nas", host="192.0.2.11", port=2222)]
    devices = [
        {"id": 1, "name": "media", "ip": "192.0.2.10", "kind": "server"},          # already listed
        {"id": 2, "name": "builder", "ip": "192.0.2.20", "kind": "other"},         # SSH open
        {"id": 3, "name": "switch", "ip": "192.0.2.2", "kind": "network"},         # SSH open, but a switch
        {"id": 4, "name": "app-vm", "ip": "192.0.2.30", "kind": "vm"},             # a VM, ports unknown
        {"id": 5, "name": "phone", "ip": "192.0.2.40", "kind": "phone"},
        {"id": 6, "name": "old", "ip": "192.0.2.50", "kind": "server", "state": "ignored"},
        {"id": 7, "name": "nowhere", "ip": None, "kind": "server"},
        {"id": 8, "name": "media BMC", "ip": "192.0.2.12", "kind": "other"},        # its management board
        {"id": 9, "name": "homeassistant", "ip": "192.0.2.60", "kind": "vm"},      # has its own card
        {"id": 10, "name": "desk", "ip": "192.0.2.70", "kind": "workstation"},
    ]
    ports = {"2": {"open": [22, 80]}, "3": {"open": [22]}, "5": {"open": [443]}, "8": {"open": [22]},
             "10": {"open": [22]}}

    listed, found = _known_machines(settings, devices, ports)

    assert listed == [{"name": "media", "host": "192.0.2.10", "port": 22, "role": "proxmox", "suggest": "proxmox"},
                      {"name": "nas", "host": "192.0.2.11", "port": 2222, "role": READ_ONLY, "suggest": "server"}]
    assert [(m["name"], m["role"]) for m in found] == [("app-vm", "server"), ("builder", "server"),
                                                       ("desk", "workstation")]

    settings.homeassistant.url = "http://homeassistant.lan"            # reached by name, not address
    devices[8]["ip"] = "192.0.2.61"
    assert "homeassistant" not in [m["name"] for m in _known_machines(settings, devices, ports)[1]]


def test_picker_on_the_page(isolated_cwd, temp_db, monkeypatch):

    from lanxang.config.models import LanxangConfig, UpdateHost
    from lanxang.web import updates_page

    settings = LanxangConfig()
    settings.updates.hosts = [UpdateHost(name="media", host="192.0.2.10")]
    monkeypatch.setattr(updates_page, "_known_machines", lambda s: (
        [{"name": "media", "host": "192.0.2.10", "port": 22, "role": READ_ONLY}],
        [{"name": "builder", "host": "192.0.2.20", "port": 22, "role": "server"}]))

    html = updates_page.render_updates_page(settings, [], [])

    assert 'id="u-add-pick"' in html and "A new machine - type its details" in html
    assert 'data-name="media" data-host="192.0.2.10" data-port="22"' in html and "Found on your network" in html
    assert "root, or a user who can sudo" in html


def test_suggested_role_for_a_machine_that_cant_install_yet():

    from lanxang.config.models import LanxangConfig, UpdateHost
    from lanxang.web.updates_page import _known_machines

    settings = LanxangConfig()
    settings.proxmox.host = "192.0.2.10"
    settings.updates.hosts = [UpdateHost(name="pve", host="192.0.2.10"), UpdateHost(name="desk", host="192.0.2.20"),
                              UpdateHost(name="nas", host="192.0.2.30")]
    devices = [{"id": 1, "name": "desk", "ip": "192.0.2.20", "kind": "workstation"}]

    listed, _ = _known_machines(settings, devices, {})

    assert [(m["name"], m["role"], m["suggest"]) for m in listed] == [
        ("pve", READ_ONLY, "proxmox"), ("desk", READ_ONLY, "workstation"), ("nas", READ_ONLY, "server")]


def test_card_set_up_button_opens_the_form_for_that_machine(isolated_cwd, temp_db):

    from datetime import datetime

    from lanxang.config.models import ApplyHost, LanxangConfig, UpdateHost
    from lanxang.updates import UpdateStore, overview
    from lanxang.web.updates_page import render_updates_page

    now = datetime(2026, 12, 8, 14, 0)
    settings = LanxangConfig()
    settings.updates.enabled = True
    settings.updates.apply.enabled = True
    settings.updates.hosts = [UpdateHost(name="nas", host="192.0.2.30"), UpdateHost(name="old", host="192.0.2.31", apply=ApplyHost(role="server"))]
    UpdateStore().save("nas", "ssh", {"package_manager": "apt", "pending": 2, "security": 1, "boot_id": "b",
                                      "packages": ["bash", "curl"]}, "", now)
    UpdateStore().save("old", "ssh", {"package_manager": "apt", "pending": 2, "security": 1,
                                      "packages": [], "reboot_required": True}, "", now)

    html = render_updates_page(settings, overview(settings, now), [], now)

    assert 'data-setup="nas">Set up installs</button>' in html
    assert 'data-setup="old">Set it up again</button>' in html
    assert 'data-name="nas" data-host="192.0.2.30" data-port="22" data-role="no - read only" data-suggest="server"' in html
    assert "function setUp(name)" in html and 'href="/settings#updates">Set up installs' not in html
