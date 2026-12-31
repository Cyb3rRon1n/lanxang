import socket
import threading
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from lanxang.alerts import AlertStore
from lanxang.config.models import LanxangConfig, UptimeCheck
from lanxang.monitoring.uptime import UptimeStore, probe, run, valid_target
from lanxang.web import uptime_page


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response({"/ok": 200, "/login": 401, "/broken": 503}.get(self.path, 404))
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    httpd = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def test_probe_counts_any_answer_below_500_as_up(server):

    assert probe(f"http://{server}/ok")[0] is True
    assert probe(f"http://{server}/login")[::2] == (True, "HTTP 401")       # a login wall still means it's running
    assert probe(f"http://{server}/broken")[::2] == (False, "HTTP 503")
    assert probe(server)[::2] == (True, "port open")
    closed = socket.socket()
    closed.bind(("127.0.0.1", 0))
    port = closed.getsockname()[1]
    closed.close()
    ok, ms, detail = probe(f"127.0.0.1:{port}", timeout=2)
    assert ok is False and ms is None and detail


def test_valid_target():

    assert valid_target(" https://media.example.org/health ") == "https://media.example.org/health"
    assert valid_target("192.0.2.10:22") == "192.0.2.10:22"
    for bad in ("media.example.org", "https://", "192.0.2.10:99999", ""):
        with pytest.raises(ValueError):
            valid_target(bad)


def settings():
    return LanxangConfig(uptime={"checks": [{"name": "Media", "target": "https://media.example.org"}], "fail_after": 2})


def test_down_after_two_failures_then_back_up_with_duration(temp_db):

    store, sent, start = UptimeStore(), [], datetime(2026, 1, 1, 12)
    answers = iter([True, False, False, False, True])
    check = lambda target, timeout: (True, 40.0, "HTTP 200") if next(answers) else (False, None, "timed out")

    for minute in range(5):
        run(settings(), store, start + timedelta(minutes=minute), check=check, send=sent.append)
        open_titles = [a["title"] for a in AlertStore().listing(start + timedelta(minutes=minute))["open"]]
        assert ("Media is down" in open_titles) == (minute in (2, 3))

    assert len(sent) == 2
    assert sent[0].startswith("**🔴 Media is down**") and "timed out" in sent[0]
    assert sent[1].startswith("**✅ Media is back up**") and "down for about 3 min" in sent[1]

    info = store.summary(["Media"], start + timedelta(minutes=5))["Media"]
    assert info["uptime"]["24 h"] == 40.0 and info["last_failure"][1] == "timed out"


def test_muted_check_is_listed_but_not_sent(temp_db):

    store, sent, start = UptimeStore(), [], datetime(2026, 1, 1, 12)
    AlertStore().pause(1, start)
    for minute in range(2):
        run(settings(), store, start + timedelta(minutes=minute), check=lambda t, timeout: (False, None, "refused"),
            send=sent.append)
    assert sent == []
    assert [a["title"] for a in AlertStore().listing(start)["open"]] == ["Media is down"]


def test_page_shows_state_and_suggestions(temp_db):

    store, now = UptimeStore(), datetime(2026, 1, 1, 12)
    for minute in range(3):
        store.save({"Media": (minute != 2, 30.0 + minute if minute != 2 else None, "HTTP 200" if minute != 2 else "refused")},
                   now - timedelta(minutes=3 - minute))
    checks = settings().uptime.checks
    html = uptime_page.render_uptime_page(checks, store.summary(["Media"], now), now, 2,
                                          [("Photos", "https://photos.example.org")])
    assert "Failed once" in html and "66.67%" in html and 'class="ms"' in html
    assert 'data-fill="https://photos.example.org"' in html and 'data-remove="Media"' in html
    assert 'href="/uptime" aria-current="page">Uptime<' in html


def test_add_and_remove_from_the_page(isolated_cwd):

    post = uptime_page.handle_post
    assert post("/api/uptime/add", {"name": "Media", "target": "https://media.example.org"}) == (200, {"ok": True})
    assert post("/api/uptime/add", {"name": "Media", "target": "192.0.2.1:22"})[0] == 400
    assert "host:port" in post("/api/uptime/add", {"name": "SSH", "target": "nope"})[1]["error"]
    assert post("/api/uptime/add", {"name": "NAS", "target": "192.0.2.5:445"})[0] == 200

    from lanxang.config.loader import load_config
    assert [c.name for c in load_config().uptime.checks] == ["Media", "NAS"]
    assert post("/api/uptime/remove", {"name": "Media"})[0] == 200
    assert [c.name for c in load_config().uptime.checks] == ["NAS"]
    assert post("/api/uptime/remove", {"name": "Media"})[0] == 404

    (isolated_cwd / "lanxang.yaml").write_text("uptime:\n  checks: []\n")
    assert "lanxang.yaml" in post("/api/uptime/add", {"name": "X", "target": "192.0.2.1:22"})[1]["error"]


