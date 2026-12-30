"""
One wired-map pass: collect every source on its own, fall back to a failed
source's last good raw input (marked stale), build, save. Shared by
`lanxang wiring scan` and the web Refresh button; a module lock keeps two
clicks (or a click during a CLI run in the same process) from overlapping.
"""

import logging
import os
import threading
from datetime import timedelta

from lanxang.alerts import Text
from lanxang.wiring import WiringError, normalize_mac, traffic
from lanxang.wiring.build import build_wiring
from lanxang.wiring.cabling import load_cabling
from lanxang.wiring.health import alerts, assess, name_attached, poe_ports, where
from lanxang.wiring.snmp import collect_switch
from lanxang.wiring.unifi import fetch_unifi
from lanxang.clock import utcnow


log = logging.getLogger(__name__)
_LOCK = threading.Lock()


class WiringBusy(Exception):
    """A scan is already running."""


def servers_from_updates(rows, hosts=()):
    """Linux machines that reported their ports (Updates), shaped for build_wiring; the rest are left out."""

    addresses = {host.name: host.host for host in hosts}

    return {f"upd:{name}": {"name": name, "host": addresses.get(name, ""), "ports": row["payload"]["ports"]}
            for name, row in rows.items() if (row.get("payload") or {}).get("ports")}


def _servers(settings, store):

    try:                                           # optional data: the map never fails over it
        from lanxang.updates import UpdateStore
        return servers_from_updates(UpdateStore(getattr(store, "engine", None)).rows(), settings.updates.hosts)
    except Exception:
        log.debug("cabling map: update-status ports not read", exc_info=True)
        return {}


def hand_servers(layouts, devices, reported=()):
    """Hand-added ports linked to a known device, shaped like script ports (every MAC of the device names the
    port) so matching treats them alike. A device linked from two boxes is left out of both (ambiguous). An
    updates machine's layout counts only while that machine is reported (box id in `reported`)."""

    layouts = {box_id: layout for box_id, layout in layouts.items() if not box_id.startswith("upd:") or box_id in reported}
    inventory = {str(device.get("id")): device for device in devices}
    links = [extra.get("device_id") for layout in layouts.values() for extra in layout["extras"].values()]
    out = {}

    for box_id, layout in layouts.items():
        ports, placed = [], {item[6:] for row in layout["rows"] for item in row if item.startswith("extra:")}
        for extra_id, extra in layout["extras"].items():
            device = inventory.get(extra.get("device_id") or "")
            if extra_id not in placed or device is None or links.count(extra["device_id"]) > 1:
                continue
            macs = [normalize_mac(s.get("mac")) for s in device.get("sightings") or []]
            ports += [{"name": extra["label"], "mac": mac, "perm_mac": None, "speed": None, "up": None, "bus": None,
                       "master": None, "master_mac": None, "extra": extra_id}
                      for mac in dict.fromkeys(filter(None, macs))]
        if ports:
            out[box_id] = {"name": layout["name"], "host": "", "ports": ports}

    return out


def _with_hand_ports(servers, devices):
    """Script servers plus hand-made boxes; an updates machine's hand ports join its script ports. A saved updates
    layout no machine reports now (renamed, removed) adds nothing, and a MAC a script reported stays the script's."""

    try:                                           # optional data: the map never fails over it
        from lanxang.wiring import layouts
        hand = hand_servers(layouts.load(), devices, servers)
    except Exception:
        log.debug("cabling map: hand-added ports not read", exc_info=True)
        return servers

    reported = {port.get(key) for server in servers.values() for port in server.get("ports") or []
                for key in ("mac", "perm_mac", "master_mac")}

    for box_id, server in hand.items():
        server = {**server, "ports": [port for port in server["ports"] if port["mac"] not in reported]}
        if not server["ports"]:
            continue
        if box_id in servers:
            servers[box_id] = {**servers[box_id], "ports": servers[box_id]["ports"] + server["ports"]}
        else:
            servers[box_id] = server

    return servers


def _send(settings, text, send, store=None):

    from lanxang.alerts import allowed
    if not allowed(store, text):
        return

    from lanxang import notify

    if send:
        send(text)
    elif notify.configured(settings.notify):
        notify.send(settings.notify, text)


def _without_restarts(settings, store, snapshot, last_scan):
    """The health list without the dropped or slow links of machines Lanxang restarted since the last scan (or just
    before it: a restart takes a few minutes)."""

    from lanxang.updates.jobs import JobStore, restarts

    if not settings.updates.hosts:
        return snapshot["health"]
    hosts = [host for host, *_ in restarts(settings, last_scan - timedelta(minutes=15),
                                           JobStore(getattr(store, "engine", None)))]
    addresses, names = {h.host for h in hosts}, {h.name for h in hosts}
    names |= {node.get("name") for node in snapshot.get("nodes") or [] if node.get("ip") in addresses}

    return [i for i in snapshot["health"] if i["kind"] not in ("flap", "speed") or i.get("attached") not in names]


