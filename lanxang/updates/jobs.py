"""
Installing updates, part 2: the plan shown before Approve, and install jobs. A job is approved on the Servers >
Updates page, then lanxang-scan's one-minute loop (`lanxang updates jobs`) and the page itself move it along:
approved -> installing -> done | failed, or cancelled before it starts. Nothing restarts a machine yet: a job that
needs a restart ends done with restart_needed. Each move is a conditional update, so two movers never both act.
"""

import json
import secrets
from datetime import timedelta

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from lanxang.database import initialize_database
from lanxang.database.engine import engine
from lanxang.database.models import UpdateJobRecord

OPEN = ("approved", "installing")
# A GPU driver changes its libraries while the old kernel module stays loaded: nothing new starts on the GPU until
# a restart. So it installs only right before one (the restart window, next version) - or on a workstation, by hand.
RESTART_TO_WORK = ("nvidia-driver-", "nvidia-dkms-", "nvidia-kernel-", "libnvidia-", "nvidia-utils-",
                   "xserver-xorg-video-nvidia", "kmod-nvidia", "akmod-nvidia", "xorg-x11-drv-nvidia")
KERNEL = ("linux-image-", "linux-modules-", "proxmox-kernel-", "pve-kernel-", "kernel", "kernel-core", "kernel-modules")
SYSTEM = ("libc6", "glibc", "systemd", "dbus", "dbus-broker", "linux-firmware", "firmware-")


def _matches(name, prefixes):

    return any(name == p.rstrip("-") or name.startswith(p if p.endswith("-") else p + "-") for p in prefixes)


def plan(settings, row, open_job=None):
    """What Install would do on this Updates row, in plain words: packages, whether a restart follows and why,
    notes, and either can_install or the one reason it can't (blocked)."""

    payload = row.get("payload") or {}
    packages = list(payload.get("packages") or [])
    host = next((h for h in settings.updates.hosts if h.name == row.get("host")), None)
    role = host.apply.role if host and host.apply else None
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
    notes = []
    if why and role == "workstation":
        notes.append("Lanxang never restarts a workstation: restart it when it suits you"
                     + (" - the GPU won't start new work until then." if gpu else "."))
    elif why:
        notes.append("Lanxang doesn't restart machines yet: restart it when it suits you.")

    blocked = None
    if row.get("source") == "homeassistant":
        blocked = "Home Assistant updates are installed from Home Assistant for now."
    elif not settings.updates.apply.enabled:
        blocked = "Installing updates is turned off - turn it on by giving a machine a role in Setup > Updates."
    elif role is None:
        blocked = "Installing here isn't set up yet."
    elif open_job:
        blocked = "An install is already approved or running here."
    elif not payload.get("pending"):
        blocked = "Nothing to install - it's up to date."
    elif not packages:                      # an older status script: it can't say what would be installed
        blocked = ("Lanxang can't see which updates are waiting here - run the setup command from Setup > Updates on "
                   "this machine again (it installs the newer status script).")
    elif gpu and role != "workstation":
        blocked = ("Includes a GPU driver update: it must go in right before a restart, or the GPU stops taking "
                   "new work. Lanxang will do that in a restart window (next version) - or install it by hand and "
                   "restart.")

    return {"host": row.get("host"), "role": role, "packages": packages, "pending": payload.get("pending") or 0,
            "security": payload.get("security") or 0, "restart": bool(why), "restart_why": why,
            "gpu_driver": bool(gpu), "notes": notes, "blocked": blocked, "can_install": blocked is None}


class JobStore:

    def __init__(self, engine_=None):
        self.engine = engine_ or engine
        initialize_database(self.engine)

    @staticmethod
    def _dict(r):
        return {"id": r.id, "host": r.host, "kind": r.kind, "state": r.state, "approved_by": r.approved_by,
                "approved_at": r.approved_at, "started_at": r.started_at, "finished_at": r.finished_at,
                "packages": json.loads(r.packages or "[]"), "restart_expected": r.restart_expected,
                "restart_needed": r.restart_needed, "message": r.message, "log": r.log, "updated_at": r.updated_at}

    def create(self, host, packages, restart_expected, approved_by, now):

        record = UpdateJobRecord(id=f"j-{now:%Y%m%d%H%M}-{secrets.token_hex(3)}", host=host, state="approved",
                                 approved_by=str(approved_by or "")[:80], approved_at=now,
                                 packages=json.dumps(list(packages)[:300]), restart_expected=bool(restart_expected),
                                 updated_at=now)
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


