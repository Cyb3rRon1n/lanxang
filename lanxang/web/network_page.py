"""
/map - the Services page: what is reachable from the internet, what Lanxang
can't tell yet, what only from home, what runs in the background, and the
machines/devices behind it all. Plain server-rendered lanes (no canvas, nothing
to zoom). Pure renderers: server.py passes the latest topology, Traefik routes,
the device graph and the exposure evidence (lanxang.posture.exposure.evidence).
"""

import re

from lanxang.posture.exposure import count, evidence as no_evidence, most_exposed, ports_exposure, route_exposure
from lanxang.web.device_types import kind_chip
from lanxang.web.devices_pages import KIND_NAMES
from lanxang.web.icons import icon
from lanxang.web.render import _esc, ask_chips, plural, render_page, when

UNNAMED = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


NETWORK_CHIPS = ("What is reachable from the internet without a login in front?",
                 "Is anything exposed that should only be on the home network?",
                 "Which containers are down or unhealthy right now?",
                 "Explain how a visitor reaches Jellyfin from outside.")

NETWORK_STYLE = """
<style>
.nlane { border:1px dashed var(--lane); border-radius:12px; padding:12px 14px; margin-bottom:14px; background:color-mix(in srgb, var(--blue) 4%, transparent); }
.nlane > h2, .nlane > summary { margin:0 0 4px; font-size:.8125rem; font-weight:600; text-transform:uppercase; letter-spacing:.06em;
                                color:var(--muted); border:0; padding:0; cursor:default; }
.nlane > summary { cursor:pointer; }
.nlane .why { margin:0 0 10px; font-size:.8125rem; color:var(--muted); }
.nlane h3.sub { margin:14px 0 2px; font-size:.875rem; }
.svc { display:grid; grid-template-columns:repeat(auto-fill,minmax(230px,1fr)); gap:8px; }
.svc details { background:var(--surface2); border:1px solid var(--line2); border-radius:8px; padding:8px 10px; font-size:.875rem; }
.svc details[open] { border-color:var(--blue); }
.svc summary { display:flex; align-items:center; gap:8px; cursor:pointer; list-style:none; }
.svc summary::-webkit-details-marker { display:none; }
.svc .name { flex:1; min-width:0; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.svc dl { display:grid; grid-template-columns:auto 1fr; gap:3px 10px; margin:8px 0 0; font-size:.75rem; }
.svc dt { color:var(--muted); } .svc dd { margin:0; word-break:break-all; }
.badge { font-size:.6875rem; padding:1px 7px; border-radius:999px; border:1px solid var(--line); color:var(--muted); white-space:nowrap; }
.badge.auth { color:var(--ok-text); border-color:var(--ok-line); } .badge.own { color:var(--warn-text); border-color:var(--warn-line); }
.badge.vpn { color:var(--blue); border-color:var(--lane); }
.dot { width:9px; height:9px; border-radius:50%; background:var(--muted); display:inline-block; flex:none; }
.dot.ok { background:var(--green); } .dot.warn { background:var(--orange); } .dot.down { background:var(--red); }
.machines { display:grid; grid-template-columns:repeat(auto-fit,minmax(260px,1fr)); gap:10px; }
.machine { background:var(--surface); border:1px solid var(--line); border-radius:10px; padding:10px 12px; font-size:.875rem; }
.machine h3 { margin:0 0 6px; font-size:.875rem; display:flex; gap:8px; align-items:center; }
.machine ul, .tree ul { list-style:none; margin:0; padding:0; }
.machine li { display:flex; gap:8px; align-items:center; padding:2px 0; }
.tree ul ul { margin-left:18px; padding-left:10px; border-left:1px solid var(--line); }
.tree li { padding:3px 0; }
.tree .row { display:inline-flex; gap:8px; align-items:center; font-size:.875rem; }
.tree .kind { font-size:.75rem; color:var(--muted); } .tree .row .tchip { margin-left:.5em; }
</style>
"""


