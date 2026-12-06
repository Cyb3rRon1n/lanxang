import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from lanxang.web import render
from lanxang.web.chat_page import CHAT_SCRIPT, render_chat_page


BATCH_ASSERTIONS = """
"use strict";

function check(condition, message) {
  if (!condition) { console.error("FAIL: " + message); process.exit(1); }
}

let chatInFlight = 0;
let maxInFlight = 0;
const chatMessages = [];
const chatTools = [];
global.fetch = async (url, options) => {
  if (url !== "/api/chat") throw new Error("unexpected fetch url " + url);
  const body = JSON.parse(options.body);
  chatInFlight += 1;
  maxInFlight = Math.max(maxInFlight, chatInFlight);
  chatMessages.push(body.message);
  chatTools.push(body.tools);
  await new Promise((resolve) => setTimeout(resolve, 5));
  chatInFlight -= 1;
  return {ok: true, status: 200, redirected: false, json: async () => ({session: "s", text: "ok"})};
};

(async () => {
  await globalThis.lanxangAskAll(["one", "two", "three"]);
  check(chatMessages.length === 3, "expected 3 chat calls, got " + chatMessages.length);
  check(chatMessages.join(",") === "one,two,three", "expected batches in order, got " + chatMessages.join(","));
  check(maxInFlight === 1, "batches must be sequential - max in flight was " + maxInFlight);
  check(chatTools.every((value) => value === false), "batches must be tool-less, got " + chatTools.join(","));
  console.log("OK");
  process.exit(0);
})().catch((error) => { console.error("FAIL: " + (error.stack || error)); process.exit(1); });
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_chat_batch_send_is_sequential_under_a_real_js_engine():

    script = CHAT_SCRIPT.split("<script>")[1].split("</script>")[0]

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "chat_batch_test.js"
        path.write_text(NODE_SETUP + "\n\n" + script + "\n\n" + BATCH_ASSERTIONS)

        result = subprocess.run([shutil.which("node"), str(path)], capture_output=True, text=True, timeout=10)

        assert result.returncode == 0, result.stderr[:500]
        assert "OK" in result.stdout


def test_chat_page_prefills_from_q_and_has_no_drawer():

    html = render_chat_page("hello <b>")

    assert "hello &lt;b&gt;" in html and 'id="chat-drawer"' not in html
    assert html.count('id="ask"') == 1


def test_chat_page_structure_and_prefill_escaping():

    page = render_chat_page('Tell me about <b>"tv"</b>')

    assert '<div id="log"' in page and '<textarea id="ask"' in page and 'id="send"' in page
    assert "&lt;b&gt;&quot;tv&quot;&lt;/b&gt;" in page and "<b>" not in page.split("<h1>")[1].split("<script>")[0]
    assert "/api/chat" in page and "/api/actions/execute" in page
    assert "innerHTML" not in CHAT_SCRIPT
    assert "<code>lanxang chat</code>" in page and "<code>lanxang-chat</code>" not in page
    assert "whatever integrations are configured, plus your notes" in page
    assert "Local models can take up to a minute" in CHAT_SCRIPT
    assert "10-30 seconds" not in CHAT_SCRIPT


def test_chat_script_enables_next_step_only_after_success():

    # The step-gating contract lives in the script: a step button starts disabled unless it is
    # the first, and the next one only flips to enabled once its predecessor reports ok: true.
    # These are the literal fragments that implement that contract, not just loosely-related words.
    assert "disabled" in CHAT_SCRIPT and "sessionStorage" in CHAT_SCRIPT
    assert "button.disabled = index > 0" in CHAT_SCRIPT
    assert "if (data.ok && buttons[index + 1])" in CHAT_SCRIPT


# --- Node-driven test: a minimal stubbed DOM + fetch, running CHAT_SCRIPT for real under node,
# since the two assertions above only prove the gating *fragments* exist in the source text, not
# that the gating actually behaves correctly when real clicks and real (mocked) responses happen.

NODE_SETUP = """
"use strict";

