import json
import threading
import urllib.error
import urllib.request
from datetime import timedelta
from http.server import ThreadingHTTPServer

import pytest

from lanxang.intelligence.context import LanxangEnvironmentContext
from lanxang.knowledge.store import KnowledgeStore
from lanxang.web.server import LanxangWebHandler, same_origin


@pytest.fixture
def running_server(temp_db):
    """
    A real server on an OS-assigned ephemeral port (host "127.0.0.1",
    port 0) in a background thread - a real HTTP round trip against a
    real socket, not a mocked request object, the same "verify for
    real, not just against mocks" standard this project applies to its
    other integrations. Entirely hermetic: no external system, no real
    infrastructure dependency, just this process talking to itself.
    """

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), LanxangWebHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    try:
        yield f"http://127.0.0.1:{httpd.server_port}"
    finally:
        httpd.shutdown()
        thread.join()
        httpd.server_close()


def _get(url):

    with urllib.request.urlopen(url, timeout=5) as response:
        return response.status, response.read().decode("utf-8")


def _get_allow_error(url):

    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        with error:
            return error.code, error.read().decode("utf-8")


def test_home_at_root_and_posture_route(running_server):

    status, body = _get(running_server + "/")

    assert status == 200
    assert "Security posture" in body and "Host health" in body and "Recent activity" in body

    status, body = _get(running_server + "/posture")

    assert status == 200
    assert 'id="posture-map"' in body


def test_home_sets_seen_cookie(running_server):

    with urllib.request.urlopen(running_server + "/", timeout=5) as response:
        cookie = response.headers["Set-Cookie"]
    assert cookie.startswith("lanxang-seen=")
    assert cookie.endswith("; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax")

    request = urllib.request.Request(running_server + "/", headers={"Cookie": cookie.split(";")[0]})
    with urllib.request.urlopen(request, timeout=5) as response:
        again = response.headers["Set-Cookie"]
        assert response.status == 200 and again.startswith("lanxang-seen=")
        since = cookie.split("=", 1)[1].split("|")[0]
        assert again.split("=", 1)[1].split("|")[0] == since          # read back: the same visit keeps its start
        assert "Since you were here" in response.read().decode("utf-8")


def test_overview_route_with_no_data(running_server):

    status, body = _get(running_server + "/overview")

    assert status == 200
    assert "No inventory found" in body


def test_overview_route_with_real_saved_environment(running_server):

    store = KnowledgeStore()
    environment = LanxangEnvironmentContext()
    environment.ingest_discovery({"system": {"hostname": "homelab"}})
    store.save_environment(environment)

    status, body = _get(running_server + "/overview")

    assert status == 200
    assert "homelab" in body


def test_history_route_with_no_data(running_server):

    status, body = _get(running_server + "/history")

    assert status == 200
    assert "No historical events found" in body


def test_trends_route_with_no_data(running_server):

    status, body = _get(running_server + "/trends")

    assert status == 200
    assert "Collecting history" in body


def test_trends_suggests_a_longer_window_that_has_history(running_server, temp_db):

    from datetime import timedelta
    from sqlalchemy.orm import Session
    from lanxang.clock import utcnow
    from lanxang.database.models import EventRecord

    then = utcnow() - timedelta(days=3)
    with Session(temp_db) as session:       # a week-old run of samples, nothing in the last 24 h
        session.add_all([EventRecord(event_type="lanxang.host.sample", source="x", payload='{"cpu": 5}',
                                     created_at=then + timedelta(minutes=15 * i)) for i in range(8)])
        session.commit()

    status, body = _get(running_server + "/trends")
    assert status == 200 and "Not enough history in this window" in body and 'href="/trends?window=7d">Try 7 days' in body


def test_unknown_route_returns_404(running_server):

    with pytest.raises(urllib.error.HTTPError) as exc_info:
        _get(running_server + "/nope")

    assert exc_info.value.code == 404


def _post(url, body, origin=None, raw=None):

    headers = {"Content-Type": "application/json"}

    if origin:
        headers["Origin"] = origin

    data = raw if raw is not None else json.dumps(body).encode()
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")

    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())

    except urllib.error.HTTPError as error:
        with error:
            return error.code, json.loads(error.read() or b"null")


def _seed_device():

    from lanxang.devices import Sighting
    from lanxang.devices.store import InventoryStore

    store = InventoryStore()
    # A globally-assigned-looking MAC (locally-administered bit unset) - lanxang.devices.wiring
    # guesses "wireless" from that bit, and this device needs to default to visible/wired.
    store.record_run("lan", [Sighting("lan", "00:01", ip="192.168.50.1", mac="00:01", hostname="router")])

    return store, store.devices()[0]["id"]


