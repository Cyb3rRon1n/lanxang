"""
The model advisor on the Setup page's AI card, and its /api/advisor routes.

The page gets one JSON view (what the machine has, what fits, what is installed, what the background job is doing)
and draws everything from it in the browser with textContent, so a model name can never become markup. The same
view is embedded in the page for the first draw and served by GET /api/advisor for every refresh.
"""

import json
import urllib.request

from lanxang.clock import utcnow
from lanxang.config import local
from lanxang.config.loader import load_config
from lanxang.config.local import config_name
from lanxang.intelligence import advisor, evals, jobs
from lanxang.intelligence.evals import chat
from lanxang.posture.store import PostureStore
from lanxang.web.render import _esc, _moment, friendly_time

TAGS_TIMEOUT = 5

SOURCES = {"local": "on this machine", "ssh": "over SSH", "you": "chosen by you"}


def installed_models(host):
    """Ollama's model names, or None when it doesn't answer: the panel then shows ratings only."""

    try:
        with urllib.request.urlopen(host.rstrip("/") + "/api/tags", timeout=TAGS_TIMEOUT) as response:
            return [row.get("name", "") for row in json.load(response).get("models", [])]

    except Exception:
        return None


def _describe(hw):
    """
    "RTX 4070 12 GB + RTX 3060 Ti 8 GB", or the plain words for a machine with no GPU list. A unified machine also
    names its shared pool, since that (not the GPU's own figure) is what a model gets.
    """

    gpus = [gpu["name"].replace("NVIDIA GeForce ", "")
            + ("" if gpu.get("memory_mb") is None else f" {round(gpu['memory_mb'] / 1024)} GB") for gpu in hw["gpus"]]
    ram = f"{round(hw['ram_mb'] / 1024)} GB " if hw.get("ram_mb") else ""

    if gpus:
        return " + ".join(gpus) + (f", {ram}unified memory" if hw.get("unified") and ram else "")

    return ram + ("unified memory" if hw.get("unified") else "memory, no GPU")


def build_view(settings, now, reason=None, installed=None, ask=True):
    """
    What GET /api/advisor returns. `installed` is only asked of Ollama when the caller didn't bring it; ask=False
    skips that (the Setup page's first view, so a dead Ollama never slows the page) and marks the view "pending"
    so the script fetches the full one right after load.
    """

    store = PostureStore()
    hw = advisor.saved(store)

    if hw is None and reason is None:
        kind, why = advisor.target(settings)
        reason = why if kind == "none" else "Not detected yet - press Detect."

    advice = None
    names = None

    if hw is not None:
        names = installed if installed is not None or not ask else None
        if names is None and ask:
            names = installed_models(settings.intelligence.ollama_host)
        scorecard = evals.load_scorecard()
        statuses = store.statuses()
        advice = advisor.advise(hw, scorecard, advisor.own_results(statuses), names,
                                advisor.own_results(statuses, chat.STATUS))
        by_model = {entry["model"]: entry for entry in scorecard}

        for row in advice["rows"]:
            entry = by_model[row["model"]]
            row.update(scores=entry["scores"], measured_on=entry["measured_on"], date=entry["date"],
                       chat_scores=(entry.get("chat") or {}).get("scores"))

    shown = None

    if hw is not None:
        moment = _moment(hw["at"])
        text = hw["machine"] if hw["source"] == "you" else _describe(hw)
        source_text = SOURCES.get(hw["source"], hw["source"])
        line = f"{text}, chosen by you" if hw["source"] == "you" else f"{text}, detected {source_text}"
        shown = {**hw, "text": text, "source_text": source_text, "line": line,
                 "at_text": friendly_time(moment, now) if moment else ""}

    return {"hardware": shown, "reason": reason, "advice": advice, "job": jobs.JOBS.state(),
            "model": settings.intelligence.model, "analyst": settings.intelligence.analyst,
            "analyst_locked": local.locked(("intelligence", "analyst")),
            "installed_known": names is not None, "pending": hw is not None and not ask, "host": settings.intelligence.ollama_host,
            "choices": [{"key": key, "label": label} for key, label, *_ in advisor.MANUAL],
            "categories": evals.CATEGORY_NAMES, "chat_categories": chat.CATEGORY_NAMES}