class FakeElement {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.listeners = {};
    this.className = "";
    this.textContent = "";
    this.value = "";
    this.disabled = false;
    this.hidden = false;
  }
  appendChild(child) { if (child.parent) child.remove(); child.parent = this; this.children.push(child); return child; }
  setAttribute(name, value) { this.attrs = this.attrs || {}; this.attrs[name] = value; }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter((kid) => kid !== this); }
  append(...kids) { kids.forEach((kid) => this.children.push(kid)); }
  addEventListener(type, handler) { (this.listeners[type] = this.listeners[type] || []).push(handler); }
  dispatch(type, event) {
    // Mirrors real DOM behavior: a disabled element does not receive click events at all -
    // this is what makes "a second click on a disabled/running button sends no request" true.
    if (this.disabled) return Promise.resolve();
    const handlers = this.listeners[type] || [];
    return Promise.all(handlers.map((handler) => handler(event || {})));
  }
  scrollIntoView() {}
}

const elements = {};
["log", "ask", "send", "chat-status", "new-chat"].forEach((id) => { elements[id] = new FakeElement(id); });

global.document = {
  getElementById: (id) => elements[id] || null,
  createElement: (tag) => new FakeElement(tag),
};

let executeCalls = 0;
global.calls = [];
global.fetch = async (url, options) => {
  global.calls.push({url, body: JSON.parse(options.body)});
  if (url === "/api/chat") {
    return {
      ok: true, status: 200, redirected: false,
      json: async () => ({
        session: "s1",
        text: "Here is a plan.",
        plan: {
          summary: "fix it",
          steps: [
            {action: {type: "restart_container", target: "a", command: "lanxang restart a"}, rationale: "r1"},
            {action: {type: "restart_container", target: "b", command: "lanxang restart b"}, rationale: "r2"},
            {action: {type: "restart_container", target: "c", command: "lanxang restart c"}, rationale: "r3"},
          ],
        },
      }),
    };
  }
  if (url === "/api/actions/execute") {
    executeCalls += 1;
    const payload = executeCalls === 1 ? {ok: true, result: {}}
      : executeCalls === 2 ? {ok: false, result: {error: "boom"}}
      : {ok: true, result: {}};
    return {ok: true, status: 200, redirected: false, json: async () => payload};
  }
  throw new Error("unexpected fetch url " + url);
};
"""

# CHAT_SCRIPT is spliced in between NODE_SETUP and NODE_ASSERTIONS: it defines send()/renderSteps()
# at load time (reading the stubbed document from NODE_SETUP), and the assertions below call send()
# directly, so they must run after CHAT_SCRIPT's top-level code has executed.
NODE_ASSERTIONS = """
function check(condition, message) {
  if (!condition) { console.error("FAIL: " + message); process.exit(1); }
}

