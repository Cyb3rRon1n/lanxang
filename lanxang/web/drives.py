"""
The drives picture on the Servers page: a server's bays as a dark frame with one tile per drive, its pools above it and
the picked drive beside it. Which bay a drive sits in is something no server reports, so tiles show serial numbers until
the owner puts them in order once; the order is kept in the local settings under drives.bays.
"""

import json
import re

from lanxang.config import local
from lanxang.web.icons import icon
from lanxang.web.render import _esc, plural


COLOURS = ("--purple", "--teal", "--t-pc", "--t-media", "--t-home")

MAX_BAYS, MAX_COLUMNS = 96, 24


def key(disk):

    return str(disk.get("serial") or disk.get("dev") or "")


def slug(name):

    return "drives-" + (re.sub(r"[^a-z0-9]+", "-", str(name).lower()).strip("-") or "server")


def size(value):
    """'2 TB' as on the label: cut to one decimal, not rounded up (a 2050 GB drive is sold as 2 TB)."""

    if not value:
        return ""
    unit, name = (1e12, "TB") if value >= 1e12 else (1e9, "GB")
    return f"{int(value / unit * 10) / 10:g} {name}" if unit == 1e12 else f"{value / unit:.0f} {name}"


# --- the saved order ---

def load_bays():
    """{node: {"order": [drive key or ""], "columns": n}}; anything malformed is dropped, never raised."""

    try:
        saved = local.read_settings()["drives"]["bays"].items()
    except Exception:
        return {}
    out = {}
    for node, layout in saved:
        clean, _ = validate(layout)
        if clean:
            out[node] = clean
    return out


def validate(layout, known=None):
    """-> (clean layout, "") or (None, why). known = the keys of the drives the server reports."""

    if not isinstance(layout, dict):
        return None, "expected an object"
    order, columns = layout.get("order"), layout.get("columns")
    if not isinstance(columns, int) or isinstance(columns, bool) or not 1 <= columns <= MAX_COLUMNS:
        return None, f"bays per row must be 1-{MAX_COLUMNS}"
    if not isinstance(order, list) or not 0 < len(order) <= MAX_BAYS or not all(isinstance(k, str) and len(k) <= 80 for k in order):
        return None, f"order must be a list of at most {MAX_BAYS} drives"
    drives = [k for k in order if k]
    if len(set(drives)) != len(drives):
        return None, "a drive is in two bays"
    if known is not None and set(drives) - set(known):
        return None, "unknown drive"
    return {"order": order, "columns": columns}, ""


def handle_post(body, nodes):
    """Save one server's bay order. nodes = the last Proxmox scan's and the machines'."""

    if not isinstance(body, dict):
        return 400, {"error": "expected a JSON object"}
    node = next((n for n in nodes if n.get("name") == body.get("node")), None)
    if not node:
        return 400, {"error": "unknown server"}
    clean, why = validate(body, {key(d) for d in bay_drives(node)})
    if not clean:
        return 400, {"error": why}
    local.save_settings({"drives": {"bays": {node["name"]: clean}}})
    return 200, {"ok": True}


# --- the picture ---

def bay_drives(node):
    """The drives that sit in bays; NVMe ones are on the board."""

    return [d for d in node.get("disks") or [] if d.get("type") != "nvme"]


def bays(node, saved=None):
    """[(bay number or None, drive key, drive or None)] in order. A drive that was in the saved order but isn't
    reported any more keeps its bay (that is the one to look at); a new one comes last, without a number."""

    drives = {key(d): d for d in bay_drives(node)}
    gone = [(None, name, None) for pool in node.get("zfs") or [] for name in pool.get("gone") or []
            if not any(k and k in name for k in (saved or {}).get("order") or [])]
    if not saved:
        return [(None, k, d) for k, d in drives.items()] + gone
    placed = [(i, k, drives.get(k)) for i, k in enumerate(saved["order"], 1)]
    return placed + [(None, k, d) for k, d in drives.items() if k not in saved["order"]] + gone


