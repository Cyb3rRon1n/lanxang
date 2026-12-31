"""
/updates (Servers > Updates): one card per machine - is it up to date, what's waiting, does it need a restart - with
an Install updates button that opens the plan (what will be installed, whether and when a restart follows) and an
Approve button. Below: recent installs with their live log, Cancel while nothing was sent, and Mark resolved for a
machine that didn't come back. Nothing installs or restarts without Approve; see lanxang.updates.jobs.
"""

from datetime import datetime, time, timedelta
from urllib.parse import parse_qs

from lanxang.clock import utcnow
from lanxang.config.loader import load_config
from lanxang.web.blocks import status_hero
from lanxang.updates.jobs import CANCELLABLE
from lanxang.web.render import _esc, ask_chips, plural, render_page, when
from lanxang.web.settings_page import READ_ONLY

CHIPS = ("Which machines need updates?", "Does anything need a restart?")
AUTO_WORDS = {"full": "on", "security": "security fixes only", "off": "off"}
COMMANDS = {"apt": "apt-get upgrade", "proxmox": "apt-get full-upgrade (what Proxmox VE asks for)", "dnf": "dnf upgrade"}
STATE_WORDS = {"approved": "Starting", "installing": "Installing", "waiting_window": "Waiting for its window",
               "restarting": "Restarting", "needs_attention": "Needs attention", "done": "Done", "failed": "Failed",
               "cancelled": "Cancelled"}
LIVE = ("approved", "installing", "restarting")          # the page follows these every few seconds

STYLE = """<style>
[hidden] { display:none !important; }   /* a class's own display (.uwin's flex) must not show a closed form */
.u-top { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin:0 0 16px; }
.u-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(330px,1fr)); gap:14px; margin-bottom:28px; align-items:start; }
.ucard { background:var(--surface); border:1px solid var(--line); border-left:4px solid var(--green); border-radius:10px;
         padding:14px 16px; display:flex; flex-direction:column; gap:8px; }
.ucard.lvl-warn { border-left-color:var(--orange); } .ucard.lvl-bad { border-left-color:var(--red); }
.ucard.lvl-busy { border-left-color:var(--blue); } .ucard.lvl-off { border-left-color:var(--line); }
.ucard h3 { color:var(--text); }
.ucard header { display:flex; justify-content:space-between; align-items:center; gap:8px; }
.ucard h3 { margin:0; font-size:1.05rem; }
.ucard .facts { margin:0; color:var(--muted); font-size:.8125rem; line-height:1.5; }
.ucard details summary { cursor:pointer; color:var(--muted); font-size:.8125rem; }
.ucard .pkgs { font-size:.8125rem; overflow-wrap:anywhere; margin:6px 0 0; }
.ucard .why { font-size:.8125rem; color:var(--muted); margin:0; }
.u-actions { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin-top:auto; padding-top:4px; }
.pill { display:inline-block; padding:2px 10px; border-radius:999px; font-size:.75rem; font-weight:600; white-space:nowrap; }
.pill.ok { background:color-mix(in srgb, var(--green) 20%, transparent); color:var(--green); }
.pill.warn { background:color-mix(in srgb, var(--orange) 22%, transparent); color:var(--orange); }
.pill.bad { background:color-mix(in srgb, var(--red) 22%, transparent); color:var(--red); }
.pill.busy { background:color-mix(in srgb, var(--blue) 22%, transparent); color:var(--blue); }
.pill.off { background:var(--line); color:var(--muted); }
.uplan { border:1px solid var(--line); border-radius:8px; padding:10px 12px; font-size:.875rem; }
.uplan h4 { margin:0 0 6px; font-size:.95rem; } .uplan ul { margin:4px 0 8px; padding-left:18px; }
.ujobs { width:100%; border-collapse:collapse; font-size:.875rem; }
.ujobs th, .ujobs td { text-align:left; padding:8px; border-bottom:1px solid var(--line); vertical-align:top; }
.ujobs th { color:var(--muted); font-weight:600; font-size:.8125rem; }
.ujobs pre { max-height:320px; overflow:auto; font-size:.75rem; background:var(--bg); padding:8px; border-radius:6px; white-space:pre-wrap; }
#u-msg { color:var(--red); min-height:1.2em; margin:0; }
.u-how { color:var(--muted); max-width:75ch; font-size:.875rem; margin-bottom:16px; } .u-how summary { cursor:pointer; }
.uadd { border:1px solid var(--line); border-radius:10px; padding:16px 18px; background:var(--surface); margin:0 0 22px; max-width:900px; }
.uwait { list-style:none; margin:6px 0 0; padding:0; max-height:260px; overflow:auto; font-size:.8125rem; }
.uwait li { padding:4px 0; border-bottom:1px solid var(--line); } .uwait li:last-child { border-bottom:0; }
.uwait .nm { font-weight:600; } .uwait .ver { color:var(--muted); font-variant-numeric:tabular-nums; }
.uwait .pill { margin-left:4px; font-size:.6875rem; padding:1px 7px; } .uwait .sum { display:block; color:var(--muted); }
.unote-text { margin:0; font-size:.8125rem; border-left:3px solid var(--gold); padding:2px 0 2px 8px; white-space:pre-wrap; }
.ulinks { margin:0; font-size:.8125rem; color:var(--muted); } .ulinks a { color:var(--accent); }
.uwin { display:flex; flex-direction:column; gap:6px; font-size:.8125rem; border:1px solid var(--line); border-radius:8px; padding:10px 12px; }
.uwin-times { display:flex; gap:12px; flex-wrap:wrap; } .uwin input[type=time] { padding:4px 6px; }
.unote textarea { width:100%; font-size:.8125rem; } .unote .u-actions { margin-top:6px; }
button.link { background:none; border:0; color:var(--accent); padding:2px 4px; cursor:pointer; text-decoration:underline; max-width:100%; white-space:normal; text-align:left; }
.urest { border:1px solid var(--line); border-radius:10px; padding:14px 18px; background:var(--surface); margin:0 0 18px; max-width:900px; }
.urest h2 { margin:0 0 4px; font-size:1.1rem; } .urest .why { font-size:.875rem; color:var(--muted); margin:4px 0; }
.urest .why.bad { color:var(--red); } .urest .uwait .why { margin:0; font-size:.8125rem; } .urest .u-actions { margin-top:8px; }
.urest .u-ready { display:block; font-size:.8125rem; } .u-ready.ok { color:var(--green); } .u-ready.warn { color:var(--orange); } .urest .uplan { margin-top:10px; }
.uadd .why { font-size:.8125rem; color:var(--muted); margin:0; }
.uadd h2 { margin:0 0 4px; font-size:1.1rem; } .uadd > p { margin:0 0 10px; color:var(--muted); font-size:.875rem; }
.uadd .row { display:grid; grid-template-columns:2fr 2fr 1fr; gap:10px; }
.uadd .f { display:flex; flex-direction:column; gap:4px; font-size:.8125rem; color:var(--muted); }
.uadd .f input { padding:7px 9px; font-size:.9rem; }
.uadd fieldset { border:0; padding:0; margin:14px 0 0; min-width:0; } .uadd legend { font-weight:600; margin-bottom:6px; padding:0; }
.choices { display:grid; grid-template-columns:repeat(auto-fill,minmax(240px,1fr)); gap:8px; }
.choice { border:1px solid var(--line); border-radius:8px; padding:8px 10px; display:flex; gap:8px; align-items:flex-start; cursor:pointer; font-size:.875rem; }
.choice small { display:block; color:var(--muted); font-size:.78rem; margin-top:2px; }
.choice:has(input:checked) { border-color:var(--green); background:color-mix(in srgb, var(--green) 9%, transparent); }
.choice input { margin-top:3px; }
.uadd pre { white-space:pre-wrap; word-break:break-all; font-size:.75rem; background:var(--bg); padding:8px; border-radius:6px; margin:6px 0; }
.uterm { background:var(--nav-bg); color:var(--nav-text); font:12px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace; padding:10px 12px;
         border-radius:8px; max-height:340px; overflow:auto; margin-top:14px; white-space:pre-wrap; overflow-wrap:anywhere; }
.uterm .step { color:var(--nav-text); font-weight:600; } .uterm .step::before { content:"› "; color:var(--nav-muted); }
.uterm .ok { color:color-mix(in srgb, var(--green) 55%, white); } .uterm .ok::before { content:"✓ "; }
.uterm .bad { color:color-mix(in srgb, var(--red) 50%, white); } .uterm .bad::before { content:"✗ "; }
.uterm .out { color:var(--nav-muted); padding-left:1.3em; }
@media (max-width:640px) { .uadd .row { grid-template-columns:1fr; } }
</style>"""

