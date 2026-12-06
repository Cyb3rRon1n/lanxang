import json
import os
import stat
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from lanxang.config import local
from lanxang.config.loader import load_config
from lanxang.web.settings_page import handle_post, render_settings_page


@pytest.fixture
def env(isolated_cwd, monkeypatch):
    environ = {k: v for k, v in os.environ.items() if not k.startswith(("ATLAS_", "LANXANG_", "ANTHROPIC_"))}
    monkeypatch.setattr(os, "environ", environ)
    monkeypatch.setattr(local, "_APPLIED", set())
    return environ


@pytest.fixture
def receiver():
    """A local HTTP server standing in for ntfy / a webhook / Ollama: records what it was sent."""

    got = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            got.append({"path": self.path, "auth": self.headers.get("Authorization"),
                        "body": json.loads(self.rfile.read(int(self.headers["Content-Length"])))})
            self.send_response(200); self.end_headers()

        def do_GET(self):
            self.send_response(200); self.end_headers()
            self.wfile.write(json.dumps({"models": [{"name": "qwen3:8b"}, {"name": "llama3.1:latest"}]}).encode())

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_port}", got
    server.shutdown()


def test_ntfy_test_sends_without_saving_then_save_and_turn_off(env, receiver, isolated_cwd):
    url, got = receiver
    body = {"url": url, "topic": "atlas-home", "token": "tk_secret"}

    status, data = handle_post("/api/settings/ntfy/test", body)
    assert status == 200 and "atlas-home" in data["message"]
    assert got[0]["body"]["topic"] == "atlas-home" and got[0]["auth"] == "Bearer tk_secret"
    assert local.read_settings() == {} and local.secret_names() == set()          # a test saves nothing

    assert handle_post("/api/settings/ntfy/save", body)[0] == 200
    config = load_config()
    assert config.notify.ntfy.topic == "atlas-home" and config.notify.ntfy.token == "tk_secret"
    assert "tk_secret" not in (isolated_cwd / "inventory" / "settings.yaml").read_text()
    assert stat.S_IMODE((isolated_cwd / "inventory" / "secrets.json").stat().st_mode) == 0o600

    page = render_settings_page()
    assert "tk_secret" not in page and "saved — leave blank to keep it" in page and 'class="badge on"' in page
    ntfy = page.split('id="ntfy"')[1].split("</section>")[0]          # Turn off (danger) first, Save (primary) last
    assert ntfy.index('class="danger off" data-act="off"') < ntfy.index('data-act="test"') < ntfy.index('class="primary" data-act="save"')

    assert handle_post("/api/settings/ntfy/save", {"url": url, "topic": "renamed", "token": ""})[0] == 200
    assert load_config().notify.ntfy.token == "tk_secret"                         # blank keeps the secret

    assert handle_post("/api/settings/ntfy/off", {})[0] == 200
    assert load_config().notify.ntfy.topic == "" and local.secret_names() == set()


def test_atlas_yaml_fields_are_read_only_and_never_written(env, isolated_cwd):
    (isolated_cwd / "lanxang.yaml").write_text("notify:\n  ntfy:\n    topic: mine\n")
    handle_post("/api/settings/ntfy/save", {"url": "https://ntfy.example.org", "topic": "theirs"})
    assert load_config().notify.ntfy.topic == "mine"
    assert local.read_settings() == {"notify": {"ntfy": {"url": "https://ntfy.example.org"}}}
    page = render_settings_page()
    assert 'name="topic" type="text" value="mine"' in page and "set in lanxang.yaml" in page


def test_env_secret_wins_and_an_empty_one_does_not_count(env):
    env["ANTHROPIC_API_KEY"] = ""                                   # compose's ${ANTHROPIC_API_KEY:-}
    assert "set in .env" not in render_settings_page()
    handle_post("/api/settings/ai/save", {"provider": "anthropic", "model": "claude-opus-5", "api_key": "sk-web"})
    load_config()
    assert env["ANTHROPIC_API_KEY"] == "sk-web"
    env["ANTHROPIC_API_KEY"] = "sk-dotenv"
    local._APPLIED.discard("ANTHROPIC_API_KEY")
    assert "set in .env" in render_settings_page()


