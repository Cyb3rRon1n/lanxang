"""
The Alerts page's list: every check reports the problems it sees now (sync) or a one-off finding (event);
the store opens new ones, refreshes ongoing ones and resolves the ones that went away. Each check still
writes its own messages, tagged with the problem they are about (Text); before sending, it asks allowed()
whether that problem or its device is muted, or alerts are paused. The page always shows everything.
"""

import logging
import unicodedata
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from lanxang.database import initialize_database
from lanxang.database.engine import engine
from lanxang.database.models import AlertQuietRecord, AlertRecord
from lanxang.clock import utcnow

log = logging.getLogger(__name__)

EVENT_DAYS = 7          # a one-off finding stays under "Needs action" this long
KEEP_DAYS = 30          # resolved alerts are kept this long
EXPECT_DAYS = (7, 30, 90)   # how long "This is expected" lasts; no "always" - the re-check is the point
ENDING_SOON_DAYS = 3        # an expected rule this close to its end asks "still expected?"
REASON_CHARS = 120


class Text(str):
    """An alert message that knows which problem it is about: key as in sync() ("lan:rogue_dhcp:192.0.2.9")."""

    def __new__(cls, text, key, device_id=None):
        self = super().__new__(cls, text)
        self.key, self.device_id = key, device_id
        return self


def issue(kind, subject, title, detail="", level="problem", href="", device_id=None):
    """One problem as a check reports it to sync()."""

    return {"key": f"{kind}:{subject}", "title": title, "detail": detail, "level": level, "href": href,
            "device_id": device_id}


def clean_reason(value):
    """An expected rule's reason on one line: control characters become spaces, runs of spaces one; "" when empty
    or over REASON_CHARS."""

    if not isinstance(value, str):
        return ""
    text = " ".join("".join(" " if unicodedata.category(c).startswith("C") else c for c in value).split())
    return text if len(text) <= REASON_CHARS else ""


def expected_day(moment, tz):
    """The date an expected rule shows (made on, ends) in the alerts' time zone (notify.timezone; UTC when unset)."""

    from lanxang.alerts.quiet import local

    return local(moment, tz).date().isoformat()


def _alert_key(key, alert_id, event):
    """Which alert an expected rule labels: the problem's key, or for a one-off finding with the shared source:event
    key the row (a finding with its own key, like a port opening to one device, is labelled by that key)."""

    return f"event:{alert_id}" if event and key.endswith(":event") else key


def _covers(rule, key, device_id):
    """Does this mute (or pause) silence the problem with this key / device? An expected rule silences like a mute;
    it only *labels* the alert it was made on (alert_key)."""

    return rule["key"] == "*" or bool(key and rule["key"] == key) or \
        (device_id is not None and rule["device_id"] == device_id)


def _row(record):

    return {name: getattr(record, name) for name in ("id", "key", "source", "level", "title", "detail", "href",
                                                     "device_id", "event", "opened_at", "seen_at", "resolved_at",
                                                     "acked_at")}


