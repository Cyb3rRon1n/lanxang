"""
/updates (Servers > Updates): one card per machine - is it up to date, what's waiting, does it need a restart - with
an Install updates button that opens the plan (what will be installed, whether and when a restart follows) and an
Approve button. Below: recent installs with their live log, Cancel while nothing was sent, and Mark resolved for a
machine that didn't come back. Nothing installs or restarts without Approve; see lanxang.updates.jobs.
"""

from datetime import datetime
from urllib.parse import parse_qs

from lanxang.clock import utcnow
from lanxang.config.loader import load_config
from lanxang.web.blocks import status_hero
from lanxang.updates.jobs import CANCELLABLE
from lanxang.web.render import _esc, ask_chips, plural, render_page, when

CHIPS = ("Which machines need updates?", "Does anything need a restart?")
AUTO_WORDS = {"full": "on", "security": "security fixes only", "off": "off"}
COMMANDS = {"apt": "apt-get upgrade", "proxmox": "apt-get full-upgrade (what Proxmox VE asks for)", "dnf": "dnf upgrade"}
STATE_WORDS = {"approved": "Starting", "installing": "Installing", "waiting_window": "Waiting for its window",
               "restarting": "Restarting", "needs_attention": "Needs attention", "done": "Done", "failed": "Failed",
               "cancelled": "Cancelled"}
LIVE = ("approved", "installing", "restarting")          # the page follows these every few seconds

STYLE = """<style>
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
document.addEventListener("click", function (event) {
  var b = event.target.closest("button"); if (!b) return;
  if (b.dataset.show) { var plan = document.getElementById(b.dataset.show); plan.hidden = !plan.hidden;
                        if (!plan.hidden) plan.querySelector("[data-approve]").focus(); return; }
  if (b.dataset.hide) { document.getElementById(b.dataset.hide).hidden = true; return; }
  if (b.dataset.approve) { post("/api/updates/install", {host: b.dataset.approve}, b, "Starting..."); return; }
  if (b.dataset.cancel) { post("/api/updates/cancel", {id: b.dataset.cancel}, b, "Cancelling..."); return; }
  if (b.dataset.resolve) { post("/api/updates/resolve", {id: b.dataset.resolve}, b, "Saving..."); return; }
  if (b.id === "u-refresh") { post("/api/updates/refresh", {}, b, "Checking every machine..."); }
});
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


def _plan_html(plan, payload, anchor):

    count = plan["pending"]
    items = []
    if plan["security"]:
        items.append(f"{plural(plan['security'], 'security fix', 'security fixes')} among them.")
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


def _card(row, plan, job, now, number):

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
    else:
        names = plan["packages"]
    if names:
        more = (plan["pending"] or len(names)) - len(names)
        extra += (f"<details><summary>What's waiting ({len(names) + max(more, 0)})</summary><p class=\"pkgs\">"
                  + _esc(", ".join(names)) + (f" and {more} more" if more > 0 else "") + "</p></details>")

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
        quiet = (blocked.startswith(("Nothing to install", "Installing updates is turned off"))   # said once, at the top
                 or (blocked.startswith("Home Assistant") and not names))
        actions = ("" if quiet else f'<span class="why">{_esc(blocked)}</span>'
                   + (' <a class="btn sm" href="/settings#updates">Set up installs</a>' if setup else ""))
        plan_html = ""

    return (f'<article class="ucard lvl-{level}"><header><h3>{_esc(row["host"])}</h3><span class="pill {level}">{_esc(pill)}</span></header>'
            f'<p class="facts">{" · ".join(facts)}</p>{extra}'
            + (f'<div class="u-actions">{actions}</div>' if actions else "") + plan_html + "</article>")


def _hero(rows, settings):

    if not settings.updates.enabled:
        return status_hero("?", "Update status is off", "Add your machines on the Setup page to see their updates.",
                           "unknown")
    if not rows:
        return status_hero("?", "No machines checked yet", "Add them on the Setup page, then press Check now.", "unknown")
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


def render_updates_page(settings, rows, jobs, now=None):
    """rows: lanxang.updates.overview(); jobs: JobStore().recent()."""

    from lanxang.updates.jobs import OPEN, plan

    now = now or utcnow()
    open_jobs = {job["host"]: job for job in reversed(jobs) if job["state"] in OPEN}
    order = {"bad": 0, "busy": 1, "warn": 2, "off": 3, "ok": 4}
    rows = sorted(rows, key=lambda r: (order[_status(r, open_jobs.get(r["host"]))[0]], r["host"].lower()))
    cards = "".join(_card(row, plan(settings, row, open_jobs.get(row["host"])), open_jobs.get(row["host"]), now, i)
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
           "<li>Afterwards it checks the machine came back. If it didn't, it tells you and restarts nothing else "
           "until you press <b>Mark resolved</b>. Workstations are never restarted.</li>"
           "<li>A GPU driver installs in the window too, right before the restart: until a restart the GPU won't "
           "start new work.</li>"
           "<li>Add machines, or allow installs on them, on the <a href=\"/settings#updates\">Setup page</a>.</li>"
           "</ul></details>") if settings.updates.enabled else ""
    body = (STYLE + _hero(rows, settings)
            + ('<div class="u-top"><button class="secondary" type="button" id="u-refresh">Check now</button>'
               + ("" if installs else '<span class="why muted">Installing from here is off - '
                  '<a href="/settings#updates">turn it on in Setup</a>.</span>')
               + "".join(f'<span class="pill bad">Restarts paused</span><span class="why">{_esc(job["host"])} didn\'t '
                         "come back after its restart - Mark resolved on it once you've looked.</span>"
                         for job in jobs[:50] if job["state"] == "needs_attention")[:2000] + "</div>"
               if settings.updates.enabled else "")
            + '<p id="u-msg" role="status"></p>' + how
            + (ask_chips(CHIPS) if rows else "")
            + (f'<div class="u-grid">{cards}</div>' if cards else "")
            + _jobs_html(jobs, now) + SCRIPT)
    return render_page("Updates", body, active="updates")


# --- routes


def get(path, query):

    from lanxang.updates.jobs import JobStore, advance

    params = parse_qs(query)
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


def handle_post(path, body, user=""):

    from lanxang.updates import UpdateStore
    from lanxang.updates.jobs import JobStore, advance, approve, cancel, resolve

    body = body if isinstance(body, dict) else {}
    now, store = utcnow(), JobStore()
    if path in ("/api/updates/cancel", "/api/updates/resolve"):
        job_id = str(body.get("id") or "")
        ok, error = cancel(store, job_id, now) if path.endswith("cancel") else resolve(store, job_id, user or "web", now)
        return (200, {"ok": True}) if ok else (400, {"error": error})

    settings, status = load_config(), UpdateStore()
    if not settings.updates.enabled:
        return 400, {"error": "Update status is turned off."}
    job, error = approve(settings, str(body.get("host") or ""), user or "web", now, store, status)
    if error:
        return 400, {"error": error}
    job = advance(settings, job, now, store, status)              # start it now, not at the next minute
    return (200, {"ok": True, "id": job["id"], "state": job["state"]}) if job["state"] != "failed" \
        else (400, {"error": job["message"], "id": job["id"]})