def get(query=""):
    """GET /api/advisor. ?job=1 is the cheap poll: just the job, no hardware or Ollama lookups."""

    if "job=1" in query.split("&"):
        return 200, {"job": jobs.JOBS.state()}

    return 200, build_view(load_config(), utcnow())


def _need_object(body):

    return None if isinstance(body, dict) else (400, {"error": "expected a JSON object"})


def _start(starter, body):

    model = body.get("model")

    if not isinstance(model, str) or not jobs.MODEL_NAME.match(model):
        return 400, {"error": "not a model name"}

    ok, message = starter(load_config(), model)

    if not ok:
        return (409 if message.startswith("busy:") else 400), {"error": message}

    return 200, {"ok": True, "job": jobs.JOBS.state()}


def _use(body):
    """Make this the chat/analyst model. A value the config file sets is never written from the page."""

    model = body.get("model")

    if not isinstance(model, str) or not jobs.MODEL_NAME.match(model):
        return 400, {"error": "not a model name"}

    if local.locked(("intelligence", "model")):
        return 409, {"error": f"set in {config_name()}; edit it there"}

    changes = {"model": model}
    note = ""

    if body.get("analyst") is True:
        if local.locked(("intelligence", "analyst")):
            note = f" The security analyst switch is set in {config_name()}, so it was left as it is."
        else:
            changes["analyst"] = True

    local.save_settings({"intelligence": changes})

    # The page copies these into the AI card's form, so its next Save doesn't put the old model back.
    return 200, {"ok": True, "message": f"Using {model}." + note, "model": model,
                 "analyst": load_config().intelligence.analyst}


def handle_post(path, body):
    """(status, payload) for POST /api/advisor/<detect|choose|pull|test|use>, or None when the path isn't ours."""

    action = path.removeprefix("/api/advisor/")

    if action == path or action not in ("detect", "choose", "pull", "test", "use"):
        return None

    refused = _need_object(body)

    if refused:
        return refused

    if action == "detect":
        settings, now = load_config(), utcnow()
        _, reason = advisor.detect(settings, now=now)

        return 200, build_view(settings, now, reason=reason)

    if action == "choose":
        try:
            advisor.choose(body.get("key"), utcnow())

        except ValueError:
            return 400, {"error": "unknown choice"}

        return 200, build_view(load_config(), utcnow())

    if action == "pull":
        return _start(jobs.JOBS.start_pull, body)

    if action == "test":
        return _start(jobs.JOBS.start_test, body)

    return _use(body)


def panel_html(config):
    """The advisor panel for the AI card: nothing for no AI, one line for Claude, the full panel for Ollama."""

    provider = config.intelligence.provider

    if provider == "anthropic":
        return '<p class="muted adv-note">The security analyst works with Claude too; ratings are for local models.</p>'

    if provider != "ollama":
        return ""

    view = json.dumps(build_view(config, utcnow(), ask=False))

    return (f'<div class="advisor" id="advisor" data-view="{_esc(view)}"><h3>Which model should I run?</h3>'
            '<p class="muted adv-wait">Looking at your hardware...</p></div>'
            '<dialog id="adv-dialog"><form method="dialog"><p id="adv-ask"></p><div class="buttons">'
            '<button value="cancel">Cancel</button><button class="primary" value="ok">Download</button>'
            "</div></form></dialog>")


