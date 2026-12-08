"""Servers > Updates cards: links to the machine's own pages, and its restart window and idle rules."""

from datetime import datetime

from lanxang.config.models import ApplyConfig, ApplyHost, LanxangConfig, UpdateHost, UpdatesConfig
from lanxang.web.updates_page import _machine_links, _window_html, save_window

NOW = datetime(2026, 12, 8, 14, 0)
DEVICES = [{"id": 3, "ip": "192.0.2.10", "name": "pve"}, {"id": 4, "ip": "192.0.2.20", "name": "desk"},
           {"id": 5, "ip": "192.0.2.60", "name": "homeassistant"}]
PORTS = {"4": {"open": [22, 9090]}}


def _settings():

    settings = LanxangConfig()
    settings.updates = UpdatesConfig(enabled=True, apply=ApplyConfig(enabled=True), hosts=[
        UpdateHost(name="pve", host="192.0.2.10", apply=ApplyHost(role="proxmox", idle=["uptime_green"])),
        UpdateHost(name="desk", host="192.0.2.20", apply=ApplyHost(role="workstation")),
        UpdateHost(name="nas", host="192.0.2.30", apply=ApplyHost(role="server", window="01:00-02:00")),
        UpdateHost(name="ro", host="192.0.2.40")])
    settings.homeassistant.url = "http://192.0.2.60:8123/"
    return settings


def _links(name, source="ssh"):

    settings = _settings()
    host = next((h for h in settings.updates.hosts if h.name == name), None)
    return _machine_links(settings, {"host": name, "source": source}, host, DEVICES, PORTS)


def test_links_to_the_machines_own_pages():

    assert _links("pve") == [("Proxmox", "https://192.0.2.10:8006/"), ("Device page", "/devices/3")]
    assert _links("desk") == [("Cockpit updates", "https://192.0.2.20:9090/updates"), ("Device page", "/devices/4")]
    assert _links("nas") == []                                            # not in the inventory, nothing known
    assert _links("Home Assistant", "homeassistant") == [
        ("Home Assistant's updates", "http://192.0.2.60:8123/config/updates"), ("Device page", "/devices/5")]


def test_window_line_and_form():

    settings = _settings()
    pve, desk, nas, ro = settings.updates.hosts

    form, button = _window_html(settings, pve, 0)
    assert "Restarts 03:00-05:00 (default) · waits for 1 more rule · change" in button
    assert 'name="default" checked' in form and 'value="03:00"' in form and 'value="uptime_green" checked' in form
    assert "connect Jellyfin in Setup first" in form

    form, button = _window_html(settings, nas, 1)
    assert "Restarts 01:00-02:00 · change" in button and 'name="default">' in form and 'value="02:00"' in form

    assert _window_html(settings, desk, 2) == ("", "") and _window_html(settings, ro, 3) == ("", "")


def test_save_window(isolated_cwd):

    from lanxang.config import local

    local.save_settings({"updates": {"hosts": [{"name": "nas", "host": "192.0.2.30", "apply": {"role": "server"},
                                                "note": "keep"}, {"name": "ro", "host": "192.0.2.40"}]}})

    assert save_window("nas", "23:00-02:00", ["jellyfin_streams"]) is None
    entry = local.read_settings()["updates"]["hosts"][0]
    assert entry == {"name": "nas", "host": "192.0.2.30", "note": "keep",
                     "apply": {"role": "server", "window": "23:00-02:00", "idle": ["jellyfin_streams"]}}

    assert save_window("nas", "", []) is None
    assert local.read_settings()["updates"]["hosts"][0]["apply"] == {"role": "server"}

    assert "03:00 to 05:00" in save_window("nas", "03:00-03:00", [])
    assert "03:00 to 05:00" in save_window("nas", "03:00-05:00", ["reboot_whenever"])
    assert "doesn't install updates" in save_window("ro", "03:00-05:00", [])


def test_window_route_and_card(isolated_cwd, temp_db):

    from lanxang.config import local
    from lanxang.updates import UpdateStore, overview
    from lanxang.web import api
    from lanxang.web.updates_page import render_updates_page

    local.save_settings({"updates": {"hosts": [{"name": "nas", "host": "192.0.2.30", "apply": {"role": "server"}}]}})
    assert api.handle("POST", "/api/updates/window", {"host": "nas", "window": "02:00-04:00", "idle": []}) == \
        (200, {"ok": True})
    assert api.handle("POST", "/api/updates/window", {"host": "nas", "window": "late"})[0] == 400

    settings = _settings()
    UpdateStore().save("nas", "ssh", {"package_manager": "apt", "pending": 0, "packages": []}, "", NOW)
    html = render_updates_page(settings, overview(settings, NOW), [], NOW)
    assert 'class="uwin" id="win-0" data-host="nas" hidden' in html and "Restarts 01:00-02:00 · change" in html


def test_closed_forms_stay_closed():

    from lanxang.web.updates_page import STYLE

    assert "[hidden] { display:none !important; }" in STYLE       # .uwin is display:flex, which beat hidden
