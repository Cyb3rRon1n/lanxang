"""
A local HTTP server over Lanxang's existing stored data - no new
dependency, stdlib http.server only, matching this project's
"lightweight" scoping for this feature. The server is read-only except
for the device inventory's /api/* POST routes: those are gated by a
same-origin check, capped at 64 KB of JSON, and write only through
InventoryStore. Sign-in is lanxang.web.auth (web.auth: builtin, the default)
or, with web.auth: proxy, the auth proxy in front of the host.
"""

import functools
import json
import os
import re
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from http.cookies import SimpleCookie
from urllib.parse import parse_qs, quote, urlsplit

import psutil

from lanxang.config.loader import load_config
from lanxang.web import render as web_render
from lanxang.alerts import AlertStore
from lanxang.devices import identify
from lanxang.devices.store import InventoryStore
from lanxang.discovery.host_health import get_host_health, saved_feeds
from lanxang.knowledge.queries import KnowledgeQueries
from lanxang.posture.model import build_posture, build_trends
from lanxang.posture.store import PostureStore
from lanxang.web import api
from lanxang.web.auth import COOKIE, SESSION_SECONDS
from lanxang.intelligence.tools import build_tools
from lanxang.web.chat_assets import starters_for
from lanxang.web.chat_page import render_chat_page
from lanxang.web.login_page import render_login_page, render_setup_page
from lanxang.web.devices_pages import render_coverage_page, render_device_page, render_devices_page
from lanxang.web.hosts_page import build_history, render_hosts_summary
from lanxang.access.store import AccessStore
from lanxang.web.access_page import WINDOWS as ACCESS_WINDOWS, render_access_page
from lanxang.web.home_page import (build_hosts, build_storage, build_vitals, day_states, interesting_events, parse_mdstat,
                                 render_home_page, scan_state, setup_steps, since_window, storage_trend, weak_wifi)
from lanxang.monitoring import machine_load
from lanxang.monitoring.machine_drives import nodes as machine_nodes
from lanxang.web.posture_page import render_posture_page
from lanxang.web.graph import build_graph
from lanxang.web.network_page import render_network_page
from lanxang.web.cabling_page import cabling_csv, render_cabling_page
from lanxang.web.render import _posture_block, build_summary, render_history_page, render_overview_page
from lanxang.web.trends_page import MIN_POINTS, WINDOWS as TREND_WINDOWS, render_trends_page
from lanxang.clock import utcnow


MAX_BODY = 65536

DEVICE_PAGE = re.compile(r"^/devices/(\d+)$")

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Explicit allow-list - never build a filesystem path from the request.
STATIC_FILES = {"cytoscape.min.js", "elk.bundled.js", "fonts/Lexend.woff2", "fonts/NotoSansLao-Medium.woff2"}


def _latest_wiring():
    """Latest wiring snapshot, or None when the wired map is off or never ran - a device page never fails over it."""

    try:
        from lanxang.wiring.store import WiringStore
        rows = WiringStore().latest(1)
        return rows[0]["snapshot"] if rows else None
    except Exception:
        return None


def _top_users(now):

    from lanxang.wiring import traffic
    from lanxang.wiring.store import WiringStore
    snapshot = _latest_wiring()
    return traffic.top_users(traffic.history(WiringStore().engine, now - timedelta(hours=24)), snapshot) if snapshot else []


def same_origin(headers):
    """
    Cross-site request forgery guard for the write routes: Authelia's cookie rides along
    on any request the browser makes, so a POST must provably come from Lanxang's own pages.
    """

    if headers.get("Sec-Fetch-Site") == "same-origin":
        return True

    origin = headers.get("Origin") or headers.get("Referer") or ""
    host = headers.get("Host") or ""

    return bool(origin and host) and urlsplit(origin).netloc == host


def safe_next(value):
    """Only same-site paths after sign-in - never an open redirect to //evil or a full URL."""

    value = value or "/"

    # browsers drop tabs and newlines from URLs ("/\t/evil" is "//evil"), and CR/LF would split the Location header
    if any(ord(ch) < 0x20 or ord(ch) == 0x7f for ch in value):
        return "/"

    return value if value.startswith("/") and not value.startswith("//") and "\\" not in value else "/"



def _notify_settings():
    """notify: settings for the Alerts page's quiet hours, or None if the config file can't be read."""

    try:
        return load_config().notify
    except Exception:
        return None

# loopback and Docker's default networks: where a reverse proxy next to Lanxang connects from
TRUSTED_PROXIES = ("127.0.0.0/8", "::1/128", "172.16.0.0/12")


