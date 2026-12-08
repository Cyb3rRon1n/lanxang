"""Servers > Updates: installing Home Assistant's own updates - the switch, the plan with its ticks, and the job that
asks Home Assistant to install each one in turn and follows it."""

from datetime import datetime, timedelta

import pytest

from lanxang.config.models import LanxangConfig
from lanxang.monitoring import homeassistant as ha_api
from lanxang.updates import UpdateStore, jobs

NOW = datetime(2026, 12, 8, 14, 0)
ADDON = {"title": "Example add-on", "entity_id": "update.example_addon_update", "installed": "1.2.0", "latest": "1.3.0",
         "can_install": True, "backup": True}
CORE = {"title": "Home Assistant Core", "entity_id": "update.home_assistant_core_update", "installed": "2026.12.0",
        "latest": "2026.12.1", "can_install": True, "backup": True}
OS = {"title": "Home Assistant Operating System", "entity_id": "update.home_assistant_operating_system_update",
      "installed": "18.3", "latest": "18.4", "can_install": True, "backup": False}
FIRMWARE = {"title": "Access point firmware", "entity_id": "update.ap_firmware", "installed": "8.8.15",
            "latest": "8.8.16", "can_install": False, "backup": False}


def _settings(on=True):

    settings = LanxangConfig()
    settings.updates.enabled = True
    settings.updates.apply.homeassistant = on
    settings.homeassistant.enabled = True
    settings.homeassistant.url = "http://192.0.2.60:8123"
    return settings


def _row(*updates):

    return {"host": "Home Assistant", "source": "homeassistant", "error": "", "payload": {
        "os": "Home Assistant 2026.12.0", "package_manager": "homeassistant", "pending": len(updates),
        "updates": list(updates)}}


# --- the plan


def test_plan_orders_home_assistant_last_and_leaves_firmware_out():

    plan = jobs.plan(_settings(), _row(OS, CORE, FIRMWARE, ADDON))

    assert plan["can_install"] and plan["role"] == "homeassistant" and not plan["restart"]
    assert plan["packages"] == ["Example add-on", "Home Assistant Core", "Home Assistant Operating System"]
    assert "1 more can only be updated in Home Assistant itself" in plan["notes"][0]


@pytest.mark.parametrize("settings, row, words", [
    (_settings(on=False), _row(ADDON), "from here is off"),
    (_settings(), _row(), "up to date"),
    (_settings(), _row({"title": "Example add-on", "installed": "1.2.0", "latest": "1.3.0"}), "next check"),
    (_settings(), _row(FIRMWARE), "only be updated in Home Assistant itself"),
])
def test_plan_says_why_it_cannot_install(settings, row, words):

    plan = jobs.plan(settings, row)

    assert not plan["can_install"] and words in plan["blocked"]


# --- the job


class FakeHA:
    """Home Assistant as the job sees it: install_update records the call, update_entity answers from `states`,
    fetch is the status check's read."""

    def __init__(self):
        self.sent, self.states, self.refuse, self.down = [], {}, None, False

    def install_update(self, config, entity_id, backup):
        self.sent.append((entity_id, backup))
        return self.refuse

    def update_entity(self, config, entity_id):
        if self.down:
            return None, "no answer (ConnectionError)"
        return self.states.get(entity_id), None

    def fetch(self, config):
        return {"version": "2026.12.1", "updates": []}

    def show(self, update, version, state="on", **attributes):
        self.states[update["entity_id"]] = {"state": state, "attributes": {"installed_version": version, **attributes}}


@pytest.fixture
def stores(isolated_cwd, temp_db):

    status = UpdateStore()
    status.save("Home Assistant", "homeassistant", _row(ADDON, CORE)["payload"], "", NOW)
    return jobs.JobStore(), status


def _step(settings, store, status, job, ha, at):

    return jobs.advance(settings, store.get(job["id"]), at, store, status, ha=ha, send=lambda text: None)


