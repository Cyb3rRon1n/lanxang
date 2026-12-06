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


class FakeSock:

    def settimeout(self, value):
        self.timeout = value


class FakeConn:

    def __init__(self, lines, seen=None, connect_error=None):
        self.lines, self.seen, self.connect_error = lines, seen, connect_error
        self.sock = FakeSock()
        self.closed = False

    def connect(self):
        if self.connect_error:
            raise self.connect_error

    def request(self, method, path, body=None, headers=None):
        if self.seen is not None:
            self.seen.append((method, path, json.loads(body), self.sock.timeout))

    def getresponse(self):
        return FakeResponse(self.lines)

    def close(self):
        self.closed = True


def fake_conn(lines, seen=None, connect_error=None):

    def factory(scheme, netloc, timeout):
        if seen is not None:
            seen.append((scheme, netloc, timeout))
        return FakeConn(lines, seen, connect_error)

    return factory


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


def _chat(settings, provider, pause, progress):
    progress(15, 15, {})
    return {"model": "m", "overall": 70, "label": "Usable", "cases": [{"problem": ""}]}


def jobs(events=None, **kwargs):
    kwargs.setdefault("thread_factory", Inline)
    kwargs.setdefault("chat_run", _chat)
    kwargs.setdefault("pause", 0)
    return Jobs(publish=lambda kind, payload: events.append((kind, payload)) if events is not None else None, **kwargs)


def test_pull_stream_parses_progress_and_success():
    seen = []
    lines = list(pull_stream("http://h:11434/", "m:1", connection=fake_conn(PULL, seen)))
    assert [line["status"] for line in lines] == ["pulling manifest", "pulling abc", "success"]
    assert seen == [("http", "h:11434", 10), ("POST", "/api/pull", {"model": "m:1", "stream": True}, 900)]


def test_pull_stream_error_line_raises():
    error = {"error": "pull model manifest: file does not exist"}
    with pytest.raises(JobError, match="file does not exist"):
        list(pull_stream("http://h", "m", connection=fake_conn([{"status": "x"}, error])))


def test_pull_stream_connection_error_raises():
    with pytest.raises(JobError, match="refused"):
        list(pull_stream("http://h", "m", connection=fake_conn([], connect_error=OSError("refused"))))


def test_connect_timeout_fails_fast_with_clear_reason():
    job = jobs(connection=fake_conn([], connect_error=TimeoutError("timed out")))
    job.start_pull(LanxangConfig(), "m")
    state = job.state()
    assert not state["running"] and state["error"] == "Ollama at http://localhost:11434 didn't answer within 10 s"
    assert job.start_pull(LanxangConfig(), "m")[0] is True      # slot is free again


def test_second_start_is_busy():
    job = jobs(thread_factory=Idle, connection=fake_conn(PULL))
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
    job = jobs(events, connection=fake_conn(PULL))
    job.start_pull(LanxangConfig(), "m:1")
    state = job.state()
    assert (state["kind"], state["model"], state["running"], state["percent"], state["error"]) == ("pull", "m:1", False, 100, None)
    assert state["detail"] == "success" and state["finished_at"]
    assert [(k, p["result"]) for k, p in events] == [("lanxang.ai.model_pull", "started"), ("lanxang.ai.model_pull", "done")]


def test_pull_job_failed_keeps_reason_and_allows_retry():
    events = []
    job = jobs(events, connection=fake_conn([{"error": "no such model"}]))
    job.start_pull(LanxangConfig(), "m")
    state = job.state()
    assert not state["running"] and state["error"] == "no such model" and state["model"] == "m"
    assert events[-1][1] == {"model": "m", "host": "http://localhost:11434", "result": "failed", "error": "no such model"}

    job.connection = fake_conn(PULL)
    assert job.start_pull(LanxangConfig(), "m") == (True, "started")
    assert job.state()["error"] is None


def test_pull_without_success_is_a_failure():
    job = jobs(connection=fake_conn([{"status": "pulling manifest"}]))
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
    assert state["error"] is None and state["percent"] == 100 and state["detail"] == "35/35 cases"
    assert {"analyst_test:m:1", "chat_test:m:1"} <= PostureStore().statuses().keys()
    assert seen == ["m:1"] and config.intelligence.model != "m:1"
    assert events[-1] == ("lanxang.ai.model_test", {"model": "m:1", "result": "done", "overall": 80, "label": "good",
                                                  "chat_overall": 70, "chat_label": "Usable"})

    bad = jobs(run=lambda settings, provider, pause, progress: _result("error: refused"), provider=object())
    bad.start_test(config, "m:2")
    assert "error: refused" in bad.state()["error"]
    assert "analyst_test:m:2" not in PostureStore().statuses()


def test_test_job_progress_runs_across_both_suites(temp_db):
    seen = []

    def run(settings, provider, pause, progress):
        progress(20, 20, {})
        return _result("")

    def chat_run(settings, provider, pause, progress):
        progress(1, 15, {})
        seen.append(job.state()["detail"])
        return {"model": "m", "overall": 50, "label": "Not suited", "cases": [{"problem": "error: refused"}]}

    job = jobs(run=run, chat_run=chat_run, provider=object())
    job.start_test(LanxangConfig(), "m:3")
    assert seen[-1] == "21/35 cases"
    assert "error: refused" in job.state()["error"]
    statuses = PostureStore().statuses()
    assert "analyst_test:m:3" in statuses and "chat_test:m:3" not in statuses


def test_start_failure_frees_the_slot():
    class Broken:
        def __init__(self, *args, **kwargs):
            raise RuntimeError("no threads")

    job = jobs(thread_factory=Broken)
    assert job.start_pull(LanxangConfig(), "m") == (False, "could not start the job")
    state = job.state()
    assert not state["running"] and "no threads" in state["error"]
    job.thread_factory = Idle
    assert job.start_pull(LanxangConfig(), "m") == (True, "started")


def test_test_job_run_raising_frees_the_slot(temp_db):
    def run(settings, provider, pause, progress):
        progress(2, 20, {})
        raise RuntimeError("model crashed")

    job = jobs(run=run, provider=object())
    job.start_test(LanxangConfig(), "m")
    state = job.state()
    assert not state["running"] and "model crashed" in state["error"] and state["finished_at"]
    assert job.start_test(LanxangConfig(), "m")[0] is True
