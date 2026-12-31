"""
The inventory's JSON API for lanxang web: plain (status, payload) results,
so the HTTP layer (server.py) owns sockets and headers and this module
owns only routing, validation mapping and events. Writes go through
InventoryStore, and every successful one is published as an event, the
same persistence path as every other Lanxang state change.
"""

import re
import sys
from urllib.parse import unquote

import lanxang.web.chat as chat_module
from lanxang.config.local import Unreadable, config_name
from lanxang.config import load_config
from lanxang.core.application import application
from lanxang.devices.store import InventoryStore
from lanxang.events import LanxangEvent
from lanxang.intelligence.agent import LanxangAgent
from lanxang.intelligence.providers import get_provider
from lanxang.knowledge.queries import KnowledgeQueries
from lanxang.posture.model import WINDOWS, build_posture, node_details
from lanxang.posture.store import PostureStore
from lanxang.web.chat import ChatSessions, chat_turn, execute_step
from lanxang.web.graph import build_graph
from lanxang.clock import utcnow


DEVICE = re.compile(r"^/api/devices/(\d+)$")

MERGE = re.compile(r"^/api/devices/(\d+)/merge$")

SPLIT = re.compile(r"^/api/sightings/(\d+)/split$")

NOT_FOUND = (404, {"error": "not found"})

SESSIONS = ChatSessions()


class LiveStateError(Exception):
    """_environment() itself failed (Docker/Proxmox down) while re-grounding an approved action."""


def _agent():

    settings = load_config()

    return LanxangAgent(get_provider(settings.intelligence), settings)


def _environment():

    return LanxangAgent(None, load_config())._live_environment()


def _safe_environment():
    """Wraps _environment() so execute_step's caller can tell "state changed" apart from "couldn't check"."""

    try:
        return _environment()

    except Exception as error:
        raise LiveStateError(str(error)) from error


def _result(result, event_type, payload):

    if not result.get("found"):
        return NOT_FOUND

    if result.get("error"):
        return 400, {"error": result["error"]}

    try:
        application.runtime.events.publish(LanxangEvent(event_type=event_type, source="LanxangWeb", payload=payload))
    except Exception as error:
        # The store change already committed - a broken event listener shouldn't turn
        # a successful write into an error response the caller would wrongly retry.
        print(f"lanxang.web.api: event publish failed for {event_type}: {error!r}", file=sys.stderr)

    return 200, {"ok": True, **{key: value for key, value in result.items() if key != "found"}}


def _get(path, query=""):

    if path == "/api/advisor":
        from lanxang.web.advisor_page import get
        return get(query)

    if path in ("/api/updates/plan", "/api/updates/job", "/api/updates/add"):
        from lanxang.web.updates_page import get
        return get(path, query)

    if path == "/api/posture":
        params = dict(part.partition("=")[::2] for part in query.split("&") if part)
        window = unquote(params.get("window", "24h"))
        if window not in WINDOWS:
            return 400, {"error": "window must be one of: " + ", ".join(WINDOWS)}
        return 200, build_posture(PostureStore(), utcnow(), window)

    if path == "/api/posture/node":
        params = dict(part.partition("=")[::2] for part in query.split("&") if part)
        details = node_details(PostureStore(), unquote(params.get("id", "")), utcnow())
        return (200, details) if details else NOT_FOUND

    store = InventoryStore()

    if path == "/api/devices":
        return 200, store.devices()

    if path == "/api/triage":
        return 200, store.triage()

    if path == "/api/coverage":
        return 200, store.coverage()

    if path == "/api/graph":
        return 200, build_graph(store.devices(), KnowledgeQueries().latest_topology(),
                                include_ignored="ignored=1" in query.split("&"),
                                include_wireless="wireless=1" in query.split("&"))

    match = DEVICE.match(path)

    if match:
        device = store.device(int(match.group(1)))
        return (200, device) if device else NOT_FOUND

    return None


