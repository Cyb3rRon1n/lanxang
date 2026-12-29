"""
Update status (step 1: see, don't push): which machines are behind on updates, which have security fixes waiting,
which need a restart and which don't update themselves. Read with `lanxang updates check`, which lanxang-scan runs
every pass and which reads at most every updates.interval_hours; the Hosts page's Refresh runs it now.

Sources (each opt-in; one that isn't set up is left out): updates.hosts over SSH (lanxang.updates.collect) and Home
Assistant's update entities when homeassistant: is on. Only the latest answer per machine is kept (update_status);
when a machine last installed something comes from the machine itself.

Alerts, once when each starts and once when it clears (auto-updates off: once):
  security fixes waiting longer than security_days (counted from when Lanxang first saw them)   problem
  nothing installed for stale_days while updates wait                                            problem
  a restart needed for longer than reboot_days (counted from when Lanxang first saw it)           watch
  auto-updates off                                                                                 watch
  couldn't check a machine two runs in a row                                                       watch
Nothing in this module installs, restarts or changes a machine: that is lanxang.updates.jobs, off until it is set up
per machine, and each install is approved on the page.
"""

import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from lanxang.alerts import Text
from lanxang.database import initialize_database
from lanxang.database.engine import engine
from lanxang.database.models import AlertRecord, UpdateStatusRecord

log = logging.getLogger(__name__)

SOURCE = "updates"
HA_NAME = "Home Assistant"


class UpdateStore:

    def __init__(self, engine_=None):
        self.engine = engine_ or engine
        initialize_database(self.engine)

    def rows(self):
        """Every machine's latest status, by name."""

        with Session(self.engine) as session:
            return {r.host: {"host": r.host, "source": r.source, "checked_at": r.checked_at,
                             "payload": json.loads(r.payload or "{}"), "error": r.error, "failures": r.failures,
                             "security_since": r.security_since, "reboot_since": r.reboot_since}
                    for r in session.scalars(select(UpdateStatusRecord).order_by(UpdateStatusRecord.host))}

    def save(self, name, source, payload, error, now):
        """One check's answer. A failed check keeps the last good answer and counts the failures."""

        with Session(self.engine) as session:
            row = session.get(UpdateStatusRecord, name)
            if row is None:
                row = UpdateStatusRecord(host=name, source=source, checked_at=now, payload="{}", failures=0)
                session.add(row)
            row.source, row.checked_at = source, now
            if error:
                row.error, row.failures = str(error)[:300], (row.failures or 0) + 1
            else:
                row.error, row.failures, row.payload = "", 0, json.dumps(payload)
                row.security_since = (row.security_since or now) if payload.get("security") else None
                row.reboot_since = (row.reboot_since or now) if payload.get("reboot_required") else None
            session.commit()

    def keep_only(self, names):
        """Forget machines no longer configured."""

        with Session(self.engine) as session:
            session.execute(delete(UpdateStatusRecord).where(UpdateStatusRecord.host.not_in(list(names))))
            session.commit()


def _targets(settings):
    """[(name, source, host or None)] for every configured source."""

    targets = [(host.name, "ssh", host) for host in settings.updates.hosts]
    if settings.homeassistant.enabled:
        targets.append((HA_NAME, "homeassistant", None))

    return targets


def _when(value):

    if not value:
        return None
    try:
        return value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except ValueError:
        return None


def assess(row, config, now):
    """What is wrong with one machine now: {"security", "stale", "reboot", "auto_off", "unreachable"} booleans,
    plus "waiting" (updates waiting at all). The page's colours, the alerts and the chat tool all read this."""

    payload = row.get("payload") or {}
    pending, security = payload.get("pending") or 0, payload.get("security") or 0
    last = _when(payload.get("last_upgrade"))
    security_since, reboot_since = _when(row.get("security_since")), _when(row.get("reboot_since"))

    return {
        "waiting": bool(pending),
        "security": bool(security) and security_since is not None
                    and now - security_since > timedelta(days=config.security_days),
        "stale": bool(pending) and last is not None and now - last > timedelta(days=config.stale_days),
        "reboot": bool(payload.get("reboot_required")) and reboot_since is not None
                  and now - reboot_since > timedelta(days=config.reboot_days),
        "auto_off": payload.get("auto_updates") == "off",
        "unreachable": (row.get("failures") or 0) >= 2,
    }


def due(settings, rows, now):
    """True when a machine was never checked, or the oldest check is interval_hours old."""

    names = [name for name, *_ in _targets(settings)]
    if any(name not in rows for name in names):
        return True
    oldest = min((rows[name]["checked_at"] for name in names), default=None)

    return oldest is not None and now - oldest >= timedelta(hours=settings.updates.interval_hours)


def check_all(settings, store, now, *, ssh=None, homeassistant=None):
    """Check every configured machine now (in parallel) and save each answer."""

    from lanxang.updates import collect as sources

    ssh = ssh or sources.check_ssh
    homeassistant = homeassistant or sources.check_homeassistant

    def one(target):
        name, source, host = target
        try:
            payload, error = ssh(host) if source == "ssh" else homeassistant(settings.homeassistant)
        except Exception as failure:                 # a collector never stops the others
            payload, error = None, f"{type(failure).__name__}: {failure}"
        return name, source, payload, error

    targets = _targets(settings)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(one, targets))
    for name, source, payload, error in results:
        store.save(name, source, payload or {}, error, now)
    store.keep_only([name for name, *_ in targets])

    return results


