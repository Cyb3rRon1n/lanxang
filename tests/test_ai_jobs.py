import json

import pytest

from lanxang.config.models import LanxangConfig
from lanxang.intelligence.jobs import Jobs, JobError, pull_stream
from lanxang.posture.store import PostureStore


class FakeResponse:

    def __init__(self, lines):
        self.lines = [json.dumps(line).encode() + b"\n" for line in lines]

    def __iter__(self):
        return iter(self.lines)

    def close(self):
        pass


def fake_urlopen(lines, seen=None):

    def urlopen(request, timeout=None):
        if seen is not None:
            seen.append((request.full_url, json.loads(request.data)))
        return FakeResponse(lines)

    return urlopen


class Inline:
    """Thread stand-in that runs the job right away."""

    def __init__(self, target, args, daemon):
        self.target, self.args = target, args

    def start(self):
        self.target(*self.args)


class Idle(Inline):
    def start(self):
        pass


PULL = [{"status": "pulling manifest"},
        {"status": "pulling abc", "digest": "sha256:abc", "total": 100, "completed": 42},
        {"status": "success"}]


def jobs(events=None, **kwargs):
    kwargs.setdefault("thread_factory", Inline)
    return Jobs(publish=lambda kind, payload: events.append((kind, payload)) if events is not None else None, **kwargs)


def test_pull_stream_parses_progress_and_success():
    seen = []
    lines = list(pull_stream("http://h:11434/", "m:1", urlopen=fake_urlopen(PULL, seen)))
    assert [line["status"] for line in lines] == ["pulling manifest", "pulling abc", "success"]
    assert seen == [("http://h:11434/api/pull", {"model": "m:1", "stream": True})]


def test_pull_stream_error_line_raises():
    error = {"error": "pull model manifest: file does not exist"}
    with pytest.raises(JobError, match="file does not exist"):
        list(pull_stream("http://h", "m", urlopen=fake_urlopen([{"status": "x"}, error])))


def test_pull_stream_connection_error_raises():
    def urlopen(request, timeout=None):
        raise OSError("refused")

    with pytest.raises(JobError, match="refused"):
        list(pull_stream("http://h", "m", urlopen=urlopen))


def test_second_start_is_busy():
    job = jobs(thread_factory=Idle, urlopen=fake_urlopen(PULL))
    assert job.start_pull(LanxangConfig(), "m:1") == (True, "started")
    assert job.start_pull(LanxangConfig(), "m:2") == (False, "busy: downloading m:1 (…)")
    job._update(percent=42)
    assert job.start_test(LanxangConfig(), "m:2") == (False, "busy: downloading m:1 (42%)")

    other = jobs(thread_factory=Idle)
    other.start_test(LanxangConfig(), "t:1")
    assert other.start_pull(LanxangConfig(), "m")[1] == "busy: testing t:1 (…)"
    other._update(detail="7/20 cases")
    assert other.start_pull(LanxangConfig(), "m")[1] == "busy: testing t:1 (7/20)"


def test_pull_job_done_reports_progress():
    events = []
    job = jobs(events, urlopen=fake_urlopen(PULL))
    job.start_pull(LanxangConfig(), "m:1")
    state = job.state()
    assert (state["kind"], state["model"], state["running"], state["percent"], state["error"]) == ("pull", "m:1", False, 100, None)
    assert state["detail"] == "success" and state["finished_at"]
    assert [(k, p["result"]) for k, p in events] == [("atlas.ai.model_pull", "started"), ("atlas.ai.model_pull", "done")]


def test_pull_job_failed_keeps_reason_and_allows_retry():
    events = []
    job = jobs(events, urlopen=fake_urlopen([{"error": "no such model"}]))
    job.start_pull(LanxangConfig(), "m")
    state = job.state()
    assert not state["running"] and state["error"] == "no such model" and state["model"] == "m"
    assert events[-1][1] == {"model": "m", "host": "http://localhost:11434", "result": "failed", "error": "no such model"}

    job.urlopen = fake_urlopen(PULL)
    assert job.start_pull(LanxangConfig(), "m") == (True, "started")
    assert job.state()["error"] is None


def test_pull_without_success_is_a_failure():
    job = jobs(urlopen=fake_urlopen([{"status": "pulling manifest"}]))
    job.start_pull(LanxangConfig(), "m")
    assert "without finishing" in job.state()["error"]


def test_bad_model_name_refused():
    job = jobs(thread_factory=Idle)
    assert job.start_pull(LanxangConfig(), 'x"><script>') == (False, "not a model name")
    assert job.start_test(LanxangConfig(), "") == (False, "not a model name")
    assert job.state()["kind"] is None


def _result(problem):
    return {"model": "m", "overall": 80, "label": "good", "cases": [{"problem": problem}] * 3}


def test_test_job_saves_only_when_reached(temp_db):
    seen = []

    def run(settings, provider, pause, progress):
        seen.append(settings.intelligence.model)
        progress(3, 20, {})
        return _result("")

    config = LanxangConfig()
    events = []
    job = jobs(events, run=run, provider=object())
    job.start_test(config, "m:1")
    state = job.state()
    assert state["error"] is None and state["percent"] == 15 and state["detail"] == "3/20 cases"
    assert "analyst_test:m:1" in PostureStore().statuses()
    assert seen == ["m:1"] and config.intelligence.model != "m:1"
    assert events[-1] == ("atlas.ai.model_test", {"model": "m:1", "result": "done", "overall": 80, "label": "good"})

    bad = jobs(run=lambda settings, provider, pause, progress: _result("error: refused"), provider=object())
    bad.start_test(config, "m:2")
    assert "error: refused" in bad.state()["error"]
    assert "analyst_test:m:2" not in PostureStore().statuses()
