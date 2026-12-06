"""Device-type colours outside the cabling map: Devices, a device's page, Triage and the cabling tables."""
from datetime import datetime

from lanxang.web.cabling_page import render_cabling_page
from lanxang.web.devices_pages import render_device_page, render_devices_page, render_triage_page
from tests.test_web_cabling import _latest
from tests.test_web_devices_pages import device


def test_devices_page_cards_and_tiles_carry_their_group_colour():
    html = render_devices_page([device(1, "desk", state="known", kind="workstation"),
                                device(2, "plug", state="known", kind="iot")])
    assert 'class="dcard tgroup" style="--c:var(--t-pc)"' in html and 'class="dcard tgroup" style="--c:var(--t-home)"' in html
    tile = html.split('href="/devices/1"', 1)[0].rsplit("<a ", 1)[1]
    assert 'style="--c:var(--t-pc)"' in tile


def test_device_page_header_shows_the_type_chip_and_the_suggestion_as_a_chip():
    dev = device(8, "my-tv")
    html = render_device_page(dev, [dev], hint={"kind": "tv"})
    head = html.split('class="card dhead"')[1].split("</div></div>")[0]
    assert 'class="tchip" style="--c:var(--t-other)"' in head
    assert 'Lanxang suggests: <span class="tchip" style="--c:var(--t-media)">' in html


def test_triage_shows_lanxangs_guess_as_a_chip():
    html = render_triage_page({"new": [device(2, "192.168.50.2")], "quiet": []},
                              hints={2: {"kind": "iot", "clues": {"maker": "Example"}}})
    assert 'looks like <span class="tchip" style="--c:var(--t-home)">' in html


def test_cabling_tables_put_a_type_icon_before_each_device():
    page = render_cabling_page(_latest(), [], True, now=datetime(2026, 1, 1, 12, 30))
    rows = page.split('id="portmap"', 1)[1]
    assert 'class="tico" style="--c:var(--t-net)" role="img" aria-label="Switch"' in rows
