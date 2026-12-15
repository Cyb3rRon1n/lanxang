"""
Server-rendered pages for the device inventory: Triage, Devices, one device, Coverage.
Pure functions (data in, HTML out) like render.py. Every action is a button whose
data-* attributes say what to POST; ACTIONS_SCRIPT does the fetch and never puts
data into innerHTML.
"""

import json
from urllib.parse import quote, urlencode

from lanxang.devices import KIND_GROUPS
from lanxang.devices.store import CONNECTIONS, KIND_NAMES, KINDS, STATES
from lanxang.web.device_types import colour, kind_chip
from lanxang.web.icons import icon
from lanxang.wiring import wiring_node
from lanxang.web.render import section_tabs, ask_chips, ask_item, _esc, empty_state, investigate_link, plural, render_page, when


ACTIONS_SCRIPT = """
<script>
document.addEventListener("click", async (event) => {
  const button = event.target.closest("[data-post]");
  if (!button) return;
  const message = document.getElementById("msg");
  const body = JSON.parse(button.dataset.body || "{}");
  if (button.dataset.nameFrom) body.name = document.getElementById(button.dataset.nameFrom).value;
  if (button.dataset.kindFrom) body.kind = document.getElementById(button.dataset.kindFrom).value;
  if (button.dataset.intoFrom) body.into = parseInt(document.getElementById(button.dataset.intoFrom).value, 10);
  if (button.dataset.form) {
    const formEl = document.getElementById(button.dataset.form);
    const field = (name) => formEl.elements.namedItem(name);
    const original = JSON.parse(formEl.dataset.original || "{}");
    const fields = {name: field("name").value, kind: field("kind").value, state: field("state").value,
      notes: field("notes").value, important: field("important").checked,
      tags: field("tags").value.split(",").map((tag) => tag.trim()).filter(Boolean),
      connection: field("connection").value, uplink_id: field("uplink").value};
    for (const key of Object.keys(fields)) {
      const value = key === "tags" ? fields[key].join(",") : fields[key];
      const originalValue = key === "tags" ? (original[key] || []).join(",")
        : key === "uplink_id" ? String(original.uplink_id ?? "") : original[key];
      if (value === originalValue) delete fields[key];
    }
    if ("uplink_id" in fields) fields.uplink_id = fields.uplink_id === "" ? null : parseInt(fields.uplink_id, 10);
    if (Object.keys(fields).length === 0) { message.textContent = "Nothing changed."; return; }
    Object.assign(body, fields);
  }
  try {
    const response = await fetch(button.dataset.post, {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    const data = await response.json().catch(() => ({}));
    if (!response.ok) {
      const expired = response.status === 401 || response.status === 403 || response.redirected;
      message.textContent = data.error || ("Failed: " + response.status + (expired ? " (session expired? reload the page)" : ""));
      return;
    }
    if (button.dataset.after === "goto" && data.device_id) { location.href = "/devices/" + data.device_id; return; }
    const row = button.closest(".attn-row");
    if (row) { doneInPlace(row, button); return; }      // triage: no reload, so open lists stay open
    keepPlace();
    location.reload();
  } catch (error) { message.textContent = "Request failed: " + error; }
});
function doneInPlace(row, button) {
  const ignored = button.textContent.trim() === "Ignore";
  const typed = (row.querySelector("input[id^=name-]") || {}).value;
  const name = (ignored ? row.dataset.label : typed || row.dataset.label) || "the device";
  const more = row.closest("details");
  const note = document.createElement("div");
  note.className = "muted done-note";
  note.textContent = "\u2713 " + (ignored ? "Ignored " : "Saved ") + name.trim()
    + " — it moves to its group next time the page loads.";
  row.replaceWith(note);
  const heading = document.querySelector(".attn h2");
  if (heading) heading.textContent = heading.textContent.replace(/\\((\\d+)\\)/, (_, n) => "(" + Math.max(0, n - 1) + ")");
  if (more) {
    const left = more.querySelectorAll(".attn-row").length;
    more.querySelector("summary").textContent = left ? "Show " + left + " more" : "All handled";
  }
}
const PLACE = "lanxang-devices-place";
function keepPlace() {
  try { sessionStorage.setItem(PLACE, JSON.stringify({path: location.pathname, y: scrollY,
          open: [...document.querySelectorAll("details")].map((d) => d.open)})); } catch (error) {}
}
try {                                                    // after a reload: reopen the lists, scroll back
  const place = JSON.parse(sessionStorage.getItem(PLACE) || "null");
  sessionStorage.removeItem(PLACE);
  if (place && place.path === location.pathname) {
    document.querySelectorAll("details").forEach((d, i) => { if (place.open[i]) d.open = true; });
    scrollTo(0, place.y);
  }
} catch (error) {}
const filter = document.getElementById("filter");
if (filter) filter.addEventListener("input", () => {
  const needle = filter.value.toLowerCase();
  document.querySelectorAll("[data-row]").forEach((row) => {
    row.style.display = row.textContent.toLowerCase().includes(needle) ? "" : "none";
  });
});
</script>
"""


def _button(label, url, body=None, css="", **data):

    extra = "".join(f' data-{key.replace("_", "-")}="{_esc(value)}"' for key, value in data.items())

    return (f'<button class="{css}" data-post="{_esc(url)}" data-body="{_esc(json.dumps(body or {}))}"'
            f"{extra}>{_esc(label)}</button>")


