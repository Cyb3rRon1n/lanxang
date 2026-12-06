"""
/posture - the posture page: status strip, zone map (inbound / outbound direct /
outbound via VPN), details panel and public exposure. Markup only here; data
comes from /api/posture via POSTURE_SCRIPT (Task 10).
"""

from lanxang.config.local import config_name
from lanxang.web.render import ask_chips, render_page


POSTURE_CHIPS = ("Which new destinations look suspicious?", "Is the VPN actually protecting qBittorrent and slskd?",
                 "Which public routes have no login in front?", "What talked to the internet the most today?",
                 "What can the internet see on my network?")


POSTURE_STYLE = """
<style>
#strip { display:grid; grid-template-columns:repeat(6,minmax(0,1fr)); gap:12px; margin-bottom:16px; }
#strip .chip { padding:14px 16px; background:var(--surface); border:1px solid var(--line); border-radius:12px;
               color:var(--text); text-align:left; font:inherit; }
#strip .chip .k { font-size:.75rem; color:var(--muted); text-transform:uppercase; letter-spacing:.06em; }
#strip .chip .v { font-size:1.25rem; font-weight:600; margin-top:4px; }
#strip .chip .d { font-size:.8125rem; color:var(--muted); }
#strip .chip .h { font-size:.75rem; color:var(--muted); }
#strip .chip.ok .v { color:var(--ok-text); } #strip .chip.warn { border-color:var(--red); } #strip .chip.warn .v { color:var(--bad-text); }
#strip .chip.review { border-color:var(--orange); background:var(--warn-bg); } #strip .chip.review .v { color:var(--warn-text); }
#strip .chip.unknown .v { color:var(--muted); }
#strip .chip .v::before { margin-right:6px; font-size:.9em; }   /* status is never colour alone */
#strip .chip.ok .v::before { content:"\\2713"; content:"\\2713" / ""; }
#strip .chip.warn .v::before { content:"!"; content:"!" / ""; }
#strip .chip.review .v::before { content:"?"; content:"?" / ""; }
#strip .chip.unknown .v::before { content:"\\2013"; content:"\\2013" / ""; }
.box.warn .badge { color:var(--bad-text); }
.posture { display:flex; flex-wrap:wrap; gap:20px; }
.posture .mapcard { flex:999 1 720px; min-width:0; background:var(--surface); border:1px solid var(--line); border-radius:14px; padding:16px; }
.posture aside { flex:1 1 320px; min-width:0; display:flex; flex-direction:column; gap:16px; }
.posture aside .pcard { background:var(--surface); border:1px solid var(--line); border-radius:14px; padding:16px; }
.ptabs { display:flex; flex-wrap:nowrap; overflow-x:auto; gap:4px; margin-bottom:12px; border-bottom:1px solid var(--line); }
.ptabs button { font:inherit; font-size:.8125rem; padding:8px 10px; white-space:nowrap; border:0; margin:0; border-radius:0; background:transparent;
                color:var(--muted); border-bottom:2px solid transparent; cursor:pointer; }
.ptabs button[aria-selected="true"] { color:var(--text); border-bottom-color:var(--blue); }
#posture-panel > h2:first-child { display:none; }
.pcard [role=tabpanel] { max-height:600px; overflow-y:auto; }
.mapbar { display:flex; flex-wrap:wrap; align-items:center; gap:12px; margin-bottom:12px; }
.legend { margin-left:auto; display:flex; flex-wrap:wrap; gap:14px; font-size:.75rem; color:var(--muted); }
.legend i { display:inline-block; width:18px; height:3px; margin-right:6px; vertical-align:middle; }
#posture-map { display:flex; flex-direction:column; gap:12px; }
.lane { border:1px dashed var(--lane); border-radius:10px; padding:10px 12px; background:color-mix(in srgb, var(--blue) 4%, transparent); }
.lane.stale { border-color:var(--red); }
.lane h3 { margin:0 0 8px; font-size:.75rem; font-weight:500; color:var(--muted); text-transform:uppercase; letter-spacing:.06em; }
.lane .cols { display:flex; flex-wrap:wrap; align-items:center; gap:8px; }
.lane .col { display:flex; flex-direction:column; gap:6px; min-width:0; }
.lane .col.list { flex:1 1 220px; }
.lane .arrow { color:var(--muted); font-size:1.125rem; }
.lane.inbound .arrow { color:var(--blue); } .lane.vpn .arrow { color:var(--purple); }
#posture-map .box { position:relative; display:flex; flex-wrap:wrap; align-items:baseline; gap:2px 8px; text-align:left; font:inherit;
       font-size:.875rem; padding:7px 10px; margin:0; background:var(--surface2); border:1px solid var(--line2); border-radius:8px;
       color:var(--text); cursor:pointer; overflow:hidden; }   /* #id beats chat.css's global .ok/.bad colours */
.box .sub { color:var(--muted); font-size:.75rem; }
.box .bar { position:absolute; left:0; bottom:0; height:3px; background:var(--muted); }
.box.review { border-color:var(--orange); background:var(--warn-bg); } .box.review .bar { background:var(--orange); }
.box.warn { border-color:var(--red); background:var(--bad-bg); } .box.unknown { border-style:dashed; color:var(--muted); }
.box.selected { outline:2px solid var(--blue); }
.box .badge { margin-left:auto; font-size:.6875rem; color:var(--warn-text); text-transform:uppercase; letter-spacing:.05em; }
#internet h3 { margin:0 0 4px; font-size:.875rem; } #internet p { margin:0 0 6px; font-size:.8125rem; }
#internet ul { list-style:none; margin:0 0 6px; padding:0; } #internet li { display:flex; justify-content:space-between; gap:8px; padding:4px 0; }
#internet { padding-bottom:8px; margin-bottom:8px; border-bottom:1px solid var(--line); }
#exposure li { display:flex; justify-content:space-between; gap:8px; padding:4px 0; }
.prot-authelia { color:var(--ok-text); } .prot-public { color:var(--warn-text); } .cert-soon { color:var(--warn-text); } .cert-bad { color:var(--bad-text); font-weight:600; }
@media (max-width: 900px) { #strip { grid-template-columns:repeat(2,minmax(0,1fr)); }  }
#posture-panel dl { display:grid; grid-template-columns:auto 1fr; gap:6px 12px; font-size:.8125rem; }
#posture-panel dt { color:var(--muted); }
#posture-panel .big { font-size:1.125rem; margin:4px 0 12px; }
.review-label { color:var(--warn-text); font-size:.75rem; text-transform:uppercase; letter-spacing:.06em; }
#posture-panel button { margin:8px 8px 0 0; }
#posture-off { padding:12px 16px; margin-bottom:16px; border:1px solid var(--orange); border-radius:12px;
               background:var(--warn-bg); color:var(--warn-text); }
#review { list-style:none; margin:0; padding:0; }
#review li { padding:8px 0; border-top:1px solid var(--line); font-size:.8125rem; }
#review li:first-child { border-top:0; }
#review li.all { padding:0 0 8px; }
#review button { margin:6px 6px 0 0; }
</style>
"""


