"""
The weekly summary: one message on Sunday evening (notify.timezone) with how the week went - internet outages,
service uptime, new devices, open alerts, heartbeats, disks. Sent from `lanxang scan` once its time has come, so it
also tells you Lanxang itself is alive. Off with notify.weekly_summary: false. Quiet hours hold it like any alert.
"""

from datetime import date, timedelta

from lanxang.alerts import Text
from lanxang.clock import utcnow

SEND_AT_HOUR = 18                     # Sunday, local time


def due(now, tz, last_sent):
    """True from Sunday 18:00 local until it has gone out (at most once in 6 days)."""

    from datetime import datetime

    from lanxang.alerts.quiet import local

    here = local(now, tz)
    if here.weekday() != 6 or here.hour < SEND_AT_HOUR:
        return False
    return not last_sent or now - datetime.fromisoformat(last_sent) >= timedelta(days=6)


def _minutes(total):
    return f"{total} min" if total < 120 else f"{total // 60} h {total % 60} min"


def build(settings, now, sources):
    """The message text. sources: {"uptime_summary", "internet_rows", "devices", "alerts", "statuses", "disks"}."""

    from lanxang.monitoring import internet
    from lanxang.monitoring.disks import problems

    week = now - timedelta(days=7)
    lines = []

    def safely(read, *args):
        try:
            return read(*args)
        except Exception:
            return None

    if settings.internet.enabled:
        rows = safely(sources["internet_rows"], week)
        if rows:
            found = internet.outages(rows, max(1, settings.uptime.fail_after))
            total = sum(round(((end or now) - start).total_seconds() / 60) for start, end, _ in found)
            lines.append("🌐 Internet: no outages" if not found else
                         f"🌐 Internet: {len(found)} outage{'s' if len(found) != 1 else ''}, {_minutes(total)} in all")

    checks = [c.name for c in settings.uptime.checks]
    summary = safely(sources["uptime_summary"], checks) or {}
    week_pct = {name: (info.get("uptime") or {}).get("7 days") for name, info in summary.items()}
    week_pct = {name: pct for name, pct in week_pct.items() if pct is not None}
    if week_pct:
        below = [f"{name} {pct:g}%" for name, pct in sorted(week_pct.items(), key=lambda item: item[1]) if pct < 100]
        lines.append(f"🖥️ Services: all {len(week_pct)} up the whole week" if not below else
                     f"🖥️ Services: {len(week_pct) - len(below)} of {len(week_pct)} up all week; " + ", ".join(below[:4]))

    devices = safely(sources["devices"])
    if devices:
        def first(device):
            return min((s["first_seen"] for s in device.get("sightings") or [] if s.get("first_seen")), default="")
        new = [d for d in devices if first(d) >= week.isoformat()]
        waiting = sum(d.get("state") == "new" for d in devices)
        text = f"📱 Devices: {len(devices)}"
        if new:
            text += f", {len(new)} new this week ({', '.join(d['name'] for d in new[:3])}{'...' if len(new) > 3 else ''})"
        if waiting:
            text += f"; {waiting} waiting for you to name or ignore"
        lines.append(text)

    alerts = safely(sources["alerts"])
    if alerts is not None:
        bad = [a for a in alerts if a.get("level") == "problem"]
        lines.append("✅ Alerts: nothing open" if not alerts else
                     f"🔔 Alerts: {len(bad)} problem{'s' if len(bad) != 1 else ''} open"
                     + (f" ({', '.join(a['title'] for a in bad[:2])})" if bad else "")
                     + (f", {len(alerts) - len(bad)} to watch" if len(alerts) > len(bad) else ""))

    statuses = safely(sources["statuses"]) or {}
    beats = ((statuses.get("heartbeats") or {}).get("detail")) or {}
    judged = {name: b["state"] for name, b in beats.items() if b.get("state") in ("ok", "late", "failed")}
    if judged:
        late = [name for name, state in judged.items() if state != "ok"]
        lines.append(f"💾 Heartbeats: all {len(judged)} on time" if not late else
                     f"💾 Heartbeats: {len(judged) - len(late)} of {len(judged)} on time; not: {', '.join(late)}")

    disks = [d for _, group in (safely(sources["disks"], statuses) or []) for d in group]
    if disks:
        flagged = [d for d in disks if problems(d, settings.health, was_hot=True)]
        temps = [d["temp"] for d in disks if d.get("temp") is not None]
        lines.append(f"💽 Disks: {len(disks)}, " + (f"{len(flagged)} need a look" if flagged else "all healthy")
                     + (f", warmest {max(temps)}°C" if temps else ""))

    home = ((statuses.get("homeassistant") or {}).get("detail")) or {}
    if home and settings.homeassistant.enabled:
        info = home.get("info") or {}
        lost, low, waiting = info.get("offline") or [], info.get("batteries") or [], info.get("updates") or []
        parts = ([f"{len(lost)} device{'s' if len(lost) != 1 else ''} offline ({', '.join(d['name'] for d in lost[:3])})"]
                 if lost else []) + ([f"{len(low)} low batter{'ies' if len(low) != 1 else 'y'}"] if low else []) \
            + ([f"{len(waiting)} update{'s' if len(waiting) != 1 else ''} waiting"] if waiting else [])
        lines.append("🏠 Smart home: " + ("not answering" if home.get("failures", 0) >= 2 else
                                          ", ".join(parts) or "every device answering"))

    upses = (((statuses.get("ups") or {}).get("detail")) or {}).get("upses") or {}
    for name, ups in list(upses.items())[:2]:
        charge = f", {ups['charge']:.0f}% charged" if ups.get("charge") is not None else ""
        lines.append(f"🔋 UPS {name}: {ups.get('state', '?')}{charge}")

    from lanxang.clock import day, local, stamp

    span = (f"{day(local(week, settings.display)[0], settings.display)} to "
            f"{day(local(now, settings.display)[0], settings.display)}, sent {stamp(now, settings.display, date=False)}")
    return f"**📋 Lanxang: your week**\n{span}\n" + "\n".join(f"• {line}" for line in lines or ["nothing to report yet"])