def _post(path, body):

    if path == "/api/posture/known":

        if not isinstance(body, dict):
            return 400, {"error": "expected a JSON object"}

        result = PostureStore().mark_known(body.get("source"), body.get("asn_key"), body.get("note", ""))

        if not result["ok"]:
            return 400, {"error": result["error"]}

        try:
            application.runtime.events.publish(LanxangEvent(event_type="lanxang.posture.marked_known", source="LanxangWeb",
                                                           payload={"source": body["source"], "asn_key": body["asn_key"]}))
        except Exception as error:
            print(f"lanxang.web.api: event publish failed for lanxang.posture.marked_known: {error!r}", file=sys.stderr)

        return 200, result

    if path == "/api/access/known":

        if not isinstance(body, dict) or not body.get("user") or not body.get("place_key"):
            return 400, {"error": "expected {user, place_key}"}

        from lanxang.access.store import AccessStore
        result = AccessStore().confirm_place(str(body["user"]), str(body["place_key"]))

        if not result["ok"]:
            return 400, {"error": result["error"]}

        try:
            application.runtime.events.publish(LanxangEvent(event_type="lanxang.access.place_confirmed", source="LanxangWeb",
                                                           payload={"user": body["user"], "place_key": body["place_key"]}))
        except Exception as error:
            print(f"lanxang.web.api: event publish failed for lanxang.access.place_confirmed: {error!r}", file=sys.stderr)

        return 200, result

    if path in ("/api/chat", "/api/actions/execute"):

        if not isinstance(body, dict):
            return 400, {"error": "expected a JSON object"}

        if path == "/api/chat":
            return chat_turn(SESSIONS, body.get("session"), body.get("message"), _agent, tools=body.get("tools", True))

        try:
            return execute_step(body.get("action"), _safe_environment, executor=chat_module.execute_action)

        except LiveStateError as error:
            return 503, {"error": f"could not check live state: {error}"}

    if not any(pattern.match(path) for pattern in (DEVICE, MERGE, SPLIT)):
        return None

    if not isinstance(body, dict):
        return 400, {"error": "expected a JSON object"}

    store = InventoryStore()
    match = DEVICE.match(path)

    if match:
        device_id = int(match.group(1))
        return _result(store.set_fields(device_id, body), "lanxang.devices.updated",
                       {"device_id": device_id, "fields": body})

    match = MERGE.match(path)

    if match:

        into = body.get("into")

        if isinstance(into, bool) or not isinstance(into, int):
            return 400, {"error": "into must be a device id"}

        device_id = int(match.group(1))
        return _result(store.merge(device_id, into), "lanxang.devices.merged", {"device_id": device_id, "into": into})

    sighting_id = int(SPLIT.match(path).group(1))

    return _result(store.split(sighting_id), "lanxang.devices.split", {"sighting_id": sighting_id})


def handle(method, path, body=None, user=""):

    try:
        return _handle(method, path, body, user)
    except Unreadable as error:             # a damaged settings file: say so instead of saving over it
        return 409, {"error": str(error)}
    except OverflowError:                   # an id too large for the database: nothing can have it
        return 404, {"error": "not found"}


def _handle(method, path, body, user):

    path, _, query = path.partition("?")

    if method == "GET":
        return _get(path, query)

    if method == "POST":
        if path == "/api/wiring/refresh":
            return _wiring_refresh()
        if path == "/api/updates/refresh":
            return _updates_refresh()
        if path in ("/api/updates/install", "/api/updates/cancel", "/api/updates/resolve", "/api/updates/add",
                    "/api/updates/note", "/api/updates/ha-allow", "/api/updates/window", "/api/updates/ready",
                    "/api/updates/restart-now"):
            from lanxang.web.updates_page import handle_post
            return handle_post(path, body, user)
        if path.startswith("/api/uptime/"):
            from lanxang.web.uptime_page import handle_post
            return handle_post(path, body) or (404, {"error": "not found"})
        if path.startswith("/api/alerts/"):
            from lanxang.web.alerts_page import handle_post
            return handle_post(path, body)
        if path.startswith("/api/advisor/"):
            from lanxang.web.advisor_page import handle_post
            return handle_post(path, body) or NOT_FOUND
        if path == "/api/servers/expected":
            from lanxang.knowledge.queries import KnowledgeQueries
            from lanxang.web.hosts_page import handle_expected
            return handle_expected(body, KnowledgeQueries().latest_topology())
        if path == "/api/drives/bays":
            from lanxang.knowledge.queries import KnowledgeQueries
            from lanxang.web.drives import handle_post
            from lanxang.monitoring.machine_drives import nodes
            scan = KnowledgeQueries().latest_event_payload("lanxang.proxmox.scan.completed") or {}
            return handle_post(body, (scan.get("nodes") or []) + nodes(PostureStore().statuses(), utcnow()))
        if path in ("/api/cabling/layout", "/api/cabling/layout/delete"):
            return _cabling_layout(path, body)
        if path.startswith("/api/settings/"):
            from lanxang.web.settings_page import handle_post
            return handle_post(path, body)
        return _post(path, body)

    return None