def trouble(disk, health):
    """("bad" | "watch" | "", short word, sentence)"""

    from lanxang.monitoring.disks import problems

    if disk.get("state") not in (None, "", "ONLINE"):
        return "bad", "Failed" if disk["state"] in ("FAULTED", "UNAVAIL", "REMOVED") else disk["state"].capitalize(), \
            f'the pool says this drive is {disk["state"].lower()}'
    found = problems(disk, health, was_hot=True)
    for kind, level, word in (("failed", "bad", "Failing"), ("sectors", "watch", "Bad sectors"), ("worn", "watch", "Worn"),
                              ("hot", "watch", "Hot")):
        if kind in found:
            return level, word, ": ".join(found[kind])
    return "", "", ""


def _pool(pool, colour):

    full = round((pool.get("alloc") or 0) / pool["size"] * 100) if pool.get("size") else None
    parts = []
    if pool.get("drives"):
        lost = pool.get("lost") or 0
        parts.append(f'{pool["drives"] - lost} of {pool["drives"]} drives' if lost else plural(pool["drives"], "drive"))
    if pool.get("rebuilding"):
        parts.append("rebuilding")
    elif pool.get("lose") is not None:
        parts.append(f'can lose {pool["lose"]}{" more" if pool.get("lost") else ""}' if pool["lose"] else "can't lose any")
    if pool.get("health") not in ("ONLINE", None):
        parts.append(str(pool["health"]).lower())
    level = " bad" if pool.get("health") not in ("ONLINE", None) else ""
    return (f'<div class="dpool{level}" style="--c:var({colour})"><i class="sq"></i><span><b>{_esc(pool["name"])}</b>'
            f'{_esc("".join(" · " + part for part in parts))}</span>'
            + (f'<b class="{"high" if full >= 90 else "mid" if full >= 80 else ""}">{full}% full</b>'
               f'<span class="bar"><i style="width:{min(full, 100)}%"></i></span>' if full is not None else "") + "</div>")


def _facts(number, disk, state, sentence):

    title = f"Bay {number}" if number else "Drive"
    if not disk:
        return {"title": title, "rows": [["", sentence]]}
    rows = [["", sentence[:1].upper() + sentence[1:]]] if sentence else []
    rows += [["", " ".join(filter(None, [disk.get("model"), size(disk.get("size"))]))],
             ["Temperature", f'{disk["temp"]}°C' if disk.get("temp") is not None else ""],
             ["Life left", f'{disk["life"]}%' if disk.get("life") is not None and disk.get("type") != "hdd" else ""],
             ["Bad sectors", str(disk["bad"]) if disk.get("bad") is not None else ""],
             ["Connection errors", f'{disk["crc"]} so far' if disk.get("crc") else ""],
             ["Space", f'{disk["full"]}% full' if disk.get("full") is not None else ""],
             ["", "Asleep: left alone, so these are its last known numbers." if disk.get("asleep") else ""],
             ["Pool", disk.get("pool") or ""], ["Serial", disk.get("serial") or ""], ["Name", disk.get("dev") or ""]]
    if state == "bad":
        rows.append(["", "Match the serial on the label before you pull it."])
    return {"title": title, "rows": [row for row in rows if row[1]]}


