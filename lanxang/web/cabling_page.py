"""
/cabling - the port-level wired map: a layered diagram (gateway -> switches ->
hosts, real ports on each box, port-to-port labels and speed on every cable),
a faceplate per switch and a back panel per server (with a layout editor
that posts to /api/cabling/layout), a port map table with CSV export and the changes since
the previous scan. Server-rendered HTML around one JSON blob; the diagram is
laid out in the browser by vendored ELK.js and drawn as SVG with
createElementNS/textContent only (no innerHTML). Pure renderers: server.py
passes the latest WiringStore row and the diff.
"""

import csv
import io
import json

from lanxang.config.local import config_name
from lanxang.web.cabling_map import arrange, drawing, key, speed_text, tree
from lanxang.web.device_types import behind_list, legend, type_icon
from lanxang.web.icons import icon
from lanxang.web.render import _esc, plural, render_page
from lanxang.wiring import traffic
from lanxang.wiring.build import IDLE
from lanxang.wiring.faceplate import physical_layout, short_labels, with_late
from lanxang.wiring.layouts import default_rows
from lanxang.wiring.health import where
from lanxang.clock import utcnow


INFRA = ("wan", "gateway", "switch", "ap")

CABLING_STYLE = """
<style>
.suggest { margin:0 0 12px; padding:8px 12px; border:1px solid var(--line2); border-radius:10px; }
.cab-head { display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin-bottom:10px; }
.cab-head .when { color:var(--muted); font-size:.875rem; }
.chip { font-size:.75rem; padding:2px 9px; border-radius:999px; border:1px solid var(--line); }
.chip.ok { color:var(--ok-text); border-color:var(--ok-line); } .chip.stale { color:var(--warn-text); border-color:var(--warn-line); }
.chip.error { color:var(--bad-text); border-color:var(--bad-line); }
#wiring-refresh:disabled { cursor:wait; }
.warn { margin:6px 0 12px; padding:8px 12px 8px 28px; border:1px solid var(--warn-line); border-radius:8px; color:var(--warn-text); font-size:.875rem; }
.type-legend { display:flex; flex-wrap:wrap; gap:6px; margin:0 0 8px; }
.type-legend .tchip { cursor:pointer; font:inherit; font-size:.8125rem; min-height:0; }
.type-legend .tchip[aria-pressed="true"] { background:color-mix(in srgb, var(--c) 32%, transparent); box-shadow:0 0 0 1px var(--c); }
.type-legend .tchip b { font-weight:600; color:var(--muted); }
.behind-list h3 { font-size:.875rem; margin:12px 0 6px; }
.behind-list details { border-top:1px solid var(--line); padding:6px 0; }
.behind-list .bgroup { display:flex; flex-wrap:wrap; gap:4px; align-items:center; margin:4px 0 0 12px; }
.behind-list .bgroup > .muted { min-width:7.5em; font-size:.8125rem; }
.behind-list a { text-decoration:none; }
#diagram .frame { overflow:hidden; border:1px solid var(--line); border-radius:10px; background:var(--surface); }
#diagram .frame:fullscreen { border:0; border-radius:0; }
#wiring-svg { display:block; touch-action:pan-y; user-select:none; -webkit-user-select:none; cursor:grab; }
#wiring-svg.panning { cursor:grabbing; }
#wiring-svg.zoomed { touch-action:none; }   /* a fitted map lets a finger scroll the page; a zoomed one pans */
.map-tools { display:flex; flex-wrap:wrap; justify-content:flex-end; gap:4px; padding:6px 6px 0; }
.map-tools button { min-width:2.25rem; padding:2px 8px; background:var(--surface); }
.map-tools button[hidden] { display:none; }
.map-head { display:flex; flex-wrap:wrap; gap:8px 14px; align-items:center; margin:0 0 10px; }
.map-head .when { font-size:.8125rem; color:var(--muted); }
.map-key { margin:8px 0; font-size:.8125rem; color:var(--muted); } .map-key .ic { width:14px; height:14px; margin-right:5px; vertical-align:-2px; }
#diagram[data-look="simple"] .d-only, #diagram:not([data-look="simple"]) .s-only, #diagram:not([data-look="ports"]) .p-only { display:none; }
.map-info { margin:10px 0 0; font-size:.875rem; line-height:1.6; color:var(--muted); overflow-wrap:anywhere; } .map-info b { color:var(--text); }
#diagram .map-info button { display:inline; width:auto; font:inherit; padding:0; min-height:0; margin:0; border:0; background:none; color:var(--link, var(--accent)); text-decoration:underline; cursor:pointer; }
.map-tree { display:none; } .map-tree, .map-tree ul { list-style:none; margin:0; padding:0; }
.map-tree ul { margin-left:8px; padding-left:12px; border-left:1px solid var(--line2); }
.map-tree button { display:flex; align-items:center; gap:4px; width:100%; min-height:36px; padding:3px 4px; margin:0; border:0; border-radius:6px;
  background:none; color:var(--text); font:inherit; font-size:.875rem; text-align:left; white-space:normal; cursor:pointer; }
.map-tree button.sel { background:var(--deep); } .map-tree .who { flex:1; min-width:0; overflow-wrap:anywhere; }
.map-tree .n { margin-left:6px; color:var(--muted); font-size:.75rem; } .map-tree small { display:block; color:var(--muted); font-size:.75rem; line-height:1.3; }
.map-tree .v { color:var(--muted); font-size:.75rem; white-space:nowrap; } .map-tree .v.bad { color:var(--bad-text); } .map-tree .v.busy { color:var(--warn-text); }
.map-tree .map-info { margin:0 0 6px 26px; font-size:.8125rem; }
#diagram[data-look="simple"] .map-tree small.d-only, #diagram:not([data-look="ports"]) .map-tree small.p-only { display:none; }
.map-tree small.p-only { color:var(--text); } #diagram[data-look="ports"] .map-tree .v.said { display:none; }   /* the cable's line says it */
@media (max-width:600px) { .map-tree { display:block; border:1px solid var(--line); border-radius:10px; background:var(--surface); padding:6px 8px; }
  .cab-head .cab-sum { order:1; width:100%; } #diagram .map-key .drawn { display:none; }
  #diagram .frame, #wiring-export, #diagram .type-legend { display:none; } }
.fp-wrap { overflow-x:auto; padding:8px 0 14px; }
.fp { --pw:62px; --ph:44px; position:relative; }
.fp .port { margin:0; text-align:left; font:inherit; color:inherit; cursor:pointer; overflow:hidden; position:absolute; width:56px; height:38px; box-sizing:border-box; border:1px solid var(--line2); border-radius:6px;
           padding:2px 5px; font-size:.6875rem; background:var(--surface); opacity:.55; }
.fp .port.up { opacity:1; }
.fp .port.poe-cap, .fp .port.poe { border:2px dashed var(--yellow); }
.fp .port.poe { border-style:solid; }
.fp .port.poe-cap::after { content:"PoE"; position:absolute; right:3px; top:1px; font-size:.6875rem; font-weight:700; color:var(--yellow); }
.fp .port.poe::after { content:""; position:absolute; right:4px; top:4px; width:9px; height:11px; background:var(--yellow);
  -webkit-mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='4 2 15 20'%3E%3Cpath d='M13 2 4 14h7l-1 8 9-12h-7z'/%3E%3C/svg%3E") center/contain no-repeat;
  mask:url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='4 2 15 20'%3E%3Cpath d='M13 2 4 14h7l-1 8 9-12h-7z'/%3E%3C/svg%3E") center/contain no-repeat; }
.fp .port.h-bad { border:2px solid var(--red); box-shadow:0 0 0 2px color-mix(in srgb, var(--red) 30%, transparent); }
.fp .port.h-watch { border:2px solid var(--orange); }
#health ul { list-style:none; padding:0; margin:0; } #health li { padding:6px 0; border-top:1px solid var(--line); }
#health li:first-child { border-top:0; } #health .lvl { font-weight:600; margin-right:6px; }
#health .bad .lvl { color:var(--red); } #health .watch .lvl { color:var(--orange); }
.fp .port b { display:block; font-size:.75rem; }
.fp .port small { display:block; color:var(--muted); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.fp .port.cage { border-style:dashed; background:transparent; }
.fp .port.standby { border:2px dashed var(--muted); opacity:.7; }
.fp .port.standby::before { content:"standby"; position:absolute; left:4px; bottom:1px; font-size:.5rem; color:var(--muted); }
.fp .port.vlan-off { opacity:.15; }
.fp.back { --pw:92px; --ph:62px; } .fp.back .port { width:86px; height:56px; }
.fp .port.unseen { border:2px dashed var(--muted); opacity:.45; }
.notes { margin:6px 0 12px; padding:6px 12px 6px 28px; color:var(--muted); font-size:.875rem; }
.lag { border:1px solid var(--line); border-radius:6px; padding:1px 6px; margin-right:6px; }
.fp .s100 { border-color:var(--muted); } .fp .s1g { border-color:var(--blue); } .fp .s25 { border-color:var(--teal); } .fp .s10g { border-color:var(--purple); }
#faceplates details { border:1px solid var(--line); border-radius:10px; padding:8px 12px; margin-bottom:8px; }
#faceplates summary { cursor:pointer; font-weight:600; }
.portmap { width:100%; border-collapse:collapse; font-size:.8125rem; }
.portmap th, .portmap td { text-align:left; padding:4px 8px; border-bottom:1px solid var(--line); }
.portmap td.down { color:var(--bad-text); }
.cab-tools { display:flex; gap:8px; align-items:center; margin:8px 0; }
.cab-tools input { flex:0 1 20rem; min-width:0; }
#changes li { font-size:.875rem; }
.spark { vertical-align:middle; margin-right:6px; } .spark polyline { fill:none; stroke:var(--blue); stroke-width:1.5; }
.spark.busy polyline { stroke:var(--orange); } .spark.hot polyline { stroke:var(--red); }
.portmap td.rate { white-space:nowrap; color:var(--muted); }
.fp .port.sel { outline:3px solid var(--blue); outline-offset:2px; opacity:1; }
.cab-head #wiring-refresh { margin-left:auto; }
.cab-sum { color:var(--muted); font-size:.875rem; }
.fp-layout { display:flex; flex-wrap:wrap; gap:20px; align-items:flex-start; }
.fp-layout > div { flex:999 1 400px; min-width:0; }
.pd { flex:1 1 240px; position:sticky; top:12px; border:1px solid var(--line); border-radius:10px; padding:16px 18px;
      background:var(--surface); font-size:.875rem; }
.pd h3 { margin:0 0 10px; font-size:1.0625rem; } .pd .k { font-size:.8125rem; color:var(--muted); margin:0; }
.pd dl { display:grid; grid-template-columns:auto 1fr; gap:6px 14px; margin:0; } .pd dt { color:var(--muted); }
.pd dd { margin:0; overflow-wrap:anywhere; } .pd dd.bad { color:var(--bad-text); font-weight:600; }
.lay-bar { display:flex; flex-wrap:wrap; gap:10px; align-items:center; margin:6px 0 10px; } .lay-bar[hidden] { display:none; }
.lay-ed { border:1px dashed var(--line2); border-radius:10px; padding:10px 12px; margin:8px 0; }
.lay-row { display:flex; flex-wrap:wrap; gap:6px; align-items:center; min-height:40px; padding:6px; margin-bottom:6px;
           border:1px solid var(--line); border-radius:8px; background:var(--deep); }
.lay-n { color:var(--muted); font-size:.75rem; width:3.5em; }
.lay-chip { display:inline-flex; align-items:center; gap:2px; padding:2px 3px 2px 8px; border:1px solid var(--line2);
            border-radius:6px; background:var(--surface); font-size:.8125rem; cursor:grab; }
.lay-chip.gap { border-style:dashed; color:var(--muted); } .lay-chip.extra { border-color:var(--teal); }
.lay-chip b { margin-right:4px; font-weight:600; }
.lay-chip button { padding:0 5px; min-height:0; font-size:.75rem; line-height:1.5; }
.lay-tools { display:flex; flex-wrap:wrap; gap:8px; align-items:center; margin:8px 0; }
.lay-tools input { flex:0 1 14rem; min-width:0; }
.lay-ed .status { min-height:1.5em; margin:.4rem 0; } .lay-ed .status.ok { color:var(--green); } .lay-ed .status.bad { color:var(--red); }
</style>
"""

