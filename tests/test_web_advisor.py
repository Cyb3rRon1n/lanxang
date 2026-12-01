from datetime import datetime

import pytest

from lanxang.config import local
from lanxang.config.loader import load_config
from lanxang.intelligence import advisor
from lanxang.web import advisor_page, api


NOW = datetime(2026, 12, 1, 12, 0, 0)


@pytest.fixture(autouse=True)
def quiet(temp_db, isolated_cwd, monkeypatch):
    """No real host, no real Ollama: the machine is unknown until a test chooses one."""

    monkeypatch.setattr(advisor, "local_ips", lambda: set())
    monkeypatch.setattr(advisor_page, "installed_models", lambda host: ["llama3.1:8b"])
    monkeypatch.setattr(advisor_page, "utcnow", lambda: NOW)


class FakeJobs:

    def __init__(self, ok=True, message="started"):
        self.ok, self.message, self.started = ok, message, []

    def state(self):
        return {"kind": None, "model": None, "running": False, "percent": None, "detail": "", "error": None,
                "finished_at": None}

    def start_pull(self, settings, model):
        self.started.append(("pull", model))
        return self.ok, self.message

    start_test = start_pull


def post(path, body):

    return api.handle("POST", path, body)


def test_get_advisor_without_detection_shows_reason_and_choices():
    local.save_settings({"intelligence": {"ollama_host": "http://192.0.2.50:11434"}})
    status, view = api.handle("GET", "/api/advisor")

    assert status == 200
    assert view["hardware"] is None and view["advice"] is None
    assert "add it under Updates" in view["reason"]
    assert {"key": "12", "label": "12 GB GPU"} in view["choices"]


def test_choose_then_advice_for_12gb():
    status, view = post("/api/advisor/choose", {"key": "12"})

    assert status == 200
    assert view["hardware"]["source"] == "you" and view["hardware"]["line"] == "12 GB GPU, chosen by you"
    assert view["advice"]["suggested"]["model"] == "llama3.1:8b"
    assert view["advice"]["suggested"]["installed"] is True
    assert api.handle("GET", "/api/advisor")[1]["advice"]["suggested"]["model"] == "llama3.1:8b"


def test_choose_unknown_key_is_400():

    assert post("/api/advisor/choose", {"key": "99"}) == (400, {"error": "unknown choice"})


def test_rows_carry_scores_and_where_they_were_measured():
    post("/api/advisor/choose", {"key": "12"})
    rows = api.handle("GET", "/api/advisor")[1]["advice"]["rows"]

    assert set(rows[0]["scores"]) == {"correct", "facts", "mentions", "calm", "reliable"}
    assert rows[0]["measured_on"] and rows[0]["date"]


def test_detect_reports_the_reason(monkeypatch):
    monkeypatch.setattr(advisor, "detect", lambda settings, now: (None, "couldn't read gpu-box: timed out"))
    status, view = post("/api/advisor/detect", {})

    assert status == 200 and view["reason"] == "couldn't read gpu-box: timed out"


@pytest.mark.parametrize("action", ["pull", "test"])
def test_pull_and_test_reject_bad_names(monkeypatch, action):
    monkeypatch.setattr(advisor_page.jobs, "JOBS", FakeJobs())

    for bad in ("", "a b", "x;rm", None, 5, "m" * 101):
        assert post(f"/api/advisor/{action}", {"model": bad})[0] == 400


def test_pull_starts_and_busy_is_409(monkeypatch):
    fake = FakeJobs()
    monkeypatch.setattr(advisor_page.jobs, "JOBS", fake)

    assert post("/api/advisor/pull", {"model": "llama3.1:8b"})[0] == 200
    assert fake.started == [("pull", "llama3.1:8b")]

    monkeypatch.setattr(advisor_page.jobs, "JOBS", FakeJobs(False, "busy: downloading x (4%)"))

    assert post("/api/advisor/test", {"model": "llama3.1:8b"}) == (409, {"error": "busy: downloading x (4%)"})


def test_use_saves_model_and_optionally_the_analyst():
    assert post("/api/advisor/use", {"model": "llama3.1:8b"})[0] == 200
    assert load_config().intelligence.model == "llama3.1:8b" and load_config().intelligence.analyst is False

    assert post("/api/advisor/use", {"model": "qwen3:14b", "analyst": True})[0] == 200
    assert load_config().intelligence.model == "qwen3:14b" and load_config().intelligence.analyst is True


def test_use_rejects_bad_name():

    assert post("/api/advisor/use", {"model": "a b"})[0] == 400


def test_use_locked_model_is_409(isolated_cwd):
    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  model: qwen3:8b\n")

    status, payload = post("/api/advisor/use", {"model": "llama3.1:8b"})

    assert status == 409 and "edit it there" in payload["error"]


def test_use_with_locked_analyst_saves_only_the_model(isolated_cwd):
    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  analyst: false\n")

    status, payload = post("/api/advisor/use", {"model": "llama3.1:8b", "analyst": True})

    assert status == 200 and "left as it is" in payload["message"]
    assert load_config().intelligence.model == "llama3.1:8b" and load_config().intelligence.analyst is False


def test_tags_unreachable_still_returns_advice(monkeypatch):
    monkeypatch.setattr(advisor_page, "installed_models", lambda host: None)
    view = post("/api/advisor/choose", {"key": "12"})[1]

    assert view["installed_known"] is False
    assert view["advice"]["suggested"]["model"] == "llama3.1:8b"
    assert view["advice"]["suggested"]["installed"] is None


def test_job_poll_is_cheap(monkeypatch):
    monkeypatch.setattr(advisor_page, "build_view", lambda *a, **k: pytest.fail("looked up hardware"))

    status, payload = api.handle("GET", "/api/advisor?job=1")

    assert status == 200 and list(payload) == ["job"]


def test_unknown_advisor_action_is_404():

    assert post("/api/advisor/nope", {}) == (404, {"error": "not found"})


def test_chosen_lines_read_plainly():
    for key, line in (("12", "12 GB GPU, chosen by you"), ("cpu", "CPU only, chosen by you"),
                      ("unified", "64-128 GB unified memory, chosen by you")):
        assert post("/api/advisor/choose", {"key": key})[1]["hardware"]["line"] == line


def test_detected_line_names_gpus_and_source():
    hw = {"gpus": [{"name": "NVIDIA GeForce RTX 4070", "memory_mb": 12282, "used_mb": None}], "ram_mb": 32000,
          "unified": False, "source": "ssh", "machine": "gpu-box", "at": NOW.isoformat()}
    advisor_page.PostureStore().set_status(advisor.STATUS, True, hw, NOW)

    assert api.handle("GET", "/api/advisor")[1]["hardware"]["line"] == "RTX 4070 12 GB, detected over SSH"


def test_script_copy_and_poll_guards():

    for text in ('"Fits, slow"', "Ollama didn't answer, so Download is unavailable; showing ratings only.",
                 "Signed out - reload the page", "if (view.pending) refresh()"):
        assert text in advisor_page.SCRIPT
