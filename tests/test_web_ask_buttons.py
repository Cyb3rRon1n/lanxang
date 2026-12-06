"""Starter questions in the chat and the per-item "Ask" buttons: only with AI on, filtered by config, escaped."""

import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import pytest

from lanxang.alerts import AlertStore, issue
from lanxang.config.models import LanxangConfig
from lanxang.intelligence.tools import build_tools
from lanxang.web import render
from lanxang.web.alerts_page import render_alerts_page
from lanxang.web.chat_assets import CHAT_SCRIPT, starters_for
from lanxang.web.chat_page import render_chat_page
from lanxang.web.devices_pages import render_devices_page, render_triage_page
from lanxang.web.hosts_page import render_hosts_summary

from tests.test_web_chat_page import NODE_SETUP, SESSION_STUB
from tests.test_web_devices_pages import device

NOW = datetime(2026, 11, 16, 12, 0)
NASTY = 'Bob\'s "TV" <b>x</b>'


def test_starters_follow_the_tools_on_offer():

    plain = starters_for(build_tools(LanxangConfig()))
    assert "What needs my attention today?" in plain and "Are any containers unhealthy?" in plain
    assert "What can the internet see?" not in plain and "How are my VMs doing?" not in plain

    config = LanxangConfig()
    config.posture.internet_view = True
    config.proxmox.enabled = True
    config.updates.enabled = True
    full = starters_for(build_tools(config))
    assert len(full) == 6 and "How are my VMs doing?" in full   # all six fit under the cap
    assert "What can the internet see?" in full and "Which machines have updates waiting?" in full


def test_starters_ride_on_the_log_escaped_and_vanish_with_no_ai(monkeypatch):

    monkeypatch.setattr(render, "AI_STARTERS", ['Is "x" <b>ok</b>?'])
    for html in (render_chat_page(), render.render_page("Home", "")):
        assert 'data-starters="[&quot;Is \\&quot;x\\&quot; &lt;b&gt;ok&lt;/b&gt;?&quot;]"' in html
        assert "<b>ok</b>" not in html
    monkeypatch.setattr(render, "AI_STARTERS", [])
    assert "data-starters" not in render_chat_page()
    monkeypatch.setattr(render, "AI_ON", False)
    assert "data-starters" not in render_chat_page()


def test_chat_script_builds_starters_with_text_nodes_only():

    assert "showStarters" in CHAT_SCRIPT and "hideStarters();\n" in CHAT_SCRIPT.split("function bubble")[1][:80]
    assert "innerHTML" not in CHAT_SCRIPT


STARTER_ASSERTIONS = """
function check(c, m) { if (!c) { console.error("FAIL: " + m); process.exit(1); } }
const box = () => elements.log.children.find((k) => k.className === "chips starters");
check(box() && box().children.length === 2, "empty chat shows the starters");
check(box().children[0].textContent === "Q one" && !box().children[0].innerHTML, "text set via textContent");
const sent = [];
global.fetch = async (url, options) => { sent.push(JSON.parse(options.body).message);
  return {ok: true, status: 200, redirected: false, json: async () => ({session: "s", text: "ok"})}; };
(async () => {
  await box().children[1].dispatch("click");
  check(sent.join() === "Q two", "a starter asks right away, got " + sent.join());
  check(!box(), "starters are gone after the first message");
  await elements["new-chat"].dispatch("click");
  check(box(), "New conversation brings them back");
  console.log("OK");
  process.exit(0);
})().catch((e) => { console.error("FAIL: " + (e.stack || e)); process.exit(1); });
"""


def _run_node(tmp_path, saved_log):

    script = CHAT_SCRIPT.split("<script>")[1].split("</script>")[0]
    seed = ('elements.log.dataset = {starters: JSON.stringify(["Q one", "Q two"])};\n'
            f"sessionStorage.setItem('lanxangChatLog', {saved_log!r});\n")
    path = Path(tmp_path) / "starters.js"
    path.write_text(NODE_SETUP + SESSION_STUB + seed + script + STARTER_ASSERTIONS)
    return subprocess.run([shutil.which("node"), str(path)], capture_output=True, text=True, timeout=10)


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_starters_show_hide_and_return_under_a_real_js_engine(tmp_path):

    result = _run_node(tmp_path, "[]")
    assert result.returncode == 0 and "OK" in result.stdout, result.stdout + result.stderr[:500]


@pytest.mark.skipif(shutil.which("node") is None, reason="node not installed")
def test_starters_stay_hidden_when_a_log_is_restored(tmp_path):

    saved = '[{"who":"you","text":"hi"}]'
    result = _run_node(tmp_path, saved)
    assert result.returncode == 1 and "empty chat shows the starters" in result.stderr   # restored log: no starters


def test_alert_rows_carry_an_escaped_ask_button(temp_db, monkeypatch):

    store = AlertStore(temp_db)
    store.sync("certs", [issue("cert", "x", f"Certificate for {NASTY} expires", href="/posture")], NOW)
    page = render_alerts_page(store.listing(NOW), NOW)
    assert 'class="ask-item"' in page and "Why am I getting this alert: Certificate for Bob&#x27;s" in page
    assert 'aria-label="Ask Lanxang about Certificate for Bob' in page and "<b>x</b>" not in page
    monkeypatch.setattr(render, "AI_ON", False)
    assert "ask-item\"" not in render_alerts_page(store.listing(NOW), NOW)


def test_device_buttons_ask_the_right_question_and_escape(monkeypatch):

    new = device(2, NASTY)
    quiet = device(3, "pixel", state="known", status="quiet")
    hints = {2: {"name": None, "kind": None, "clues": {"maker": "Acme"}}}
    page = render_devices_page([new, quiet, device(4, "nas", state="known")], hints)
    assert "What is Bob&#x27;s &quot;TV&quot; &lt;b&gt;x&lt;/b&gt; (192.168.50.2, Acme)? Is it safe?" in page
    assert 'data-ask="Why did pixel go quiet?"' in page and "<b>x</b>" not in page
    triage = render_triage_page({"new": [new], "quiet": [quiet]}, hints)
    assert triage.count('class="ask-item"') == 2
    monkeypatch.setattr(render, "AI_ON", False)
    assert "ask-item\"" not in render_devices_page([new, quiet], hints)


def test_container_chips_ask_about_health_or_why_not_running(monkeypatch):

    topology = {"host": "h", "docker": {"networks": {"net": [
        {"name": "ok", "status": "running", "health": "healthy"},
        {"name": "sick", "status": "running", "health": "unhealthy"},
        {"name": 'a"<i>', "status": "exited", "health": ""}]}}}
    page = render_hosts_summary({"rows": []}, {"rows": []}, topology)
    assert 'data-ask="Is ok healthy? Check its status and recent logs."' in page
    assert 'data-ask="Why is sick unhealthy?"' in page
    assert 'data-ask="Why is a&quot;&lt;i&gt; exited?"' in page and "<i>" not in page
    monkeypatch.setattr(render, "AI_ON", False)
    assert "ask-item\"" not in render_hosts_summary({"rows": []}, {"rows": []}, topology)