class LanxangWebHandler(BaseHTTPRequestHandler):

    auth = None     # a lanxang.web.auth.Auth when web.auth is builtin; None = an auth proxy guards the host
    trusted_proxies = TRUSTED_PROXIES   # peers whose X-Forwarded-For is believed (web.trusted_proxies)
    timeout = 30    # seconds a connection may sit idle mid-request; without it a slow client holds a thread forever

    def _session_ok(self):

        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie") or "")
        except Exception:
            return False
        morsel = cookie.get(COOKIE)

        return bool(morsel) and self.auth.valid_session(morsel.value)

    def _viewer_zone(self):
        """The IANA zone the browser reported (lanxang-tz cookie), if it names a real one; else None."""

        from zoneinfo import ZoneInfo
        from urllib.parse import unquote
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie") or "")
            name = unquote(cookie["lanxang-tz"].value)
            ZoneInfo(name)
        except Exception:
            return None
        return name

    def _seen_cookie(self):
        """The lanxang-seen cookie's value (Home's "Since you were here"), or None."""

        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie") or "")
            return cookie["lanxang-seen"].value
        except Exception:
            return None

    def _change_sources(self, query):
        """What changes_feed.collect() reads: the same for Activity's What changed and Home's Since you were here."""

        from lanxang.web import changes_feed

        return {"alerts": lambda at, days: AlertStore().listing(at, days), "devices": InventoryStore().devices,
                "changes": lambda since: [(at, kind, payload) for kind in changes_feed.CHANGE_EVENTS
                                          for at, payload in query.events_since([kind], since)]}

    def _client(self):
        """Who is signing in, for the wrong-password limit: behind a reverse proxy every request comes from the proxy,
        so count the address the proxy says it served (the last X-Forwarded-For entry) instead. Only a peer in
        web.trusted_proxies is believed - anyone else could write the header to dodge the limit or lock someone out."""

        import ipaddress

        client = self.client_address[0]
        forwarded = (self.headers.get("X-Forwarded-For") or "").split(",")[-1].strip()
        try:
            peer = ipaddress.ip_address(client)
            if forwarded and any(peer in ipaddress.ip_network(net, strict=False) for net in self.trusted_proxies):
                return str(ipaddress.ip_address(forwarded))
        except ValueError:
            pass
        return client

    def _token_ok(self):

        header = self.headers.get("Authorization") or ""
        token = header[7:].strip() if header.lower().startswith("bearer ") else self.headers.get("X-API-Key") or ""

        return self.auth.valid_token(token.strip())

    def _redirect(self, location, cookie=None):

        self.send_response(303)
        self.send_header("Location", location)
        if cookie is not None:
            secure = "; Secure" if self.headers.get("X-Forwarded-Proto") == "https" else ""
            max_age = SESSION_SECONDS if cookie else 0
            self.send_header("Set-Cookie", f"{COOKIE}={cookie}; Path=/; Max-Age={max_age}; HttpOnly; SameSite=Lax{secure}")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _gate(self, path):
        """
        True when a GET may go on to the page. Otherwise the response (sign-in,
        setup, redirect or 401) has been sent here. The API token opens GET /api/* only.
        """

        if path.startswith("/static/"):
            return True

        if not self.auth.configured():
            if path == "/setup":
                self._send(200, "text/html; charset=utf-8", render_setup_page())
            elif path.startswith("/api/"):
                self._send(401, "application/json", json.dumps({"error": "Lanxang is not set up yet"}))
            else:
                self._redirect("/setup")
            return False

        if path in ("/login", "/setup"):
            if self._session_ok():
                self._redirect("/")
            else:
                next_path = safe_next((parse_qs(self.path.partition("?")[2]).get("next") or ["/"])[0])
                self._send(200, "text/html; charset=utf-8", render_login_page(next_path=next_path))
            return False

        if self._session_ok() or ((path.startswith("/api/") or path == "/metrics") and self._token_ok()):
            return True

        if path == "/metrics":
            self._send(401, "text/plain; charset=utf-8", "sign in or send the API token (Authorization: Bearer ...)")
        elif path.startswith("/api/"):
            self._send(401, "application/json", json.dumps({"error": "sign in or send the API token"}))
        else:
            self._redirect("/login?next=" + quote(safe_next(self.path), safe="/"))
        return False

    def _auth_form(self, path, form):
        """POST /login, /setup, /logout (urlencoded forms from the pages above)."""

        field = lambda name: (form.get(name) or [""])[0]
        client = self._client()

        if path == "/logout":
            if self._session_ok():          # only a signed-in browser can sign everyone out
                self.auth.end_sessions()
            self._redirect("/login", cookie="")
            return

        if path == "/setup":
            if self.auth.configured():
                self._redirect("/login")
                return
            if self.auth.limited(client):
                self._send(429, "text/html; charset=utf-8", render_setup_page("Too many attempts — wait a few minutes."))
                return
            if not self.auth.check_setup_code(field("code")):
                # wrong codes count against the same per-client limit as wrong passwords
                self.auth.login("", client)
                self._send(403, "text/html; charset=utf-8", render_setup_page("That setup code is not right."))
                return
            if field("password") != field("confirm"):
                self._send(400, "text/html; charset=utf-8", render_setup_page("The passwords don't match."))
                return
            try:
                self.auth.set_password(field("password"))
            except ValueError as error:
                self._send(400, "text/html; charset=utf-8", render_setup_page(str(error).capitalize() + "."))
                return
            self._redirect("/", cookie=self.auth.session())
            return

        # /login
        next_path = safe_next(field("next"))
        result = self.auth.login(field("password"), client)
        if result == "limited":
            self._send(429, "text/html; charset=utf-8",
                       render_login_page("Too many attempts — wait a few minutes.", next_path))
        elif result is None:
            self.log_message("failed sign-in from %s", client)
            self._send(401, "text/html; charset=utf-8", render_login_page("Wrong password.", next_path))
        else:
            self._redirect(next_path, cookie=result)

    def _servers(self, hosts):
        """The Servers page's extra machines, failing checks and what was marked fine; {} when it can't be read."""

        try:
            from lanxang.alerts import AlertStore
            from lanxang.monitoring.uptime import UptimeStore
            from lanxang.web.hosts_page import load_expected, machine_rows
            settings, now, store = load_config(), utcnow(), UptimeStore()
            results = {}
            for check in settings.uptime.checks:
                recent = store.recent(check.name, max(1, settings.uptime.fail_after))
                if recent and now - recent[0][0] < timedelta(minutes=10):       # older: the checks aren't running
                    results[check.name] = not any(ok for _, ok, _ in recent)
            quiet = {rule["key"] for rule in AlertStore().quiet(now) if rule["key"]} - {"*"}
            return {"machines": machine_rows(settings, lambda c: results.get(c.name), [r["name"] for r in hosts["rows"]],
                                             machine_load.latest(KnowledgeQueries().latest_event_payload(machine_load.EVENT), now)),
                    "down": [name for name, down in results.items() if down],
                    "expected": load_expected(), "muted": quiet.__contains__}
        except Exception as error:
            self.log_error("servers: machines failed: %r", error)
            return {}

    def _drives(self, storage):
        """The drives picture for Servers; "" when it fails, so it can't take the page down."""

        try:
            from lanxang.web.drives import load_bays, render_all
            return render_all(storage["servers"], load_bays(), load_config().health)
        except Exception as error:
            self.log_error("servers: drives failed: %r", error)
            return ""

    def _drive_hosts(self, query):
        """{server name in lower case: link to its drives} for the cabling map."""

        try:
            from lanxang.web.drives import slug
            scan = query.latest_event_payload("lanxang.proxmox.scan.completed")
            servers = build_storage([], {}, {}, scan, query.latest_topology(),
                                    machines=machine_nodes(PostureStore().statuses(), utcnow()))["servers"]
            return {host.lower(): "/overview#" + slug(host) for host, node in servers if node.get("disks")}
        except Exception as error:
            self.log_error("cabling: drives failed: %r", error)
            return {}

    def _host_history(self, query, topology):
        """24 h of host and Proxmox node usage for the Overview meters; {} when there is none (optional data)."""

        try:
            since = utcnow() - timedelta(days=1)
            topology = topology or {}
            pve = (topology.get("proxmox") or {}).get("host")
            lan = {h.get("address"): h["name"] for h in topology.get("lan", [])}
            scans = query.events_since(["lanxang.proxmox.scan.completed"], since)
            node_set = {n["name"] for _, p in scans for n in p.get("nodes", [])}
            names = {next(iter(node_set)): lan[pve]} if len(node_set) == 1 and pve in lan else {}    # as /trends
            samples = query.events_since(["lanxang.host.sample"], since)
            here = topology.get("host") or "this host"
            machines = machine_load.without(query.events_since([machine_load.EVENT], since), [here, *node_set, *names.values()])

            return build_history(samples, scans + machines, here, names)
        except Exception as error:
            self.log_error("overview: history failed: %r", error)
            return {}

    def _updates(self):
        """The Hosts page's Updates rows, or None when update status is off or can't be read (optional data)."""

        try:
            from lanxang.updates import overview
            settings = load_config()
            return overview(settings, utcnow()) if settings.updates.enabled else None
        except Exception as error:
            self.log_error("overview: updates failed: %r", error)
            return None

    def _home_data(self, query, brief=True):
        """
        render_home_page()'s arguments, plus "seen": the lanxang-seen cookie value to write back. Each source is
        fetched on its own so one failing (no posture DB, no Proxmox scan yet) only blanks its own part; a failed part
        the verdict rests on is named in "failed" so Home never calls it healthy. brief=False (/overview) stops at
        hosts, storage and topology: no briefing.
        """

        failed = []

        def safe(label, fetch, part=None):
            try:
                return fetch()
            except Exception as error:
                self.log_error("home: %s failed: %r", label, error)
                if part and part not in failed:
                    failed.append(part)
                return None

        from lanxang.web.home_page import home_display

        statuses = functools.cache(lambda: PostureStore().statuses())          # read once per page; a failure isn't kept
        now = utcnow()
        viewer_zone = self._viewer_zone()
        display = home_display(viewer_zone)             # days and times in the viewer's zone (time_zone: browser)
        settings = safe("config", load_config)
        health_settings = settings.health if settings else None
        topology = safe("topology", query.latest_topology, "hosts")
        pve_scan = safe("proxmox scan", lambda: query.latest_event_payload("lanxang.proxmox.scan.completed"), "hosts")
        host_issues = safe("host issues", lambda: ((statuses().get("host") or {}).get("detail")
                                                    or {}).get("issues"), "hosts")
        local = safe("host health", get_host_health, "hosts")
        urls = (health_settings.status_urls if health_settings else None) or {}
        feeds = safe("status feeds", lambda: saved_feeds(statuses().get("host"), urls, now)) if urls else {}

        def usage():
            return {label: psutil.disk_usage(path) for label, path in (health_settings.storage_paths or {}).items()}

        storage = build_storage(safe("mdstat", lambda: parse_mdstat(Path("/proc/mdstat").read_text())) or [],
                                (safe("storage paths", usage) if health_settings else None) or {},
                                feeds, pve_scan, topology, health_settings,
                                safe("nas", lambda: (statuses().get("nas") or {}).get("detail"))
                                if settings and settings.nas.enabled else None,
                                safe("machine drives", lambda: machine_nodes(statuses(), now)) or [])

        hosts = build_hosts(topology, local, pve_scan, host_issues)
        if not brief:
            return dict(hosts=hosts, storage=storage, topology=topology)

        from lanxang.monitoring.uptime import UptimeStore

        posture = safe("posture", lambda: _posture_block(build_posture(PostureStore(), now, "24h")), "posture")
        devices = safe("devices", lambda: InventoryStore().devices())
        checks = settings.uptime.checks if settings else []
        ups = safe("ups", lambda: (statuses().get("ups") or {}).get("detail")) \
            if settings and settings.ups.enabled else None

        last = safe("internet", lambda: UptimeStore().latest("Internet"))
        internet = None
        if last and settings and settings.internet.enabled and now - last[0] < timedelta(minutes=5):
            internet = last[1:]                         # (up, ms); an old result means the check isn't running

        # The briefing: what changed since the last visit, the newest scan, and a week of history for the vitals.
        from lanxang.web import changes_feed

        since, seen = since_window(self._seen_cookie(), now)
        changes = safe("changes", lambda: changes_feed.collect(now, "24h", self._change_sources(query), since=since))
        week = now - timedelta(days=7)
        runs = safe("source runs", lambda: InventoryStore().runs(week))
        last_scan, scans_failing = scan_state(runs)
        try:
            scan_minutes = max(1, int(os.environ.get("LANXANG_SCAN_MINUTES", 15)))
        except ValueError:
            scan_minutes = 15
        fail_after = settings.uptime.fail_after if settings else 2
        internet_days = safe("internet days", lambda: day_states([UptimeStore().history("Internet", week)], fail_after,
                                                                 now, display=display)) if settings and settings.internet.enabled else None
        uptime_days = safe("uptime days", lambda: day_states([UptimeStore().history(c.name, week) for c in checks],
                                                             fail_after, now, display=display)) if checks else None

        def storage_history():
            fresh = now - timedelta(minutes=3 * scan_minutes)
            scans = query.events_since(["lanxang.proxmox.scan.completed"], week)
            trend = (storage_trend(scans, fresh_after=fresh)
                     or storage_trend([], query.events_since(["lanxang.host.sample"], week), fresh))
            return trend and {**trend, "warn": storage["state"] == "warn"}   # a degraded pool never reads as fine

        vitals = safe("vitals", lambda: build_vitals(runs, internet, internet_days, uptime_days,
                                                     safe("storage history", storage_history), posture, ups))

        ha = safe("homeassistant", lambda: (statuses().get("homeassistant") or {}).get("detail")) \
            if settings and settings.homeassistant.enabled else None
        dns = safe("dns", lambda: (statuses().get("dns") or {}).get("detail")) \
            if settings and settings.dns_filter.enabled else None

        return dict(
            dns=dns, names={d["ip"]: d["name"] for d in devices or [] if d.get("ip")}, ha=ha,
            changes=changes, since=since, vitals=vitals, last_scan=last_scan, scans_failing=scans_failing,
            scan_minutes=scan_minutes, seen=seen,
            viewer_zone=viewer_zone,
            posture=posture, hosts=hosts,
            events=interesting_events(safe("events", lambda: query.recent_events(200)) or []),
            storage=storage, trends=safe("trends", lambda: build_trends(PostureStore(), now, display)),
            analysis=safe("analysis", query.latest_analysis), now=now,
            access_reviews=safe("access reviews", lambda: AccessStore().places("review"), "sign-ins") or [],
            open_alerts=safe("alerts", lambda: AlertStore().listing(now)["open"], "alerts") or [],
            steps=safe("setup steps", lambda: setup_steps(settings, devices or [])) if settings else None,
            wifi=safe("wifi", lambda: weak_wifi(devices or [])) or [],
            top=safe("traffic", lambda: _top_users(now)) or [],
            speed=safe("speed", lambda: (statuses().get("speedtest") or {}).get("detail"))
            if settings and settings.internet.speed_test else None,
            failed=failed)

    def do_GET(self):
        """Every page and API read: _get_page answers; anything it raises becomes one plain error page."""

        path = self.path.split("?", 1)[0]
        try:
            self._get_page(path)
        except ConnectionError:                        # the browser went away: nobody to tell
            self.close_connection = True
        except Exception as error:
            self.log_error("unhandled error in GET %s: %r", path, error)
            if path.startswith("/api/"):
                self._send(500, "application/json", json.dumps({"error": "internal error"}))
            elif path == "/metrics":
                self._send(500, "text/plain; charset=utf-8", "Internal error")
            else:
                self._send(500, "text/html; charset=utf-8", web_render.render_error_page())

    def _get_page(self, path):

        if path == "/healthz":
            self._send(200, "text/plain; charset=utf-8", "ok")
            return

        if path.startswith("/ping/"):                  # heartbeats: the token in the address is the password
            self._ping(path)
            return

        if path == "/metrics":                         # Prometheus: signed in, or the API token as a Bearer
            from lanxang.web.metrics import collect, render
            if self.auth and not self._gate(path):
                return
            self._send(200, "text/plain; version=0.0.4; charset=utf-8",
                       render(collect(load_config(), utcnow())))
            return

        if self.auth and not self._gate(path):
            return

        try:                                           # no chat panel while no AI is set up; times as Preferences says
            settings = load_config()
            web_render.AI_ON, web_render.DISPLAY = settings.intelligence.provider != "none", settings.display
            web_render.AI_PROVIDER, web_render.AI_MODEL = settings.intelligence.provider, settings.intelligence.model
            web_render.INVESTIGATE = settings.investigate
            web_render.AI_STARTERS = starters_for(build_tools(settings)) if web_render.AI_ON else []
        except Exception:
            web_render.AI_STARTERS = []
            web_render.AI_ON, web_render.DISPLAY, web_render.INVESTIGATE = True, None, None
            web_render.AI_PROVIDER, web_render.AI_MODEL = "none", ""

        query = KnowledgeQueries()

        if path == "/":
            home = self._home_data(query)
            seen = home.pop("seen")
            self._send(200, "text/html; charset=utf-8", render_home_page(**home), headers=[
                ("Set-Cookie", f"lanxang-seen={seen}; Path=/; Max-Age=31536000; HttpOnly; SameSite=Lax")])
            return
        elif path == "/posture":
            body = render_posture_page()
        elif path == "/settings":
            from lanxang.web.settings_page import render_settings_page
            body = render_settings_page()
        elif path == "/overview":
            home = self._home_data(query, brief=False)
            body = render_overview_page(query.latest_environment(), query.latest_analysis(),
                                        render_hosts_summary(home["hosts"], home["storage"], home["topology"],
                                                             self._host_history(query, home["topology"]),
                                                             self._updates(), self._drives(home["storage"]),
                                                             **self._servers(home["hosts"])))
        elif path == "/access":
            from datetime import timedelta
            settings = load_config()
            window = (parse_qs(self.path.partition("?")[2]).get("window") or ["7d"])[0]
            window = window if window in ACCESS_WINDOWS else "7d"
            summary = AccessStore().summary(utcnow() - timedelta(days=ACCESS_WINDOWS[window]))
            body = render_access_page(summary, window, settings.access.home_ips, settings.access.enabled,
                                      AccessStore().places())
        elif path == "/alerts":
            from lanxang.web.alerts_page import render_alerts_page
            now = utcnow()
            body = render_alerts_page(AlertStore().listing(now), now, _notify_settings())
        elif path == "/history":
            from lanxang.web import changes_feed
            window = (parse_qs(self.path.partition("?")[2]).get("changes") or ["24h"])[0]
            window = window if window in changes_feed.WINDOWS else "24h"
            # host samples come every scan: fetched on their own so they can't fill the window and cut it short
            events = sorted(query.recent_events(300) + query.recent_events(100, only=["lanxang.host.sample"]),
                            key=lambda e: e.created_at, reverse=True)
            now = utcnow()
            feed = changes_feed.collect(now, window, self._change_sources(query))
            body = render_history_page(events, changes=changes_feed.render(feed, now, window),
                                       viewer_zone=self._viewer_zone())
        elif path == "/updates":
            from lanxang.updates.jobs import JobStore
            from lanxang.web.updates_page import render_updates_page
            settings = load_config()
            body = render_updates_page(settings, self._updates() or [], JobStore().recent(10))
        elif path == "/uptime":
            from lanxang.config import local
            from lanxang.monitoring.uptime import UptimeStore
            from lanxang.web.uptime_page import internet_data, render_uptime_page, suggestions
            settings, now = load_config(), utcnow()
            checks = settings.uptime.checks
            power = None
            if settings.ups.enabled:
                power = (PostureStore().statuses().get("ups") or {}).get("detail") or {"error": "not read yet"}
            store = UptimeStore()
            body = render_uptime_page(checks, store.summary([c.name for c in checks], now), now,
                                      settings.uptime.fail_after, suggestions(checks), local.locked(("uptime", "checks")),
                                      power, internet_data(store, now, settings.uptime.fail_after, settings.internet)
                                      if settings.internet.enabled else None, self._beats(settings, now),
                                      local.locked(("uptime", "heartbeats")))
        elif path == "/trends":
            from datetime import timedelta
            window = (parse_qs(self.path.partition("?")[2]).get("window") or ["24h"])[0]
            window = window if window in TREND_WINDOWS else "24h"
            now = utcnow()
            since = now - timedelta(days=TREND_WINDOWS[window])
            topology = query.latest_topology() or {}
            pve = (topology.get("proxmox") or {}).get("host")
            lan = {h.get("address"): h["name"] for h in topology.get("lan", [])}
            scans = query.events_since(["lanxang.proxmox.scan.completed"], since)
            node_set = {n["name"] for _, p in scans for n in p.get("nodes", [])}
            # a single-node install is the LAN host at the Proxmox address - show the name people use (as on Home)
            names = {next(iter(node_set)): lan[pve]} if len(node_set) == 1 and pve in lan else {}
            samples = query.events_since(["lanxang.host.sample"], since)
            here = topology.get("host") or "this host"
            machines = machine_load.without(query.events_since([machine_load.EVENT], since), [here, *node_set, *names.values()])
            longer = None
            if max(len(samples), len(scans)) < MIN_POINTS:    # too little here: does a longer window have enough?
                for key in [k for k in TREND_WINDOWS if TREND_WINDOWS[k] > TREND_WINDOWS[window]]:
                    start = now - timedelta(days=TREND_WINDOWS[key])
                    if max(len(query.events_since(["lanxang.host.sample"], start)),
                           len(query.events_since(["lanxang.proxmox.scan.completed"], start))) >= MIN_POINTS:
                        longer = key
                        break
            # the storage "full in" estimate uses the whole stored history, whatever window is on screen
            full = max(TREND_WINDOWS, key=TREND_WINDOWS.get)
            start = now - timedelta(days=TREND_WINDOWS[full])
            history = ((samples, scans) if window == full else
                       (query.events_since(["lanxang.host.sample"], start),
                        query.events_since(["lanxang.proxmox.scan.completed"], start)))
            body = render_trends_page(samples, scans + machines, window, now, here, names, longer,
                                      history)
        elif path == "/map":
            topology = query.latest_topology()
            from lanxang.posture.exposure import evidence
            posture_store = PostureStore()
            body = render_network_page(topology, posture_store.latest_routes(),
                                       build_graph(InventoryStore().devices(), topology),
                                       evidence(posture_store.statuses()), load_config().posture.auth_middleware)
        elif path in ("/cabling", "/cabling.csv"):
            from lanxang.wiring.store import WiringStore, diff_snapshots
            rows = WiringStore().latest(2)
            if path == "/cabling.csv":
                if not rows:
                    self._send(404, "text/plain; charset=utf-8", "No wiring scan yet")
                    return
                data = cabling_csv(rows[0]["snapshot"]).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", 'attachment; filename="cabling.csv"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            changes = diff_snapshots(rows[1]["snapshot"], rows[0]["snapshot"]) if len(rows) > 1 else []
            from lanxang.wiring.cabling import load_cabling
            wiring = load_config().wiring
            # cabling.yaml is read on every view, so a faceplate/label edit shows without a rescan
            from lanxang.wiring import layouts, suggest, traffic
            body = render_cabling_page(rows[0] if rows else None, changes, wiring.enabled,
                                       faceplates=load_cabling(wiring.cabling_file)["faceplates"],
                                       suggested=suggest.current(),
                                       history=traffic.history(WiringStore().engine), layouts=layouts.load(),
                                       devices=InventoryStore().devices(), drives=self._drive_hosts(query))
        elif path == "/chat":
            prefill = ""
            query_string = self.path.partition("?")[2]
            params = parse_qs(query_string)
            if "q" in params:
                prefill = params["q"][0][:2000]
            else:
                match = re.search(r"(?:^|&)device=(\d+)", query_string)
                if match:
                    device = InventoryStore().device(int(match.group(1)))
                    if device:
                        sources = ", ".join(sorted({sighting["source"] for sighting in device["sightings"]}))
                        name = device["name"] or device["ip"] or f"device {device['id']}"
                        prefill = (f"Tell me about {name} ({device['ip'] or 'no ip'}): it is {device['status']}, "
                                   f"state {device['state']}, seen by {sources}. Anything wrong with it?")
            body = render_chat_page(prefill)
        elif path == "/api/summary":
            try:
                posture = build_posture(PostureStore(), utcnow(), "24h")
            except Exception as error:
                self.log_error("posture summary failed: %r", error)
                posture = None
            self._send(200, "application/json",
                       json.dumps(build_summary(query.latest_topology(), InventoryStore().devices(), posture)))
            return
        elif path == "/triage":                        # its own page until 2.3; Devices has the same list
            self._redirect("/devices#attention")
            return
        elif path == "/devices":
            devices = InventoryStore().devices()
            body = render_devices_page(devices, identify.gather(devices))
        elif path == "/coverage":
            from lanxang.web.home_page import home_display
            try:
                wiring = load_config().wiring
                setup = {"snmp": wiring.enabled and bool(wiring.switches), "cabling": wiring.enabled}
            except Exception as error:          # the to-do rows that need the config are left out
                self.log_error("coverage: config failed: %r", error)
                setup = None
            body = render_coverage_page(InventoryStore().coverage(snapshot=_latest_wiring()), setup,
                                        home_display(self._viewer_zone()))
        elif DEVICE_PAGE.match(path):
            device_id = int(DEVICE_PAGE.match(path).group(1))
            devices = InventoryStore().devices()
            device = next((d for d in devices if d["id"] == device_id), None)
            if device is None:
                self._send(404, "text/plain; charset=utf-8", "Not found")
                return
            watched = (PostureStore().statuses().get("ports") or {}).get("detail") or {}
            ports = (watched.get("devices") or {}).get(str(device_id))
            if watched.get("listeners") and device["ip"] in (watched.get("host_ips") or []):      # this machine itself
                ports = {**watched["listeners"], "ip": device["ip"]}
            from lanxang.wiring import suggest
            suggestion = next((s for s in suggest.current(devices) if s["device_id"] == device_id), None)
            try:                    # the same suggested name, kind and clues the Devices list shows
                hint = identify.gather(devices).get(device_id) if device["state"] == "new" else None
            except Exception:
                hint = None
            body = render_device_page(device, devices, ports, _latest_wiring(), suggestion, hint)
        elif path.startswith("/api/"):
            result = api.handle("GET", self.path)
            if result is None:
                self._send(404, "application/json", json.dumps({"error": "not found"}))
            else:
                self._send(result[0], "application/json", json.dumps(result[1]))
            return
        elif path.startswith("/static/"):
            name = path[len("/static/"):]
            if name not in STATIC_FILES:
                self._send(404, "text/plain; charset=utf-8", "Not found")
                return
            data = (STATIC_DIR / name).read_bytes()
            self.send_response(200)
            font = name.endswith(".woff2")
            self.send_header("Content-Type", "font/woff2" if font else "application/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "max-age=31536000" if font else "max-age=86400")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
            return
        else:
            self._send(404, "text/plain; charset=utf-8", "Not found")
            return

        self._send(200, "text/html; charset=utf-8", body)

    def do_POST(self):

        path = self.path.split("?", 1)[0]

        if not same_origin(self.headers):
            self._send(403, "application/json", json.dumps({"error": "cross-origin request refused"}))
            return

        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1

        if length < 0 or length > MAX_BODY:
            self.close_connection = True  # the unread body must not be parsed as a next request
            self._send(413 if length > MAX_BODY else 400, "application/json",
                       json.dumps({"error": "body must be JSON, at most 64 KB"}))
            return

        raw = self.rfile.read(length)

        if self.auth:
            if path in ("/login", "/setup", "/logout"):
                self._auth_form(path, parse_qs(raw.decode("utf-8", "replace")))
                return
            if not self._session_ok():
                self._send(401, "application/json", json.dumps({"error": "sign in first"}))
                return

        try:
            body = json.loads(raw or b"null")
        except (ValueError, RecursionError):
            # RecursionError: json's decoder recurses per nesting level, so deeply
            # nested input (still under MAX_BODY in byte size) can blow the stack
            # rather than raise a normal decode error - treat it the same way.
            self._send(400, "application/json", json.dumps({"error": "body must be valid JSON"}))
            return

        try:
            # who did it, for the records that keep one (update installs): the auth proxy's user header, or the
            # one built-in admin
            user = (self.headers.get("Remote-User") or "").strip()[:80] or ("admin" if self.auth else "")
            result = api.handle("POST", path, body, user=user)
        except Exception as error:
            self.log_error("unhandled error in POST %s: %r", path, error)
            self._send(500, "application/json", json.dumps({"error": "internal error"}))
            return

        if result is None:
            self._send(404, "application/json", json.dumps({"error": "not found"}))
        else:
            self._send(result[0], "application/json", json.dumps(result[1]))

    def _beats(self, settings, now):

        from lanxang.monitoring.heartbeat import _key, state, token

        if not settings.uptime.heartbeats:
            return []
        statuses, key = PostureStore().statuses(), _key()
        return [(hb, {"state": state(hb, last, now), "at": (last or {}).get("at")}, token(hb.name, key))
                for hb in settings.uptime.heartbeats
                for last in [(statuses.get(f"ping:{hb.name}") or {}).get("detail")]]

    def _ping(self, path):

        from lanxang.monitoring.heartbeat import find, ping
        from lanxang.posture.store import PostureStore

        parts = path[len("/ping/"):].split("/")
        failed = parts[1:] == ["fail"]
        beat = find(parts[0], load_config().uptime.heartbeats) if len(parts) in (1, 2) and (len(parts) == 1 or failed) \
            else None
        if beat is None:
            self._send(404, "text/plain; charset=utf-8", "no such heartbeat")
            return
        ping(PostureStore(), beat.name, utcnow(), failed=failed)
        self._send(200, "text/plain; charset=utf-8", "ok")

    def end_headers(self):
        # No other site may show these pages inside a frame (clickjacking: a hidden Approve button under a decoy).
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", "frame-ancestors 'none'")
        super().end_headers()

    def _send(self, status, content_type, body, headers=()):

        encoded = body.encode("utf-8")

        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(encoded)))
        for name, value in headers:
            self.send_header(name, value)
        self.end_headers()
        self.wfile.write(encoded)


def run_server(host="127.0.0.1", port=8420, auth=None, trusted_proxies=None):
    """
    Blocks until interrupted (Ctrl+C) - on-demand like every other
    Lanxang command, not a background/daemon process; the user starts
    it explicitly in a foreground terminal and stops it the same way.
    auth: a lanxang.web.auth.Auth to require sign-in, None when a proxy does it.
    """

    from lanxang.web import render

    render.SIGN_OUT = auth is not None
    handler = type("LanxangWebHandler", (LanxangWebHandler,),
                   {"auth": auth, "trusted_proxies": tuple(trusted_proxies or TRUSTED_PROXIES)})
    httpd = ThreadingHTTPServer((host, port), handler)

    try:
        httpd.serve_forever()
    finally:
        httpd.server_close()
