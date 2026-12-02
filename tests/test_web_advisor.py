import json
import shutil
import subprocess
from datetime import datetime

import pytest

from lanxang.config import local
from lanxang.config.loader import load_config
from lanxang.intelligence import advisor
from lanxang.web import advisor_page, api


NOW = datetime(2026, 12, 1, 12, 0, 0)


@pytest.fixture(autouse=True)
def quiet(temp_db, isolated_cwd, monkeypatch):
    """No real host, no real Ollama: the machine is unknown until a test chooses one."""

    monkeypatch.setattr(advisor, "local_ips", lambda: set())
    monkeypatch.setattr(advisor_page, "installed_models", lambda host: ["qwen3:14b", "llama3.1:8b"])
    monkeypatch.setattr(advisor_page, "utcnow", lambda: NOW)


class FakeJobs:

    def __init__(self, ok=True, message="started"):
        self.ok, self.message, self.started = ok, message, []

    def state(self):
        return {"kind": None, "model": None, "running": False, "percent": None, "detail": "", "error": None,
                "finished_at": None}

    def start_pull(self, settings, model):
        self.started.append(("pull", model))
        return self.ok, self.message

    start_test = start_pull


def post(path, body):

    return api.handle("POST", path, body)


def test_get_advisor_without_detection_shows_reason_and_choices():
    local.save_settings({"intelligence": {"ollama_host": "http://192.0.2.50:11434"}})
    status, view = api.handle("GET", "/api/advisor")

    assert status == 200
    assert view["hardware"] is None and view["advice"] is None
    assert "add it under Updates" in view["reason"]
    assert {"key": "12", "label": "12 GB GPU"} in view["choices"]


def test_choose_then_advice_for_12gb():
    status, view = post("/api/advisor/choose", {"key": "12"})

    assert status == 200
    assert view["hardware"]["source"] == "you" and view["hardware"]["line"] == "12 GB GPU, chosen by you"
    assert view["advice"]["suggested"]["model"] == "qwen3:14b"
    assert view["advice"]["suggested"]["installed"] is True
    assert api.handle("GET", "/api/advisor")[1]["advice"]["suggested"]["model"] == "qwen3:14b"


def test_choose_unknown_key_is_400():

    assert post("/api/advisor/choose", {"key": "99"}) == (400, {"error": "unknown choice"})


def test_rows_carry_scores_and_where_they_were_measured():
    post("/api/advisor/choose", {"key": "12"})
    rows = api.handle("GET", "/api/advisor")[1]["advice"]["rows"]

    assert set(rows[0]["scores"]) == {"correct", "facts", "mentions", "calm", "reliable"}
    assert rows[0]["measured_on"] and rows[0]["date"] and "chat" in rows[0] and "chat_scores" in rows[0]


def test_detect_reports_the_reason(monkeypatch):
    monkeypatch.setattr(advisor, "detect", lambda settings, now: (None, "couldn't read gpu-box: timed out"))
    status, view = post("/api/advisor/detect", {})

    assert status == 200 and view["reason"] == "couldn't read gpu-box: timed out"


@pytest.mark.parametrize("action", ["pull", "test"])
def test_pull_and_test_reject_bad_names(monkeypatch, action):
    monkeypatch.setattr(advisor_page.jobs, "JOBS", FakeJobs())

    for bad in ("", "a b", "x;rm", None, 5, "m" * 101):
        assert post(f"/api/advisor/{action}", {"model": bad})[0] == 400


def test_pull_starts_and_busy_is_409(monkeypatch):
    fake = FakeJobs()
    monkeypatch.setattr(advisor_page.jobs, "JOBS", fake)

    assert post("/api/advisor/pull", {"model": "llama3.1:8b"})[0] == 200
    assert fake.started == [("pull", "llama3.1:8b")]

    monkeypatch.setattr(advisor_page.jobs, "JOBS", FakeJobs(False, "busy: downloading x (4%)"))

    assert post("/api/advisor/test", {"model": "llama3.1:8b"}) == (409, {"error": "busy: downloading x (4%)"})


def test_use_saves_model_and_optionally_the_analyst():
    assert post("/api/advisor/use", {"model": "llama3.1:8b"})[0] == 200
    assert load_config().intelligence.model == "llama3.1:8b" and load_config().intelligence.analyst is False

    assert post("/api/advisor/use", {"model": "qwen3:14b", "analyst": True})[0] == 200
    assert load_config().intelligence.model == "qwen3:14b" and load_config().intelligence.analyst is True


def test_use_rejects_bad_name():

    assert post("/api/advisor/use", {"model": "a b"})[0] == 400