def _when(iso, now=None):
    """'2026-11-17T01:33:24.388' -> '5 min ago' in the viewer's time (render.when); '-' when never."""

    return when(iso, now)


def _own_id(sighting):
    """The source's own ID for a sighting; blank when it is just the MAC again (the MAC column already shows it)."""

    from lanxang.wiring import normalize_mac
    own = sighting.get("external_id") or ""
    mac = normalize_mac(sighting.get("mac"))
    return "" if not own or (mac and normalize_mac(own) == mac) else _esc(own)


def _sources(device):

    return ", ".join(sorted({sighting["source"] for sighting in device["sightings"]}))


def device_tabs(current):
    return section_tabs(current)


def _page(title, body, tabs=None):

    return render_page(title, f'<p id="msg"></p>{body}{ACTIONS_SCRIPT}', active="devices", tabs=tabs)


def render_triage_page(triage, hints=None):

    if not triage["new"] and not triage["quiet"]:
        return _page("Triage", '<p class="muted">Nothing to triage — every device is known or ignored.</p>',
                      device_tabs("triage"))

    hints = hints or {}
    new_rows = "".join(
        f"<tr><td data-label=\"Name and clues\"><div class=\"attn-row\">{_name_and_kind(device, hints.get(device['id']))}"
        f"{_clues(device, hints.get(device['id']))}</div></td>"
        f"<td data-label=\"Seen by\">{_esc(_sources(device))}</td>"
        f"<td data-label=\"Last seen\">{_when(device['last_seen'])}</td><td><div class=\"actions\">"
        + _button("Keep", f"/api/devices/{device['id']}", {"state": "known"}, "primary", name_from=f"name-{device['id']}",
                  kind_from=f"kind-{device['id']}")
        + (_button(f"Merge into {device['suggested_merge_name']}", f"/api/devices/{device['id']}/merge",
                   {"into": device["suggested_merge_id"]}) if device.get("suggested_merge_name") else "")
        + _button("Ignore", f"/api/devices/{device['id']}", {"state": "ignored"})
        + f"<a href=\"/devices/{device['id']}\">details</a>" + _ask_device(device, hints.get(device['id'])) + "</div></td></tr>"
        for device in triage["new"]
    )

    quiet_rows = "".join(
        f"<tr><td data-label=\"Name\"><a href=\"/devices/{device['id']}\">{_esc(device['name'])}</a></td>"
        f"<td data-label=\"IP\">{_esc(device['ip'] or '-')}</td><td data-label=\"Last seen\">{_when(device['last_seen'])}</td><td>"
        + _button("Ignore", f"/api/devices/{device['id']}", {"state": "ignored"}) + _ask_device(device) + "</td></tr>"
        for device in triage["quiet"]
    )

    body = ""

    if new_rows:
        body += ("<div class=\"card\"><h2>New devices</h2><p class=\"muted\">Name it and Keep, merge it into "
                 "the device it duplicates, or Ignore it.</p><div class=\"table-wrap\"><table class=\"stack\"><thead><tr><th>name and clues</th>"
                 f"<th>seen by</th><th>last seen</th><th></th></tr></thead><tbody>{new_rows}</tbody></table></div></div>")

    if quiet_rows:
        body += ("<div class=\"card\"><h2>Gone quiet</h2><p class=\"muted\">Known devices no source has seen in "
                 "its last two runs.</p><div class=\"table-wrap\"><table class=\"stack\"><thead><tr><th>name</th><th>ip</th><th>last seen</th><th></th>"
                 f"</tr></thead><tbody>{quiet_rows}</tbody></table></div></div>")

    return _page("Triage", body, device_tabs("triage"))


DEVICES_CHIPS = ("Which devices are new or unknown on my network?", "Is anything on the LAN acting suspicious?",
                 "Which devices went quiet and might be offline?", "Help me name the unnamed devices.")

KIND_LABELS = {"server": ("server", "Servers"), "container-host": ("server", "Servers"), "vm": ("laptop", "Virtual machines"),
               "lxc": ("laptop", "Virtual machines"), "workstation": ("laptop", "Computers"), "phone": ("phone", "Phones & tablets"),
               "tv": ("tv", "TVs & streaming"), "iot": ("bulb", "Smart home"), "network": ("antenna", "Network gear"),
               "other": ("help", "Other")}


