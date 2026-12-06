"""
How each device group looks: colour token, icon and legend name. The cabling map's boxes and legend and the Network
page's chips all read it, so a Computer is the same blue everywhere. Colour is never the only cue: every chip and box
also carries the type in words and an icon (high contrast, colour-blind readers).
"""

from lanxang.devices import KIND_GROUPS, KIND_NAMES
from lanxang.web.icons import PATHS, icon
from lanxang.web.render import _esc

# group: (legend name, colour token, icon) - the order is the legend's order
GROUPS = {"network": ("Network gear", "--t-net", "network"), "server": ("Server", "--t-server", "server"),
          "computer": ("Computer", "--t-pc", "laptop"), "media": ("Phone & TV", "--t-media", "tv"),
          "home": ("Smart home", "--t-home", "bulb"), "other": ("Other", "--t-other", "help")}

# a few types read better with their own icon than their group's
TYPE_ICONS = {"Wi-Fi access point": "wifi", "Internet": "globe", "Phone or tablet": "phone", "TV or streamer": "tv"}


def colour(group):

    return f"var({GROUPS.get(group, GROUPS['other'])[1]})"


def box_style(node):
    """What the cabling map draws a box with: its colour and the icon's SVG markup."""

    group = node.get("group") or "other"
    name = TYPE_ICONS.get(node.get("type"), GROUPS.get(group, GROUPS["other"])[2])
    return {"color": colour(group), "icon": PATHS.get(name, PATHS["help"])}


def chip(text, group, icon_name=None):

    name = icon_name or GROUPS.get(group, GROUPS["other"])[2]
    return f'<span class="tchip" style="--c:{colour(group)}">{icon(name)}{_esc(text)}</span>'


def kind_chip(kind):
    """The Network page's chip for an inventory kind."""

    group = KIND_GROUPS.get(kind, "other")
    return chip(KIND_NAMES.get(kind, kind), group, {"phone": "phone"}.get(kind))


def legend(nodes):
    """One toggle chip per group on the map, with how many boxes it has, in GROUPS order."""

    counts = {}
    for node in nodes:
        counts[node.get("group") or "other"] = counts.get(node.get("group") or "other", 0) + 1
    buttons = "".join(
        f'<button type="button" class="tchip" data-group="{key}" aria-pressed="false" style="--c:{colour(key)}" '
        f'title="Show only {_esc(name)}">{icon(glyph)}{_esc(name)} <b>{counts[key]}</b></button>'
        for key, (name, _, glyph) in GROUPS.items() if counts.get(key))
    return (f'<div class="type-legend" role="group" aria-label="Device types: click one to pick it out on the map">'
            f'{buttons}</div>' if buttons else "")


def type_icon(node):
    """A small icon in the box's group colour, for a device name in a table; screen readers hear its type."""

    group, kind = node.get("group") or "other", node.get("type") or "Device"
    name = TYPE_ICONS.get(kind, GROUPS.get(group, GROUPS["other"])[2])
    return (f'<span class="tico" style="--c:{colour(group)}" role="img" aria-label="{_esc(kind)}" title="{_esc(kind)}">'
            f'{icon(name)}</span>')


def behind_list(nodes):
    """Under the map: each box with devices behind it (an access point, an unmanaged switch, a server's guests),
    those devices as chips under their group's name, in legend order, linked to their inventory page. A box click
    opens its entry, so phones (no hover tooltip) can see them too."""

    order = list(GROUPS)
    sections = []
    for node in nodes:
        entries = node.get("behind_detail") or []
        if not entries:
            continue
        groups = {}
        for entry in sorted(entries, key=lambda e: e["name"].lower()):
            groups.setdefault(entry["group"] if entry["group"] in GROUPS else "other", []).append(entry)
        rows = "".join(
            f'<div class="bgroup"><span class="muted">{_esc(GROUPS[group][0])}</span> '
            + " ".join((f'<a href="/devices/{e["device_id"]}">' if e["device_id"] else "")
                       + chip(e["name"], group, TYPE_ICONS.get(e["type"]))
                       + ("</a>" if e["device_id"] else "") for e in groups[group]) + "</div>"
            for group in order if group in groups)
        sections.append(f'<details id="behind-{_esc(node["id"])}"><summary><b>{_esc(node["name"])}</b> · '
                        f'{len(entries)} behind</summary>{rows}</details>')
    return (f'<div class="behind-list"><h3>Behind the boxes</h3>{"".join(sections)}</div>' if sections else "")
