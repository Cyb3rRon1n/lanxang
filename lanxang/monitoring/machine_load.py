"""
How busy the Linux machines in updates.hosts are: CPU, memory and root disk, for their cards on Servers and for Trends.
Asked every scan over the same read-only key as the update status, only where the status script knows the word "now".
Saved as an event in the shape of a Proxmox scan's nodes, so the pages draw both the same way.
"""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

EVENT = "lanxang.machine.sample"
FRESH = timedelta(hours=1)               # an older reading isn't "now" any more: the card leaves it out


def parse(name, data):
    """The script's answer -> a node, or None without memory figures (every Linux machine has those)."""

    def number(key):
        value = data.get(key)
        return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0 else None

    if not isinstance(data, dict) or not number("maxmem") or number("mem") is None:
        return None
    node = {"name": name, "status": "online", "machine": True, "mem": number("mem"), "maxmem": number("maxmem")}
    if number("cpu") is not None:
        node["cpu"] = min(1.0, number("cpu"))
    if number("maxdisk"):
        node |= {"disk": number("disk"), "maxdisk": number("maxdisk")}
    return node


def run(settings, now, *, fetch=None, statuses=None, save=None):
    """Ask every machine once and save one sample. Returns its nodes; a machine that doesn't answer is left out."""

    from lanxang.events.event import LanxangEvent
    from lanxang.knowledge.store import KnowledgeStore
    from lanxang.updates import UpdateStore
    from lanxang.updates.collect import read_word

    if not settings.updates.enabled or not settings.updates.hosts:
        return []
    statuses = statuses if statuses is not None else UpdateStore().rows()
    # a Proxmox server's numbers already come with the Proxmox scan
    asked = [h for h in settings.updates.hosts if ((statuses.get(h.name) or {}).get("payload") or {}).get("now")
             and not (settings.proxmox.enabled and h.host == settings.proxmox.host)]

    def one(host):
        try:
            return parse(host.name, json.loads(fetch(host) if fetch else read_word(host, "now")))
        except Exception:                         # asleep or not reachable: no reading this time
            return None

    if not asked:
        return []
    with ThreadPoolExecutor(max_workers=8) as pool:
        nodes = [node for node in pool.map(one, asked) if node]
    payload = {"at": now.isoformat(timespec="seconds"), "nodes": nodes}
    (save or KnowledgeStore().save_event)(LanxangEvent(EVENT, "updates", payload, timestamp=now))
    return nodes


def latest(payload, now):
    """The nodes of the newest sample while it is fresh, by name in lower case."""

    try:
        if now - datetime.fromisoformat(payload["at"]) > FRESH:
            return {}
        return {node["name"].lower(): node for node in payload["nodes"]}
    except (KeyError, TypeError, ValueError):
        return {}


def without(events, names):
    """[(time, payload)] with the machines left out that already have their own card (this host, a Proxmox server)."""

    names = {str(name).lower() for name in names if name}
    return [(at, {"nodes": [n for n in payload.get("nodes") or [] if n["name"].lower() not in names]}) for at, payload in events]