def test_webhooks_are_secrets_and_get_a_test(env, receiver, isolated_cwd):
    url, got = receiver
    hooks = f"{url}/one\n{url}/two\n"
    assert handle_post("/api/settings/webhooks/test", {"urls": hooks})[0] == 200
    assert [g["path"] for g in got] == ["/one", "/two"]
    handle_post("/api/settings/webhooks/save", {"urls": hooks})
    assert load_config().notify.webhooks == [f"{url}/one", f"{url}/two"]
    assert url not in (isolated_cwd / "inventory" / "settings.yaml").read_text()
    handle_post("/api/settings/webhooks/save", {"urls": f"{url}/three"})
    assert load_config().notify.webhooks == [f"{url}/three"] and local.secret_names() == {"LANXANG_WEBHOOK_1"}
    assert handle_post("/api/settings/webhooks/save", {"urls": "not a url"})[0] == 400


def test_ollama_test_checks_the_model_is_installed(env, receiver):
    url, _ = receiver
    ok = handle_post("/api/settings/ai/test", {"provider": "ollama", "ollama_host": url, "model": "qwen3:8b"})
    assert ok[0] == 200 and "qwen3:8b is installed" in ok[1]["message"]
    assert handle_post("/api/settings/ai/test", {"provider": "ollama", "ollama_host": url, "model": "llama3.1"})[0] == 200
    missing = handle_post("/api/settings/ai/test", {"provider": "ollama", "ollama_host": url, "model": "mistral"})
    assert missing[0] == 400 and "isn't installed" in missing[1]["error"] and "qwen3:8b" in missing[1]["error"]
    down = handle_post("/api/settings/ai/test", {"provider": "ollama", "ollama_host": "http://127.0.0.1:9", "model": "x"})
    assert down[0] == 400 and down[1]["error"].startswith("Couldn't connect")


def test_bad_input_is_refused_and_nothing_saved(env):
    assert handle_post("/api/settings/email/save", {"host": "smtp.example.org", "port": "abc"})[0] == 400
    assert handle_post("/api/settings/ai/save", {"provider": "gpt"})[0] == 400
    assert handle_post("/api/settings/nope/save", {})[0] == 404
    assert handle_post("/api/elsewhere", {}) is None
    assert local.read_settings() == {}


def test_email_save_types(env):
    handle_post("/api/settings/email/save", {"host": "smtp.example.org", "port": "465", "starttls": False,
                                             "user": "me@example.org", "password": "pw", "to": "a@example.org, b@example.org"})
    email = load_config().notify.email
    assert (email.port, email.starttls, email.to, email.password) == (465, False, ["a@example.org", "b@example.org"], "pw")


def test_anthropic_key_check_lists_models_only(env, monkeypatch):
    import anthropic

    class Models:
        def __init__(self, key):
            self.key = key

        def list(self, **kwargs):
            if self.key != "sk-good":
                raise anthropic.AuthenticationError("bad", response=__import__("httpx2").Response(
                    401, request=__import__("httpx2").Request("GET", "https://api.anthropic.com/v1/models")), body=None)
            return type("Page", (), {"data": [type("M", (), {"id": "claude-opus-5"})()]})()

    monkeypatch.setattr(anthropic, "Anthropic", lambda api_key: type("C", (), {"models": Models(api_key)})())
    good = handle_post("/api/settings/ai/test", {"provider": "anthropic", "model": "claude-opus-5", "api_key": "sk-good"})
    assert good[0] == 200 and "claude-opus-5 is available" in good[1]["message"]
    bad = handle_post("/api/settings/ai/test", {"provider": "anthropic", "model": "claude-opus-5", "api_key": "sk-bad"})
    assert bad[0] == 400 and "refused the key" in bad[1]["error"]
    assert local.secret_names() == set()