DEVICES_STYLE = """
<style>
.dsum { font-size:.9375rem; margin:0 0 14px; } .dsum b { font-weight:600; }
.dcard { background:var(--surface); border:1px solid var(--line); border-radius:14px; padding:14px 16px; margin-bottom:16px; }
.dcard.attn { border-color:var(--orange); background:var(--warn-bg); }
.dcard h2 { margin:0 0 10px; font-size:.9375rem; border:0; padding:0; }
.tiles { display:grid; grid-template-columns:repeat(auto-fill,minmax(220px,1fr)); gap:8px; }
.tile { display:flex; gap:8px; align-items:center; padding:8px 10px; border-radius:8px; background:var(--surface2);
        border:1px solid var(--line2); color:var(--text); text-decoration:none; font-size:.875rem; min-width:0; }
.tile:hover { border-color:var(--blue); text-decoration:none; }
.tile { border-left:4px solid var(--c, var(--line2)); }
.dcard.tgroup { border-left:4px solid var(--c); } .dcard.tgroup h2 .ic { color:var(--c); }
.tile .t { flex:1; min-width:0; } .tile .t div { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.tile .sub { font-size:.75rem; color:var(--muted); }
.ddot { width:9px; height:9px; border-radius:50%; flex:none; background:var(--muted); }
.ddot.seen { background:var(--green); } .ddot.quiet { background:var(--orange); }
.attn-row { display:flex; flex-wrap:wrap; gap:8px; align-items:center; padding:6px 0; border-top:1px solid var(--warn-line); }
.attn-row:first-of-type { border-top:0; } .attn-row input { width:180px; }
.attn-row select { max-width:170px; }
.clues { flex-basis:100%; margin:-2px 0 2px 18px; font-size:.8125rem; color:var(--muted); }
.clues b { color:var(--text); font-weight:600; }
</style>
"""


def _tile(device):

    sub = " \u00b7 ".join(x for x in (device["ip"], _sources(device)) if x)
    return (f'<a class="tile" data-row style="--c:{colour(KIND_GROUPS.get(device["kind"], "other"))}" '
            f'href="/devices/{device["id"]}"><span class="ddot {_esc(device["status"])}"></span>'
            f'<span class="t"><div>{_esc(device["name"])}</div><div class="sub">{_esc(sub or "-")}</div></span></a>')


def _ask_device(device, hint=None):
    """The per-device "Ask" button: a new device asks what it is, a quiet one why it went quiet, the rest for a summary."""

    name = device["name"] or device["ip"] or f"device {device['id']}"
    if device["state"] == "new":
        maker = ((hint or {}).get("clues") or {}).get("maker")
        detail = ", ".join(x for x in (device["ip"] if device["ip"] != name else "", maker) if x)
        question = f"What is {name}" + (f" ({detail})" if detail else "") + "? Is it safe?"
    elif device["status"] == "quiet":
        question = f"Why did {name} go quiet?"
    else:
        question = f"Tell me about {name}."
    return ask_item(question, name)


def _suggested(device, hint):
    """(name, kind) to fill in: the identify suggestion only where nobody has chosen yet - the name while it is still
    the IP, the kind while the name is unset and the kind is still "other". A choice someone made is never replaced."""

    hint = hint or {}
    unnamed = device["name"] in (device.get("ip"), "", None)
    name = hint.get("name") if unnamed and hint.get("name") else device["name"]
    kind = hint.get("kind") if unnamed and device["kind"] == "other" and hint.get("kind") else device["kind"]
    return name, kind


def _name_and_kind(device, hint):
    """The name box and kind picker, filled with the suggestion where nobody has chosen yet (_suggested)."""

    name, kind = _suggested(device, hint)
    options = "".join(f'<option value="{k}"{" selected" if k == kind else ""}>{_esc(KIND_NAMES.get(k, k))}</option>'
                      for k in KINDS)
    label = _esc(device["ip"] or device["name"])
    return (f'<input id="name-{device["id"]}" value="{_esc(name)}" aria-label="Name for {label}">'
            f'<select id="kind-{device["id"]}" aria-label="Kind of device for {label}">{options}</select>')


def _clues(device, hint, guess=True):
    """One muted line: what Lanxang knows that helps say what this device is (and, unless guess=False, its guess)."""

    parts = []
    found = (hint or {}).get("clues") or {}
    if guess and (hint or {}).get("kind") not in (None, "other", device["kind"]):
        parts.append(f'looks like {kind_chip(hint["kind"])}')
    if found.get("maker"):
        parts.append(f'made by <b>{_esc(found["maker"])}</b>')
    elif found.get("private"):
        parts.append("<b>private Wi-Fi address</b> (phones, tablets and laptops hide their maker this way)")
    said = " ".join(filter(None, (found.get("announced"), f'({found["model"]})' if found.get("model") else None)))
    if said:
        parts.append(f"says it is <b>{_esc(said)}</b>")
    if found.get("services"):
        parts.append("offers " + _esc(", ".join(found["services"][:4])))
    if found.get("unifi_name") and found["unifi_name"] != device["name"]:
        parts.append(f'UniFi calls it <b>{_esc(found["unifi_name"])}</b>')
    wifi = found.get("wifi") or {}
    if wifi:
        how = ", ".join(filter(None, (wifi.get("band"), f'{wifi["signal"]} dBm' if wifi.get("signal") else None)))
        parts.append("on Wi-Fi" + (f' <b>{_esc(wifi["ssid"])}</b>' if wifi.get("ssid") else "")
                     + (f' via {_esc(wifi["ap"])}' if wifi.get("ap") else "") + (f" ({_esc(how)})" if how else ""))
    if found.get("guest"):
        parts.append("<b>guest network</b>")
    if found.get("hostname") and found["hostname"] not in (device["name"], found.get("unifi_name")):
        parts.append(f'calls itself <b>{_esc(found["hostname"])}</b>')
    if found.get("place"):
        parts.append(f'on <b>{_esc(found["place"])}</b>')
    if found.get("ports"):
        parts.append("open: " + _esc(", ".join(found["ports"][:4])))
    parts.append(_esc(device["ip"] or "no IP"))
    first = min((s["first_seen"] for s in device["sightings"] if s.get("first_seen")), default=None)
    if first:
        parts.append(f"first seen {_when(first)}")
    return '<div class="clues">' + " \u00b7 ".join(parts) + "</div>"