DIAGRAM_SCRIPT = r"""
<script src="/static/elk.bundled.js"></script>
<script>
(function () {
  var NS = "http://www.w3.org/2000/svg";
  var SVG_CSS = ".node{fill:var(--surface);stroke:var(--line2)}.sel .node{stroke:var(--accent);stroke-width:2}"
    + "g[data-node]:focus{outline:none}g[data-node]:focus-visible .node{stroke:var(--accent);stroke-width:2.5}"
    + ".nm{fill:var(--text);font:500 12px Lexend,system-ui,sans-serif}.b{font-weight:600}.sub{fill:var(--muted);font:400 11px Lexend,system-ui,sans-serif}"
    + ".dim{opacity:.18}.edge{fill:none;stroke:var(--line2);stroke-width:1.5}.d.edge{stroke-width:2}"
    + ".d.s100{stroke:var(--muted)}.d.s1g{stroke:var(--blue)}.d.s25{stroke:var(--teal)}.d.s10g{stroke:var(--purple)}"
    + ".fc{fill:var(--surface2);stroke:var(--line2)}.fc.up{stroke:none;fill:var(--muted)}.fc.up.s1g{fill:var(--blue)}.fc.up.s25{fill:var(--teal)}"
    + ".fc.up.s10g{fill:var(--purple)}.fc.used{stroke:var(--text);stroke-width:1.6}.fc.cage{fill:none;stroke:var(--line2);stroke-dasharray:3 2}"
    + ".fn{fill:var(--muted);font:500 10px Lexend,system-ui,sans-serif;text-anchor:middle;pointer-events:none}.fn.on{fill:var(--deep);font-weight:700}"
    + ".stub{stroke:var(--text);stroke-width:1.5;opacity:.6}.edge.off,.cap.off{opacity:.15}"
    + ".edge.wifi{stroke:var(--teal);stroke-dasharray:5 4}.edge.spare{stroke:var(--muted);stroke-dasharray:2 4}"
    + ".edge.busy{stroke:var(--orange);stroke-width:3}.edge.hot{stroke:var(--red);stroke-width:3}.edge.down{stroke:var(--red);stroke-dasharray:6 4}"
    + ".lb{fill:var(--surface)}.el{fill:var(--muted);font:500 11px Lexend,system-ui,sans-serif;text-anchor:middle}.el.bad{fill:var(--red)}";
  var holder = document.getElementById("wiring-data");
  var svg = document.getElementById("wiring-svg");
  var msg = document.getElementById("msg");
  function say(text) { if (msg) { msg.textContent = text; } }
  function el(tag, attrs, parent, text) {
    var e = document.createElementNS(NS, tag);
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    if (text !== undefined) { e.textContent = text; }
    if (parent) { parent.appendChild(e); }
    return e;
  }
  function speedClass(s) { return s >= 10000 ? "s10g" : s >= 2500 ? "s25" : s >= 1000 ? "s1g" : "s100"; }
  function loadClass(l) { return l >= 0.8 ? " hot" : l >= 0.5 ? " busy" : ""; }
  function short(text, n) { text = String(text || ""); return text.length > n ? text.slice(0, n - 1) + "…" : text; }

  // Zoom and pan: the SVG keeps the frame's width and the map moves inside it by its viewBox (crisp at any
  // zoom, no re-layout). k = screen pixels per map unit; view = the map point at the frame's top-left corner.
  var frame = svg && svg.parentNode, tools = document.querySelector(".map-tools");
  var map = null, view = {x: 0, y: 0, k: 1}, W = 0, H = 0, seen = "";
  function full() { return document.fullscreenElement === frame; }
  function maxHeight() {                        // below the zoom buttons: all of a full screen, else most of the window
    return (full() ? frame.clientHeight : Math.max(240, Math.round(window.innerHeight * 0.78))) - tools.offsetHeight;
  }
  function fitScale() { return Math.min(W / map.w, maxHeight() / map.h, full() ? 2 : 1); }
  function draw() {
    var vw = W / view.k, vh = H / view.k;       // a map smaller than the frame sits in the middle, else stays in it
    view.x = vw >= map.w ? map.x - (vw - map.w) / 2 : Math.min(Math.max(view.x, map.x), map.x + map.w - vw);
    view.y = vh >= map.h ? map.y - (vh - map.h) / 2 : Math.min(Math.max(view.y, map.y), map.y + map.h - vh);
    svg.setAttribute("viewBox", [view.x, view.y, vw, vh].join(" "));
    svg.classList.toggle("zoomed", view.k > fitScale() + 1e-6);
  }
  function size(k) {                             // the frame grows with the zoom up to most of the screen
    W = frame.clientWidth;
    H = full() ? maxHeight() : Math.max(160, Math.min(maxHeight(), Math.ceil(map.h * k)));
    svg.setAttribute("width", W);
    svg.setAttribute("height", H);
  }
  function zoomTo(k, px, py) {                   // keep the map point under (px, py) where it is
    if (!map || !W) { return; }
    k = Math.max(Math.min(fitScale(), 1) / 2, Math.min(4, k));
    var mx = view.x + px / view.k, my = view.y + py / view.k;
    size(k);
    view = {x: mx - px / k, y: my - py / k, k: k};
    draw();
  }
  function fit() {
    if (!map || !frame.clientWidth) { return; }
    W = frame.clientWidth;
    var k = fitScale();
    size(k);
    view = {x: map.x, y: map.y, k: k};
    draw();
  }
  function act(what) {
    if (what === "in" || what === "out") { zoomTo(view.k * (what === "in" ? 1.25 : 0.8), W / 2, H / 2); }
    else if (what === "fit") { fit(); }
    else if (what === "actual") { zoomTo(1, W / 2, 0); }
    else if (what === "full") {
      if (full()) { document.exitFullscreen().catch(function () {}); } else { frame.requestFullscreen().catch(function () {}); }
    }
  }
  function refit() {                             // a new frame width or full screen: fit again (not the window height:
    var now = [frame.clientWidth, full() && frame.clientHeight].join();   // a phone's address bar would undo the zoom)
    if (!map && frame.clientWidth) { drawMap(); }     // first time on screen: the width decides the rows
    if (now !== seen && frame.clientWidth) { seen = now; fit(); }
  }
  if (frame && tools) {
    var fullBtn = tools.querySelector('[data-zoom="full"]');
    fullBtn.hidden = !(document.fullscreenEnabled && frame.requestFullscreen);
    tools.addEventListener("click", function (event) {
      var button = event.target.closest("button[data-zoom]");
      if (button) { act(button.dataset.zoom); }
    });
    frame.addEventListener("keydown", function (event) {
      var what = {"+": "in", "=": "in", "-": "out", "_": "out", "0": "fit"}[event.key];
      if (what && !event.ctrlKey && !event.metaKey && !event.altKey) { event.preventDefault(); act(what); }
    });
    document.addEventListener("fullscreenchange", function () {
      var on = full();
      fullBtn.textContent = on ? "Exit full screen" : "Full screen";
      fullBtn.setAttribute("aria-label", on ? "Exit full screen" : "Full screen");
      refit();
    });
    if (window.ResizeObserver) { new ResizeObserver(refit).observe(frame); }
    window.addEventListener("resize", refit);
    // Ctrl+wheel (and a trackpad pinch) zooms at the pointer; a plain wheel scrolls the page.
    svg.addEventListener("wheel", function (event) {
      if (!event.ctrlKey || !map) { return; }
      event.preventDefault();
      var r = svg.getBoundingClientRect();
      zoomTo(view.k * Math.exp(-event.deltaY * 0.002), event.clientX - r.left, event.clientY - r.top);
    }, {passive: false});
    // Drag pans; two fingers pinch. A drag is not a click: the box under the pointer doesn't open.
    var pointers = {}, moved = false;
    svg.addEventListener("pointerdown", function (event) {
      if (event.pointerType === "mouse" && event.button !== 0) { return; }
      pointers[event.pointerId] = {x: event.clientX, y: event.clientY, x0: event.clientX, y0: event.clientY};
      if (Object.keys(pointers).length === 1) { moved = false; }
    });
    svg.addEventListener("pointermove", function (event) {
      var p = pointers[event.pointerId], ids = Object.keys(pointers);
      if (!p || !map) { return; }
      if (!moved && Math.abs(event.clientX - p.x0) + Math.abs(event.clientY - p.y0) < 6 && ids.length === 1) { return; }
      if (!moved) { moved = true; svg.setPointerCapture(event.pointerId); svg.classList.add("panning"); }
      if (ids.length === 1) {
        view.x -= (event.clientX - p.x) / view.k;
        view.y -= (event.clientY - p.y) / view.k;
        draw();
      } else if (ids.length === 2) {
        var o = pointers[ids[0] === String(event.pointerId) ? ids[1] : ids[0]], r = svg.getBoundingClientRect();
        var before = Math.hypot(p.x - o.x, p.y - o.y), after = Math.hypot(event.clientX - o.x, event.clientY - o.y);
        if (before > 0) { zoomTo(view.k * after / before, (event.clientX + o.x) / 2 - r.left, (event.clientY + o.y) / 2 - r.top); }
      }
      p.x = event.clientX; p.y = event.clientY;
    });
    function lift(event) { delete pointers[event.pointerId]; if (!Object.keys(pointers).length) { svg.classList.remove("panning"); } }
    svg.addEventListener("pointerup", lift);
    svg.addEventListener("pointercancel", lift);
    svg.addEventListener("lostpointercapture", lift);
    window.addEventListener("pointerup", lift);    // released outside the map before a drag started
    svg.addEventListener("click", function (event) { if (moved) { event.stopPropagation(); moved = false; } }, true);
  }

  // The map in one of three looks. Simple: an icon, a name, and a speed only where it isn't the usual one. Detailed: what
  // each box is and every cable's speed. Ports: every real cable from the
  // port it is in, with both ends named, for working at the rack. Same boxes in the same places, only their size changes.
  var section = document.getElementById("diagram"), info = document.getElementById("map-info");
  var data = holder && JSON.parse(holder.textContent), drawn = data && data.map, turn = 0, picked = "";
  var pen = document.createElement("canvas").getContext("2d");
  function wide(text, font) { pen.font = font + " Lexend,system-ui,sans-serif"; return Math.ceil(pen.measureText(text).width); }
  function look() { return section.dataset.look; }
  function trace() {                             // Ports: the picked box's cables stand out, to follow one by eye
    var on = look() === "ports" && picked;
    svg.querySelectorAll("[data-ends]").forEach(function (e) {
      e.classList.toggle("off", Boolean(on) && e.getAttribute("data-ends").split(" ").indexOf(picked) < 0); });
  }
  function pick(id, row) {                       // the line under the map (under the row itself in the phone list)
    var n = drawn.nodes.filter(function (node) { return node.id === id; })[0];
    if (!n || !info) { return; }
    picked = look() === "ports" && picked === id ? "" : id;      // Ports: a second pick shows every cable again
    trace();
    section.querySelectorAll(".sel").forEach(function (e) { e.classList.remove("sel"); });
    section.querySelectorAll("[data-node]").forEach(function (e) { if (e.getAttribute("data-node") === id) { e.classList.add("sel"); } });
    if (!picked) { section.querySelectorAll(".sel").forEach(function (e) { e.classList.remove("sel"); }); }
    if (row) { row.after(info); } else { frame.after(info); }
    info.textContent = "";
    var name = document.createElement("b");
    name.textContent = n.name;
    info.appendChild(name);
    info.appendChild(document.createTextNode(" · " + n.facts.join(" · ")));
    function add(tag, text) {
      info.appendChild(document.createTextNode(" · "));
      var e = document.createElement(tag);
      e.textContent = text;
      info.appendChild(e);
      return e;
    }
    var smooth = {behavior: window.lanxangReduced && lanxangReduced() ? "auto" : "smooth"};
    if (n.device_id) { add("a", "Device page").href = "/devices/" + n.device_id; }
    if (n.drives) { add("a", "Drives").href = n.drives; }
    var plate = document.getElementById("fp-" + id), behind = document.getElementById("behind-" + id);
    if (plate) {
      var ports = add("button", "Ports");
      ports.type = "button";
      ports.addEventListener("click", function () { showView("faceplates"); plate.open = true; plate.scrollIntoView(smooth); });
    }
    if (behind) {
      var list = add("button", n.behind + " behind it");
      list.type = "button";
      list.addEventListener("click", function () { behind.open = true; behind.scrollIntoView(smooth); });
    }
  }
  function drawMap() {
    if (!drawn || !svg || !window.ELK) { return; }
    if (!frame.clientWidth) { map = null; return; }     // not on screen (Panels, or a phone's list): refit draws it
    var mine = ++turn, plain = look() === "simple", full = look() === "ports", boxes = {};
    var PW = 23, PS = 20, PH = 16, TOP = 42;     // a port's step, width and height, and where the first row starts
    var list = full ? drawn.links : drawn.cables;
    // how wide the map is in the Ports look, the widest one: it decides the rows for all three
    var widest = drawn.nodes.map(function (n, at) { return measure(n, at, false, true); });
    var graph = {
      id: "root",
      // mergeEdges: the cables out of one box share a trunk instead of running side by side
      layoutOptions: {"elk.algorithm": "layered", "elk.direction": "DOWN", "elk.edgeRouting": "ORTHOGONAL",
                      "elk.layered.mergeEdges": full ? "false" : "true", "elk.layered.nodePlacement.strategy": "NETWORK_SIMPLEX",
                      "elk.layered.crossingMinimization.strategy": "INTERACTIVE",   // left to right as in drawn.nodes: the same map in every look
                      "elk.layered.spacing.nodeNodeBetweenLayers": full ? "56" : "38", "elk.spacing.edgeEdge": "9", "elk.layered.spacing.edgeNodeBetweenLayers": "22",
                      "elk.spacing.nodeNode": plain ? "14" : "16"},
      children: drawn.nodes.map(function (n, at) { return measure(n, at, plain, full); })
    };
    function measure(n, at, plain, full) {
      var name = short(n.name, 30), text = wide(name, (plain ? "500" : "600") + " 12px");
      var count = plain && n.count ? wide(String(n.count), "400 11px") + 5 : 0;
      boxes[n.id] = {node: n, name: name, count: count ? text + 5 : 0};
      var size = {id: n.id, x: at * 1000, y: 0, height: plain ? 28 : 42,
                  width: 37 + Math.max(text + count, plain ? 0 : wide(n.says, "400 11px") - 19)};
      var face = full && data.faces[n.id];
      if (full) { n.ends.forEach(function (end) { size.width = Math.max(size.width, wide(end, "500 11px") + 12); }); }
      if (face && face.ports.length) {
        size.width = Math.max(size.width, 18 + face.width * PW);
        size.height = TOP + face.rows * (PH + 3) + 7;
        boxes[n.id].face = face;
      }
      return size;
    }
    var known = {}, lines = {}, below = {};
    graph.children.forEach(function (c) { known[c.id] = c; });
    var cables = list.filter(function (c) { return known[c.a] && known[c.b]; });
    cables.forEach(function (c) { below[c.a] = true; });
    // Ports: each cable has its own end on both boxes, at the real port where the box shows it
    function socket(id, name, side, i) {
      var box = boxes[id], c = known[id], port = {id: side + i, width: 0, height: 0, layoutOptions: {"elk.port.side": side}};
      var cell = box.face && box.face.ports.filter(function (p) { return p.name === name && !p.cage; })[0];
      if (box.face && !cell) { cell = box.face.ports.filter(function (p) { return p.name === name; })[0]; }
      if (box.face) {
        // cables from the same column (one port above the other) run side by side; a port that isn't drawn: right edge
        port.x = cell ? 9 + cell.x * PW + PS / 2 + (box.face.rows > 1 ? (cell.row ? 3 : -3) : 0) : c.width - 8 - (box.loose = (box.loose || 0) + 1) * 6;
        port.y = side === "SOUTH" ? c.height : 0;
      }
      (c.ports = c.ports || []).push(port);
      (box.plugs = box.plugs || []).push({cell: cell, side: side, x: port.x});
      return port.id;
    }
    var from = [], into = [];
    if (full) { cables.forEach(function (c, i) { from.push(socket(c.a, c.a_port, "SOUTH", i)); into.push(socket(c.b, c.b_port, "NORTH", i)); }); }
    // rows > 1: the end devices of one box take turns over that many rows, their cables passing between the boxes above
    // through an invisible point (one wide switch would otherwise make the map too wide to read)
    function layout(rows) {
      var points = {}, edges = [], turns = {}, row = {};
      lines = {};
      cables.forEach(function (c, i) {
        var at = full ? from[i] : c.a, drop = row[c.b];
        if (drop === undefined) { drop = row[c.b] = below[c.b] ? 0 : (turns[c.a] = (turns[c.a] || 0) + 1) % rows; }
        for (var step = 0; step <= drop; step++) {
          var last = step === drop, to = last ? (full ? into[i] : c.b) : "." + i + "." + step, id = "e" + i + "." + step;
          if (!last) { (points[c.b] = points[c.b] || []).push({id: to, width: 1, height: 1, x: known[c.b].x}); }
          lines[id] = {cable: c, last: last};
          edges.push({id: id, sources: [at], targets: [to]});
          at = to;
        }
      });
      return new ELK().layout({id: "root", layoutOptions: graph.layoutOptions, edges: edges,
                               children: [].concat.apply([], graph.children.map(function (c) {      // a point keeps its box's place in the order
                                 return (points[c.id] || []).concat({id: c.id, x: c.x, y: 0, width: c.width, height: c.height, ports: (c.ports || []).map(function (p) { return Object.assign({}, p); }),
                                         layoutOptions: full ? {"elk.portConstraints": boxes[c.id].face ? "FIXED_POS" : "FIXED_SIDE"} : {}});
                               }))});
    }
    new ELK().layout({id: "root", layoutOptions: graph.layoutOptions, children: widest, edges: drawn.cables.filter(function (c) {
      return known[c.a] && known[c.b];
    }).map(function (c, i) { return {id: "w" + i, sources: [c.a], targets: [c.b]}; })}).then(function (res) {
      var fits = frame.clientWidth / (res.width + 20);
      return layout(fits > 0.75 ? 1 : Math.min(4, Math.ceil(0.9 / fits)));
    }).then(function (res) {
      if (mine !== turn) { return; }             // switched again meanwhile
      while (svg.firstChild) { svg.removeChild(svg.firstChild); }
      map = {x: -10, y: -10, w: res.width + 20, h: res.height + 20};
      seen = "";
      refit();
      el("style", {}, svg, SVG_CSS);
      var edgeLayer = el("g", {}, svg), labelLayer = el("g", {}, svg), nodeLayer = el("g", {}, svg);
      var placed = {}, stacked = {};
      (res.children || []).forEach(function (c) { placed[c.id] = c; });
      function weight(e) { var c = lines[e.id].cable; return (c.down ? 2 : 0) + c.load; }
      (res.edges || []).sort(function (a, b) { return weight(a) - weight(b); });    // on a shared trunk the worst one shows
      (res.edges || []).forEach(function (e) {
        var line = lines[e.id], c = line.cable, s = (e.sections || [])[0];
        if (!s) { return; }
        var pts = [s.startPoint].concat(s.bendPoints || []).concat([s.endPoint]);
        function path(dx, dy) {
          return pts.map(function (p, k) { return (p.x + dx) + "," + (p.y + (k < pts.length - 1 ? dy : line.last ? 0 : 1)); }).join(" ");
        }
        if (c.spare && !plain && !full) { el("polyline", {points: path(6, -5), "class": "edge spare"}, edgeLayer); }   // beside its main cable
        el("polyline", {points: path(0, 0),
                        "class": "edge" + (plain ? "" : " d") + (c.wireless ? " wifi" : " " + speedClass(c.speed)
                                 + loadClass(c.load) + (c.down ? " down" : "") + (full && c.standby ? " spare" : "")),
                        "data-ends": c.a + " " + c.b}, edgeLayer);
        // on the last leg, the drop into the box: every box has its own, so labels never pile up on the shared trunk
        var text = plain ? c.short : c.text, end = pts[pts.length - 1];
        if (!text || !line.last) { return; }
        var w = wide(text, "500 11px") + 8, y = end.y - 10, x = end.x, box = placed[c.b];
        if (full) {                              // over its own box, one above the other when several cables go into it
          x = Math.min(Math.max(x, box.x + w / 2), box.x + box.width - w / 2);
          y -= 15 * ((stacked[c.b] = (stacked[c.b] || 0) + 1) - 1);
        }
        var cap = el("g", {"class": "cap", "data-ends": c.a + " " + c.b}, labelLayer);
        el("rect", {x: x - w / 2, y: y - 7, width: w, height: 14, "class": "lb"}, cap);
        el("text", {x: x, y: y + 4, "class": "el" + (c.down ? " bad" : "")}, cap, text);
      });
      (res.children || []).forEach(function (c) {
        var box = boxes[c.id], n = box && box.node;
        if (!n) { return; }                      // a point a cable passes through
        var g = el("g", {transform: "translate(" + c.x + "," + c.y + ")", style: "cursor:pointer", tabindex: "0", role: "button",
                         "aria-label": [n.name, n.says].filter(Boolean).join(", "), "data-node": n.id, "data-group": n.group}, nodeLayer);
        el("title", {}, g, [n.name].concat(n.facts).join(" · "));
        el("rect", {width: c.width, height: c.height, rx: 7, "class": "node"}, g);
        if (!plain) { el("path", {d: "M7,0 H" + (c.width - 7), stroke: n.color, "stroke-width": 3, "stroke-linecap": "round"}, g); }
        var glyph = el("g", {transform: "translate(8," + (plain ? 7 : 7.5) + ") scale(0.58)", fill: "none", stroke: n.color,
                             "stroke-width": 2.2, "stroke-linecap": "round", "stroke-linejoin": "round"}, g);
        glyph.innerHTML = n.icon || "";
        el("text", {x: 27, y: plain ? 18.5 : 19, "class": "nm" + (plain ? "" : " b")}, g, box.name);
        if (box.count) { el("text", {x: 27 + box.count, y: 18.5, "class": "sub"}, g, n.count); }
        if (!plain) { el("text", {x: 9, y: 34, "class": "sub"}, g, n.says); }
        if (box.face) {
          (box.plugs || []).forEach(function (p) {     // from the port down to the cable; an uplink meets the top edge above its port
            if (p.cell && p.side === "SOUTH") { el("line", {x1: p.x, y1: TOP + p.cell.row * (PH + 3) + PH, x2: p.x, y2: c.height, "class": "stub"}, g); }
          });
          box.face.ports.forEach(function (p) {
            var x = 9 + p.x * PW, y = TOP + p.row * (PH + 3), up = p.up && !p.cage;
            var used = (box.plugs || []).some(function (plug) { return plug.cell === p; });
            var square = el("rect", {x: x, y: y, width: PS, height: PH, rx: 2, "class": "fc" + (p.cage ? " cage" : up ? " up " + speedClass(p.speed) : "") + (used ? " used" : "")}, g);
            el("title", {}, square, p.name + (p.up ? "" : " · free"));
            el("text", {x: x + PS / 2, y: y + 11.5, "class": "fn" + (up ? " on" : "")}, g, p.cage ? p.label.replace("SFP ", "S") : p.label);
          });
        }
        if (n.id === picked) { g.classList.add("sel"); }
        g.addEventListener("click", function () { pick(n.id); });
        g.addEventListener("keydown", function (event) {
          if (event.key === "Enter" || event.key === " ") { event.preventDefault(); pick(n.id); }
        });
      });
      trace();
    }).catch(function (error) { say("Diagram layout failed: " + error); });
  }
  function setLook(name) {
    section.dataset.look = name;
    document.querySelectorAll(".look button").forEach(function (b) { b.setAttribute("aria-pressed", String(b.dataset.look === name)); });
  }
  if (section && drawn) {
    try { var kept = localStorage.getItem("lanxang-map-look"); if (kept === "detailed" || kept === "ports") { setLook(kept); } } catch (e) {}
    document.querySelectorAll(".look button").forEach(function (button) {
      button.addEventListener("click", function () {
        setLook(button.dataset.look);
        try { localStorage.setItem("lanxang-map-look", button.dataset.look); } catch (e) {}
        drawMap();
      });
    });
    section.querySelectorAll(".map-tree button").forEach(function (row) {
      row.addEventListener("click", function () { pick(row.dataset.node, row); });
    });
    // boxes are sized to their text, so the page's font has to be there first
    var font = document.fonts && document.fonts.load ? document.fonts.load("500 12px Lexend") : Promise.resolve();
    font.then(drawMap, drawMap);
  }

  // Legend: pick one device type out on the map (the rest fade); the same chip again shows everything.
  document.querySelectorAll(".type-legend button[data-group]").forEach(function (button) {
    button.addEventListener("click", function () {
      var on = button.getAttribute("aria-pressed") !== "true";
      document.querySelectorAll(".type-legend button[data-group]").forEach(function (b) {
        b.setAttribute("aria-pressed", String(on && b === button)); });
      svg.querySelectorAll("g[data-group]").forEach(function (g) {
        g.classList.toggle("dim", on && g.getAttribute("data-group") !== button.dataset.group); });
    });
  });

  var exportBtn = document.getElementById("wiring-export");
  if (exportBtn) {
    exportBtn.addEventListener("click", function () {
      var root = getComputedStyle(document.documentElement);
      var copy = svg.cloneNode(true);            // the whole map at 100%, whatever the zoom on screen
      if (map) {
        copy.setAttribute("viewBox", [map.x, map.y, map.w, map.h].join(" "));
        copy.setAttribute("width", map.w);
        copy.setAttribute("height", map.h);
      }
      copy.removeAttribute("class");
      var text = new XMLSerializer().serializeToString(copy).replace(/var\((--[\w-]+)\)/g, function (m, name) {
        return root.getPropertyValue(name).trim() || m; });
      var blob = new Blob([text], {type: "image/svg+xml"});
      var a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = "cabling.svg";
      a.click();
      setTimeout(function () { URL.revokeObjectURL(a.href); }, 1000);
    });
  }

  var refresh = document.getElementById("wiring-refresh");
  if (refresh) {
    refresh.addEventListener("click", function () {
      refresh.disabled = true;
      refresh.textContent = "Scanning…";
      fetch("/api/wiring/refresh", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"})
        .then(function (r) { return r.json().then(function (body) { return [r.ok, body]; }); })
        .then(function (pair) {
          if (pair[0]) { location.reload(); return; }
          say(pair[1].error || "Refresh failed");
          refresh.disabled = false; refresh.textContent = "Refresh map";
        })
        .catch(function (error) { say("Refresh failed: " + error); refresh.disabled = false; refresh.textContent = "Refresh map"; });
    });
  }

  var detail = document.getElementById("port-detail");
  document.addEventListener("click", function (event) {
    var cell = event.target.closest(".fp .port");
    if (!cell || !detail) { return; }
    document.querySelectorAll(".fp .port.sel").forEach(function (other) { other.classList.remove("sel"); });
    cell.classList.add("sel");
    var pairs = JSON.parse(cell.dataset.detail || "[]");
    detail.textContent = "";
    function put(name, cls, parent, text) {
      var e = document.createElement(name);
      if (cls) { e.className = cls; }
      e.textContent = text || "";
      parent.appendChild(e);
      return e;
    }
    put("p", "k", detail, cell.closest(".fp").dataset.box);
    put("h3", "", detail, pairs.length ? pairs[0][1] : "");
    var list = put("dl", "", detail);
    pairs.slice(1).forEach(function (pair) {
      put("dt", "", list, pair[0]);
      put("dd", pair[0] === "Problem" ? "bad" : "", list, pair[1]);
    });
    var box = detail.getBoundingClientRect();
    if (box.top > window.innerHeight || box.bottom < 0) { detail.scrollIntoView({behavior: window.lanxangReduced && lanxangReduced() ? "auto" : "smooth", block: "nearest"}); }
  });

  function showView(name) {
    document.querySelectorAll(".views button").forEach(function (button) {
      var on = button.dataset.view === name;
      button.setAttribute("aria-pressed", on ? "true" : "false");
      var section = document.getElementById(button.dataset.view);
      if (section) { section.hidden = !on; }
    });
    try { localStorage.setItem("lanxang-cabling-view", name); } catch (e) {}
  }
  document.querySelectorAll(".views button").forEach(function (button) {
    button.addEventListener("click", function () { showView(button.dataset.view); });
  });
  try { var saved = localStorage.getItem("lanxang-cabling-view"); if (saved) { showView(saved); } } catch (e) {}

  var vlanPick = document.getElementById("vlan-filter");
  if (vlanPick) {
    vlanPick.addEventListener("change", function () {
      var v = vlanPick.value;
      document.querySelectorAll(".fp .port[data-vlans]").forEach(function (cell) {
        cell.classList.toggle("vlan-off", v !== "" && cell.dataset.vlans.split(" ").indexOf(v) === -1);
      });
    });
  }

  var filter = document.getElementById("portmap-filter");
  if (filter) {
    filter.addEventListener("input", function () {
      var q = filter.value.toLowerCase();
      document.querySelectorAll(".portmap tbody tr").forEach(function (row) {
        row.style.display = row.textContent.toLowerCase().indexOf(q) === -1 ? "none" : "";
      });
    });
  }

  // A device page links to /cabling#fp-<node>: open that front panel.
  var linked = location.hash.indexOf("#fp-") === 0 && document.getElementById(decodeURIComponent(location.hash.slice(1)));
  if (linked) { linked.open = true; linked.scrollIntoView(); }
})();
</script>
"""