def _cabling_layout(path, body):
    """The Cabling page's back-panel editor: save one box's layout (box None = a new hand-made box) or delete it."""

    from lanxang.wiring import layouts
    from lanxang.wiring.cabling import load_cabling
    from lanxang.wiring.store import WiringStore

    if not isinstance(body, dict):
        return 400, {"error": "expected a JSON object"}

    saved, box = layouts.load(), body.get("box")

    if path.endswith("/delete"):
        if not isinstance(box, str) or box not in saved:
            return 400, {"error": "no saved layout for that box"}
        layouts.delete(box)
        return 200, {"ok": True, "box": box}

    latest = WiringStore().latest(1)
    servers = (latest[0]["raw"].get("servers") or {}) if latest else {}

    if box is not None and (not isinstance(box, str) or (box not in saved and box not in servers)):
        return 400, {"error": "unknown box"}

    raw = latest[0]["raw"] if latest else {}                 # a new name, or a rename, can't take another box's
    taken = [*(raw.get("switches") or {}), *(d.get("name") for d in (raw.get("unifi") or {}).get("devices") or []),
             *(s.get("name") for key, s in servers.items() if key != box),
             *(layout["name"] for key, layout in saved.items() if key != box)]
    wanted = body.get("name").strip().lower() if isinstance(body.get("name"), str) else None
    current = {str(name).strip().lower() for name in ((servers.get(box) or {}).get("name"), (saved.get(box) or {}).get("name"))
               if name} if box is not None else set()
    if wanted and wanted not in current and wanted in {str(name).strip().lower() for name in taken if name}:
        return 400, {"error": "a box with that name already exists"}
    if box is None:
        box = layouts.new_box_id(body.get("name"), {**saved, **servers})

    names = {name for name in (body.get("name"), (servers.get(box) or {}).get("name"), (saved.get(box) or {}).get("name"))
             if isinstance(name, str)}
    if names & set(load_cabling(load_config().wiring.cabling_file)["faceplates"]):
        return 409, {"error": "this box's panel is set in cabling.yaml"}

    reported = [port.get("name") for port in (servers.get(box) or {}).get("ports") or [] if not port.get("extra")]
    clean, why = layouts.validate(box, {key: body.get(key) for key in ("name", "rows", "extras")}, reported)

    if not clean:
        return 400, {"error": why}

    replaces = body.get("replaces")                # "Use the old layout": the old machine name's layout goes
    if replaces is not None and not (isinstance(replaces, str) and replaces.startswith("upd:") and replaces in saved
                                     and replaces not in servers and replaces != box):
        return 400, {"error": "replaces must be a saved layout of a machine no longer reported"}

    layouts.save(box, clean, replaces)

    return 200, {"ok": True, "box": box}


def _wiring_refresh():
    """The /cabling Refresh button: one synchronous wiring scan (seconds), same code as `lanxang wiring scan`."""

    from lanxang.wiring.scan import WiringBusy, run_scan
    from lanxang.wiring.store import WiringStore

    settings = load_config()

    if not settings.wiring.enabled:
        return 400, {"error": f"wiring is not enabled in {config_name()}"}

    try:
        result = run_scan(settings, WiringStore(), InventoryStore().devices())
    except WiringBusy:
        return 409, {"error": "a scan is already running"}

    snapshot = result["snapshot"]
    try:
        application.runtime.events.publish(LanxangEvent(
            event_type="lanxang.wiring.scanned", source="LanxangWeb",
            payload={"links": len(snapshot["links"]), "warnings": len(snapshot["warnings"]),
                     "sources": {name: source["ok"] for name, source in result["sources"].items()}}))
    except Exception as error:
        print(f"lanxang.web.api: event publish failed for lanxang.wiring.scanned: {error!r}", file=sys.stderr)

    return 200, {"ok": True, "taken_at": result["taken_at"].isoformat(), "sources": result["sources"]}


def _updates_refresh():
    """The Hosts page's Updates Refresh: one read-only check of every machine now, the same code as
    `lanxang updates check --force`."""

    from lanxang.updates import run

    settings = load_config()

    if not settings.updates.enabled:
        return 400, {"error": f"update status is not turned on in {config_name()} or on the Setup page"}

    rows = run(settings, utcnow(), force=True) or {}
    try:
        from lanxang.monitoring.machine_drives import run as drives_run
        drives_run(settings, PostureStore(), utcnow())
        from lanxang.monitoring.machine_load import run as load_run
        load_run(settings, utcnow())
    except Exception as error:                          # drives and readings never fail the refresh
        print(f"lanxang.web.api: reading the machines failed: {error!r}", file=sys.stderr)

    return 200, {"ok": True, "machines": len(rows), "failed": sorted(name for name, row in rows.items() if row["error"])}
