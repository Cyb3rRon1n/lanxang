"""
Whether the AI model gives usable answers. The security analyst and the daily check-up fall back quietly when it
doesn't (alerts go out as they are), so without this nobody would notice it had stopped working. After FAILS failures
in a row the Alerts page and Setup say so; the first good answer clears it.
"""

import logging
from datetime import timedelta

from lanxang.clock import parse, utcnow

log = logging.getLogger(__name__)

SOURCE = "ai"
FAILS = 3
RETRY = timedelta(hours=6)      # the scan loop's daily check-up: the wait after a failure. Trying again on every pass
                                # kept a small AI machine busy all day, and a damaged model loaded.


def record(problem="", now=None, store=None, job="brief"):
    """One answer came back: problem is "" when it was usable. Never raises: this only reports."""

    from lanxang.alerts import issue, report
    from lanxang.posture.store import PostureStore

    now = now or utcnow()
    try:
        store = store or PostureStore()
        before = (store.statuses().get(SOURCE) or {}).get("detail") or {}
        fails = before.get("fails", 0) + 1 if problem else 0
        tried = {**(before.get("failed_at") or {}), job: now.isoformat()} if problem else {}
        store.set_status(SOURCE, not problem, {"fails": fails, "problem": problem[:300], "failed_at": tried}, now)
        report(SOURCE, [issue("failing", "model", "The AI model isn't giving usable answers",
                              f"{fails} tries in a row failed; alerts are sent without a summary. Last: {problem}",
                              "watch", "/settings#ai")] if fails >= FAILS else [], now, store)
    except Exception as error:
        log.warning("couldn't save how the AI model is doing: %s", error)


def failing(store=None):
    """(tries, problem) while the last FAILS or more answers were unusable, else None."""

    from lanxang.posture.store import PostureStore

    try:
        detail = ((store or PostureStore()).statuses().get(SOURCE) or {}).get("detail") or {}
    except Exception as error:
        log.warning("couldn't read how the AI model is doing: %s", error)
        return None
    return (detail["fails"], detail.get("problem", "")) if detail.get("fails", 0) >= FAILS else None


def wait(job, now=None, store=None):
    """True when this job failed less than RETRY ago, so the scan loop leaves the model alone for now."""

    from lanxang.posture.store import PostureStore

    try:
        detail = ((store or PostureStore()).statuses().get(SOURCE) or {}).get("detail") or {}
    except Exception as error:
        log.warning("couldn't read how the AI model is doing: %s", error)
        return False
    failed = parse((detail.get("failed_at") or {}).get(job))
    return failed is not None and (now or utcnow()) - failed < RETRY