SCRIPT = """<script>(function(){
var msg = document.getElementById("u-msg");
function post(path, body, button, busyText) {
  var old = button.textContent; button.disabled = true; button.textContent = busyText;
  return fetch(path, {method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json"},
                      body: JSON.stringify(body)})
    .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) {
      if (r.ok) { location.reload(); return; }
      msg.textContent = d.error || ("Failed: " + r.status); button.disabled = false; button.textContent = old; }); })
    .catch(function (e) { msg.textContent = "Failed: " + e; button.disabled = false; button.textContent = old; });
}
document.addEventListener("change", function (event) {     // a window's own times: untick "use the default"
  var w = event.target.closest(".uwin");
  if (w && (event.target.name === "start" || event.target.name === "end")) w.elements["default"].checked = false;
});
document.addEventListener("click", function (event) {
  var b = event.target.closest("button"); if (!b) return;
  if (b.dataset.show) { var plan = document.getElementById(b.dataset.show); plan.hidden = !plan.hidden;
                        var first = plan.querySelector("[data-approve], input:not([type=radio])");
                        if (!plan.hidden && first) first.focus(); return; }
  if (b.dataset.copy) { var text = document.getElementById(b.dataset.copy).textContent;
                        navigator.clipboard.writeText(text).then(function () { b.textContent = "Copied"; }); return; }
  if (b.dataset.hide) { document.getElementById(b.dataset.hide).hidden = true; return; }
  if (b.dataset.setup) { setUp(b.dataset.setup); return; }
  if (b.dataset.approve) {
    var ticks = b.closest(".uplan").querySelectorAll("input[name=only]"), body = {host: b.dataset.approve};
    if (ticks.length) body.only = Array.prototype.filter.call(ticks, function (t) { return t.checked; })
                                    .map(function (t) { return t.value; });
    post("/api/updates/install", body, b, "Starting..."); return; }
  if (b.dataset.haAllow) { post("/api/updates/ha-allow", {on: b.dataset.haAllow === "1"}, b, "Saving..."); return; }
  if (b.dataset.cancel) { post("/api/updates/cancel", {id: b.dataset.cancel}, b, "Cancelling..."); return; }
  if (b.dataset.resolve) { post("/api/updates/resolve", {id: b.dataset.resolve}, b, "Saving..."); return; }
  if (b.id === "u-refresh") { post("/api/updates/refresh", {}, b, "Checking every machine..."); }
  if (b.id === "u-now-yes") { post("/api/updates/restart-now", {hosts: JSON.parse(document.getElementById("u-now").dataset.hosts || "null")},
                                   b, "Starting..."); }
  if (b.id === "u-ready") { ready(b); }
});
function ready(b) {     // "Check if they're ready": ask each waiting machine; all idle -> offer Restart all now
  var note = document.getElementById("u-ready-msg"), now = document.getElementById("u-now");
  b.disabled = true; b.textContent = "Asking each machine..."; note.textContent = ""; now.hidden = true;
  fetch("/api/updates/ready", {method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json"},
                               body: "{}"})
    .then(function (r) { return r.json(); }).then(function (d) {
      (d.machines || []).forEach(function (m) {
        var li = document.querySelector('#u-restarts li[data-host="' + CSS.escape(m.host) + '"] .u-ready');
        if (!li) return;
        li.textContent = m.reasons.length ? "Not yet: " + m.reasons.join("; ") : "Ready";
        li.className = "u-ready " + (m.reasons.length ? "warn" : "ok");
      });
      var all = d.machines || [], go = all.filter(function (m) { return !m.reasons.length; }).map(function (m) { return m.host; }),
          busy = all.filter(function (m) { return m.reasons.length; }).map(function (m) { return m.host; });
      note.textContent = d.held || (d.ready ? "All idle - they can restart now."
        : go.length ? "Some are idle: you can restart those now; the rest keep waiting for the night window."
        : "None idle yet - try again later, or leave them for the night window.");
      now.hidden = !!d.held || !go.length;
      now.dataset.hosts = JSON.stringify(go);
      now.textContent = d.ready ? "Restart all " + go.length + " now" : "Restart " + (go.length === 1 ? go[0] : "the " + go.length + " ready ones") + " now";
      document.getElementById("u-now-what").textContent = "This restarts " + go.join(", ") + " now instead of in the night window"
        + (busy.length ? " (" + busy.join(", ") + " keep" + (busy.length === 1 ? "s" : "") + " waiting for the night)" : "") + ".";
    }).catch(function (e) { note.textContent = "Failed: " + e; })
    .then(function () { b.disabled = false; b.textContent = "Check again"; });
}
var open = Array.prototype.slice.call(document.querySelectorAll("[data-follow]"));
function follow() {
  if (!open.length) return;
  Promise.all(open.map(function (row) {
    return fetch("/api/updates/job?id=" + encodeURIComponent(row.dataset.follow), {credentials: "same-origin"})
      .then(function (r) { return r.ok ? r.json() : null; }).then(function (job) {
        if (!job) return false;
        row.querySelector(".u-message").textContent = job.message || "";
        var log = row.querySelector("pre"); if (log && job.log) { log.textContent = job.log; log.scrollTop = log.scrollHeight; }
        return ["approved", "installing", "restarting"].indexOf(job.state) < 0;
      }).catch(function () { return false; });
  })).then(function (ended) { if (ended.some(Boolean)) location.reload(); else setTimeout(follow, 4000); });
}
setTimeout(follow, 2000);

document.addEventListener("submit", function (event) {
  var w = event.target.closest(".uwin");
  if (w) {
    event.preventDefault();
    var idle = Array.prototype.filter.call(w.querySelectorAll("[name=idle]"), function (c) { return c.checked; })
                                .map(function (c) { return c.value; });
    post("/api/updates/window", {host: w.dataset.host, idle: idle,
         window: w.elements["default"].checked ? "" : w.elements.start.value + "-" + w.elements.end.value},
         w.querySelector("[type=submit]"), "Saving...");
    return;
  }
  var f = event.target.closest(".unote"); if (!f) return;
  event.preventDefault();
  post("/api/updates/note", {host: f.dataset.host, note: f.note.value}, f.querySelector("[type=submit]"), "Saving...");
});

function setUp(name) {     // a card's "Set up installs": the form, filled in for that machine - only the sign-in is left
  var box = document.getElementById("u-add"), form = document.getElementById("u-add-form"),
      pick = document.getElementById("u-add-pick");
  if (!box || !form) return;
  box.hidden = false;
  var o = pick && Array.prototype.find.call(pick.options, function (o) { return o.dataset.name === name; });
  if (o) { pick.selectedIndex = o.index; pick.dispatchEvent(new Event("change")); }
  var role = form.querySelector('[name=role][value="' + ((o && o.dataset.suggest) || "server") + '"]'),
      password = form.querySelector("[name=method][value=password]");
  if (role) role.checked = true;
  if (password) password.checked = true;
  form.dispatchEvent(new Event("change", {bubbles: true}));
  box.scrollIntoView({block: "start"});
  form.querySelector("[name=admin_user]").focus();
}

var form = document.getElementById("u-add-form");
if (form) {
  var go = document.getElementById("u-add-go"), log = document.getElementById("u-add-log"),
      note = document.getElementById("u-add-msg");
  function show(state) {
    log.hidden = false; log.textContent = "";
    state.lines.forEach(function (line) { var d = document.createElement("div"); d.className = line.kind;
                                          d.textContent = line.text; log.appendChild(d); });
    if (state.running) { var w = document.createElement("div"); w.className = "out"; w.textContent = "..."; log.appendChild(w); }
    log.scrollTop = log.scrollHeight;
  }
  function poll() {
    fetch("/api/updates/add", {credentials: "same-origin"}).then(function (r) { return r.json(); }).then(function (state) {
      show(state);
      if (state.running) { setTimeout(poll, 1000); return; }
      go.disabled = false; go.textContent = "Add machine";
      document.getElementById("u-add-done").hidden = !state.ok;
    }).catch(function () { setTimeout(poll, 3000); });
  }
  function sync() {
    var method = form.querySelector("[name=method]:checked").value,
        role = form.querySelector("[name=role]:checked").value;
    Array.prototype.forEach.call(form.querySelectorAll("[data-method]"), function (el) { el.hidden = el.dataset.method !== method; });
    Array.prototype.forEach.call(form.querySelectorAll("[data-for]"), function (el) {
      el.hidden = el.dataset.for !== (role === form.dataset.readonly ? "read" : "install"); });
    form.querySelector("[name=admin_user]").required = form.querySelector("[name=admin_password]").required = method === "password";
  }
  var pick = document.getElementById("u-add-pick");
  if (pick) pick.addEventListener("change", function () {
    var o = pick.selectedOptions[0];
    function field(key) { return form.querySelector("[name=" + key + "]"); }   // form.name is the form's own name
    ["name", "host", "port"].forEach(function (key) { field(key).value = o.dataset[key] || ""; });
    var role = form.querySelector('[name=role][value="' + (o.dataset.role || "server") + '"]');
    if (role) role.checked = true;
    sync(); field(o.dataset.name ? "admin_user" : "name").focus();
  });
  form.addEventListener("change", sync); sync();
  form.addEventListener("submit", function (event) {
    event.preventDefault(); note.textContent = "";
    var data = {}; new FormData(form).forEach(function (value, key) { data[key] = value; });
    go.disabled = true; go.textContent = "Adding...";
    fetch("/api/updates/add", {method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json"},
                               body: JSON.stringify(data)})
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) {
        if (r.ok) { form.admin_password.value = ""; poll(); return; }
        note.textContent = d.error || ("Failed: " + r.status); go.disabled = false; go.textContent = "Add machine"; }); })
      .catch(function (e) { note.textContent = "Failed: " + e; go.disabled = false; go.textContent = "Add machine"; });
  });
  fetch("/api/updates/add", {credentials: "same-origin"}).then(function (r) { return r.json(); }).then(function (state) {
    if (state.running) { document.getElementById("u-add").hidden = false; go.disabled = true; go.textContent = "Adding..."; poll(); }
  }).catch(function () {});
}
})();</script>"""