def test_use_locked_model_is_409(isolated_cwd):
    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  model: qwen3:8b\n")

    status, payload = post("/api/advisor/use", {"model": "llama3.1:8b"})

    assert status == 409 and "edit it there" in payload["error"]


def test_use_with_locked_analyst_saves_only_the_model(isolated_cwd):
    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  analyst: false\n")

    status, payload = post("/api/advisor/use", {"model": "llama3.1:8b", "analyst": True})

    assert status == 200 and "left as it is" in payload["message"]
    assert load_config().intelligence.model == "llama3.1:8b" and load_config().intelligence.analyst is False


def test_tags_unreachable_still_returns_advice(monkeypatch):
    monkeypatch.setattr(advisor_page, "installed_models", lambda host: None)
    view = post("/api/advisor/choose", {"key": "12"})[1]

    assert view["installed_known"] is False
    assert view["advice"]["suggested"]["model"] == "qwen3:14b"
    assert view["advice"]["suggested"]["installed"] is None


def test_job_poll_is_cheap(monkeypatch):
    monkeypatch.setattr(advisor_page, "build_view", lambda *a, **k: pytest.fail("looked up hardware"))

    status, payload = api.handle("GET", "/api/advisor?job=1")

    assert status == 200 and list(payload) == ["job"]


def test_unknown_advisor_action_is_404():

    assert post("/api/advisor/nope", {}) == (404, {"error": "not found"})


def test_chosen_lines_read_plainly():
    for key, line in (("12", "12 GB GPU, chosen by you"), ("cpu", "CPU only, chosen by you"),
                      ("unified", "64-128 GB unified memory, chosen by you")):
        assert post("/api/advisor/choose", {"key": key})[1]["hardware"]["line"] == line


def test_detected_line_names_gpus_and_source():
    hw = {"gpus": [{"name": "NVIDIA GeForce RTX 4070", "memory_mb": 12282, "used_mb": None}], "ram_mb": 32000,
          "unified": False, "source": "ssh", "machine": "gpu-box", "at": NOW.isoformat()}
    advisor_page.PostureStore().set_status(advisor.STATUS, True, hw, NOW)

    assert api.handle("GET", "/api/advisor")[1]["hardware"]["line"] == "RTX 4070 12 GB, detected over SSH"


def test_script_copy_and_poll_guards():

    for text in ('"Fits, slow"', "Ollama didn't answer, so Download is unavailable; showing ratings only.",
                 "Signed out - reload the page", "if (view.pending) refresh()"):
        assert text in advisor_page.SCRIPT


def test_use_answers_with_what_the_form_should_now_hold(isolated_cwd):
    status, payload = post("/api/advisor/use", {"model": "qwen3:14b", "analyst": True})
    assert status == 200 and payload["model"] == "qwen3:14b" and payload["analyst"] is True

    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  analyst: false\n")
    assert post("/api/advisor/use", {"model": "qwen3:8b", "analyst": True})[1]["analyst"] is False
    assert api.handle("GET", "/api/advisor")[1]["analyst_locked"] is True


def test_unified_chip_without_a_vram_figure_reads_plainly():
    hw = {"gpus": [{"name": "NVIDIA GB10", "memory_mb": None, "used_mb": None}], "ram_mb": 131072, "unified": True,
          "source": "ssh", "machine": "spark", "at": NOW.isoformat()}
    advisor_page.PostureStore().set_status(advisor.STATUS, True, hw, NOW)
    view = api.handle("GET", "/api/advisor")[1]

    assert view["hardware"]["line"] == "NVIDIA GB10, 128 GB unified memory, detected over SSH"
    assert view["advice"]["usable_gb"] == 96


def test_script_copy_for_the_review_fixes():

    for text in ("Not right? Choose what the AI machine has:", "choose.open = !!view.reason || !hw",
                 '"Download it first"', "test.disabled = busy || top.installed === false",
                 '"measured on your machine: "', "form[data-card=\"ai\"]", "input.value = data.model",
                 "box.checked = !!data.analyst"):
        assert text in advisor_page.SCRIPT


# --- the panel script under a real JS engine, on a tiny fake DOM

