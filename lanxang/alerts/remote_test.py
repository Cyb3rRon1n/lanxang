"""
Setup's "Send test", sent the way real alerts are. In Docker the web page and the scanner (lanxang-scan, which sends
the alerts) are on different networks: the page reaches http://signal-cli:8080, the scanner only what the host itself
can open. A test sent by the page could pass while every real alert failed, or the other way round. So the page
leaves the test in a file for the scanner (`lanxang posture watch`, always running there) and shows its answer.
On one network - pip, systemd, one container - or with no scanner running, the page sends the test itself.

The files are in inventory/, which both share: the request can hold a token, like secrets.json there, so it is
readable only by lanxang and removed as soon as it is read.
"""

import json
import logging
import os
import secrets
import time

from lanxang.config import local

log = logging.getLogger(__name__)

HERE, REQUEST, ANSWER = "scanner.json", "test-alert.json", "test-alert-answer.json"
BEAT, FRESH = 20, 60             # the scanner says it is there this often; older than FRESH = not running
POLL, WAIT = 1, 30               # seconds; a channel's own time limit is 15


def _path(name):

    return local.SETTINGS_FILE.with_name(name)


def _network():
    """This process's network: the same text in two containers means they share one. "" where Linux can't say."""

    try:
        return os.readlink("/proc/self/ns/net")
    except OSError:
        return ""


def _read(name):

    try:
        data = json.loads(_path(name).read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write(name, data):

    local._write(_path(name), json.dumps(data), 0o600)


def _direct(channel, text):

    from lanxang import notify
    from lanxang.config.models import NotifyConfig

    errors = [error for _, ok, error in notify.send_each(NotifyConfig(**channel), text) if not ok]
    return not errors, "; ".join(errors)


# --- the page ---------------------------------------------------------------


def _scanner_elsewhere():

    found = _read(HERE)
    return bool(found.get("network")) and found["network"] != _network() and time.time() - found.get("at", 0) < FRESH


def send(channel, text, wait=WAIT):
    """(ok, error) of one test through channel, e.g. {"ntfy": {...}}."""

    if not _scanner_elsewhere():
        return _direct(channel, text)
    request_id = secrets.token_hex(8)
    _write(REQUEST, {"id": request_id, "at": time.time(), "channel": channel, "text": text})
    try:
        for _ in range(max(1, int(wait / POLL))):
            time.sleep(POLL)
            answer = _read(ANSWER)
            if answer.get("id") == request_id:
                return bool(answer.get("ok")), str(answer.get("error") or "")
        return False, "lanxang-scan, which sends the alerts, didn't answer. Is it running?"
    finally:
        _path(REQUEST).unlink(missing_ok=True)
        _path(ANSWER).unlink(missing_ok=True)


# --- the scanner ------------------------------------------------------------


def answer():
    """Send the waiting test, if there is one. True when there was."""

    request = _read(REQUEST)
    if not request:
        return False
    _path(REQUEST).unlink(missing_ok=True)
    if time.time() - request.get("at", 0) > WAIT:         # whoever asked has stopped waiting
        return True
    try:
        ok, error = _direct(request["channel"], request["text"])
    except Exception as problem:
        ok, error = False, str(problem)[:300]
    _write(ANSWER, {"id": request.get("id"), "ok": ok, "error": error})
    return True


def serve():
    """Runs for as long as the scanner does, in a thread of its own."""

    beat = 0
    while True:
        try:
            if time.time() - beat >= BEAT:
                beat = time.time()
                _write(HERE, {"network": _network(), "at": beat})
            answer()
        except Exception as error:                        # a full or read-only disk: try again, never stop
            log.warning("test alerts from Setup can't be answered: %s", error)
            time.sleep(BEAT)
        time.sleep(POLL)