SWITCH = {"name": "core switch", "host": "192.0.2.2", "snmp_user": "atlas", "priv": "des",
          "auth": "auth-pass", "priv_pass": "priv-pass"}


def test_switches_add_update_remove_and_turn_wiring_on(env, isolated_cwd):
    assert handle_post("/api/settings/switches/save", {**SWITCH, "auth": ""})[0] == 400     # a new switch needs both
    assert handle_post("/api/settings/switches/save", SWITCH)[0] == 200
    assert handle_post("/api/settings/switches/save", {**SWITCH, "name": "spare", "host": "192.0.2.3"})[0] == 200
    # updating by name keeps the saved passphrases when left blank
    assert handle_post("/api/settings/switches/save", {**SWITCH, "host": "192.0.2.9", "auth": "", "priv_pass": ""})[0] == 200

    config = load_config()
    assert config.wiring.enabled is True
    assert [(s.name, s.host, s.priv) for s in config.wiring.switches] == [("spare", "192.0.2.3", "des"),
                                                                         ("core switch", "192.0.2.9", "des")]
    assert env["LANXANG_SNMP_CORE_SWITCH_AUTH"] == "auth-pass" and env["LANXANG_SNMP_CORE_SWITCH_PRIV"] == "priv-pass"
    assert "pass" not in (isolated_cwd / "inventory" / "settings.yaml").read_text()
    page = render_settings_page()
    assert "core switch" in page and "auth-pass" not in page and "Remove this switch" in page

    handle_post("/api/settings/switches/off", {"name": "spare"})
    handle_post("/api/settings/switches/off", {"name": "core switch"})
    assert local.read_settings() == {} and local.secret_names() == set()      # last one out turns the map off


def test_blank_snmp_user_suggests_lanxang_only_for_a_new_switch(env, isolated_cwd):
    assert 'placeholder="lanxang"' in render_settings_page() and 'placeholder="lanxang@pve"' in render_settings_page()
    handle_post("/api/settings/switches/save", SWITCH)                                  # saved earlier as "atlas"
    handle_post("/api/settings/switches/save", {**SWITCH, "snmp_user": "", "auth": "", "priv_pass": ""})
    handle_post("/api/settings/switches/save", {**SWITCH, "name": "new one", "host": "192.0.2.4", "snmp_user": ""})
    users = {s.name: s.snmp_user for s in load_config().wiring.switches}
    assert users == {"core switch": "atlas", "new one": "lanxang"}                      # never renames an existing one


def test_switches_in_atlas_yaml_lock_the_card(env, isolated_cwd):
    (isolated_cwd / "lanxang.yaml").write_text("wiring:\n  switches:\n    - name: core\n      host: 192.0.2.2\n")
    status, data = handle_post("/api/settings/switches/save", SWITCH)
    assert status == 400 and "lanxang.yaml" in data["error"] and local.read_settings() == {}
    assert "(from lanxang.yaml)" in render_settings_page()
    assert "No switch named core switch — names: core" in handle_post("/api/settings/switches/test", SWITCH)[1]["error"]


def test_switch_test_makes_one_read_only_snmp_request(env, monkeypatch):
    from lanxang.wiring import snmp

    calls = []

    def run(argv, **kwargs):
        conf = open(kwargs["env"]["SNMPCONFPATH"] + "/snmp.conf").read()
        calls.append((argv, conf))
        return type("R", (), {"returncode": 0, "stderr": "", "stdout": '"core"\n"SG300-28 28-Port Gigabit"\n'})()

    probe = snmp.probe_switch
    monkeypatch.setattr(snmp, "probe_switch", lambda switch, environ, timeout: probe(
        switch, environ, timeout, run=run, which=lambda tool: f"/usr/bin/{tool}"))
    status, data = handle_post("/api/settings/switches/test", SWITCH)
    assert status == 200 and data["message"] == "Connected to core: SG300-28 28-Port Gigabit"
    (argv, conf), = calls
    assert argv[0] == "/usr/bin/snmpget" and "auth-pass" not in " ".join(argv)    # passphrases never in argv
    assert "defPrivType DES" in conf and "defAuthPassphrase auth-pass" in conf
    assert local.read_settings() == {} and local.secret_names() == set()