def _state(container):

    if container["status"] != "running":
        return "down"

    return "warn" if container.get("health") == "unhealthy" else "ok"


def classify(topology, routes, evidence=None):
    """
    Split this host's containers into internet / unknown / home / background:
    each container goes where its most exposed route or published port puts it
    (lanxang.posture.exposure); "home" only with evidence, background = no
    route and no published port.
    """

    evidence = evidence or no_evidence({})
    by_host = {}
    for route in routes or []:
        for host in route.get("hosts", []):
            by_host.setdefault(host, []).append(route)
    lanes = {"internet": [], "unknown": [], "home": [], "background": []}

    for network, members in ((topology or {}).get("docker") or {}).get("networks", {}).items():
        for c in members:
            mine = [r for h in c.get("public", []) for r in by_host.get(h, [])]
            item = {"name": c["name"], "state": _state(c), "health": c.get("health") or "", "status": c["status"],
                    "network": network, "vpn": network == "via gluetun", "hosts": c.get("public", []),
                    "ports": c.get("ports", []),
                    "protection": "authelia" if any(r.get("protection") == "authelia" for r in mine) else "own"}
            # a public host with no stored route (posture off or not run yet) is a route Lanxang knows nothing about
            reach = [route_exposure(r, evidence) for r in mine or ([{}] if c.get("public") else [])]
            if c.get("ports"):
                reach.append(ports_exposure(c["ports"], evidence))
            lanes[most_exposed(reach) or "background"].append(item)

    for items in lanes.values():
        items.sort(key=lambda item: (item["state"] == "ok", item["name"]))

    return lanes


def _service(item, lane, auth_name="Authelia"):

    badges = ""
    if lane in ("internet", "unknown"):
        badges += (f'<span class="badge auth">{_esc(auth_name or "login in front")}</span>' if item["protection"] == "authelia"
                   else '<span class="badge own">own login</span>' if item["hosts"]
                   else '<span class="badge own">open port</span>')
    if item["vpn"]:
        badges += '<span class="badge vpn">via VPN</span>'

    rows = [("Status", item["status"] + (f" ({item['health']})" if item["health"] else "")), ("Network", item["network"])]
    if item["hosts"]:
        rows.append(("Address", ", ".join(item["hosts"])))
    if item["ports"]:
        rows.append(("Ports", ", ".join(map(str, item["ports"]))))
    detail = "".join(f"<dt>{_esc(k)}</dt><dd>{_esc(v)}</dd>" for k, v in rows)
    link = (f'<dt></dt><dd><a href="https://{_esc(item["hosts"][0])}" target="_blank" rel="noopener">open</a></dd>'
            if item["hosts"] and lane in ("internet", "unknown") else "")

    return (f'<details><summary><span class="dot {item["state"]}"></span><span class="name">{_esc(item["name"])}</span>'
            f'{badges}</summary><dl>{detail}{link}</dl></details>')


