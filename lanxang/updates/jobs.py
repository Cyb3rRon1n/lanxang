"""
Installing updates: the plan shown before Approve, and install jobs. A job is approved on the Servers > Updates page,
then lanxang-scan's one-minute loop (`lanxang updates jobs`) and the page itself move it along:

    approved -> installing -> done | waiting_window -> restarting -> done | needs_attention
    approved -> waiting_window -> installing -> restarting ...     (a GPU driver: it installs right before the restart)

plus failed, and cancelled before anything is sent. A restart happens only inside the machine's window (or for
two hours after "Restart all now" on the page), when it is idle (its own `busy` list and the Lanxang-side rules),
one machine at a time, the Lanxang host last, and never while a job needs attention (the pause rule). Each move is a conditional update, so two movers never both act.
"""

import json
import logging
import re
import secrets
from datetime import datetime, time, timedelta, timezone
from urllib.parse import urlsplit

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from lanxang.database import initialize_database
from lanxang.database.engine import engine
from lanxang.database.models import UpdateJobRecord

log = logging.getLogger(__name__)

OPEN = ("approved", "installing", "waiting_window", "restarting", "needs_attention")
CANCELLABLE = ("approved", "waiting_window")             # nothing is running on the machine for these
CHECK_EVERY = timedelta(minutes=5)                       # "is it idle?" asks the machine this often in a window
STARTING = timedelta(minutes=2)     # after sending an install, "no such job" may only mean it hasn't got there yet
# Answers after which the install may be running all the same: job-status tells, so they are never "failed" yet.
MAYBE_STARTED = re.compile(r"job-exists|no answer within|closed|reset by|broken pipe|not responding", re.I)
RESTART_DELAY = timedelta(minutes=1)                     # lanxang-apply restart: shutdown -r +1
NOW_LASTS = timedelta(hours=2)      # "Restart all now" opens each waiting machine's window early for this long
SETTLE = timedelta(minutes=10)      # once it answers, its containers and guests get this long to be running again
# A GPU driver changes its libraries while the old kernel module stays loaded: nothing new starts on the GPU until
# a restart. So it installs only right before one (in the restart window) - or on a workstation, by hand.
RESTART_TO_WORK = ("nvidia-driver-", "nvidia-dkms-", "nvidia-kernel-", "libnvidia-", "nvidia-utils-",
                   "xserver-xorg-video-nvidia", "kmod-nvidia", "akmod-nvidia", "xorg-x11-drv-nvidia")
KERNEL = ("linux-image-", "linux-modules-", "proxmox-kernel-", "pve-kernel-", "kernel", "kernel-core", "kernel-modules")
SYSTEM = ("libc6", "glibc", "systemd", "dbus", "dbus-broker", "linux-firmware", "firmware-")


def _matches(name, prefixes):

    return any(name == p.rstrip("-") or name.startswith(p if p.endswith("-") else p + "-") for p in prefixes)


def window_of(settings, host):
    """The restart window that applies to this updates.hosts machine, like 03:00-05:00."""

    return (host.apply.window if host and host.apply and host.apply.window else "") or settings.updates.apply.window


def window_start(window, tz, now):
    """When the window that is open at `now` (naive UTC) began, as naive UTC - or None when it is closed. Times are
    wall-clock times in tz: 23:00-02:00 runs overnight; on a DST day the window is an hour shorter or longer."""

    from lanxang.alerts.quiet import local

    here = local(now, tz)
    start, end = (time.fromisoformat(part) for part in window.split("-"))
    at = here.time().replace(second=0, microsecond=0, tzinfo=None)
    if start < end:
        inside, day = start <= at < end, here.date()
    else:
        inside, day = at >= start or at < end, here.date() - timedelta(days=0 if at >= start else 1)
    if not inside:
        return None
    begin = datetime.combine(day, start, here.tzinfo)
    return begin.astimezone(timezone.utc).replace(tzinfo=None)


HA_LAST = ("supervisor", "core", "operating_system")    # Home Assistant itself goes after its add-ons, the OS last
HA_TIMEOUT = timedelta(minutes=30)                       # one Home Assistant update, its backup included


def _ha_order(update):

    for rank, part in enumerate(HA_LAST, 1):
        if update.get("entity_id") == f"update.home_assistant_{part}_update":
            return rank
    return 0