(async () => {
  elements["ask"].value = "what's wrong with a?";
  await send();

  const log = elements["log"];
  check(log.children.length === 2, "expected a you-bubble and a lanxang-bubble, got " + log.children.length);
  const reply = log.children[1];
  const rows = reply.children.filter((child) => child.className === "step");
  check(rows.length === 3, "expected 3 step rows, got " + rows.length);
  const buttons = rows.map((row) => row.children[1]);
  const results = rows.map((row) => row.children[3]);

  check(buttons[0].disabled === false, "step 1 should start enabled");
  check(buttons[1].disabled === true, "step 2 should start disabled");
  check(buttons[2].disabled === true, "step 3 should start disabled");

  // Rapid double-click on step 1 while its own request is still in flight: the second
  // dispatch must be a no-op (disabled flips synchronously before the first await), so
  // only one /api/actions/execute call should ever go out for this click.
  const callsBeforeStep1 = global.calls.length;
  const firstClick = buttons[0].dispatch("click");
  const secondClick = buttons[0].dispatch("click");
  await Promise.all([firstClick, secondClick]);
  check(global.calls.length === callsBeforeStep1 + 1,
    "a disabled/running button must not send a second request, got " + (global.calls.length - callsBeforeStep1) + " calls");
  check(results[0].textContent === "Done.", "step 1 result should say Done., got " + results[0].textContent);
  check(buttons[1].disabled === false, "step 2 should unlock after step 1 succeeds");

  await buttons[1].dispatch("click");
  check(results[1].textContent === "Failed: boom", "step 2 result should surface the failure, got " + results[1].textContent);
  check(buttons[2].disabled === true, "step 3 should stay locked after step 2 fails");

  // Step 3 is still disabled - clicking it must not send a request either.
  const callsBeforeStep3 = global.calls.length;
  await buttons[2].dispatch("click");
  check(global.calls.length === callsBeforeStep3, "a disabled step must not send a request");

  console.log("OK");
  process.exit(0);
})().catch((error) => { console.error("FAIL: " + (error.stack || error)); process.exit(1); });
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_chat_script_step_gating_under_a_real_js_engine():

    script = CHAT_SCRIPT.split("<script>")[1].split("</script>")[0]

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "chat_gating_test.js"
        path.write_text(NODE_SETUP + "\n\n" + script + "\n\n" + NODE_ASSERTIONS)

        result = subprocess.run([shutil.which("node"), str(path)], capture_output=True, text=True, timeout=10)

        assert result.returncode == 0, f"stdout:\\n{result.stdout}\\nstderr:\\n{result.stderr}"
        assert "OK" in result.stdout


# --- who is speaking, which model answered, and the thinking bubble

LABEL_ASSERTIONS = """
function check(condition, message) {
  if (!condition) { console.error("FAIL: " + message); process.exit(1); }
}
const texts = (el) => el.children.map((kid) => kid.className + "=" + kid.textContent);

(async () => {
  elements["log"].dataset = {provider: "ollama", model: "qwen3:8b"};
  let release;
  global.fetch = async () => { await new Promise((resolve) => { release = resolve; });
    return {ok: true, status: 200, redirected: false, json: async () => ({session: "s", text: "hi <b>there</b>"})}; };
  elements["ask"].value = "hello";
  const pending = send();
  await new Promise((resolve) => setTimeout(resolve, 5));
  const log = elements["log"];
  check(log.children.length === 2, "you + thinking bubble while waiting, got " + log.children.length);
  check(log.children[0].children[0].textContent === "You", "user bubble labelled You");
  const thinking = log.children[1];
  check(thinking.className === "bubble lanxang thinking", "thinking class, got " + thinking.className);
  check(thinking.attrs["role"] === "status", "thinking bubble has role=status");
  check(thinking.attrs["aria-live"] === "polite", "thinking bubble is a polite live region");
  check(thinking.children[0].textContent === "Lanxang", "thinking bubble labelled Lanxang");
  check(thinking.children[1].children[0].textContent === "Lanxang is thinking", "thinking text");
  check(thinking.children[1].children[1].attrs["aria-hidden"] === "true", "dots hidden from screen readers");
  check(thinking.children[1].children[2].attrs["aria-hidden"] === "true", "counter hidden from screen readers");
  release();
  await pending;
  check(log.children.length === 2, "thinking bubble gone after the reply, got " + log.children.length);
  const reply = log.children[1];
  check(reply.className === "bubble lanxang", "reply class " + reply.className);
  check(reply.children[0].textContent === "Lanxang", "reply labelled Lanxang");
  check(reply.children[1].textContent === "hi <b>there</b>", "reply text kept verbatim as text");
  check(reply.children[2].className === "via" && reply.children[2].textContent === "via qwen3:8b \\u00b7 on your network",
    "via line, got " + reply.children[2].textContent);
  const saved = JSON.parse(sessionStorage.getItem("lanxangChatLog"));
  check(saved.length === 2 && saved[1].via === "via qwen3:8b \\u00b7 on your network", "via saved for restore");
  check(!JSON.stringify(saved).includes("thinking"), "thinking bubble never saved");

  // a plan reply keeps the via line last, after the plan title and steps
  global.fetch = async () => ({ok: true, status: 200, redirected: false, json: async () => ({session: "s", text: "plan",
    plan: {summary: "fix", steps: [{action: {type: "t", target: "a", command: "c"}, rationale: "r"}]}})});
  elements["ask"].value = "plan please";
  await send();
  const planned = log.children[log.children.length - 1];
  check(planned.children[planned.children.length - 1].className === "via", "via line is last in a plan reply");
  check(planned.children.filter((kid) => kid.className === "via").length === 1, "exactly one via line");
  log.children.length = 2;

  // cloud provider wording, and an error reply gets no model line
  elements["log"].dataset = {provider: "anthropic", model: "claude-x"};
  global.fetch = async () => ({ok: true, status: 200, redirected: false, json: async () => ({session: "s", text: "ok"})});
  elements["ask"].value = "again";
  await send();
  check(log.children[3].children[2].textContent === "via claude-x \\u00b7 cloud (Anthropic)", "anthropic via line");
  global.fetch = async () => { throw new Error("down"); };
  elements["ask"].value = "x";
  await send();
  const failed = log.children[log.children.length - 1];
  check(failed.children.length === 2 && failed.children[1].textContent.startsWith("Request failed"), "error bubble has no via line");
  check(!log.children.some((kid) => kid.className.includes("thinking")), "no thinking bubble left after an error");
  console.log("OK");
  process.exit(0);
})().catch((error) => { console.error("FAIL: " + (error.stack || error)); process.exit(1); });
"""

