"""
Is a Traefik route reachable from the internet? One answer for Services, Home and the chat tool, built only from
evidence Lanxang already has (posture statuses):

  tunnel       the route's entrypoint name contains "tunnel"
  internet     Internet view (Shodan) saw the entrypoint's port open on the home's public IP
  forward      the router lists a port forward for that port (UniFi console or UPnP)
  inbound      the posture collector's last connection-table read had connections from public addresses to
               80/443 on this host (one read of what is open right now, not a history)

An Internet view answer counts only when its last lookup worked and was for the current public IP. Shodan checks
the IPv4 address only: a service reachable over global IPv6 gets no outside evidence here.

Lanxang does not read Traefik's static config, so an entrypoint's port comes from its name by convention
(web/http -> 80, websecure/https -> 443); any other name has an unknown port. A route with no entrypoints is on all of
them. "home" needs a checked Internet view that does not show the route's port: a quiet connection table or a
missing forward (UPnP lists only its own) proves nothing. Anything else is "unknown". A container's published host
ports (no route) may also be "home" when the UniFi console's full forward list (UPnP off) has nothing for them.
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
    """
    What the posture statuses say about the outside. open_ports: None unless Internet view has a current answer;
    view: why not ("off", "none" = no record of the address, "failed", "old-ip") or "checked"; forwarded / forward_to:
    the forwards' external / internal ports; forwards_complete: the list came from the UniFi console (UPnP lists only
    its own mappings); inbound_public: public connections to 80/443 in the last connection-table read.
    """

    view = (statuses.get("internet_view") or {}).get("detail") or {}
    current_ip = ((statuses.get("public_ip") or {}).get("detail") or {}).get("ip")
    state = ("off" if "internet_view" not in statuses else "failed" if view.get("ok") is False
             else "old-ip" if current_ip and view.get("ip") and view["ip"] != current_ip
             else "checked" if view.get("known") is True else "none")
    ports = (statuses.get("ports") or {}).get("detail") or {}
    forwards = (ports.get("forwards") or {}).get("open") or []
    inbound = statuses.get("inbound") or {}
    # Forwards are matched on port only: the forward's client (which LAN address gets it) is not checked, so a
    # forward to another machine on the same port also counts for this host.
    return {"open_ports": {p["port"] for p in view.get("ports") or []} if state == "checked" else None,
            "view": state, "checked_at": str(view.get("checked_at") or "")[:10],
            "forwarded": {port for f in forwards for port in _ports(f.get("external"))},
            "forward_to": {port for f in forwards for port in _ports(f.get("port"))},
            # complete only from the UniFi console with UPnP known off (UPnP can open ports the console doesn't list);
            # an empty {"open": []} is truthy here on purpose: the console answered with no forwards
            "forwards_complete": (ports.get("forwards_source") == "UniFi console" and ports.get("upnp") is False
                                  and bool(ports.get("forwards"))),
            "inbound_public": int((inbound.get("detail") or {}).get("public") or 0) if inbound.get("ok") else 0}


def route_exposure(route, evidence):
    """"internet", "home" or "unknown" for one route (a lanxang.posture.collectors.traefik route dict)."""

    entrypoints = [str(e).split("@")[0].lower() for e in route.get("entrypoints") or []]
    if any("tunnel" in e for e in entrypoints):
        return "internet"

    ports = {PORTS.get(e) for e in entrypoints} if entrypoints else WEB | {None}
    known = ports - {None}
    open_ports = evidence["open_ports"]

    # inbound counts don't split 80 from 443: public traffic on either marks web and websecure routes alike
    if known & evidence["forwarded"] or (evidence["inbound_public"] and known & WEB):
        return "internet"
    if open_ports is None:
        return "unknown"
    if known & open_ports:
        return "internet"
    if None in ports and open_ports:      # an entrypoint on a port Lanxang can't tell, and something is open
        return "unknown"
    return "home"


def ports_exposure(ports, evidence):
    """The same answer for a container's published host ports (no Traefik route)."""

    ports = set(ports or [])
    seen = (evidence["open_ports"] or set()) | evidence["forwarded"] | (WEB if evidence["inbound_public"] else set())
    if ports & seen:
        return "internet"
    if evidence["open_ports"] is not None:
        return "home"
    if evidence["forwards_complete"] and not ports & evidence["forward_to"]:
        return "home"
    return "unknown"


MOST_EXPOSED = ("internet", "unknown", "home")


def most_exposed(reaches):
    return next((r for r in MOST_EXPOSED if r in set(reaches)), None)


def count(routes, evidence):
    counts = {"internet": 0, "unknown": 0, "home": 0}
    for route in routes or []:
        counts[route_exposure(route, evidence)] += 1
    return counts