def test_unifi_test_signs_in_and_counts_devices(env, monkeypatch):
    from lanxang.wiring import WiringError, unifi

    seen = {}

    def session(config, environ, timeout, opener_factory, read):
        seen.update(url=config.url, user=environ["LANXANG_UNIFI_USER"])
        return read(lambda path: [{"mac": "a"}, {"mac": "b"}] if path == "stat/device" else [])

    monkeypatch.setattr(unifi, "_session", session)
    body = {"url": "https://192.0.2.1", "site": "", "verify_ssl": False, "user": "viewer", "password": "pw"}
    status, data = handle_post("/api/settings/unifi/test", body)
    assert status == 200 and "2 UniFi devices" in data["message"] and seen["user"] == "viewer"

    def refused(*args):
        raise WiringError("UniFi login refused - check LANXANG_UNIFI_USER/PASS (a local, read-only account)")

    monkeypatch.setattr(unifi, "_session", refused)
    assert handle_post("/api/settings/unifi/test", body)[1]["error"].startswith("UniFi login refused")

    assert handle_post("/api/settings/unifi/save", body)[0] == 200
    config = load_config()
    assert config.wiring.enabled and config.wiring.unifi.enabled and config.wiring.unifi.site == "default"
    handle_post("/api/settings/unifi/off", {})
    assert local.read_settings() == {} and local.secret_names() == set()


def test_proxmox_test_reads_version_and_nodes(env, monkeypatch):
    import lanxang.proxmox.client as client

    class Api:
        version = type("V", (), {"get": staticmethod(lambda: {"version": "8.4.1"})})()
        nodes = type("N", (), {"get": staticmethod(lambda: [{"node": "pve"}])})()

    got = {}
    monkeypatch.setattr(client, "connect", lambda host, user, **kw: got.update(host=host, **kw) or Api())
    body = {"host": "192.0.2.10", "user": "atlas@pve", "token_name": "atlas", "token_value": "uuid-secret",
            "verify_ssl": False}
    status, data = handle_post("/api/settings/proxmox/test", body)
    assert status == 200 and data["message"] == "Connected: Proxmox VE 8.4.1, 1 node."
    assert got["token_value"] == "uuid-secret"

    assert handle_post("/api/settings/proxmox/save", body)[0] == 200
    config = load_config()
    assert config.proxmox.enabled and config.proxmox.token_value == "uuid-secret"
    assert "uuid-secret" not in render_settings_page()


def test_network_test_errors_are_plain_words(env, monkeypatch):
    import lanxang.proxmox.client as client
    from requests.exceptions import ConnectionError as Refused

    from lanxang.config.models import WiringSwitch
    from lanxang.wiring.snmp import _failure

    switch = WiringSwitch(name="lab", host="192.0.2.2", priv="des")
    timeout = type("R", (), {"stderr": "snmpget: Timeout\n"})()
    assert str(_failure(switch, timeout)).startswith("lab: no answer from 192.0.2.2")
    assert "(DES) doesn't match" in str(_failure(switch, type("R", (), {"stderr": "Decryption error"})()))
    assert str(_failure(switch, type("R", (), {"stderr": "odd thing\nmore"})())) == "lab: odd thing"

    def down():
        raise Refused("HTTPSConnectionPool(host='192.0.2.1', port=8006): Max retries exceeded")

    api = type("A", (), {"version": type("V", (), {"get": staticmethod(down)})()})()
    monkeypatch.setattr(client, "connect", lambda *a, **k: api)
    body = {"host": "192.0.2.1", "user": "atlas@pve", "token_name": "t", "token_value": "x"}
    status, data = handle_post("/api/settings/proxmox/test", body)
    assert status == 400 and data["error"] == "No answer from Proxmox at 192.0.2.1:8006 — check the host and that it's on."


