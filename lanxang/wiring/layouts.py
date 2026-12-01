"""
Saved back-panel layouts for boxes without a cabling.yaml faceplate (servers, hand-listed boxes): the owner's
arrangement of a machine's ports, kept in the local settings under cabling.layouts. Pure apart from load/save.

A layout is {"name", "rows": [[item]], "extras": {id: {"label", "device_id"}}}; an item is a port name, "-" (a gap),
"sfp:<port>" or "extra:<id>" (a hand-added port the machine does not report).
"""

import re

from lanxang.config import local


PORT = re.compile(r"^[A-Za-z0-9._:/-]{1,40}$")

EXTRA_ID = re.compile(r"^[A-Za-z0-9_-]{1,40}$")

BOX_ID = re.compile(r"^(box:[a-z0-9-]{1,40}|upd:.{1,80})$")

MAX_ROWS, MAX_ITEMS, MAX_EXTRAS, MAX_LABEL = 8, 64, 64, 40


def _text(value, limit):

    return isinstance(value, str) and 0 < len(value.strip()) <= limit


def validate(box_id, layout, reported=()):
    """-> (clean layout, "") or (None, why). reported = the port names the machine reports: a hand-added port's
    label must differ from them and from the box's other hand-added ports, so no two ports share a cable end."""

    if not isinstance(box_id, str) or not BOX_ID.fullmatch(box_id):
        return None, "bad box id"

    if not isinstance(layout, dict):
        return None, "layout must be an object"

    name, rows, extras = layout.get("name"), layout.get("rows"), layout.get("extras") or {}

    if not _text(name, MAX_LABEL):
        return None, "name must be 1-40 characters"

    if not isinstance(rows, list) or len(rows) > MAX_ROWS:
        return None, f"rows must be a list of at most {MAX_ROWS}"

    if not isinstance(extras, dict) or len(extras) > MAX_EXTRAS:
        return None, f"extras must be an object of at most {MAX_EXTRAS}"

    clean_extras = {}

    for key, extra in extras.items():
        if not isinstance(key, str) or not EXTRA_ID.fullmatch(key) or not isinstance(extra, dict):
            return None, "bad extra id"
        label, device = extra.get("label"), extra.get("device_id") or ""
        if not _text(label, MAX_LABEL):
            return None, "extra label must be 1-40 characters"
        if not isinstance(device, str) or len(device) > 80:
            return None, "bad extra device"
        label = label.strip()
        if label in reported:
            return None, f"{label} is already a port of this machine"
        if any(other["label"] == label for other in clean_extras.values()):
            return None, f"two hand-added ports are called {label}"
        clean_extras[key] = {"label": label, "device_id": device}

    clean_rows, used = [], set()

    for row in rows:
        if not isinstance(row, list) or len(row) > MAX_ITEMS:
            return None, f"a row must be a list of at most {MAX_ITEMS} items"
        for item in row:
            if not isinstance(item, str):
                return None, "items must be text"
            if item == "-":
                continue
            if item in used:
                return None, f"{item[:40]} is placed twice"
            used.add(item)
            if item.startswith("extra:"):
                if item[6:] not in clean_extras:
                    return None, f"{item} has no entry in extras"
            elif not PORT.fullmatch(item[4:] if item.startswith("sfp:") else item):
                return None, f"bad port name {item[:40]!r}"
        clean_rows.append(list(row))

    clean_extras = {key: extra for key, extra in clean_extras.items() if f"extra:{key}" in used}   # unplaced = gone

    return {"name": name.strip(), "rows": clean_rows, "extras": clean_extras}, ""


def load():
    """{box_id: layout}; anything malformed is dropped, never raised."""

    try:
        saved = local.read_settings().get("cabling", {}).get("layouts", {})
        items = saved.items() if isinstance(saved, dict) else []
    except Exception:
        return {}

    out = {}

    for box_id, layout in items:
        clean, _ = validate(box_id, layout)
        if clean:
            out[box_id] = clean

    return out


def save(box_id, layout, replaces=None):
    """Replace the saved layout in one write (a plain merge would keep removed extras); replaces = a layout id
    dropped in the same write (an old machine name whose layout this one takes over)."""

    data = local.read_settings()
    cabling = data.get("cabling") if isinstance(data.get("cabling"), dict) else {}
    saved = cabling.get("layouts") if isinstance(cabling.get("layouts"), dict) else {}
    saved = {key: value for key, value in saved.items() if key != replaces}
    data["cabling"] = {**cabling, "layouts": {**saved, box_id: layout}}
    local.write_settings(data)


def delete(box_id):

    local.save_settings({"cabling": {"layouts": {box_id: None}}})


def new_box_id(name, existing):

    slug = re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-")[:30].strip("-") or "box"
    box_id, count = f"box:{slug}", 1

    while box_id in existing:
        count += 1
        box_id = f"box:{slug}-{count}"

    return box_id


def default_rows(ports):
    """One row: ports grouped by PCI device (bus minus the .function), ordered by bus, no-bus last."""

    groups = {}

    for port in ports:
        bus = port.get("bus")
        groups.setdefault(bus.rsplit(".", 1)[0] if bus else None, []).append(port["name"])

    keys = sorted(key for key in groups if key is not None) + ([None] if None in groups else [])
    row = []

    for key in keys:
        row += (["-"] if row else []) + sorted(groups[key])

    return [row] if row else []