def _ha_plan(settings, row, open_job):
    """Install on the Home Assistant row: its update entities that Home Assistant can install, in order."""

    payload = row.get("payload") or {}
    waiting = payload.get("updates") or []
    items = sorted((u for u in waiting if u.get("entity_id") and u.get("can_install")), key=_ha_order)
    notes = []
    if len(items) < len(waiting) and any("entity_id" in u for u in waiting):
        notes.append(f"{len(waiting) - len(items)} more can only be updated in Home Assistant itself (device "
                     "firmware that only reports a version).")
    blocked = None
    if not settings.updates.apply.homeassistant:
        blocked = "Installing Home Assistant's updates from here is off."
    elif open_job:
        blocked = "An install is already approved or running here."
    elif not waiting:
        blocked = "Nothing to install - it's up to date."
    elif not any("entity_id" in u for u in waiting):
        blocked = "Lanxang reads Home Assistant again at the next check - then it can install from here."
    elif not items:
        blocked = "These can only be updated in Home Assistant itself."
    return {"host": row.get("host"), "role": "homeassistant", "packages": [u["title"] for u in items],
            "items": items, "pending": len(items), "security": 0, "restart": False, "restart_why": [],
            "gpu_driver": False, "in_window": False, "window": "", "notes": notes, "blocked": blocked,
            "can_install": blocked is None, "note": "", "allowed": settings.updates.apply.homeassistant}


def plan(settings, row, open_job=None):
    """What Install would do on this Updates row, in plain words: packages, whether a restart follows and why,
    notes, and either can_install or the one reason it can't (blocked)."""

    if row.get("source") == "homeassistant":
        return _ha_plan(settings, row, open_job)
    payload = row.get("payload") or {}
    packages = list(payload.get("packages") or [])
    host = next((h for h in settings.updates.hosts if h.name == row.get("host")), None)
    role = host.apply.role if host and host.apply else None
    window = window_of(settings, host)
    gpu = [p for p in packages if _matches(p, RESTART_TO_WORK)]
    why = []
    if payload.get("reboot_required"):
        why.append("a restart is already waiting from an earlier install")
    if any(_matches(p, KERNEL) for p in packages):
        why.append("a new kernel")
    if any(_matches(p, SYSTEM) for p in packages):
        why.append("a core system library")
    if gpu:
        why.append("the GPU driver")
    in_window = bool(gpu) and role != "workstation"
    notes = []
    if why and role == "workstation":
        notes.append("Lanxang never restarts a workstation: restart it when it suits you"
                     + (" - the GPU won't start new work until then." if gpu else "."))
    elif in_window:
        notes.append(f"It installs in the restart window ({window}), once the machine is idle, and restarts straight "
                     "after - the GPU driver only works after a restart.")
    elif why:
        notes.append(f"Lanxang restarts it in the next restart window ({window}), once the machine is idle.")

    blocked = None
    if not settings.updates.apply.enabled:
        blocked = "Installing updates is turned off - turn it on by giving a machine a role in Setup > Updates."
    elif role is None:
        blocked = "Installing here isn't set up yet."
    elif open_job:
        blocked = ("An earlier job here needs attention - look at it under Recent installs first."
                   if open_job["state"] == "needs_attention" else "An install is already approved or running here.")
    elif not payload.get("pending"):
        blocked = "Nothing to install - it's up to date."
    elif not packages or (why and role != "workstation" and not payload.get("boot_id")):
        # an older status script: it can't say what would be installed, or tell when a restart has happened
        blocked = ("Lanxang can't see enough about this machine yet - run the setup command from Setup > Updates on "
                   "it again (it installs the newer status script).")

    return {"host": row.get("host"), "role": role, "packages": packages, "pending": payload.get("pending") or 0,
            "security": payload.get("security") or 0, "restart": bool(why), "restart_why": why,
            "gpu_driver": bool(gpu), "in_window": in_window, "window": window, "notes": notes, "blocked": blocked,
            "can_install": blocked is None, "note": host.note if host else ""}


