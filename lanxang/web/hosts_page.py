"""
Servers > Overview: what needs a look first, then one small card per machine, the drives picture with the other
storage beside it, and the containers and Proxmox guests folded away. Pure renderer over data server.py already
gathers for Home (build_hosts / build_storage) plus the latest topology, update status and uptime checks.
"""

import re

from lanxang.config import local
from lanxang.health.alerts import container_problem, container_state
from lanxang.web import render
from lanxang.web.blocks import sparkline
from lanxang.web.render import _esc, plural


FILLING_PERCENT = 85        # storage this full is worth a look; from home_page.WARN_PERCENT (90) it is a problem


HOSTS_STYLE = """
<style>
.hbox { background:var(--surface); border:1px solid var(--line); border-radius:14px; padding:16px; }
.hbox.warn { border-color:var(--red); }
.hbox h2 { margin:0 0 10px; font-size:1rem; border:0; padding:0; display:flex; gap:8px; align-items:center; }
.meter { display:grid; grid-template-columns:48px 1fr 44px auto; gap:8px; align-items:center; font-size:.8125rem; margin:6px 0; }
.meter .track { height:8px; border-radius:4px; background:var(--surface2); overflow:hidden; }
.meter .fill { height:100%; background:var(--green); }
.meter .fill.mid { background:var(--orange); } .meter .fill.high { background:var(--red); }
.hbox .bad { color:var(--bad-text); font-size:.8125rem; }
.dot { width:9px; height:9px; border-radius:50%; background:var(--muted); display:inline-block; flex:none; }
.dot.ok { background:var(--green); } .dot.warn { background:var(--orange); } .dot.down { background:var(--red); }
.srow { display:flex; justify-content:space-between; gap:8px; padding:5px 0; border-top:1px solid var(--line); font-size:.875rem; }
.srow:first-of-type { border-top:0; } .srow.warn span:last-child { color:var(--bad-text); }
.look { background:var(--surface); border:1px solid var(--line); border-left:4px solid var(--orange); border-radius:12px; padding:12px 16px; margin:0 0 14px; }
.look.fine { border-left-color:var(--green); } .look.fine p { margin:0; } .look h2 { margin:0 0 4px; padding:0; border:0; font-size:1rem; }
.look ul { list-style:none; margin:0; padding:0; } .look li { display:flex; flex-wrap:wrap; gap:4px 12px; align-items:center; padding:7px 0; border-top:1px solid var(--line); font-size:.875rem; }
.look li:first-child { border-top:0; } .look .what { flex:1 1 220px; min-width:0; overflow-wrap:anywhere; } .look small, .fold small { color:var(--muted); font-size:.8125rem; }
.look li a, .look li button, .fold .off button { font-size:.8125rem; } .look li button, .fold .off button { min-height:30px; margin:0; padding:2px 10px; }
.mgrid { display:grid; grid-template-columns:repeat(auto-fill,minmax(230px,1fr)); gap:12px; margin:0 0 14px; } .mgrid .hbox { padding:12px 14px; }
.mgrid .hbox h2 { font-size:.9375rem; margin-bottom:6px; overflow-wrap:anywhere; } .mgrid .hbox p { margin:6px 0 0; font-size:.8125rem; }
.mgrid .meter { grid-template-columns:36px 1fr 36px auto; font-size:.75rem; margin:4px 0; } .mgrid .meter .track { height:5px; }
.dzone { display:flex; flex-wrap:wrap; gap:0 14px; align-items:flex-start; } #overview-drives { max-width:100%; }
.dzone > .hbox { flex:1 1 240px; padding:12px 14px; margin:0 0 14px; } .dzone > .hbox h2 { font-size:.9375rem; } .dzone .srow { font-size:.8125rem; }
.fold, details.raw { background:var(--surface); border:1px solid var(--line); border-radius:12px; padding:0 16px; margin:0 0 12px; }
.fold > summary, details.raw > summary { padding:12px 0; cursor:pointer; font-size:.9375rem; font-weight:600; } .fold > summary small { font-weight:400; }
.fold h3 { margin:6px 0 2px; font-size:.8125rem; color:var(--muted); font-weight:500; } .fold .names { display:flex; flex-wrap:wrap; gap:0 14px; margin:0 0 10px; font-size:.8125rem; }
.fold .names > * { display:inline-flex; align-items:center; gap:6px; min-height:28px; } .fold .names button { border:0; background:none; padding:0; margin:0; font:inherit; color:var(--text); }
.fold .names button:hover { text-decoration:underline; } .fold .names .dot { width:7px; height:7px; } .fold .off { margin:0 0 10px; font-size:.8125rem; }
@media (max-width:600px) { .mgrid { grid-template-columns:1fr 1fr; gap:8px; } .mgrid .hbox { padding:10px; } .mgrid .meter svg { display:none; } .mgrid .meter { grid-template-columns:34px 1fr 34px; }
  .look .what { flex-basis:100%; } .fold .names > * { min-height:36px; } .look li button, .fold .off button { min-height:36px; } #overview-drives { width:100%; } }
</style>
"""


