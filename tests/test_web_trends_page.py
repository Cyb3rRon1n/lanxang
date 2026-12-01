from datetime import datetime, timedelta

from lanxang.web.trends_page import _growth, render_trends_page

NOW = datetime(2026, 10, 11, 12)


def test_trends_charts_from_samples_and_proxmox_scans():
    samples = [(NOW - timedelta(hours=h), {"cpu": 20 + h, "mem": 5, "disk": 43, "temp": 55, "storage": {"media array": 58 + (10 - h) * 0.1},
                                           "containers": {"total": 48, "running": 48 - (h == 3), "unhealthy": 0}})
               for h in range(10, -1, -1)]
    node = lambda h: {"name": "proxmox", "cpu": 0.05, "mem": 40, "maxmem": 100, "disk": 25, "maxdisk": 100,
                      "zfs": [{"name": "bulk", "alloc": 70 + (10 - h) * 0.2, "size": 100}]}
    scans = [(NOW - timedelta(hours=h), {"nodes": [node(h)], "guests": [
        {"name": "fileserver", "status": "running", "cpu": 0.1, "mem": 2, "maxmem": 8, "template": False},
        {"name": "tpl", "status": "stopped", "template": True}]}) for h in range(10, -1, -1)]
    html = render_trends_page(samples, scans, "24h", NOW, "media-server", {"proxmox": "pve-host"})
    for text in ("media-server", "pve-host (Proxmox)", "Storage growth", "media array", "pve-host bulk", "<ellipse", "Containers",
                 "fileserver", 'href="/trends?window=7d"', "not enough history yet", 'data-ask="Will any disk', "<polyline"):
        assert text in html, text
    assert ">tpl<" not in html and "Hottest sensor" in html and "°C" in html


def test_trends_empty_and_growth_estimates():
    html = render_trends_page([], [], "7d", NOW)
    assert "Collecting history" in html and 'href="/trends?window=7d" aria-current="page">7 days</a>' in html
    rising = [(NOW - timedelta(days=d), 90 - d) for d in range(10, -1, -1)]     # +1%/day from 90%
    assert "full in ~10 days" in _growth(rising) and "soon" in _growth(rising)
    assert "not growing" in _growth([(NOW - timedelta(days=d), 50) for d in range(5, -1, -1)])
    assert "not enough history yet" in _growth([(NOW, 50)] * 3)
    six_hours = [(NOW - timedelta(hours=h), 60 + (6 - h)) for h in range(6, -1, -1)]   # steep, but only 6 h of it
    assert "not enough history yet" in _growth(six_hours) and "full in" not in _growth(six_hours)
    wobble = [(NOW - timedelta(days=d), 50 + 0.05 * (5 - d)) for d in range(5, -1, -1)]   # +0.25 points in 5 days
    assert "not growing" in _growth(wobble) and "full in" not in _growth(wobble)


def test_storage_forecast_uses_the_stored_history_not_just_the_window():
    pts = lambda days: [(NOW - timedelta(hours=h), {"storage": {"media array": 90 - h / 24}}) for h in range(days * 24, -1, -2)]
    day = [(t, p) for t, p in pts(10) if t >= NOW - timedelta(days=1)]
    alone = render_trends_page(day, [], "24h", NOW)
    assert "not enough history yet" in alone                                    # a day of data on its own
    html = render_trends_page(day, [], "24h", NOW, history=(pts(10), []))      # but 10 days are stored
    assert "full in ~10 days" in html and "not enough history yet" not in html
