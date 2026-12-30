"""
The cabling map's content: what each box and cable says in the Simple and the Detailed look, and the same map as a
nested list for phones. Pure functions over a wiring snapshot; cabling_page.py puts the result on the page and its
script lays the boxes out and draws them.
"""

from collections import Counter

from lanxang.web.device_types import box_style, type_icon
from lanxang.web.icons import icon
from lanxang.web.render import _esc, plural
from lanxang.wiring import traffic


def speed_text(speed):

    if not speed:
        return "?"
    return f"{speed / 1000:g}G" if speed >= 1000 else f"{speed}M"


def usual_speed(links):
    """The speed most cables run at: the Simple look marks only the others."""

    speeds = Counter(link["speed"] for link in links if link["up"] and not link.get("standby") and link["speed"])
    return max(speeds, key=lambda speed: (speeds[speed], speed)) if speeds else 0


def _cable(a, b, links, usual):
    """One line on the map for all the cables between two boxes. text = Detailed, short = Simple ("" = as usual)."""

    active = [link for link in links if not link.get("standby")]
    up = [link for link in active if link["up"]]
    speeds = Counter(link["speed"] for link in up)
    text = " + ".join(f"{count} × {speed_text(speed)}" if count > 1 else speed_text(speed)
                      for speed, count in sorted(speeds.items(), reverse=True))
    lost = len(active) - len(up)
    down = (f"{lost} down" if up else "down") if lost else ""
    odd = "" if set(speeds) <= {usual} else text
    spare = len(active) < len(links)

    return {"a": a, "b": b, "text": " · ".join(filter(None, [" + ".join(filter(None, [text, "spare" if spare else ""])), down])),
            "short": " · ".join(filter(None, [odd, down])), "speed": max(speeds, default=0), "down": bool(active) and not up,
            "load": max((link.get("load") or 0 for link in links), default=0), "spare": spare, "wireless": False}


def cables(snapshot, usual):

    pairs = {}
    for link in snapshot["links"]:
        pairs.setdefault((link["a"], link["b"]), []).append(link)
    return ([_cable(a, b, links, usual) for (a, b), links in pairs.items()]
            + [{"a": ap["parent"], "b": ap["id"], "text": "Wi-Fi", "short": "", "speed": 0, "down": False, "load": 0,
                "spare": False, "wireless": True} for ap in snapshot.get("wireless") or []])


def _says(node, link, ports, powered):
    """The second line of a box in the Detailed look."""

    behind = len(node["behind"])
    if node["kind"] == "wan":
        return f'{traffic.text(link["bps"])} now' if link and link.get("bps") is not None else ""
    if node["kind"] == "ap":
        count = node.get("wifi") if node.get("wifi") is not None else behind or None
        return "Wi-Fi" + (f" · {plural(count, 'device')}" if count is not None else "")
    parts = [node.get("type") or "Device"]
    if ports:
        parts.append(f"{ports[0]} of {ports[1]} ports in use")
    if behind:
        parts.append(f"{behind} inside" if node["kind"] == "server" else f"{behind} behind")
    if powered:
        parts.append("PoE")
    return " · ".join(parts)


def _facts(node, names, into):
    """What a tap on a box shows: what it is, then each cable towards the internet."""

    out = [node.get("model") or node.get("type") or "Device", node.get("ip")]
    for link in into:
        ends = f'{names[link["a"]]} {link["a_port"]}'.strip() + (f' to {link["b_port"]}' if link["b_port"] else "")
        state = "spare" if link.get("standby") and link["up"] else speed_text(link["speed"]) if link["up"] else "down"
        rate = traffic.text(link["bps"]) + " now" if link.get("bps") is not None and link["up"] and not link.get("standby") else ""
        out.append(", ".join(filter(None, [ends, state, link.get("lag"), rate, link.get("patch")])))
    return [text for text in out if text]


def _ends(link):
    """'Port 4 \u21c4 eno1 \u00b7 1G' and the patch panel port, for one real cable: what to look for when plugging it in."""

    ends = " \u21c4 ".join(filter(None, [link["a_port"], link["b_port"]]))
    state = "down" if not link["up"] else speed_text(link["speed"]) + (" standby" if link.get("standby") else "")
    return " \u00b7 ".join(filter(None, [ends, state, link.get("patch"), link.get("lag")]))


def drawing(snapshot, ports=None, drives=None):
    """{"nodes", "cables", "links", "usual"}: cables has one line per pair of boxes, links every real cable. ports: {node id: (in use, all)} for boxes whose ports Lanxang reads; drives: {server
    name in lower case: link to its drives}."""

    usual = usual_speed(snapshot["links"])
    names = {node["id"]: node["name"] for node in snapshot["nodes"]}
    into, out_of = {}, {}
    for link in snapshot["links"]:
        into.setdefault(link["b"], []).append(link)
        out_of.setdefault(link["a"], link)
    poe = {(entry["device"], entry["port"]) for entry in snapshot.get("poe") or [] if entry.get("delivering")}

    nodes = []
    for node in snapshot["nodes"]:
        links = into.get(node["id"], [])
        powered = any((names[link["a"]], link["a_port"]) in poe for link in links)
        count = (node.get("wifi") if node.get("wifi") is not None else len(node["behind"])) if node["kind"] == "ap" else None
        nodes.append({"id": node["id"], "name": node["name"], "type": node.get("type") or "Device",
                      "group": node.get("group") or "other", **box_style(node), "count": count or "",
                      "says": _says(node, out_of.get(node["id"]), (ports or {}).get(node["id"]), powered),
                      "facts": _facts(node, names, links), "device_id": node.get("device_id"),
                      "ends": [_ends(link) for link in links],
                      "behind": len(node["behind"]), "drives": (drives or {}).get(node["name"].lower())})
    for ap in snapshot.get("wireless") or []:
        node = {"kind": "ap", "type": "Wi-Fi access point", "group": "network", "behind": [], **ap}
        names[ap["id"]] = ap["name"]
        nodes.append({"id": ap["id"], "name": ap["name"], "type": node["type"], "group": "network", **box_style(node),
                      "count": ap.get("wifi") or "", "says": _says(node, None, None, False),
                      "facts": [*_facts(node, names, []), f'joined over Wi-Fi to {names.get(ap["parent"], "another access point")}'],
                      "device_id": None, "ends": [], "behind": 0, "drives": None})

    lines = cables(snapshot, usual)
    links = [{"a": link["a"], "b": link["b"], "a_port": link["a_port"], "b_port": link["b_port"], "text": _ends(link),
              "speed": link["speed"], "load": link.get("load") or 0, "down": not link["up"],
              "standby": bool(link.get("standby")), "wireless": False} for link in snapshot["links"]]

    return {"nodes": nodes, "cables": lines, "links": links + [line for line in lines if line["wireless"]], "usual": usual}