def _tree(graph):
    """
    The device graph (lanxang.web.graph.build_graph) as a nested list: edges give
    the uplink tree from Internet, `parent` nests guests inside their host.
    """

    nodes = {n["data"]["id"]: n["data"] for n in (graph or {}).get("nodes", [])}
    kids = {}
    for e in (graph or {}).get("edges", []):
        kids.setdefault(e["data"]["source"], []).append(e["data"]["target"])
    for node_id, data in nodes.items():
        if data.get("parent"):
            kids.setdefault(data["parent"], []).append(node_id)

    seen = set()

    def item(node_id):
        if node_id in seen or node_id not in nodes:
            return ""
        seen.add(node_id)
        d = nodes[node_id]
        dot = {"seen": "ok", "quiet": "warn", "invisible": ""}.get(d.get("status", ""), "")
        label = _esc(d.get("label") or node_id)
        if d.get("device_id") is not None:
            label = f'<a href="/devices/{int(d["device_id"])}">{label}</a>'
        kind = kind_chip(d["kind"]) if d.get("kind") and d["kind"] != "other" else ""
        order = sorted(kids.get(node_id, []), key=lambda k: str(nodes.get(k, {}).get("label")))
        # devices nobody named yet (label is still a bare IP) fold into one line so the tree stays short
        unnamed = [k for k in order if UNNAMED.match(str(nodes.get(k, {}).get("label", ""))) and not kids.get(k)]
        children = "".join(item(k) for k in order if k not in unnamed)
        if unnamed:
            children += (f'<li><details><summary class="kind">{plural(len(unnamed), "unnamed device")} — name them on '
                         f'Devices</summary><ul>{"".join(item(k) for k in unnamed)}</ul></details></li>')
        return (f'<li><span class="row"><span class="dot {dot}"></span>{label}{kind}</span>'
                + (f"<ul>{children}</ul>" if children else "") + "</li>")

    roots = [n for n in nodes if n == "internet"] or [n for n in nodes if not nodes[n].get("parent")][:1]
    body = "".join(item(r) for r in roots)
    hidden = (graph or {}).get("hidden_wireless") or 0
    note = f'<p class="why">{plural(hidden, "wireless device")} hidden — see <a href="/devices">Devices</a>.</p>' if hidden else ""

    return f'<div class="tree"><ul>{body}</ul></div>{note}' if body else '<p class="muted">No devices yet.</p>'


def _maybe_why(evidence):
    if evidence["view"] == "off":
        return 'turn on <a href="/settings#internet">Internet view in Setup</a> to check from outside.'
    if evidence["view"] == "checked":
        return ("its entrypoint is on a port Lanxang can't tell (it knows web = 80 and websecure = 443); check your "
                "router's port forwards.")
    return {"none": "Internet view has no record of your address yet.",
            "failed": "Internet view's last check failed; it tries again within the hour.",
            "old-ip": "your public IP changed since Internet view last checked; it checks the new one soon."}[evidence["view"]]


def _home_why(evidence):
    if evidence["open_ports"] is not None:
        return _esc(f"Internet view didn't see its port open (checked {evidence['checked_at'] or 'recently'}).")
    return "the router's port forwards (UniFi console) have none for it."


GUEST_KINDS = {"qemu": "vm", "lxc": "lxc"}      # Proxmox guest type -> device kind, for KIND_NAMES


def auth_label(middleware):
    """The forward-auth middleware's name as people know it: Authelia only when it is Authelia."""
    return "Authelia" if "authelia" in str(middleware or "").lower() else ""