def _bay(number, drive_key, disk, colours, health, picked):

    if not drive_key:
        return f'<button type="button" class="bay empty" data-key=""><b class="bn">Bay {number}</b><span>Empty</span></button>'
    if disk:
        state, word, sentence = trouble(disk, health)
        life = disk.get("life") if disk.get("type") != "hdd" else None
        temp = "asleep" if disk.get("asleep") else f'{disk["temp"]}°C' if disk.get("temp") is not None else ""
        body = (f'<span>{_esc((disk.get("model") or "Drive").split(" ")[0])}</span>'
                f'<span>{_esc(" · ".join(filter(None, [size(disk.get("size")), temp])))}</span>'
                + (f"<strong>{_esc(word)}</strong>" if word else f"<span>{life}% life</span>" if life is not None else ""))
    else:
        state, word, sentence = "bad", "Not seen", f"The server no longer reports the drive that was here (serial {drive_key})."
        body = f"<span>{_esc(drive_key[-6:])}</span><strong>Not seen</strong>"
    name = f"Bay {number}" if number else "…" + drive_key[-5:] if len(drive_key) > 6 else drive_key
    colour = colours.get((disk or {}).get("pool"), "--line2")
    return (f'<button type="button" class="bay {state}{" sel" if drive_key == picked else ""}{"" if disk else " gone"}" data-key="{_esc(drive_key)}" '
            f'style="--c:var({colour})" data-facts="{_esc(json.dumps(_facts(number, disk, state, sentence)))}">'
            f'<i class="led"></i><b class="bn">{_esc(name)}</b>{body}</button>')


def _status(shown, extra, health, pools=()):

    levels = [trouble(d, health)[0] for d in [*(d for _, _, d in shown if d), *extra]]
    bad = levels.count("bad") + sum(1 for _, k, d in shown if k and not d)
    watch = levels.count("watch")
    if bad:
        return "bad", f'{plural(bad, "drive")} need{"s" if bad == 1 else ""} replacing or checking'
    hurt = [pool for pool in pools if pool.get("health") not in ("ONLINE", None)]
    if hurt:
        return "bad", f'{hurt[0]["name"]} is {str(hurt[0]["health"]).lower()}'
    if watch:
        return "watch", f'{plural(watch, "drive")} to watch'
    return "", f"all {len(levels)} healthy" if len(levels) > 1 else "healthy"


def render_drives(host, node, saved=None, health=None):
    """One server's card, or "" when it reports no drives. With a drive or two and no bays to speak of it is a small one."""

    from lanxang.config.models import HealthConfig

    if not node.get("disks"):
        return ""
    small = len(bay_drives(node)) < 2 and not saved and not any(p.get("lost") or p.get("gone") for p in node.get("zfs") or [])
    hide = ' style="display:none"' if small else ""
    health = health or HealthConfig()
    shown, inside = bays(node, saved), [d for d in node["disks"] if d.get("type") == "nvme"]
    if small:                                      # nothing to put in order: every drive gets a tile
        saved, shown, inside = None, [(None, key(d), d) for d in node["disks"]], []
    pools = node.get("zfs") or []
    colours = {pool["name"]: COLOURS[i % len(COLOURS)] for i, pool in enumerate(pools)}
    columns = saved["columns"] if saved else min(6, len(shown))

    def rank(entry):                               # what to look at first: trouble, else the most worn
        _, drive_key, disk = entry
        state = trouble(disk, health)[0] if disk else "bad"
        life = disk.get("life") if disk and disk.get("type") != "hdd" else None
        return {"bad": 0, "watch": 1}.get(state, 2), 100 if life is None else life

    picked = min((entry for entry in shown if entry[1]), key=rank)[1]
    level, status = _status(shown, inside, health, pools)
    board = "; ".join(" · ".join(filter(None, [
        f'{d.get("model") or "drive"} {size(d.get("size"))}', f'{d["temp"]}°C' if d.get("temp") is not None else "",
        f'{d["life"]}% life' if d.get("life") is not None else "", trouble(d, health)[1]])) for d in inside)
    hint = "" if saved or small else '<p class="dnote">Tiles show serial numbers. Put them in the order of your bays once, and they get bay numbers.</p>'

    if node.get("old"):
        level, status = "watch", f'{status} · last read {node["old"]} hours ago'
    elif node.get("smart") is False:
        level, status = "watch", "no health readings: smartmontools is missing there"

    return (f'<section class="dv{" small" if small else ""}" id="{_esc(slug(host))}" data-node="{_esc(node["name"])}"><div class="dbody">'
            f'<h2>{_esc(host)} drives <span class="{level or "muted"}">· {_esc(status)}</span></h2>'
            f'<div class="dpools">{"".join(_pool(pool, colours[pool["name"]]) for pool in pools)}</div>'
            f'<div class="dtop"><div><div class="bays" style="--cols:{columns}" data-columns="{columns}">'
            + "".join(_bay(*entry, colours, health, picked) for entry in shown) + "</div>"
            + (f'<p class="dnote">Inside: {_esc(board)}</p>' if board else "") + hint
            + '</div><div class="dside"><div class="dpick" aria-live="polite"></div>'
            f'<button type="button" class="dedit"{hide}>Change bay order</button></div></div>'
            '<div class="dtools" hidden><p>Pick a drive, then the bay it belongs in: they trade places.</p>'
            f'<label>Bays <input type="number" name="bays" min="1" max="{MAX_BAYS}"></label>'
            f'<label>Per row <input type="number" name="columns" min="1" max="{MAX_COLUMNS}"></label>'
            '<button type="button" class="primary dsave">Save</button><button type="button" class="dcancel">Cancel</button>'
            '<span class="dmsg" role="status"></span></div></div>'
            f'<button type="button" class="grip" aria-label="Drag to resize this box, or use the arrow keys" title="Drag to resize. Double-click for the normal size.">{icon("resize")}</button></section>')