STYLE = """
.advisor { margin-top:1rem; border-top:1px solid var(--line2); padding-top:.6rem; }
.advisor h3 { margin:.2rem 0 .4rem; font-size:1rem; }
.advisor .adv-line { margin:.3rem 0; display:flex; gap:.5rem; flex-wrap:wrap; align-items:center; }
.advisor .adv-line > span { flex:1 1 14rem; min-width:0; overflow-wrap:anywhere; }
.advisor .adv-pick { border:1px solid var(--ok-line); border-radius:8px; padding:.6rem .8rem; margin:.6rem 0; }
.advisor .adv-pick b { font-size:1.05rem; }
.advisor .adv-pick .buttons { justify-content:flex-start; margin-top:.5rem; }
.advisor .adv-warn { color:var(--warn-text); }
.advisor .adv-bad { color:var(--red); }
.advisor progress { width:100%; max-width:24rem; accent-color:var(--accent); }
.advisor details.adv-row { border-top:1px solid var(--line); padding:.3rem 0; }
.advisor details.adv-row summary { cursor:pointer; display:flex; gap:.2rem .8rem; flex-wrap:wrap; align-items:baseline; }
.advisor details.adv-row summary b { flex:1 1 9rem; overflow-wrap:anywhere; }
.advisor .adv-tag { font-size:.75rem; border:1px solid var(--line2); border-radius:999px; padding:0 6px; color:var(--muted); }
.advisor .adv-tag.good { border-color:var(--ok-line); color:var(--green); }
.advisor dl { margin:.3rem 0 .3rem 1rem; display:grid; grid-template-columns:max-content 1fr; gap:.1rem .8rem; }
.advisor dd { margin:0; }
.advisor > details > summary { cursor:pointer; margin:.4rem 0; }
.advisor details.adv-choose > summary { color:var(--muted); }
.advisor select { width:auto; max-width:100%; }
#adv-dialog { background:var(--surface); color:var(--text); border:1px solid var(--line2); border-radius:10px;
  max-width:min(26rem, 92vw); }
#adv-dialog::backdrop { background:rgba(0,0,0,.5); }
"""