NODE_DOM = r"""
"use strict";
class Node {
  constructor(tag) { this.tag = tag; this.children = []; this.listeners = {}; this.className = ""; this.textContent = "";
    this.value = ""; this.disabled = false; this.checked = false; this.open = false; this.title = ""; this.dataset = {};
    this.attrs = {}; }
  appendChild(kid) { this.children.push(kid); return kid; }
  replaceChildren(...kids) { this.children = kids; }
  setAttribute(name, value) { this.attrs[name] = value; }
  addEventListener(type, fn) { (this.listeners[type] = this.listeners[type] || []).push(fn); }
  click() { return Promise.all((this.listeners.click || []).map((fn) => fn({}))); }
  all() { return [this, ...this.children.flatMap((kid) => kid.all())]; }
}
const root = new Node("div"), modelInput = new Node("input"), analystBox = new Node("input"), form = new Node("form");
modelInput.value = "old:1b";
form.querySelector = (sel) => sel === '[name="model"]' ? modelInput : sel === '[name="analyst"]' ? analystBox : null;
global.document = {hidden: false, addEventListener() {}, createElement: (tag) => new Node(tag),
  getElementById: (id) => id === "advisor" ? root : null,
  querySelector: (sel) => sel === 'form[data-card="ai"]' ? form : null};
const check = (ok, what) => { if (!ok) { console.error("FAIL: " + what); process.exit(1); } };
const find = (text) => root.all().find((n) => n.textContent === text);
const has = (part) => root.all().some((n) => (n.textContent || "").includes(part));
"""

NODE_CHECKS = r"""
const sent = [];
global.fetch = async (url, options) => { sent.push(url);
  return {ok: true, status: 200, json: async () => ({ok: true, message: "Using top:8b.", model: "top:8b", analyst: true})}; };
(async () => {
  const choose = root.all().find((n) => n.tag === "details" && n.className === "adv-choose");
  check(choose && !choose.open, "the Not right? choice is there, collapsed, after a good detection");
  const test = find("Test on my hardware");
  check(test.disabled && test.title === "Download it first", "Test waits for the download");
  check(has("mine:7b: measured on your machine: 71 Usable, 2026-12-01, chat 64 Usable"), "an unrated model shows its own results");
  check(has("chatonly:3b: chat measured on your machine: 66 Usable, 2026-12-01"), "a chat-only result shows");
  check(has("Chat 80 Recommended") && has("chat measured on your machine: 80 Recommended"), "rows show the chat rating");
  check(has("analyst Recommended 90/100, chat Recommended 80/100"), "the suggestion names both ratings");
  check(find("Looks things up") && find("70"), "the chat categories are listed");
  check(has("other:3b: Not rated yet - test it"), "an untested unrated model invites a test");
  await find("Use for analyst").click();
  check(sent[0] === "/api/advisor/use", "Use posts /use");
  check(modelInput.value === "top:8b" && analystBox.checked, "the AI card form now holds the new model");
  check(!find("Use for analyst"), "the Use button is gone for the model in use");
  console.log("OK");
})().catch((e) => { console.error("FAIL: " + (e.stack || e)); process.exit(1); });
"""


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_panel_script_under_node(tmp_path):
    row = {"model": "top:8b", "memory_gb": 6, "overall": 90, "label": "Recommended", "median_seconds": 3,
           "fit": "fits", "installed": False, "own": None, "scores": {}, "measured_on": "x", "date": "2026-11-01",
           "chat": {"overall": 80, "label": "Recommended", "own": True}, "chat_scores": {"tools": 70}}
    view = {"hardware": {"source": "ssh", "line": "RTX 4070 12 GB, detected over SSH", "at": NOW.isoformat(),
                         "at_text": "now"},
            "reason": None, "model": "old:1b", "analyst": False, "analyst_locked": False, "installed_known": True,
            "pending": False, "host": "http://192.0.2.5:11434", "categories": {},
            "chat_categories": {"tools": "Looks things up"}, "choices": [{"key": "12", "label": "12 GB GPU"}],
            "job": {"kind": None, "running": False},
            "advice": {"suggested": row, "runner_up": None, "why": None, "busy_warning": None, "rows": [row],
                       "unrated": [{"name": "mine:7b", "own": {"overall": 71, "label": "Usable", "date": "2026-12-01"},
                                    "own_chat": {"overall": 64, "label": "Usable"}},
                                   {"name": "chatonly:3b", "own": None,
                                    "own_chat": {"overall": 66, "label": "Usable", "date": "2026-12-01"}},
                                   {"name": "other:3b", "own": None}]}}
    seed = f"root.dataset.view = {json.dumps(json.dumps(view))};\n"
    path = tmp_path / "advisor.js"
    path.write_text(NODE_DOM + seed + advisor_page.SCRIPT + NODE_CHECKS)
    result = subprocess.run([shutil.which("node"), str(path)], capture_output=True, text=True, timeout=10)

    assert result.returncode == 0 and "OK" in result.stdout, result.stdout + result.stderr[:500]