class AlertStore:

    def __init__(self, engine_=None):
        self.engine = engine_ or engine
        initialize_database(self.engine)

    def sync(self, source, issues, now):
        """This check's problems right now: new ones open, ongoing ones refresh, missing ones resolve."""

        current = {f"{source}:{i['key']}": i for i in issues}
        with Session(self.engine) as session:
            open_rows = {row.key: row for row in session.scalars(select(AlertRecord).where(
                AlertRecord.source == source, AlertRecord.event.is_(False), AlertRecord.resolved_at.is_(None)))}
            for key, row in open_rows.items():
                if key not in current:
                    row.resolved_at = now
            for key, found in current.items():
                row = open_rows.get(key)
                if row is None:
                    row = AlertRecord(key=key, source=source, opened_at=now, seen_at=now, event=False,
                                      level=found["level"], title=found["title"])
                    session.add(row)
                row.level, row.title, row.detail = found["level"], found["title"], found.get("detail", "")
                row.href, row.device_id, row.seen_at = found.get("href", ""), found.get("device_id"), now
            session.commit()

    def event(self, source, title, detail="", href="", device_id=None, now=None, level="problem", key=""):
        """A one-off finding (a new open port): shows as open for EVENT_DAYS, then resolves by itself. key (the
        message's Text key) lets Mute and "expected" cover just this finding when it comes back."""

        with Session(self.engine) as session:
            session.add(AlertRecord(key=key or f"{source}:event", source=source, level=level, title=title, detail=detail,
                                    href=href, device_id=device_id, event=True, opened_at=now, seen_at=now))
            session.commit()

    def ack(self, alert_id, now):
        """Seen it: an ongoing problem stays listed (marked acknowledged); a one-off finding is done."""

        with Session(self.engine) as session:
            row = session.get(AlertRecord, alert_id)
            if row is None:
                return False
            row.acked_at = now
            if row.event and row.resolved_at is None:
                row.resolved_at = now
            session.commit()
        return True

    def mute(self, alert_id, days, now, reason=""):
        """No messages about this problem - or its whole device when it has one - for days (0 = always).
        With a reason it is an expected rule (see expect())."""

        with Session(self.engine) as session:
            row = session.get(AlertRecord, alert_id)
            if row is None:
                return False
            if row.device_id is not None:
                rule = AlertQuietRecord(device_id=row.device_id, label=f"device: {row.title}")
            else:
                first = (row.detail or "").split("\n", 1)[0].lstrip("• ").strip()
                label = f"{row.title} ({first})" if row.event and first and not row.key.endswith(":event") else row.title
                rule = AlertQuietRecord(key=row.key, label=label)
            rule.until, rule.created_at = (now + timedelta(days=days)) if days else None, now
            rule.reason = reason
            rule.alert_key = _alert_key(row.key, row.id, row.event) if reason else ""
            session.add(rule)
            session.commit()
        return True

    def expect(self, alert_id, reason, days, now):
        """"This is expected": a mute with the owner's reason that ends after days; the AI sees the reason.
        False for an unknown alert; a reason clean_reason() rejects or days outside EXPECT_DAYS raise ValueError."""

        reason = clean_reason(reason)
        if not reason or not isinstance(days, int) or isinstance(days, bool) or days not in EXPECT_DAYS:
            raise ValueError("a reason of 1-120 characters and 7, 30 or 90 days")
        return self.mute(alert_id, days, now, reason)

    def pause(self, hours, now):

        with Session(self.engine) as session:
            session.execute(delete(AlertQuietRecord).where(AlertQuietRecord.key == "*"))
            session.add(AlertQuietRecord(key="*", label="all alerts", until=now + timedelta(hours=hours), created_at=now))
            session.commit()

    def unquiet(self, rule_id=None):
        """Remove one mute, or (no id) end a pause."""

        with Session(self.engine) as session:
            where = AlertQuietRecord.id == rule_id if rule_id is not None else AlertQuietRecord.key == "*"
            session.execute(delete(AlertQuietRecord).where(where))
            session.commit()

    def quiet(self, now):
        """Active mutes and pause; expired ones are removed."""

        with Session(self.engine) as session:
            session.execute(delete(AlertQuietRecord).where(AlertQuietRecord.until.is_not(None),
                                                           AlertQuietRecord.until <= now))
            session.commit()
            rules = session.scalars(select(AlertQuietRecord).order_by(AlertQuietRecord.created_at))
            return [{"id": r.id, "key": r.key, "device_id": r.device_id, "label": r.label, "until": r.until,
                     "reason": r.reason or "", "since": r.created_at, "alert_key": r.alert_key or ""} for r in rules]

    def allowed(self, key, device_id, now):
        """Should a message about this problem go out now?"""

        return not any(_covers(rule, key, device_id) for rule in self.quiet(now))

    def expected(self, now):
        """Active expected rules, for the AI: title, reason, since, until, scope, whether the alert it was made on
        was seen in the last day (seen_today) and whether they end within ENDING_SOON_DAYS (ending_soon)."""

        rules = [q for q in self.quiet(now) if q["reason"]]
        if not rules:
            return []
        with Session(self.engine) as session:
            seen = {_alert_key(r.key, r.id, r.event) for r in session.scalars(select(AlertRecord).where(
                AlertRecord.seen_at >= now - timedelta(days=1)))}
        return [{"title": q["label"], "reason": q["reason"], "since": q["since"], "until": q["until"],
                 "device_id": q["device_id"], "key": q["key"],
                 "seen_today": q["alert_key"] in seen,
                 "ending_soon": q["until"] is not None and q["until"] - now <= timedelta(days=ENDING_SOON_DAYS)}
                for q in rules]

    def listing(self, now, days=7):
        """{"open": [...], "watch": [...], "resolved": [...]} - newest first; old events and rows tidied."""

        with Session(self.engine) as session:
            session.execute(delete(AlertRecord).where(AlertRecord.resolved_at < now - timedelta(days=KEEP_DAYS)))
            for row in session.scalars(select(AlertRecord).where(
                    AlertRecord.event.is_(True), AlertRecord.resolved_at.is_(None),
                    AlertRecord.opened_at < now - timedelta(days=EVENT_DAYS))):
                row.resolved_at = row.opened_at + timedelta(days=EVENT_DAYS)
            session.commit()
            rows = [_row(r) for r in session.scalars(select(AlertRecord).order_by(AlertRecord.opened_at.desc()))]

        quiet = self.quiet(now)
        expected = [q for q in quiet if q["reason"]]
        for row in rows:                                    # the expected rule made on this alert, if any
            mine = _alert_key(row["key"], row["id"], row["event"])
            row["expected"] = next((q for q in expected if q["alert_key"] == mine), None)
        live = [r for r in rows if r["resolved_at"] is None]
        live.sort(key=lambda r: r["acked_at"] is not None)          # acknowledged ones sink, order kept
        return {"open": [r for r in live if r["level"] == "problem"],
                "paused_until": next((q["until"] for q in quiet if q["key"] == "*"), None),
                "muted": [q for q in quiet if q["key"] != "*"],
                "watch": [r for r in live if r["level"] != "problem"],
                "resolved": [r for r in rows if r["resolved_at"] and r["resolved_at"] >= now - timedelta(days=days)]}


