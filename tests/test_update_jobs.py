"""Installing updates: the plan shown before Approve, the install jobs, restart windows, idle checks and restarts."""

from datetime import datetime, timedelta

import pytest

from lanxang.config.models import ApplyConfig, ApplyHost, LanxangConfig, UpdateHost, UpdatesConfig
from lanxang.updates import UpdateStore, jobs

NOW = datetime(2026, 12, 8, 14, 0)


def _settings(role="server", enabled=True, apply_on=True):

    settings = LanxangConfig()
    settings.updates = UpdatesConfig(enabled=enabled, apply=ApplyConfig(enabled=apply_on), hosts=[
        UpdateHost(name="media", host="192.0.2.10", apply=ApplyHost(role=role) if role else None)])
    return settings


def _row(packages=("bash", "openssl"), security=1, reboot=False):

    return {"host": "media", "source": "ssh", "error": "", "payload": {
        "package_manager": "apt", "pending": len(packages), "security": security, "packages": list(packages),
        "reboot_required": reboot, "reboot_packages": [], "boot_id": "boot-1"}}


# --- the plan


def test_plan_ready_to_install():

    plan = jobs.plan(_settings(), _row())

    assert plan["can_install"] and plan["blocked"] is None
    assert plan["packages"] == ["bash", "openssl"] and plan["security"] == 1 and not plan["restart"]


@pytest.mark.parametrize("settings, row, words", [
    (_settings(apply_on=False), _row(), "turned off"),
    (_settings(role=None), _row(), "isn't set up"),
    (_settings(), _row(packages=()), "up to date"),
    (_settings(), {**_row(), "payload": {**_row()["payload"], "packages": []}}, "run the setup command"),   # old script
    (_settings(), {**_row(reboot=True), "payload": {**_row(reboot=True)["payload"], "boot_id": None}},
     "run the setup command"),            # a restart is coming, but it can't tell when it has happened
    (_settings(), {**_row(), "host": "Home Assistant", "source": "homeassistant"}, "Home Assistant"),
])
def test_plan_says_why_it_cannot_install(settings, row, words):

    plan = jobs.plan(settings, row)

    assert not plan["can_install"] and words in plan["blocked"]


@pytest.mark.parametrize("packages, reboot, why", [
    (("linux-image-6.8.0-50-generic",), False, "new kernel"),
    (("proxmox-kernel-6.17",), False, "new kernel"),
    (("libc6",), False, "system library"),
    (("systemd",), False, "system library"),
    (("bash",), True, "already waiting"),
])
def test_plan_sees_a_restart_coming(packages, reboot, why):

    plan = jobs.plan(_settings(), _row(packages, reboot=reboot))

    assert plan["restart"] and any(why in reason for reason in plan["restart_why"]) and plan["can_install"]
    assert not plan["in_window"] and "next restart window (03:00-05:00)" in plan["notes"][0]


def test_gpu_driver_installs_in_the_window_except_on_a_workstation():

    driver = ("nvidia-driver-595-open", "libnvidia-gl-595")
    server = jobs.plan(_settings(), _row(driver))
    assert server["gpu_driver"] and server["can_install"] and server["in_window"]
    assert "installs in the restart window (03:00-05:00)" in server["notes"][0]

    workstation = jobs.plan(_settings(role="workstation"), _row(driver))
    assert workstation["can_install"] and not workstation["in_window"]
    assert any("GPU" in note for note in workstation["notes"])


def test_an_open_job_blocks_a_second_one(isolated_cwd, temp_db):

    store = jobs.JobStore()
    store.create("media", ["bash"], False, "admin", NOW)

    plan = jobs.plan(_settings(), _row(), store.open_for("media"))

    assert not plan["can_install"] and "already" in plan["blocked"]


# --- jobs


class Machine:
    """lanxang-apply on one machine: answers install / job-status like the real script."""

    def __init__(self, state="running", log="Reading package lists...\n", exit_=None, install_error=None):
        self.state, self.log, self.exit, self.install_error, self.calls = state, log, exit_, install_error, []

    def __call__(self, host, verb, job_id=None, **_):
        self.calls.append((host.name, verb, job_id))
        if verb == "install":
            return (None, self.install_error) if self.install_error else ({"state": "running", "manager": "apt"}, None)
        if self.state == "unreachable":
            return None, "No route to host"
        return {"state": self.state, "exit": self.exit, "log": self.log}, None


@pytest.fixture
def stores(isolated_cwd, temp_db):

    status = UpdateStore()
    status.save("media", "ssh", _row()["payload"], "", NOW - timedelta(hours=1))
    return jobs.JobStore(), status


def _approve(stores, settings=None, now=NOW):

    job, error = jobs.approve(settings or _settings(), "media", "admin", now, *stores)
    assert error is None
    return job


def test_approve_records_the_plan_and_who(stores):

    job = _approve(stores)

    assert job["state"] == "approved" and job["host"] == "media" and job["approved_by"] == "admin"
    assert job["packages"] == ["bash", "openssl"] and job["restart_expected"] is False
    assert job["id"].startswith("j-202612081400-") and len(job["id"]) <= 40

    again, error = jobs.approve(_settings(), "media", "admin", NOW, *stores)
    assert again is None and "already" in error