def test_post_requires_same_origin(running_server):

    store, device_id = _seed_device()
    url = f"{running_server}/api/devices/{device_id}"

    assert _post(url, {"name": "x"})[0] == 403
    assert _post(url, {"name": "x"}, origin="https://evil.example")[0] == 403
    assert store.device(device_id)["name"] == "router"

    assert _post(url, {"name": "UniFi"}, origin=running_server) == (200, {"ok": True})
    assert store.device(device_id)["name"] == "UniFi"


def test_post_rejects_bad_json_big_bodies_and_unknown_paths(running_server):

    store, device_id = _seed_device()
    url = f"{running_server}/api/devices/{device_id}"

    assert _post(url, None, origin=running_server, raw=b"{nope")[0] == 400
    assert _post(f"{running_server}/api/whatever", {}, origin=running_server)[0] == 404

    # Oversized: send only the headers - the server must refuse on Content-Length alone,
    # without reading (a real body would race the early 413 and reset the connection).
    import http.client
    from urllib.parse import urlsplit
    connection = http.client.HTTPConnection(urlsplit(running_server).netloc, timeout=5)
    connection.putrequest("POST", f"/api/devices/{device_id}")
    connection.putheader("Origin", running_server)
    connection.putheader("Content-Type", "application/json")
    connection.putheader("Content-Length", "70000")
    connection.endheaders()
    assert connection.getresponse().status == 413
    connection.close()


@pytest.fixture
def ai_set_up(tmp_path, monkeypatch):
    """/chat shows the Setup empty state while no AI is set up; these tests need the real chat page."""

    monkeypatch.chdir(tmp_path)
    (tmp_path / "lanxang.yaml").write_text("intelligence: {provider: ollama}\n")


def test_chat_page_and_device_prefill(running_server, ai_set_up):

    _, device_id = _seed_device()

    status, body = _get(running_server + "/chat")
    assert status == 200 and 'id="ask"' in body

    status, body = _get(running_server + f"/chat?device={device_id}")
    assert status == 200 and "Tell me about router" in body


def test_chat_page_without_ai_points_to_setup(running_server, tmp_path, monkeypatch):

    monkeypatch.chdir(tmp_path)
    status, body = _get(running_server + "/chat")
    assert status == 200 and 'href="/settings#ai"' in body and 'id="ask"' not in body


def test_chat_prefill_falls_back_to_ip_then_id_when_name_is_none(running_server, monkeypatch, ai_set_up):
    """
    device['name'] is normally always set, but the prefill must not assume
    that: a nameless device used to render "Tell me about None".
    """

    from lanxang.devices.store import InventoryStore

    nameless = {"id": 9, "name": None, "ip": "10.0.0.5", "status": "online", "state": "known",
                "sightings": [{"source": "lan"}]}

    monkeypatch.setattr(InventoryStore, "device", lambda self, device_id: nameless)

    status, body = _get(running_server + "/chat?device=9")

    assert status == 200
    assert "Tell me about 10.0.0.5" in body
    assert "Tell me about None" not in body


def test_api_get_and_summary_counts(running_server):

    _seed_device()

    status, body = _get(running_server + "/api/devices")
    assert status == 200 and json.loads(body)[0]["name"] == "router"

    summary = json.loads(_get(running_server + "/api/summary")[1])
    assert summary["to_triage"] == 1 and summary["devices_quiet"] == 0


def test_graph_route_with_ignored_flag(running_server):

    store, device_id = _seed_device()
    store.set_fields(device_id, {"state": "ignored"})
    node_id = f"d{device_id}"

    status, body = _get(running_server + "/api/graph?ignored=1")
    graph = json.loads(body)

    assert status == 200
    assert node_id in {node["data"]["id"] for node in graph["nodes"]}


@pytest.mark.parametrize("headers, expected", [
    ({"Sec-Fetch-Site": "same-origin"}, True),
    ({"Sec-Fetch-Site": "same-site"}, False),
    ({"Origin": "http://127.0.0.1:8420", "Host": "127.0.0.1:8420"}, True),
    ({"Origin": "null", "Host": "127.0.0.1:8420"}, False),
    ({"Referer": "http://127.0.0.1:8420/devices/1", "Host": "127.0.0.1:8420"}, True),
    ({"Origin": "https://lanxang.x@evil.com", "Host": "lanxang.x"}, False),
    ({}, False),
], ids=[
    "sec-fetch-site same-origin passes",
    "sec-fetch-site same-site with no origin fails",
    "origin matches host passes",
    "origin null fails",
    "referer fallback matches passes",
    "userinfo trick fails",
    "nothing at all fails",
])
def test_same_origin(headers, expected):

    assert same_origin(headers) is expected