def _sources():

    from lanxang.monitoring import internet
    from lanxang.monitoring.uptime import UptimeStore
    from lanxang.web.metrics import _sources as metric_sources

    base, uptime = metric_sources(), UptimeStore()

    def internet_rows(since):
        router = dict(uptime.history(internet.ROUTER, since))
        return [(at, ok, router.get(at)) for at, ok in uptime.history(internet.INTERNET, since)]

    return {**base, "uptime_summary": lambda names: uptime.summary(names, utcnow()),
            "internet_rows": internet_rows}


def run(settings, store, now, *, send=None, sources=None):
    """Send the summary when it's due. Returns the text sent, or None."""

    from lanxang import notify
    from lanxang.alerts import allowed

    if not settings.notify.weekly_summary:
        return None
    last = (((store.statuses().get("summary") or {}).get("detail")) or {}).get("sent_at")
    if not due(now, settings.notify.timezone, last):
        return None
    text = Text(build(settings, now, sources or _sources()), "summary:weekly")
    if not allowed(store, text, now):
        return None                                    # quiet hours or paused: tried again on the next scan
    if send:
        send(text)
    elif notify.configured(settings.notify):
        notify.send_now(settings.notify, text)         # already a summary: never queued for the analyst
    else:
        return None
    store.set_status("summary", True, {"sent_at": now.isoformat(timespec="seconds")}, now)
    return text


# The daily summary: at notify.daily_summary ("08:00", in notify.timezone - the alert zone, not the display one)
# one message with what changed in the last 24 hours: the Activity "What changed" items, public routes added or
# removed, and devices that went quiet. Nothing changed = nothing sent. Off while daily_summary is empty.

DAILY_LINES = 15                      # more than this folds into "... and N more"
BASELINE_DAYS = 2                     # a "gone quiet" baseline older than this is dropped, not diffed


def daily_due(now, tz, at, last_sent):
    """True once local time has reached at ("HH:MM") and nothing went out on this local date (last_sent: "YYYY-MM-DD")."""

    from lanxang.alerts.quiet import local

    if not at:
        return False
    here = local(now, tz)
    hour, minute = map(int, at.split(":"))
    return (here.hour, here.minute) >= (hour, minute) and last_sent != here.date().isoformat()