def render_devices_page(devices, hints=None):
    """hints: lanxang.devices.identify.for_devices() - suggested names, kinds and clues for the new devices."""

    new = [d for d in devices if d["state"] == "new"]
    quiet = [d for d in devices if d["state"] == "known" and d["status"] == "quiet"]
    ignored = [d for d in devices if d["state"] == "ignored"]
    known = [d for d in devices if d["state"] == "known"]

    hints = hints or {}
    rows = "".join(
        f'<div class="attn-row" data-row data-label="{_esc(d["ip"] or d["name"])}"><span class="ddot {_esc(d["status"])}"></span>'
        + _name_and_kind(d, hints.get(d["id"]))
        + _button("Keep", f"/api/devices/{d['id']}", {"state": "known"}, "primary", name_from=f"name-{d['id']}",
                  kind_from=f"kind-{d['id']}")
        + _button("Ignore", f"/api/devices/{d['id']}", {"state": "ignored"})
        + f' <a href="/devices/{d["id"]}">details</a>' + _ask_device(d, hints.get(d["id"])) + _clues(d, hints.get(d["id"])) + '</div>' for d in new)
    rows += "".join(
        f'<div class="attn-row" data-row data-label="{_esc(d["name"])}"><span class="ddot quiet"></span><a href="/devices/{d["id"]}">{_esc(d["name"])}</a>'
        f'<span class="muted">gone quiet \u00b7 last seen {_when(d["last_seen"])}</span>'
        + _button("Ignore", f"/api/devices/{d['id']}", {"state": "ignored"}) + _ask_device(d) + "</div>" for d in quiet)
    shown = 8   # the rest fold so the page doesn't start with a wall of IPs
    row_list = rows.split('<div class="attn-row"')[1:]
    rows = "".join('<div class="attn-row"' + r for r in row_list[:shown])
    if len(row_list) > shown:
        rows += (f'<details><summary class="muted">Show {len(row_list) - shown} more</summary>'
                 + "".join('<div class="attn-row"' + r for r in row_list[shown:]) + "</details>")
    attention = (f'<section class="dcard attn"><h2>Needs attention ({len(new) + len(quiet)})</h2>'
                 f'<p class="muted">New: give it a name and Keep, or Ignore it. Quiet: known but not seen lately.</p>{rows}</section>'
                 if rows else '<p class="muted">\u2713 Nothing to triage — every device is named or ignored.</p>')

    groups = {}
    for d in known:
        groups.setdefault(KIND_LABELS.get(d["kind"], KIND_LABELS["other"]), []).append(d)
    grouped = "".join(f'<section class="dcard tgroup" style="--c:{colour(KIND_GROUPS.get(items[0]["kind"], "other"))}">'
                      f'<h2>{icon(label[0])}{_esc(label[1])} ({len(items)})</h2><div class="tiles">'
                      + "".join(_tile(d) for d in sorted(items, key=lambda d: d["name"].lower())) + "</div></section>"
                      for label, items in sorted(groups.items(), key=lambda kv: -len(kv[1])))
    hidden = (f'<details class="dcard"><summary>Ignored ({len(ignored)})</summary><div class="tiles" style="margin-top:10px">'
              + "".join(_tile(d) for d in ignored) + "</div></details>") if ignored else ""

    body = (DEVICES_STYLE + ask_chips(DEVICES_CHIPS)
            + f'<p class="dsum"><b>{len(devices)}</b> devices \u00b7 <b>{len(new)}</b> new \u00b7 <b>{len(quiet)}</b> quiet'
              f' \u00b7 <b>{len(ignored)}</b> ignored</p>'
            + attention
            + '<p><input id="filter" type="search" class="wide" placeholder="Filter by name, ip, source..." aria-label="Filter devices"></p>'
            + grouped + hidden)

    return _page(f"Devices ({len(devices)})", body, device_tabs("devices"))


def _options(values, selected, labels=None):
    """Options whose value is the stored word and whose text is its proper-case label."""

    return "".join(f'<option value="{_esc(value)}"{" selected" if value == selected else ""}>'
                   f'{_esc((labels or {}).get(value, value.capitalize()))}</option>' for value in values)


def _open_ports(ports):

    from lanxang.devices.ports import port_label

    if not ports:
        return ('<div class="card"><h2>Open ports</h2><p class="muted">Not checked yet. Lanxang checks open '
                'ports on online devices during each scan.</p></div>')
    items = "".join(f"<li>{_esc(port_label(port))}</li>" for port in ports["open"])

    return ('<div class="card"><h2>Open ports</h2>'
            + (f"<ul>{items}</ul>" if items else '<p class="muted">None of the common service ports answer.</p>')
            + f'<p class="muted">Last seen at {_esc(ports["ip"])}. A newly opened port sends an alert.</p></div>')