def test_snmp_v2c_switch_saves_a_community_and_drops_v3_secrets(env, isolated_cwd):
    assert handle_post("/api/settings/switches/save", SWITCH)[0] == 200
    v2 = {"name": "core switch", "host": "192.0.2.9", "version": "2c", "community": ""}
    assert handle_post("/api/settings/switches/save", v2)[1]["error"] == "Enter the read-only community."
    assert handle_post("/api/settings/switches/save", {**v2, "community": "ro-community"})[0] == 200

    switch = load_config().wiring.switches[0]
    assert (switch.version, switch.host) == ("2c", "192.0.2.9")
    assert local.secret_names() == {"LANXANG_SNMP_CORE_SWITCH_COMMUNITY"}          # the v3 passphrases are gone
    page = render_settings_page()
    assert "SNMPv2c (community)" in page and "ro-community" not in page


def test_snmp_session_file_for_each_version(tmp_path):
    from lanxang.config.models import WiringSwitch
    from lanxang.wiring import WiringError
    from lanxang.wiring.snmp import _snmp

    def conf(switch, env):
        with _snmp(switch, env, lambda tool: "/usr/bin/" + tool) as (_, child):
            return open(child["SNMPCONFPATH"] + "/snmp.conf").read()

    v2 = WiringSwitch(name="nas", host="192.0.2.5", version="2c")
    assert conf(v2, {"LANXANG_SNMP_NAS_COMMUNITY": "ro"}) == "defVersion 2c\ndefCommunity ro\n"
    with pytest.raises(WiringError, match="COMMUNITY"):
        conf(v2, {})
    v3 = conf(WiringSwitch(name="sw", host="192.0.2.2"), {"LANXANG_SNMP_SW_AUTH": "a" * 8, "LANXANG_SNMP_SW_PRIV": "p" * 8})
    assert v3.startswith("defVersion 3\n") and "defPrivType AES" in v3


def test_gear_chooser_shows_matching_cards_and_saves(env, isolated_cwd):
    page = render_settings_page()
    assert "What's on your network?" in page and '<details open><summary><h2>What' in page   # open until chosen
    assert '<section class="card" id="proxmox" hidden>' in page          # nothing ticked or found yet
    assert '<section class="card" id="ntfy">' in page                    # alerts always show

    assert handle_post("/api/settings/gear/save", {"gear": ["proxmox", "plain"]}) == (200, {"ok": True})
    assert handle_post("/api/settings/gear/save", {"gear": ["toaster"]})[0] == 400
    page = render_settings_page()
    assert '<section class="card" id="proxmox">' in page and '<section class="card" id="unifi" hidden>' in page
    assert 'value="proxmox" data-cards="proxmox" checked' in page
    assert '<details><summary><h2>What\'s on your network?</h2><span class="line muted">Proxmox server, Only an' in page

    handle_post("/api/settings/switches/save", SWITCH)                    # a configured card always shows
    assert '<section class="card" id="switches">' in render_settings_page()