SESSION_STUB = """
const store = {};
global.sessionStorage = {getItem: (k) => (k in store ? store[k] : null), setItem: (k, v) => { store[k] = String(v); },
                         removeItem: (k) => { delete store[k]; }};
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_chat_labels_via_line_and_thinking_bubble_under_a_real_js_engine():

    script = CHAT_SCRIPT.split("<script>")[1].split("</script>")[0]

    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "chat_labels_test.js"
        path.write_text(NODE_SETUP + SESSION_STUB + "\n\n" + script + "\n\n" + LABEL_ASSERTIONS)

        result = subprocess.run([shutil.which("node"), str(path)], capture_output=True, text=True, timeout=10)

        assert result.returncode == 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}"
        assert "OK" in result.stdout


def test_chat_page_and_drawer_carry_the_model_escaped(monkeypatch):

    monkeypatch.setattr(render, "AI_PROVIDER", "ollama")
    monkeypatch.setattr(render, "AI_MODEL", 'a"b<c')

    for html in (render_chat_page(), render.render_page("Home", "")):
        assert 'id="log" data-provider="ollama" data-model="a&quot;b&lt;c"' in html
        assert 'a"b<c' not in html


def test_chat_off_has_no_model_info(monkeypatch):

    monkeypatch.setattr(render, "AI_ON", False)
    monkeypatch.setattr(render, "AI_MODEL", "secret-model")

    assert "data-model" not in render_chat_page() and "data-model" not in render.render_page("Home", "")


def test_chat_script_has_thinking_bubble_and_no_status_text():

    assert "bubble lanxang thinking" in CHAT_SCRIPT and 'aria-live", "polite"' in CHAT_SCRIPT
    assert "prefers-reduced-motion" in render_chat_page()
    assert "is thinking... (a local" not in CHAT_SCRIPT
    assert "innerHTML" not in CHAT_SCRIPT


def test_chat_script_renders_how_i_got_this_with_text_nodes_only():

    from lanxang.web.chat_assets import CHAT_SCRIPT as script

    start = script.index("function stepsBox")
    body = script[start:script.index("function bubble", start)]

    assert 'document.createElement("details")' in body
    assert "How I got this" in body
    assert "lookup" in body
    assert "textContent" in body
    assert "innerHTML" not in script       # tool arguments come from the model
    assert "data.steps" in script
