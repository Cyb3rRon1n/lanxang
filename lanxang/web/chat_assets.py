"""
Shared chat CSS/JS/markup, used by both the full /chat page (chat_page.py)
and the slide-out drawer render_page() puts on every other page. No
imports from lanxang.web.render - render.py imports this module, so a
reverse import would be circular.
"""


# Questions an empty chat offers, each with the tool that must be on offer for it to make sense (None = always).
STARTERS = (
    ("What needs my attention today?", "get_alerts"),
    ("Anything new on the network?", "get_devices"),
    ("Are any containers unhealthy?", "get_containers"),
    ("Which machines have updates waiting?", "get_update_status"),
    ("What can the internet see?", "get_internet_view"),
    ("How are my VMs doing?", "get_proxmox_status"),
)


def starters_for(tools, limit=6):
    """The starter questions whose tool is offered for this config, so none asks about something that is off."""

    return [question for question, tool in STARTERS if tool is None or tool in tools][:limit]


CHAT_STYLE = """
<style>
  #log { display: flex; flex-direction: column; gap: 0.75rem; margin-bottom: 1rem; }
  .bubble { padding: 0.6rem 0.9rem; border-radius: 8px; max-width: 80ch; }
  .bubble .msg { white-space: pre-wrap; }
  .bubble .who { font-size: 0.75rem; font-weight: 700; letter-spacing: 0.02em; margin-bottom: 0.15rem; }
  .bubble .via { font-size: 0.75rem; color: var(--muted); margin-top: 0.3rem; }
  .bubble .steps { font-size: 0.85em; color: var(--muted); margin-top: 0.3rem; }
  .bubble .steps summary { cursor: pointer; }
  .bubble .steps ul { margin: 0.25rem 0 0; padding-left: 1.1rem; }
  .bubble .steps .failed { color: var(--red); }
  .thinking .dots::after { content: "..."; animation: thinking-dots 1.2s steps(1, end) infinite; }
  .thinking .note { font-size: 0.8125rem; color: var(--muted); margin-top: 0.25rem; }
  @keyframes thinking-dots { 0% { content: ""; } 25% { content: "."; } 50% { content: ".."; } 75% { content: "..."; } }
  @media (prefers-reduced-motion: reduce) { .thinking .dots::after { animation: none; } }
  .you { align-self: flex-end; background: color-mix(in srgb, var(--accent) 20%, transparent); border: 1px solid var(--accent); }
  .lanxang { align-self: flex-start; background: var(--surface); border: 1px solid var(--line2); }
  .step { margin: 0.4rem 0; padding: 0.4rem 0.6rem; border: 1px solid var(--line2); border-radius: 6px; }
  .step code { margin-right: 0.5rem; }
  .ok { color: var(--green); } .bad { color: var(--red); }
  #ask { width: 100%; box-sizing: border-box; min-height: 4rem; }
  .starters { margin: 0; }
  .starters button { color: var(--muted); }
</style>
"""

DRAWER_HTML = (
    # Closed until someone opens it (then remembered), applied before first paint so the page never jumps.
    '<script>try { if (localStorage.getItem("lanxangChatCollapsed") !== "0") document.body.classList.add("chat-collapsed"); }'
    ' catch (error) { document.body.classList.add("chat-collapsed"); }</script>'
    '<aside id="chat-drawer" aria-label="Chat with Lanxang">'
    '<div class="drawer-head"><h2>Chat with Lanxang</h2>'
    '<button id="chat-close" aria-label="Collapse chat" aria-controls="chat-drawer">&rsaquo;</button></div>'
    '<div id="log"></div>'
    '<label for="ask" class="sr-only">Message Lanxang</label>'
    '<textarea id="ask" placeholder="Ask, troubleshoot, diagnose..."></textarea>'
    '<p><button class="primary" id="send">Send</button> <button id="new-chat">New conversation</button> '
    '<span class="muted" id="chat-status"></span></p></aside>'
    '<button id="chat-fab" class="primary" aria-controls="chat-drawer">Chat</button>'
)