def test_setup_manages_an_old_atlas_keyed_install(env, receiver, isolated_cwd):
    url, got = receiver
    (isolated_cwd / "inventory").mkdir()
    (isolated_cwd / "inventory" / "secrets.json").write_text(json.dumps(
        {"ATLAS_WEBHOOK_1": f"{url}/one", "ATLAS_WEBHOOK_2": f"{url}/two", "ATLAS_NTFY_TOKEN": "tk_old"}))
    local.save_settings({"notify": {"webhooks": ["${ATLAS_WEBHOOK_1}", "${ATLAS_WEBHOOK_2}"],
                                    "ntfy": {"url": url, "topic": "t", "token": "${ATLAS_NTFY_TOKEN}"}}})
    assert load_config().notify.webhooks == [f"{url}/one", f"{url}/two"]
    assert local.secret_names() == {"LANXANG_WEBHOOK_1", "LANXANG_WEBHOOK_2", "LANXANG_NTFY_TOKEN"}
    page = render_settings_page()
    assert "set in .env" not in page and "saved — leave blank to keep it" in page      # saved, not from environment

    handle_post("/api/settings/webhooks/save", {"urls": f"{url}/three"})
    stored = json.loads((isolated_cwd / "inventory" / "secrets.json").read_text())
    assert stored == {"LANXANG_NTFY_TOKEN": "tk_old", "LANXANG_WEBHOOK_1": f"{url}/three"}     # rewritten under the new name
    assert load_config().notify.webhooks == [f"{url}/three"]

    handle_post("/api/settings/ntfy/off", {})
    stored = json.loads((isolated_cwd / "inventory" / "secrets.json").read_text())
    assert stored == {"LANXANG_WEBHOOK_1": f"{url}/three"}
    load_config()
    assert "LANXANG_NTFY_TOKEN" not in env and "ATLAS_NTFY_TOKEN" not in env


def test_messages_name_the_config_file_in_use(env, isolated_cwd):
    from typer.testing import CliRunner

    from lanxang.cli.main import app

    for name in ("lanxang.yaml", "lanxang.yaml"):                # only lanxang.yaml, then both: lanxang.yaml wins
        (isolated_cwd / name).write_text("notify:\n  ntfy:\n    topic: mine\nsecurity:\n  port_watch: false\n")
        assert local.config_name() == name
        assert f"set in {name}" in render_settings_page()
        out = CliRunner().invoke(app, ["ports", "check"]).output
        assert f"security.port_watch is false in {name}" in out


def test_a_saved_secret_is_not_sent_to_a_new_address(env, receiver, isolated_cwd):
    url, got = receiver
    assert handle_post("/api/settings/ntfy/save", {"url": url, "topic": "home", "token": "tk_secret"})[0] == 200

    status, data = handle_post("/api/settings/ntfy/test", {"url": "http://127.0.0.1:9", "topic": "home", "token": ""})
    assert status == 400 and "type the access token" in data["error"] and got == []

    assert handle_post("/api/settings/ntfy/test", {"url": url, "topic": "home", "token": ""})[0] == 200
    assert got[-1]["auth"] == "Bearer tk_secret"                                   # same address: the saved one is used


def test_ai_card_shows_what_the_ai_is_told(env):

    from lanxang.intelligence.providers.base import CHAT_SYSTEM_PROMPT
    from lanxang.web.render import _esc

    html = render_settings_page()

    assert "What the AI is told" in html
    assert _esc(CHAT_SYSTEM_PROMPT) in html
    assert "get containers" in html
    assert "nothing is changed without your Approve" in html
    assert "Security analyst" in html


def test_ai_told_lists_tool_failure_escaped(env, monkeypatch):

    from lanxang.web import settings_page

    def broken(config):
        raise RuntimeError("<b>bad</b>")

    monkeypatch.setattr("lanxang.intelligence.tools.build_tools", broken)

    html = settings_page._ai_told_html(load_config())

    assert "Could not list tools: &lt;b&gt;bad&lt;/b&gt;" in html


def _panel_env(env, provider="ollama"):

    local.save_settings({"intelligence": {"provider": provider}})


def test_ai_card_has_analyst_switch(env):

    html = render_settings_page()

    assert 'name="analyst"' in html and "Security analyst: sum up each batch of alerts as one brief" in html
    assert handle_post("/api/settings/ai/save", {"provider": "ollama", "analyst": True})[0] == 200
    assert load_config().intelligence.analyst is True


def test_advisor_panel_escapes_model_names(env, monkeypatch):
    from lanxang.web import advisor_page

    _panel_env(env)
    monkeypatch.setattr(advisor_page, "build_view", lambda *a, **k: {"advice": {"unrated": ['a"<b>']}})

    html = render_settings_page()

    assert 'a"<b>' not in html and "&quot;&lt;b&gt;" in html