def _days_ago(value, now):

    try:
        moment = datetime.fromisoformat(str(value)) if value else None
    except ValueError:
        moment = None
    if moment is None:
        return "never seen"
    days = (now - moment).days
    return "today" if days <= 0 else "yesterday" if days == 1 else f"{days} days ago"


def _status(row, job):
    """(card level, pill text): what one machine needs, in a few words."""

    payload, state = row["payload"], row["state"]
    if job and job["state"] == "needs_attention":
        return "bad", "Needs attention"
    if job:
        return "busy", STATE_WORDS[job["state"]] + ("" if job["state"] == "waiting_window" else "...")
    if row["error"] and not payload:
        return "bad", "Couldn't check"
    if payload.get("package_manager") == "unsupported":
        return "off", "Not supported"
    if payload.get("package_manager") == "homeassistant":
        count = len(payload.get("updates") or [])
        return ("warn", plural(count, "update")) if count else ("ok", "Up to date")
    pending, security = payload.get("pending"), payload.get("security") or 0
    if pending is None:
        return "off", "No package lists yet"
    if pending:
        text = plural(pending, "update") + (f" · {security} security" if security else "")
        return ("bad" if state["security"] or state["stale"] else "warn"), text
    if payload.get("reboot_required"):
        return "warn", "Restart needed"
    return "ok", "Up to date"


def _ha_plan_html(plan, anchor):

    boxes = "".join(f'<li><label><input type="checkbox" name="only" value="{_esc(u["entity_id"])}" checked> '
                    f'{_esc(u["title"])} <span class="ver">{_esc(u.get("installed") or "?")} → '
                    f'{_esc(u.get("latest") or "?")}</span>{" · backup first" if u.get("backup") else ""}</label></li>'
                    for u in plan["items"])
    items = plan["notes"] + ["One at a time, Home Assistant itself last: Home Assistant installs each one (with a "
                             "backup first where it offers one) and restarts itself for Core and OS updates - no "
                             "restart window."]
    return (f'<div class="uplan" id="{anchor}" hidden><h4>Install Home Assistant\'s updates?</h4>'
            f'<ul class="uwait">{boxes}</ul><ul>' + "".join(f"<li>{_esc(item)}</li>" for item in items) + "</ul>"
            f'<div class="u-actions"><button class="primary" type="button" data-approve="{_esc(plan["host"])}">'
            f'Approve and install</button><button class="secondary" type="button" data-hide="{anchor}">Not now</button>'
            "</div></div>")