def _wired(node):
    """(model, href, button label) for this device's place on the Cabling page, or None."""

    if not node:
        return None
    box = node["id"].startswith(("s:", "u:"))          # switches/gateways/APs get a front panel there
    href = f"/cabling#fp-{quote(node['id'])}" if box else "/cabling"

    return node.get("model") or "", href, "View on front panel" if box else "Where it plugs in"


STATUS_NAMES = {"seen": ("ok", "Online"), "quiet": ("warn", "Gone quiet"), "invisible": ("muted", "Never seen")}

DEVICE_STYLE = """
<style>
.dhead { display:flex; flex-wrap:wrap; gap:12px 20px; align-items:center; justify-content:space-between; }
.dhead .facts { display:flex; flex-wrap:wrap; gap:6px 14px; align-items:center; font-size:.875rem; min-width:0; }
.dhead .model { flex-basis:100%; font-size:.8125rem; color:var(--muted); }
.mono { font-family:ui-monospace, "IBM Plex Mono", Menlo, monospace; font-size:.8125rem; }
.schip { display:inline-flex; align-items:center; gap:6px; padding:2px 10px; border-radius:999px; font-size:.8125rem;
         font-weight:600; border:1px solid var(--line2); color:var(--muted); }
.schip::before { content:""; width:8px; height:8px; border-radius:50%; background:currentColor; }
.schip.ok { color:var(--ok-text); border-color:var(--ok-line); } .schip.warn { color:var(--warn-text); border-color:var(--warn-line); background:var(--warn-bg); }
.dform { display:grid; grid-template-columns:repeat(2, minmax(0, 1fr)); gap:4px 24px; }
.dform .field > input, .dform .field > select, .dform textarea { width:100%; }
.dform .full { grid-column:1 / -1; }
.dform label.check { display:flex; gap:8px; align-items:center; color:var(--text); font-size:.875rem; margin-top:12px; }
.dform .hint { font-size:.75rem; color:var(--muted); }
.card > .clues { font-size:.8125rem; color:var(--muted); margin:0 0 12px; }
.dform .actions { margin-top:12px; }
@media (max-width: 700px) { .dform { grid-template-columns:1fr; } }
.danger-zone { border-color:var(--bad-line); }
.danger-zone h2 { color:var(--bad-text); border-color:var(--bad-line); }
.danger-zone .why { margin:0 0 10px; font-size:.875rem; }
.danger-zone select { min-width:0; flex:1 1 220px; max-width:22rem; }
.confirm { margin-top:12px; padding:12px 14px; border:1px solid var(--bad-line); border-radius:8px; background:var(--bad-bg); }
.confirm p { margin:0 0 10px; font-size:.875rem; }
.confirm .danger { background:var(--red); border-color:var(--red); color:var(--on-accent); font-weight:600; }
.danger-zone [hidden] { display:none; }   /* the shared button display would otherwise beat [hidden] */
</style>
"""

MERGE_SCRIPT = """
<script>
(() => {
  const pick = document.getElementById("merge-into"), ask = document.getElementById("merge-ask");
  const box = document.getElementById("merge-confirm");
  if (!pick) return;
  const close = () => { box.hidden = true; ask.hidden = false; };
  box.addEventListener("keydown", (event) => { if (event.key === "Escape") { close(); ask.focus(); } });
  pick.addEventListener("change", () => { ask.disabled = !pick.value; close(); });
  ask.addEventListener("click", () => {
    if (!pick.value) return;
    document.getElementById("merge-target").textContent = pick.options[pick.selectedIndex].text;
    box.hidden = false; ask.hidden = true;
    document.getElementById("merge-cancel").focus();     // the safe choice has focus, not "Yes, merge"
  });
  document.getElementById("merge-cancel").addEventListener("click", () => { close(); ask.focus(); });
})();
</script>
"""


def _facts(device, mac, status):
    """What the Investigate link carries about a device: what it is, its addresses and whether it is online."""

    return (f"Device seen by Lanxang: {device['name'] or device['ip']}",
            f"Kind: {KIND_NAMES.get(device['kind'], device['kind'])}",
            device["ip"] and f"IP: {device['ip']}", mac and f"MAC: {mac}",
            f"Status: {status}" + (", not named or confirmed yet" if device["state"] == "new" else ""))


def _status_header(device, wired):

    tone, word = STATUS_NAMES.get(device["status"], ("muted", device["status"]))
    mac = next((s["mac"] for s in device["sightings"] if s.get("mac")), None)
    seen = _when(device["last_seen"]) if device["last_seen"] else "never"
    facts = [f'<span class="schip {tone}">{_esc(word)}</span>',
             kind_chip(device["kind"]),
             f'<span class="mono">{_esc(device["ip"] or "no IP")}</span>']
    if mac:
        facts.append(f'<span class="mono">{_esc(mac)}</span>')
    facts.append(f'<span class="muted">last seen {seen}</span>')
    model, button = "", ""
    if wired:
        model = f'<div class="model">{_esc(wired[0])}</div>' if wired[0] else ""
        button = f'<a class="btn secondary" href="{_esc(wired[1])}">{_esc(wired[2])}</a>'

    return (f'<div class="card dhead"><div class="facts">{"".join(facts)}{model}</div>{button}{_ask_device(device)}'
            + investigate_link(_facts(device, mac, word), device["name"]) + "</div>")