def _store(owner):
    """An AlertStore on the same database as the check's own store; None for a stand-in store (tests)."""

    engine_ = getattr(owner, "engine", None)
    return AlertStore(engine_) if engine_ is not None else None


def allowed(owner, text, now=None):
    """True when a message may go out: Text tagged as muted, or any message while paused or in quiet hours, is held.
    Fails open - a broken alert database must never silence a real problem."""

    now = now or utcnow()
    try:
        from lanxang.alerts.quiet import active
        from lanxang.config import load_config
        notify = load_config().notify
        if notify.quiet_hours and active(notify.quiet_hours, notify.timezone, now):
            return False
    except Exception:
        pass                                     # a bad schedule never silences anything
    try:
        store = _store(owner)
        return store is None or store.allowed(getattr(text, "key", ""), getattr(text, "device_id", None), now)
    except Exception:
        return True


def report(source, issues, now, owner):
    """sync() on owner's database (the check's own store), never breaking the check calling it."""

    try:
        store = _store(owner)
        if store:
            store.sync(source, issues, now)
    except Exception as error:
        log.warning("the Alerts page wasn't updated for %s: %s", source, error)


def report_event(source, title, now, owner, detail="", href="", device_id=None, key=""):

    try:
        store = _store(owner)
        if store:
            store.event(source, title, detail, href, device_id, now, key=key)
    except Exception as error:
        log.warning("an event wasn't added to the Alerts page for %s: %s", source, error)