EDITOR_SCRIPT = r"""
<script>
(function () {
  // The back-panel layout editor: rows of chips (ports, gaps, hand-added ports) moved by drag and drop or by the
  // arrow buttons on each chip; Save posts to /api/cabling/layout and reloads. DOM via createElement/textContent.
  var holder = document.getElementById("wiring-data");
  if (!holder) { return; }
  var data = JSON.parse(holder.textContent);
  var backs = data.backs || {}, olds = data.old_layouts || {}, devices = data.devices || [], deviceName = {};
  devices.forEach(function (d) { deviceName[d.id] = d.name; });

  function put(tag, parent, text, attrs) {
    var e = document.createElement(tag);
    if (text !== undefined && text !== null) { e.textContent = text; }
    Object.keys(attrs || {}).forEach(function (k) { e.setAttribute(k, attrs[k]); });
    if (parent) { parent.appendChild(e); }
    return e;
  }
  function copy(o) { return JSON.parse(JSON.stringify(o)); }
  function post(path, body) {
    return fetch(path, {method: "POST", credentials: "same-origin", headers: {"Content-Type": "application/json"},
                        body: JSON.stringify(body)})
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (b) { return [r, b]; }); });
  }
  function failure(pair) {
    return pair[1].error || ("Failed: " + pair[0].status
      + (pair[0].status === 401 || pair[0].status === 403 ? " (session expired? reload the page)" : ""));
  }

  function editor(back, onClose) {
    var state = {rows: copy(back.rows.length ? back.rows : [[]]), extras: copy(back.extras || {})}, drag = null, replaces = null;
    var ed = put("div", null, null, {"class": "lay-ed"}), nameInput = null;
    if (!back.box) {
      nameInput = put("input", put("label", ed, "Box name "), null, {type: "text", maxlength: "40", placeholder: "attic-nas"});
    }
    if (back.box && back.box.indexOf("upd:") === 0 && !back.saved) {
      Object.keys(olds).forEach(function (id) {
        var use = put("button", put("div", ed, null, {"class": "lay-tools"}), "Use the old layout (" + olds[id].name + ")", {type: "button"});
        use.addEventListener("click", function () {
          state.rows = copy(olds[id].rows.length ? olds[id].rows : [[]]);
          state.extras = copy(olds[id].extras);
          replaces = id;                           // saving drops the old name's layout
          draw();
          say("Copied the layout saved for " + olds[id].name + ". Save to keep it.", "muted");
        });
      });
    }
    var grid = put("div", ed, null, {"class": "lay-rows"});
    var tools = put("div", ed, null, {"class": "lay-tools"});
    var addGap = put("button", tools, "Add gap", {type: "button"}), addRow = put("button", tools, "Add row", {type: "button"});
    var label = put("input", tools, null, {type: "text", maxlength: "40", placeholder: "Port label, e.g. IPMI", "aria-label": "New port label"});
    var pick = put("select", tools, null, {"aria-label": "Device on this port"});
    put("option", pick, "no device linked", {value: ""});
    devices.forEach(function (d) { put("option", pick, d.name, {value: d.id}); });
    var addPort = put("button", tools, "Add port", {type: "button"});
    var status = put("p", ed, null, {"class": "status muted", role: "status"});
    var buttons = put("div", ed, null, {"class": "lay-tools"});
    var save = put("button", buttons, "Save", {type: "button", "class": "primary"});
    var cancel = put("button", buttons, "Cancel", {type: "button"});
    var reset = back.saved ? put("button", buttons, back.box.indexOf("box:") === 0 ? "Delete box" : "Reset to default", {type: "button"}) : null;

    function say(text, cls) { status.className = "status " + cls; status.textContent = text; }
    function chipText(item) {
      if (item === "-") { return "gap"; }
      if (item.indexOf("extra:") === 0) {
        var extra = state.extras[item.slice(6)] || {label: "?"};
        return extra.label + (extra.device_id ? " → " + (deviceName[extra.device_id] || "device " + extra.device_id) : "");
      }
      return item.indexOf("sfp:") === 0 ? "SFP " + item.slice(4) : item;
    }
    function move(r, i, toRow, toIndex) {
      var item = state.rows[r].splice(i, 1)[0];
      state.rows[toRow].splice(Math.max(0, Math.min(toIndex, state.rows[toRow].length)), 0, item);
      draw();
    }
    function remove(r, i) {
      var item = state.rows[r].splice(i, 1)[0];
      if (item.indexOf("extra:") === 0) { delete state.extras[item.slice(6)]; }
      draw();
    }
    function draw() {
      grid.textContent = "";
      state.rows.forEach(function (row, r) {
        var line = put("div", grid, null, {"class": "lay-row"});
        put("span", line, "Row " + (r + 1), {"class": "lay-n"});
        row.forEach(function (item, i) {
          var kind = item === "-" ? " gap" : item.indexOf("extra:") === 0 ? " extra" : "";
          var chip = put("span", line, null, {"class": "lay-chip" + kind, draggable: "true", "data-index": i});
          put("b", chip, chipText(item));
          [["←", r, i - 1, "left"], ["→", r, i + 1, "right"], ["↑", r - 1, i, "up a row"], ["↓", r + 1, i, "down a row"]].forEach(function (m) {
            if (m[1] < 0 || m[1] >= state.rows.length || (m[1] === r && (m[2] < 0 || m[2] >= row.length))) { return; }
            put("button", chip, m[0], {type: "button", title: "Move " + m[3], "aria-label": "Move " + chipText(item) + " " + m[3]})
              .addEventListener("click", function () { move(r, i, m[1], m[2]); });
          });
          if (kind) {
            put("button", chip, "✕", {type: "button", title: "Remove", "aria-label": "Remove " + chipText(item)})
              .addEventListener("click", function () { remove(r, i); });
          }
          chip.addEventListener("dragstart", function (event) {
            drag = [r, i];
            event.dataTransfer.effectAllowed = "move";
            try { event.dataTransfer.setData("text/plain", item); } catch (e) {}
          });
          chip.addEventListener("dragend", function () { drag = null; });
        });
        if (!row.length && state.rows.length > 1) {
          put("button", line, "Remove row", {type: "button"}).addEventListener("click", function () { state.rows.splice(r, 1); draw(); });
        }
        line.addEventListener("dragover", function (event) { if (drag) { event.preventDefault(); } });
        line.addEventListener("drop", function (event) {
          if (!drag) { return; }
          event.preventDefault();
          var target = event.target.closest(".lay-chip"), from = drag, to = target ? +target.dataset.index : row.length;
          drag = null;
          if (from[0] === r && from[1] < to) { to -= 1; }   // dropped before a later chip of its own row
          move(from[0], from[1], r, to);
        });
      });
    }

    addGap.addEventListener("click", function () { state.rows[state.rows.length - 1].push("-"); draw(); });
    addRow.addEventListener("click", function () {
      if (state.rows.length >= 8) { say("A panel has at most 8 rows.", "bad"); return; }
      state.rows.push([]); draw();
    });
    addPort.addEventListener("click", function () {
      var text = label.value.trim();
      if (!text) { say("Type a label for the port first.", "bad"); label.focus(); return; }
      var n = 1;
      while (state.extras["h" + n]) { n++; }
      state.extras["h" + n] = {label: text, device_id: pick.value};
      state.rows[state.rows.length - 1].push("extra:h" + n);
      label.value = ""; pick.value = ""; say("", "muted"); draw();
    });
    function done(box) { if (box) { location.hash = "fp-srv:" + box; } setTimeout(function () { location.reload(); }, 600); }
    save.addEventListener("click", function () {
      var name = nameInput ? nameInput.value.trim() : back.name;
      if (!name) { say("Give the box a name.", "bad"); nameInput.focus(); return; }
      save.disabled = true; say("Saving...", "muted");
      post("/api/cabling/layout", {box: back.box, name: name, rows: state.rows.filter(function (row) { return row.length; }),
                                   extras: state.extras, replaces: replaces})
        .then(function (pair) {
          if (pair[0].ok) { say("Saved.", "ok"); done(pair[1].box); return; }
          save.disabled = false; say(failure(pair), "bad");
        })
        .catch(function (error) { save.disabled = false; say("Request failed: " + error, "bad"); });
    });
    cancel.addEventListener("click", function () { ed.remove(); onClose(); });
    if (reset) {
      reset.addEventListener("click", function () {
        if (back.box.indexOf("box:") === 0 && !confirm("Delete " + back.name + " and its hand-added ports?")) { return; }
        reset.disabled = true; say("Saving...", "muted");
        post("/api/cabling/layout/delete", {box: back.box})
          .then(function (pair) {
            if (pair[0].ok) { say("Done.", "ok"); done(back.box.indexOf("upd:") === 0 ? back.box : null); return; }
            reset.disabled = false; say(failure(pair), "bad");
          })
          .catch(function (error) { reset.disabled = false; say("Request failed: " + error, "bad"); });
      });
    }
    draw();
    return ed;
  }

  document.addEventListener("click", function (event) {
    var button = event.target.closest("[data-edit]"), back = button && backs[button.dataset.edit];
    if (!back) { return; }
    var details = button.closest("details"), wrap = details.querySelector(".fp-wrap"), bar = button.parentNode;
    wrap.hidden = true; bar.hidden = true;
    wrap.after(editor(back, function () { wrap.hidden = false; bar.hidden = false; }));
  });
  var newBox = document.getElementById("new-box"), host = document.getElementById("new-box-host");
  if (newBox && host) {
    newBox.addEventListener("click", function () {
      newBox.disabled = true;
      host.appendChild(editor({box: null, name: "", saved: false, rows: [[]], extras: {}}, function () { newBox.disabled = false; }));
    });
  }
})();
</script>
"""