def test_full_run_install_to_done(stores):

    job_store, status = stores
    job = _approve(stores)
    machine, sent = Machine(), []
    fresh = {**_row(packages=())["payload"], "pending": 0, "security": 0}

    def step(at):
        return jobs.tick(_settings(), at, job_store, status, call=machine, check=lambda host: (fresh, None),
                         send=sent.append)

    step(NOW)
    assert job_store.get(job["id"])["state"] == "installing" and machine.calls[0] == ("media", "install", job["id"])

    machine.log = "Reading package lists...\nSetting up bash ...\n"
    step(NOW + timedelta(minutes=1))
    current = job_store.get(job["id"])
    assert current["state"] == "installing" and "Setting up bash" in current["log"]

    machine.state, machine.exit = "done", 0
    step(NOW + timedelta(minutes=2))
    current = job_store.get(job["id"])
    assert current["state"] == "done" and current["restart_needed"] is False and current["finished_at"]
    assert status.rows()["media"]["payload"]["pending"] == 0                 # status read again straight after
    assert sent == ["media: 2 updates installed."]

    step(NOW + timedelta(minutes=3))                                         # a finished job is left alone
    assert len(machine.calls) == 3 and len(sent) == 1


@pytest.mark.parametrize("role, state, words", [
    ("server", "waiting_window", "it restarts in the next restart window (03:00-05:00) once it's idle (linux-image-x)."),
    ("workstation", "done", "it needs a restart to finish (linux-image-x)."),
])
def test_done_but_restart_needed(stores, role, state, words):

    job_store, status = stores
    job = _approve(stores, _settings(role=role))
    machine, sent = Machine(state="done", exit_=0), []
    after = {**_row()["payload"], "pending": 0, "reboot_required": True, "reboot_packages": ["linux-image-x"]}

    for minute in (0, 1):
        jobs.tick(_settings(role=role), NOW + timedelta(minutes=minute), job_store, status, call=machine,
                  check=lambda host: (after, None), send=sent.append)

    current = job_store.get(job["id"])
    assert current["state"] == state and current["restart_needed"] is True
    assert sent == [f"media: 2 updates installed - {words}"]
    assert ("media", "restart", None) not in machine.calls                   # 14:00 is outside the window


@pytest.mark.parametrize("machine, words", [
    (Machine(state="failed", exit_=100, log="E: Could not get lock\n"), "exit 100"),
    (Machine(state="lost"), "stopped without finishing"),
    (Machine(state="unknown"), "no record of this job"),
])
def test_install_failures(stores, machine, words):

    job_store, status = stores
    job, sent = _approve(stores), []

    for minute in (0, 1, 3):         # a missing job gets two minutes to appear: it may still be on its way
        jobs.tick(_settings(), NOW + timedelta(minutes=minute), job_store, status, call=machine,
                  check=lambda host: (None, "unused"), send=sent.append)

    current = job_store.get(job["id"])
    assert current["state"] == "failed" and words in current["message"] and len(sent) == 1 and words in sent[0]


def test_the_job_is_taken_before_the_install_is_sent(stores):
    """The page and lanxang-scan move the same job: the second one must find it taken."""

    job_store, status = stores
    job, installs = _approve(stores), []

    def call(host, verb, job_id=None):
        if verb != "install":
            return {"state": "unknown"}, None
        installs.append(job_id)
        jobs.advance(_settings(), job, NOW, job_store, status, call=call, check=None)       # the other mover, now
        jobs.tick(_settings(), NOW, job_store, status, call=call, check=None)
        return {"state": "running"}, None

    jobs.tick(_settings(), NOW, job_store, status, call=call, check=None)

    assert installs == [job["id"]] and job_store.get(job["id"])["state"] == "installing"


@pytest.mark.parametrize("error", ["no answer within 60 s", "already has a job with that id (job-exists)"])
def test_an_install_that_may_have_started_is_followed(stores, error):

    job_store, status = stores
    job, sent = _approve(stores), []
    machine = Machine(install_error=error)

    jobs.tick(_settings(), NOW, job_store, status, call=machine, send=sent.append)
    assert job_store.get(job["id"])["state"] == "installing" and sent == []

    machine.state, machine.exit = "done", 0
    jobs.tick(_settings(), NOW + timedelta(minutes=1), job_store, status, call=machine,
              check=lambda host: (_row(packages=())["payload"], None), send=sent.append)
    assert job_store.get(job["id"])["state"] == "done"


def test_could_not_start_means_nothing_ran(stores):

    job_store, status = stores
    job = _approve(stores)

    jobs.tick(_settings(), NOW, job_store, status, call=Machine(install_error="No route to host"))

    current = job_store.get(job["id"])
    assert current["state"] == "failed" and "nothing was installed" in current["message"]