def _choice(other, selected=False):
    """A device in a picker: its name and IP, so two "android-..." entries can be told apart."""
    label = other["name"] + (f" · {other['ip']}" if other.get("ip") and other["ip"] != other["name"] else "")
    return f'<option value="{other["id"]}"{" selected" if selected else ""}>{_esc(label)}</option>'


def render_device_page(device, devices, ports=None, wiring=None, suggestion=None, hint=None):
    """hint: identify.gather()'s entry for this device (new devices): suggested name and kind, and the clues."""

    # The form edits the stored value, which is "unknown" whenever the shown one is a guess.
    connection = "unknown" if device["connection_guessed"] else device["connection"]
    original = _esc(json.dumps({
        "name": device["name"], "kind": device["kind"], "state": device["state"],
        "tags": device["tags"], "notes": device["notes"], "important": device["important"],
        "connection": connection, "uplink_id": device["uplink_id"],
    }))

    def is_router(other):
        return any(sighting.get("source") == "lan" and (sighting.get("detail") or {}).get("gateway") is True
                   for sighting in other.get("sightings", []))

    by_name = sorted((other for other in devices if other["id"] != device["id"]), key=lambda d: str(d["name"]).lower())
    uplinks = "".join(_choice(other, other["id"] == device["uplink_id"]) for other in by_name
                      if other["kind"] in ("network", "server") or other["id"] == device["uplink_id"] or is_router(other))
    # the identify suggestion fills only what nobody has chosen (as on Devices); otherwise it is just shown
    name, kind = _suggested(device, hint)
    note = '<div class="hint">Suggested; Save to keep it</div>'
    hint_kind = (hint or {}).get("kind")
    kind_note = (note if kind != device["kind"] else
                 f'<div class="hint">Lanxang suggests: {kind_chip(hint_kind)}</div>'
                 if hint_kind and hint_kind != kind else "")
    guess = '<div class="hint">Guessed wireless</div>' if device["connection_guessed"] else ""

    def field(label, name, control, full=False):
        return (f'<div class="field{" full" if full else ""}"><label for="dev-{name}">{label}</label>{control}</div>')

    form = (
        f"<form id=\"edit\" class=\"dform\" data-original=\"{original}\" "
        "onsubmit=\"this.querySelector('[data-form]').click(); return false\">"
        + field("Name", "name", f"<input id=\"dev-name\" name=\"name\" value=\"{_esc(name)}\">{note if name != device['name'] else ''}")
        + field("Kind", "kind", f"<select id=\"dev-kind\" name=\"kind\">{_options(KINDS, kind, KIND_NAMES)}</select>"
                + kind_note)
        + field("State", "state", f"<select id=\"dev-state\" name=\"state\">{_options(STATES, device['state'])}</select>")
        + field("Connection", "connection",
                f"<select id=\"dev-connection\" name=\"connection\">{_options(CONNECTIONS, connection)}</select>{guess}")
        + field("Connected to", "uplink", "<select id=\"dev-uplink\" name=\"uplink\">"
                f"<option value=\"\"{'' if device['uplink_id'] is not None else ' selected'}>Router / not set</option>{uplinks}</select>")
        + field("Tags (comma separated)", "tags",
                f"<input id=\"dev-tags\" name=\"tags\" value=\"{_esc(', '.join(device['tags']))}\">")
        + field("Notes", "notes", f"<textarea id=\"dev-notes\" name=\"notes\">{_esc(device['notes'])}</textarea>", full=True)
        + f"<label class=\"check full\"><input type=\"checkbox\" name=\"important\"{' checked' if device['important'] else ''}> "
        "Important: alert me when it goes quiet</label><div class=\"actions full\">"
        + _button("Save", f"/api/devices/{device['id']}", {}, "primary", form="edit")
        + "</div></form>"
    )

    several = len(device["sightings"]) > 1
    ids = any(_own_id(sighting) for sighting in device["sightings"])   # no ID column when every ID is just the MAC
    sighting_rows = "".join(
        f"<tr><td data-label=\"Source\">{_esc(sighting['source'])}</td>" + (f"<td data-label=\"ID\">{_own_id(sighting)}</td>" if ids else "") +
        f"<td data-label=\"IP\">{_esc(sighting['ip'] or '-')}</td><td data-label=\"MAC\">{_esc(sighting['mac'] or '-')}</td>"
        f"<td data-label=\"Hostname\">{_esc(sighting['hostname'] or '-')}</td><td data-label=\"Last seen\">{_when(sighting['last_seen'])}</td><td>"
        + (_button("Split out", f"/api/sightings/{sighting['id']}/split", {}, "sm", after="goto") if several else "")
        + "</td></tr>"
        for sighting in device["sightings"]
    )

    # likely the same device first: Triage's merge suggestion, either way round
    same = [other for other in by_name if device["id"] == other.get("suggested_merge_id")
            or other["id"] == device.get("suggested_merge_id")]
    others = (('<optgroup label="Likely the same device">' + "".join(map(_choice, same)) + "</optgroup>"
               + '<optgroup label="All devices">' if same else "")
              + "".join(_choice(other) for other in by_name if other not in same) + ("</optgroup>" if same else ""))
    # Merge deletes this device, so: nothing chosen at first, and an in-page "are you sure" (no browser dialogs).
    danger = (
        '<section class="card danger-zone"><h2>Danger zone</h2>'
        '<p class="why"><b>Merge into another device.</b> <span class="muted">Every sighting and queued alert moves to '
        'the device you choose, and this page goes away. Split out a sighting to undo it.</span></p>'
        '<div class="actions"><select id="merge-into" aria-label="Device to merge into">'
        f'<option value="" selected disabled>Choose a device\u2026</option>{others}</select>'
        '<button type="button" class="danger" id="merge-ask" disabled>Merge\u2026</button></div>'
        f'<div class="confirm" id="merge-confirm" role="group" aria-label="Confirm merge" hidden>'
        f'<p id="merge-q">Merge <b>{_esc(device["name"])}</b> into <b id="merge-target"></b>? This device is removed.</p>'
        '<div class="actions">'
        + _button("Yes, merge", f"/api/devices/{device['id']}/merge", {}, "danger", into_from="merge-into", after="goto")
        + '<button type="button" id="merge-cancel">Cancel</button></div></div></section>' + MERGE_SCRIPT
    ) if others else ""

    body = (
        DEVICE_STYLE + _status_header(device, _wired(wiring_node(device, wiring))) + _login_hint(suggestion)
        + f"<div class=\"card\"><h2>Details</h2>{_clues(device, hint, guess=False) if hint else ''}{form}</div>"
        + _open_ports(ports) +
        "<div class=\"card\"><h2>Where Lanxang saw it</h2><div class=\"table-wrap\"><table class=\"stack\"><thead><tr><th>Source</th>"
        + ("<th>ID</th>" if ids else "") + "<th>IP</th>"
        f"<th>MAC</th><th>Hostname</th><th>Last seen</th><th></th></tr></thead><tbody>{sighting_rows}</tbody></table></div></div>"
        + danger
    )

    return _page(device["name"], body)