def _plan_html(plan, payload, anchor):

    if plan["role"] == "homeassistant":
        return _ha_plan_html(plan, anchor)
    count = plan["pending"]
    items = []
    if plan.get("note"):
        items.append(f"Your note: {plan['note']}")
    if plan["security"]:
        worst = [d for d in payload.get("details") or [] if d["security"] and d["severity"] in ("Critical", "Important")]
        items.append(f"{plural(plan['security'], 'security fix', 'security fixes')} among them"
                     + (" - " + ", ".join(f"{d['name']} ({d['severity'].lower()})" for d in worst[:5]) if worst else "")
                     + ".")
    if plan["restart"]:
        items.append("Needs a restart afterwards (" + ", ".join(plan["restart_why"]) + "). " + " ".join(plan["notes"]))
    manager = "proxmox" if plan["role"] == "proxmox" else payload.get("package_manager")
    items.append(f"Runs {COMMANDS.get(manager, 'the package manager')}: answers no questions, keeps your own config "
                 "files, and isn't stopped once it starts.")

    return (f'<div class="uplan" id="{anchor}" hidden><h4>Install {plural(count, "update")} on {_esc(plan["host"])}?</h4>'
            "<ul>" + "".join(f"<li>{_esc(item)}</li>" for item in items) + "</ul>"
            f'<div class="u-actions"><button class="primary" type="button" data-approve="{_esc(plan["host"])}">'
            f'{"Approve - install in the window" if plan["in_window"] else "Approve and install"}</button><button class="secondary" type="button" data-hide="{anchor}">Not now</button>'
            "</div></div>")


def _restart_tag(name):

    from lanxang.updates.jobs import KERNEL, RESTART_TO_WORK, SYSTEM, _matches

    return ("GPU driver - restart" if _matches(name, RESTART_TO_WORK)
            else "needs a restart" if _matches(name, KERNEL) or _matches(name, SYSTEM) else "")


def _waiting_html(payload, plan):
    """What's waiting: with details (newer status scripts), one line per update - security fixes first - with its
    versions, severity, advisory, whether it brings a restart, and what it is; otherwise the names."""

    details = payload.get("details") or []
    if not details:
        names = plan["packages"]
        if not names:
            return ""
        more = (plan["pending"] or len(names)) - len(names)
        return (f"<details><summary>What's waiting ({len(names) + max(more, 0)})</summary><p class=\"pkgs\">"
                + _esc(", ".join(names)) + (f" and {more} more" if more > 0 else "") + "</p></details>")
    rank = {"Critical": 0, "Important": 1, "Moderate": 2, "Low": 3}
    items = sorted(details, key=lambda d: (not d["security"], rank.get(d["severity"], 4), not _restart_tag(d["name"]),
                                           d["name"]))
    security = max(sum(d["security"] for d in details), plan["security"] or 0)
    rows = []
    for d in items:
        tags = ""
        if d["security"]:
            tags += f'<span class="pill bad">security{" · " + _esc(d["severity"]) if d["severity"] else ""}</span>'
        if _restart_tag(d["name"]):
            tags += f'<span class="pill warn">{_restart_tag(d["name"])}</span>'
        version = (f'{_esc(d["from"])} → {_esc(d["to"])}' if d["from"] and d["to"] else _esc(d["to"] or ""))
        rows.append(f'<li><span class="nm">{_esc(d["name"])}</span> <span class="ver">{version}</span> {tags}'
                    + (f'<span class="sum">{_esc(d["summary"])}'
                       + (f' · {_esc(d["advisory"])}' if d["advisory"] else "") + "</span>"
                       if d["summary"] or d["advisory"] else "") + "</li>")
    more = (plan["pending"] or len(details)) - len(details)
    head = f"What's waiting ({len(details) + max(more, 0)}{f' · {security} security' if security else ''})"
    return (f'<details><summary>{head}</summary><ul class="uwait">{"".join(rows)}</ul>'
            + (f'<p class="why">and {more} more</p>' if more > 0 else "") + "</details>")


def _note_html(plan, number):
    """Your own note on this machine, and a small form to write or change it."""

    note, host = plan.get("note") or "", plan["host"]
    form = (f'<form class="unote" id="note-{number}" data-host="{_esc(host)}" hidden><textarea name="note" maxlength="300" '
            f'rows="2" aria-label="Note on {_esc(host)}" placeholder="e.g. game night Fridays - don\'t restart; '
            f'check the pools afterwards">{_esc(note)}</textarea><div class="u-actions"><button class="primary sm" '
            f'type="submit">Save note</button><button class="secondary sm" type="button" data-hide="note-{number}">'
            "Cancel</button></div></form>")
    return ((f'<p class="unote-text">{_esc(note)}</p>' if note else "") + form,
            f'<button class="link sm" type="button" data-show="note-{number}">{"Edit note" if note else "Add a note"}'
            "</button>")


def _machine_links(settings, row, host, devices, open_ports):
    """[(label, href)]: where to look at this machine yourself - Home Assistant's own Updates page, Proxmox's and
    Cockpit's web pages when Lanxang knows they're there, and the machine's page in Lanxang."""

    from urllib.parse import urlparse

    if row.get("source") == "homeassistant":
        base = (settings.homeassistant.url or "").rstrip("/")
        address = urlparse(base).hostname or ""
        links = [("Home Assistant's updates", f"{base}/config/updates")] if base.startswith(("http://", "https://")) \
            else []
    elif host:
        address, links = host.host, []
    else:
        return []
    device = next((d for d in devices if d.get("ip") and d.get("ip") == address), None)
    ports = set((open_ports.get(str(device["id"])) or {}).get("open") or []) if device else set()
    web = f"[{address}]" if ":" in address else address
    if host and (8006 in ports or settings.proxmox.host == host.host or (host.apply and host.apply.role == "proxmox")):
        links.append(("Proxmox", f"https://{web}:8006/"))
    if host and 9090 in ports:
        links.append(("Cockpit updates", f"https://{web}:9090/updates"))
    if device:
        links.append(("Device page", f"/devices/{int(device['id'])}"))
    return links


def _window_html(settings, host, number):
    """'Restarts 03:00-05:00 · change' and a small form: this machine's own window and its extra idle rules."""

    if not host or not host.apply or host.apply.role == "workstation":
        return "", ""
    default, own = settings.updates.apply.window, host.apply.window
    start, end = (own or default).split("-")
    rules = (("jellyfin_streams", "Wait while someone is watching Jellyfin"
              + ("" if settings.jellyfin.enabled else " (connect Jellyfin in Setup first)")),
             ("uptime_green", "Wait until its uptime checks are up"))
    boxes = "".join(f'<label><input type="checkbox" name="idle" value="{key}"{" checked" if key in host.apply.idle else ""}>'
                    f" {_esc(words)}</label>" for key, words in rules)
    form = (f'<form class="uwin" id="win-{number}" data-host="{_esc(host.name)}" hidden>'
            f'<label><input type="checkbox" name="default"{"" if own else " checked"}> Use the default window '
            f'({_esc(default)})</label><div class="uwin-times"><label>From <input type="time" name="start" '
            f'value="{_esc(start)}"></label><label>to <input type="time" name="end" value="{_esc(end)}"></label></div>'
            f'{boxes}<p class="why">Lanxang restarts it only inside this window, once it\'s idle - nothing installing, '
            "no backup, the GPU not busy, nobody at its screen - and these rules too.</p>"
            '<div class="u-actions"><button class="primary sm" type="submit">Save</button><button class="secondary sm" '
            f'type="button" data-hide="win-{number}">Cancel</button></div></form>')
    words = f"Restarts {own or default}" + ("" if own else " (default)") + (
        f" · waits for {len(host.apply.idle)} more rule{'s' if len(host.apply.idle) != 1 else ''}" if host.apply.idle
        else "")
    return form, (f'<button class="link sm" type="button" data-show="win-{number}" aria-controls="win-{number}">'
                  f"{_esc(words)} · change</button>")