def _meter(label, value, points=None, name=""):
    """A usage bar with the last 24 h as a small line beside it (left out when there is no history)."""

    if value is None:
        return ""
    level = "high" if value >= 90 else "mid" if value >= 75 else ""
    line = sparkline(points or [], f"{name} {label} over 24 h", width=64)

    return (f'<div class="meter"><span>{label}</span><div class="track"><div class="fill {level}" '
            f'style="width:{max(0, min(100, value))}%"></div></div><span>{value}%</span>{line}</div>')


def build_history(samples, scans, host_name, node_names=None):
    """
    {name: {"cpu": [...], "mem": [...], "disk": [...]}} oldest first, for render_hosts_summary(): this host from
    lanxang.host.sample payloads, each Proxmox node from lanxang.proxmox.scan.completed (percentages, names mapped
    through node_names the way /trends does). samples/scans: [(time, payload)].
    """

    history = {}
    if samples:
        history[host_name] = {key: [payload.get(key) for _, payload in samples] for key in ("cpu", "mem", "disk")}

    for _, payload in scans:
        for node in payload.get("nodes", []):
            if "maxmem" not in node:
                continue
            row = history.setdefault((node_names or {}).get(node["name"], node["name"]),
                                     {"cpu": [], "mem": [], "disk": []})
            row["cpu"].append(node["cpu"] * 100 if node.get("cpu") is not None else None)   # missing isn't 0%
            row["mem"].append(_pct(node.get("mem"), node.get("maxmem")))
            row["disk"].append(_pct(node.get("disk"), node.get("maxdisk")))

    return history


def _pct(used, total):

    return used / total * 100 if used is not None and total else None


def _host_box(row, history=None):

    state = "warn" if row["problems"] else ""
    lines = (history or {}).get(row["name"]) or {}
    body = "".join(_meter(label, row[key], lines.get(key), row["name"])
                   for label, key in (("CPU", "cpu"), ("RAM", "mem"), ("Disk", "disk")))
    body += f'<p class="muted">{_esc(row["detail"])}</p>' if row["detail"] else ""

    return (f'<section class="hbox {state}"><h2><span class="dot {"warn" if state else "ok"}"></span>'
            f'{_esc(row["name"])}</h2>{body}</section>')


def machine_rows(settings, latest_down, known, load=None):
    """
    Cards for the machines Lanxang only knows from their uptime checks and the Updates page: {"name", "detail", "problems"}. A machine is one
    from the Updates page; its checks are those on its address or with its name in theirs. latest_down(check) -> True,
    False, or None when there is no recent result. known: names that already have a card.
    load: machine_load.latest().
    """

    out, taken = [], {name.lower() for name in known}
    for host in settings.updates.hosts if settings.updates.enabled else []:
        if host.name.lower() in taken:
            continue
        checks = [c for c in settings.uptime.checks
                  if re.search(rf"(^|//|@){re.escape(host.host)}(:|/|$)", c.target) or host.name.lower() in c.name.lower()]
        results = [(c.name, latest_down(c)) for c in checks]
        results = [(name, down) for name, down in results if down is not None]
        node = (load or {}).get(host.name.lower()) or {}
        if results or node:
            up = sum(not down for _, down in results)
            percent = {"cpu": _pct(node.get("cpu"), 1), "mem": _pct(node.get("mem"), node.get("maxmem")),
                       "disk": _pct(node.get("disk"), node.get("maxdisk"))}
            out.append({"name": host.name, **{key: None if value is None else round(value) for key, value in percent.items()},
                        "detail": f"{up} of {plural(len(results), 'service')} answering" if results else "",
                        "problems": [name for name, down in results if down]})
    return out


# --- "This is expected": containers that are stopped on purpose ---

def load_expected():
    """Names of the containers the owner stopped on purpose; anything malformed is dropped, never raised."""

    try:
        return {name for name in local.read_settings()["servers"]["expected"] if isinstance(name, str)}
    except Exception:
        return set()