# Draws the view with textContent only. Polls ?job=1 every 2 s while a job runs and the tab is visible.
SCRIPT = """
(function () {
  const root = document.getElementById("advisor");
  if (!root) return;
  const dialog = document.getElementById("adv-dialog");
  let view = JSON.parse(root.dataset.view), timer = null, message = "", failed = false;

  const el = (tag, text, cls) => {
    const node = document.createElement(tag);
    if (text !== undefined && text !== null) node.textContent = text;
    if (cls) node.className = cls;
    return node;
  };
  const button = (label, onclick, cls) => {
    const node = el("button", label, cls);
    node.type = "button";
    node.addEventListener("click", onclick);
    return node;
  };
  const send = async (path, body, then) => {
    try {
      const response = await fetch("/api/advisor" + path, {method: body === undefined ? "GET" : "POST",
        credentials: "same-origin", headers: {"Content-Type": "application/json"},
        body: body === undefined ? undefined : JSON.stringify(body)});
      const data = await response.json().catch(() => ({}));
      if (!response.ok) { message = data.error || ("Failed: " + response.status +
        (response.status === 401 || response.status === 403 ? " (session expired? reload the page)" : "")); failed = true; }
      else { failed = false; message = data.message || ""; if (data.hardware !== undefined) view = data; if (data.job) view.job = data.job; }
      if (!failed && then) then(data);
    } catch (error) { message = "Request failed: " + error; failed = true; }
    draw();
    watch();
  };
  const refresh = () => send("");

  const watch = () => {
    clearTimeout(timer);
    if (view.job.running && !document.hidden) timer = setTimeout(poll, 2000);
  };
  const poll = async () => {
    if (document.hidden) return;
    try {
      const response = await fetch("/api/advisor?job=1", {credentials: "same-origin"});
      const data = await response.json().catch(() => ({}));
      if (!response.ok || !data.job) {
        failed = true;
        message = response.status === 401 || response.status === 403 ? "Signed out - reload the page"
          : (data.error || "Couldn't check the job: " + response.status);
        draw();
        return;     // stop polling; a button press or reload starts it again
      }
      const wasRunning = view.job.running;
      view.job = data.job;
      if (wasRunning && !data.job.running) { await refresh(); return; }
    } catch (error) { /* a network blip: try again next tick */ }
    draw();
    watch();
  };
  document.addEventListener("visibilitychange", () => { if (!document.hidden && view.job.running) poll(); });

  const ask = (row) => {
    document.getElementById("adv-ask").textContent = "Download " + row.model + " (" + row.memory_gb + " GB) to " + view.host + "?";
    dialog.returnValue = "cancel";
    dialog.addEventListener("close", () => { if (dialog.returnValue === "ok") send("/pull", {model: row.model}); }, {once: true});
    dialog.showModal();
  };

  // "Use for analyst" saved the model: copy it into the AI card's form above, or that form's next Save (it still
  // holds the old values) would quietly put the old model back.
  const used = (data) => {
    const form = document.querySelector('form[data-card="ai"]');
    const input = form && form.querySelector('[name="model"]'), box = form && form.querySelector('[name="analyst"]');
    if (input && !input.disabled) input.value = data.model;
    if (box && !box.disabled) box.checked = !!data.analyst;
    view.model = data.model;
    view.analyst = !!data.analyst;
  };

  const hardware = (box) => {
    const hw = view.hardware, line = el("div", null, "adv-line");
    if (hw) {
      const text = el("span", hw.source === "you" ? hw.line : hw.line + ", ");
      if (hw.source !== "you") {
        const when = el("time", hw.at_text);
        when.dataset.when = "rel";
        when.setAttribute("datetime", hw.at + "Z");
        text.appendChild(when);
      }
      line.appendChild(text);
    }
    line.appendChild(button("Detect again", () => { message = "Detecting..."; failed = false; draw(); send("/detect", {}); }));
    box.appendChild(line);
    if (view.reason) box.appendChild(el("p", view.reason, "adv-warn"));
    // Always there, so a wrong detection can be corrected too; open only when there is nothing to correct.
    const choose = el("details", null, "adv-choose");
    choose.open = !!view.reason || !hw;
    choose.appendChild(el("summary", "Not right? Choose what the AI machine has:"));
    const pick = el("select");
    pick.setAttribute("aria-label", "What the AI machine has");
    for (const choice of view.choices) { const o = el("option", choice.label); o.value = choice.key; pick.appendChild(o); }
    const row = el("div", null, "adv-line");
    row.appendChild(pick);
    row.appendChild(button("Save", () => send("/choose", {key: pick.value}), "primary"));
    choose.appendChild(row);
    box.appendChild(choose);
  };

  const job = (box) => {
    const j = view.job;
    if (!j.kind) return;
    const noun = j.kind === "pull" ? "Download" : "Test";
    if (j.running) {
      box.appendChild(el("p", noun + " of " + j.model + " running" + (j.percent !== null ? " (" + j.percent + "%)" : "") +
        (j.detail ? ": " + j.detail : "")));
      const bar = el("progress");
      bar.max = 100;
      if (j.percent !== null) bar.value = j.percent;
      box.appendChild(bar);
    } else if (j.error) {
      const line = el("div", null, "adv-line");
      line.appendChild(el("span", noun + " of " + j.model + " failed: " + j.error, "adv-bad"));
      line.appendChild(button("Retry", () => send(j.kind === "pull" ? "/pull" : "/test", {model: j.model})));
      box.appendChild(line);
    } else {
      box.appendChild(el("p", noun + " of " + j.model + " finished.", "muted"));
    }
  };

  const fitText = (fit) => fit === "fits" ? "Fits" : fit === "slow" ? "Fits, slow" : "Doesn't fit";

  const rowBox = (row) => {
    const box = el("details", null, "adv-row"), head = el("summary");
    head.appendChild(el("b", row.model));
    head.appendChild(el("span", row.memory_gb + " GB"));
    head.appendChild(el("span", fitText(row.fit), "adv-tag" + (row.fit === "fits" ? " good" : "")));
    head.appendChild(el("span", "Analyst " + row.overall + " " + row.label));
    head.appendChild(el("span", row.chat ? "Chat " + row.chat.overall + " " + row.chat.label : "Chat not measured", row.chat ? "" : "muted"));
    if (row.installed) head.appendChild(el("span", "installed", "adv-tag"));
    box.appendChild(head);
    const list = el("dl");
    for (const key of Object.keys(view.categories)) {
      list.appendChild(el("dt", view.categories[key]));
      list.appendChild(el("dd", String(row.scores[key])));
    }
    box.appendChild(list);
    if (row.chat_scores) {
      box.appendChild(el("p", "Chat", "muted"));
      const chatList = el("dl");
      for (const key of Object.keys(view.chat_categories)) {
        chatList.appendChild(el("dt", view.chat_categories[key]));
        chatList.appendChild(el("dd", String(row.chat_scores[key])));
      }
      box.appendChild(chatList);
    }
    box.appendChild(el("p", "measured on " + row.measured_on + ", " + row.date, "muted"));
    if (row.own) box.appendChild(el("p", "measured on your machine: " + row.own.overall + " " + row.own.label +
      (row.own.date ? ", " + row.own.date : ""), "muted"));
    if (row.chat && row.chat.own) box.appendChild(el("p", "chat measured on your machine: " + row.chat.overall + " " +
      row.chat.label + (row.chat.date ? ", " + row.chat.date : ""), "muted"));
    return box;
  };

  const suggestion = (box, advice) => {
    const top = advice.suggested;
    if (!top) { box.appendChild(el("p", advice.why || "No rated model fits.", "adv-warn")); return; }
    const card = el("div", null, "adv-pick");
    card.appendChild(el("b", top.model));
    card.appendChild(el("span", " - analyst " + top.label + " " + top.overall + "/100" +
      (top.chat ? ", chat " + top.chat.label + " " + top.chat.overall + "/100" : ", chat not measured") + ", " + top.memory_gb + " GB" +
      (top.median_seconds !== null ? ", about " + top.median_seconds + " s per answer" : "")));
    if (advice.why) card.appendChild(el("p", advice.why, "muted"));
    if (advice.busy_warning) card.appendChild(el("p", advice.busy_warning, "adv-warn"));
    const busy = view.job.running;
    const buttons = el("div", null, "buttons");
    if (top.installed === false) { const b = button("Download", () => ask(top)); b.disabled = busy; buttons.appendChild(b); }
    // Not installed: every case would fail, holding the job slot for minutes. Unknown (null): let it try.
    const test = button("Test on my hardware", () => send("/test", {model: top.model}));
    test.disabled = busy || top.installed === false;
    if (top.installed === false) test.title = "Download it first";
    buttons.appendChild(test);
    if (!(view.model === top.model && (view.analyst || view.analyst_locked))) {
      buttons.appendChild(button("Use for analyst", () => send("/use", {model: top.model, analyst: true}, used), "primary"));
    }
    card.appendChild(buttons);
    box.appendChild(card);
  };

  function draw() {
    root.replaceChildren(el("h3", "Which model should I run?"));
    hardware(root);
    const advice = view.advice;
    if (advice) {
      if (!view.installed_known && !view.pending) root.appendChild(el("p",
        "Ollama didn't answer, so Download is unavailable; showing ratings only.", "muted"));
      suggestion(root, advice);
      job(root);
      const fits = advice.rows.filter((r) => r.fit), rest = advice.rows.filter((r) => !r.fit);
      for (const row of fits) root.appendChild(rowBox(row));
      if (rest.length) {
        const more = el("details");
        more.appendChild(el("summary", "Show all (" + rest.length + " more that don't fit this machine)"));
        for (const row of rest) more.appendChild(rowBox(row));
        root.appendChild(more);
      }
      for (const {name, own, own_chat} of advice.unrated) {
        const line = el("div", null, "adv-line");
        line.appendChild(el("span", name + ": " + (own ? "measured on your machine: " + own.overall + " " + own.label +
          (own.date ? ", " + own.date : "") + (own_chat ? ", chat " + own_chat.overall + " " + own_chat.label : "") :
          own_chat ? "chat measured on your machine: " + own_chat.overall + " " + own_chat.label +
          (own_chat.date ? ", " + own_chat.date : "") : "Not rated yet - test it")));
        const test = button(own ? "Test again" : "Test", () => send("/test", {model: name})); test.disabled = view.job.running;
        line.appendChild(test);
        root.appendChild(line);
      }
    } else job(root);
    if (message) root.appendChild(el("p", message, failed ? "adv-bad" : "muted"));
  }
  draw();
  if (view.pending) refresh(); else watch();
})();
"""