POSTURE_SCRIPT = """
<script>
(() => {
const strip = document.getElementById("strip");
const panel = document.getElementById("posture-panel");
function showTab(id) {
  document.querySelectorAll("[data-tab]").forEach((b) => {
    const on = b.dataset.tab === id;
    b.setAttribute("aria-selected", String(on));
    document.getElementById(b.dataset.tab).hidden = !on;
  });
}
document.querySelectorAll("[data-tab]").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
const exposure = document.getElementById("exposure");
const msg = document.getElementById("posture-msg");
const reviewList = document.getElementById("review");
const off = document.getElementById("posture-off");
const DEFAULT_MSG = msg.textContent;
const OFF_TEXT = "Posture collection is off — set posture.enabled: true in __CONFIG__ and run `lanxang posture watch` (lanxang-scan does this).";
off.textContent = OFF_TEXT;
let windowName = "24h", timer = null;

function el(tag, text, cls) { const e = document.createElement(tag); if (text !== undefined) e.textContent = text; if (cls) e.className = cls; return e; }
function ago(iso) {
  const m = Math.max(0, Math.round((Date.now() - new Date(iso + "Z")) / 60000));
  return m < 60 ? m + " min ago" : m < 2880 ? Math.round(m / 60) + " h ago" : Math.round(m / 1440) + " days ago";
}
function fmt(n) { const u = ["B","KB","MB","GB","TB"]; let i = 0; while (n >= 1000 && i < 4) { n /= 1000; i++; } return (i ? n.toFixed(1) : n.toFixed(0)) + " " + u[i]; }

function renderStrip(items) {
  strip.replaceChildren(...items.map((item) => {
    const chip = el("div", undefined, "chip " + item.state);
    chip.append(el("div", item.label, "k"));
    if (item.hint) chip.append(el("div", item.hint, "h"));      // plain words for the jargon labels
    chip.append(el("div", item.value, "v"), el("div", item.detail, "d"));
    return chip;
  }));
}

function certNote(cert) {
  if (!cert) return null;
  if (cert.level === "unreachable") return el("span", "cert: not reachable", "muted");
  if (cert.level === "invalid") return el("span", "cert: not trusted", "cert-bad");
  const text = cert.days < 0 ? "cert: expired" : "cert: " + cert.days + " day" + (cert.days === 1 ? "" : "s");
  return el("span", text, cert.level === "urgent" ? "cert-bad" : cert.level === "soon" ? "cert-soon" : "muted");
}

function renderExposure(routes, router, certs) {
  certs = certs || {};
  exposure.replaceChildren(...routes.map((r) => {
    const li = el("li");
    const host = r.hosts[0] || r.name;
    const reach = r.reach === "home" ? "home only · " : r.reach === "unknown" ? "can't tell yet · " : "";
    li.append(el("span", host), el("span", reach + (r.protection === "authelia" ? "login in front" : "own login"), "prot-" + r.protection));
    const note = certNote(certs[(r.hosts[0] || "").toLowerCase()]);
    if (note) li.append(note);
    return li;
  }));
  if (!routes.length) exposure.replaceChildren(el("li", "No routes seen yet.", "muted"));
  if (!router) return;
  const head = el("li");
  const forwards = router.forwards;
  const text = forwards === null ? "Router: unknown (no UniFi console and no UPnP answer)"
    : "Router: " + (forwards.length ? forwards.length + " port forward" + (forwards.length > 1 ? "s" : "") : "no port forwards")
      + " · UPnP " + (router.upnp ? "on" : "off");
  head.append(el("span", text), el("span", router.source || "", "muted"));
  exposure.prepend(head);
  (forwards || []).forEach((f) => {
    const li = el("li");
    li.append(el("span", (f.protocol || "").toUpperCase() + " " + f.external + " → " + f.client + ":" + f.port),
              el("span", f.description || "", "muted"));
    head.after(li);
  });
  router.recent.forEach((r) => exposure.append(el("li", r.at + " · " + r.text, "muted")));
}

function renderInternet(info) {
  const box = document.getElementById("internet");
  box.hidden = !info;
  if (!info) return;
  const list = el("ul");
  info.ports.forEach((p) => {
    const li = el("li");
    li.append(el("span", p.label), el("span", p.expected ? "expected" : "! not expected", p.expected ? "muted" : "cert-bad"));
    list.append(li);
  });
  (info.vulns || []).forEach((cve) => { const li = el("li"); li.append(el("span", cve), el("span", "! reported", "cert-bad")); list.append(li); });
  const software = (info.cpes || []).map((c) => {                  // cpe:/a:vendor:product:version -> "product version"
    const f = c.replace(/^cpe:(2\\.3:|\\/)/, "").split(":");
    return (f[2] || f[1] || c).replace(/_/g, " ") + (f[3] && f[3] !== "*" ? " " + f[3] : "");
  });
  if (software.length) list.append(el("li", "Software seen: " + software.join(", "), "muted"));
  if (info.known === false) list.append(el("li", "Nothing known about this IP.", "muted"));
  else if (info.known && !info.ports.length && !(info.vulns || []).length) list.append(el("li", "No open ports seen.", "muted"));
  const when = info.checked_at ? new Date(info.checked_at + "Z").toLocaleString() : "never";
  const parts = [el("h3", "What the internet sees"), el("p", info.ip + " · Shodan, last checked " + when, "muted")];
  if (!info.ok) parts.push(el("p", "The last check failed: " + info.error, "cert-bad"));
  parts.push(list, el("p", "Shodan's last scan, not a live test. Sends your home IP to Shodan once a day.", "muted"));
  box.replaceChildren(...parts);
}

async function markExpected(button, source, asnKey) {
  button.disabled = true;
  try {
    const r = await fetch("/api/posture/known", {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify({source: source, asn_key: asnKey})});
    if (r.ok) { button.textContent = "Marked expected"; load(); return; }
    button.textContent = "Failed (" + r.status + ") — try again";
  } catch (error) { button.textContent = "Network error — try again"; }
  button.disabled = false;
}

let reviewShown = false;
if (location.hash === "#review") {   // home page's "Review ->" link
  reviewShown = true; showTab("review-tab");
  document.querySelector(".pcard").scrollIntoView({block: "start"});
}
function renderReview(items) {
  document.getElementById("review-count").textContent = items.length ? "(" + items.length + ")" : "";
  if (items.length && !reviewShown) { reviewShown = true; showTab("review-tab"); }
  if (!items.length) { reviewList.replaceChildren(el("li", "Nothing new to review.", "muted")); return; }
  reviewList.replaceChildren(...items.map((r) => {
    const li = el("li");
    li.append(el("div", r.source + " -> " + (r.org || r.asn_key) + " (" + r.asn_key + ", " + (r.cc || "?") + ")"),
      el("div", "first seen " + new Date(r.first_seen + "Z").toLocaleString(), "muted"));
    const look = el("button", "Investigate", "primary");
    look.addEventListener("click", () => investigate(look, r));
    const mark = el("button", "Mark expected");
    mark.addEventListener("click", () => markExpected(mark, r.source, r.asn_key));
    li.append(look, mark);
    return li;
  }));
  const all = el("button", "Investigate all " + items.length);
  all.addEventListener("click", () => {
    const lines = items.slice(0, 40).map((r) => "- " + r.source + " -> " + (r.org || r.asn_key) + " (" +
      r.asn_key + ", " + (r.cc || "?") + ")");
    const batches = [];
    for (let i = 0; i < lines.length; i += 6) batches.push(reviewQuestion(lines.slice(i, i + 6)));
    if (window.lanxangAskAll) window.lanxangAskAll(batches); else ask(batches.join("\\n\\n"));
  });
  reviewList.prepend(el("li", undefined, "all"));
  reviewList.firstChild.append(all);
}

// One review question per batch of destinations - small enough for a local model to answer in a
// single turn, so "Investigate all" asks in several batches instead of one message that drags or times out.
function reviewQuestion(lines) {
  return "These containers reached networks they never used before. For each, say whether it is " +
    "normal for that app (updates, metadata, CDN, P2P peers, VPN) and give a verdict - mark expected / look closer / block - " +
    "most suspicious first:\\n" + lines.join("\\n");
}

function ask(text) { if (window.lanxangAsk) window.lanxangAsk(text); else location.href = "/chat?q=" + encodeURIComponent(text); }

// Builds the review question from what posture already knows (ports, traffic, addresses), so the chat has the facts.
async function investigate(button, r) {
  button.disabled = true;
  let d = null;
  try {
    const response = await fetch("/api/posture/node?id=" + encodeURIComponent("dst:" + r.asn_key), {credentials: "same-origin"});
    d = response.ok ? await response.json() : null;
  } catch (error) { d = null; }
  button.disabled = false;
  const mine = d ? (d.sources.find((s) => s.source === r.source) || {}) : {};
  ask("Should I mark this as expected? Container " + r.source + " started talking to " + (r.org || r.asn_key) +
      " (" + r.asn_key + ", country " + (r.cc || "?") + "), first seen " + new Date(r.first_seen + "Z").toLocaleString() + "." +
      (d ? " Ports: " + d.ports.join(", ") + ". Traffic from " + r.source + ": " + fmt(mine.bytes || 0) + ". Addresses: " +
           d.ips.slice(0, 3).map((i) => i.ip + (i.rdns ? " (" + i.rdns + ")" : "")).join(", ") + "." : "") +
      " Is this normal for what " + r.source + " does? Answer with a verdict (mark expected / look closer / block) and why.");
}

// Lanes: each band is a row of columns (nodes grouped by their x), arrows between columns. Plain HTML
// at normal text size - no canvas, so nothing is ever scaled down to fit.
function lanes(data) {
  const bytes = {};
  data.edges.forEach((e) => { bytes[e.target] = (bytes[e.target] || 0) + e.bytes;
                              if (e.source.startsWith("src:")) bytes[e.source] = (bytes[e.source] || 0) + e.bytes; });
  return data.bands.map((band) => {
    const lane = el("section", undefined, "lane " + band.id + (band.stale ? " stale" : ""));
    lane.append(el("h3", band.label + (!band.stale ? "" : band.failed ? " · last reading failed"
                                       : band.read_at ? " · last reading " + ago(band.read_at)
                                       : band.traffic_at ? " · last traffic seen " + ago(band.traffic_at)
                                       : " · no reading yet")));
    const row = el("div", undefined, "cols");
    const byX = {};
    data.nodes.filter((n) => n.band === band.id).forEach((n) => (byX[n.x] = byX[n.x] || []).push(n));
    Object.keys(byX).map(Number).sort((a, b) => a - b).forEach((x, i) => {
      if (i) row.append(el("span", "\u2192", "arrow"));
      const nodes = byX[x].sort((a, b) => a.y - b.y);
      const col = el("div", undefined, "col" + (nodes.length > 1 ? " list" : ""));
      const max = Math.max(1, ...nodes.map((n) => bytes[n.id] || 0));
      nodes.forEach((n) => {
        const box = el("button", undefined, "box " + n.state);
        box.dataset.id = n.id;
        box.append(el("span", n.label, "name"), el("span", n.sub, "sub"));
        if (bytes[n.id] && nodes.length > 1) {
          const bar = el("span", undefined, "bar");
          bar.style.width = Math.max(4, 100 * bytes[n.id] / max) + "%";
          box.append(bar);
        }
        if (n.state === "review" && n.id.startsWith("dst:")) box.append(el("span", "review", "badge"));
        else if (n.state === "warn") box.append(el("span", "problem", "badge"));
        box.addEventListener("click", () => {
          document.querySelectorAll("#posture-map .box.selected").forEach((o) => o.classList.remove("selected"));
          box.classList.add("selected");
          select(n.id);
        });
        col.append(box);
      });
      row.append(col);
    });
    lane.append(row);
    return lane;
  });
}

function draw(data) {
  document.getElementById("posture-map").replaceChildren(...lanes(data));
}

async function select(id) {
  if (id === "dst:review-more") { showTab("review-tab"); return; }
  showTab("posture-panel");
  panel.replaceChildren(el("h2", "Details"));
  panel.firstChild.style.cssText = "margin:0 0 8px;font-size:.9375rem";
  if (!id.startsWith("dst:") || id === "dst:others") { panel.append(el("p", "Pick a destination box to see who talks to it.", "muted")); return; }
  panel.append(el("p", "Loading...", "muted"));
  let d = null;
  try {
    const response = await fetch("/api/posture/node?id=" + encodeURIComponent(id), {credentials: "same-origin"});
    d = response.ok ? await response.json() : null;
  } catch (error) {
    panel.lastChild.textContent = "Could not load details: " + error;
    return;
  }
  panel.lastChild.remove();
  if (!d) { panel.append(el("p", "No traffic recorded for this in the last 24 h.", "muted")); return; }
  panel.append(el("div", d.known ? "Expected destination" : "Not reviewed yet", d.known ? "muted" : "review-label"));
  panel.append(el("div", d.org || d.asn_key, "big"));
  const dl = el("dl");
  [["Network", d.asn_key], ["Country", d.cc || "?"], ["First seen", d.first_seen ? new Date(d.first_seen + "Z").toLocaleString() : "?"],
   ["Ports", d.ports.join(", ")], ["Top address", d.ips[0] ? d.ips[0].ip + (d.ips[0].rdns ? " (" + d.ips[0].rdns + ")" : "") : "?"]]
    .forEach(([k, v]) => dl.append(el("dt", k), el("dd", v)));
  panel.append(dl, el("h3", "From"));
  const ul = el("ul");
  d.sources.forEach((s) => ul.append(el("li", s.source + " · " + fmt(s.bytes))));
  panel.append(ul);
  const ask = el("button", "Ask Lanxang about this", "primary");
  ask.id = "ask-lanxang";
  ask.dataset.prefill = "Why is " + d.sources.map((s) => s.source).join(", ") + " talking to " + (d.org || d.asn_key) +
    " (" + d.asn_key + ", " + (d.cc || "?") + ", ports " + d.ports.join(",") + ")? Is this expected?";
  ask.addEventListener("click", () => { const text = ask.dataset.prefill;
    if (window.lanxangAsk) window.lanxangAsk(text); else location.href = "/chat?q=" + encodeURIComponent(text); });
  panel.append(ask);
  if (!d.known) d.sources.forEach((s) => {
    const mark = el("button", "Mark expected for " + s.source);
    mark.addEventListener("click", () => markExpected(mark, s.source, d.asn_key));
    panel.append(mark);
  });
}

async function load() {
  try {
    const response = await fetch("/api/posture?window=" + windowName, {credentials: "same-origin"});
    if (!response.ok) { msg.textContent = "Could not load posture data (" + response.status + ")."; return; }
    const data = await response.json();
    msg.textContent = DEFAULT_MSG;
    off.hidden = data.enabled !== false;
    renderStrip(data.strip); renderExposure(data.exposure, data.router, data.certs); renderInternet(data.internet); renderReview(data.review); draw(data);
  } catch (error) { msg.textContent = "Could not load posture data: " + error; }
}

document.querySelectorAll("[data-window]").forEach((b) => b.addEventListener("click", () => {
  windowName = b.dataset.window;
  document.querySelectorAll("[data-window]").forEach((o) => o.setAttribute("aria-pressed", String(o === b)));
  clearInterval(timer);
  if (windowName === "live") timer = setInterval(load, 30000);
  load();
}));

load();
})();
</script>
"""


