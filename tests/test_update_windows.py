"""Installing updates, part 3: restart windows, "is it idle?", the restart itself, coming back, and the pause rule."""

from datetime import datetime, timedelta

import pytest

from lanxang.config.models import ApplyConfig, ApplyHost, LanxangConfig, UpdateHost, UpdatesConfig, UptimeCheck
from lanxang.updates import UpdateStore, jobs
from tests.test_update_jobs import Machine, _row

NOW = datetime(2026, 12, 8, 14, 0)              # afternoon, UTC: the default window 03:00-05:00 is closed
NIGHT = datetime(2026, 12, 9, 3, 0)             # the window just opened
SNAP = {"containers": ["jellyfin", "sonarr"], "guests": [], "failed_units": [], "mounts": ["/", "/srv"],
        "degraded": [], "pools": [], "gpus": 1}


def _settings(*machines, apply_on=True, window="03:00-05:00", tz=""):
    """machines: (name, role[, idle rules]); default one server called media."""

    settings = LanxangConfig()
    settings.notify.timezone = tz
    settings.updates = UpdatesConfig(enabled=True, apply=ApplyConfig(enabled=apply_on, window=window), hosts=[
        UpdateHost(name=m[0], host=f"192.0.2.{10 + i}", apply=ApplyHost(role=m[1], idle=list(m[2:3] and m[2])))
        for i, m in enumerate(machines or [("media", "server")])])
    return settings