class JobStore:

    def __init__(self, engine_=None):
        self.engine = engine_ or engine
        initialize_database(self.engine)

    @staticmethod
    def _dict(r):
        return {"id": r.id, "host": r.host, "kind": r.kind, "state": r.state, "approved_by": r.approved_by,
                "approved_at": r.approved_at, "started_at": r.started_at, "finished_at": r.finished_at,
                "packages": json.loads(r.packages or "[]"), "restart_expected": r.restart_expected,
                "restart_needed": r.restart_needed, "message": r.message, "log": r.log, "updated_at": r.updated_at,
                "in_window": r.in_window, "window_start": r.window_start, "missed_nights": r.missed_nights,
                "checked_at": r.checked_at, "waiting": r.waiting, "snapshot": json.loads(r.snapshot or "{}"),
                "restart_at": r.restart_at, "restart_now_at": r.restart_now_at}

    def create(self, host, packages, restart_expected, approved_by, now, in_window=False, kind="install",
               snapshot=None):

        record = UpdateJobRecord(id=f"j-{now:%Y%m%d%H%M}-{secrets.token_hex(3)}", host=host, state="approved",
                                 kind=kind, approved_by=str(approved_by or "")[:80], approved_at=now,
                                 packages=json.dumps(list(packages)[:300]), restart_expected=bool(restart_expected),
                                 in_window=bool(in_window), snapshot=json.dumps(snapshot or {}), updated_at=now)
        with Session(self.engine) as session:
            session.add(record)
            session.commit()
            return self._dict(record)

    def get(self, job_id):

        with Session(self.engine) as session:
            record = session.get(UpdateJobRecord, str(job_id))
            return self._dict(record) if record else None

    def recent(self, limit=20):

        with Session(self.engine) as session:
            query = select(UpdateJobRecord).order_by(UpdateJobRecord.approved_at.desc()).limit(limit)
            return [self._dict(r) for r in session.scalars(query)]

    def open(self):

        with Session(self.engine) as session:
            query = select(UpdateJobRecord).where(UpdateJobRecord.state.in_(OPEN)).order_by(UpdateJobRecord.approved_at)
            return [self._dict(r) for r in session.scalars(query)]

    def open_for(self, host):

        return next((job for job in reversed(self.open()) if job["host"] == host), None)

    def move(self, job_id, from_states, now, **fields):
        """Change a job only if it is still in one of from_states. True when this call made the change."""

        with Session(self.engine) as session:
            result = session.execute(update(UpdateJobRecord)
                                     .where(UpdateJobRecord.id == job_id, UpdateJobRecord.state.in_(from_states))
                                     .values(updated_at=now, **fields))
            session.commit()
            return result.rowcount == 1


def approve(settings, host_name, approved_by, now, store=None, status_store=None, only=None):
    """(job, None) or (None, why not): checks the plan again against the latest status, then records the job.
    only: on the Home Assistant row, the update entities the owner ticked (None = all of them)."""

    from lanxang.updates import UpdateStore

    store, status_store = store or JobStore(), status_store or UpdateStore()
    row = status_store.rows().get(host_name)
    if row is None:
        return None, f"{host_name} isn't on the Updates list."
    current = plan(settings, row, store.open_for(host_name))
    if not current["can_install"]:
        return None, current["blocked"]
    if current["role"] == "homeassistant":
        items = [u for u in current["items"] if only is None or u["entity_id"] in only]
        if not items:
            return None, "Tick at least one update to install."
        queue = [{key: u[key] for key in ("entity_id", "title", "installed", "latest", "backup")} for u in items]
        return store.create(host_name, [u["title"] for u in items], False, approved_by, now, kind="ha",
                            snapshot={"queue": queue, "at": 0}), None
    return store.create(host_name, current["packages"], current["restart"], approved_by, now,
                        in_window=current["in_window"]), None


def cancel(store, job_id, now):
    """(ok, error). Only before anything is sent: an install that is running is never stopped half-way, and a
    restart that was sent can't be taken back."""

    job = store.get(job_id)
    if job is None:
        return False, "No such job."
    installed = job["state"] == "waiting_window" and not job["in_window"]
    message = ("Restart cancelled - the updates are installed; restart it when it suits you." if installed
               else "Cancelled before it started.")
    if store.move(job_id, CANCELLABLE, now, state="cancelled", finished_at=now, message=message,
                  **({"restart_needed": True} if installed else {})):
        return True, None
    return False, {"installing": "It's already installing - an install is never stopped half-way.",
                   "restarting": "The restart was already sent.",
                   "needs_attention": "It already restarted - mark it resolved instead."}.get(
                       job["state"], f"It has already ended ({job['state']}).")


def resolve(store, job_id, user, now):
    """(ok, error): the owner looked at a job that needs attention. Restarts elsewhere may go ahead again."""

    job = store.get(job_id)
    if job is None or job["state"] != "needs_attention":
        return False, "That job doesn't need attention."
    note = f"{job['message']} Marked resolved by {user or 'someone'}.".strip()
    if store.move(job_id, ("needs_attention",), now, state="done", message=note, finished_at=now):
        return True, None
    return False, "Someone else resolved it first."


def _tell(settings, text, send):

    from lanxang import notify

    if send:
        send(text)
    elif notify.configured(settings.notify):
        notify.send(settings.notify, text)


def _last_lines(log, count=3):

    return " / ".join(line.strip() for line in (log or "").strip().splitlines()[-count:] if line.strip())


def _host(settings, name):

    return next((h for h in settings.updates.hosts if h.name == name), None)


def _when(moment, settings):

    from lanxang.alerts.quiet import local

    return f"{local(moment, settings.notify.timezone):%H:%M}"


