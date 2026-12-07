"""Phone-width tables: every table.stack becomes one card per row under 600px, so every body cell must carry its
column name as data-label (the card's label). Unnamed columns (the action buttons) stay unlabelled."""

import re
from datetime import datetime, timedelta
from types import SimpleNamespace

from lanxang.config.models import UptimeCheck
from lanxang.web.access_page import render_access_page
from lanxang.web.cabling_page import render_cabling_page
from lanxang.web.devices_pages import render_device_page, render_triage_page
from lanxang.web.render import PAGE_STYLE, render_overview_page
from lanxang.web.uptime_page import render_uptime_page
from tests.test_updates import NOW, _rows, _settings
from tests.test_web_cabling import _latest
from tests.test_web_devices_pages import device


def stacked_tables(html):
    """Checks every table.stack in html; returns how many there were."""

    tables = re.findall(r'<table class="[^"]*\bstack\b[^"]*">(.*?)</table>', html, re.S)
    for table in tables:
        headers = [re.sub(r"<[^>]+>", "", h).strip().lower() for h in re.findall(r"<th[^>]*>(.*?)</th>", table, re.S)]
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", table.split("<tbody>", 1)[1], re.S)
        assert rows, headers
        for row in rows:
            column = 0
            for attrs in re.findall(r"<td\b([^>]*)>", row):
                label = re.search(r'data-label="([^"]*)"', attrs)
                header = headers[column]
                if header:
                    assert label, (header, row[:120])
                    assert "colspan" in attrs or label[1].lower().endswith(header), (label[1], header)
                else:
                    assert not label, row[:120]
                span = re.search(r'colspan="(\d+)"', attrs)
                column += int(span[1]) if span else 1
            assert column == len(headers), row[:120]
    return len(tables)


def test_the_card_layout_is_phone_only():
    assert "@media (max-width: 600px)" in PAGE_STYLE and "table.stack td[data-label]::before" in PAGE_STYLE
    assert "content:attr(data-label)" in PAGE_STYLE


def test_triage_tables():
    html = render_triage_page({"new": [device(2, "printer", suggested_merge_id=1, suggested_merge_name="fileserver")],
                               "quiet": [device(3, "pixel", state="known", status="quiet")]})
    assert stacked_tables(html) == 2 and 'data-label="Last seen"' in html


def test_device_sightings_table():
    one = device(1, "pixel")
    own = dict(one["sightings"][0], id=11, source="unifi", external_id="65f0c0ffee")
    both = device(1, "pixel", sightings=[one["sightings"][0], own])
    assert stacked_tables(render_device_page(both, [both])) == 1
    assert stacked_tables(render_device_page(one, [one])) == 1          # no ID column, no Split out


def test_uptime_tables():
    now = datetime(2026, 11, 17, 12)
    points = [(True, 20.0), (False, None), (True, 30.0)]
    info = {"points": points, "uptime": {"24 h": 99.0, "7 days": 99.5, "30 days": 99.9},
            "last": (now, True, 30.0, "HTTP 200"), "last_failure": (now - timedelta(hours=1), "timed out")}
    beat = SimpleNamespace(name="Backup", every_minutes=1440, grace_minutes=60)
    html = render_uptime_page([UptimeCheck(name="Media", target="https://media.example.org")], {"Media": info}, now,
                              internet={"summary": {"Internet": info}, "outages": []},
                              beats=[(beat, {"state": "ok", "at": "2026-11-17T02:00:00"}, "ab12")])
    assert stacked_tables(html) == 3 and 'data-label="Uptime 30 days"' in html


def test_cabling_tables():
    assert stacked_tables(render_cabling_page(_latest(), [], True, now=datetime(2026, 1, 1, 13))) >= 1




def test_updates_installs_table(isolated_cwd, temp_db):
    from lanxang.web.updates_page import render_updates_page
    job = {"id": "j-1", "host": "media", "state": "done", "restart_needed": False, "packages": ["bash"], "log": "ok",
           "message": "1 update installed.", "approved_by": "admin", "approved_at": NOW}
    assert stacked_tables(render_updates_page(_settings(), _rows(NOW), [job], NOW)) == 1


def test_access_tables():
    # public resolver addresses: documentation ranges count as home/LAN and are left out
    t = datetime(2026, 10, 11, 2)
    visitor = {"ip": "149.112.112.112", "requests": 5, "denied": 1, "services": {"media": 5}, "first": t, "last": t,
               "cc": "PT", "country": "Portugal", "city": "Lisbon", "region": "", "org": "MEO", "lat": 38.7, "lon": -9.1}
    login = {"app": "jellyfin", "time": t, "user": "grace", "ip": "9.9.9.9", "ok": True, "client": "",
             "cc": "US", "country": "United States", "city": "Tampa", "region": "Florida", "org": "Spectrum"}
    place = {"user": "grace", "app": "jellyfin", "label": "Tampa, US", "status": "learned", "place_key": "US/Spectrum",
             "ip": "9.9.9.9", "first_seen": t, "last_seen": t}
    html = render_access_page({"visitors": [visitor, dict(login, requests=1, denied=0, services={}, first=t, last=t)],
                               "logins": [login]}, "7d", user_places=[place])
    assert stacked_tables(html) == 3


def test_overview_list_tables():
    html = render_overview_page({"system": {"hostname": "homelab"}, "hardware": {}, "network": {},
                                 "storage": [{"mount": "/", "size": "100G", "used": "40G"}],
                                 "containers": {}, "virtualization": {}}, None)
    assert stacked_tables(html) == 1
