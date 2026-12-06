from lanxang.web.render import render_history_page, render_overview_page


class FakeEvent:

    def __init__(self, created_at, event_type, source, payload):

        self.created_at = created_at
        self.event_type = event_type
        self.source = source
        self.payload = payload


def test_render_overview_page_no_environment_shows_hint():

    html = render_overview_page(None, None)

    assert "No inventory found" in html
    assert "lanxang discover" in html


def test_render_overview_page_shows_system_and_hardware():

    environment = {
        "timestamp": "2026-01-01 00:00:00",
        "system": {"hostname": "homelab"},
        "hardware": {"cpu_model": "Test CPU"},
        "storage": {},
        "network": {},
        "containers": {},
        "virtualization": {}
    }

    html = render_overview_page(environment, None)

    assert "homelab" in html
    assert "Test CPU" in html


def test_render_overview_page_renders_real_storage_shape():

    # collect_storage() (lanxang/discovery/storage.py) always returns a list
    # of per-mount dicts, never a dict - every other test in this file seeds
    # "storage": {}, which masked a real crash (_kv_table called .items() on
    # this list) that only surfaced running `lanxang discover` for real.
    environment = {
        "timestamp": "2026-01-01 00:00:00",
        "system": {}, "hardware": {}, "network": {},
        "storage": [
            {"device": "/dev/sda1", "mountpoint": "/", "filesystem": "ext4", "total_gb": 100.0, "used_percent": 50.0}
        ],
        "containers": {}, "virtualization": {}
    }

    html = render_overview_page(environment, None)

    assert "/dev/sda1" in html
    assert "ext4" in html


def test_render_overview_page_flattens_containers_dict():
    """
    containers is keyed by plugin name, not container name - each
    entry is {"available": bool, "containers": [...]} (see
    lanxang.plugins.LanxangPlugin.category). A real container's own name
    lives inside that nested list, not as the dict key.
    """

    environment = {
        "timestamp": "2026-01-01 00:00:00",
        "system": {}, "hardware": {}, "storage": {}, "network": {},
        "containers": {
            "Docker": {
                "available": True,
                "containers": [{"name": "plex", "status": "running"}]
            }
        },
        "virtualization": {}
    }

    html = render_overview_page(environment, None)

    assert "plex" in html
    assert "running" in html
    assert "Docker" in html


def test_render_overview_page_shows_proxmox_guests():

    environment = {
        "timestamp": "2026-01-01 00:00:00",
        "system": {}, "hardware": {}, "storage": {}, "network": {},
        "containers": {},
        "virtualization": {"guests": [{"vmid": 100, "name": "plex", "status": "running"}]}
    }

    html = render_overview_page(environment, None)

    assert "Virtualization Guests" in html
    assert "plex" in html


def test_render_overview_page_shows_plugin_sourced_guests():
    """
    A non-Proxmox virtualization plugin (e.g. LibvirtPlugin) lands
    under "virtualization" keyed by plugin name, the same shape as
    "containers" - distinct from lanxang proxmox scan's flat
    {"nodes": [...], "guests": [...]}.
    """

    environment = {
        "timestamp": "2026-01-01 00:00:00",
        "system": {}, "hardware": {}, "storage": {}, "network": {},
        "containers": {},
        "virtualization": {
            "Libvirt": {
                "available": True,
                "guests": [{"name": "test-vm", "uuid": "abc-123", "state": "running"}]
            }
        }
    }

    html = render_overview_page(environment, None)

    assert "Virtualization Guests" in html
    assert "test-vm" in html
    assert "Libvirt" in html


def test_render_overview_page_shows_latest_analysis():

    environment = {
        "timestamp": "2026-01-01 00:00:00",
        "system": {}, "hardware": {}, "storage": {}, "network": {},
        "containers": {}, "virtualization": {}
    }

    analysis = {
        "summary": "Everything looks healthy.",
        "recommendations": ["Consider restarting plex."],
        "provider": "ollama",
        "model": "llama3.1",
        "created_at": "2026-01-01 00:00:00"
    }

    html = render_overview_page(environment, analysis)

    assert "Everything looks healthy." in html
    assert "Consider restarting plex." in html
    assert "ollama" in html


def test_render_overview_page_escapes_untrusted_values():
    """
    Container names/labels come from whatever's actually running on
    the host - a real (if unlikely) injection surface if a container
    were ever named/labeled with HTML. Confirms escaping, not just
    that the page renders.
    """

    environment = {
        "timestamp": "2026-01-01 00:00:00",
        "system": {}, "hardware": {}, "storage": {}, "network": {},
        "containers": {
            "Docker": {
                "available": True,
                "containers": [{"name": "<script>alert(1)</script>", "status": "running"}]
            }
        },
        "virtualization": {}
    }

    html = render_overview_page(environment, None)

    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_render_history_page_no_events_shows_hint():

    html = render_history_page([])

    assert "No historical events found" in html