def restarts(settings, since, store=None):
    """[(host, restart_at, still restarting)] for the machines Lanxang itself restarted since `since`: what goes down
    with them is expected. A machine that doesn't come back is this module's own alert (needs_attention)."""

    try:
        jobs = (store or JobStore()).recent()
    except Exception as error:                   # not sure = nothing is expected: the alerts go out
        log.warning("couldn't read the restarts: %s", error)
        return []
    hosts = {host.name: host for host in settings.updates.hosts}
    return [(hosts[job["host"]], job["restart_at"], job["state"] == "restarting") for job in jobs
            if job["restart_at"] and job["restart_at"] >= since and job["host"] in hosts]


def _restart(settings, job, host, now, store, *, call, check, from_states):
    """Read the machine once - its boot id, to see the restart happen, and what runs on it (lanxang-apply
    snapshot), to see it all come back - save `restarting`, then send the restart. True when the restart went out.
    An older lanxang-apply without `snapshot` still restarts: it's checked by its boot id only."""

    payload, problem = check(host)
    if not payload or not payload.get("boot_id"):
        store.move(job["id"], from_states, now, checked_at=now,
                   waiting=f"couldn't read its status before the restart: {problem or 'no boot id'}")
        return False
    before, _ = call(host, "snapshot")
    if not store.move(job["id"], from_states, now, state="restarting", restart_at=now, checked_at=now, waiting="",
                      snapshot=json.dumps({"boot_id": payload["boot_id"], "before": before}),
                      message="Restarting..."):
        return False
    _, error = call(host, "restart")
    if error:       # it may or may not have gone out: the boot id tells, and come_back_minutes ends the wait
        store.move(job["id"], ("restarting",), now, message=f"Restarting... (the request answered: {error})")
    return True


def _install(job, host, now, store, *, call, message):
    """Send one install: (True when this call took the job, why it surely didn't start or None). The job is moved to
    `installing` first, so the page and lanxang-scan can't both send it."""

    if not store.move(job["id"], (job["state"],), now, state="installing", started_at=now, message=message):
        return False, None
    _, error = call(host, "install", job["id"])
    if error and MAYBE_STARTED.search(error):
        store.move(job["id"], ("installing",), now, message=f"Installing... (the request answered: {error})")
        return True, None
    return True, error


def advance(settings, job, now, store, status_store, *, call=None, check=None, send=None, ha=None):
    """Move one job one step: start it, follow the install, or see the restarted machine come back. Jobs waiting
    for their window are moved by windows(). Returns the job as it is now."""

    from lanxang.updates import apply
    from lanxang.updates.collect import check_ssh

    call, check = call or apply.call, check or check_ssh
    host = _host(settings, job["host"])
    name = job["host"]

    def finish(state, message, **fields):
        if store.move(job["id"], (job["state"],), now, state=state, message=message,
                      **({} if state == "needs_attention" else {"finished_at": now}), **fields):
            _tell(settings, f"{name}: install failed - {message}" if state == "failed" else f"{name}: {message}", send)

    if job["kind"] == "ha":
        return _advance_ha(settings, job, now, store, status_store, ha=ha, finish=finish)

    if job["state"] == "approved":
        if not settings.updates.apply.enabled or host is None or host.apply is None:
            finish("failed", "installing updates was turned off for it before it started (nothing was installed).")
        elif job["in_window"]:
            store.move(job["id"], ("approved",), now, state="waiting_window",
                       message=f"Waiting for the restart window ({window_of(settings, host)}) - it installs and restarts "
                               "then, once the machine is idle.")
        else:
            _, error = _install(job, host, now, store, call=call, message="Installing...")
            if error:
                job = {**job, "state": "installing"}
                finish("failed", f"couldn't start: {error} (nothing was installed).")
        return store.get(job["id"])

    if job["state"] == "restarting":
        return _come_back(settings, job, host, now, store, status_store, call=call, check=check, finish=finish)

    if job["state"] != "installing":
        return job

    if host is None:
        finish("failed", "the machine was taken off the Updates list while it was installing.")
        return store.get(job["id"])
    timeout = timedelta(minutes=settings.updates.apply.install_timeout_minutes)
    status, error = call(host, "job-status", job["id"])
    if error or status.get("state") == "running":
        if status:
            store.move(job["id"], ("installing",), now, log=status.get("log") or "")
        if now - (job["started_at"] or now) > timeout:
            finish("failed", f"still not finished after {settings.updates.apply.install_timeout_minutes} minutes"
                             + (f" ({error})" if error else " - it keeps going on the machine; check it there") + ".")
        elif error:
            store.move(job["id"], ("installing",), now, message=f"Installing... (can't reach it right now: {error})")
        return store.get(job["id"])

    log = status.get("log") or ""
    state = status.get("state")
    if state in ("unknown", "lost") and now - (job["started_at"] or now) < STARTING:
        return job                                  # the other mover is still sending it
    count = len(job["packages"])
    installed = f"{count} update{'s' if count != 1 else ''} installed"
    if state == "done" and job["in_window"]:        # the GPU driver: restart straight away, the window was checked
        store.move(job["id"], ("installing",), now, log=log, restart_needed=True, message=f"{installed}.")
        if not _restart(settings, store.get(job["id"]), host, now, store, call=call, check=check,
                        from_states=("installing",)):       # wait like any other restart, without holding the line
            store.move(job["id"], ("installing",), now, state="waiting_window", in_window=False,
                       message=f"{installed} - it restarts in a restart window once Lanxang can read its status.")
    elif state == "done":
        payload, problem = check(host)                     # what the machine says now
        if payload:
            status_store.save(name, "ssh", payload, None, now)
        restart = bool(payload and payload.get("reboot_required"))
        why = ", ".join((payload or {}).get("reboot_packages") or [])
        unread = f" (Couldn't read its status afterwards: {problem}.)" if problem and not payload else ""
        if restart and host.apply and host.apply.role != "workstation":
            message = (f"{installed} - it restarts in the next restart window ({window_of(settings, host)}) once "
                       f"it's idle{f' ({why})' if why else ''}.")
            if store.move(job["id"], ("installing",), now, state="waiting_window", log=log, restart_needed=True,
                          message=message):
                _tell(settings, f"{name}: {message}", send)
        else:
            message = (installed + (f" - it needs a restart to finish ({why})." if restart and why
                                    else " - it needs a restart to finish." if restart else ".") + unread)
            finish("done", message, log=log, restart_needed=restart)
    elif state == "failed":
        finish("failed", f"exit {status.get('exit')}: {_last_lines(log) or 'no output'}", log=log)
    elif state == "lost":
        finish("failed", "it stopped without finishing (did the machine restart?) - check it there.", log=log)
    else:
        finish("failed", "the machine has no record of this job.", log=log)
    return store.get(job["id"])