def handle_expected(body, topology):
    """{"name", "expected": bool}: remember (or forget) that this stopped container is fine."""

    name, on = (body.get("name"), body.get("expected")) if isinstance(body, dict) else (None, None)
    if not isinstance(name, str) or not isinstance(on, bool):
        return 400, {"error": "expected a container name and true or false"}
    saved = load_expected()
    if on and not any(c["name"] == name for _, members in _containers(topology) for c in members):
        return 400, {"error": "unknown container"}
    local.save_settings({"servers": {"expected": sorted(saved | {name} if on else saved - {name})}})
    return 200, {"ok": True}


def _containers(topology):
    """[(group name, containers)]: each container once, under the first network it is on."""

    out, seen = [], set()
    for network, members in (((topology or {}).get("docker") or {}).get("networks") or {}).items():
        fresh = [c for c in members if c["name"] not in seen]
        seen.update(c["name"] for c in fresh)
        if fresh:
            out.append((re.sub(r"_(default|[\w-]*net(work)?)$", "", network), fresh))
    return out


def _question(c):
    """Healthy ones get a check-up; stopped or unhealthy ones ask why."""

    state = "unhealthy" if c["status"] == "running" and c.get("health") == "unhealthy" else c["status"]
    if state == "running":
        return f"Is {c['name']} healthy? Check its status and recent logs."
    return f"Why is {c['name']} {state}?"


def _ask(question, text):

    return f'<button type="button" data-ask="{_esc(question)}">{_esc(text)}</button>' if render.AI_ON else ""


def _link(href, text):

    return f'<a href="{_esc(href)}">{_esc(text)}</a>'


def look_at(hosts, storage, topology, updates=None, down=(), expected=(), muted=lambda key: False):
    """[(title, detail, actions html)], worst first: everything on this page that needs the owner. down: names of the
    uptime checks that fail; muted(alert key): already quieted on Alerts, so it stays quiet here."""

    bad, watch = [], []
    host = (topology or {}).get("host") or "this host"
    told = set()

    for _, members in _containers(topology):
        for c in members:
            problem = container_problem(c)
            if problem:
                told.add(problem)
                if not muted(f"host:container:{c['name']}"):
                    bad.append((problem, f"On {host}", _ask(_question(c), "Ask why")))
            elif container_state(c) == "asleep" and not c.get("on_demand") and c["name"] not in expected:
                word = {"created": "was never started", "paused": "is paused"}.get(c["status"], "is stopped")
                watch.append((f"{c['name']} {word}", f"On {host}", _ask(_question(c), "Ask why")
                              + f'<button type="button" data-expected="{_esc(c["name"])}">This is expected</button>'))

    full = [r for r in storage["rows"] if r.get("full") is not None and r["full"] >= FILLING_PERCENT]
    for row in storage["rows"]:
        drives = _link("#" + row["drives"], "See its drives") if row.get("drives") else ""
        if row["warn"] and not row.get("summary"):
            bad.append((row["name"], row["detail"], drives))
        elif row in full:
            watch.append((f"{row['name']} is {row['full']}% full", "Free some space before it reaches 90%", drives))

    for row in hosts["rows"]:
        for problem in row["problems"]:
            # container problems are above; a full disk is a storage row too when it is one of the listed paths
            if problem not in told and not any(problem.startswith(f"{r['name']} is ") for r in full):
                bad.append((problem, f"On {row['name']}", ""))

    bad += [(f"{name} isn't answering", "", _link("/uptime", "Open Uptime")) for name in down if not muted(f"uptime:down:{name}")]

    for row in updates or []:
        payload = row.get("payload") or {}
        if row["state"].get("unreachable"):
            watch.append((f"{row['host']}: updates can't be checked", "", _link("/updates", "Open Updates")))
        elif payload.get("reboot_required"):
            watch.append((f"{row['host']} needs a restart", "To finish its updates", _link("/updates", "Open Updates")))
        elif payload.get("security"):
            watch.append((f"{row['host']} has {plural(payload['security'], 'security update')} waiting", "",
                          _link("/updates", "Open Updates")))

    return bad + watch


def _look_box(items):

    if not items:
        return '<section class="look fine"><p><b>All good.</b> <small>Nothing on your servers needs you.</small></p></section>'
    rows = "".join(f'<li><span class="what"><b>{_esc(title)}</b>{f" <small>{_esc(detail)}</small>" if detail else ""}</span>{actions}</li>'
                   for title, detail, actions in items)
    return f'<section class="look"><h2>{len(items)} to look at</h2><ul>{rows}</ul></section>'


