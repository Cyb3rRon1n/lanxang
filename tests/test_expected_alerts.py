from datetime import datetime, timedelta

from lanxang.alerts import AlertStore, clean_reason, issue
from lanxang.web.alerts_page import render_alerts_page

NOW = datetime(2026, 11, 16, 12, 0)


def _two(store):
    store.sync("lan", [issue("rogue_dhcp", "192.0.2.9", "Another DHCP server")], NOW)
    store.sync("devices", [issue("offline", 4, "nas is offline", device_id=4)], NOW)
    rows = store.listing(NOW)["open"]
    return next(a for a in rows if a["source"] == "lan"), next(a for a in rows if a["source"] == "devices")


def test_expect_mutes_like_mute_and_lists_the_reason(temp_db):
    store = AlertStore(temp_db)
    lan, nas = _two(store)

    assert store.expect(nas["id"], "  powers off at night\x07 ", 30, NOW)
    assert not store.expect(999, "x", 30, NOW)
    assert not store.allowed("", 4, NOW) and not store.allowed("devices:other", 4, NOW)   # the whole device
    assert store.allowed("lan:rogue_dhcp:192.0.2.9", None, NOW)

    rule = store.listing(NOW)["muted"][0]
    assert rule["reason"] == "powers off at night" and rule["until"] == NOW + timedelta(days=30)
    listing = store.listing(NOW)
    covered = next(a for a in listing["open"] if a["source"] == "devices")
    assert covered["expected"]["reason"] == "powers off at night" and covered["expected"]["since"] == NOW
    assert next(a for a in listing["open"] if a["source"] == "lan")["expected"] is None

    [row] = store.expected(NOW)
    assert row["title"] == "device: nas is offline" and row["device_id"] == 4 and row["reason"] == "powers off at night"
    assert row["since"] == NOW and row["until"] == NOW + timedelta(days=30)
    assert row["seen_today"] is True and row["ending_soon"] is False
    assert store.expected(NOW + timedelta(days=28))[0]["ending_soon"] is True
    assert store.expected(NOW + timedelta(days=28))[0]["seen_today"] is False


def test_plain_mutes_are_not_expected(temp_db):
    store = AlertStore(temp_db)
    lan, _ = _two(store)
    store.mute(lan["id"], 7, NOW)
    assert store.listing(NOW)["muted"][0]["reason"] == "" and store.expected(NOW) == []
    assert all(a["expected"] is None for a in store.listing(NOW)["open"])


def test_expected_rule_ends_and_the_problem_messages_again(temp_db):
    store = AlertStore(temp_db)
    lan, _ = _two(store)
    store.expect(lan["id"], "test DHCP server in the lab", 7, NOW)
    assert not store.allowed("lan:rogue_dhcp:192.0.2.9", None, NOW + timedelta(days=6))
    later = NOW + timedelta(days=7, minutes=1)
    assert store.expected(later) == [] and store.listing(later)["muted"] == []
    assert store.allowed("lan:rogue_dhcp:192.0.2.9", None, later)
    page = render_alerts_page(store.listing(later), later)
    assert "expected until" not in page and "expected:" not in page and "This is expected</summary>" in page


def test_clean_reason():
    assert clean_reason("  ok\n\tthen  ") == "ok then"
    assert clean_reason("\x00\x1b") == "" and clean_reason(None) == "" and clean_reason(5) == ""
    assert clean_reason("x" * 120) == "x" * 120 and clean_reason("x" * 121) == ""


def test_expect_route_validates_and_the_page_escapes(temp_db, monkeypatch):
    from lanxang.web import alerts_page

    store = AlertStore(temp_db)
    monkeypatch.setattr("lanxang.alerts.engine", temp_db)
    lan, nas = _two(store)
    post = alerts_page.handle_post
    assert post(f"/api/alerts/{lan['id']}/expect", {"reason": "", "days": 30})[0] == 400
    assert post(f"/api/alerts/{lan['id']}/expect", {"reason": "   ", "days": 30})[0] == 400
    assert post(f"/api/alerts/{lan['id']}/expect", {"reason": "x" * 121, "days": 30})[0] == 400
    assert post(f"/api/alerts/{lan['id']}/expect", {"reason": "ok", "days": 0})[0] == 400
    assert post(f"/api/alerts/{lan['id']}/expect", {"reason": "ok", "days": "30"})[0] == 400
    assert post(f"/api/alerts/{lan['id']}/expect", {"reason": "ok", "days": True})[0] == 400
    assert post(f"/api/alerts/{lan['id']}/expect", ["junk"])[0] == 400
    assert post("/api/alerts/999/expect", {"reason": "ok", "days": 30})[0] == 404
    assert post(f"/api/alerts/{lan['id']}/expect", {"reason": '<b>lab</b> "test"', "days": 90}) == (200, {"ok": True})

    page = render_alerts_page(store.listing(NOW), NOW)
    assert "&lt;b&gt;lab&lt;/b&gt; &quot;test&quot;" in page and "<b>lab</b>" not in page
    assert "This is expected" in page and 'data-expect="/api/alerts/' in page
    assert "expected until" in page and "expected:" in page and "(per you on 20" in page

    from lanxang.clock import utcnow
    soon = utcnow() + timedelta(days=88)                    # the route stamps the rule with the real clock
    assert "ending soon" in render_alerts_page(store.listing(soon), soon)