DRAWER_STYLE = """
<style>
.shell.docked { display:grid; grid-template-columns:minmax(0,1fr) clamp(280px, 30vw, 380px); }   /* narrower beside a small window */
@media (min-width: 901px) {
  /* Desktop: the page scrolls inside <main>, so the chat column always fills the window beside it. */
  body:has(.shell.docked) { height:100vh; display:flex; flex-direction:column; overflow:hidden; }
  body:has(.shell.docked) .app { flex:1; min-height:0; }
  body:has(.shell.docked) .side { overflow-y:auto; }
  .shell.docked { flex:1; min-height:0; }
  .shell.docked > main { overflow-y:auto; min-height:0; }
  .shell.docked #chat-drawer { position:static; height:auto; min-height:0; }
}
body.chat-collapsed .shell.docked { grid-template-columns:minmax(0,1fr) 44px; }
#chat-drawer { position:sticky; top:0; height:100vh; box-sizing:border-box; background:var(--surface);
  border-left:1px solid var(--line); padding:16px; display:flex; flex-direction:column; gap:12px; min-width:0; }
#chat-drawer .drawer-head { display:flex; justify-content:space-between; align-items:center; gap:8px; }
#chat-drawer .drawer-head h2 { margin:0; font-size:.9375rem; border:0; }
#chat-drawer #log { flex:1; overflow-y:auto; }
#chat-drawer .bubble { max-width:100%; }
body.chat-collapsed #chat-drawer { padding:12px 4px; }
body.chat-collapsed #chat-drawer > :not(.drawer-head), body.chat-collapsed #chat-drawer h2 { display:none; }
#chat-close { width:32px; min-height:32px; padding:0; font-size:1.125rem; line-height:1; }
#chat-fab { display:none; box-shadow:0 2px 8px color-mix(in srgb, var(--text) 25%, transparent); }
.sr-only { position:absolute; left:-9999px; }
@media (max-width: 900px) {
  .shell.docked, body.chat-collapsed .shell.docked { display:block; }
  #chat-drawer { position:fixed; inset:0; height:auto; z-index:10; border-left:0; }
  body.chat-collapsed #chat-drawer { display:none; }
  body.chat-collapsed #chat-fab { display:block; position:fixed; right:16px; bottom:16px; z-index:9; }
}
</style>
"""

