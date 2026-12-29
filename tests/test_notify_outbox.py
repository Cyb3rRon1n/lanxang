from datetime import datetime, timedelta

import pytest

from lanxang import notify
from lanxang.alerts import Text, outbox
from lanxang.config.models import LanxangConfig, NotifyConfig

NOW = datetime(2026, 11, 30, 12)


def _left(box):
    return [(m["text"], m["created_at"]) for m in box.pending()]


def _sent(into):
    return lambda text: into.append(text) or (True, "")


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr("lanxang.clock.utcnow", lambda: NOW)


@pytest.fixture
def loop(isolated_cwd, temp_db, monkeypatch):
    """The scan loop with the analyst on; send_now records instead of sending."""
    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  provider: ollama\n  analyst: true\n")
    monkeypatch.setenv(outbox.BATCH_ENV, "1")
    monkeypatch.setattr(notify, "_stale_flushed", False)
    sent = []
    monkeypatch.setattr(notify, "send_now", lambda config, text: sent.append(text) or (True, ""))
    return sent


def test_the_scan_loop_queues_while_the_analyst_is_on(loop):
    assert notify.send(NotifyConfig(), Text("**A**", "k:1", 3)) == (True, "")
    assert loop == []
    assert [(m["text"], m["key"], m["device_id"]) for m in outbox.Outbox().pending()] == [("**A**", "k:1", 3)]


def test_without_the_variable_or_the_analyst_it_sends_now(loop, isolated_cwd, monkeypatch):
    monkeypatch.delenv(outbox.BATCH_ENV)
    notify.send(NotifyConfig(), "a")
    monkeypatch.setenv(outbox.BATCH_ENV, "1")
    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  provider: ollama\n")
    notify.send(NotifyConfig(), "b")
    assert loop == ["a", "b"] and outbox.Outbox().pending() == []


def test_a_broken_outbox_sends_now(loop, monkeypatch):
    def broken(self, text, now):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(outbox.Outbox, "add", broken)
    assert notify.send(NotifyConfig(), "a") == (True, "")
    assert loop == ["a"]


def test_a_stale_outbox_goes_out_raw_before_queueing(loop, monkeypatch):
    box = outbox.Outbox()
    box.add(Text("old-1", "k:1"), NOW - timedelta(hours=1))
    box.add(Text("old-2", "k:2"), NOW - timedelta(hours=1))
    monkeypatch.setattr("lanxang.clock.utcnow", lambda: NOW)
    notify.send(NotifyConfig(), "new")
    late = "\n• sent late: this is from 2026-11-30 11:00 UTC"
    assert loop == ["old-1" + late, "old-2" + late]
    assert [m["text"] for m in box.pending()] == ["new"]


def test_flush_sends_one_as_is_and_several_as_one_brief(temp_db):
    box, sent = outbox.Outbox(temp_db), []
    assert outbox.flush(LanxangConfig(), box, _sent(sent)) == (0, [])
    box.add(Text("only", "k:1", 3), NOW)
    assert outbox.flush(LanxangConfig(), box, _sent(sent)) == (1, [])
    assert sent[0] == "only" and sent[0].key == "k:1" and sent[0].device_id == 3
    box.add(Text("a", "k:1"), NOW)
    box.add(Text("b", "k:2"), NOW)
    assert outbox.flush(LanxangConfig(), box, _sent(sent), brief=lambda messages: f"brief of {len(messages)}") == (1, [])
    assert sent[-1] == "brief of 2" and sent[-1].key == "analyst:batch" and box.pending() == []


def test_flush_sends_raw_when_the_analyst_has_nothing(temp_db):
    box, sent = outbox.Outbox(temp_db), []
    box.add(Text("a", "k:1"), NOW)
    box.add(Text("b", "k:2"), NOW)
    assert outbox.flush(LanxangConfig(), box, _sent(sent), brief=lambda messages: None) == (2, [])
    assert sent == ["a", "b"]


