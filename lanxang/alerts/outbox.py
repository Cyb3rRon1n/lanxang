"""
The scan loop's outbox. docker-compose.yml runs the scan loop with LANXANG_NOTIFY_BATCH=1; while the security
analyst is on, notify.send() queues messages here instead of sending, and `lanxang notify flush` (the loop's last
step) sends them: one message as it is, two or more as one analyst brief, or one by one when the analyst can't
write one. Everything else - the fast loops, cron, systemd, a manual command, Setup's Send test - sends at once.
A message that no channel took waits here too, whoever sent it, and goes out with the next flush.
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
ANALYST_MAX = 30                     # a bigger batch goes out raw: too much for one brief
GIVE_UP = timedelta(days=3)          # an alert nobody could be told about for this long is old news: dropped, logged
FAILS_IN_A_ROW = 3                   # then the channels are down: the rest waits for the next flush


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

    def pending(self):
        """Every queued message, oldest first, left in place (delete() them once delivered)."""

        with Session(self.engine) as session:
            rows = session.scalars(select(NotifyOutboxRecord).order_by(NotifyOutboxRecord.id)).all()
            return [{"id": r.id, "text": r.text, "key": r.key, "device_id": r.device_id, "created_at": r.created_at}
                    for r in rows]

    def delete(self, ids):

        if not ids:
            return
        with Session(self.engine) as session:
            session.execute(delete(NotifyOutboxRecord).where(NotifyOutboxRecord.id.in_(list(ids))))
            session.commit()


def _analyst_text(settings, messages):
    """The brief for these messages, or None: analyst off, nothing to say, or any failure (the caller then sends
    the raw messages)."""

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
    notify.send_now; brief(messages) -> text or None defaults to the analyst. A message leaves the outbox only
    once it was delivered, so a failed delivery is retried on the next flush."""

    from lanxang.alerts import Text
    from lanxang.clock import stamp, utcnow

    box, now = box or Outbox(), utcnow()
    messages = box.pending()
    expired = [m for m in messages if now - m["created_at"] > GIVE_UP]
    if expired:
        log.warning("%s alerts dropped: not delivered for %s days", len(expired), GIVE_UP.days)
        box.delete([m["id"] for m in expired])
        messages = messages[len(expired):]
    if not messages:
        return 0, []
    if send is None:
        from lanxang import notify
        send = lambda text: notify.send_now(settings.notify, text)          # noqa: E731
    errors = []

    def deliver(text):
        """True when sent. A failure (or a raising send) is recorded; the caller keeps the message queued."""

        try:
            ok, error = send(text)
        except Exception as raised:
            ok, error = False, str(raised) or type(raised).__name__
        if not ok:
            errors.append(error)
        return ok

    grouped = None
    if 1 < len(messages) <= ANALYST_MAX:
        grouped = (brief or (lambda queued: _analyst_text(settings, queued)))(messages)
    if grouped:
        if not deliver(Text(grouped, "analyst:batch")):
            return 0, errors
        box.delete([m["id"] for m in messages])
        return 1, errors
    sent, failed = [], 0
    for m in messages:
        late = (f"\n• sent late: this is from {stamp(m['created_at'], getattr(settings, 'display', None))}"
                if now - m["created_at"] > STALE else "")
        if deliver(Text(m["text"] + late, m["key"], m["device_id"])):
            sent.append(m["id"])
            failed = 0
        else:
            failed += 1
            if failed == FAILS_IN_A_ROW:
                break
    box.delete(sent)
    return len(sent), errors
