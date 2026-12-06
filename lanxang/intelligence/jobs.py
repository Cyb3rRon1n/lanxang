"""
Background model downloads and test runs for the model advisor.

Both take minutes (a pull is gigabytes, a test is 20 model calls with rests), so the
web request only starts them and the page polls state(). One job at a time: the box
has one GPU and one disk, and two at once would also make the percent ambiguous.
"""

import copy
import http.client
import json
import re
import socket
import threading
import time
import urllib.parse

from lanxang.clock import utcnow
from lanxang.core.application import application
from lanxang.events import LanxangEvent

MODEL_NAME = re.compile(r"^[A-Za-z0-9._:/-]{1,100}$")

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 900   # Ollama can stay silent for minutes while it verifies a finished layer
TEST_PAUSE = 10      # seconds between cases, same default as `analyst test`


class JobError(Exception):
    """A pull or test that could not finish; the message is shown to the user."""


def _connect(scheme, netloc, timeout):
    """An HTTP(S) connection to netloc; split out so tests can inject one."""

    kind = http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    return kind(netloc, timeout=timeout)


def pull_stream(host, model, connection=_connect):
    """
    Start a pull and yield each progress line Ollama streams back, as a dict.

    Connecting gets a short timeout and reading a long one: urlopen has only one, and a
    blackholed host would otherwise hold the single job slot for the whole read timeout.
    """

    parts = urllib.parse.urlsplit(host.rstrip("/"))
    conn = connection(parts.scheme, parts.netloc, CONNECT_TIMEOUT)

    try:
        conn.connect()

    except (TimeoutError, socket.timeout) as error:
        conn.close()
        raise JobError(f"Ollama at {host.rstrip('/')} didn't answer within {CONNECT_TIMEOUT} s") from error

    except Exception as error:
        conn.close()
        raise JobError(f"could not reach Ollama: {error}") from error

    try:
        conn.sock.settimeout(READ_TIMEOUT)
        conn.request("POST", f"{parts.path}/api/pull", body=json.dumps({"model": model, "stream": True}),
                     headers={"Content-Type": "application/json"})
        response = conn.getresponse()

    except Exception as error:
        conn.close()
        raise JobError(f"could not reach Ollama: {error}") from error

    try:
        for raw in response:
            line = raw.strip()

            if not line:
                continue

            try:
                data = json.loads(line)

            except ValueError:
                continue

            if data.get("error"):
                raise JobError(str(data["error"]))

            yield data

    except JobError:
        raise

    except Exception as error:
        raise JobError(f"download interrupted: {error}") from error

    finally:
        conn.close()


def _publish(event_type, payload):

    try:
        application.runtime.events.publish(LanxangEvent(event_type=event_type, source="LanxangAdvisor", payload=payload))

    except Exception as error:  # the job itself must not fail because the log did
        print(f"lanxang advisor: could not record {event_type}: {error}")