# Everything inside the box is in em of a font size that follows the box's width, so dragging scales the whole picture.
DRIVES_STYLE = """
<style>
.dv { container-type:inline-size; position:relative; box-sizing:border-box; width:700px; min-width:300px; max-width:100%; margin:0 0 16px;
  background:var(--surface); border:1px solid var(--line); border-radius:12px; }
.dv .dbody { font-size:clamp(.625rem, 1.72cqw, 1.4rem); padding:1.1em 1.3em 1.7em; line-height:1.4; }
#overview-drives { display:flex; flex-wrap:wrap; gap:0 14px; align-items:flex-start; } .dv.small { width:340px; } .dv.small .dbody { font-size:max(.75rem, 3.5cqw); }
.dv.small .dtop { grid-template-columns:2fr 3fr; } .dv.small .bays { grid-template-columns:1fr; }
.dv h2 { margin:0 0 .6em; padding:0; border:0; font-size:1.3em; } .dv h2 span { font-weight:400; font-size:.85em; }
.dv h2 .bad { color:var(--bad-text); } .dv h2 .watch { color:var(--warn-text); }
.dpools { display:grid; gap:.5em; margin:0 0 .9em; }
.dpool { display:grid; grid-template-columns:.8em 1fr auto; gap:.15em .7em; align-items:center; }
.dpool .sq { width:.8em; height:.8em; border-radius:2px; background:var(--c); }
.dpool .bar { grid-column:2/4; height:.35em; border-radius:9px; background:var(--surface2); overflow:hidden; } .dpool .bar i { display:block; height:100%; background:var(--c); }
.dpool .mid { color:var(--warn-text); } .dpool .high, .dpool.bad span { color:var(--bad-text); }
.dtop { display:grid; grid-template-columns:1fr 15em; gap:1em; align-items:start; }
.bays { display:grid; grid-template-columns:repeat(var(--cols),minmax(0,1fr)); gap:.35em; padding:.5em; border-radius:.6em; background:var(--nav-bg); }
#overview-drives .bay { display:block; position:relative; width:auto; min-width:0; min-height:0; margin:0; padding:.35em .5em .25em; border:0; border-bottom:.28em solid var(--c); border-radius:.35em;
  background:var(--surface); color:var(--text); font:inherit; font-size:.86em; line-height:1.35; text-align:left; cursor:pointer; }
.bay span, .bay strong, .bay b { display:block; overflow:hidden; white-space:nowrap; text-overflow:ellipsis; } .bay span { color:var(--muted); }
.bay b { padding-right:1em; } .bay .led { position:absolute; right:.5em; top:.6em; width:.6em; height:.6em; border-radius:50%; background:var(--green); }
.bay.sel { outline:2px solid var(--gold); outline-offset:0; } .bay.watch .led { background:var(--orange); } .bay.watch strong { color:var(--warn-text); }
#overview-drives .bay.bad { background:var(--bad-bg); box-shadow:inset 0 0 0 2px var(--red); } .bay.bad .led { background:var(--red); } .bay.bad strong { color:var(--bad-text); }
#overview-drives .bay.empty { background:none; border-bottom-color:transparent; box-shadow:inset 0 0 0 1px var(--nav-muted); color:var(--nav-text); } .bay.empty span { color:var(--nav-muted); }
.dpick { border:1px solid var(--line); border-radius:.6em; padding:.7em .9em; overflow-wrap:anywhere; } .dpick b { font-size:1.1em; }
.dpick p { margin:.1em 0; } .dpick .k { color:var(--muted); }
#overview-drives .dedit { width:100%; margin:.6em 0 0; padding:.4em; min-height:0; font-size:1em; }
.dnote { margin:.6em 0 0; color:var(--muted); font-size:1em; }
.dtools { margin-top:.8em; font-size:.8125rem; } .dtools p { margin:0 0 6px; } .dtools label { margin-right:10px; } .dtools input { width:4.5em; }
.dv .grip { position:absolute; right:0; bottom:0; width:28px; height:28px; min-height:0; margin:0; padding:7px; border:0; background:none; color:var(--muted); cursor:ew-resize; touch-action:none; }
.dv .grip .ic { width:14px; height:14px; margin:0; display:block; }
@container (max-width:480px) { .dtop { grid-template-columns:1fr; } .bays { grid-template-columns:repeat(min(var(--cols), 4),minmax(0,1fr)); } }
@media (max-width:600px) { .dv { width:100% !important; } .dv .grip { display:none; } .dv .dbody { font-size:.75rem; padding:12px; } #overview-drives .dedit { min-height:36px; } }
</style>
"""


