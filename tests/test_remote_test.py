import threading
import time

import pytest

from lanxang.alerts import remote_test
from lanxang.config import local

NTFY = {"ntfy": {"url": "https://ntfy.example.org", "topic": "home"}}


@pytest.fixture
def rig(tmp_path, monkeypatch):
    """Two networks sharing one inventory folder: the page's (this thread) and the scanner's (any other thread)."""

    sent, page = [], threading.current_thread()
    monkeypatch.setattr(local, "SETTINGS_FILE", tmp_path / "inventory" / "settings.yaml")
    monkeypatch.setattr(remote_test, "POLL", 0.01)
    monkeypatch.setattr(remote_test, "_network", lambda: "net:page" if threading.current_thread() is page else "net:host")

    def send_each(config, text):
        where = "page" if threading.current_thread() is page else "scanner"
        sent.append((where, config.ntfy.topic, text))
        return [("ntfy", where == "scanner", "" if where == "scanner" else "unknown host")]
    monkeypatch.setattr("lanxang.notify.send_each", send_each)
    return sent


def _scanner(tmp_path):

    local._write(remote_test._path(remote_test.HERE), '{"network": "net:host", "at": %f}' % time.time(), 0o600)

    def loop():
        for _ in range(300):
            if remote_test.answer():
                return
            time.sleep(0.01)
    thread = threading.Thread(target=loop)
    thread.start()
    return thread


def test_a_test_alert_is_sent_by_the_scanner_when_it_is_on_another_network(rig, tmp_path):
    thread = _scanner(tmp_path)
    assert remote_test.send(NTFY, "hello") == (True, "")
    thread.join()
    assert rig == [("scanner", "home", "hello")]
    assert [p.name for p in (tmp_path / "inventory").iterdir()] == ["scanner.json"]      # nothing with a token stays


def test_the_page_sends_it_itself_without_a_scanner_or_on_the_same_network(rig, tmp_path):
    assert remote_test.send(NTFY, "a") == (False, "unknown host")                        # no scanner file
    for found in ('{"network": "net:page", "at": %f}' % time.time(), '{"network": "net:host", "at": 5}', "broken"):
        local._write(remote_test._path(remote_test.HERE), found, 0o600)
        assert remote_test.send(NTFY, "b") == (False, "unknown host")
    assert {where for where, *_ in rig} == {"page"}


def test_a_scanner_that_never_answers_is_reported_and_leaves_no_file(rig, tmp_path):
    local._write(remote_test._path(remote_test.HERE), '{"network": "net:host", "at": %f}' % time.time(), 0o600)
    ok, error = remote_test.send(NTFY, "x", wait=0.05)
    assert not ok and "lanxang-scan" in error and rig == []
    assert not remote_test._path(remote_test.REQUEST).exists()


def test_the_request_is_private_and_an_old_one_is_dropped(rig, tmp_path):
    remote_test._write(remote_test.REQUEST, {"id": "1", "at": 5, "channel": NTFY, "text": "old"})
    assert remote_test._path(remote_test.REQUEST).stat().st_mode & 0o777 == 0o600
    assert remote_test.answer() and rig == [] and not remote_test._path(remote_test.REQUEST).exists()
    assert not remote_test.answer()