def test_panel_hidden_for_anthropic(env):

    _panel_env(env, "anthropic")
    html = render_settings_page()

    assert 'id="advisor"' not in html
    assert "The security analyst works with Claude too; ratings are for local models." in html


def test_panel_hidden_without_ai(env):

    assert 'id="advisor"' not in render_settings_page()


def test_panel_script_uses_textcontent_not_innerhtml():
    from lanxang.web import advisor_page

    assert "innerHTML" not in advisor_page.SCRIPT and "textContent" in advisor_page.SCRIPT
    assert "confirm(" not in advisor_page.SCRIPT and "alert(" not in advisor_page.SCRIPT


def test_show_all_holds_models_that_dont_fit(env, monkeypatch):
    import json
    from html import unescape
    from lanxang.web import advisor_page

    _panel_env(env)
    monkeypatch.setattr(advisor_page, "installed_models", lambda host: [])
    advisor_page.advisor.choose("6", advisor_page.utcnow())

    html = render_settings_page()
    view = json.loads(unescape(html.split('data-view="', 1)[1].split('"', 1)[0]))
    rows = view["advice"]["rows"]

    assert any(row["fit"] is None for row in rows) and any(row["fit"] for row in rows)
    assert "Show all (" in advisor_page.SCRIPT


def test_setup_page_never_asks_ollama_while_rendering(env, monkeypatch):
    import json
    from html import unescape
    from lanxang.web import advisor_page

    _panel_env(env)
    advisor_page.advisor.choose("12", advisor_page.utcnow())
    asked = []
    monkeypatch.setattr(advisor_page, "installed_models", lambda host: asked.append(host))

    html = render_settings_page()
    view = json.loads(unescape(html.split('data-view="', 1)[1].split('"', 1)[0]))

    assert asked == [] and view["pending"] is True and view["advice"] is not None


def test_cards_fold_to_one_line_in_groups(env, isolated_cwd):
    page = render_settings_page()
    assert page.index('<h2 class="group">Alerts</h2>') < page.index('id="ntfy"') < page.index(
        '<h2 class="group">Your network gear</h2>') < page.index('id="proxmox"') < page.index(
        '<h2 class="group">Extras</h2>') < page.index('id="updates"')
    assert '<section class="card" id="ntfy"><details><summary><h2>ntfy' in page
    assert 'id="switches"' in page and '2 switches' not in page and 'class="line muted">1 switch' not in page

    handle_post("/api/settings/switches/save", SWITCH)
    handle_post("/api/settings/summary/save", {"daily_summary": "08:00"})
    page = render_settings_page()
    assert 'class="line muted">1 switch</span>' in page and 'class="line muted">daily at 08:00</span>' in page


def test_signal_card_sends_a_test_saves_and_shows_on(env, receiver):
    url, got = receiver
    body = {"url": url, "number": "+15550100", "recipients": "+15550101, +15550102"}

    status, data = handle_post("/api/settings/signal/test", body)
    assert status == 200 and "2 recipients" in data["message"]
    assert got[0]["path"] == "/v2/send" and got[0]["body"]["recipients"] == ["+15550101", "+15550102"]
    assert local.read_settings() == {}                                            # a test saves nothing

    assert handle_post("/api/settings/signal/save", body)[0] == 200
    assert load_config().notify.signal.number == "+15550100"
    page = render_settings_page()
    alerts = page.split("Your network gear")[0]
    assert 'id="signal"' in alerts and "2 recipients" in alerts and "+15550101" not in alerts.split('id="signal"')[0]


def test_signal_set_in_the_config_file_shows_on_and_read_only(env, isolated_cwd):
    (isolated_cwd / "lanxang.yaml").write_text("notify:\n  signal:\n    url: http://signal-cli:8080\n"
                                               "    number: '+15550100'\n    recipients: ['+15550100']\n")
    card = render_settings_page().split('id="signal"')[1].split("</section>")[0]
    assert "set in lanxang.yaml" in card and "1 recipient" in render_settings_page()
