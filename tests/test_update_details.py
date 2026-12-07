"""Servers > Updates: what each waiting update is (versions, security, advisory, restart) and the owner's note."""

from datetime import datetime

from lanxang.config.models import ApplyConfig, ApplyHost, LanxangConfig, UpdateHost, UpdatesConfig
from lanxang.updates import jobs
from lanxang.updates.collect import parse_details
from lanxang.web.updates_page import _plan_html, _waiting_html, save_note

NOW = datetime(2026, 12, 8, 14, 0)
DETAILS = [
    {"name": "bash", "from": "5.2.21-1", "to": "5.2.21-2", "security": False, "advisory": None, "severity": None,
     "summary": "GNU Bourne Again SHell"},
    {"name": "curl", "from": "8.18.0-14.fc44", "to": "8.18.0-16.fc44", "security": True,
     "advisory": "FEDORA-2026-a275b9fb03", "severity": "Moderate", "summary": "A utility for getting files"},
    {"name": "krb5-libs", "from": "1.22.2-4", "to": "1.22.3-1", "security": True, "advisory": "FEDORA-2026-24d28067b1",
     "severity": "Important", "summary": "Kerberos 5 libraries"},
    {"name": "linux-image-6.8.0-51-generic", "from": None, "to": "6.8.0-51.52", "security": False, "advisory": None,
     "severity": None, "summary": "Signed kernel image <generic>"},
]


def _plan(**fields):

    return {"host": "media", "packages": [d["name"] for d in DETAILS], "pending": 4, "security": 2, "role": "server",
            "restart": True, "restart_why": ["a new kernel"], "notes": [], "in_window": False, "note": "", **fields}


def test_parse_details_keeps_only_clean_fields():

    raw = [DETAILS[1], {"name": ""}, "junk", {"name": "x", "security": "yes", "severity": "Apocalyptic", "to": 3}]

    out = parse_details(raw)

    assert out[0] == DETAILS[1]
    assert out[1] == {"name": "x", "from": None, "to": "3", "security": False, "advisory": None, "severity": None,
                      "summary": None}
    assert len(out) == 2 and parse_details("nope") == [] and len(parse_details([DETAILS[0]] * 400)) == 300


def test_waiting_list_security_first_with_versions_and_restart():

    html = _waiting_html({"details": DETAILS}, _plan())

    assert "What's waiting (4 · 2 security)" in html
    order = [html.index(name) for name in ("krb5-libs", "curl", "linux-image", "bash")]
    assert order == sorted(order)                       # most severe first, then what brings a restart
    assert "1.22.2-4 → 1.22.3-1" in html and "security · Important" in html and "FEDORA-2026-24d28067b1" in html
    assert "needs a restart" in html and "Signed kernel image &lt;generic&gt;" in html


def test_waiting_list_without_details_shows_the_names():

    html = _waiting_html({}, _plan(pending=6))

    assert "What's waiting (6)" in html and "bash, curl" in html and "and 2 more" in html


def test_plan_names_the_serious_fixes_and_the_note():

    html = _plan_html(_plan(note="Game night Fridays - don't restart"), {"details": DETAILS, "package_manager": "dnf"},
                      "plan-0")

    assert "2 security fixes among them - krb5-libs (important)." in html
    assert "Your note: Game night Fridays - don&#x27;t restart" in html


def _settings(note=""):

    settings = LanxangConfig()
    settings.updates = UpdatesConfig(enabled=True, apply=ApplyConfig(enabled=True), hosts=[
        UpdateHost(name="media", host="192.0.2.10", apply=ApplyHost(role="server"), note=note)])
    return settings


def test_card_shows_the_note_and_the_details(isolated_cwd, temp_db):

    from lanxang.updates import UpdateStore, overview
    from lanxang.web.updates_page import render_updates_page

    UpdateStore().save("media", "ssh", {"package_manager": "apt", "pending": 4, "security": 2, "boot_id": "b",
                                        "packages": [d["name"] for d in DETAILS], "details": DETAILS}, "", NOW)
    settings = _settings("Check the pools after updates")

    html = render_updates_page(settings, overview(settings, NOW), [], NOW)

    assert '<p class="unote-text">Check the pools after updates</p>' in html and ">Edit note</button>" in html
    assert 'data-host="media"' in html and "security · Important" in html
    assert jobs.plan(settings, {"host": "media", "payload": {}})["note"] == "Check the pools after updates"


def test_save_note(isolated_cwd):

    from lanxang.config import local

    local.save_settings({"updates": {"hosts": [{"name": "media", "host": "192.0.2.10"}, {"name": "nas", "host": "x"}]}})

    assert save_note("media", "  Game night\nFridays  ") is None
    assert local.read_settings()["updates"]["hosts"][0]["note"] == "Game night Fridays"
    assert save_note("media", "") is None and "note" not in local.read_settings()["updates"]["hosts"][0]
    assert "isn't on the list" in save_note("ghost", "x")
    assert local.read_settings()["updates"]["hosts"][1] == {"name": "nas", "host": "x"}


def test_save_note_when_the_list_is_in_the_config_file(isolated_cwd):

    from pathlib import Path

    Path("lanxang.yaml").write_text("updates:\n  hosts:\n    - {name: media, host: 192.0.2.10}\n")

    assert "lanxang.yaml" in save_note("media", "x")


def test_setup_save_keeps_the_note(isolated_cwd):

    from lanxang.config import local
    from lanxang.web.settings_page import _update_host_changes

    local.save_settings({"updates": {"hosts": [{"name": "media", "host": "192.0.2.10", "note": "keep me"}]}})

    settings, _ = _update_host_changes({"name": "media", "host": "192.0.2.11", "role": "server"}, False)

    assert settings["updates"]["hosts"][0]["note"] == "keep me" and settings["updates"]["hosts"][0]["host"] == "192.0.2.11"


def test_note_route(isolated_cwd, temp_db):

    from lanxang.config import local
    from lanxang.web import api

    local.save_settings({"updates": {"hosts": [{"name": "media", "host": "192.0.2.10"}]}})

    assert api.handle("POST", "/api/updates/note", {"host": "media", "note": "hello"}) == (200, {"ok": True})
    assert local.read_settings()["updates"]["hosts"][0]["note"] == "hello"
    assert api.handle("POST", "/api/updates/note", {"host": "nope", "note": "x"})[0] == 400