def test_post_with_non_integer_content_length_returns_400(running_server):

    import http.client
    from urllib.parse import urlsplit

    _, device_id = _seed_device()

    connection = http.client.HTTPConnection(urlsplit(running_server).netloc, timeout=5)
    connection.putrequest("POST", f"/api/devices/{device_id}")
    connection.putheader("Origin", running_server)
    connection.putheader("Content-Type", "application/json")
    connection.putheader("Content-Length", "not-a-number")
    connection.endheaders()
    assert connection.getresponse().status == 400
    connection.close()


def test_device_pages_render(running_server):

    _, device_id = _seed_device()

    for path in ("/devices", f"/devices/{device_id}"):
        status, body = _get(running_server + path)
        assert status == 200 and "router" in body, path

    # Coverage only lists sources plus quiet/invisible devices - the freshly
    # seeded "router" (state "new", status "seen") is neither, so it never
    # appears there; assert on the source row it does produce instead.
    status, body = _get(running_server + "/coverage")
    assert status == 200 and "The one device comes from one source (LAN scan)" in body


def test_a_failing_page_says_so_and_the_api_answers_json(running_server, monkeypatch):

    from lanxang.devices.store import InventoryStore

    def boom(self, now=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(InventoryStore, "devices", boom)

    status, body = _get_allow_error(running_server + "/devices")
    assert status == 500 and "couldn't build this page" in body.replace("&#x27;", "'") and "boom" not in body

    from lanxang.alerts import AlertStore
    monkeypatch.setattr(AlertStore, "listing", boom)                 # a page that had no error answer before
    assert _get_allow_error(running_server + "/alerts")[0] == 500

    status, body = _get_allow_error(running_server + "/api/devices")
    assert status == 500 and json.loads(body) == {"error": "internal error"}


def test_device_page_scans_devices_only_once(running_server, monkeypatch):
    """The device page used to call InventoryStore.devices() twice (once inside
    store.device(), once again to pass to the renderer) - now it's a single scan."""

    from lanxang.devices.store import InventoryStore

    _, device_id = _seed_device()
    original = InventoryStore.devices
    calls = []

    def counting(self, now=None):
        calls.append(1)
        return original(self, now)

    monkeypatch.setattr(InventoryStore, "devices", counting)

    status, body = _get(running_server + f"/devices/{device_id}")

    assert status == 200 and "router" in body
    assert len(calls) == 1


def test_post_with_no_body_returns_400(running_server):

    _, device_id = _seed_device()
    url = f"{running_server}/api/devices/{device_id}"
    request = urllib.request.Request(url, method="POST", headers={"Origin": running_server})

    try:
        urllib.request.urlopen(request, timeout=5)
        pytest.fail("expected an HTTPError")
    except urllib.error.HTTPError as error:
        with error:
            assert error.code == 400


import hashlib
from pathlib import Path

PINNED = {
    "cytoscape.min.js": "5f3b5b529546d5af1fc5628590af033b74511a5b6f789f5f4682845863228b91",
    "elk.bundled.js": "b0745abd7f23cd91690a1587e377edbe19fd7233c783300290936720546216d4",
}


def test_vendored_files_match_pinned_hashes():

    static = Path(__file__).resolve().parents[1] / "lanxang" / "web" / "static"

    for name, digest in PINNED.items():
        assert hashlib.sha256((static / name).read_bytes()).hexdigest() == digest, name


def test_static_serves_only_allow_listed_files(running_server):

    with urllib.request.urlopen(running_server + "/static/cytoscape.min.js", timeout=5) as response:
        assert response.status == 200
        assert response.headers["Content-Type"] == "application/javascript; charset=utf-8"
        assert "max-age" in response.headers["Cache-Control"]
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        assert len(response.read()) > 100_000

    with urllib.request.urlopen(running_server + "/static/cytoscape.min.js?v=3.34.3", timeout=5) as response:
        assert response.status == 200

    for path in ("/static/README.md", "/static/../server.py", "/static/%2e%2e/server.py", "/static/", "/static/x.js",
                 "/static/cytoscape-dagre.js"):
        try:
            urllib.request.urlopen(running_server + path, timeout=5)
            raise AssertionError(f"{path} should be 404")
        except urllib.error.HTTPError as error:
            with error:
                assert error.code == 404, path


def _runs(engine, *runs):
    from sqlalchemy.orm import Session

    from lanxang.clock import utcnow
    from lanxang.database.models import SourceRunRecord

    now = utcnow()
    with Session(engine) as session:
        for source, minutes_ago, ok in runs:
            session.add(SourceRunRecord(source=source, started_at=now - timedelta(minutes=minutes_ago), ok=ok,
                                        error="" if ok else "timed out", seen_count=3 if ok else 0))
        session.commit()


def _hero(body):
    import re

    return re.search(r'<section class="hero[^"]*">.*?</section>', body).group(0)


def test_home_unread_posture_or_alerts_is_unknown_not_healthy(running_server, temp_db, monkeypatch):
    from lanxang.web import server

    _runs(temp_db, ("lan", 5, True))
    assert 'class="hero ok"' in _hero(_get(running_server + "/")[1])          # sanity: readable and quiet is ok

    def broken(*args, **kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(server, "build_posture", broken)
    monkeypatch.setattr(server.AlertStore, "listing", broken)
    hero = _hero(_get(running_server + "/")[1])
    assert 'class="hero unknown"' in hero and "Couldn&#x27;t read posture / alerts" in hero
    assert "healthy" not in hero


def test_home_failing_scans_are_not_healthy(running_server, temp_db):

    _runs(temp_db, *[(source, minutes, False) for minutes in range(0, 120, 15) for source in ("lan", "dhcp")])
    hero = _hero(_get(running_server + "/")[1])
    assert 'class="hero unknown"' in hero and "Scans are failing" in hero and "healthy" not in hero


def test_overview_skips_the_briefing(running_server, monkeypatch):
    from lanxang.devices.store import InventoryStore
    from lanxang.monitoring.uptime import UptimeStore
    from lanxang.web import changes_feed, server

    called = []

    def spy(name):
        def fail(*args, **kwargs):
            called.append(name)
            raise AssertionError(name)
        return fail

    monkeypatch.setattr(changes_feed, "collect", spy("changes"))
    monkeypatch.setattr(InventoryStore, "runs", spy("runs"))
    monkeypatch.setattr(UptimeStore, "history", spy("uptime history"))
    monkeypatch.setattr(server, "build_posture", spy("posture"))
    monkeypatch.setattr(server, "build_trends", spy("trends"))

    assert _get(running_server + "/overview")[0] == 200
    assert called == []


def test_history_reaches_past_a_flood_of_host_samples(running_server, temp_db):

    from sqlalchemy.orm import Session
    from lanxang.clock import utcnow
    from lanxang.database.models import EventRecord

    now = utcnow()
    with Session(temp_db) as session:       # a change a few days back, then far more samples than the window holds
        session.add(EventRecord(event_type="lanxang.proxmox.changes_detected", source="ProxmoxScan", payload="{}",
                                created_at=now - timedelta(days=4)))
        session.add_all([EventRecord(event_type="lanxang.host.sample", source="HostSample", payload="{}",
                                     created_at=now - timedelta(minutes=5 * i)) for i in range(400)])
        session.commit()

    status, body = _get(running_server + "/history")
    assert status == 200 and "proxmox changes detected" in body
    assert 'data-cat="scan" hidden><span class="time">' in body and "HostSample" not in body


def test_device_page_shows_the_identify_hints_the_list_uses(running_server, monkeypatch):

    from lanxang.devices import identify

    _, device_id = _seed_device()
    monkeypatch.setattr(identify, "gather", lambda devices: {device_id: {
        "name": "Hall router", "kind": "network", "clues": {"maker": "Example Networks"}}})
    status, body = _get(running_server + f"/devices/{device_id}")
    assert status == 200 and "made by <b>Example Networks</b>" in body

    def boom(devices):
        raise RuntimeError("no maker table")
    monkeypatch.setattr(identify, "gather", boom)                        # optional data never fails the page
    assert _get(running_server + f"/devices/{device_id}")[0] == 200


def test_the_old_triage_address_opens_the_same_list_on_devices(running_server):

    _seed_device()
    status, body = _get(running_server + "/triage")                  # urllib follows the redirect
    assert status == 200 and 'id="attention"' in body and "<title>Lanxang — Devices" in body


def test_an_id_too_large_for_the_database_is_not_found():

    from lanxang.web import api

    for path in ("/api/devices/99999999999999999999999", "/api/alerts/99999999999999999999999/ack"):
        assert api.handle("POST", path, {}) == (404, {"error": "not found"})


def test_phones_get_the_main_tabs_at_the_bottom_and_the_section_tabs_in_the_page():

    from lanxang.web.render import SHELL_STYLE, render_page

    phone = SHELL_STYLE.split("@media (max-width: 600px)")[1]
    assert ".side nav.main { position:fixed;" in phone and ".side .tabs { display:none; } .subnav { display:block;" in phone
    html = render_page("Devices", "", active="devices")
    assert html.count('href="/coverage"') == 2 and '<nav class="subnav"' in html        # sidebar and page