class Box(Machine):
    """lanxang-apply plus the status script on one or more machines: busy, restart, and a boot id that changes
    when a restart has really happened."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.busy, self.boot, self.restart_error, self.down = {}, {}, None, set()
        self.snap, self.kernel = {}, {}                  # host -> lanxang-apply snapshot (or an error), kernel

    def snapshot(self, host):
        snap = self.snap.get(host.name, SNAP)
        return (None, snap) if isinstance(snap, str) else (snap, None)

    def __call__(self, host, verb, job_id=None, **kwargs):
        if verb == "busy":
            self.calls.append((host.name, verb, job_id))
            return {"busy": self.busy.get(host.name, [])}, None
        if verb == "snapshot":
            self.calls.append((host.name, verb, job_id))
            return self.snapshot(host)
        if verb == "restart":
            self.calls.append((host.name, verb, job_id))
            return (None, self.restart_error) if self.restart_error else ({"state": "restarting"}, None)
        return super().__call__(host, verb, job_id, **kwargs)

    def check(self, host):
        if host.name in self.down:
            return None, "No route to host"
        running, newest = self.kernel.get(host.name, ("6.8.0-51", "6.8.0-51"))
        return {**_row(())["payload"], "pending": 0, "boot_id": self.boot.get(host.name, "boot-1"),
                "running_kernel": running, "newest_kernel": newest}, None

    def restarts(self):
        return [c[0] for c in self.calls if c[1] == "restart"]


@pytest.fixture
def stores(isolated_cwd, temp_db):

    return jobs.JobStore(), UpdateStore()


def _waiting(store, host="media", at=NOW, in_window=False):
    """A job for `host` whose install is done and that waits for its window (or, in_window, hasn't installed)."""

    job = store.create(host, ["linux-image-x"], True, "admin", at, in_window=in_window)
    store.move(job["id"], ("approved",), at, state="waiting_window", restart_needed=not in_window)
    return job["id"]


def _tick(settings, at, stores, box, sent=None, rules=None):

    return jobs.tick(settings, at, *stores, call=box, check=box.check, send=(sent.append if sent is not None else
                                                                             lambda text: None), rules=rules)


# --- window maths


@pytest.mark.parametrize("window, tz, at, start", [
    ("03:00-05:00", "", datetime(2026, 12, 9, 3, 30), datetime(2026, 12, 9, 3, 0)),
    ("03:00-05:00", "", datetime(2026, 12, 9, 4, 59), datetime(2026, 12, 9, 3, 0)),
    ("03:00-05:00", "", datetime(2026, 12, 9, 5, 0), None),
    ("03:00-05:00", "", datetime(2026, 12, 9, 2, 59), None),
    ("23:00-02:00", "", datetime(2026, 12, 8, 23, 30), datetime(2026, 12, 8, 23, 0)),        # overnight
    ("23:00-02:00", "", datetime(2026, 12, 9, 1, 0), datetime(2026, 12, 8, 23, 0)),          # ...after midnight
    ("23:00-02:00", "", datetime(2026, 12, 9, 2, 0), None),
    ("03:00-05:00", "America/Detroit", datetime(2026, 12, 9, 8, 30), datetime(2026, 12, 9, 8, 0)),   # EST
    ("03:00-05:00", "America/Detroit", datetime(2026, 12, 9, 3, 30), None),                  # 22:30 there
    ("03:00-05:00", "America/Detroit", datetime(2026, 7, 9, 7, 30), datetime(2026, 7, 9, 7, 0)),     # EDT
    ("02:00-04:00", "America/Detroit", datetime(2026, 3, 8, 7, 30), datetime(2026, 3, 8, 7, 0)),     # spring forward
    ("01:00-03:00", "America/Detroit", datetime(2026, 11, 1, 6, 30), datetime(2026, 11, 1, 5, 0)),   # fall back
])
def test_window_start(window, tz, at, start):

    assert jobs.window_start(window, tz, at) == start


# --- waiting, idle checks, the restart and coming back


def test_restart_in_the_window_when_idle_then_back(stores):

    store, _ = stores
    job_id, box, sent = _waiting(store), Box(), []

    _tick(_settings(), NOW, stores, box, sent)                      # afternoon: nothing is asked or sent
    assert box.calls == [] and store.get(job_id)["state"] == "waiting_window"

    _tick(_settings(), NIGHT, stores, box, sent)
    job = store.get(job_id)
    assert box.calls == [("media", "busy", None), ("media", "snapshot", None), ("media", "restart", None)]
    assert job["state"] == "restarting" and job["snapshot"] == {"boot_id": "boot-1", "before": SNAP}
    assert job["restart_at"] == NIGHT

    _tick(_settings(), NIGHT + timedelta(minutes=1), stores, box, sent)      # still the old boot: not back yet
    assert store.get(job_id)["state"] == "restarting"

    box.boot["media"] = "boot-2"
    _tick(_settings(), NIGHT + timedelta(minutes=4), stores, box, sent)
    job = store.get(job_id)
    assert job["state"] == "done" and job["restart_needed"] is False and job["finished_at"]
    assert sent == ["media: 1 update installed, restarted at 03:00 and it's back. Everything is as before "
                    "(2 containers, 1 GPU; disks and services checked)."]


def test_busy_waits_and_asks_again_every_five_minutes(stores):

    store, _ = stores
    job_id, box = _waiting(store), Box()
    box.busy["media"] = ["installing (apt-get)", "GPU busy (87 %)"]

    _tick(_settings(), NIGHT, stores, box)
    _tick(_settings(), NIGHT + timedelta(minutes=2), stores, box)              # too soon to ask again
    job = store.get(job_id)
    assert job["state"] == "waiting_window" and job["waiting"] == "installing (apt-get); GPU busy (87 %)"
    assert box.calls == [("media", "busy", None)]

    box.busy["media"] = []
    _tick(_settings(), NIGHT + timedelta(minutes=5), stores, box)
    assert box.restarts() == ["media"]


def test_missed_windows_are_counted_and_told_once(stores):

    store, _ = stores
    job_id, box, sent = _waiting(store), Box(), []
    box.busy["media"] = ["backup running (borg)"]

    for night in range(4):
        _tick(_settings(), NIGHT + timedelta(days=night), stores, box, sent)          # in the window: busy
        _tick(_settings(), NIGHT + timedelta(days=night, hours=3), stores, box, sent)  # 06:00: it closed

    job = store.get(job_id)
    assert job["missed_nights"] == 4 and job["state"] == "waiting_window" and box.restarts() == []
    assert sent == ["media: 3 restart windows passed without a safe moment to restart "
                    "(last check: backup running (borg)). It keeps waiting; restart it yourself if you'd rather."]


def test_not_back_in_time_needs_attention_and_pauses_every_restart(stores):

    store, _ = stores
    settings = _settings(("media", "server"), ("nas", "server"))
    first, box, sent = _waiting(store, "media"), Box(), []
    second = _waiting(store, "nas", at=NOW + timedelta(minutes=1))

    _tick(settings, NIGHT, stores, box, sent)
    assert box.restarts() == ["media"]                                         # one machine at a time
    assert store.get(second)["waiting"] == "media is restarting first"

    box.down.add("media")
    _tick(settings, NIGHT + timedelta(minutes=17), stores, box, sent)
    assert store.get(first)["state"] == "needs_attention" and box.restarts() == ["media"]
    assert sent[-1].startswith("media: didn't answer within 15 minutes of the restart at 03:00.")
    assert store.get(second)["waiting"] == "paused: media needs attention"

    _tick(settings, NIGHT + timedelta(minutes=30), stores, box, sent)
    assert box.restarts() == ["media"]                                         # the pause holds

    plan = jobs.plan(settings, {**_row(), "host": "media"}, store.open_for("media"))
    assert "needs attention" in plan["blocked"]

    assert jobs.resolve(store, first, "alex", NIGHT + timedelta(minutes=31)) == (True, None)
    assert "Marked resolved by alex." in store.get(first)["message"] and store.get(first)["state"] == "done"
    _tick(settings, NIGHT + timedelta(minutes=32), stores, box, sent)
    assert box.restarts() == ["media", "nas"]
    assert jobs.resolve(store, first, "alex", NIGHT)[0] is False


def test_the_lanxang_host_goes_last(stores):

    store, _ = stores
    settings = _settings(("lanxang", "lanxang-host"), ("media", "server"))
    _waiting(store, "lanxang")                                                 # approved first, still goes last
    _waiting(store, "media", at=NOW + timedelta(minutes=1))

    _tick(settings, NIGHT, stores, Box())
    assert [j["host"] for j in store.open() if j["state"] == "restarting"] == ["media"]


def test_the_lanxang_host_waits_while_another_machine_is_busy(stores):

    store, _ = stores
    settings = _settings(("lanxang", "lanxang-host"), ("media", "server"))
    own, other, box = _waiting(store, "lanxang"), _waiting(store, "media"), Box()
    box.busy["media"] = ["1 Jellyfin stream playing"]

    _tick(settings, NIGHT, stores, box)
    assert box.restarts() == [] and store.get(own)["waiting"] == "waiting for media to restart first"

    box.busy["media"] = []
    _tick(settings, NIGHT + timedelta(minutes=5), stores, box)
    assert box.restarts() == ["media"] and store.get(other)["state"] == "restarting"


def test_the_lanxang_host_picks_its_job_up_after_its_own_restart(stores):

    store, status = stores
    settings = _settings(("lanxang", "lanxang-host"))
    job_id, box = _waiting(store, "lanxang"), Box()
    _tick(settings, NIGHT, stores, box)
    assert store.get(job_id)["state"] == "restarting"

    box.boot["lanxang"] = "boot-2"                       # Lanxang itself was down; a fresh process picks it up
    jobs.tick(settings, NIGHT + timedelta(minutes=6), jobs.JobStore(), UpdateStore(), call=box, check=box.check,
              send=lambda text: None)
    assert store.get(job_id)["state"] == "done"
    assert status.rows()["lanxang"]["payload"]["boot_id"] == "boot-2"


def test_restart_needs_a_boot_id_to_go(stores):

    store, _ = stores
    job_id, box = _waiting(store), Box()
    box.down.add("media")

    _tick(_settings(), NIGHT, stores, box)

    job = store.get(job_id)
    assert job["state"] == "waiting_window" and box.restarts() == [] and "couldn't read its status" in job["waiting"]


def test_gpu_driver_installs_in_the_window_then_restarts_straight_away(stores):

    store, status = stores
    status.save("media", "ssh", _row(("nvidia-driver-595-open",))["payload"], "", NOW)
    job, error = jobs.approve(_settings(), "media", "admin", NOW, *stores)
    assert error is None and job["in_window"]
    box = Box()

    _tick(_settings(), NOW, stores, box)
    assert store.get(job["id"])["state"] == "waiting_window" and box.calls == []        # nothing installs by day

    _tick(_settings(), NIGHT, stores, box)
    assert store.get(job["id"])["state"] == "installing" and box.calls[-1] == ("media", "install", job["id"])

    box.state, box.exit = "done", 0
    _tick(_settings(), NIGHT + timedelta(minutes=20), stores, box)
    assert store.get(job["id"])["state"] == "restarting" and box.restarts() == ["media"]


def test_cancel_while_waiting(stores):

    store, _ = stores
    installed, not_yet = _waiting(store), _waiting(store, at=NOW + timedelta(minutes=1), in_window=True)

    assert jobs.cancel(store, installed, NOW) == (True, None)
    assert "the updates are installed" in store.get(installed)["message"] and store.get(installed)["restart_needed"]
    assert jobs.cancel(store, not_yet, NOW) == (True, None)
    assert store.get(not_yet)["message"] == "Cancelled before it started."

    job_id = _waiting(store, at=NOW + timedelta(minutes=2))
    _tick(_settings(), NIGHT, stores, Box())
    assert jobs.cancel(store, job_id, NIGHT) == (False, "The restart was already sent.")


def test_turned_off_while_waiting(stores):

    store, _ = stores
    job_id, box = _waiting(store), Box()

    _tick(_settings(apply_on=False), NIGHT, stores, box)

    job = store.get(job_id)
    assert job["state"] == "cancelled" and "restart it when it suits you" in job["message"] and box.calls == []


# --- the Lanxang-side idle rules


def test_lanxang_side_rules_hold_the_restart(stores):

    store, _ = stores
    settings = _settings(("media", "server", ["jellyfin_streams"]))
    job_id, box = _waiting(store), Box()

    _tick(settings, NIGHT, stores, box, rules={"jellyfin_streams": lambda s, h: ["1 Jellyfin stream playing"]})

    assert store.get(job_id)["waiting"] == "1 Jellyfin stream playing" and box.restarts() == []


def test_jellyfin_rule(monkeypatch):

    from lanxang import jellyfin

    settings = _settings(("media", "server", ["jellyfin_streams"]))
    host = settings.updates.hosts[0]
    assert "isn't connected" in jobs._jellyfin_streams(settings, host)[0]

    settings.jellyfin.enabled = True
    monkeypatch.setattr(jellyfin, "get_sessions", lambda config, active_minutes: {"sessions": [
        {"now_playing": "A film"}, {"now_playing": None}, {"now_playing": "A show"}]})
    assert jobs._jellyfin_streams(settings, host) == ["2 Jellyfin streams playing"]

    monkeypatch.setattr(jellyfin, "get_sessions", lambda config, active_minutes: {"sessions": []})
    assert jobs._jellyfin_streams(settings, host) == []

    def broken(config, active_minutes):
        raise ConnectionError("refused")
    monkeypatch.setattr(jellyfin, "get_sessions", broken)
    assert jobs._jellyfin_streams(settings, host) == ["Jellyfin didn't answer (ConnectionError)"]


def test_uptime_rule(isolated_cwd, temp_db):

    from lanxang.monitoring.uptime import UptimeStore

    settings = _settings(("media", "server", ["uptime_green"]))
    settings.uptime.checks = [UptimeCheck(name="Jellyfin", target="http://192.0.2.10:8096/health"),
                              UptimeCheck(name="SSH", target="192.0.2.10:22"),
                              UptimeCheck(name="Elsewhere", target="192.0.2.99:22")]
    uptime = UptimeStore()
    uptime.save({"Jellyfin": (True, 12, ""), "SSH": (False, None, "refused"), "Elsewhere": (False, None, "")}, NOW)

    assert jobs._uptime_green(settings, settings.updates.hosts[0], uptime) == ["uptime check SSH is down"]


# --- Servers > Updates


def test_page_shows_waiting_and_needs_attention(stores):

    from lanxang.updates import overview
    from lanxang.web.updates_page import render_updates_page

    store, status = stores
    settings = _settings(("media", "server"), ("nas", "server"))
    for name in ("media", "nas"):
        status.save(name, "ssh", _row()["payload"], "", NOW)
    waiting = _waiting(store, "media")
    store.move(waiting, ("waiting_window",), NIGHT, checked_at=NIGHT, waiting="GPU busy (87 %)", missed_nights=1,
               message="1 update installed - it restarts in the next restart window (03:00-05:00) once it's idle.")
    broken = store.create("nas", ["linux-image-x"], True, "admin", NOW)["id"]
    store.move(broken, ("approved",), NIGHT, state="needs_attention", message="didn't answer within 15 minutes.")

    html = render_updates_page(settings, overview(settings, NIGHT), store.recent(), NIGHT + timedelta(minutes=1))

    assert "Waiting for its window" in html and "Last check: GPU busy (87 %)." in html
    assert f'data-cancel="{waiting}">Cancel the restart</button>' in html and "Windows missed so far: 1." in html
    assert f'data-resolve="{broken}">Mark resolved</button>' in html and "Needs attention" in html
    assert f'data-follow="{waiting}"' not in html                           # waiting isn't polled every 4 s
    assert "Mark resolved</b>" in html                                       # How installing works says how
    assert "Restarts paused" in html and html.count(f'data-resolve="{broken}"') == 2     # the card and the table


def test_resolve_route(stores, monkeypatch):

    from lanxang.web import api

    store, _ = stores
    job_id = store.create("media", [], True, "admin", NOW)["id"]
    store.move(job_id, ("approved",), NOW, state="needs_attention", message="didn't answer.")

    status, data = api.handle("POST", "/api/updates/resolve", {"id": job_id}, user="alex")
    assert status == 200 and store.get(job_id)["state"] == "done"
    assert "Marked resolved by alex." in store.get(job_id)["message"]
    assert api.handle("POST", "/api/updates/resolve", {"id": job_id})[0] == 400


def test_gpu_driver_installed_but_status_unreadable_waits_without_blocking(stores):

    store, status = stores
    status.save("media", "ssh", _row(("nvidia-driver-595-open",))["payload"], "", NOW)
    job, _ = jobs.approve(_settings(), "media", "admin", NOW, *stores)
    box = Box()
    _tick(_settings(), NIGHT, stores, box)
    box.state, box.exit = "done", 0
    box.down.add("media")

    _tick(_settings(), NIGHT + timedelta(minutes=20), stores, box)

    current = store.get(job["id"])
    assert current["state"] == "waiting_window" and not current["in_window"] and current["restart_needed"]
    assert box.restarts() == []


# --- part 4: everything that ran before the restart runs again


def _restarted(stores, box, settings=None):
    """A job restarted at NIGHT whose machine now answers with a new boot id."""

    store, _ = stores
    job_id = _waiting(store)
    _tick(settings or _settings(), NIGHT, stores, box)
    assert store.get(job_id)["state"] == "restarting"
    box.boot["media"] = "boot-2"
    return job_id


def test_back_but_a_container_is_still_starting_then_it_runs(stores):

    store, _ = stores
    box = Box()
    job_id = _restarted(stores, box)
    box.snap["media"] = {**SNAP, "containers": ["jellyfin"]}

    _tick(_settings(), NIGHT + timedelta(minutes=3), stores, box)
    job = store.get(job_id)
    assert job["state"] == "restarting" and job["message"] == "It's back - waiting for: containers not running: sonarr."

    box.snap["media"] = SNAP
    _tick(_settings(), NIGHT + timedelta(minutes=5), stores, box)
    assert store.get(job_id)["state"] == "done"


def test_still_not_all_back_after_ten_minutes_needs_attention_and_pauses(stores):

    store, _ = stores
    box, sent = Box(), []
    settings = _settings(("media", "server"), ("nas", "server"))
    job_id = _restarted(stores, box, settings)
    other = _waiting(store, "nas", at=NOW + timedelta(minutes=1))
    box.snap["media"] = {**SNAP, "containers": ["jellyfin"], "mounts": ["/"], "failed_units": ["zfs-mount.service"],
                         "pools": ["tank DEGRADED"], "gpus": 0}

    _tick(settings, NIGHT + timedelta(minutes=3), stores, box, sent)          # back at 03:03
    _tick(settings, NIGHT + timedelta(minutes=12), stores, box, sent)
    assert store.get(job_id)["state"] == "restarting"
    _tick(settings, NIGHT + timedelta(minutes=13), stores, box, sent)

    job = store.get(job_id)
    assert job["state"] == "needs_attention" and job["restart_needed"] is False
    assert sent[-1] == ("media: 1 update installed, restarted at 03:00; it's back, but after 10 minutes: containers "
                        "not running: sonarr; not mounted: /srv; services failed: zfs-mount.service; ZFS pool not "
                        "healthy: tank DEGRADED; GPUs: 0 of 1 found. Lanxang won't restart any other machine until "
                        "you mark this resolved on Servers > Updates.")
    assert store.get(other)["waiting"] == "paused: media needs attention"


def test_the_new_kernel_and_uptime_checks_count(stores):

    store, _ = stores
    box = Box()
    settings = _settings()
    settings.uptime.checks = [UptimeCheck(name="web", target="http://192.0.2.10/")]
    job_id = _restarted(stores, box, settings)
    box.kernel["media"] = ("6.8.0-50", "6.8.0-51")
    from lanxang.monitoring.uptime import UptimeStore
    UptimeStore().save({"web": (False, None, "connection refused")}, NIGHT + timedelta(minutes=2))

    _tick(settings, NIGHT + timedelta(minutes=3), stores, box)

    assert store.get(job_id)["message"] == ("It's back - waiting for: still on kernel 6.8.0-50 (6.8.0-51 is "
                                            "installed); uptime check web is down.")


def test_an_older_install_script_is_checked_by_its_answer_only(stores):

    store, _ = stores
    box = Box()
    box.snap["media"] = "refused the request (unknown-verb)"
    job_id = _restarted(stores, box)
    assert store.get(job_id)["snapshot"]["before"] is None

    _tick(_settings(), NIGHT + timedelta(minutes=3), stores, box)

    job = store.get(job_id)
    assert job["state"] == "done" and "Only its answer was checked - set it up again" in job["message"]


def test_back_then_silent_past_the_settle_time(stores):

    store, _ = stores
    box = Box()
    job_id = _restarted(stores, box)
    box.snap["media"] = {**SNAP, "containers": []}
    _tick(_settings(), NIGHT + timedelta(minutes=3), stores, box)

    box.down.add("media")
    _tick(_settings(), NIGHT + timedelta(minutes=8), stores, box)
    assert store.get(job_id)["state"] == "restarting"
    _tick(_settings(), NIGHT + timedelta(minutes=14), stores, box)
    assert "then stopped answering" in store.get(job_id)["message"]
    assert store.get(job_id)["state"] == "needs_attention"


def test_differences():

    before = {**SNAP, "guests": ["vm 100", "ct 120"], "failed_units": ["old.service"], "gpus": 2}
    assert jobs.differences(before, before) == []
    assert jobs.differences(before, {**before, "failed_units": []}) == []            # fewer failures is fine
    assert jobs.differences(before, {**before, "guests": ["ct 120"], "gpus": None}) == [
        "guests not running: vm 100", "GPUs: 0 of 2 found"]
    many = {"containers": [f"c{i}" for i in range(8)]}
    assert jobs.differences(many, {}) == ["containers not running: c0, c1, c2, c3, c4 and 3 more"]


# --- Restart all now: the window opens early for the machines already waiting, the same rules apply


def test_restart_now_opens_the_window_early_one_at_a_time(stores):

    store, _ = stores
    settings = _settings(("lanxang", "lanxang-host"), ("media", "server"))
    host_job, media = _waiting(store, "lanxang"), _waiting(store, "media", at=NOW + timedelta(minutes=1))
    box = Box()

    _tick(settings, NOW, stores, box)                                   # afternoon: nothing happens by itself
    assert box.restarts() == []

    assert jobs.restart_now(settings, store, NOW, "alex") == (2, None)
    assert "Restart now asked by alex at 14:00." in store.get(media)["message"]
    _tick(settings, NOW + timedelta(minutes=1), stores, box)
    assert box.restarts() == ["media"]                                  # the Lanxang host still goes last

    box.boot["media"] = "boot-2"
    _tick(settings, NOW + timedelta(minutes=3), stores, box)
    assert store.get(media)["state"] == "done" and box.restarts() == ["media", "lanxang"]
    assert store.get(host_job)["state"] == "restarting"


def test_restart_now_still_waits_for_idle_and_runs_out_without_a_missed_night(stores):

    store, _ = stores
    job_id, box = _waiting(store), Box()
    box.busy["media"] = ["GPU busy (87 %)"]

    jobs.restart_now(_settings(), store, NOW, "alex")
    _tick(_settings(), NOW, stores, box)
    assert box.restarts() == [] and store.get(job_id)["waiting"] == "GPU busy (87 %)"

    _tick(_settings(), NOW + timedelta(hours=2), stores, box)          # ran out: back to the night window
    job = store.get(job_id)
    assert job["state"] == "waiting_window" and job["missed_nights"] == 0 and job["window_start"] is None

    box.busy["media"] = []
    _tick(_settings(), NIGHT, stores, box)
    assert box.restarts() == ["media"]


def test_restart_now_refused_while_paused_restarting_or_nothing_waits(stores):

    store, _ = stores
    settings = _settings(("media", "server"), ("nas", "server"))
    assert jobs.restart_now(settings, store, NOW) == (0, "No machine is waiting for a restart.")
    waiting = _waiting(store, "media")
    broken = store.create("nas", [], True, "admin", NOW)["id"]
    store.move(broken, ("approved",), NOW, state="needs_attention")
    count, error = jobs.restart_now(settings, store, NOW)
    assert count == 0 and "nas needs attention" in error and store.get(waiting)["restart_now_at"] is None
    store.move(broken, ("needs_attention",), NOW, state="restarting")
    assert "nas is restarting right now" in jobs.restart_now(settings, store, NOW)[1]
    assert jobs.restart_now(_settings(apply_on=False), store, NOW)[1] == "Installing updates from here is off."


def test_readiness_asks_each_waiting_machine_and_changes_nothing(stores):

    store, _ = stores
    settings = _settings(("media", "server"), ("nas", "server"))
    media, nas = _waiting(store, "media"), _waiting(store, "nas")
    box = Box()
    box.busy["nas"] = ["backup running (borg)"]

    held, machines = jobs.readiness(settings, store, call=box)
    assert held == "" and machines == [{"host": "media", "reasons": []},
                                       {"host": "nas", "reasons": ["backup running (borg)"]}]
    assert box.restarts() == [] and store.get(media)["checked_at"] is None and store.get(nas)["waiting"] == ""


def test_page_restarts_box_and_routes(stores, monkeypatch):

    from lanxang.updates import overview
    from lanxang.web import api, updates_page
    from lanxang.web.updates_page import render_updates_page

    store, status = stores
    settings = _settings(("media", "server"), tz="America/Detroit")
    status.save("media", "ssh", _row()["payload"], "", NOW)
    html = render_updates_page(settings, overview(settings, NOW), store.recent(), NOW)
    assert "Restart window 03:00-05:00 (America/Detroit): <b>closed, opens in 18 h 0 min</b>" in html
    assert "No machine is waiting for a restart." in html and 'id="u-ready"' not in html

    job_id = _waiting(store, "media")
    html = render_updates_page(settings, overview(settings, NOW), store.recent(), NOW)
    assert 'data-host="media"' in html and 'id="u-ready"' in html and "Restart all 1 now" in html

    monkeypatch.setattr(updates_page, "load_config", lambda: settings)
    monkeypatch.setattr(jobs, "idle_reasons", lambda *a, **k: [])
    assert api.handle("POST", "/api/updates/ready", {}) == (200, {"held": "", "ready": True,
                                                                  "machines": [{"host": "media", "reasons": []}]})
    assert api.handle("POST", "/api/updates/restart-now", {}, user="alex") == (200, {"ok": True, "count": 1})
    assert store.get(job_id)["restart_now_at"] is not None
    html = render_updates_page(settings, overview(settings, NOW), store.recent(), NOW + timedelta(minutes=1))
    assert "Restart now is on until" in html and 'id="u-ready"' not in html


def test_window_now_open():

    from lanxang.web.updates_page import _window_now

    assert _window_now("03:00-05:00", "", NIGHT) == "open now, until 05:00"
    assert _window_now("03:00-05:00", "", NIGHT - timedelta(minutes=5)) == "closed, opens in 5 min"


def test_restart_now_inside_the_night_window_is_not_a_missed_night(stores):

    store, _ = stores
    job_id, box = _waiting(store), Box()
    box.busy["media"] = ["backup running (borg)"]
    _tick(_settings(), NIGHT, stores, box)
    jobs.restart_now(_settings(), store, NIGHT + timedelta(minutes=10))
    _tick(_settings(), NIGHT + timedelta(minutes=11), stores, box)
    assert store.get(job_id)["missed_nights"] == 0


def test_restart_now_only_the_ready_ones(stores):

    store, _ = stores
    settings = _settings(("media", "server"), ("nas", "server"))
    media, nas = _waiting(store, "media"), _waiting(store, "nas")
    assert jobs.restart_now(settings, store, NOW, "alex", hosts=["nas"]) == (1, None)
    assert store.get(nas)["restart_now_at"] == NOW and store.get(media)["restart_now_at"] is None
    assert jobs.restart_now(settings, store, NOW, hosts=["ghost"]) == (0, "None of those machines is waiting for a restart.")

    box = Box()
    _tick(settings, NOW + timedelta(minutes=1), stores, box)
    assert box.restarts() == ["nas"]                                    # media keeps waiting for the night


def test_page_keeps_the_buttons_while_some_still_wait(stores):

    from lanxang.updates import overview
    from lanxang.web.updates_page import render_updates_page

    store, _ = stores
    settings = _settings(("media", "server"), ("nas", "server"))
    _waiting(store, "media"), _waiting(store, "nas")
    jobs.restart_now(settings, store, NOW, hosts=["nas"])
    html = render_updates_page(settings, overview(settings, NOW), store.recent(), NOW + timedelta(minutes=1))
    assert "Restart now is on until" in html and 'id="u-ready"' in html and 'id="u-now-what"' in html


def _restarting_job(now, state="restarting", host="media"):

    store = jobs.JobStore()
    job = store.create(host, ["linux-image"], True, "me", now)
    store.move(job["id"], ("approved",), now, state=state, restart_at=now)
    return store, job


def test_services_down_during_an_approved_restart_stay_quiet_until_it_should_be_back(temp_db):
    from lanxang.alerts import AlertStore
    from lanxang.monitoring.uptime import UptimeStore, run

    settings, uptime, sent = _settings(), UptimeStore(temp_db), []
    settings.uptime.checks = [UptimeCheck(name="Media", target="http://192.0.2.10:8096/"),
                              UptimeCheck(name="Other", target="192.0.2.99:22")]
    up = {"Media": True, "Other": True}
    names = {c.target: c.name for c in settings.uptime.checks}

    def at(minute):
        run(settings, uptime, NOW + timedelta(minutes=minute), send=sent.append,
            check=lambda target, timeout: (up[names[target]], 5, "" if up[names[target]] else "refused"))
        return [a["title"] for a in AlertStore(temp_db).listing(NOW + timedelta(minutes=minute))["open"]]

    at(0)
    store, job = _restarting_job(NOW + timedelta(minutes=1))
    up["Media"] = False
    at(2), at(3)
    assert at(4) == [] and sent == []
    up["Media"] = True                                        # back while the job still checks it: nothing to say
    assert at(5) == [] and sent == []

    up["Media"] = up["Other"] = False                         # another machine isn't covered
    at(6), at(7)
    assert at(8) == ["Other is down"] and len(sent) == 1

    store.move(job["id"], ("restarting",), NOW, state="needs_attention")      # it didn't come back: listed again
    assert set(at(9)) == {"Other is down", "Media is down"}


def test_a_service_that_failed_before_the_restart_still_counts(temp_db):
    from lanxang.monitoring.uptime import UptimeStore, run

    settings, sent = _settings(), []
    settings.uptime.checks = [UptimeCheck(name="Media", target="192.0.2.10:8096")]
    fail = lambda target, timeout: (False, None, "refused")
    run(settings, UptimeStore(temp_db), NOW, check=fail, send=sent.append)
    _restarting_job(NOW + timedelta(seconds=30))
    for minute in (1, 2, 3):
        run(settings, UptimeStore(temp_db), NOW + timedelta(minutes=minute), check=fail, send=sent.append)
    assert len(sent) == 1 and "Media is down" in sent[0]


def test_links_that_dropped_with_an_approved_restart_are_not_a_cable_problem(temp_db):
    from lanxang.wiring.scan import _without_restarts
    from lanxang.wiring.store import WiringStore

    snapshot = {"nodes": [{"id": "d:1", "name": "Media server", "ip": "192.0.2.10"}, {"id": "d:2", "name": "tv", "ip": ""}],
                "health": [{"kind": "flap", "attached": "Media server"}, {"kind": "speed", "attached": "Media server"},
                           {"kind": "crc", "attached": "Media server"}, {"kind": "flap", "attached": "tv"}, {"kind": "flap"}]}
    kept = lambda scan: [(i["kind"], i.get("attached")) for i in _without_restarts(_settings(), WiringStore(), snapshot, scan)]
    assert len(kept(NOW)) == 5
    _restarting_job(NOW, state="done")
    assert kept(NOW + timedelta(minutes=5)) == [("crc", "Media server"), ("flap", "tv"), ("flap", None)]
    assert len(kept(NOW + timedelta(hours=1))) == 5           # a link that drops later is news again