def _speed_class(speed):

    return "s10g" if speed >= 10000 else "s25" if speed >= 2500 else "s1g" if speed >= 1000 else "s100"


def _ago(taken_at, now):

    minutes = int((now - taken_at).total_seconds() // 60)
    if minutes < 1:
        return "just now"
    if minutes < 120:
        return f"{minutes} min ago"
    hours = minutes // 60
    return f"{hours} h ago" if hours < 48 else f"{hours // 24} days ago"


def _spark(points, speed):
    """A small 24 h graph of a port's busier direction; the title says now and peak in words."""

    if len(points) < 2:
        return ""
    values = [max(a, b) for _, a, b in points]
    top = max(max(values), 1.0)
    step = 120 / (len(values) - 1)
    line = " ".join(f"{i * step:.1f},{22 - value / top * 20:.1f}" for i, value in enumerate(values))
    load = max(values) / (speed * 1e6) if speed else 0
    tip = (f"now {traffic.text(points[-1][1])} in / {traffic.text(points[-1][2])} out · "
           f"24 h peak {traffic.text(max(values))}" + (f" ({load:.0%} of the link)" if speed else ""))

    return (f'<svg class="spark{" hot" if load >= traffic.HOT else " busy" if load >= traffic.BUSY else ""}" '
            f'width="120" height="24" viewBox="0 0 120 24" role="img" aria-label="{_esc(tip)}">'
            f'<title>{_esc(tip)}</title><polyline points="{line}"/></svg>')


def port_rows(snapshot):
    """One row per cable, upstream side first - shared by the table and the CSV."""

    names = {node["id"]: node["name"] for node in snapshot["nodes"]}
    by_id = {node["id"]: node for node in snapshot["nodes"]}

    return [{"switch": names.get(link["a"], link["a"]), "port": link["a_port"], "bps": link.get("bps"),
             "device": names.get(link["b"], link["b"]), "device_port": link["b_port"], "node": by_id.get(link["b"], {}),
             "speed": link["speed"], "up": link["up"], "via": link["via"],
             "patch": link["patch"] or "", "label": link["label"]}
            for link in snapshot["links"]]


def _csv_safe(value):

    text = str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def cabling_csv(snapshot):

    out = io.StringIO()
    writer = csv.writer(out)
    columns = ["switch", "port", "device", "device_port", "speed", "up", "via", "patch", "label"]
    writer.writerow(columns)
    for row in port_rows(snapshot):
        writer.writerow([_csv_safe(row[column]) for column in columns])

    return out.getvalue()


def _boxes(snapshot, raw, layouts=None):
    """(node id, name, full port table, back) for every shown switch/gateway/AP - SNMP and UniFi alike - with
    back = None; then a back panel (back = {"rows", "extras"}) for every server the scan saw or drew and every
    hand-made box."""

    boxes = [(f"s:{switch['name']}", switch["name"], switch["ports"], None)
             for switch in (raw.get("switches") or {}).values()]
    boxes += [(f"u:{device['mac']}", device["name"], device["ports"], None)
              for device in ((raw.get("unifi") or {}).get("devices") or []) if device.get("ports")]
    shown = {node["id"]: node for node in snapshot["nodes"]}
    boxes = [box for box in boxes if box[0] in shown]

    layouts, servers = layouts or {}, raw.get("servers") or {}
    back_ids = dict.fromkeys([*servers, *(node_id[4:] for node_id in shown if node_id.startswith("srv:")),
                              *(box_id for box_id in layouts if box_id.startswith("box:"))])
    back = []

    for box_id in back_ids:
        node_id, saved = f"srv:{box_id}", layouts.get(box_id)
        if box_id.startswith("box:") and not saved:   # deleted since the last scan
            continue
        if box_id in servers:
            reported = [port for port in servers[box_id].get("ports") or [] if not port.get("extra")]
        else:                                      # a scan from before the servers were kept: its cable ends
            reported = [{"name": link["b_port"], "up": link["up"], "speed": link["speed"]}
                        for link in snapshot["links"] if link["b"] == node_id and link["b_port"]]
        ports = {port["name"]: {"up": bool(port.get("up")), "speed": int(port.get("speed") or 0),
                                "master": port.get("master")} for port in reported}
        name = (shown.get(node_id) or servers.get(box_id) or saved or {}).get("name") or box_id
        rows = {"rows": saved["rows"], "extras": saved["extras"]} if saved else {"rows": default_rows(reported), "extras": {}}
        back.append((node_id, name, ports, rows))

    return boxes + sorted(back, key=lambda box: box[1].lower())


def _layout(name, ports, back, panels):
    """cabling.yaml's faceplate for this name wins; a back panel otherwise uses its saved (or default) rows."""

    if back is None or name in panels:
        return physical_layout(ports, panels.get(name))
    layout = physical_layout(ports, back["rows"] or [[]], back["extras"])
    for cell in layout["ports"]:
        if cell.get("extra"):
            cell["name"] = cell["label"]           # a hand-added port's cable ends on its label (scan.hand_servers)

    return layout


def _fit(label, room=3):
    """The map's port squares hold three characters: a longer label is cut ("IPMI" -> "IP…"); the square's
    tooltip keeps the whole name."""

    return label if len(label) <= room else label[:room - 1] + "\u2026"


def faces(snapshot, raw, panels=None, layouts=None):
    """{node id: the box's ports where they really sit}, for the map's Ports look."""

    out = {}
    for node_id, name, ports, back in _boxes(snapshot, raw, layouts):
        layout = _layout(name, ports, back, panels or {})
        short = short_labels([cell["name"] for cell in layout["ports"] if not cell.get("extra")]) \
            if back is not None and name not in (panels or {}) else {}
        for cell in layout["ports"]:
            if cell.get("extra"):
                cell["label"] = _fit(cell["label"])
            elif cell["name"] in short:            # enp5s0 / enp6s0 would both be "0"; the tooltip keeps the name
                cell["label"] = ("SFP " + _fit(short[cell["name"]], 2) if cell["cage"]   # drawn "S" + label
                                 else _fit(short[cell["name"]]))
        out[node_id] = layout

    return out


def _ports_in_use(snapshot, raw, panels=None, layouts=None):
    """{node id: (in use, all)} for the map, counted like the panels' titles."""

    out = {}
    for node_id, name, ports, back in _boxes(snapshot, raw, layouts):
        if back is None:
            sockets = [cell for cell in _layout(name, ports, back, panels or {})["ports"] if not cell["cage"]]
            out[node_id] = (sum(1 for cell in sockets if cell["up"]), len(sockets))
    return out


def _poe_text(poe):

    if poe.get("fault"):
        return "PoE fault"
    if poe.get("delivering"):
        watts = f' {poe["watts"]:g} W' if poe.get("watts") is not None else ""
        return f'PoE{watts} {poe.get("class") or ""}'.strip()

    return f'PoE capable, not powering ({poe.get("mode") or "off"})'


def _poe_summary(device, names, ports):
    """' · PoE: Port 4, Port 5 (1 powering, 12 W of 30 W)' - which ports can supply PoE, shown without expanding."""

    poe = [ports[n]["poe"] for n in names if (ports.get(n) or {}).get("poe")]
    if not poe:
        return ""
    powering = sum(1 for p in poe if p.get("delivering"))
    budget, used = device.get("poe_budget_w"), device.get("poe_used_w")
    watts = f", {used or 0:g} W of {budget:g} W" if budget else f", {used:g} W" if used else ""
    listed = ", ".join(n for n in names if (ports.get(n) or {}).get("poe"))

    return f" · PoE: {listed} ({powering or 'none'} powering{watts})"


def _faceplates(snapshot, raw, panels=None, layouts=None):

    health = {}
    for issue in snapshot.get("health") or []:
        health.setdefault((issue["device"], issue["port"]), []).append(issue)
    names = {node["id"]: node["name"] for node in snapshot["nodes"]}
    attached = {}
    for link in snapshot["links"]:
        attached[(link["a"], link["a_port"])] = (names.get(link["b"]), link)
        if link["b_port"]:
            attached[(link["b"], link["b_port"])] = (names.get(link["a"]), link)

    devices = {d.get("name"): d for d in list((raw.get("switches") or {}).values())
               + list((raw.get("unifi") or {}).get("devices") or [])}
    html = []
    for node_id, name, ports, back in _boxes(snapshot, raw, layouts):
        layout = _layout(name, ports, back, panels or {})
        cells = []
        for cell in layout["ports"]:
            other, link = attached.get((node_id, cell["name"]), (None, None))
            if cell.get("extra") and cell["name"] in ports:    # a hand label that is also a reported port: whose cable?
                other, link = None, None
            if back is not None:
                master = (ports.get(cell["name"]) or {}).get("master")
                if not link and (node_id, master) in attached:      # a bond's cable ends on the bond's name
                    other, link = attached[(node_id, master)]
                if link:                           # the other end, as on a cable tag: "core-switch gi14"
                    other = f'{other} {link["a_port"] if link["b"] == node_id else link["b_port"]}'.strip()
                if cell.get("extra") and link:     # a hand-added port has no state of its own: its cable's
                    cell.update(up=link["up"], speed=link["speed"])
                cell = {**cell, "label": cell["name"]}
            state_text = ("not seen" if cell.get("seen") is False else "added by hand" if cell.get("extra") and not link
                          else speed_text(cell["speed"]) if cell["up"] else "down")
            tip = " · ".join(filter(None, [cell["name"], state_text, other,
                                           f"{link['patch']} {link['label']}".strip() if link else ""]))
            # Positioned like the front panel: x in port columns, row 0 = top (odd ports on rack switches).
            if cell["cage"]:
                tip = f'{cell["name"]} SFP cage (combo: shares {cell["name"]} with the RJ45 port)'
            poe = None if cell["cage"] else (ports.get(cell["name"]) or {}).get("poe")
            if poe:
                tip += " · " + _poe_text(poe)
            issues = [] if cell["cage"] else health.get((name, cell["name"]), [])
            state = ("h-bad " if any(i["level"] == "bad" for i in issues) else "h-watch ") if issues else ""
            if issues:
                tip += " · " + " · ".join(f'{i["reason"]}: {i["detail"]}' for i in issues)
            poe_class = ("poe " if poe["delivering"] else "poe-cap ") if poe else ""
            info = {} if cell["cage"] else ports.get(cell["name"]) or {}
            tip += _topology_text(info)
            vlans = _vlans(info)
            standby = "standby " if info.get("stp") in IDLE and cell["up"] else ""
            pairs = _port_detail(cell, other, link, poe, info, issues)
            if cell.get("seen") is False:
                pairs[1] = ("Status", "not seen: the machine no longer reports this port")
            elif state_text == "added by hand":
                pairs[1] = ("Status", "added by hand, not linked to a cable")
            unseen = "unseen " if cell.get("seen") is False else ""
            speed = f'<small>{_esc(state_text)}</small>' if back is not None and not cell.get("extra") else ""
            cells.append(f'<button type="button" class="port {state}{poe_class}{standby}{unseen}{"cage " if cell["cage"] else ""}{"up " if cell["up"] else ""}{_speed_class(cell["speed"])}" '
                         + (f'data-vlans="{" ".join(map(str, vlans))}" ' if vlans else "") +
                         f'data-detail="{_esc(json.dumps(pairs))}" '
                         f'style="left:calc({cell["x"]:g} * var(--pw));top:calc({cell["row"]} * var(--ph))" '
                         f'title="{_esc(tip)}"><b>{_esc(cell["label"])}</b>{speed}<small>{_esc(other or "")}</small></button>')
        logical = "".join(
            f'<span class="lag" title="{_esc(port)}">{_esc(port)}'
            f'{" · " + _esc(attached[(node_id, port)][0]) if (node_id, port) in attached else ""}</span>'
            for port in layout["logical"] if (node_id, port) in attached)
        sockets = [cell for cell in layout["ports"] if not cell["cage"] and not cell.get("extra")]   # a combo cage is the same port
        up = sum(1 for cell in sockets if cell["up"])
        poe_note = ('<p class="when">Yellow = can supply PoE: solid with ' + icon("bolt") + 'when powering a device, '
                    'dashed when not.</p>' if any(p.get("poe") for p in ports.values()) else "")
        model = "back panel" if back is not None else (devices.get(name) or {}).get("model") if node_id.startswith("s:") else ""
        cabled = back is None or any(node_id in (link["a"], link["b"]) for link in snapshot["links"])
        html.append(f'<details{" open" if cabled else ""} id="fp-{_esc(node_id)}"><summary>{_esc(name)} '
                    + (f'<span class="when">· {_esc(model)}</span> ' if model else "") +
                    f'<span class="when">· {up}/{len(sockets)} ports up{_esc(_poe_summary(devices.get(name) or {}, [c["name"] for c in sockets], ports))}</span></summary>'
                    f'<div class="fp-wrap"><div class="fp{" back" if back is not None else ""}" data-box="{_esc(name)}" style="width:calc({layout["width"]:g} * var(--pw));'
                    f'height:calc({layout["rows"]} * var(--ph))">{"".join(cells)}</div></div>'
                    + (f'<p class="when">Port-channels: {logical}</p>' if logical else "") + poe_note
                    + _edit_bar(node_id, back, name in (panels or {})) + '</details>')

    every = sorted({vlan for _, _, ports, _ in _boxes(snapshot, raw, layouts) for info in ports.values() for vlan in _vlans(info)})
    pick = ('<div class="cab-tools"><label for="vlan-filter">VLAN</label><select id="vlan-filter"><option value="">all</option>'
            + "".join(f'<option value="{vlan}">{vlan}</option>' for vlan in every) + '</select></div>'
            if len(every) > 1 else "")

    if not html:
        return '<p class="muted">No switch port data yet.</p>'
    return (pick + '<div class="fp-layout"><div>' + "".join(html) + '</div><aside class="pd" id="port-detail" '
            'aria-live="polite"><p class="muted">Pick a port to see what is plugged in and how it is doing.</p></aside></div>')


def _edit_bar(node_id, back, locked):

    if back is None:
        return ""
    if locked:
        return '<p class="when">This panel is set in cabling.yaml, so it is edited there.</p>'

    return f'<div class="lay-bar"><button type="button" data-edit="{_esc(node_id)}">Edit layout</button></div>'


def _editor_data(snapshot, raw, panels, layouts, devices):
    """The editor's part of the page JSON: each editable back panel's rows as shown (saved rows plus late ports),
    saved updates layouts no machine claims (offered after a rename) and the inventory's devices to link to."""

    layouts, backs, claimed = layouts or {}, {}, set()
    for node_id, name, ports, back in _boxes(snapshot, raw, layouts):
        if back is None:
            continue
        claimed.add(node_id[4:])
        if name not in (panels or {}):
            backs[node_id] = {"box": node_id[4:], "name": name, "saved": node_id[4:] in layouts,
                              "rows": with_late(ports, back["rows"]), "extras": back["extras"]}

    def device_name(device):
        sighting = (device.get("sightings") or [{}])[0]
        return device.get("name") or sighting.get("hostname") or sighting.get("ip") or f'device {device["id"]}'

    return {"backs": backs,
            "old_layouts": {box: layout for box, layout in layouts.items() if box.startswith("upd:") and box not in claimed},
            "devices": sorted(({"id": str(device["id"]), "name": device_name(device)} for device in devices or []),
                              key=lambda device: device["name"].lower())}


def _port_detail(cell, other, link, poe, info, issues):
    """[(label, value)] for the port panel; the first pair is its heading."""

    if cell["cage"]:
        return [("Port", f'{cell["name"]} SFP cage'), ("Shares", f'{cell["name"]} with the RJ45 port (combo)')]
    pairs = [("Port", f'Port {cell["label"]}' + (f" \u2192 {other}" if other else "")),
             ("Status", speed_text(cell["speed"]) if cell["up"] else "down"),
             ("Connected", other or "nothing Lanxang can name")]
    if link and link.get("bps") is not None:
        load = f' ({link["load"] * 100:.0f}% of the link)' if link.get("load") is not None else ""
        pairs.append(("Traffic now", traffic.text(link["bps"]) + load))
    if link and (link.get("patch") or link.get("label")):
        pairs.append(("Patch", f'{link.get("patch") or ""} {link.get("label") or ""}'.strip()))
    if poe:
        pairs.append(("PoE", _poe_text(poe)))
    if info.get("vlan") or info.get("tagged"):
        tagged = ", ".join(map(str, sorted(info.get("tagged") or [])))
        pairs.append(("VLAN", f'{info["vlan"]} untagged' + (f", tagged {tagged}" if tagged else "") if info.get("vlan")
                      else f"tagged {tagged}"))
    if info.get("lag"):
        pairs.append(("Bundle", f'part of {info["lag"]}'))
    if info.get("stp") in IDLE and cell["up"]:
        pairs.append(("Standby", "spanning tree keeps this cable idle so there is no loop"))
    pairs += [("Problem", f'{issue["reason"]}: {issue["detail"]}') for issue in issues]

    return pairs


def _vlans(info):

    return sorted({info["vlan"]} if info.get("vlan") else set()) + sorted(set(info.get("tagged") or []) - {info.get("vlan")})


def _topology_text(info):

    parts = []
    if info.get("lag"):
        parts.append(f'in {info["lag"]}')
    if info.get("stp") in IDLE:
        parts.append(f'spanning tree: {info["stp"]} (standby)')
    if info.get("vlan"):
        parts.append(f'VLAN {info["vlan"]}' + (f', tagged {", ".join(map(str, sorted(info["tagged"])))}'
                                               if info.get("tagged") else ""))
    elif info.get("tagged"):
        parts.append(f'tagged VLANs {", ".join(map(str, sorted(info["tagged"])))}')

    return "".join(" · " + part for part in parts)


def _health(snapshot):
    """The Cable health list, problems first. Snapshots saved before cable health existed show nothing."""

    if "health" not in snapshot:
        return ""
    issues = sorted(snapshot["health"], key=lambda i: (i["level"] != "bad", i["device"], i["port"]))
    if not issues:
        body = '<p class="muted">No problems: every connected port is clean since the last scan.</p>'
    else:
        body = "<ul>" + "".join(
            f'<li class="{i["level"]}"><span class="lvl">{"Problem" if i["level"] == "bad" else "Watch"}</span>'
            f'<b>{_esc(where(i))}</b> · {_esc(i["reason"])}: {_esc(i["detail"])}</li>'
            for i in issues) + "</ul>"

    return ('<section id="health"><h2>Cable health</h2>' + body +
            '<p class="when">Checked on every scan. Growing CRC errors, duplex mismatches and PoE faults send an '
            'alert; a slower link, a link that dropped or a nearly used PoE budget is only shown here. '
            + icon("bolt") + '= port powering a device, dashed outline = port that can supply PoE.</p></section>')


def suggestion_banner(suggested):
    """'N devices could show their ports with a login' - links to the Setup tab's Switches card."""

    if not suggested:
        return ""
    names = ", ".join(entry["name"] for entry in suggested[:3]) + (" and more" if len(suggested) > 3 else "")
    count = len(suggested)

    return (f'<p class="suggest">{icon("key")}{count} device{"s" * (count != 1)} on your network could show '
            f'{"their" if count != 1 else "its"} ports with a login: {_esc(names)}. '
            '<a href="/settings#switches">Add on the Setup tab \u2192</a></p>')


def _summary(snapshot, raw):

    boxes = sum(1 for *_, back in _boxes(snapshot, raw) if back is None)
    problems = len(snapshot.get("health") or []) + len(snapshot["warnings"])
    return (f"{boxes} switch{'es' * (boxes != 1)} · {plural(len(snapshot['links']), 'cable')} · "
            + (f"{problems} to check" if problems else "nothing to check"))


def render_cabling_page(latest, changes, enabled, now=None, faceplates=None, suggested=(), history=None, layouts=None,
                        devices=None, drives=None):

    if not enabled:
        body = ('<p class="muted">The cabling map is off. Add a managed switch or a UniFi console on the '
                f'<a href="/settings#switches">Setup tab</a> (or a <code>wiring:</code> section in {config_name()}), '
                'and copy cabling.example.yaml to cabling.yaml for patch panels.</p>' + suggestion_banner(suggested))
        return render_page("Cabling", CABLING_STYLE + body, active="cabling")

    refresh = '<button class="primary" id="wiring-refresh" type="button">Refresh map</button>'

    if not latest:
        body = (f'<div class="cab-head">{refresh}</div><p id="msg"></p>'
                '<p class="muted">No wiring scan yet — press Refresh map (or run <code>lanxang wiring scan</code>).</p>')
        return render_page("Cabling", CABLING_STYLE + body + DIAGRAM_SCRIPT, active="cabling")

    now = now or utcnow()
    snapshot, sources = latest["snapshot"], latest["sources"]

    chips = []
    for name, source in sources.items():
        state = "ok" if source["ok"] else "stale" if source["stale"] else "error"
        detail = source["error"] or source["note"] or "ok"
        chips.append((state == "ok", f'<span class="chip {state}" title="{_esc(detail)}">{_esc(name)}'
                     f'{" · stale" if state == "stale" else ""}{" · " + _esc(source["note"]) if source["note"] else ""}</span>'))

    warnings = "".join(f"<li>{_esc(warning)}</li>" for warning in snapshot["warnings"])
    notes = "".join(f"<li>{_esc(note)}</li>" for note in snapshot.get("notes") or [])
    boxes = faces(snapshot, latest.get("raw") or {}, faceplates, layouts)
    drawn = arrange(drawing(snapshot, _ports_in_use(snapshot, latest.get("raw") or {}, faceplates, layouts), drives), boxes)
    data = json.dumps({"map": drawn, "faces": boxes,
                       **_editor_data(snapshot, latest.get("raw") or {}, faceplates, layouts, devices)}).replace("<", "\\u003c")

    rows = "".join(
        f'<tr><td data-label="Switch">{_esc(row["switch"])}</td><td data-label="Port">{_esc(row["port"])}</td><td data-label="Device">{type_icon(row["node"]) if row["node"] else ""}{_esc(row["device"])}</td>'
        f'<td data-label="Device port">{_esc(row["device_port"])}</td><td class="{"" if row["up"] else "down"}" data-label="Link">'
        f'{_esc(speed_text(row["speed"]) if row["up"] else "down")}</td><td data-label="Patch">{_esc(row["patch"])}</td>'
        f'<td class="rate" data-label="Traffic (24 h)">{_spark((history or {}).get((row["switch"], row["port"]), []), row["speed"])}'
        f'{_esc(traffic.text(row["bps"])) if row["bps"] is not None else ""}</td>'
        f'<td data-label="Label">{_esc(row["label"])}</td><td data-label="Source">{_esc(row["via"])}</td></tr>'
        for row in port_rows(snapshot))

    by_name = {node["name"]: node for node in snapshot["nodes"]}
    panels = "".join(
        f'<tr><td data-label="Panel port">{_esc(panel["panel"])}-{panel["port"]:02d}</td><td data-label="Label">{_esc(panel["label"])}</td>'
        f'<td data-label="Switch port">{_esc(panel["switch"])} {_esc(panel["switch_port"])}</td><td data-label="Device">{type_icon(by_name[panel["device"]]) if panel["device"] in by_name else ""}{_esc(panel["device"])}</td>'
        f'<td data-label="Link">{_esc(speed_text(panel["speed"]) if panel["up"] else "down")}</td></tr>'
        for panel in snapshot["panels"])
    panel_html = (f'<div class="table-wrap"><table class="portmap stack"><thead><tr><th>Panel port</th><th>Label</th><th>Switch port</th>'
                  f'<th>Device</th><th>Link</th></tr></thead><tbody>{panels}</tbody></table></div>' if panels else
                  '<p class="muted">No patch panels described yet — add them to cabling.yaml '
                  '(see cabling.example.yaml).</p>')

    change_html = ("<ul>" + "".join(f"<li>{_esc(change['text'])}</li>" for change in changes) + "</ul>"
                   if changes else '<p class="muted">No changes since the previous scan.</p>')

    taken = latest["taken_at"]
    body = (
        '<div class="cab-head"><div class="views seg" role="group" aria-label="View"><button type="button" data-view="faceplates" '
        'aria-pressed="true">Panels</button><button type="button" data-view="diagram" aria-pressed="false">Map</button></div>'
        f'<span class="cab-sum">{_esc(_summary(snapshot, latest.get("raw") or {}))} · refreshed '
        f'<time datetime="{_esc(taken.isoformat())}Z">{_esc(_ago(taken, now))}</time></span>'
        f'{"".join(chip for ok, chip in chips if not ok)}{refresh}</div>'
        '<p id="msg"></p>'
        + suggestion_banner(suggested)
        + (f'<ul class="warn">{warnings}</ul>' if warnings else "") +
        f'<section id="faceplates" aria-label="Panels"><div class="lay-bar"><button type="button" id="new-box">New box</button>'
        '<span class="when">for a machine that can\'t report its ports (a NAS, a printer)</span></div><div id="new-box-host"></div>'
        f'{_faceplates(snapshot, latest.get("raw") or {}, faceplates, layouts)}</section>'
        + '<section id="diagram" aria-label="Map" data-look="simple" hidden><div class="map-head">'
        '<div class="look seg" role="group" aria-label="How much the map shows"><button type="button" data-look="simple" '
        'aria-pressed="true">Simple</button><button type="button" data-look="detailed" aria-pressed="false">Detailed</button>'
        '<button type="button" data-look="ports" aria-pressed="false">Ports</button></div>'
        '<span class="when">Pick a device to see its cable and traffic.<span class="p-only drawn"> Its cables stand out; pick it again for all.</span></span></div>'
        '<div class="frame" tabindex="0" role="region" aria-label="Cabling map: drag to move it, Ctrl+wheel or + and - to zoom, 0 to fit">'
        '<div class="map-tools" role="group" aria-label="Map zoom">'
        '<button type="button" data-zoom="in" aria-label="Zoom in" title="Zoom in (+)">+</button>'
        '<button type="button" data-zoom="out" aria-label="Zoom out" title="Zoom out (-)">\u2212</button>'
        '<button type="button" data-zoom="fit" aria-label="Fit the whole map" title="Fit the whole map (0)">Fit</button>'
        '<button type="button" data-zoom="actual" aria-label="Actual size, 100%">100%</button>'
        '<button type="button" data-zoom="full" aria-label="Full screen" hidden>Full screen</button></div>'
        '<svg id="wiring-svg" xmlns="http://www.w3.org/2000/svg"></svg></div>'
        '<p class="map-info" id="map-info" aria-live="polite"></p>'
        + tree(drawn) + key(drawn)
        + '<div class="d-only">' + legend(drawn["nodes"]) + '</div>'
        '<button id="wiring-export" type="button">Export SVG</button>'
        + behind_list(snapshot["nodes"]) +
        f'<script type="application/json" id="wiring-data">{data}</script></section>'
        + (f'<ul class="notes">{notes}</ul>' if notes else "")
        + _health(snapshot) +
        '<section id="portmap"><h2>Port map</h2><div class="cab-tools">'
        '<input id="portmap-filter" type="search" placeholder="Filter: device, port, label…" aria-label="Filter port map">'
        '<a class="btn" href="/cabling.csv" download>Export CSV</a></div>'
        '<div class="table-wrap"><table class="portmap stack"><thead><tr><th>Switch</th><th>Port</th><th>Device</th><th>Device port</th>'
        f'<th>Link</th><th>Patch</th><th>Traffic (24 h)</th><th>Label</th><th>Source</th></tr></thead><tbody>{rows}</tbody></table></div></section>'
        f'<section id="patch"><h2>Patch panels</h2>{panel_html}</section>'
        f'<section id="changes"><h2>Changes since the previous scan</h2>{change_html}</section>'
        + (f'<p class="when">Read from: {" ".join(chip for ok, chip in chips if ok)}</p>' if any(ok for ok, _ in chips) else "")
    )

    return render_page("Cabling", CABLING_STYLE + body + DIAGRAM_SCRIPT + EDITOR_SCRIPT, active="cabling")