def _advance_ha(settings, job, now, store, status_store, *, ha, finish):
    """A Home Assistant job: ask HA to install each ticked update in turn (update.install, a backup first where HA
    offers one) and follow the entity until it shows the new version. HA restarts itself for Core and OS updates -
    no window, and it doesn't answer for a while; HA_TIMEOUT per update."""

    from lanxang.monitoring import homeassistant
    from lanxang.updates.collect import check_homeassistant

    ha = ha or homeassistant
    config, snap = settings.homeassistant, job["snapshot"]
    queue, at = snap.get("queue") or [], snap.get("at") or 0
    log = job["log"] or ""
    done = [item["title"] for item in queue[:at]]

    def send(index, log):
        item = queue[index]
        error = ha.install_update(config, item["entity_id"], item.get("backup"))
        already = error and "No update available" in error     # put in some other way since the last check
        if already:
            error = None
        if error:
            finish("failed", ((f"{_names(done)} installed; " if done else "")
                              + f"{item['title']}: {error}" + ("" if done else " (nothing was installed).")), log=log)
            return False
        store.move(job["id"], (job["state"],), now, state="installing", snapshot=json.dumps(
            {**snap, "at": index, "sent_at": now.isoformat()}),
            message=f"Installing {item['title']} ({index + 1} of {len(queue)})...",
            log=log + f"Installing {item['title']} {item.get('installed') or '?'} -> {item.get('latest') or '?'}"
                      + (" (backup first)" if item.get("backup") and not already else "")
                      + (" - Home Assistant already has it" if already else "") + "\n",
            **({"started_at": now} if index == 0 else {}))
        return True

    if job["state"] == "approved":
        if not (settings.updates.apply.homeassistant and config.enabled):
            finish("failed", "installing Home Assistant's updates was turned off before it started (nothing was "
                             "installed).")
        elif queue:
            send(0, log)
        else:
            finish("failed", "nothing was ticked.")
        return store.get(job["id"])
    if job["state"] != "installing" or at >= len(queue):
        return job

    item = queue[at]
    sent = datetime.fromisoformat(snap["sent_at"]) if snap.get("sent_at") else now
    state, error = ha.update_entity(config, item["entity_id"])
    attributes = (state or {}).get("attributes") or {}
    installed = attributes.get("installed_version")
    if state and (installed == item.get("latest") or state.get("state") == "off"):
        if installed == item.get("installed"):          # turned off without a new version: skipped in HA
            log += f"  left as it was: {item['title']} (skipped in Home Assistant)\n"
        else:
            log += f"  done: {item['title']} {installed}\n"
            done.append(item["title"])
        if at + 1 < len(queue):
            snap = {**snap, "at": at + 1}
            send(at + 1, log)
        else:
            finish("done" if done else "failed", f"{len(done)} update{'s' if len(done) != 1 else ''} installed in "
                   "Home Assistant." if done else "nothing was installed - skipped in Home Assistant.", log=log)
            payload, _ = check_homeassistant(config, fetch=ha.fetch)    # the card shows what's left straight away
            if payload:
                status_store.save(job["host"], "homeassistant", payload, None, now)
        return store.get(job["id"])
    if now - sent > HA_TIMEOUT:
        minutes = int(HA_TIMEOUT.total_seconds() // 60)
        finish("failed", (f"{_names(done)} installed; " if done else "")
               + f"{item['title']} still shows {installed or 'the old version'} after {minutes} minutes"
               + (f" ({error})" if error else " - look at it in Home Assistant (Settings > System > Repairs and the "
                                               "logs)") + ".", log=log)
    elif error:
        store.move(job["id"], ("installing",), now, message=f"Installing {item['title']} ({at + 1} of {len(queue)}) - "
                   f"Home Assistant isn't answering right now ({error}); it restarts itself for some updates...")
    elif attributes.get("in_progress"):
        percent = attributes.get("update_percentage")
        store.move(job["id"], ("installing",), now, message=f"Installing {item['title']} ({at + 1} of {len(queue)})"
                   + (f" - {percent}%" if isinstance(percent, (int, float)) else "") + "...")
    return store.get(job["id"])


def _names(items, size=5):

    items = list(items)
    return ", ".join(items[:size]) + (f" and {len(items) - size} more" if len(items) > size else "")


def differences(before, after):
    """What came back different from lanxang-apply's snapshot before the restart: [] when it all matches."""

    out = []
    for key, words in (("containers", "containers not running"), ("guests", "guests not running"),
                       ("mounts", "not mounted")):
        missing = sorted(set(before.get(key) or []) - set(after.get(key) or []))
        if missing:
            out.append(f"{words}: {_names(missing)}")
    for key, words in (("failed_units", "services failed"), ("degraded", "RAID degraded"),
                       ("pools", "ZFS pool not healthy")):
        new = sorted(set(after.get(key) or []) - set(before.get(key) or []))
        if new:
            out.append(f"{words}: {_names(new)}")
    gpus = before.get("gpus")
    if isinstance(gpus, int) and (after.get("gpus") or 0) < gpus:
        out.append(f"GPUs: {after.get('gpus') or 0} of {gpus} found")
    return out


def _back_summary(before):

    if not before:
        return (" Only its answer was checked - set it up again (Servers > Updates > Add a machine) for the full "
                "check after a restart.")
    parts = [f"{len(before[key])} {word}{'s' if len(before[key]) != 1 else ''}" for key, word in
             (("containers", "container"), ("guests", "guest")) if before.get(key)]
    if isinstance(before.get("gpus"), int) and before["gpus"]:
        parts.append(f"{before['gpus']} GPU{'s' if before['gpus'] != 1 else ''}")
    return (f" Everything is as before ({', '.join(parts)}; disks and services checked)." if parts
            else " Disks and services are as before.")


def _come_back(settings, job, host, now, store, status_store, *, call, check, finish):
    """A restart was sent. Back = it answers with a new boot id; then everything that ran before must run again -
    containers, guests that start at boot, mounts, healthy RAID and pools, no new failed services, every GPU - plus
    the new kernel and its uptime checks. Not back within come_back_minutes, or not all back SETTLE after it
    answered: needs_attention, which pauses every other restart."""

    minutes = settings.updates.apply.come_back_minutes
    snap = job["snapshot"]
    payload = check(host)[0] if host else None
    if payload and payload.get("boot_id") and payload["boot_id"] != snap.get("boot_id"):
        status_store.save(job["host"], "ssh", payload, None, now)
        back_at = datetime.fromisoformat(snap["back_at"]) if snap.get("back_at") else now
        before = snap.get("before")
        problems = []
        if before:
            after, error = call(host, "snapshot")
            problems = [f"couldn't check what runs on it: {error}"] if error else differences(before, after or {})
        running, newest = payload.get("running_kernel"), payload.get("newest_kernel")
        if running and newest and running != newest:
            problems.append(f"still on kernel {running} ({newest} is installed)")
        problems += _uptime_green(settings, host)
        count = len(job["packages"])
        restarted = (f"{count} update{'s' if count != 1 else ''} installed, restarted at "
                     f"{_when(job['restart_at'], settings)}")
        if not problems:
            finish("done", f"{restarted} and it's back.{_back_summary(before)}", restart_needed=False)
        elif now - back_at >= SETTLE:
            finish("needs_attention",
                   f"{restarted}; it's back, but after {int(SETTLE.total_seconds() // 60)} minutes: "
                   f"{'; '.join(problems)}. Lanxang won't restart any other machine until you mark this resolved on "
                   "Servers > Updates.", restart_needed=False)
        else:
            store.move(job["id"], ("restarting",), now, checked_at=now,
                       snapshot=json.dumps({**snap, "back_at": back_at.isoformat()}),
                       message=f"It's back - waiting for: {'; '.join(problems)}.")
    elif snap.get("back_at"):           # it answered, then stopped: a hiccup, unless it lasts past SETTLE
        if now - datetime.fromisoformat(snap["back_at"]) >= SETTLE:
            finish("needs_attention",
                   f"it came back after the restart at {_when(job['restart_at'], settings)}, then stopped answering. "
                   "Lanxang won't restart any other machine until you mark this resolved on Servers > Updates.")
    elif now - (job["restart_at"] or now) > RESTART_DELAY + timedelta(minutes=minutes):
        finish("needs_attention",
               f"didn't answer within {minutes} minutes of the restart at {_when(job['restart_at'], settings)}. "
               "Lanxang won't restart any other machine until you mark this resolved on Servers > Updates.")
    return store.get(job["id"])


# --- "is it idle?": the machine's own busy list, then the Lanxang-side rules each machine opts into


def _jellyfin_streams(settings, host):

    if not settings.jellyfin.enabled:
        return ["the jellyfin_streams rule is on, but Jellyfin isn't connected"]
    from lanxang import jellyfin

    try:
        playing = [s for s in jellyfin.get_sessions(settings.jellyfin, active_minutes=5)["sessions"]
                   if s.get("now_playing")]
    except Exception as error:      # any failure: not provably idle
        return [f"Jellyfin didn't answer ({type(error).__name__})"]
    return [f"{len(playing)} Jellyfin stream{'s' if len(playing) != 1 else ''} playing"] if playing else []


def _target_host(target):

    return urlsplit(target).hostname if "://" in target else target.rpartition(":")[0].strip("[]")


def _uptime_green(settings, host, store=None):

    from lanxang.monitoring.uptime import UptimeStore

    store = store or UptimeStore()
    reasons = []
    for check in settings.uptime.checks:
        latest = store.latest(check.name) if _target_host(check.target) == host.host else None
        if latest and not latest[1]:
            reasons.append(f"uptime check {check.name} is down")
    return reasons


RULES = {"jellyfin_streams": _jellyfin_streams, "uptime_green": _uptime_green}


def idle_reasons(settings, host, *, call, rules=None):
    """Why this machine shouldn't restart right now: [] = idle."""

    rules = rules or RULES
    payload, error = call(host, "busy")
    reasons = [f"couldn't ask it: {error}"] if error else [str(r) for r in (payload or {}).get("busy") or []]
    for rule in host.apply.idle:
        reasons += rules[rule](settings, host)
    return reasons


def _holding(jobs):
    """(a job that needs attention, a job restarting or installing in its window) - each holds every other restart."""

    return (next((j for j in jobs if j["state"] == "needs_attention"), None),
            next((j for j in jobs if j["state"] == "restarting" or (j["state"] == "installing" and j["in_window"])),
                 None))


def _held(jobs):
    """Why no restart may start now, or ""."""

    paused, running = _holding(jobs)
    return (f"Restarts are paused: {paused['host']} needs attention - Mark resolved on it first." if paused
            else f"{running['host']} is restarting right now - wait for it to finish." if running else "")


def readiness(settings, store, *, call=None, rules=None):
    """"Could they restart now?" for the page: (why none may start, or "", [{host, reasons}] for each machine
    waiting for its restart - reasons [] = idle). Asks each machine; changes nothing."""

    from lanxang.updates import apply

    call, jobs, machines = call or apply.call, store.open(), []
    for job in jobs:
        host = _host(settings, job["host"]) if job["state"] == "waiting_window" else None
        if host is not None and host.apply is not None:
            machines.append({"host": job["host"], "reasons": idle_reasons(settings, host, call=call, rules=rules)})
    return _held(jobs), machines


def restart_now(settings, store, now, user="", hosts=None):
    """"Restart all now": open the window early (NOW_LASTS) for every job waiting for its restart - or only for
    `hosts` (the ready ones, when some are busy). windows() still restarts only idle machines, one at a time, the
    Lanxang host last. (count, error)."""

    jobs = store.open()
    waiting = [j for j in jobs if j["state"] == "waiting_window" and (hosts is None or j["host"] in hosts)]
    error = ("Installing updates from here is off." if not settings.updates.apply.enabled else _held(jobs)
             or ("" if waiting else "No machine is waiting for a restart." if hosts is None
                 else "None of those machines is waiting for a restart."))
    if error:
        return 0, error
    note = f" Restart now asked by {user or 'someone'} at {_when(now, settings)}."
    count = sum(store.move(j["id"], ("waiting_window",), now, restart_now_at=now, checked_at=None,
                           message=(j["message"].split(" Restart now asked by ")[0] + note).strip())
                for j in waiting)
    return count, None


def windows(settings, now, store, *, call, check, send=None, rules=None):
    """The jobs waiting for a restart window: count the windows they miss, and in an open window send the one
    restart (or window install) that may go now - one machine at a time, the Lanxang host last, none while a job
    needs attention."""

    jobs = store.open()
    paused, running = _holding(jobs)
    ready = []
    for job in [j for j in jobs if j["state"] == "waiting_window"]:
        host = _host(settings, job["host"])
        if host is None or host.apply is None or not settings.updates.apply.enabled:
            if store.move(job["id"], ("waiting_window",), now, state="cancelled", finished_at=now,
                          restart_needed=not job["in_window"],
                          message="Installing updates was turned off for it before its window"
                                  + (" (nothing was installed)." if job["in_window"]
                                     else " - the updates are installed; restart it when it suits you.")):
                _tell(settings, f"{job['host']}: {store.get(job['id'])['message']}", send)
            continue
        early = job["restart_now_at"] if job["restart_now_at"] and now - job["restart_now_at"] < NOW_LASTS else None
        start = early or window_start(window_of(settings, host), settings.notify.timezone, now)
        if job["window_start"] and job["window_start"] != start and (
                early or job["window_start"] == job["restart_now_at"]):   # "Restart all now" began or ran out
            store.move(job["id"], ("waiting_window",), now, window_start=start)      # - not a missed night
        elif job["window_start"] and job["window_start"] != start:          # a window ended without a restart
            missed = job["missed_nights"] + 1
            store.move(job["id"], ("waiting_window",), now, missed_nights=missed, window_start=start)
            if missed == settings.updates.apply.missed_nights_alert:
                _tell(settings, f"{job['host']}: {missed} restart windows passed without a safe moment to restart"
                                + (f" (last check: {job['waiting']})" if job["waiting"] else "")
                                + ". It keeps waiting; restart it yourself if you'd rather.", send)
        elif start and job["window_start"] != start:
            store.move(job["id"], ("waiting_window",), now, window_start=start)
        if start:
            ready.append((host.apply.role == "lanxang-host", job["approved_at"], job, host))

    left = []           # machines still waiting in an open window: the Lanxang host restarts after all of them
    for lanxang_host, _, job, host in sorted(ready, key=lambda item: item[:2]):
        if paused or running:
            other = paused or running
            store.move(job["id"], ("waiting_window",), now, waiting=(
                f"paused: {other['host']} needs attention" if paused else f"{other['host']} is restarting first"))
            continue
        if lanxang_host and left:
            store.move(job["id"], ("waiting_window",), now, waiting=f"waiting for {', '.join(left)} to restart first")
            continue
        if job["checked_at"] and now - job["checked_at"] < CHECK_EVERY:
            left.append(job["host"])
            continue
        reasons = idle_reasons(settings, host, call=call, rules=rules)
        store.move(job["id"], ("waiting_window",), now, checked_at=now, waiting="; ".join(reasons))
        if reasons:
            left.append(job["host"])
            continue
        if job["in_window"]:
            took, error = _install(job, host, now, store, call=call, message="Installing (in the restart window)...")
            if error:
                store.move(job["id"], ("installing",), now, state="waiting_window", started_at=None,
                           message=job["message"], waiting=f"couldn't start the install: {error}")
            if error or not took:
                left.append(job["host"])
                continue
            running = job
        elif _restart(settings, job, host, now, store, call=call, check=check, from_states=("waiting_window",)):
            running = job
        else:
            left.append(job["host"])


def tick(settings, now, store=None, status_store=None, *, call=None, check=None, send=None, rules=None):
    """Advance every open job one step, then the restart windows (lanxang-scan, every minute). Returns the jobs
    as they are now."""

    from lanxang.updates import UpdateStore, apply
    from lanxang.updates.collect import check_ssh

    store, status_store = store or JobStore(), status_store or UpdateStore()
    call, check = call or apply.call, check or check_ssh
    for job in store.open():
        if job["state"] in ("approved", "installing", "restarting"):
            advance(settings, job, now, store, status_store, call=call, check=check, send=send)
    windows(settings, now, store, call=call, check=check, send=send, rules=rules)
    return store.open()