def _card(row, plan, job, now, number, links=(), window=("", "")):

    payload = row["payload"]
    level, pill = _status(row, job)
    ha = payload.get("package_manager") == "homeassistant"
    facts = [payload.get("os") or ("Home Assistant" if ha else "")]
    if not ha and payload.get("package_manager") not in (None, "unsupported"):
        facts.append(f"last installed {_days_ago(payload.get('last_upgrade'), now)}")
        facts.append(f"auto-updates: {AUTO_WORDS.get(payload.get('auto_updates'), 'unknown')}")
    facts = [_esc(fact) for fact in facts if fact] + [f"checked {when(row['checked_at'], now)}"]
    extra = ""
    if row["error"]:
        extra += f'<p class="why">Last check failed: {_esc(row["error"])}</p>'
    if payload.get("reboot_required") and not job:
        why = ", ".join(payload.get("reboot_packages") or [])
        extra += '<p class="why"><span class="pill warn">restart needed</span>' + (f" for {_esc(why)}" if why else "") + "</p>"
    if ha:
        names = [f'{u["title"]} {u.get("installed") or "?"} → {u.get("latest") or "?"}' for u in payload.get("updates") or []]
        if names:
            extra += (f"<details><summary>What's waiting ({len(names)})</summary><p class=\"pkgs\">"
                      + _esc(", ".join(names)) + "</p></details>")
    else:
        names = plan["packages"]
        extra += _waiting_html(payload, plan)
    note, note_button = _note_html(plan, number) if not ha else ("", "")
    extra = note + extra

    anchor = f"plan-{number}"
    if job:
        waiting = (f' Last check: {_esc(job["waiting"])}.' if job["state"] == "waiting_window" and job["waiting"]
                   else "")
        actions = (f'<span class="why">{_esc(job["message"])}{waiting} Approved by '
                   f'{_esc(job["approved_by"] or "someone")} {when(job["approved_at"], now)} - see Recent installs.</span>'
                   + (f'<button class="secondary sm" type="button" data-resolve="{_esc(job["id"])}">Mark resolved'
                      "</button>" if job["state"] == "needs_attention" else ""))
        plan_html = ""
    elif plan["can_install"]:
        actions = (f'<button class="primary" type="button" data-show="{anchor}" aria-controls="{anchor}">'
                   "Install updates</button>")
        plan_html = _plan_html(plan, payload, anchor)
    else:
        blocked = plan["blocked"] or ""
        setup = "isn't set up" in blocked
        again = blocked.startswith("Lanxang can't see enough")
        quiet = (blocked.startswith(("Nothing to install", "Installing updates is turned off"))   # said once, at the top
                 or (ha and not names))
        allow = ha and not plan.get("allowed")
        actions = ("" if quiet else f'<span class="why">{_esc(blocked)}</span>'
                   + (f' <button class="secondary sm" type="button" data-setup="{_esc(row["host"])}">'
                      f'{"Set up installs" if setup else "Set it up again"}</button>' if setup or again else "")
                   + (' <button class="secondary sm" type="button" data-ha-allow="1">Allow installs from Lanxang'
                      "</button>" if allow else ""))
        plan_html = ""

    if ha and plan.get("allowed") and not job:
        actions += '<button class="link sm" type="button" data-ha-allow="0">Stop installs from Lanxang</button>'
    actions += window[1] + note_button
    opens = (('<p class="ulinks">Open: ' + " · ".join(
        f'<a href="{_esc(href)}"' + ("" if href.startswith("/") else ' target="_blank" rel="noopener"')
        + f">{_esc(label)}{'' if href.startswith('/') else ' ↗'}</a>" for label, href in links) + "</p>")
             if links else "")
    return (f'<article class="ucard lvl-{level}"><header><h3>{_esc(row["host"])}</h3><span class="pill {level}">{_esc(pill)}</span></header>'
            f'<p class="facts">{" · ".join(facts)}</p>{opens}{extra}'
            + (f'<div class="u-actions">{actions}</div>' if actions else "") + window[0] + plan_html + "</article>")


def _hero(rows, settings):

    if not settings.updates.enabled:
        return status_hero("?", "Update status is off", "Press Add a machine to see a machine's updates.", "unknown")
    if not rows:
        return status_hero("?", "No machines checked yet", "Press Add a machine, or Check now.", "unknown")
    waiting = [r for r in rows if (r["payload"].get("pending") or 0) > 0
               or (r["payload"].get("package_manager") == "homeassistant" and r["payload"].get("updates"))]
    security = [r for r in waiting if (r["payload"].get("security") or 0) > 0]
    restart = [r for r in rows if r["payload"].get("reboot_required")]
    failing = [r for r in rows if r["error"]]
    needs = {r["host"] for r in waiting + restart + failing}
    if not needs:
        return status_hero("", f"All {plural(len(rows), 'machine')} up to date" if len(rows) > 1
                           else "Up to date", "", "ok")
    parts = []
    if security:
        parts.append(f"{len(security)} with security fixes")
    if restart:
        parts.append(f"{len(restart)} need{'s' if len(restart) == 1 else ''} a restart")
    if failing:
        parts.append(f"{len(failing)} couldn't be checked")
    return status_hero(len(needs), f"{plural(len(needs), 'machine')} need{'s' if len(needs) == 1 else ''} attention",
                       " · ".join(parts), "attention")


def _jobs_html(jobs, now):

    if not jobs:
        return ""
    rows = []
    for job in jobs:
        live = job["state"] in LIVE
        level = {"done": "warn" if job["restart_needed"] else "ok", "failed": "bad", "needs_attention": "bad",
                 "cancelled": "off"}.get(job["state"], "busy")
        label = ("Done - restart needed" if job["state"] in ("done", "cancelled") and job["restart_needed"]
                 else STATE_WORDS[job["state"]])
        cancel = (f' <button class="secondary sm" type="button" data-cancel="{_esc(job["id"])}">'
                  f'{"Cancel the restart" if job["state"] == "waiting_window" and not job["in_window"] else "Cancel"}'
                  "</button>" if job["state"] in CANCELLABLE else
                  f' <button class="secondary sm" type="button" data-resolve="{_esc(job["id"])}">Mark resolved</button>'
                  if job["state"] == "needs_attention" else "")
        details = ""
        if job["state"] == "waiting_window" and job["checked_at"] and job["waiting"]:
            details += f'<div class="why">Last check {when(job["checked_at"], now)}: {_esc(job["waiting"])}.</div>'
        if job["state"] == "waiting_window" and job["missed_nights"]:
            details += f'<div class="why">Windows missed so far: {job["missed_nights"]}.</div>'
        log = (f'<details{" open" if live else ""}><summary>Log</summary><pre>{_esc(job["log"])}</pre></details>'
               if job["log"] or live else "")
        follow = f' data-follow="{_esc(job["id"])}"' if live else ""
        rows.append(f'<tr{follow}>'
                    f'<td data-label="Machine"><strong>{_esc(job["host"])}</strong></td>'
                    f'<td data-label="Result"><span class="pill {level}">{_esc(label)}</span>{cancel}'
                    f'<div class="u-message">{_esc(job["message"])}</div>{details}{log}</td>'
                    f'<td data-label="Updates">{len(job["packages"])}</td>'
                    f'<td data-label="Approved">{_esc(job["approved_by"] or "-")}, {when(job["approved_at"], now)}</td></tr>')
    return ('<h2>Recent installs</h2><div class="table-wrap"><table class="ujobs stack"><thead><tr><th>Machine</th>'
            '<th>Result</th><th>Updates</th><th>Approved</th></tr></thead><tbody>' + "".join(rows) + "</tbody></table></div>")