def test_flush_with_the_analyst_off_never_asks_the_model(temp_db, monkeypatch):
    box, sent = outbox.Outbox(temp_db), []
    box.add(Text("a", "k:1"), NOW)
    box.add(Text("b", "k:2"), NOW)
    monkeypatch.setattr("lanxang.intelligence.analyst.brief", lambda *a, **k: pytest.fail("asked the model"))
    outbox.flush(LanxangConfig(), box, _sent(sent))
    assert sent == ["a", "b"]


def test_flush_writes_the_brief_from_the_queued_facts(temp_db, monkeypatch):
    from lanxang.intelligence import analyst
    seen = {}

    def fake(settings, known_facts, provider=None):
        seen.update(known_facts)
        return analyst.Brief("watch", "Two things", ["**nas** opened a port."], "")

    monkeypatch.setattr(analyst, "brief", fake)
    monkeypatch.setattr(analyst, "device_facts", lambda ids, store=None: [{"name": "nas", "ids": sorted(ids)}])
    box, sent = outbox.Outbox(temp_db), []
    box.add(Text("**Port on nas**", "k:1", 3), NOW)
    box.add(Text("**New device**", "k:2"), NOW)
    on = LanxangConfig(intelligence={"provider": "ollama", "analyst": True})
    assert outbox.flush(on, box, _sent(sent)) == (1, [])
    assert seen["devices"] == [{"name": "nas", "ids": [3]}] and len(seen["messages"]) == 2
    assert sent[0].startswith("**👀 Two things**") and sent[0].endswith("• Port on nas\n• New device")


def test_flush_reports_failed_deliveries(temp_db):
    box = outbox.Outbox(temp_db)
    box.add(Text("a", "k:1", 3), NOW)
    assert outbox.flush(LanxangConfig(), box, lambda text: (False, "signal: down")) == (0, ["signal: down"])
    assert [(m["text"], m["key"], m["device_id"], m["created_at"]) for m in box.pending()] == [("a", "k:1", 3, NOW)]


def test_a_raising_send_keeps_only_that_message(temp_db):
    box, sent = outbox.Outbox(temp_db), []
    for name in "abc":
        box.add(Text(name, f"k:{name}"), NOW)

    def send(text):
        sent.append(str(text))
        if text == "b":
            raise RuntimeError("smtp down")
        return True, ""

    assert outbox.flush(LanxangConfig(), box, send, brief=lambda messages: None) == (2, ["smtp down"])
    assert sent == ["a", "b", "c"] and [m["text"] for m in box.pending()] == ["b"]


def test_a_failed_brief_keeps_the_originals(temp_db):
    box = outbox.Outbox(temp_db)
    box.add(Text("a", "k:1"), NOW)
    box.add(Text("b", "k:2"), NOW)
    assert outbox.flush(LanxangConfig(), box, lambda text: (False, "down"), brief=lambda m: "brief")[1] == ["down"]
    assert _left(box) == [("a", NOW), ("b", NOW)]


def test_cli_notify_flush_with_nothing_queued(isolated_cwd, temp_db):
    from typer.testing import CliRunner
    from lanxang.cli.main import app
    result = CliRunner().invoke(app, ["notify", "flush"])
    assert result.exit_code == 0 and "Sent" not in result.output


def test_flush_sends_raw_when_the_analyst_step_raises(temp_db, monkeypatch):
    from lanxang.intelligence import analyst

    def boom(ids, store=None):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(analyst, "device_facts", boom)
    box, sent = outbox.Outbox(temp_db), []
    box.add(Text("a", "k:1"), NOW)
    box.add(Text("b", "k:2"), NOW)
    on = LanxangConfig(intelligence={"provider": "ollama", "analyst": True})
    assert outbox.flush(on, box, _sent(sent)) == (2, [])
    assert sent == ["a", "b"]