def render_posture_page():

    body = (
        POSTURE_STYLE
        + ask_chips(POSTURE_CHIPS)
        + '<p id="posture-off" role="status" hidden></p>'
        + '<section id="strip" aria-label="Posture summary"><p class="muted">Loading...</p></section>'
        + '<div class="posture"><section class="mapcard">'
        + '<div class="mapbar"><h2 style="margin:0;font-size:1rem">Network posture</h2>'
        + '<div class="windows seg" role="group" aria-label="Time window">'
        + '<button type="button" data-window="live" aria-pressed="false" title="Since the start of the current hour, refreshed every 30 seconds">'
          'This hour</button>'
        + '<button type="button" data-window="1h" aria-pressed="false" title="The 60 minutes up to now">Last 60 min</button>'
        + '<button type="button" data-window="24h" aria-pressed="true" title="Since 24 hours ago">24 hours</button></div>'
        + '<div class="legend"><span><i style="background:var(--blue)"></i>Inbound</span>'
        + '<span><i style="background:var(--muted)"></i>Outbound</span>'
        + '<span><i style="background:var(--purple)"></i>Via VPN</span>'
        + '<span><i style="background:var(--orange)"></i>New / unreviewed</span></div></div>'
        + '<div id="posture-map" aria-label="Inbound, outbound and VPN traffic"></div>'
        + '<p class="muted" id="posture-msg">Click a destination for details. Bars = share of traffic; orange = '
          'a network this container never used before.</p></section>'
        + '<aside><div class="pcard"><div class="ptabs" role="tablist" aria-label="Posture details">'
        + '<button role="tab" data-tab="posture-panel" aria-selected="true">Details</button>'
        + '<button role="tab" data-tab="exposure-tab" aria-selected="false">Public exposure</button>'
        + '<button role="tab" data-tab="review-tab" aria-selected="false">Needs review '
          '<span id="review-count"></span></button></div>'
        + '<section id="posture-panel" role="tabpanel"><p class="muted">Select a destination on the map.</p></section>'
        + '<section id="exposure-tab" role="tabpanel" hidden>'
          '<div id="internet" aria-label="What the internet sees" hidden></div><ul id="exposure" '
          'style="list-style:none;margin:0;padding:0"></ul></section>'
        + '<section id="review-tab" role="tabpanel" hidden><ul id="review"></ul></section>'
        + '</div></aside></div>'
        + POSTURE_SCRIPT.replace("__CONFIG__", config_name())
    )

    return render_page("Exposure", body, active="posture")