def _name(c):

    dot = f'<span class="dot {"ok" if container_state(c) == "ok" else "" if container_state(c) == "asleep" else "warn"}"></span>'
    label = f"{dot}{_esc(c['name'])}" + ("" if c["status"] == "running" else f" <small>{_esc(c['status'])}</small>")
    return f'<button type="button" data-ask="{_esc(_question(c))}" title="Ask Lanxang about this">{label}</button>' if render.AI_ON \
        else f"<span>{label}</span>"


def _container_fold(topology, expected):

    groups = _containers(topology)
    every = [c for _, members in groups for c in members]
    if not every:
        return ""
    running = sum(c["status"] == "running" for c in every)
    title = f"{plural(running, 'container')} running" if running else "No containers running"
    rest = len(every) - running
    body = "".join(f'<h3>{_esc(name)}</h3><div class="names">{"".join(map(_name, members))}</div>' for name, members in groups)
    fine = sorted(c["name"] for c in every if c["name"] in expected and c["status"] != "running")
    off = "".join(f'<p class="off">{_esc(name)} is stopped on purpose. '
                  f'<button type="button" data-expected="{_esc(name)}" data-forget>Tell me again</button></p>' for name in fine)
    note = f"on {topology.get('host') or 'this host'}" + (f", {rest} stopped" if rest else "")
    return f'<details class="fold" id="containers"><summary>{title} <small>{_esc(note)}</small></summary>{body}{off}</details>'


def _guest_fold(topology):

    guests = [g for g in ((topology or {}).get("proxmox") or {}).get("guests", []) if not g.get("template")]
    if not guests:
        return ""
    running = sum(g["status"] == "running" for g in guests)
    names = "".join(f'<span><span class="dot {"ok" if g["status"] == "running" else ""}"></span>{_esc(g["name"])}'
                    + ("" if g["status"] == "running" else f" <small>{_esc(g['status'])}</small>") + "</span>" for g in guests)
    note = "on Proxmox" + (f", {len(guests) - running} stopped" if running < len(guests) else "")
    return (f'<details class="fold" id="guests"><summary>{plural(running, "guest") if running else "No guests"} running '
            f'<small>{note}</small></summary><div class="names">{names}</div></details>')


EXPECTED_SCRIPT = """
<script>
document.addEventListener("click", function (event) {
  var button = event.target.closest("[data-expected]");
  if (!button) { return; }
  button.disabled = true;
  fetch("/api/servers/expected", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({name: button.dataset.expected, expected: !("forget" in button.dataset)})})
    .then(function (r) { if (!r.ok) { throw new Error(r.status); } location.reload(); })
    .catch(function () { button.disabled = false; button.textContent = "Couldn't save, try again"; });
});
// a link to the folded lists (#containers, #guests) opens them
function openLinked() { var part = location.hash && document.getElementById(location.hash.slice(1)); if (part && part.tagName === "DETAILS") { part.open = true; } }
openLinked();
window.addEventListener("hashchange", openLinked);
</script>
"""


def render_hosts_summary(hosts, storage, topology, history=None, updates=None, drives="", machines=(), down=(),
                         expected=(), muted=lambda key: False):
    """
    hosts: home_page.build_hosts() output; storage: build_storage() output;
    topology: KnowledgeQueries().latest_topology() or None;
    history: build_history()'s output, or None for meters without lines;
    updates: lanxang.updates.overview()'s rows, or None when update status is off;
    drives: drives.render_all()'s picture of the servers' bays; machines: machine_rows();
    down, expected, muted: see look_at().
    """

    from lanxang.web.drives import slug

    rows = [{**r, "drives": slug(r["server"])} if r.get("server") and f'id="{slug(r["server"])}"' in drives else r
            for r in storage["rows"]]                       # what the drives picture already says isn't listed again
    boxes = "".join(_host_box(row, history) for row in [*hosts["rows"], *machines]) or '<p class="muted">No host data yet.</p>'
    store = "".join(f'<div class="srow{" warn" if r["warn"] else ""}"><span>{_esc(r["name"])}</span>'
                    f'<span class="muted">{_esc(r["detail"])}</span></div>' for r in rows if not r.get("drives"))
    title = "Other storage" if drives else "Storage"

    return (HOSTS_STYLE + _look_box(look_at(hosts, {"rows": rows}, topology, updates, down, expected, muted))
            + f'<div class="mgrid">{boxes}</div><div class="dzone">{drives}'
            + (f'<section class="hbox"><h2>{title}</h2>{store}</section>' if store else "") + "</div>"
            + _container_fold(topology, expected) + _guest_fold(topology) + EXPECTED_SCRIPT)
