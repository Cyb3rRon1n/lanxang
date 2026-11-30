"""
The scan loop's outbox. docker-compose.yml runs the scan loop with LANXANG_NOTIFY_BATCH=1; while the security
analyst is on, notify.send() queues messages here instead of sending, and `lanxang notify flush` (the loop's last
step) sends them: one message as it is, two or more as one analyst brief, or one by one when the analyst can't
write one. Everything else - the fast loops, cron, systemd, a manual command, Setup's Send test - sends at once.
"""

import logging
import os
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from lanxang.database import initialize_database
from lanxang.database.engine import engine
from lanxang.database.models import NotifyOutboxRecord

log = logging.getLogger(__name__)

BATCH_ENV = "LANXANG_NOTIFY_BATCH"
STALE = timedelta(minutes=30)        # older than this, a flush never ran: sent raw on the next queued send


def batching(environ=None):

    return (os.environ if environ is None else environ).get(BATCH_ENV) == "1"


class Outbox:

    def __init__(self, engine_=None):
        self.engine = engine_ or engine
        initialize_database(self.engine)

    def add(self, text, now):

        with Session(self.engine) as session:
            session.add(NotifyOutboxRecord(text=str(text), key=getattr(text, "key", ""),
                                           device_id=getattr(text, "device_id", None), created_at=now))
            session.commit()

    def oldest(self):

        with Session(self.engine) as session:
            return session.scalar(select(NotifyOutboxRecord.created_at)
                                  .order_by(NotifyOutboxRecord.created_at).limit(1))

    def take(self):
        """Every queued message, oldest first, removed from the outbox."""

        with Session(self.engine) as session:
            rows = session.scalars(select(NotifyOutboxRecord).order_by(NotifyOutboxRecord.id)).all()
            taken = [{"text": r.text, "key": r.key, "device_id": r.device_id, "created_at": r.created_at}
                     for r in rows]
            if rows:
                session.execute(delete(NotifyOutboxRecord).where(NotifyOutboxRecord.id.in_([r.id for r in rows])))
                session.commit()
        return taken


def _analyst_text(settings, messages):
    """The brief for these messages, or None: analyst off, nothing to say, or any failure. take() already emptied
    the outbox, so a failure here must fall back to the raw messages rather than lose them."""

    from lanxang.intelligence import analyst

    try:
        if not analyst.enabled(settings):
            return None
        ids = {m["device_id"] for m in messages if m["device_id"]}
        since = min(m["created_at"] for m in messages)
        known = analyst.facts(messages, analyst.device_facts(ids), analyst.access_facts(settings, since))
        result = analyst.brief(settings, known)
        return analyst.render(result, analyst.alert_list(messages)) if result else None
    except Exception as error:
        log.warning("analyst brief failed, sending the alerts as they are: %s", error)
        return None


def flush(settings, box=None, send=None, brief=None):
    """Send what the loop queued: (messages sent, delivery errors). send(text) -> (ok, error) defaults to
    notify.send_now; brief(messages) -> text or None defaults to the analyst."""

    from lanxang.alerts import Text

    box = box or Outbox()
    messages = box.take()
    if not messages:
        return 0, []
    if send is None:
        from lanxang import notify
        send = lambda text: notify.send_now(settings.notify, text)          # noqa: E731
    errors = []

    def deliver(text):
        """True when sent. A failure (or a raising send) is recorded and the caller puts the message back."""

        try:
            ok, error = send(text)
        except Exception as raised:
            ok, error = False, str(raised) or type(raised).__name__
        if not ok:
            errors.append(error)
        return ok

    def requeue(queued):
        for m in queued:
            box.add(Text(m["text"], m["key"], m["device_id"]), m["created_at"])

    grouped = (brief or (lambda queued: _analyst_text(settings, queued)))(messages) if len(messages) > 1 else None
    if grouped:
        if not deliver(Text(grouped, "analyst:batch")):
            requeue(messages)                 # the brief isn't stored: keep the originals for the next flush
        return 1, errors
    for m in messages:
        if not deliver(Text(m["text"], m["key"], m["device_id"])):
            requeue([m])
    return len(messages), errors