def run_scan(settings, store, devices, env=None, now=None, collect=collect_switch, fetch=fetch_unifi, send=None):

    if not _LOCK.acquire(blocking=False):
        raise WiringBusy()

    try:
        env = os.environ if env is None else env
        config = settings.wiring
        history = store.latest(config.keep_snapshots)
        previous = history[:1]
        old_raw = previous[0]["raw"] if previous else {"switches": {}, "unifi": None}
        raw = {"switches": {}, "unifi": None}
        sources = {}

        for switch in config.switches:
            try:
                raw["switches"][switch.name] = collect(switch, env, config.timeout)
                sources[switch.name] = {"ok": True, "error": "", "stale": False,
                                        "note": "weak privacy (DES)" if switch.priv == "des" else ""}
            except WiringError as error:
                old = (old_raw.get("switches") or {}).get(switch.name)
                if old:
                    raw["switches"][switch.name] = old
                sources[switch.name] = {"ok": False, "error": str(error), "stale": bool(old), "note": ""}

        if config.unifi.enabled:
            try:
                raw["unifi"] = fetch(config.unifi, env, config.timeout)
                sources["unifi"] = {"ok": True, "error": "", "stale": False, "note": ""}
            except WiringError as error:
                raw["unifi"] = old_raw.get("unifi")
                sources["unifi"] = {"ok": False, "error": str(error), "stale": raw["unifi"] is not None, "note": ""}
            if sources["unifi"]["ok"]:
                try:                               # UniFi's names and Wi-Fi details help identify devices
                    from lanxang.devices.store import InventoryStore
                    from lanxang.wiring.unifi import sightings
                    InventoryStore(getattr(store, "engine", None)).record_run("unifi", sightings(raw["unifi"]))
                except Exception:
                    pass                           # the map never fails over the device list

        raw["servers"] = _with_hand_ports(_servers(settings, store), devices)
        snapshot = build_wiring(list(raw["switches"].values()), raw["unifi"], devices,
                                load_cabling(config.cabling_file), servers=raw["servers"])

        # cable health: this scan's counters against the earlier scans (stale sources have nothing new)
        stale = {name for name, source in sources.items() if not source["ok"]}
        if "unifi" in stale:
            stale |= {d.get("name") for d in ((raw["unifi"] or {}).get("devices") or [])}
        snapshot["health"] = name_attached(assess(raw, [h["raw"] for h in history], stale), snapshot)
        if previous and stale:      # a switch not read this time keeps its open problems (no "healthy again", no re-alert)
            snapshot["health"] += [i for i in previous[0]["snapshot"].get("health") or [] if i["device"] in stale]
        if previous:
            snapshot["health"] = _without_restarts(settings, store, snapshot, previous[0]["taken_at"])
        snapshot["poe"] = poe_ports(raw)
        taken_at = now or utcnow()
        if previous:                                # per-port traffic since the last scan, for the map and graphs
            found = traffic.rates(raw, old_raw, (taken_at - previous[0]["taken_at"]).total_seconds(), stale)
            traffic.annotate(snapshot, found)
            if getattr(store, "engine", None) is not None:
                traffic.save(store.engine, found, taken_at)
        if previous:
            for text in alerts(previous[0]["snapshot"].get("health"), snapshot["health"]):
                _send(settings, text, send, store)
            before = set(previous[0]["snapshot"].get("loops") or [])
            for pair in sorted(set(snapshot["loops"]) - before):
                _send(settings, Text(f"**🔁 Possible network loop: {pair}**\n• more than one cable between them "
                                     "carries traffic\n\nSee Lanxang → Network → Cabling.", f"wiring:loop:{pair}"), send, store)
            for pair in sorted(before - set(snapshot["loops"])):
                _send(settings, Text(f"**✅ Resolved: loop between {pair}**\n• only one cable carries traffic now",
                                     f"wiring:loop:{pair}"), send, store)
        from lanxang.alerts import issue, report
        found = [issue(f"cable:{i['kind']}", f"{i['device']}:{i['port']}", f"{i['reason']}: {where(i)}",
                       i["detail"], "problem" if i["level"] == "bad" else "watch", "/cabling")
                 for i in snapshot["health"]]
        found += [issue("loop", pair, f"Possible network loop: {pair}",
                        "more than one cable between them carries traffic", href="/cabling")
                  for pair in snapshot["loops"]]
        found += [issue("source", name, f"Can't read {name}", source["error"], "watch", "/cabling")
                  for name, source in sources.items() if not source["ok"]]
        report("wiring", found, taken_at, store)
        store.save(snapshot, raw, sources, taken_at, keep=config.keep_snapshots)

        return {"taken_at": taken_at, "snapshot": snapshot, "sources": sources}

    finally:
        _LOCK.release()