def test_installs_each_ticked_update_in_turn(stores):

    store, status = stores
    settings, ha = _settings(), FakeHA()
    job, error = jobs.approve(settings, "Home Assistant", "owner", NOW, store, status)
    assert error is None and job["kind"] == "ha" and job["packages"] == ["Example add-on", "Home Assistant Core"]

    job = _step(settings, store, status, job, ha, NOW)
    assert job["state"] == "installing" and ha.sent == [("update.example_addon_update", True)]
    assert job["message"] == "Installing Example add-on (1 of 2)..."

    ha.show(ADDON, "1.2.0", in_progress=True, update_percentage=40)
    assert _step(settings, store, status, job, ha, NOW + timedelta(minutes=1))["message"].endswith("40%...")

    ha.show(ADDON, "1.3.0", state="off")
    job = _step(settings, store, status, job, ha, NOW + timedelta(minutes=2))
    assert ha.sent[-1] == ("update.home_assistant_core_update", True) and "(2 of 2)" in job["message"]

    ha.down = True                                     # Core restarts Home Assistant
    job = _step(settings, store, status, job, ha, NOW + timedelta(minutes=4))
    assert job["state"] == "installing" and "isn't answering right now" in job["message"]

    ha.down = False
    ha.show(CORE, "2026.12.1", state="off")
    job = _step(settings, store, status, job, ha, NOW + timedelta(minutes=6))
    assert job["state"] == "done" and job["message"] == "2 updates installed in Home Assistant."
    assert "done: Home Assistant Core 2026.12.1" in job["log"] and store.open() == []
    assert status.rows()["Home Assistant"]["payload"]["pending"] == 0     # the card stops offering them


def test_already_installed_another_way(stores):

    store, status = stores
    settings, ha = _settings(), FakeHA()
    ha.refuse = 'Home Assistant said HTTP 500: {"message":"No update available for update.example_addon_update"}'
    job, _ = jobs.approve(settings, "Home Assistant", "owner", NOW, store, status, only=[ADDON["entity_id"]])

    job = _step(settings, store, status, job, ha, NOW)
    assert job["state"] == "installing" and "Home Assistant already has it" in job["log"]

    ha.show(ADDON, "1.3.0", state="off")
    assert _step(settings, store, status, job, ha, NOW + timedelta(minutes=1))["state"] == "done"


def test_only_the_ticked_ones(stores):

    store, status = stores
    job, _ = jobs.approve(_settings(), "Home Assistant", "owner", NOW, store, status, only=[ADDON["entity_id"]])
    assert job["packages"] == ["Example add-on"]

    assert jobs.approve(_settings(), "Home Assistant", "owner", NOW, store, status, only=[]) == \
        (None, "An install is already approved or running here.")
    store.move(job["id"], ("approved",), NOW, state="cancelled")
    assert jobs.approve(_settings(), "Home Assistant", "owner", NOW, store, status, only=[]) == \
        (None, "Tick at least one update to install.")


def test_refused_or_never_installed_fails(stores):

    store, status = stores
    settings, ha = _settings(), FakeHA()
    ha.refuse = "Home Assistant said HTTP 500: Add-on is not running"
    job, _ = jobs.approve(settings, "Home Assistant", "owner", NOW, store, status)
    job = _step(settings, store, status, job, ha, NOW)
    assert job["state"] == "failed" and job["message"].endswith("Add-on is not running (nothing was installed).")

    ha.refuse = None
    job, _ = jobs.approve(settings, "Home Assistant", "owner", NOW, store, status)
    _step(settings, store, status, job, ha, NOW)
    ha.show(ADDON, "1.2.0")                            # never moves
    assert _step(settings, store, status, job, ha, NOW + timedelta(minutes=10))["state"] == "installing"
    job = _step(settings, store, status, job, ha, NOW + timedelta(minutes=31))
    assert job["state"] == "failed" and "still shows 1.2.0 after 30 minutes" in job["message"]