def _login_hint(suggestion):

    if not suggestion:
        return ""
    query = urlencode({"add": suggestion["ip"], "name": suggestion["suggested_name"] or ""})

    return (f'<div class="card"><h2>Could show its ports</h2><p>This looks like a managed switch or router '
            f'({_esc("; ".join(suggestion["why"]))}). With a read-only SNMPv3 login Lanxang can draw every port. '
            f'<a href="/settings?{query}#switches">Add it on the Setup tab \u2192</a></p></div>')


SOURCE_NAMES = {"lan": "LAN scan", "unifi": "UniFi", "proxmox": "Proxmox", "snmp": "Switches (SNMP)"}
SETUP_CARDS = {"unifi": "unifi", "proxmox": "proxmox", "snmp": "switches"}     # source -> its card on /settings

COVERAGE_STYLE = """
<style>
.cov-head .hero-title b { font-size:1.5rem; color:var(--green); margin-right:4px; }
.cov-head.attention .hero-title b { color:var(--orange); }
.srcs { display:grid; grid-template-columns:repeat(auto-fit, minmax(200px, 1fr)); gap:12px; margin:0 0 16px; }
.src { padding:12px 14px; background:var(--surface); border:1px solid var(--line); border-radius:10px; min-width:0; }
.src.warn { border-color:var(--warn-line); }
.src p { margin:2px 0 0; font-size:.8125rem; overflow-wrap:anywhere; }
.src .pill { display:inline-block; margin-left:6px; padding:1px 8px; border-radius:999px; font-size:.75rem; font-weight:600;
             color:var(--ok-text); border:1px solid var(--ok-line); }
.src.warn .pill { color:var(--warn-text); border-color:var(--warn-line); background:var(--warn-bg); }
.src .err { color:var(--warn-text); }
</style>
"""


def source_name(source):

    return SOURCE_NAMES.get(source, source.replace("_", " ").title())


def _source_card(latest, runs, now, display):
    """One source: name, a status pill in words (failing / N bad days / no runs this week / ok), the latest run's
    device count and time, the error when the latest run failed, and the 7-day strip."""

    from lanxang import clock
    from lanxang.web.blocks import day_strip
    from lanxang.web.home_page import day_states

    days = day_states([[(clock.parse(run["started_at"]), run["ok"]) for run in runs]], 1, now, display=display)
    bad = days.count("bad")

    if not latest["ok"]:
        pill = "failing"
    elif bad:
        pill = plural(bad, "bad day")
    elif days.count("none") == len(days):
        pill = "no runs this week"
    else:
        pill = "ok"

    error = f'<p class="err">{_esc(latest["error"] or "the last run failed")}</p>' if not latest["ok"] else ""
    if bad and latest["ok"]:            # recovered, but say why the bad days were bad
        failed = next((run for run in reversed(runs) if not run["ok"]), None)
        if failed:
            error = (f'<p class="err">last failed {_when(failed["started_at"])}: '
                     f'{_esc(failed["error"] or "no reason recorded")}</p>')
    card = SETUP_CARDS.get(latest["source"])
    if error and card:
        error += f'<p><a href="/settings#{card}">Check {_esc(source_name(latest["source"]))} in Setup</a></p>'

    return (f'<article class="src {"" if pill == "ok" else "warn"}"><b>{_esc(source_name(latest["source"]))}</b>'
            f'<span class="pill">{_esc(pill)}</span>'
            f'<p class="muted">{_esc(plural(latest["seen_count"], "device"))} · last ran {_when(latest["last_run"])}</p>'
            f'{error}{day_strip(days)}</article>')


