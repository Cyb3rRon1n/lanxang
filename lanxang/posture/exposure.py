"""
Is a Traefik route reachable from the internet? One answer for Services, Home and the chat tool, built only from
evidence Lanxang already has (posture statuses):

  tunnel       the route's entrypoint name contains "tunnel"
  internet     Internet view (Shodan) saw the entrypoint's port open on the home's public IP
  forward      the router lists a port forward for that port (UniFi console or UPnP)
  inbound      the posture collector's last connection-table read had connections from public addresses to
               80/443 on this host (one read of what is open right now, not a history)

Lanxang does not read Traefik's static config, so an entrypoint's port comes from its name by convention
(web/http -> 80, websecure/https -> 443); any other name has an unknown port. A route with no entrypoints is on all of
them. "home" needs a checked Internet view that does not show the route's port: a quiet connection table or a
missing forward (UPnP lists only its own) proves nothing. Anything else is "unknown".
"""

import re

PORTS = {"web": 80, "http": 80, "websecure": 443, "https": 443}
WEB = {80, 443}


def _ports(external):
    """A forward's external port: 443, "443", "80,443" or "8000-8010" -> a set of ints."""

    found = set()
    for part in str(external or "").split(","):
        bounds = [int(n) for n in re.findall(r"\d+", part)[:2]]
        if bounds:
            found.update(range(bounds[0], bounds[-1] + 1))
    return found


def evidence(statuses):
    """What the posture statuses say about the outside: open ports (None = never checked), forwards, inbound."""

    view = (statuses.get("internet_view") or {}).get("detail") or {}
    forwards = (((statuses.get("ports") or {}).get("detail") or {}).get("forwards") or {}).get("open") or []
    inbound = statuses.get("inbound") or {}
    return {"open_ports": {p["port"] for p in view.get("ports") or []} if view.get("known") is True else None,
            "forwarded": {port for f in forwards for port in _ports(f.get("external"))},
            "inbound_public": int((inbound.get("detail") or {}).get("public") or 0) if inbound.get("ok") else 0}


def route_exposure(route, evidence):
    """"internet", "home" or "unknown" for one route (a lanxang.posture.collectors.traefik route dict)."""

    entrypoints = [str(e).split("@")[0].lower() for e in route.get("entrypoints") or []]
    if any("tunnel" in e for e in entrypoints):
        return "internet"

    ports = {PORTS.get(e) for e in entrypoints} if entrypoints else WEB | {None}
    known = ports - {None}
    open_ports = evidence["open_ports"]

    if known & evidence["forwarded"] or (evidence["inbound_public"] and known & WEB):
        return "internet"
    if open_ports is None:
        return "unknown"
    if known & open_ports:
        return "internet"
    if None in ports and open_ports:      # an entrypoint on a port Lanxang can't tell, and something is open
        return "unknown"
    return "home"


def count(routes, evidence):
    counts = {"internet": 0, "unknown": 0, "home": 0}
    for route in routes or []:
        counts[route_exposure(route, evidence)] += 1
    return counts