def _hero_page(temp_db, outcomes, ago=1, names=("A", "B", "C")):

    store, now = UptimeStore(), datetime(2026, 1, 1, 12)
    checks = [UptimeCheck(name=n, target="https://media.example.org") for n in names]
    for name, ok in zip(names, outcomes):
        if ok is not None:
            for minute in (ago + 1, ago):
                store.save({name: (ok, 10.0 if ok else None, "HTTP 200" if ok else "refused")},
                           now - timedelta(minutes=minute))

    return uptime_page.render_uptime_page(checks, store.summary(list(names), now), now, 2)


def test_uptime_hero_and_how_it_works(temp_db):

    up = _hero_page(temp_db, [True, True, True])
    assert 'class="hero ok"' in up and "All 3 checks up" in up
    assert "<details" in up and "<summary>How checks work</summary>" in up
    assert up.index("<summary>How checks work</summary>") < up.index("Is each service answering?") < up.index("</details>")

    down = _hero_page(temp_db, [True, False, True], names=("D", "E", "F"))
    assert 'class="hero attention"' in down and "1 check down" in down and "All 3" not in down

    page = uptime_page.render_uptime_page([], {}, datetime(2026, 1, 1, 12), 2)
    assert 'class="hero' not in page and "No checks yet." in page


def test_uptime_hero_never_calls_stale_or_unchecked_healthy(temp_db):

    never = _hero_page(temp_db, [True, True, None])
    assert "All 3" not in never and 'class="hero unknown"' in never and "no recent result" in never

    stale = _hero_page(temp_db, [True, True, True], ago=30)
    assert "All 3" not in stale and 'class="hero unknown"' in stale

    failing = _hero_page(temp_db, [True, True, True])      # sanity: fresh results are fine
    assert "All 3 checks up" in failing


def test_history_reads_only_two_columns(temp_db):
    from sqlalchemy import event
    from sqlalchemy.orm import Session

    store, now = UptimeStore(), datetime(2026, 1, 1, 12)
    store.save({"A": (True, 10.0, "HTTP 200")}, now - timedelta(minutes=2))
    store.save({"A": (False, None, "refused")}, now - timedelta(minutes=1))
    selected = []

    def spy(state):
        if state.is_select:
            selected.append([column.name for column in state.statement.selected_columns])

    event.listen(Session, "do_orm_execute", spy)
    try:
        assert store.history("A", now - timedelta(hours=1)) == [(now - timedelta(minutes=2), True),
                                                                 (now - timedelta(minutes=1), False)]
    finally:
        event.remove(Session, "do_orm_execute", spy)
    assert selected == [["checked_at", "ok"]]          # not whole rows: a week of ten checks is 100k of them


def test_uptime_hero_counts_the_internet_check(temp_db):

    store, start = UptimeStore(), datetime(2026, 1, 1, 12)
    checks = [UptimeCheck(name=n, target="https://media.example.org") for n in ("A", "B", "C")]

    def page(hour, internet_ok, ago=1):                     # each case an hour after the last: its rows are newest
        now = start + timedelta(hours=hour)
        for name in ("A", "B", "C"):
            store.save({name: (True, 10.0, "HTTP 200")}, now - timedelta(minutes=1))
        if internet_ok is not None:
            for minute in (ago + 1, ago):
                store.save({"Internet": (internet_ok, 12.0 if internet_ok else None, "ok" if internet_ok else "no answer")},
                           now - timedelta(minutes=minute))
        html = uptime_page.render_uptime_page(checks, store.summary(["A", "B", "C"], now), now, 2,
                                              internet=uptime_page.internet_data(store, now, 2))
        return html[html.index('<section class="hero'):html.index("</section>")]

    never = page(0, None)
    assert 'class="hero unknown"' in never and "Internet check has no recent result" in never and "up" not in never
    stale = page(1, True, ago=30)
    assert 'class="hero unknown"' in stale and "All 3" not in stale
    down = page(2, False)
    assert 'class="hero attention"' in down and "Internet down" in down and "All 3" not in down
    up = page(3, True)
    assert 'class="hero ok"' in up and "Internet and all 3 checks up" in up


def test_a_port_that_isnt_http_is_down_not_a_crash():
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)

    def banner():
        conn, _ = server.accept()
        conn.recv(1024)
        conn.sendall(b"SSH-2.0-OpenSSH_9.6\r\n")
        conn.close()
    threading.Thread(target=banner, daemon=True).start()

    ok, ms, detail = probe(f"http://127.0.0.1:{server.getsockname()[1]}/", timeout=3)
    server.close()

    assert ok is False and ms is None and detail


def test_a_month_of_checks_is_counted_from_the_index(temp_db):
    from sqlalchemy import text

    UptimeStore(temp_db)
    with temp_db.connect() as connection:
        plan = str(connection.execute(text("EXPLAIN QUERY PLAN SELECT count(*), sum(ok) FROM uptime WHERE name = 'a' AND checked_at >= '2026'")).all())
    assert "COVERING INDEX ix_uptime_name_time_ok" in plan