def _window_now(window, tz, now):
    """'open now, until 05:00' or 'closed, opens in 9 h 12 min' for a window like 03:00-05:00 in tz."""

    from lanxang.alerts.quiet import local
    from lanxang.updates.jobs import window_start

    first, end = window.split("-")
    if window_start(window, tz, now):
        return f"open now, until {end}"
    here = local(now, tz)
    opens = datetime.combine(here.date(), time.fromisoformat(first), here.tzinfo)
    opens += timedelta(days=1) if opens <= here else timedelta()
    hours, minutes = divmod(int((opens - here).total_seconds()) // 60, 60)
    return f"closed, opens in {f'{hours} h ' if hours else ''}{minutes} min"


def _restarts_html(settings, jobs, now):
    """The restart window right now, the machines waiting for it, "Check if they're ready" and - when every one
    is idle - "Restart all now", which opens their window early (jobs.restart_now)."""

    from lanxang.updates.jobs import NOW_LASTS, OPEN, _held, _host, _when, window_of

    if not settings.updates.apply.enabled:
        return ""
    tz, open_jobs = settings.notify.timezone, [j for j in jobs if j["state"] in OPEN]
    default = settings.updates.apply.window
    head = (f'<p class="why">Restart window {_esc(default)} ({_esc(tz or "UTC")}): '
            f'<b>{_esc(_window_now(default, tz, now))}</b>.</p>')
    held = _held(open_jobs)
    waiting = [j for j in open_jobs if j["state"] == "waiting_window"]
    if not waiting:
        return (f'<section class="urest" id="u-restarts"><h2>Restarts</h2>{head}'
                f'<p class="why">{_esc(held) or "No machine is waiting for a restart."}</p></section>')
    early = [j["restart_now_at"] for j in waiting if j["restart_now_at"] and now - j["restart_now_at"] < NOW_LASTS]
    count, rows = len(waiting), []
    for job in waiting:
        host = _host(settings, job["host"])
        own = window_of(settings, host) if host else default
        last = (f' · last check {when(job["checked_at"], now)}: {_esc(job["waiting"] or "idle")}'
                if job["checked_at"] else "")
        rows.append(f'<li data-host="{_esc(job["host"])}"><span class="nm">{_esc(job["host"])}</span>'
                    f'<span class="why">{"" if own == default else f" · own window {_esc(own)}"}{last}</span>'
                    '<span class="u-ready"></span></li>')
    now_note = (f'<p class="why">Restart now is on until {_esc(_when(max(early) + NOW_LASTS, settings))}: each '
                "machine restarts once it's idle, one at a time.</p>" if early else "")
    buttons = ("" if held or len(early) == count else
               '<div class="u-actions"><button class="secondary" type="button" id="u-ready">Check if they\'re ready'
               f'</button><button class="primary" type="button" id="u-now" data-show="u-now-ok" hidden>Restart all '
               f'{count} now</button></div><div class="uplan" id="u-now-ok" hidden><p><span id="u-now-what">This restarts '
               f'{plural(count, "machine")} now instead of in the night window.</span> One at a time, the Lanxang '
               "machine last, each only while it's idle. If one doesn't come back as it was, the rest wait until you "
               'Mark resolved.</p><div class="u-actions"><button class="primary" type="button" id="u-now-yes">'
               'Yes, restart them now</button><button class="secondary" type="button" data-hide="u-now-ok">Not now'
               "</button></div></div>")
    return (f'<section class="urest" id="u-restarts"><h2>Restarts</h2>{head}'
            f'<p class="why">Waiting for a restart: {plural(count, "machine")}.</p>'
            f'<ul class="uwait">{"".join(rows)}</ul>'
            + (f'<p class="why bad">{_esc(held)}</p>' if held else "") + now_note
            + f'<p class="why" id="u-ready-msg" role="status"></p>{buttons}</section>')


ROLE_CHOICES = (
    (READ_ONLY, "Show its updates only", "Lanxang reads what's waiting. It can't change anything there."),
    ("server", "Server", "Installs when you approve; restarts in the restart window, when it's idle."),
    ("proxmox", "Proxmox host", "The same, with Proxmox's own upgrade command."),
    ("workstation", "Workstation or desktop", "Installs when you approve; never restarts it."),
    ("lanxang-host", "The machine Lanxang runs on", "Like a server, restarted after all the others."),
)


SKIP_KINDS = ("network", "phone", "tv", "iot")     # SSH open there is a switch or a gadget, not a Linux machine
SKIP_NAMES = ("bmc", "idrac", "ilo", "ipmi")        # a server's management board answers SSH too
SERVER_KINDS = ("server", "vm", "lxc")


def _inventory():
    """(devices, open ports by device id) from the inventory and the port watch; (None, {}) when they can't be read."""

    try:
        from lanxang.devices.store import InventoryStore
        from lanxang.posture.store import PostureStore

        return (InventoryStore().devices(),
                ((PostureStore().statuses().get("ports") or {}).get("detail") or {}).get("devices") or {})
    except Exception:
        return None, {}


def _known_machines(settings, devices=None, open_ports=None):
    """(listed, found) for the Add a machine picker: the machines already on Updates, and machines on the network
    with SSH open (or known servers, VMs and containers) that aren't on it yet. Any source that fails is left out."""

    listed = [{"name": h.name, "host": h.host, "port": h.port, "role": h.apply.role if h.apply else READ_ONLY,
               "suggest": h.apply.role if h.apply else "proxmox" if settings.proxmox.host == h.host else "server"}
              for h in settings.updates.hosts]
    if devices is None or open_ports is None:
        devices, open_ports = _inventory()
        if devices is None:
            return listed, []
    from urllib.parse import urlparse

    desktops = {d.get("ip") for d in devices if d.get("kind") == "workstation"}
    for machine in listed:
        if machine["suggest"] == "server" and machine["host"] in desktops:
            machine["suggest"] = "workstation"

    taken = {h["host"] for h in listed} | {h["name"].lower() for h in listed}
    ha = urlparse(settings.homeassistant.url).hostname or ""   # Home Assistant has its own card
    taken |= {ha, ha.split(".")[0]}                             # by address, or by name (homeassistant.lan)
    found = []
    for device in devices:
        ip, kind = device.get("ip"), device.get("kind")
        ssh = 22 in ((open_ports.get(str(device.get("id"))) or {}).get("open") or [])
        name = str(device.get("name") or ip)
        if (not ip or device.get("state") == "ignored" or ip in taken or name.lower() in taken
                or any(word in name.lower().split() for word in SKIP_NAMES)
                or not ((ssh and kind not in SKIP_KINDS) or kind in SERVER_KINDS)):
            continue
        found.append({"name": name, "host": ip, "port": 22, "role": "workstation" if kind == "workstation" else "server"})
    return listed, sorted(found, key=lambda m: m["name"].lower())[:100]


def _pick_html(settings):

    listed, found = _known_machines(settings)
    if not listed and not found:
        return ""

    def options(machines):
        return "".join(f'<option data-name="{_esc(m["name"])}" data-host="{_esc(m["host"])}" data-port="{m["port"]}" '
                       f'data-role="{_esc(m["role"])}" data-suggest="{_esc(m.get("suggest") or m["role"])}">'
                       f'{_esc(m["name"])} - {_esc(m["host"])}</option>' for m in machines)

    return ('<label class="f" style="margin-bottom:10px">Which machine?<select id="u-add-pick">'
            '<option value="">A new machine - type its details</option>'
            + (f'<optgroup label="Already on Updates (set it up again, or allow installs)">{options(listed)}</optgroup>'
               if listed else "")
            + (f'<optgroup label="Found on your network">{options(found)}</optgroup>' if found else "")
            + "</select></label>")


def _add_html(settings):
    """Add a machine: name, address, what Lanxang may do, how it gets in this once; then a log of each step."""

    from lanxang.config import local
    from lanxang.updates import apply
    from lanxang.updates.collect import public_key
    read = public_key()
    write = apply.apply_key() if read else None
    commands = "".join(
        f'<div data-for="{kind}"><pre id="u-cmd-{kind}"><code>{_esc(apply.setup_command(read, key))}</code></pre>'
        f'<button class="secondary sm" type="button" data-copy="u-cmd-{kind}">Copy</button></div>'
        for kind, key in (("read", None), ("install", write)) if read and (kind == "read" or key))
    if not read:
        commands = "<p class=\"why\">ssh-keygen isn't installed where Lanxang runs, so it has no key to give.</p>"
    locked = ('<p class="why">Your machines are listed in the config file (updates.hosts in lanxang.yaml): add the '
              "new one there, or move the list out of the file to add machines here.</p>"
              if local.locked(("updates", "hosts")) else "")
    roles = "".join(f'<label class="choice"><input type="radio" name="role" value="{_esc(value)}"'
                    f'{" checked" if value == "server" else ""}><span>{_esc(title)}<small>{_esc(text)}</small></span></label>'
                    for value, title, text in ROLE_CHOICES)
    return ('<section class="uadd" id="u-add" hidden aria-labelledby="u-add-title"><h2 id="u-add-title">Add a machine</h2>'
            "<p>Lanxang sets it up once: a key that can only read its updates, and - if you allow installs - a second "
            "key that can only run Lanxang's install script. Each step shows below as it runs.</p>" + locked
            + f'<form id="u-add-form" data-readonly="{_esc(READ_ONLY)}" autocomplete="off">{_pick_html(settings)}'
            '<div class="row">'
            '<label class="f">Name<input name="name" required placeholder="media-server" maxlength="60"></label>'
            '<label class="f">Address<input name="host" required placeholder="192.0.2.10" maxlength="253"></label>'
            '<label class="f">SSH port<input name="port" inputmode="numeric" placeholder="22" maxlength="5"></label></div>'
            f'<fieldset><legend>What may Lanxang do there?</legend><div class="choices">{roles}</div></fieldset>'
            '<label class="choice" style="margin:0 0 12px"><input type="checkbox" name="drives"><span>Also show its drives'
            "<small>Temperature, life left and pools on the Servers page. Adds a small timer there that only reads, and "
            "smartmontools if it is missing. Pasting the command instead? Add --drives to its end.</small></span></label>"
            '<fieldset><legend>How does Lanxang get in, this once?</legend><div class="choices">'
            '<label class="choice"><input type="radio" name="method" value="password" checked><span>With an admin '
            "password<small>Easiest: Lanxang signs in once and runs the setup.</small></span></label>"
            '<label class="choice"><input type="radio" name="method" value="command"><span>I\'ll paste a command'
            "<small>You run it on the machine; Lanxang then checks it.</small></span></label></div>"
            '<div data-method="password" class="row" style="margin-top:10px">'
            '<label class="f">Admin user<input name="admin_user" placeholder="root, or a user who can sudo" autocomplete="off"></label>'
            '<label class="f">Password<input name="admin_password" type="password" autocomplete="new-password"></label>'
            '<span class="why" style="align-self:end">Used for this one connection, never stored.</span></div>'
            '<div data-method="command" hidden><p class="why">On the machine, as a user who can sudo, run this - then '
            f"press Add machine:</p>{commands}</div></fieldset>"
            '<div class="u-actions" style="margin-top:14px"><button class="primary" type="submit" id="u-add-go">Add machine'
            '</button><button class="secondary" type="button" data-hide="u-add">Close</button>'
            '<button class="secondary" type="button" id="u-add-done" hidden onclick="location.reload()">Show its card'
            '</button></div><p id="u-add-msg" class="why" role="alert" style="color:var(--red)"></p></form>'
            '<div class="uterm" id="u-add-log" role="log" aria-live="polite" hidden></div></section>')


def render_updates_page(settings, rows, jobs, now=None):
    """rows: lanxang.updates.overview(); jobs: JobStore().recent()."""

    from lanxang.updates.jobs import OPEN, plan

    now = now or utcnow()
    open_jobs = {job["host"]: job for job in reversed(jobs) if job["state"] in OPEN}
    order = {"bad": 0, "busy": 1, "warn": 2, "off": 3, "ok": 4}
    rows = sorted(rows, key=lambda r: (order[_status(r, open_jobs.get(r["host"]))[0]], r["host"].lower()))
    devices, open_ports = _inventory()
    devices = devices or []
    hosts = {h.name: h for h in settings.updates.hosts}
    cards = "".join(_card(row, plan(settings, row, open_jobs.get(row["host"])), open_jobs.get(row["host"]), now, i,
                          _machine_links(settings, row, hosts.get(row["host"]), devices, open_ports),
                          _window_html(settings, hosts.get(row["host"]), i))
                    for i, row in enumerate(rows))
    installs = settings.updates.apply.enabled
    how = ('<details class="u-how"><summary>How installing works</summary><ul>'
           "<li>Nothing is installed until you press <b>Approve and install</b> on a machine.</li>"
           "<li>Lanxang reaches each machine with a key that can only run one small script: install updates, report "
           "back, revoke itself. It can't run anything else.</li>"
           "<li>When an install needs a restart, Lanxang waits for the machine's restart window "
           f"(default {_esc(settings.updates.apply.window)}) and restarts it only when it's idle: nothing installing, "
           "no backup running, the GPU not busy, nobody signed in at its screen - and any rule you added, like no "
           "Jellyfin streams. One machine at a time; the Lanxang machine last.</li>"
           "<li>Don't want to wait for the night? Under <b>Restarts</b>, <b>Check if they're ready</b> asks each "
           "waiting machine; when all are idle, <b>Restart all now</b> opens their window early (for 2 hours) - the "
           "same rules apply.</li>"
           "<li>Afterwards it checks the machine came back with everything that ran before: its containers and "
           "guests, disks, services, RAID and pools, GPUs, the new kernel and its uptime checks. If something is "
           "missing 10 minutes after it answers (or it doesn't answer), it tells you what and restarts nothing else "
           "until you press <b>Mark resolved</b>. Workstations are never restarted.</li>"
           "<li>A GPU driver installs in the window too, right before the restart: until a restart the GPU won't "
           "start new work.</li>"
           "<li>Home Assistant installs its own updates when you approve them on its card, one at a time with a "
           "backup first, and restarts itself - no window.</li>"
           "<li>Add a machine with <b>Add a machine</b> above. Change or remove one, or revoke its install rights, "
           "on the <a href=\"/settings#updates\">Setup page</a>.</li>"
           "</ul></details>") if settings.updates.enabled else ""
    body = (STYLE + _hero(rows, settings)
            + ('<div class="u-top"><button class="primary" type="button" data-show="u-add" aria-controls="u-add">'
               'Add a machine</button>' + ('<button class="secondary" type="button" id="u-refresh">Check now</button>'
                                          if settings.updates.enabled else "")
               + ("" if installs or not settings.updates.enabled else '<span class="why muted">Installing from here '
                  "is off - add a machine with a role that installs, or give one a role in "
                  '<a href="/settings#updates">Setup</a>.</span>')
               + "".join(f'<span class="pill bad">Restarts paused</span><span class="why">{_esc(job["host"])} didn\'t '
                         "come back as it was after its restart - Mark resolved on it once you've looked.</span>"
                         for job in jobs[:50] if job["state"] == "needs_attention")[:2000] + "</div>")
            + _add_html(settings)
            + '<p id="u-msg" role="status"></p>' + _restarts_html(settings, jobs, now) + how
            + (ask_chips(CHIPS) if rows else "")
            + (f'<div class="u-grid">{cards}</div>' if cards else "")
            + _jobs_html(jobs, now) + SCRIPT)
    return render_page("Updates", body, active="updates")


# --- routes


def get(path, query):

    from lanxang.updates.jobs import JobStore, advance

    params = parse_qs(query)
    if path == "/api/updates/add":
        from lanxang.web.add_machine import ADD
        return 200, ADD.state()
    if path == "/api/updates/job":
        store = JobStore()
        job = store.get((params.get("id") or [""])[0])
        if job is None:
            return 404, {"error": "no such job"}
        if job["state"] in ("approved", "installing"):        # the page follows it live: one step now (scan
                                                                # follows a restart, once a minute)
            from lanxang.updates import UpdateStore
            job = advance(load_config(), job, utcnow(), store, UpdateStore())
        return 200, {k: (v.isoformat() if isinstance(v, datetime) else v) for k, v in job.items()}
    return 404, {"error": "not found"}


def save_note(name, note):
    """Write (or clear) the owner's note on one machine, in the Setup-saved settings. None, or why it can't."""

    from lanxang.config import local
    from lanxang.config.local import config_name

    if local.locked(("updates", "hosts")):
        return f"Your machines are listed in {config_name()} - write the note there (note: under the machine)."
    hosts = (local.read_settings().get("updates") or {}).get("hosts") or []
    entry = next((h for h in hosts if isinstance(h, dict) and h.get("name") == name), None)
    if entry is None:
        return f"{name or '(blank)'} isn't on the list."
    note = " ".join(note.split())[:300]                     # one line, as shown
    if note:
        entry["note"] = note
    else:
        entry.pop("note", None)
    local.save_settings({"updates": {"hosts": hosts}})
    return None


def save_window(name, window, idle):
    """This machine's own restart window ("" = the default) and extra idle rules, in the Setup-saved settings. None,
    or why it can't."""

    from pydantic import ValidationError

    from lanxang.config import local
    from lanxang.config.local import config_name
    from lanxang.config.models import ApplyHost

    if local.locked(("updates", "hosts")):
        return f"Your machines are listed in {config_name()} - set the window there (apply: window: under the machine)."
    hosts = (local.read_settings().get("updates") or {}).get("hosts") or []
    entry = next((h for h in hosts if isinstance(h, dict) and h.get("name") == name), None)
    if entry is None or not isinstance(entry.get("apply"), dict):
        return f"{name or '(blank)'} doesn't install updates from here."
    try:
        checked = ApplyHost(role=entry["apply"].get("role") or "server", window=window, idle=idle)
    except ValidationError:
        return "A window looks like 03:00 to 05:00 (start and end different)."
    entry["apply"] = {**entry["apply"], "window": checked.window, "idle": list(checked.idle)}
    if not checked.window:
        entry["apply"].pop("window")
    if not checked.idle:
        entry["apply"].pop("idle")
    local.save_settings({"updates": {"hosts": hosts}})
    return None


def allow_homeassistant(on):
    """Turn installing Home Assistant's updates from Servers > Updates on or off. None, or why it can't."""

    from lanxang.config import local
    from lanxang.config.local import config_name

    if local.locked(("updates", "apply", "homeassistant")):
        return f"This is set in {config_name()} (updates: apply: homeassistant:) - change it there."
    local.save_settings({"updates": {"apply": {"homeassistant": bool(on)}}})
    return None


def handle_post(path, body, user=""):

    from lanxang.updates import UpdateStore
    from lanxang.updates.jobs import JobStore, advance, approve, cancel, readiness, resolve, restart_now

    body = body if isinstance(body, dict) else {}
    if path == "/api/updates/add":
        from lanxang.web.add_machine import ADD
        ok, error = ADD.start(body)
        return (200, {"ok": True}) if ok else (400, {"error": error})
    if path == "/api/updates/note":
        error = save_note(str(body.get("host") or ""), str(body.get("note") or ""))
        return (400, {"error": error}) if error else (200, {"ok": True})
    if path == "/api/updates/window":
        idle = body.get("idle") if isinstance(body.get("idle"), list) else []
        error = save_window(str(body.get("host") or ""), str(body.get("window") or ""), [str(i) for i in idle])
        return (400, {"error": error}) if error else (200, {"ok": True})
    if path == "/api/updates/ha-allow":
        error = allow_homeassistant(body.get("on") is True)
        return (400, {"error": error}) if error else (200, {"ok": True})
    now, store = utcnow(), JobStore()
    if path in ("/api/updates/cancel", "/api/updates/resolve"):
        job_id = str(body.get("id") or "")
        ok, error = cancel(store, job_id, now) if path.endswith("cancel") else resolve(store, job_id, user or "web", now)
        return (200, {"ok": True}) if ok else (400, {"error": error})
    if path == "/api/updates/ready":
        held, machines = readiness(load_config(), store)
        return 200, {"held": held, "machines": machines,
                     "ready": bool(machines) and not held and not any(m["reasons"] for m in machines)}
    if path == "/api/updates/restart-now":
        hosts = body.get("hosts")
        hosts = [str(h) for h in hosts] if isinstance(hosts, list) else None
        count, error = restart_now(load_config(), store, now, user or "web", hosts=hosts)
        return (400, {"error": error}) if error else (200, {"ok": True, "count": count})

    settings, status = load_config(), UpdateStore()
    if not settings.updates.enabled:
        return 400, {"error": "Update status is turned off."}
    only = body.get("only")
    only = [str(item) for item in only] if isinstance(only, list) else None
    job, error = approve(settings, str(body.get("host") or ""), user or "web", now, store, status, only=only)
    if error:
        return 400, {"error": error}
    job = advance(settings, job, now, store, status)              # start it now, not at the next minute
    return (200, {"ok": True, "id": job["id"], "state": job["state"]}) if job["state"] != "failed" \
        else (400, {"error": job["message"], "id": job["id"]})
