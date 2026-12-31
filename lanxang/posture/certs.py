"""
Certificate watch (lanxang certs check -> Posture page, Public exposure tab): once a day, opens a
TLS connection to every public hostname - the Traefik routes Lanxang already reads plus
security.cert_hosts - the way a browser would, and reads the certificate's expiry date.

Levels per host: ok, soon (cert_warn_days or fewer left), urgent (cert_urgent_days or fewer, or
expired), invalid (the browser would refuse it: wrong name, untrusted issuer), unreachable (no
alert - outages are the health checks' job). One alert per host each time its level gets worse,
and a "Resolved" once it is back to ok.
"""

import socket
import ssl
from datetime import datetime, timedelta, timezone

from lanxang.alerts import Text

ALERTING = ("soon", "urgent", "invalid")
RANK = {"ok": 0, "unreachable": 0, "soon": 1, "invalid": 2, "urgent": 3}
CHECK_EVERY = timedelta(hours=24)


def _expiry(der):

    from cryptography import x509

    cert = x509.load_der_x509_certificate(der)
    issuer = cert.issuer.get_attributes_for_oid(x509.NameOID.ORGANIZATION_NAME) or \
        cert.issuer.get_attributes_for_oid(x509.NameOID.COMMON_NAME)

    return cert.not_valid_after_utc, (issuer[0].value if issuer else "")


def fetch(host, port=443, timeout=5.0):
    """{"expires": datetime (UTC), "issuer": str, "error": "" | "invalid: ..." | "unreachable: ..."}"""

    def handshake(context):
        with socket.create_connection((host, port), timeout=timeout) as raw:
            with context.wrap_socket(raw, server_hostname=host) as tls:
                return tls.getpeercert(binary_form=True)

    try:
        expires, issuer = _expiry(handshake(ssl.create_default_context()))
        return {"expires": expires, "issuer": issuer, "error": ""}
    except ssl.SSLCertVerificationError as error:
        reason = f"invalid: {error.verify_message or error.reason}"
    except (OSError, ssl.SSLError) as error:
        return {"expires": None, "issuer": "", "error": f"unreachable: {error}"}

    loose = ssl.create_default_context()      # still read the date of a cert a browser would refuse
    loose.check_hostname, loose.verify_mode = False, ssl.CERT_NONE
    try:
        expires, issuer = _expiry(handshake(loose))
    except (OSError, ssl.SSLError, ValueError):
        expires, issuer = None, ""

    return {"expires": expires, "issuer": issuer, "error": reason}


def hosts(routes, extra):
    """Plain hostnames from the Traefik routes (wildcards and regex rules skipped) plus security.cert_hosts."""

    names = {h.strip().lower() for r in routes for h in r.get("hosts", []) if h and not set(h) & set("*{}")}

    return sorted(names | {h.strip().lower() for h in extra if h.strip()})


def level(result, now, warn_days, urgent_days):

    if result["error"].startswith("unreachable"):
        return "unreachable", None
    days = (result["expires"] - now).days if result["expires"] else None
    if days is not None and days <= urgent_days:
        return "urgent", days
    if result["error"]:
        return "invalid", days
    if days is not None and days <= warn_days:
        return "soon", days

    return "ok", days


def _date(value, display):
    """An expiry (ISO text) as a date in the display: format and zone."""

    from lanxang.clock import day, local, parse

    moment = parse(value)
    return day(local(moment, display)[0], display) if moment else value[:10]


def _text(host, entry, display=None):

    days = entry["days"]
    if entry["level"] == "invalid":
        return f"**🔒 Certificate not trusted: {host}**\n• {entry['error'][len('invalid: '):]}\n\nSee Lanxang → Security."
    when = "expired" if days < 0 else "expires today" if days == 0 else f"expires in {days} day{'s' * (days != 1)}"
    icon = "🔴" if entry["level"] == "urgent" else "🟡"
    return (f"**{icon} Certificate {when}: {host}**\n• {_date(entry['expires'], display)}"
            + (f", issued by {entry['issuer']}" if entry["issuer"] else "") + "\n\nSee Lanxang → Security.")


def assess(previous, results, now, warn_days, urgent_days, display=None):
    """(alert texts, {host: entry}) - alerts when a host's level gets worse, resolves when back to ok."""

    old, entries, texts = previous or {}, {}, []
    for host, result in results.items():
        name, days = level(result, now, warn_days, urgent_days)
        entries[host] = {"level": name, "days": days, "issuer": result["issuer"], "error": result["error"],
                         "expires": result["expires"].isoformat() if result["expires"] else ""}
        before = (old.get(host) or {}).get("alerted")         # last level alerted about, kept while unreachable
        entries[host]["alerted"] = name if name in ALERTING else before if name == "unreachable" else None
        if name in ALERTING and RANK[name] > RANK.get(before or "ok", 0):
            texts.append(Text(_text(host, entries[host], display), f"certs:cert:{host}"))
        elif name == "ok" and before:
            texts.append(Text(f"**✅ Resolved: certificate for {host}**\n• valid for {days} more days", f"certs:cert:{host}"))

    return texts, entries


def due(detail, now):

    checked = (detail or {}).get("checked_at")
    return not checked or now - datetime.fromisoformat(checked) >= CHECK_EVERY


def run(settings, store, now, *, get=fetch, send=None, force=False):
    """One daily check (skipped inside 24 h unless force). Status source 'certs'. Returns (texts, detail)."""

    from lanxang import notify

    config = settings.security
    previous = ((store.statuses().get("certs") or {}).get("detail")) or {}
    if not force and not due(previous, now):
        return [], previous

    utc = now.replace(tzinfo=timezone.utc)
    results = {host: get(host, timeout=config.cert_timeout)
               for host in hosts(store.latest_routes(), config.cert_hosts)}
    texts, entries = assess(previous.get("hosts"), results, utc, config.cert_warn_days, config.cert_urgent_days,
                             settings.display)
    from lanxang.alerts import issue, report
    found = []
    for host, entry in entries.items():
        if entry["level"] in ALERTING:
            title = _text(host, entry, settings.display).split("\n", 1)[0].replace("**", "")
            found.append(issue("cert", host, title.split(" ", 1)[1], entry["error"] or f"expires {_date(entry['expires'], settings.display)}",
                               href="/posture"))
        elif entry["level"] == "unreachable":
            found.append(issue("cert", host, f"Couldn't check the certificate for {host}", entry["error"],
                               "watch", "/posture"))
    report("certs", found, now, store)
    from lanxang.alerts import allowed
    for text in texts:
        if not allowed(store, text, now):
            continue
        if send:
            send(text)
        elif notify.configured(settings.notify):
            notify.send(settings.notify, text)
    detail = {"checked_at": now.isoformat(timespec="minutes"), "hosts": entries}
    store.set_status("certs", not any(e["level"] in ALERTING for e in entries.values()), detail, now)

    return texts, detail