def build_daily(settings, now, sources, last_quiet):
    """(text, quiet device ids); text is None when nothing changed. last_quiet None (first run) = no baseline yet,
    so today's quiet devices are taken as known rather than listed as newly quiet.
    sources: changes_feed.collect's {"alerts", "devices", "changes"} plus "routes": f(moment) -> route snapshot."""

    from lanxang.clock import hhmm, local, stamp
    from lanxang.web import changes_feed

    since = now - timedelta(hours=24)
    display = settings.display

    def safely(read, *args):
        try:
            return read(*args)
        except Exception:
            return None

    lines = [f"{hhmm(local(at, display)[0], display)} {text}"
             for at, _, text, _ in reversed(changes_feed.collect(now, "24h", sources))]

    then = safely(sources["routes"], since) or []
    if then:                                                 # no snapshot a day ago (fresh install): no diff
        def hosts(routes):
            return {h for r in routes for h in r.get("hosts") or []}
        before, after = hosts(then), hosts(safely(sources["routes"], now) or [])
        lines += [f"Route added: {h}" for h in sorted(after - before)]
        lines += [f"Route removed: {h}" for h in sorted(before - after)]

    devices = safely(sources["devices"]) or []
    quiet = sorted(d["id"] for d in devices if d.get("status") == "quiet" and d.get("state") == "known")
    if last_quiet is not None:
        lines += [f"Gone quiet: {d['name']}" for d in devices if d["id"] in set(quiet) - set(last_quiet)]

    if not lines:
        return None, quiet                                   # waiting updates alone don't make a summary
    if len(lines) > DAILY_LINES:
        lines = lines[:DAILY_LINES - 1] + [f"... and {len(lines) - DAILY_LINES + 1} more on the Activity page"]
    updates = safely(sources["updates"]) if "updates" in sources else None
    if updates:
        lines.append(updates)
    span = f"{stamp(since, display)} – {stamp(now, display)}"
    return f"**📋 Lanxang: yesterday**\n{span}\n" + "\n".join(f"• {line}" for line in lines), quiet


def _daily_sources():

    from lanxang.alerts import AlertStore
    from lanxang.devices.store import InventoryStore
    from lanxang.knowledge.queries import KnowledgeQueries
    from lanxang.posture.store import PostureStore
    from lanxang.web import changes_feed

    query = KnowledgeQueries()
    return {"alerts": lambda at, days: AlertStore().listing(at, days), "devices": InventoryStore().devices,
            "changes": lambda since: [(at, kind, payload) for kind in changes_feed.CHANGE_EVENTS
                                      for at, payload in query.events_since([kind], since)],
            "routes": PostureStore().routes_at, "updates": _updates_line,
            "expected": lambda at: AlertStore().expected(at)}


def _updates_line():

    from lanxang.clock import utcnow
    from lanxang.config import load_config
    from lanxang.updates import overview, summary_line

    return summary_line(overview(load_config(), utcnow()))


def _expected_facts(sources, now, tz):
    """The owner's active expected rules for the brief, dates in the alerts' time zone; [] when unreadable - never
    fails the brief."""

    from lanxang.alerts import expected_day

    try:
        rules = sources["expected"](now) if "expected" in sources else []
    except Exception:
        return []
    day = lambda moment: expected_day(moment, tz) if moment else None
    return [{"title": r["title"], "reason": r["reason"], "since": day(r["since"]), "until": day(r["until"]),
             "seen_today": r["seen_today"], "ending_soon": r["ending_soon"]} for r in rules]


def _analyst_daily(settings, body, now, sources=None):
    """The daily summary with the analyst's brief on top (the plain summary stays underneath), or None."""

    from lanxang.intelligence import analyst

    if not analyst.enabled(settings):
        return None
    known = analyst.facts([], access=analyst.access_facts(settings, now - timedelta(days=1)), daily=body,
                          expected=_expected_facts(sources or {}, now, settings.notify.timezone))
    result = analyst.brief(settings, known)
    return analyst.render(result, body) if result else None


def run_daily(settings, store, now, *, send=None, sources=None):
    """Send the daily summary when it's due. Returns the text sent, or None."""

    from lanxang import notify
    from lanxang.alerts import allowed
    from lanxang.alerts.quiet import local

    at, tz = settings.notify.daily_summary, settings.notify.timezone
    detail = ((store.statuses().get("summary_daily") or {}).get("detail")) or {}
    if not daily_due(now, tz, at, detail.get("date")):
        return None
    today, last = local(now, tz).date(), detail.get("date")
    fresh = last and (today - date.fromisoformat(last)).days <= BASELINE_DAYS      # off for weeks: start over
    sources = sources or _daily_sources()
    body, quiet = build_daily(settings, now, sources, detail.get("quiet") if fresh else None)
    text = Text(body, "summary:daily") if body else None
    if text is not None:
        if not allowed(store, text, now):
            return None                                # quiet hours or paused: tried again on the next scan
        text = Text(_analyst_daily(settings, body, now, sources) or body, "summary:daily")
        if send:
            send(text)
        elif notify.configured(settings.notify):
            notify.send_now(settings.notify, text)     # already a summary: never queued for the analyst
        else:
            return None
    sent_at = now.isoformat(timespec="seconds") if text is not None else detail.get("sent_at")
    store.set_status("summary_daily", True, {"sent_at": sent_at, "date": today.isoformat(), "quiet": quiet}, now)
    return text