def test_old_quiet_table_gets_the_reason_column(tmp_path):
    from sqlalchemy import create_engine, inspect, text

    from lanxang.database import initialize_database

    engine = create_engine(f"sqlite:///{tmp_path / 'old.db'}")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE alert_quiet (id INTEGER PRIMARY KEY, key VARCHAR NOT NULL, "
                                "device_id INTEGER, label VARCHAR NOT NULL, until DATETIME, created_at DATETIME NOT NULL)"))
        connection.execute(text("INSERT INTO alert_quiet (key, label, until, created_at) "
                                "VALUES ('lan:x', 'old mute', NULL, '2026-11-01 00:00:00')"))
    initialize_database(engine)
    assert {"reason", "alert_key"} <= {c["name"] for c in inspect(engine).get_columns("alert_quiet")}
    store = AlertStore(engine)
    assert store.listing(NOW)["muted"][0]["reason"] == "" and not store.allowed("lan:x", None, NOW)


def test_analyst_facts_carry_expected_only_when_set():
    from lanxang.intelligence import analyst

    assert "expected" not in analyst.facts([], daily="x") and "expected" not in analyst.facts([], expected=[])
    rows = [{"title": "device: nas is offline", "reason": "powers off at night to save power", "since": "2026-11-01",
             "until": "2026-12-01", "seen_today": True, "ending_soon": False}]
    known = analyst.facts([], daily="Gone quiet: nas", expected=rows)
    assert known["expected"] == rows
    result = analyst.Brief("fine", "Quiet day", ["**nas** powers off at night to save power, as you said."])
    assert analyst.ungrounded(result, known) == []
    assert "expected" in analyst.PROMPT


def test_get_alerts_marks_a_covered_alert(isolated_cwd, temp_db):
    from lanxang.clock import utcnow
    from lanxang.config.models import LanxangConfig
    from lanxang.intelligence.tools import build_tools, execute_tool

    now = utcnow()
    store = AlertStore()
    store.sync("devices", [issue("offline", 4, "nas is offline", device_id=4)], now)
    store.sync("certs", [issue("cert", "example.org", "Certificate expires in 3 days: example.org")], now)
    nas = next(a for a in store.listing(now)["open"] if a["source"] == "devices")
    store.expect(nas["id"], "powers off at night", 30, now)

    tools = build_tools(LanxangConfig())
    rows = {a["title"]: a for a in execute_tool(tools, "get_alerts", {})["open"]["items"]}
    assert rows["nas is offline"]["expected"] == f"powers off at night (per you, {now.date().isoformat()})"
    assert "expected" not in rows["Certificate expires in 3 days: example.org"]


DAY = datetime(2026, 11, 19, 13, 30)                       # 08:30 in New York


def _sources(now):
    return {"alerts": lambda at, days: {"open": [{"opened_at": now - timedelta(hours=3), "level": "problem",
                                                  "title": "Printer is offline"}], "watch": [], "resolved": []},
            "devices": lambda: [], "changes": lambda since: [], "routes": lambda moment: []}


def test_daily_brief_gets_the_expected_rules(temp_db, isolated_cwd, monkeypatch):
    from lanxang.config.models import LanxangConfig
    from lanxang.intelligence import analyst
    from lanxang.monitoring import summary
    from lanxang.posture.store import PostureStore

    seen = []
    monkeypatch.setattr(analyst, "brief", lambda settings, known, provider=None: seen.append(known) or None)
    settings = LanxangConfig(notify={"timezone": "America/New_York", "daily_summary": "08:00"},
                             intelligence={"provider": "ollama", "analyst": True})
    rule = {"title": "device: nas is offline", "reason": "powers off at night", "since": DAY - timedelta(days=2),
            "until": DAY + timedelta(days=2), "device_id": 2, "key": "", "seen_today": True, "ending_soon": True}
    sources = {**_sources(DAY), "expected": lambda at: [rule]}
    summary.run_daily(settings, PostureStore(temp_db), DAY, send=[].append, sources=sources)
    assert seen[0]["expected"] == [{"title": "device: nas is offline", "reason": "powers off at night",
                                     "since": (DAY - timedelta(days=2)).date().isoformat(),
                                     "until": (DAY + timedelta(days=2)).date().isoformat(),
                                     "seen_today": True, "ending_soon": True}]

    seen.clear()
    store = PostureStore(temp_db)
    store.set_status("summary_daily", True, {}, DAY)
    summary.run_daily(settings, store, DAY, send=[].append, sources={**_sources(DAY), "expected": lambda at: []})
    assert "expected" not in seen[0]