def approve(settings, host_name, approved_by, now, store=None, status_store=None):
    """(job, None) or (None, why not): checks the plan again against the latest status, then records the job."""

    from lanxang.updates import UpdateStore

    store, status_store = store or JobStore(), status_store or UpdateStore()
    row = status_store.rows().get(host_name)
    if row is None:
        return None, f"{host_name} isn't on the Updates list."
    current = plan(settings, row, store.open_for(host_name))
    if not current["can_install"]:
        return None, current["blocked"]
    return store.create(host_name, current["packages"], current["restart"], approved_by, now), None


def cancel(store, job_id, now):
    """(ok, error). Only before the install starts: one that is running is never stopped half-way."""

    job = store.get(job_id)
    if job is None:
        return False, "No such job."
    if store.move(job_id, ("approved",), now, state="cancelled", finished_at=now, message="Cancelled before it started."):
        return True, None
    return False, ("It's already installing - an install is never stopped half-way." if job["state"] == "installing"
                   else f"It has already ended ({job['state']}).")


def _tell(settings, text, send):

    from lanxang import notify

    if send:
        send(text)
    elif notify.configured(settings.notify):
        notify.send(settings.notify, text)


def _last_lines(log, count=3):

    return " / ".join(line.strip() for line in (log or "").strip().splitlines()[-count:] if line.strip())


def advance(settings, job, now, store, status_store, *, call=None, check=None, send=None):
    """Move one open job one step: start it, or follow it on the machine. Returns the job as it is now."""

    from lanxang.updates import apply
    from lanxang.updates.collect import check_ssh

    call, check = call or apply.call, check or check_ssh
    host = next((h for h in settings.updates.hosts if h.name == job["host"]), None)
    name = job["host"]

    def finish(state, message, **fields):
        if store.move(job["id"], OPEN, now, state=state, message=message, finished_at=now, **fields):
            _tell(settings, f"{name}: {message}" if state == "done" else f"{name}: install failed - {message}", send)

    if job["state"] == "approved":
        if not settings.updates.apply.enabled or host is None or host.apply is None:
            finish("failed", "installing updates was turned off for it before it started (nothing was installed).")
        else:
            _, error = call(host, "install", job["id"])
            if error:
                finish("failed", f"couldn't start: {error} (nothing was installed).")
            else:
                store.move(job["id"], ("approved",), now, state="installing", started_at=now,
                           message="Installing...")
        return store.get(job["id"])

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
    if state == "done":
        payload, problem = check(host)                     # what the machine says now
        if payload:
            status_store.save(name, "ssh", payload, None, now)
        restart = bool(payload and payload.get("reboot_required"))
        why = ", ".join((payload or {}).get("reboot_packages") or [])
        count = len(job["packages"])
        message = (f"{count} update{'s' if count != 1 else ''} installed"
                   + (f" - it needs a restart to finish ({why})." if restart and why
                      else " - it needs a restart to finish." if restart else ".")
                   + (f" (Couldn't read its status afterwards: {problem}.)" if problem and not payload else ""))
        finish("done", message, log=log, restart_needed=restart)
    elif state == "failed":
        finish("failed", f"exit {status.get('exit')}: {_last_lines(log) or 'no output'}", log=log)
    elif state == "lost":
        finish("failed", "it stopped without finishing (did the machine restart?) - check it there.", log=log)
    else:
        finish("failed", "the machine has no record of this job.", log=log)
    return store.get(job["id"])


def tick(settings, now, store=None, status_store=None, *, call=None, check=None, send=None):
    """Advance every open job one step (lanxang-scan, every minute). Returns the jobs it looked at."""

    from lanxang.updates import UpdateStore

    store, status_store = store or JobStore(), status_store or UpdateStore()
    return [advance(settings, job, now, store, status_store, call=call, check=check, send=send) for job in store.open()]