def _coverage_head(coverage):

    total, multi, counted = coverage["total"], coverage["multi"], coverage["counted"]
    seen = multi + len(coverage["single_source"])            # devices a counted source sees
    failing = [source_name(source["source"]) for source in coverage["sources"] if not source["ok"]]

    if counted and not seen:
        title, sub, state = "No devices found yet", "they appear here after a scan sees them", "unknown"
    elif len(counted) == 1:
        title = (f"All {seen} devices come" if seen != 1 else "The one device comes") + \
            f" from one source ({_esc(source_name(counted[0]))})"
        sub, state = "if it fails, nothing else will notice them", "attention"
    elif not counted:
        title, sub, state = "No source has worked in the last 7 days", "so nothing here is current", "unknown"
    else:
        title = f"<b>{multi} of {total}</b> {'device is' if total == 1 else 'devices are'} seen by two or more sources"
        sub, state = "so one source failing won't hide them", "ok" if multi == total else "attention"

    if failing and state != "unknown":                       # a failing source never sits under an all-clear
        sub = f"{' and '.join(failing)} {'is' if len(failing) == 1 else 'are'} failing, so some devices may be missing"
        state = "attention"

    ring = {"ok": icon("check"), "attention": icon("search"), "unknown": "?"}[state]

    return (f'<section class="hero cov-head {state}"><span class="ring">{ring}</span>'
            f'<div><p class="hero-title">{title}</p><p class="muted">{_esc(sub)}</p></div></section>')


def _coverage_rows(coverage, setup):

    from lanxang.web.blocks import check_row

    rows = []
    single, unknown, off_map = coverage["single_source"], coverage["unknown_connection"], coverage["off_map"]
    snmp = setup.get("snmp") or "snmp" in coverage["counted"]

    if len(coverage["counted"]) == 1:
        rows.append(check_row("plug", "Add another source",
                              "UniFi, Proxmox or a switch (SNMP) can see devices too; with two, one failing won't hide them",
                              ("Set up", "/settings")))
    elif single:
        names = ", ".join(device["name"] for device in single[:3]) + (f" and {len(single) - 3} more" if len(single) > 3 else "")
        rows.append(check_row("search", f"{plural(len(single), 'device')} {'relies' if len(single) == 1 else 'rely'} on one source",
                              names, ("See them", "/devices")))

    if not snmp and unknown:
        rows.append(check_row("plug", "Add your switch (SNMP)",
                              f"{plural(unknown, 'device')} {'has' if unknown == 1 else 'have'} an unknown connection",
                              ("Set up", "/settings")))
    elif snmp and unknown:
        rows.append(check_row("plug", f"{plural(unknown, 'device')} {'has' if unknown == 1 else 'have'} an unknown connection",
                              "the switch doesn't say which port they are on", ("Review", "/devices")))

    if setup.get("cabling") and off_map:                    # None without a wiring snapshot: no row
        rows.append(check_row("network", f"{plural(off_map, 'device')} {'isn' if off_map == 1 else 'aren'}'t on the cabling map",
                              "", ("Review", "/cabling")))

    invisible, quiet = len(coverage["invisible"]), len(coverage["quiet"])
    rows.append(check_row("check", "Every known device has been seen", state="done") if not invisible else
                check_row("help", f"{plural(invisible, 'known device')} {'has' if invisible == 1 else 'have'} never been seen",
                          "in your config, but no scan has found it", ("Triage", "/triage")))
    rows.append(check_row("check", "No device has gone quiet", state="done") if not quiet else
                check_row("alert", f"{plural(quiet, 'device')} {'has' if quiet == 1 else 'have'} gone quiet",
                          "seen before, not by the latest scans", ("Triage", "/triage")))

    return f'<section class="card"><h2>Ways to see more</h2>{"".join(rows)}</section>'


def render_coverage_page(coverage, setup=None, display=None):
    """
    Can you trust the device list? The headline (how many devices two or more sources see), one card per source
    with its week, and a checklist of ways to see more. setup: {"snmp": bool, "cabling": bool} from the config;
    display: the display settings for the strips' days (the viewer's zone with time_zone "browser").
    """

    from lanxang.clock import utcnow
    from lanxang.web.home_page import home_display

    display = display or home_display()
    now = utcnow()
    runs = coverage.get("runs") or {}

    if not coverage["sources"]:
        return _page("Coverage", empty_state("refresh", "No scans yet", "Each source appears here after its first scan, "
                                             "which runs within a few minutes of starting."), device_tabs("coverage"))

    cards = "".join(_source_card(source, runs.get(source["source"], []), now, display) for source in coverage["sources"])
    body = (
        COVERAGE_STYLE + _coverage_head(coverage)
        + f'<section aria-label="Sources"><div class="srcs">{cards}</div>'
        "<p class=\"muted\">A failed run never makes devices look quiet — they keep their last status.</p></section>"
        + _coverage_rows(coverage, setup or {})
    )

    return _page("Coverage", body, device_tabs("coverage"))