ALERTS = {   # kind: (level, title, start message, cleared message or None)
    "security": ("problem", "{name}: security fixes waiting", "**🛡️ {name}: security fixes have waited {days} days**\n"
                 "• {detail}\n• install them soon", "**✅ {name}: security fixes installed**"),
    "stale": ("problem", "{name}: no updates installed lately", "**📦 {name}: nothing installed for {days} days**\n"
              "• {detail}\n• check that updates still run there", "**✅ {name}: updates installed again**"),
    "reboot": ("watch", "{name}: restart needed", "**🔁 {name} has needed a restart for {days} days**\n• {detail}",
               "**✅ {name} was restarted**"),
    "auto_off": ("watch", "{name}: automatic updates are off", "**📦 {name}: automatic updates are off**\n"
                 "• updates are only installed when someone does it by hand", None),
    "unreachable": ("watch", "{name}: couldn't check updates", "**❓ Can't check updates on {name}**\n• {detail}",
                    "**✅ {name}: update check works again**"),
}


def _detail(kind, row, config, now):

    payload = row.get("payload") or {}
    if kind == "security":
        return f"{payload.get('security')} security fix(es), {payload.get('pending')} update(s) waiting"
    if kind == "stale":
        return f"{payload.get('pending')} update(s) waiting, last install {str(payload.get('last_upgrade'))[:10]}"
    if kind == "reboot":
        return "for " + (", ".join(payload.get("reboot_packages") or []) or "updates installed since the last start")
    if kind == "unreachable":
        return row.get("error") or ""

    return ""


def _days(kind, row, config, now):

    if kind == "security":
        return (now - _when(row["security_since"])).days
    if kind == "reboot":
        return (now - _when(row["reboot_since"])).days
    if kind == "stale":
        return (now - _when(row["payload"]["last_upgrade"])).days

    return ""


def _open_keys(store):
    """The alerts that are open now, or None when they can't be read: then nobody knows what is new."""

    try:
        with Session(store.engine) as session:
            return {r.key for r in session.scalars(select(AlertRecord).where(
                AlertRecord.source == SOURCE, AlertRecord.event.is_(False), AlertRecord.resolved_at.is_(None)))}
    except Exception as error:
        log.warning("couldn't read the open update alerts, so none are sent this time: %s", error)
        return None


def alert(settings, store, now, send=None):
    """Sync the Updates alerts with what every machine's status says now; message the new and the cleared ones."""

    from lanxang import notify
    from lanxang.alerts import allowed, issue, report

    config = settings.updates
    rows = store.rows()
    was_open = _open_keys(store)
    if was_open is None:
        return []
    found, texts = [], []
    for name, row in rows.items():
        state = assess(row, config, now)
        for kind, (level, title, start, _) in ALERTS.items():
            if not state[kind]:
                continue
            detail = _detail(kind, row, config, now)
            found.append(issue(kind, name, title.format(name=name), detail, level, "/updates"))
            if f"{SOURCE}:{kind}:{name}" not in was_open:
                texts.append(Text(start.format(name=name, detail=detail, days=_days(kind, row, config, now)),
                                  f"{SOURCE}:{kind}:{name}"))
    now_open = {f"{SOURCE}:{f['key']}" for f in found}
    for key in sorted(was_open - now_open):
        _, kind, name = key.split(":", 2)
        cleared = (ALERTS.get(kind) or (None,) * 4)[3]
        if cleared and name in rows:                   # a machine taken off the list goes quietly
            texts.append(Text(cleared.format(name=name), key))
    report(SOURCE, found, now, store)

    for text in texts:
        if allowed(store, text, now):
            if send:
                send(text)
            elif notify.configured(settings.notify):
                notify.send(settings.notify, text)

    return texts


def run(settings, now, *, store=None, force=False, send=None, ssh=None, homeassistant=None):
    """One pass: check the machines when due (or force), then the alerts. Returns the rows, or None when off."""

    from lanxang.alerts import report

    store = store or UpdateStore()
    if not settings.updates.enabled:
        report(SOURCE, [], now, store)                 # turned off: its alerts resolve
        return None
    if force or due(settings, store.rows(), now):
        check_all(settings, store, now, ssh=ssh, homeassistant=homeassistant)
    alert(settings, store, now, send)

    return store.rows()


def overview(settings, now, store=None):
    """[row + "state"] for the page and the chat tool; [] when update status is off."""

    if not settings.updates.enabled:
        return []
    rows = (store or UpdateStore()).rows()

    return [{**row, "state": assess(row, settings.updates, now)} for row in rows.values()]


def summary_line(rows):
    """The daily summary's line: "Updates: 2 machines waiting (1 with security fixes), 1 needs a restart." or None."""

    from lanxang.web.render import plural

    waiting = [r for r in rows if (r["payload"].get("pending") or 0) > 0]
    security = [r for r in waiting if (r["payload"].get("security") or 0) > 0]
    restart = [r for r in rows if r["payload"].get("reboot_required")]
    if not waiting and not restart:
        return None
    parts = []
    if waiting:
        parts.append(f"{plural(len(waiting), 'machine')} waiting"
                     + (f" ({len(security)} with security fixes)" if security else ""))
    if restart:
        parts.append(f"{len(restart)} need{'s' if len(restart) == 1 else ''} a restart")

    return "Updates: " + ", ".join(parts) + "."