DRIVES_SCRIPT = """
<script>
document.querySelectorAll(".dv").forEach(function (box) {
  var grid = box.querySelector(".bays"), side = box.querySelector(".dpick"), tools = box.querySelector(".dtools"),
      edit = box.querySelector(".dedit"), grip = box.querySelector(".grip"), msg = box.querySelector(".dmsg"),
      count = tools.querySelector('[name="bays"]'), columns = tools.querySelector('[name="columns"]'),
      store = "lanxang-size-" + box.id, editing = false, held = null;
  function all() { return Array.prototype.slice.call(grid.children); }
  function select(bay) { all().forEach(function (b) { b.classList.toggle("sel", b === bay); }); }
  function show(bay) {
    if (!bay || !bay.dataset.facts) { return; }
    select(bay);
    var facts = JSON.parse(bay.dataset.facts);
    side.textContent = "";
    function put(tag, parent, text, cls) {
      var e = document.createElement(tag);
      e.textContent = text;
      if (cls) { e.className = cls; }
      parent.appendChild(e);
      return e;
    }
    put("b", side, facts.title);
    facts.rows.forEach(function (row) {
      var line = put("p", side, "");
      if (row[0]) { put("span", line, row[0] + ": ", "k"); }
      line.appendChild(document.createTextNode(row[1]));
    });
  }
  show(grid.querySelector(".sel"));

  function number() { all().forEach(function (b, i) { b.querySelector(".bn").textContent = "Bay " + (i + 1); }); }
  function empty() {
    var e = document.createElement("button"), name = document.createElement("b"), text = document.createElement("span");
    e.type = "button"; e.className = "bay empty"; e.dataset.key = ""; name.className = "bn"; text.textContent = "Empty";
    e.appendChild(name); e.appendChild(text);
    return e;
  }
  grid.addEventListener("click", function (event) {
    var bay = event.target.closest(".bay");
    if (!bay) { return; }
    if (!editing) { show(bay); return; }
    if (!held) { held = bay; select(bay); return; }
    if (held !== bay) {
      var mark = document.createElement("i");
      grid.replaceChild(mark, held); grid.replaceChild(held, bay); grid.replaceChild(bay, mark);
      number();
    }
    held = null; select(null);
  });
  edit.addEventListener("click", function () {
    editing = true; tools.hidden = false; edit.hidden = true; select(null);
    grid.querySelectorAll(".gone").forEach(function (b) { grid.replaceChild(empty(), b); });    // its bay is free for the new drive
    number();
    count.value = all().length; columns.value = grid.dataset.columns;
  });
  count.addEventListener("change", function () {
    var want = Math.max(1, Math.min(+count.max, Math.floor(+count.value) || 1));
    while (all().length < want) { grid.appendChild(empty()); }
    for (var i = all().length - 1; i >= 0 && all().length > want; i--) { if (!all()[i].dataset.key) { all()[i].remove(); } }
    held = null; select(null); number();
    count.value = all().length;                    // never fewer bays than drives
  });
  columns.addEventListener("input", function () {
    var want = Math.floor(+columns.value);
    if (want >= 1 && want <= +columns.max) { grid.style.setProperty("--cols", want); }
  });
  tools.querySelector(".dcancel").addEventListener("click", function () { location.reload(); });
  tools.querySelector(".dsave").addEventListener("click", function () {
    msg.textContent = "Saving…";
    fetch("/api/drives/bays", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(
      {node: box.dataset.node, columns: Math.floor(+columns.value), order: all().map(function (b) { return b.dataset.key; })})})
      .then(function (r) { return r.json().then(function (body) { return [r.ok, body]; }); })
      .then(function (pair) { if (pair[0]) { location.reload(); } else { msg.textContent = pair[1].error || "Couldn't save"; } })
      .catch(function (error) { msg.textContent = "Couldn't save: " + error; });
  });

  // drag the corner: the width changes and everything inside follows it
  function size(px, keep) {
    box.style.width = px ? Math.max(300, Math.min((box.closest(".dzone") || box.parentNode).clientWidth, px)) + "px" : "";
    if (keep) { try { if (px) { localStorage.setItem(store, box.offsetWidth); } else { localStorage.removeItem(store); } } catch (e) {} }
  }
  try { size(+localStorage.getItem(store) || 0); } catch (e) {}
  var start = null;
  grip.addEventListener("pointerdown", function (event) {
    start = {x: event.clientX, w: box.offsetWidth};
    grip.setPointerCapture(event.pointerId);
    event.preventDefault();
    grip.focus();
  });
  grip.addEventListener("pointermove", function (event) { if (start) { size(start.w + event.clientX - start.x); } });
  ["pointerup", "pointercancel"].forEach(function (name) {
    grip.addEventListener(name, function (event) { if (start && event.clientX !== start.x) { size(box.offsetWidth, true); } start = null; });
  });
  grip.addEventListener("dblclick", function () { size(0, true); });
  grip.addEventListener("keydown", function (event) {
    var step = {ArrowLeft: -40, ArrowUp: -40, ArrowRight: 40, ArrowDown: 40}[event.key];
    if (step) { event.preventDefault(); size(box.offsetWidth + step, true); }
  });
});
</script>
"""


def render_all(servers, saved=None, health=None):
    """servers: [(host name, node)] from home_page.build_storage()."""

    cards = "".join(render_drives(host, node, (saved or {}).get(node["name"]), health) for host, node in servers)
    return f'{DRIVES_STYLE}<div id="overview-drives">{cards}</div>{DRIVES_SCRIPT}' if cards else ""