def test_only_the_marked_alert_is_labelled_expected(temp_db):
    store = AlertStore(temp_db)
    _, nas = _two(store)
    store.expect(nas["id"], "powers off at night", 30, NOW)
    store.sync("devices", [issue("offline", 4, "nas is offline", device_id=4),
                           issue("disk", 4, "nas disk is hot", device_id=4)], NOW)
    rows = {a["title"]: a for a in store.listing(NOW)["open"]}
    assert rows["nas is offline"]["expected"]["reason"] == "powers off at night"
    assert rows["nas disk is hot"]["expected"] is None                    # same device: muted, not "expected"
    assert not store.allowed("devices:disk:4", 4, NOW)

    later = NOW + timedelta(days=2)                                     # only the other problem is seen now
    store.sync("devices", [issue("disk", 4, "nas disk is hot", device_id=4)], later)
    assert store.expected(later)[0]["seen_today"] is False


def test_an_expected_one_off_finding_labels_only_itself(temp_db):
    store = AlertStore(temp_db)
    store.event("ports", "New open port on nas", "• 8080", "/devices/4", 4, NOW)
    store.expect(store.listing(NOW)["open"][0]["id"], "test web server", 7, NOW)
    store.event("ports", "New open port on nas", "• 3389", "/devices/4", 4, NOW + timedelta(hours=1))
    labels = [a["expected"] is not None for a in store.listing(NOW + timedelta(hours=1))["open"]]
    assert labels == [False, True]                                    # newest first: the new port is not "expected"


def test_reason_whitespace_days_type_and_dates():
    from lanxang.alerts import expected_day

    assert clean_reason("ok\nthen") == "ok then" and clean_reason("  a \t\t b \x00c ") == "a b c"
    store_days = (30.0, True, "30")
    for days in store_days:
        try:
            AlertStore.expect(None, 1, "ok", days, NOW)
        except ValueError:
            continue
        raise AssertionError(f"accepted days={days!r}")
    late = datetime(2026, 11, 16, 3, 0)                                 # 22:00 the day before in New York
    assert expected_day(late, "America/New_York") == "2026-11-15" and expected_day(late, None) == "2026-11-16"


def test_page_dates_follow_the_alerts_time_zone_and_always_rules_render():
    from lanxang.config.models import NotifyConfig

    late = datetime(2026, 11, 16, 3, 0)
    rule = {"id": 1, "key": "lan:x", "device_id": None, "label": "Lab DHCP", "until": None, "reason": "lab box",
            "since": late}
    alert = {"id": 5, "key": "lan:x", "source": "lan", "level": "problem", "title": "Lab DHCP", "detail": "",
             "href": "", "device_id": None, "event": False, "opened_at": late, "seen_at": late, "resolved_at": None,
             "acked_at": None, "expected": rule}
    listing = {"open": [alert], "watch": [], "resolved": [], "muted": [rule], "paused_until": None}
    page = render_alerts_page(listing, late, NotifyConfig(timezone="America/New_York"))
    assert "(per you on 2026-11-15)" in page and "expected: lab box" in page
    assert "(per you on 2026-11-16)" in render_alerts_page(listing, late)


def test_expected_on_a_port_opening_covers_that_destination_only(temp_db):
    store = AlertStore(temp_db)
    store.event("ports", "Tailscale opened a port to the internet", "• UDP 41643 → 192.0.2.7:41641", "/devices",
                None, NOW, key="ports:forward:192.0.2.7:41641")
    first = store.listing(NOW)["open"][0]
    assert first["key"] == "ports:forward:192.0.2.7:41641"
    assert store.expect(first["id"], "my phone's Tailscale", 30, NOW)

    assert not store.allowed("ports:forward:192.0.2.7:41641", None, NOW)       # the same opening again: no message
    assert store.allowed("ports:forward:192.0.2.9:3389", None, NOW)            # anything else still alerts
    assert store.allowed("", None, NOW)
    store.event("ports", "Tailscale opened a port to the internet", "• UDP 41700 → 192.0.2.7:41641", "/devices",
                None, NOW + timedelta(hours=1), key="ports:forward:192.0.2.7:41641")
    later = store.listing(NOW + timedelta(hours=1))["open"]
    assert all(row["expected"] for row in later)                               # the repeat is labelled too
    assert "192.0.2.7:41641" in store.listing(NOW)["muted"][0]["label"]


def test_an_unkeyed_event_keeps_its_old_per_row_label(temp_db):
    store = AlertStore(temp_db)
    store.event("ports", "New open port on nas", "• 3389", "/devices", None, NOW)
    store.event("ports", "New open port on tv", "• 23", "/devices", None, NOW)
    rows = store.listing(NOW)["open"]
    store.expect(rows[0]["id"], "fine", 30, NOW)
    assert sum(bool(r["expected"]) for r in store.listing(NOW)["open"]) == 1