def arrange(drawn, faces):
    """Put the boxes in the order the map draws them, left to right, the same in every look: what hangs off one box in
    the order of its ports, but a box with many more behind it last, so the small ones don't end up in between."""

    last = (999, 0)                                              # a port nobody has drawn
    nodes, below, has_parent = {node["id"]: node for node in drawn["nodes"]}, {}, set()
    for link in drawn["links"]:
        cells = [(cell["x"], cell["row"]) for cell in (faces.get(link["a"]) or {}).get("ports") or [] if cell["name"] == link.get("a_port")]
        spots = below.setdefault(link["a"], {})
        spots[link["b"]] = min([spots.get(link["b"], last), *cells])
        has_parent.add(link["b"])

    def size(node_id):                                       # it and everything behind it
        found, ahead = set(), [node_id]
        while ahead:
            box = ahead.pop()
            if box not in found:
                found.add(box)
                ahead.extend(below.get(box, {}))
        return len(found)

    order = []

    def visit(node_id):
        if node_id in order or node_id not in nodes:
            return
        order.append(node_id)
        spots = below.get(node_id, {})
        for b in sorted(spots, key=lambda b: (size(b) > 3, spots[b])):
            visit(b)

    for node_id in [*(i for i in nodes if i not in has_parent), *nodes]:
        visit(node_id)
    place = {node_id: i for i, node_id in enumerate(order)}
    drawn["nodes"] = [nodes[i] for i in order]
    for lines in (drawn["cables"], drawn["links"]):          # the phone's list follows the same order
        lines.sort(key=lambda line: (place.get(line["a"], 0), place.get(line["b"], 0)))
    return drawn


def tree(drawn):
    """The map as a nested list, for screens too narrow for the drawing. A box with two parents is listed once."""

    nodes, children, has_parent = {node["id"]: node for node in drawn["nodes"]}, {}, set()
    for cable in drawn["cables"]:
        children.setdefault(cable["a"], []).append(cable)
        has_parent.add(cable["b"])
    seen = set()

    def item(node_id, cable=None):
        if node_id in seen or node_id not in nodes:
            return ""
        seen.add(node_id)
        node = nodes[node_id]
        count = f'<span class="n s-only">{node["count"]}</span>' if node["count"] else ""
        marks = ""
        if cable:
            short = "Wi-Fi" if cable["wireless"] else cable["short"]
            state = " bad" if cable["down"] or cable["load"] >= traffic.HOT else " busy" if cable["load"] >= traffic.BUSY else ""
            marks = (f'<span class="v s-only{state}">{_esc(short)}</span>' if short else "") \
                + f'<span class="v d-only{"" if cable["wireless"] else " said"}{state}">{_esc(cable["text"])}</span>'
        inside = "".join(item(below["b"], below) for below in children.get(node_id, []))
        return (f'<li><button type="button" data-node="{_esc(node_id)}">{type_icon(node)}<span class="who">{_esc(node["name"])}{count}'
                f'<small class="d-only">{_esc(node["says"])}</small>'
                + "".join(f'<small class="p-only">{_esc(text)}</small>' for text in node["ends"]) + f'</span>{marks}</button>'
                + (f"<ul>{inside}</ul>" if inside else "") + "</li>")

    roots = [node_id for node_id in nodes if node_id not in has_parent]
    return '<ul class="map-tree">' + "".join(item(node_id) for node_id in [*roots, *nodes]) + "</ul>"


def key(drawn):
    """One line on how to read the map; only what is on it."""

    lines = drawn["cables"]
    said = [f'<span class="s-only">Cables are {speed_text(drawn["usual"])} unless marked.</span>' if drawn["usual"] else "",
            '<span class="p-only drawn">Filled = plugged in, empty = free, dashed square = SFP.</span>',
            '<span class="d-only">Dotted = spare cable.</span>' if any(c["spare"] for c in lines) else "",
            "Dashed = Wi-Fi." if any(c["wireless"] for c in lines) else "",
            '<span class="s-only">Number = devices on that Wi-Fi.</span>' if any(n["count"] for n in drawn["nodes"]) else "",
            "Orange = over half full, red = over 80%." if any(c["load"] >= traffic.BUSY for c in lines) else "",
            "Red dashes = down." if any(c["down"] for c in lines) else ""]
    return f'<p class="map-key">{icon("info")}{" ".join(filter(None, said))}</p>'