def test_turned_off_before_it_started(stores):

    store, status = stores
    job, _ = jobs.approve(_settings(), "Home Assistant", "owner", NOW, store, status)

    job = _step(_settings(on=False), store, status, job, FakeHA(), NOW)

    assert job["state"] == "failed" and "turned off before it started" in job["message"]


# --- talking to Home Assistant


class Reply:

    def __init__(self, status=200, text="[]"):
        self.status_code, self.text = status, text

    def json(self):
        import json
        return json.loads(self.text)


def test_install_update_posts_the_service_call():

    import requests

    calls = []

    class Http:
        def __init__(self, answer):
            self.answer = answer

        def post(self, url, **kwargs):
            calls.append((url, kwargs["json"]))
            if isinstance(self.answer, Exception):
                raise self.answer
            return self.answer

    config, env = _settings().homeassistant, {ha_api.TOKEN_ENV: "t"}

    assert ha_api.install_update(config, "update.x", True, env, Http(Reply())) is None
    assert calls[-1] == ("http://192.0.2.60:8123/api/services/update/install", {"entity_id": "update.x", "backup": True})
    assert ha_api.install_update(config, "update.x", False, env, Http(requests.exceptions.ReadTimeout())) is None
    assert calls[-1][1] == {"entity_id": "update.x"}                    # still installing: followed by the job
    assert "HTTP 500: boom" in ha_api.install_update(config, "update.x", False, env, Http(Reply(500, "boom")))
    assert "administrator" in ha_api.install_update(config, "update.x", False, env, Http(Reply(401)))
    assert "token" in ha_api.install_update(config, "update.x", False, {}, Http(Reply()))


def test_summarize_says_what_home_assistant_can_install():

    states = [{"entity_id": "update.core", "state": "on", "attributes": {
                  "title": "Home Assistant Core", "installed_version": "1", "latest_version": "2", "supported_features": 15}},
              {"entity_id": "update.ap", "state": "on", "attributes": {
                  "friendly_name": "AP firmware", "installed_version": "1", "latest_version": "2", "supported_features": 4}}]

    updates = ha_api.summarize(states, {}, _settings().homeassistant, NOW)["updates"]

    assert [(u["entity_id"], u["can_install"], u["backup"]) for u in updates] == [("update.core", True, True),
                                                                                    ("update.ap", False, False)]


# --- on the page


def test_card_offers_the_switch_then_the_plan(stores, monkeypatch):

    from lanxang.updates import overview
    from lanxang.web.updates_page import render_updates_page

    settings = _settings(on=False)
    html = render_updates_page(settings, overview(settings, NOW), [], NOW)
    assert 'data-ha-allow="1">Allow installs from Lanxang</button>' in html and "from here is off" in html

    settings = _settings()
    html = render_updates_page(settings, overview(settings, NOW), [], NOW)
    assert ">Install updates</button>" in html and 'data-ha-allow="0">Stop installs from Lanxang' in html
    assert 'name="only" value="update.home_assistant_core_update" checked' in html and "backup first" in html


def test_routes_switch_and_approve_with_ticks(stores, monkeypatch):

    from lanxang.config import local
    from lanxang.web import api, updates_page

    assert api.handle("POST", "/api/updates/ha-allow", {"on": True}) == (200, {"ok": True})
    assert local.read_settings()["updates"]["apply"]["homeassistant"] is True

    monkeypatch.setattr(updates_page, "load_config", lambda: _settings())
    monkeypatch.setattr(jobs, "_advance_ha", lambda settings, job, now, store, *a, **kw: job)    # nothing sent
    status, data = api.handle("POST", "/api/updates/install", {"host": "Home Assistant", "only": [CORE["entity_id"]]})
    assert status == 200 and jobs.JobStore().get(data["id"])["packages"] == ["Home Assistant Core"]

    assert api.handle("POST", "/api/updates/ha-allow", {"on": False}) == (200, {"ok": True})
    assert local.read_settings()["updates"]["apply"]["homeassistant"] is False