def test_render_history_page_shows_events():

    from datetime import date
    events = [FakeEvent("2026-01-02 09:30:00", "lanxang.proxmox.changes_detected", "ProxmoxScan", '{"x": "<b>"}'),
              FakeEvent("2026-01-02 09:15:00", "lanxang.proxmox.changes_detected", "ProxmoxScan", "{}"),
              FakeEvent("2026-01-01 08:00:00", "lanxang.discovery.completed", "Discovery", "{}"),
              FakeEvent("2026-01-01 07:00:00", "lanxang.action.container_restarted", "PlanStep", "{}")]

    html = render_history_page(events, today=date(2026, 1, 2))

    assert ">Today<" in html and ">Yesterday<" in html
    assert "proxmox changes detected" in html and "\u00d72 today<" in html   # one row per type per day
    assert ".ev[hidden]" in html and 'data-cat="scan" hidden' in html and 'data-filter="important" aria-pressed="true"' in html
    assert 'data-cat="change"' in html and 'data-cat="scan"' in html and 'data-cat="action"' in html
    assert "&lt;b&gt;" in html and "Discovery" not in html and "ProxmoxScan" not in html   # internal source names stay out
    assert 'data-filter="alert"' in html and 'data-ask="Summarize what happened' in html


def test_every_page_gets_the_chat_drawer_except_chat():

    from lanxang.web.render import render_page

    html = render_page("Devices", "", active="devices")

    assert 'id="chat-drawer"' in html and 'id="ask"' in html and "lanxangAsk" in html
    assert 'id="chat-drawer"' not in render_page("Chat", "", drawer=False)


def test_summary_posture_block():
    from lanxang.web.render import build_summary
    posture = {"strip": [
        {"key": "ingress", "state": "ok", "value": "Tunnel up", "label": "Ingress", "detail": ""},
        {"key": "vpn", "state": "ok", "value": "Verified", "label": "VPN egress", "detail": ""},
        {"key": "exposure", "state": "ok", "value": "14 routes", "label": "Exposure", "detail": ""},
        {"key": "blocked", "state": "ok", "value": "37", "label": "Blocked", "detail": ""},
        {"key": "new", "state": "review", "value": "1", "label": "New destinations", "detail": ""}],
        "exposure": [{"reach": "internet"}] * 11 + [{"reach": "unknown"}] * 2 + [{"reach": "home"}],
        "review": [{"source": "sonarr", "asn_key": "AS64500", "org": "EXAMPLE-NET", "cc": "US", "first_seen": ""}]}
    block = build_summary(None, (), posture)["posture"]
    assert block == {"state": "review", "tunnel": "Tunnel up", "vpn": "Verified", "routes": 13,
                     "routes_internet": 11, "routes_unknown": 2, "blocked": "37",
                     "review_count": 1, "message": "sonarr reached EXAMPLE-NET (US)", "internet": "",
                     "internet_unexpected": 0, "link": "/posture"}
    assert "posture" not in build_summary(None, (), None)


def test_no_chat_panel_or_ask_chips_while_ai_is_off(monkeypatch):
    from lanxang.web import render

    monkeypatch.setattr(render, "AI_ON", False)
    html = render.render_page("Home", render.ask_chips(["What changed?"]))
    assert 'id="chat-toggle"' not in html and "data-ask" not in html and "chat-drawer" not in html
    monkeypatch.setattr(render, "AI_ON", True)
    assert 'id="chat-toggle"' in render.render_page("Home", "") and "data-ask" in render.ask_chips(["x"])


def test_server_turns_the_chat_off_with_the_setting(temp_db, isolated_cwd):
    import threading
    import urllib.request
    from http.server import ThreadingHTTPServer

    from lanxang.web.server import LanxangWebHandler

    (isolated_cwd / "lanxang.yaml").write_text("web:\n  auth: proxy\n")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), LanxangWebHandler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        page = lambda: urllib.request.urlopen(f"http://127.0.0.1:{httpd.server_port}/alerts").read().decode()
        assert 'id="chat-toggle"' not in page()                                     # provider: none (default)
        (isolated_cwd / "lanxang.yaml").write_text("web:\n  auth: proxy\nintelligence:\n  provider: ollama\n")
        assert 'id="chat-toggle"' in page()
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_pages_carry_the_lanxang_brand():
    from lanxang.web.render import render_page
    html = render_page("Home", "<p>x</p>", active="home")
    assert "Lanxang" in html and "ລ້ານຊ້າງ" in html
    assert "#5ec2a4" in html and "#1e7f66" in html        # jade, both themes
    assert "/static/fonts/Lexend.woff2" in html
    assert "Atlas" not in html and "atlas" not in html.replace("lanxang", "")


def test_dark_primary_buttons_use_dark_text_on_jade():
    from lanxang.web.render import DARK
    assert "--accent:#5ec2a4" in DARK and "--on-accent:#0e1a19" in DARK