class Jobs:

    def __init__(self, connection=_connect, run=None, provider=None, thread_factory=threading.Thread,
                 publish=_publish, pause=TEST_PAUSE, chat_run=None):

        self.connection = connection
        self.run = run
        self.chat_run = chat_run
        self.provider = provider
        self.thread_factory = thread_factory
        self.publish = publish
        self.pause = pause
        self.lock = threading.Lock()
        self.job = self._empty()

    @staticmethod
    def _empty():

        return {"kind": None, "model": None, "running": False, "percent": None, "detail": "",
                "error": None, "finished_at": None}

    def state(self):

        with self.lock:
            return dict(self.job)

    def start_pull(self, settings, model):

        return self._start("pull", settings, model, self._pull)

    def start_test(self, settings, model):

        return self._start("test", settings, model, self._test)

    def _start(self, kind, settings, model, target):

        if not isinstance(model, str) or not MODEL_NAME.match(model):
            return False, "not a model name"

        with self.lock:
            if self.job["running"]:
                return False, self._busy_text()

            self.job = {**self._empty(), "kind": kind, "model": model, "running": True}

        try:
            # the job gets its own settings so choosing a model here never changes the live config
            job_settings = copy.deepcopy(settings)
            self.thread_factory(target=target, args=(job_settings, model), daemon=True).start()

        except Exception as error:  # otherwise the slot would stay "running" forever
            self._finish(f"could not start: {error}")
            return False, "could not start the job"

        return True, "started"

    def _busy_text(self):

        job = self.job

        if job["kind"] == "pull":
            percent = "…" if job["percent"] is None else f"{job['percent']}%"
            return f"busy: downloading {job['model']} ({percent})"

        progress = job["detail"].split(" ")[0] if job["detail"] else "…"
        return f"busy: testing {job['model']} ({progress})"

    def _update(self, **fields):

        with self.lock:
            self.job.update(fields)

    def _finish(self, error=None):

        self._update(running=False, error=error, finished_at=utcnow().isoformat())

    def _pull(self, settings, model):

        host = settings.intelligence.ollama_host.rstrip("/")
        self.publish("lanxang.ai.model_pull", {"model": model, "host": host, "result": "started"})

        try:
            success = False

            for line in pull_stream(host, model, connection=self.connection):
                fields = {"detail": str(line.get("status", ""))}

                if line.get("total"):
                    fields["percent"] = int(line.get("completed", 0) * 100 / line["total"])

                self._update(**fields)
                success = success or line.get("status") == "success"

            if not success:
                raise JobError("download ended without finishing")

        except Exception as error:
            reason = str(error) if isinstance(error, JobError) else f"unexpected error: {error}"
            self._finish(reason)
            self.publish("lanxang.ai.model_pull", {"model": model, "host": host, "result": "failed", "error": reason})
            return

        self._update(percent=100)
        self._finish()
        self.publish("lanxang.ai.model_pull", {"model": model, "host": host, "result": "done"})

    def _test(self, settings, model):
        """Both suites, analyst then chat, as one job: one progress bar over every case, each result saved."""

        from lanxang.intelligence import evals
        from lanxang.intelligence.evals import chat
        from lanxang.intelligence.providers import AIProviderError, get_provider
        from lanxang.posture.store import PostureStore

        settings.intelligence.model = model
        self.publish("lanxang.ai.model_test", {"model": model, "result": "started"})
        suites = [("analyst_test", self.run or evals.run, len(evals.load_cases())),
                  (chat.STATUS, self.chat_run or chat.run, len(chat.load()["cases"]))]
        total = sum(size for *_, size in suites)
        results = {}

        try:
            provider = self.provider or get_provider(settings.intelligence)
            offset = 0

            for status, run, size in suites:

                if offset and self.pause:
                    time.sleep(self.pause)               # the same rest as between cases

                def progress(done, _total, row, offset=offset):
                    self._update(percent=int((offset + done) * 100 / total), detail=f"{offset + done}/{total} cases")

                result = run(settings, provider=provider, pause=self.pause, progress=progress)

                if not evals.reached(result):
                    problem = result["cases"][0]["problem"][:200] if result["cases"] else "no cases"
                    raise JobError(f"could not get an answer from {model}: {problem}")

                PostureStore().set_status(f"{status}:{model}", True, result, utcnow())
                results[status] = result
                offset += size

        except Exception as error:
            reason = str(error) if isinstance(error, (JobError, AIProviderError)) else f"unexpected error: {error}"
            self._finish(reason)
            self.publish("lanxang.ai.model_test", {"model": model, "result": "failed", "error": reason})
            return

        self._finish()
        analyst, chatted = results["analyst_test"], results[chat.STATUS]
        self.publish("lanxang.ai.model_test", {"model": model, "result": "done",
                                             "overall": analyst["overall"], "label": analyst["label"],
                                             "chat_overall": chatted["overall"], "chat_label": chatted["label"]})


JOBS = Jobs()
