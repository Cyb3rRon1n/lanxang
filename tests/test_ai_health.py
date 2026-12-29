from datetime import datetime, timedelta

import pytest
import requests

from lanxang.alerts import AlertStore
from lanxang.config.models import LanxangConfig
from lanxang.intelligence import analyst, health
from lanxang.intelligence.providers.base import AIProviderError
from lanxang.intelligence.providers.ollama_provider import OllamaProvider

NOW = datetime(2026, 12, 29, 12)


def _open(engine):
    return [a["title"] for a in AlertStore(engine).listing(NOW)["watch"]]


def test_three_failures_in_a_row_show_and_one_good_answer_clears(temp_db):
    for _ in range(2):
        health.record("error: timed out", NOW)
    assert health.failing() is None and _open(temp_db) == []
    health.record("error: timed out", NOW)
    assert health.failing() == (3, "error: timed out") and _open(temp_db) == ["The AI model isn't giving usable answers"]
    health.record("", NOW)
    assert health.failing() is None and _open(temp_db) == []


def test_only_the_job_that_failed_waits(temp_db):
    health.record("x", NOW, job="brief")
    assert not health.wait("checkup", NOW)
    health.record("x", NOW, job="checkup")
    assert health.wait("checkup", NOW + timedelta(hours=5)) and not health.wait("checkup", NOW + timedelta(hours=7))


def test_the_analyst_reports_how_it_went(temp_db):
    class Broken:
        def structured(self, *args, **kwargs):
            raise AIProviderError("timed out")

    for _ in range(3):
        assert analyst.brief(LanxangConfig(), {}, Broken()) is None
    assert health.failing() == (3, "error: timed out")


@pytest.mark.parametrize("fault", ["cut off", "timeout"])
def test_a_runaway_or_stuck_model_is_reloaded(monkeypatch, fault):
    asked = []

    class Reply:
        def raise_for_status(self):
            pass

        def json(self):
            return {"message": {"content": '{"headline": "pomp pomp'}, "done_reason": "length"}

    def post(url, json=None, timeout=None):
        asked.append((url.rsplit("/", 1)[1], json))
        if fault == "timeout" and url.endswith("/api/chat"):
            raise requests.exceptions.Timeout()
        return Reply()

    monkeypatch.setattr(requests, "post", post)
    with pytest.raises(AIProviderError):
        OllamaProvider("small", "http://ai.example.org").structured("s", {}, {}, max_tokens=400)
    assert asked[0][1]["options"] == {"num_predict": 400}
    assert asked[1] == ("generate", {"model": "small", "keep_alive": 0})


def test_the_scan_loop_leaves_a_failing_model_alone_but_a_person_can_ask(temp_db, isolated_cwd, monkeypatch):
    from typer.testing import CliRunner

    from lanxang.cli import ai
    from lanxang.cli.main import app
    from lanxang.clock import utcnow

    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  provider: ollama\n")
    monkeypatch.setattr(ai.KnowledgeQueries, "latest_environment", lambda self: {"docker": {}})
    asked = []

    def ask(settings):
        asked.append(1)
        raise AIProviderError("still broken")

    monkeypatch.setattr(ai, "get_provider", ask)
    health.record("x", utcnow(), job="checkup")
    monkeypatch.setenv("LANXANG_NOTIFY_BATCH", "1")
    assert CliRunner().invoke(app, ["analyze", "--json"]).exit_code == 1 and asked == []
    monkeypatch.delenv("LANXANG_NOTIFY_BATCH")
    assert CliRunner().invoke(app, ["analyze", "--json"]).exit_code == 1 and asked == [1]
