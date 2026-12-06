import threading
import urllib.error
import urllib.request
from datetime import datetime
from http.server import ThreadingHTTPServer

from lanxang.config.models import LanxangConfig
from lanxang.web.metrics import collect, render

NOW = datetime(2026, 11, 17, 12)


def _sources():
    statuses = {
        "ups": {"detail": {"upses": {"rack": {"state": "battery", "charge": 87.0}}}},
        "heartbeats": {"detail": {"Backup": {"state": "late"}, "New": {"state": "waiting"}}},
        "dns": {"detail": {"info": {"kind": "Pi-hole", "blocking": True, "queries": 1000, "blocked": 160}}}}
    return {"uptime": lambda name: {"Media": (NOW, True, 12.5), "Internet": (NOW, False, None)}.get(name),
            "devices": lambda: [{"state": "known", "status": "seen"}] * 3 + [{"state": "new", "status": "seen"}],
            "alerts": lambda: [{"level": "problem"}, {"level": "watch"}, {"level": "watch"}],
            "statuses": lambda: statuses,
            "disks": lambda s: [("pve", [{"dev": "/dev/sda", "model": 'Odd "name"', "health": "PASSED", "temp": 36,
                                          "life": 92}, {"dev": "/dev/sdb", "health": "FAILED", "temp": None}])]}


def test_prometheus_text_from_what_lanxang_saved():
    settings = LanxangConfig(uptime={"checks": [{"name": "Media", "target": "https://media.example.org"}]},
                           dns_filter={"enabled": True, "url": "http://192.0.2.53"})
    text = render(collect(settings, NOW, _sources()))
    for line in ('lanxang_uptime_up{check="Media"} 1', 'lanxang_uptime_response_ms{check="Media"} 12.5',
                 'lanxang_uptime_up{check="Internet"} 0', 'lanxang_devices{state="known",status="seen"} 3',
                 'lanxang_alerts_open{level="watch"} 2', 'lanxang_ups_on_battery{ups="rack"} 1',
                 'lanxang_ups_charge_percent{ups="rack"} 87', 'lanxang_heartbeat_ok{name="Backup"} 0',
                 'lanxang_disk_healthy{host="pve",disk="/dev/sdb",model=""} 0',
                 'lanxang_disk_temperature_celsius{host="pve",disk="/dev/sda",model="Odd \\"name\\""} 36',
                 'lanxang_dns_blocking{server="Pi-hole"} 1', "# TYPE lanxang_uptime_up gauge"):
        assert line in text, line
    assert 'name="New"' not in text and 'check="Internet"} 0\nlanxang_uptime_response_ms{check="Internet"}' not in text
    assert "/dev/sdb" not in text.split("lanxang_disk_temperature_celsius")[1].split("#")[0]   # no temp = no line


def test_broken_sources_are_left_out():
    def boom(*a):
        raise RuntimeError("db gone")
    text = render(collect(LanxangConfig(), NOW, {"uptime": boom, "devices": boom, "alerts": boom, "statuses": boom,
                                               "disks": boom}))
    assert text.strip() == ""


def test_metrics_needs_sign_in_or_the_api_token(temp_db, isolated_cwd):
    from lanxang.web.auth import Auth
    from lanxang.web.server import LanxangWebHandler

    auth = Auth(isolated_cwd / "auth.json")
    auth.set_password("correct horse battery staple")
    handler = type("Handler", (LanxangWebHandler,), {"auth": auth})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_port}/metrics"

    def get(token=None):
        request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
        try:
            with urllib.request.urlopen(request) as response:
                return response.status, response.headers["Content-Type"], response.read().decode()
        except urllib.error.HTTPError as error:
            return error.code, "", ""

    try:
        assert get()[0] == 401 and get("wrong")[0] == 401
        status, kind, body = get(auth.token())
        assert status == 200 and kind.startswith("text/plain; version=0.0.4") and "lanxang_alerts_open" in body
    finally:
        httpd.shutdown()
        httpd.server_close()
