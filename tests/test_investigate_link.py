from datetime import datetime
from html import unescape
from urllib.parse import parse_qs, urlsplit

import pytest
from pydantic import ValidationError

from lanxang.alerts import AlertStore, issue
from lanxang.config import local
from lanxang.config.loader import load_config
from lanxang.config.models import InvestigateConfig
from lanxang.web import render
from lanxang.web.alerts_page import render_alerts_page
from lanxang.web.devices_pages import render_device_page
from lanxang.web.settings_page import handle_post, render_settings_page
from tests.test_web_devices_pages import device

NOW = datetime(2026, 11, 16, 12, 0)
URL = "https://tickets.example.org/new?text={text}"


@pytest.fixture
def tool(monkeypatch):
    monkeypatch.setattr(render, "INVESTIGATE", InvestigateConfig(url=URL, name="Tickets"))


def _link(html):
    """The button's address, as the browser would open it."""

    return unescape(html.split('class="btn sm" href="')[1].split('"')[0])


def test_no_button_until_an_address_is_set(monkeypatch):
    dev = device(1, "shed-sensor")
    for setting in (None, InvestigateConfig(name="Tickets")):
        monkeypatch.setattr(render, "INVESTIGATE", setting)
        assert "Investigate in" not in render_device_page(dev, [dev])


def test_open_alerts_carry_their_facts_and_resolved_ones_have_no_button(temp_db, tool):
    store = AlertStore(temp_db)
    store.sync("lan", [issue("dhcp", "x", 'Second DHCP "server" & <b>', "192.0.2.9 answers #2", href="/posture")], NOW)
    page = render_alerts_page(store.listing(NOW), NOW)
    assert ">Investigate in Tickets</a>" in page and 'rel="noopener noreferrer"' in page
    link = urlsplit(_link(page))
    assert link.netloc == "tickets.example.org" and not link.fragment
    assert parse_qs(link.query) == {"text": ['Alert from Lanxang: Second DHCP "server" & <b>\n192.0.2.9 answers #2\n'
                                             "Source: LAN watch\nOpen since 2026-11-16 12:00 UTC"]}
    store.sync("lan", [], NOW)
    assert "Investigate in" not in render_alerts_page(store.listing(NOW), NOW)


def test_device_page_carries_addresses_and_status(tool):
    dev = device(1, "shed-sensor", kind="iot")
    text = parse_qs(urlsplit(_link(render_device_page(dev, [dev]))).query)["text"][0]
    assert text.splitlines() == ["Device seen by Lanxang: shed-sensor", "Kind: Smart home", "IP: 192.168.50.1",
                                 "MAC: aa:1", "Status: Online, not named or confirmed yet"]


def test_long_text_is_cut_and_the_host_stands_in_for_a_name(monkeypatch):
    monkeypatch.setattr(render, "INVESTIGATE", InvestigateConfig(url="https://start.example.org/#ask={text}"))
    html = render.investigate_link(["x" * 5000], "a device")
    assert "Investigate in start.example.org" in html and len(_link(html)) < 1600


@pytest.mark.parametrize("url", ["javascript:alert('{text}')", "tickets.example.org/{text}", "https://{text}",
                                 "https://tickets.example.org/new"])
def test_addresses_that_cannot_work_are_refused(url):
    with pytest.raises(ValidationError):
        InvestigateConfig(url=url)


def test_setup_card_saves_and_turns_off(isolated_cwd):
    status, answer = handle_post("/api/settings/investigate/save", {"url": "https://tickets.example.org", "name": ""})
    assert status == 400 and "{text}" in answer["error"] and not local.SETTINGS_FILE.exists()
    assert handle_post("/api/settings/investigate/test", {"url": "", "name": ""})[0] == 400
    assert handle_post("/api/settings/investigate/test", {"url": URL, "name": ""})[0] == 200
    assert not local.SETTINGS_FILE.exists()

    assert handle_post("/api/settings/investigate/save", {"url": URL, "name": "Tickets"})[0] == 200
    assert load_config().investigate == InvestigateConfig(url=URL, name="Tickets")
    assert "Tickets" in render_settings_page()
    assert handle_post("/api/settings/investigate/off", {})[0] == 200
    assert load_config().investigate.url == ""