def render_network_page(topology, routes, graph, evidence=None, auth_name="authelia"):
    """auth_name: posture.auth_middleware, the middleware that counts as a login in front."""

    if not topology:
        body = '<p class="muted">No network snapshot yet — lanxang-scan refreshes it every 15 minutes (<code>lanxang map</code>).</p>'
        return render_page("Services", body, active="lan")

    evidence = evidence or no_evidence({})
    lanes = classify(topology, routes, evidence)
    auth = auth_label(auth_name)
    grid = lambda lane, items=None: '<div class="svc">' + "".join(
        _service(i, lane, auth) for i in (lanes[lane] if items is None else items)) + "</div>"
    guarded = [i for i in lanes["internet"] if i["protection"] == "authelia"]
    own = [i for i in lanes["internet"] if i["protection"] != "authelia"]
    routes_by = count(routes, evidence)
    down = sum(i["state"] != "ok" for items in lanes.values() for i in items)

    guests = [g for g in (topology.get("proxmox") or {}).get("guests", []) if not g.get("template")]
    guest_names = {g["name"] for g in guests}
    lan = [h for h in topology.get("lan", []) if h["name"] not in guest_names]   # a guest is listed once, under Proxmox
    total = sum(len(v) for v in lanes.values())
    machines = (
        f'<div class="machine"><h3><span class="dot ok"></span>{_esc(topology.get("host", "this host"))}</h3>'
        f'<p class="why">{plural(total, "container")}, {total - down} healthy — grouped above</p></div>'
        + ('<div class="machine"><h3>Proxmox guests</h3><ul>' + "".join(
            f'<li><span class="dot {"ok" if g["status"] == "running" else "down"}"></span>{_esc(g["name"])}'
            f' <span class="kind">{_esc(KIND_NAMES.get(GUEST_KINDS.get(g.get("type"), ""), g.get("type", "")))}</span></li>' for g in guests) + "</ul></div>" if guests else "")
        # not answering = "quiet", the orange "!" the device tree below uses for the same machine
        + ('<div class="machine"><h3>Other machines</h3><ul>' + "".join(
            f'<li><span class="dot {"ok" if h["reachable"] else "warn"}"></span>{_esc(h["name"])}'
            f' <span class="kind">{_esc(h.get("role") or h["address"])}</span></li>' for h in lan) + "</ul></div>" if lan else "")
    )

    # Only lanes and groups that have something get a heading; the empty ones share one muted line.
    none = []
    internet = ""
    gate = auth or "a login page"
    if guarded:
        internet += (f'<h3 class="sub">{icon("lock")}{"Behind " + auth if auth else "Login in front"} ({len(guarded)})</h3>'
                     f'<p class="why">{_esc(gate[0].upper() + gate[1:])} comes first — nobody reaches the app without '
                     'your account.</p>' + grid("internet", guarded))
    if own:
        internet += (f'<h3 class="sub">{icon("shield")}Own login only ({len(own)})</h3><p class="why">No login in front '
                     '(phone and TV apps often can\'t pass one) — the app\'s own login is the gate, and Lanxang still '
                     'watches.</p>' + grid("internet", own))
    lanes_html = ""
    if internet:
        lanes_html += ('<section class="nlane"><h2>' + icon("globe") + 'From the internet</h2><p class="why">Reachable from '
                       'the internet (through a tunnel or an open port on your router).</p>' + internet + "</section>")
    else:
        none.append("nothing seen reachable from the internet" if lanes["unknown"] else "nothing reachable from the internet")
    if lanes["unknown"]:
        lanes_html += ('<section class="nlane"><h2>' + icon("help") + 'Maybe from the internet</h2><p class="why">A web '
                       'route or port, but Lanxang can\'t tell yet whether it is reachable from outside — '
                       + _maybe_why(evidence) + '</p>'
                       + grid("unknown") + "</section>")
    if lanes["home"]:
        lanes_html += ('<section class="nlane"><h2>' + icon("home") + 'Home network only</h2><p class="why">A web page or '
                       'port, and ' + _home_why(evidence) + '</p>' + grid("home") + "</section>")
    else:
        none.append("nothing on the home network only")
    if lanes["background"]:
        lanes_html += ('<details class="nlane"><summary>' + icon("gear") + 'Background (' + str(len(lanes["background"]))
                       + ')</summary><p class="why">No web page — helpers like the VPN tunnel, CrowdSec and Recyclarr.</p>'
                       + grid("background") + "</details>")
    else:
        none.append("no background helpers")

    body = (
        NETWORK_STYLE + ask_chips(NETWORK_CHIPS)
        + '<p class="muted">' + (f'Snapshot from {when(topology["generated_at"])}. ' if topology.get("generated_at") else "")
        + 'Click a service for details.'
        + (f' <strong>{down} not healthy</strong> (listed first in each lane).' if down else "") + "</p>"
        + (f'<p class="muted none">{_esc(" · ".join(none).capitalize())}.</p>' if none else "")
        + (f'<p class="muted">{plural(routes_by["internet"], "route")} reachable from the internet'
           + (f', {routes_by["unknown"]} Lanxang can\'t tell yet' if routes_by["unknown"] else "")
           + '.</p>' if routes else "")
        + lanes_html
        + '<section class="nlane" id="machines"><h2>' + icon("server") + 'Machines</h2><div class="machines">' + machines + "</div></section>"
        + '<section class="nlane"><h2>' + icon("plug") + 'Devices by connection</h2>' + _tree(graph) + "</section>"
    )

    return render_page("Services", body, active="lan")