def test_a_send_that_always_fails_leaves_every_row_with_its_age(temp_db):
    box = outbox.Outbox(temp_db)
    for name in "abc":
        box.add(Text(name, f"k:{name}"), NOW)
    outbox.flush(LanxangConfig(), box, lambda text: (False, "down"), brief=lambda m: None)
    outbox.flush(LanxangConfig(), box, lambda text: (False, "down"), brief=lambda m: "brief")
    assert _left(box) == [("a", NOW), ("b", NOW), ("c", NOW)]


def test_delivered_rows_are_deleted_and_failed_ones_remain(temp_db):
    box = outbox.Outbox(temp_db)
    for name in "abc":
        box.add(Text(name, f"k:{name}"), NOW)
    outbox.flush(LanxangConfig(), box, lambda text: (text != "b", "no"), brief=lambda m: None)
    assert _left(box) == [("b", NOW)]


def test_a_stale_flush_is_attempted_once_per_process(loop, monkeypatch):
    attempts = []
    monkeypatch.setattr(notify, "send_now", lambda config, text: attempts.append(text) or (False, "down"))
    outbox.Outbox().add(Text("old", "k:1"), NOW - timedelta(hours=1))
    monkeypatch.setattr("lanxang.clock.utcnow", lambda: NOW)
    for name in "xyz":
        notify.send(NotifyConfig(), name)
    assert len(attempts) == 1 and attempts[0].startswith("old\n")
    assert [m["text"] for m in outbox.Outbox().pending()] == ["old", "x", "y", "z"]


def test_a_big_batch_skips_the_analyst_and_goes_out_raw(temp_db):
    box, sent = outbox.Outbox(temp_db), []
    for n in range(outbox.ANALYST_MAX + 1):
        box.add(Text(f"m{n}", f"k:{n}"), NOW)

    def brief(messages):
        pytest.fail("asked the analyst")

    assert outbox.flush(LanxangConfig(), box, _sent(sent), brief=brief) == (31, [])
    assert len(sent) == 31 and box.pending() == []


NTFY = NotifyConfig(ntfy={"url": "https://ntfy.example.org", "topic": "home"})


def test_a_message_no_channel_took_is_kept_and_sent_later(temp_db, monkeypatch, caplog):
    up, sent = [False], []
    monkeypatch.setattr(notify, "send_now",
                        lambda config, text: (sent.append(str(text)) or (True, "")) if up[0] else (False, "ntfy: refused"))

    assert notify.send(NTFY, Text("**Power cut**", "ups:battery")) == (True, "")
    assert [m["key"] for m in outbox.Outbox().pending()] == ["ups:battery"] and "Power cut" in caplog.text

    up[0] = True
    monkeypatch.setattr("lanxang.clock.utcnow", lambda: NOW + timedelta(hours=2))
    notify.send(NTFY, "new")                        # no scan loop here: the next message that gets through sends it
    assert sent == ["new", "**Power cut**\n• sent late: this is from 2026-11-30 12:00 UTC"]
    assert outbox.Outbox().pending() == []


def test_a_message_that_can_neither_be_sent_nor_kept_is_reported(temp_db, monkeypatch):
    def broken(self, text, now):
        raise RuntimeError("disk full")

    monkeypatch.setattr(notify, "send_now", lambda config, text: (False, "ntfy: refused"))
    monkeypatch.setattr(outbox.Outbox, "add", broken)
    assert notify.send(NTFY, "a") == (False, "ntfy: refused")


def test_nothing_is_kept_without_a_channel(temp_db):
    assert notify.send(NotifyConfig(), "a")[0] is False
    assert outbox.Outbox().pending() == []


def test_old_messages_are_dropped_and_a_dead_channel_is_not_asked_for_each(temp_db):
    box, asked = outbox.Outbox(), []
    box.add("ancient", NOW - timedelta(days=4))
    for number in range(40):
        box.add(f"m{number}", NOW)
    assert outbox.flush(LanxangConfig(), box, send=lambda text: asked.append(text) or (False, "down"))[0] == 0
    assert asked == ["m0", "m1", "m2"] and len(box.pending()) == 40