CHAT_SCRIPT = """
<script>
const log = document.getElementById("log");
const ask = document.getElementById("ask");
const sendButton = document.getElementById("send");
const newChat = document.getElementById("new-chat");
const status = document.getElementById("chat-status");
const drawer = document.getElementById("chat-drawer");
const LOG_KEY = "lanxangChatLog";

function syncCollapseButton(open) {
  const close = document.getElementById("chat-close");
  close.textContent = open ? "\u203a" : "\u2039";
  close.setAttribute("aria-label", open ? "Collapse chat" : "Expand chat");
}

function setDrawerOpen(open) {
  if (!drawer) return;
  document.body.classList.toggle("chat-collapsed", !open);
  syncCollapseButton(open);
  try { localStorage.setItem("lanxangChatCollapsed", open ? "0" : "1"); } catch (error) {}
  window.dispatchEvent(new Event("resize"));   // Cytoscape maps refit to the new width
  if (open) ask.focus();
}

function saveLog(who, text, via, steps) {
  try { const items = JSON.parse(sessionStorage.getItem(LOG_KEY) || "[]"); items.push({who, text, via, steps});
        sessionStorage.setItem(LOG_KEY, JSON.stringify(items.slice(-50))); } catch (error) {}
}

function restoreLog() {
  try { JSON.parse(sessionStorage.getItem(LOG_KEY) || "[]").forEach((m) => bubble(m.text, m.who, true, m.via, m.steps)); } catch (error) {}
}

function hasSavedMessages() {
  try { return JSON.parse(sessionStorage.getItem(LOG_KEY) || "[]").length > 0; } catch (error) { return false; }
}

// Starter questions: an empty conversation shows a few one-click questions (the server lists only the ones
// whose lookups are available). The first message of any kind removes them. Built with textContent only.
let startersBox = null;

function hideStarters() {
  if (startersBox) { startersBox.remove(); startersBox = null; }
}

function showStarters() {
  hideStarters();
  let questions = [];
  try { questions = JSON.parse((log.dataset || {}).starters || "[]"); } catch (error) {}
  if (!Array.isArray(questions) || !questions.length) return;
  startersBox = document.createElement("div");
  startersBox.className = "chips starters";
  startersBox.setAttribute("aria-label", "Suggested questions");
  questions.forEach((question) => {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = String(question);
    button.addEventListener("click", () => (sendButton.disabled ? undefined : sendText(String(question))));
    startersBox.appendChild(button);
  });
  log.appendChild(startersBox);
}

// Exposed as window.lanxangAsk in a real browser (globalThis === window there); globalThis is used
// directly so this script also loads cleanly under a bare Node engine with no window global (see
// tests/test_web_chat_page.py's real-JS-engine test).
globalThis.lanxangAsk = (text) => { setDrawerOpen(true); ask.value = text; ask.focus(); };

let memorySession = null;

function getSession() {
  // Private-browsing/quota-denied sessionStorage must not crash the page - fall back to a plain variable.
  try { return sessionStorage.getItem("lanxangChat"); } catch (error) { return memorySession; }
}

function setSession(value) {
  try { sessionStorage.setItem("lanxangChat", value); } catch (error) { memorySession = value; }
}

function clearSession() {
  try { sessionStorage.removeItem("lanxangChat"); } catch (error) { memorySession = null; }
}

// Which model answers, from data attributes the server puts on #log (never from the model's own text).
function modelInfo() {
  const info = log.dataset || {};
  return {provider: info.provider || "", model: info.model || ""};
}

function viaText() {
  const {provider, model} = modelInfo();
  if (!model) return "";
  return "via " + model + " \u00b7 " + (provider === "anthropic" ? "cloud (Anthropic)" : "on your network");
}

// "How I got this": what the model looked up for a reply. Tool names and arguments come from the model,
// so everything here is set with textContent only.
function stepsBox(steps) {
  if (!Array.isArray(steps) || !steps.length) return null;
  const box = document.createElement("details");
  box.className = "steps";
  const title = document.createElement("summary");
  title.textContent = "How I got this \u00b7 " + steps.length + (steps.length === 1 ? " lookup" : " lookups");
  const list = document.createElement("ul");
  steps.forEach((step) => {
    const item = document.createElement("li");
    const args = Object.entries(step.arguments || {}).map(([key, value]) => key + ": " + (typeof value === "string" ? value : JSON.stringify(value)));
    const name = String(step.tool || "").replace(/_/g, " ");
    const outcome = step.ok ? "\u2192 " + (step.summary || "done") : "\u2192 failed: " + String(step.summary || "").replace(/^error: /, "");
    item.textContent = name + (args.length ? " (" + args.join(", ") + ") " : " ") + outcome;
    if (!step.ok) item.className = "failed";
    list.appendChild(item);
  });
  box.append(title, list);
  return box;
}

function bubble(text, who, restoring, via, steps) {
  hideStarters();
  const div = document.createElement("div");
  div.className = "bubble " + who;
  const name = document.createElement("div");
  name.className = "who";
  name.textContent = who === "you" ? "You" : "Lanxang";
  const msg = document.createElement("div");
  msg.className = "msg";
  msg.textContent = text;
  div.append(name, msg);
  div.stepsBox = stepsBox(steps);
  if (div.stepsBox) div.appendChild(div.stepsBox);
  if (via) {
    const line = document.createElement("div");
    line.className = "via";
    line.textContent = via;
    div.appendChild(line);
    div.viaLine = line;
  }
  log.appendChild(div);
  div.scrollIntoView({block: "end"});
  if (!restoring) saveLog(who, text, via, steps);
  return div;
}

// The waiting state: a Lanxang bubble in the conversation with a seconds counter. Never saved to the log.
function thinkingBubble() {
  const div = document.createElement("div");
  div.className = "bubble lanxang thinking";
  div.setAttribute("role", "status");
  div.setAttribute("aria-live", "polite");
  const name = document.createElement("div");
  name.className = "who";
  name.textContent = "Lanxang";
  const msg = document.createElement("div");
  msg.className = "msg";
  const label = document.createElement("span");
  label.textContent = "Lanxang is thinking";
  const dots = document.createElement("span");
  dots.className = "dots";
  dots.setAttribute("aria-hidden", "true");
  const counter = document.createElement("span");
  counter.setAttribute("aria-hidden", "true");
  counter.textContent = " \u00b7 0 s";
  msg.append(label, dots, counter);
  div.append(name, msg);
  log.appendChild(div);
  div.scrollIntoView({block: "end"});
  const started = Date.now();
  let note = null;
  const timer = setInterval(() => {
    const seconds = Math.floor((Date.now() - started) / 1000);
    counter.textContent = " \u00b7 " + seconds + " s";
    if (seconds >= 20 && !note && modelInfo().provider === "ollama") {
      note = document.createElement("div");
      note.className = "note";
      note.textContent = "Local models can take up to a minute.";
      div.appendChild(note);
    }
  }, 1000);
  return () => { clearInterval(timer); div.remove(); };
}

function failureText(response, data) {
  if (data && data.error) return data.error;
  const expired = response.status === 401 || response.status === 403 || response.redirected;
  return "Failed: " + response.status + (expired ? " (session expired? reload the page)" : "");
}

async function post(url, body) {
  const response = await fetch(url, {method: "POST", credentials: "same-origin",
    headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
  const data = await response.json().catch(() => null);
  return {response, data};
}

function renderSteps(container, steps) {
  // Each step unlocks only after the previous one succeeded - a failed or skipped step stops the plan.
  const buttons = [];
  steps.forEach((step, index) => {
    const row = document.createElement("div");
    row.className = "step";
    const code = document.createElement("code");
    code.textContent = step.action.command || (step.action.type + " " + step.action.target);
    const why = document.createElement("span");
    why.className = "muted";
    why.textContent = step.rationale || "";
    const button = document.createElement("button");
    button.textContent = "Approve";
    button.className = "primary";
    button.disabled = index > 0;
    const result = document.createElement("div");
    button.addEventListener("click", async () => {
      button.disabled = true;
      result.textContent = "Running...";
      try {
        const {response, data} = await post("/api/actions/execute", {action: step.action});
        if (!response.ok || !data) { result.className = "bad"; result.textContent = failureText(response, data); return; }
        result.className = data.ok ? "ok" : "bad";
        result.textContent = data.ok ? "Done." : ("Failed: " + (data.result && data.result.error || "unknown error"));
        if (data.ok && buttons[index + 1]) buttons[index + 1].disabled = false;
      } catch (error) { result.className = "bad"; result.textContent = "Request failed: " + error; }
    });
    buttons.push(button);
    row.append(code, button, why, result);
    container.appendChild(row);
  });
}

async function sendText(message, useTools = true) {
  bubble(message, "you");
  sendButton.disabled = true;
  newChat.disabled = true;  // a reset mid-flight must not let this reply's setSession() overwrite the new session
  const stopThinking = thinkingBubble();
  try {
    const {response, data} = await post("/api/chat", {message, session: getSession(), tools: useTools});
    if (!response.ok || !data) { stopThinking(); bubble(failureText(response, data), "lanxang"); return; }
    setSession(data.session);
    stopThinking();   // the reply replaces the thinking bubble
    const reply = bubble(data.text, "lanxang", false, viaText(), data.steps);
    if (data.plan) {
      const title = document.createElement("div");
      title.textContent = "Suggested plan: " + data.plan.summary;
      reply.appendChild(title);
      renderSteps(reply, data.plan.steps);
    } else if (data.action) {
      renderSteps(reply, [{action: data.action, rationale: ""}]);
    }
    if (reply.stepsBox) reply.appendChild(reply.stepsBox);   // lookups, then the model line, both after any plan
    if (reply.viaLine) reply.appendChild(reply.viaLine);   // the model line goes last, after any plan
  } catch (error) { stopThinking(); bubble("Request failed: " + error, "lanxang"); }
  finally { stopThinking(); sendButton.disabled = false; newChat.disabled = false; }
}

async function send() {
  if (sendButton.disabled) return;  // in-flight guard - also blocks Enter firing a second send mid-request
  const message = ask.value.trim();
  if (!message) return;
  ask.value = "";
  await sendText(message);
}

// Send several messages one after another, each awaiting its own reply. A question covering a
// long list is answered in small batches the local model can actually finish, instead of one
// turn it runs out of room on. Used by the posture page's "Investigate all".
globalThis.lanxangAskAll = async (texts) => {
  setDrawerOpen(true);
  for (const text of texts) { if (text) await sendText(text, false); }
};

sendButton.addEventListener("click", send);
ask.addEventListener("keydown", (event) => { if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); send(); } });
newChat.addEventListener("click", () => {
  clearSession();
  log.textContent = "";
  try { sessionStorage.removeItem(LOG_KEY); } catch (error) {}
  showStarters();
});

restoreLog();
if (!hasSavedMessages()) showStarters();
if (drawer) {
  const collapsed = () => document.body.classList.contains("chat-collapsed");
  ["chat-toggle", "chat-close", "chat-fab"].forEach((id) => {
    const button = document.getElementById(id);
    if (button) button.addEventListener("click", () => setDrawerOpen(collapsed()));
  });
  syncCollapseButton(!collapsed());   // the pre-paint script may have collapsed it
}
</script>
"""