def test_unreachable_while_installing_waits_then_times_out(stores):

    job_store, status = stores
    job = _approve(stores)
    machine = Machine()
    jobs.tick(_settings(), NOW, job_store, status, call=machine)
    machine.state = "unreachable"

    jobs.tick(_settings(), NOW + timedelta(minutes=5), job_store, status, call=machine)
    assert job_store.get(job["id"])["state"] == "installing"

    jobs.tick(_settings(), NOW + timedelta(minutes=61), job_store, status, call=machine, send=lambda text: None)
    current = job_store.get(job["id"])
    assert current["state"] == "failed" and "60 minutes" in current["message"]


def test_turned_off_before_it_started(stores):

    job_store, status = stores
    job = _approve(stores)
    machine = Machine()

    jobs.tick(_settings(apply_on=False), NOW, job_store, status, call=machine, send=lambda text: None)

    assert job_store.get(job["id"])["state"] == "failed" and machine.calls == []


def test_cancel_only_before_it_starts(stores):

    job_store, status = stores
    job = _approve(stores)
    assert jobs.cancel(job_store, job["id"], NOW) == (True, None)
    assert job_store.get(job["id"])["state"] == "cancelled"

    job = _approve(stores)
    jobs.tick(_settings(), NOW, job_store, status, call=Machine())
    ok, error = jobs.cancel(job_store, job["id"], NOW)
    assert not ok and "already installing" in error
    assert jobs.cancel(job_store, "j-nope", NOW)[0] is False


def test_a_move_happens_once(stores):

    job_store, _ = stores
    job = _approve(stores)

    assert job_store.move(job["id"], ("approved",), NOW, state="installing")
    assert not job_store.move(job["id"], ("approved",), NOW, state="installing")     # someone else got there first


def test_listing_newest_first(stores):

    job_store, _ = stores
    first = _approve(stores)
    jobs.cancel(job_store, first["id"], NOW)
    second = _approve(stores, now=NOW + timedelta(minutes=5))

    assert [j["id"] for j in job_store.recent()] == [second["id"], first["id"]]
    assert job_store.open_for("media")["id"] == second["id"]


# --- Servers > Updates: buttons and routes


def test_page_shows_install_and_the_plan(stores):

    from lanxang.updates import overview
    from lanxang.web.updates_page import render_updates_page

    settings = _settings()
    html = render_updates_page(settings, overview(settings, NOW), [], NOW)

    assert 'data-show="plan-0"' in html and ">Install updates</button>" in html
    assert "Install 2 updates on media?" in html and "1 security fix among them." in html
    assert 'data-approve="media"' in html and "keeps your own config files" in html and "Needs a restart" not in html

    html = render_updates_page(_settings(role=None), overview(_settings(role=None), NOW), [], NOW)
    assert 'data-approve=' not in html and "Set up installs" in html


def test_page_gpu_driver_plan_says_it_waits_for_the_window(stores):

    from lanxang.updates import overview
    from lanxang.web.updates_page import render_updates_page

    _, status = stores
    status.save("media", "ssh", _row(("nvidia-driver-595-open",))["payload"], "", NOW)
    html = render_updates_page(_settings(), overview(_settings(), NOW), [], NOW)

    assert 'data-approve="media"' in html and "installs in the restart window (03:00-05:00)" in html


def test_routes_install_follow_and_cancel(stores, monkeypatch):

    from lanxang.updates import apply
    from lanxang.web import api

    machine = Machine()
    monkeypatch.setattr(apply, "call", machine)
    monkeypatch.setattr("lanxang.web.updates_page.load_config", lambda: _settings())
    monkeypatch.setattr("lanxang.web.api.load_config", lambda: _settings(), raising=False)

    status, data = api.handle("POST", "/api/updates/install", {"host": "media"}, user="alex")
    assert status == 200 and data["state"] == "installing" and machine.calls[0][1] == "install"
    job = jobs.JobStore().get(data["id"])
    assert job["approved_by"] == "alex"

    status, again = api.handle("POST", "/api/updates/install", {"host": "media"}, user="alex")
    assert status == 400 and "already" in again["error"]

    machine.log = "Unpacking bash ...\n"
    status, live = api.handle("GET", f"/api/updates/job?id={data['id']}")
    assert status == 200 and live["state"] == "installing" and "Unpacking bash" in live["log"]
    assert isinstance(live["approved_at"], str)

    status, refused = api.handle("POST", "/api/updates/cancel", {"id": data["id"]})
    assert status == 400 and "never stopped half-way" in refused["error"]
    assert api.handle("GET", "/api/updates/job?id=j-nope")[0] == 404


def test_route_install_that_cannot_start(stores, monkeypatch):

    from lanxang.updates import apply
    from lanxang.web import api

    monkeypatch.setattr(apply, "call", Machine(install_error="No route to host"))
    monkeypatch.setattr("lanxang.web.updates_page.load_config", lambda: _settings())
    monkeypatch.setattr("lanxang.updates.jobs._tell", lambda *args: None)

    status, data = api.handle("POST", "/api/updates/install", {"host": "media"})
    assert status == 400 and "nothing was installed" in data["error"]
