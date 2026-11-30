import json

from lanxang.config.models import LanxangConfig
from lanxang.intelligence import analyst, evals
from lanxang.intelligence.providers.base import AIProvider, AIProviderError


def test_cases_are_well_formed():
    cases = evals.load_cases()
    assert len(cases) == 20 and len({c["id"] for c in cases}) == len(cases)
    for case in cases:
        facts, expect = case["facts"], case["expect"]
        assert case["about"] and set(facts) <= {"messages", "devices", "access", "daily"}
        assert facts.get("messages") or facts.get("daily")
        assert all(set(m) == {"text", "key"} for m in facts.get("messages", []))
        assert expect["verdict"] and set(expect["verdict"]) <= set(analyst.VERDICTS)
        assert set(expect) <= {"verdict", "must_mention", "must_not_claim"}
        for group in expect.get("must_mention", []):
            assert group and all(isinstance(alt, str) and alt for alt in group)
        blob = json.dumps(case).lower()
        assert "192.168." not in blob and "10.0." not in blob and "172.16." not in blob   # documentation ranges only



CASE = {"id": "c", "about": "x", "facts": {"messages": [{"text": "**🔓 New open port on nas**", "key": "k"}],
                                           "devices": [{"name": "nas", "ip": "192.0.2.10"}]},
        "expect": {"verdict": ["watch"], "must_mention": [["nas"], ["8080", "port"]], "must_not_claim": ["hacked"]}}


def _brief(verdict="watch", headline="New port on **nas**", lines=("It opened a port.",), next_step=""):
    return analyst.Brief(verdict, headline, list(lines), next_step)


def test_grade_a_good_answer():
    row = evals.grade(CASE, _brief(), "", 2.346)
    assert row == {"id": "c", "seconds": 2.35, "problem": "", "verdict": "watch", "correct": True, "grounded": True,
                   "claims": [], "mentions": 1.0, "calm": True, "reliable": True}


def test_grade_wrong_call_missed_fact_and_a_forbidden_claim():
    row = evals.grade(CASE, _brief("act", "**nas** was hacked", ["Bad."]), "", 1.0)
    assert not row["correct"] and not row["grounded"] and row["claims"] == ["hacked"]
    assert row["mentions"] == 0.5 and row["calm"] is False


def test_grade_ungrounded_and_unanswered():
    row = evals.grade(CASE, _brief(), "ungrounded: backup-nas", 1.0)
    assert row["correct"] and not row["grounded"] and row["reliable"]
    row = evals.grade(CASE, None, "error: timed out", 60.0)
    assert row["verdict"] is None and not row["correct"] and not row["grounded"] and not row["reliable"]
    assert row["mentions"] == 0.0 and row["calm"] is False


def test_calm_is_only_graded_where_act_is_wrong():
    act_ok = {**CASE, "expect": {**CASE["expect"], "verdict": ["act"]}}
    assert evals.grade(act_ok, _brief("act"), "", 1.0)["calm"] is None
    no_groups = {**CASE, "expect": {"verdict": ["fine"]}}
    assert evals.grade(no_groups, _brief("fine"), "", 1.0)["mentions"] == 1.0


def _row(**over):
    return {"id": "c", "seconds": 2.0, "problem": "", "verdict": "watch", "correct": True, "grounded": True,
            "claims": [], "mentions": 1.0, "calm": True, "reliable": True, **over}


def test_summarize_weights_labels_and_the_grounding_gate():
    perfect = evals.summarize("m", [_row() for _ in range(20)])
    assert perfect["overall"] == 100 and perfect["label"] == "Recommended" and perfect["median_seconds"] == 2.0
    assert perfect["scores"] == {k: 100 for k in evals.CATEGORIES} and perfect["suite_version"] == evals.SUITE_VERSION
    one_bad = evals.summarize("m", [_row(grounded=False)] + [_row() for _ in range(19)])
    assert one_bad["label"] == "Recommended" and one_bad["grounding_failures"] == 1
    two_bad = evals.summarize("m", [_row(grounded=False)] * 2 + [_row() for _ in range(18)])
    assert two_bad["overall"] == 97 and two_bad["label"] == "Usable"                  # gate, not the score
    nothing = evals.summarize("m", [_row(verdict=None, correct=False, grounded=False, mentions=0.0, calm=False,
                                         reliable=False, problem="error: x")] * 20)
    assert nothing["overall"] == 0 and nothing["label"] == "Not suited"


class Canned(AIProvider):
    def __init__(self, answers):
        self.answers = list(answers)

    def analyze(self, context, tools=None):
        raise NotImplementedError

    def structured(self, system, payload, schema, timeout=None):
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_run_times_each_case_pauses_between_and_reports_progress():
    settings = LanxangConfig(intelligence={"provider": "ollama", "model": "qwen3:8b"})
    ticks, sleeps, seen = iter([0.0, 1.5, 10.0, 70.0]), [], []
    good = {"verdict": "watch", "headline": "New port on **nas**", "lines": ["It opened port 8080."], "next_step": ""}
    result = evals.run(settings, provider=Canned([good, AIProviderError("timed out")]), cases=[CASE, {**CASE, "id": "d"}],
                       pause=5.0, progress=lambda done, total, row: seen.append((done, total, row["id"])),
                       clock=lambda: next(ticks), sleep=sleeps.append)
    assert sleeps == [5.0] and seen == [(1, 2, "c"), (2, 2, "d")]
    assert [r["seconds"] for r in result["cases"]] == [1.5, 60.0]
    assert result["model"] == "qwen3:8b" and result["cases"][1]["problem"] == "error: timed out"


def test_summarize_bands():
    usable = evals.summarize("m", [_row(correct=False, calm=None)] * 10 + [_row(calm=None)] * 10)
    assert usable["overall"] == 75 and usable["label"] == "Usable"
    low = evals.summarize("m", [_row(correct=False, mentions=0.0, calm=None)] * 20)
    assert low["overall"] == 40 and low["label"] == "Not suited"


def test_curly_apostrophes_match_straight_ones():
    case = {**CASE, "expect": {"verdict": ["watch"], "must_mention": [["didn't get in"]]}}
    row = evals.grade(case, _brief(lines=["Nothing didn\u2019t get in"]), "", 1.0)
    assert row["mentions"] == 1.0


def test_cli_analyst_test_prints_and_saves(isolated_cwd, temp_db, monkeypatch):
    from typer.testing import CliRunner
    from lanxang.cli.main import app
    from lanxang.posture.store import PostureStore
    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  provider: ollama\n")
    seen = {}

    def fake_run(settings, provider=None, cases=None, pause=0.0, progress=None, **kwargs):
        seen.update(model=settings.intelligence.model, pause=pause)
        row = {"id": "c1", "seconds": 1.0, "problem": ""}
        progress(1, 1, row)
        return {"model": settings.intelligence.model, "suite_version": 1, "overall": 84, "label": "Recommended",
                "scores": {key: 80 for key in evals.CATEGORIES}, "grounding_failures": 0, "median_seconds": 1.0,
                "cases": [row]}

    monkeypatch.setattr(evals, "run", fake_run)
    result = CliRunner().invoke(app, ["analyst", "test", "--model", "qwen3:14b", "--pause", "0"])
    assert result.exit_code == 0, result.output
    assert "1/1 c1: 1.0s ok" in result.output and "Sticks to facts: 80" in result.output
    assert "qwen3:14b: 84/100 - Recommended" in result.output
    assert seen == {"model": "qwen3:14b", "pause": 0.0}
    assert PostureStore(temp_db).statuses()["analyst_test:qwen3:14b"]["detail"]["overall"] == 84


def test_cli_analyst_test_needs_a_provider(isolated_cwd, temp_db):
    from typer.testing import CliRunner
    from lanxang.cli.main import app
    result = CliRunner().invoke(app, ["analyst", "test"])
    assert result.exit_code == 1 and "No AI assistant set up" in result.output


def test_cli_analyst_test_survives_markup_in_untrusted_text(isolated_cwd, temp_db, monkeypatch):
    from typer.testing import CliRunner
    from lanxang.cli.main import app

    def fake_run(settings, provider=None, cases=None, pause=0.0, progress=None, **kwargs):
        row = {"id": "c1", "seconds": 1.0, "problem": "error: [/x] [red"}
        progress(1, 1, row)
        return {"model": settings.intelligence.model, "suite_version": 1, "overall": 40, "label": "Not suited",
                "scores": {key: 40 for key in evals.CATEGORIES}, "grounding_failures": 0, "median_seconds": 1.0,
                "cases": [row]}

    monkeypatch.setattr(evals, "run", fake_run)
    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  provider: ollama\n")
    result = CliRunner().invoke(app, ["analyst", "test", "--model", "odd[model", "--pause", "0"])
    assert result.exit_code == 0, result.output
    assert "error: [/x] [red" in result.output


SUMMARY = {"model": "qwen3:8b", "suite_version": 1, "overall": 84, "label": "Recommended",
           "scores": {"correct": 90, "facts": 100, "mentions": 80, "calm": 70, "reliable": 100},
           "grounding_failures": 0, "median_seconds": 2.1, "cases": [{"id": "c"}]}

ENTRY_KEYS = {"model", "memory_gb", "overall", "label", "scores", "median_seconds", "grounding_failures",
              "measured_on", "date", "suite_version"}


def test_scorecard_entry_keeps_the_rating_not_the_cases():
    entry = evals.scorecard_entry(SUMMARY, 6.4, "RTX 4070 12 GB", "2026-11-30")
    assert set(entry) == ENTRY_KEYS and entry["memory_gb"] == 6.4 and entry["overall"] == 84


def test_shipped_scorecard_is_valid():
    for entry in evals.load_scorecard():
        assert set(entry) == ENTRY_KEYS
        assert entry["label"] in evals.LABELS and entry["suite_version"] == evals.SUITE_VERSION
        assert set(entry["scores"]) == set(evals.CATEGORIES)
        assert isinstance(entry["memory_gb"], (int, float)) and entry["memory_gb"] > 0
        assert entry["median_seconds"] is not None


def test_load_scorecard_from_a_path(tmp_path):
    path = tmp_path / "card.json"
    path.write_text('[{"model": "x"}]')
    assert evals.load_scorecard(path) == [{"model": "x"}]


def _scorecard_tool():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).parent.parent / "tools" / "analyst_scorecard.py"
    spec = importlib.util.spec_from_file_location("analyst_scorecard", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_usable_refuses_a_fake_or_unmeasured_rating():
    tool = _scorecard_tool()
    ok = {"cases": [{"problem": ""}, {"problem": "error: timed out"}]}
    dead = {"cases": [{"problem": "error: refused"}, {"problem": "error: refused"}]}
    assert tool.usable(ok, 6.4) == ""
    assert tool.usable(dead, 6.4) == "every case failed to reach the model"
    assert tool.usable(ok, None) == "Ollama did not report the loaded memory"


def test_present_matches_bare_names_to_latest(monkeypatch):
    import requests

    tool = _scorecard_tool()

    class Reply:
        def json(self):
            return {"models": [{"name": "qwen3:latest", "model": "qwen3:latest"}, {"name": "phi4:14b"}]}

    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: Reply())
    assert tool.present("http://192.0.2.5:11434", "qwen3")
    assert tool.present("http://192.0.2.5:11434", "phi4:14b")
    assert not tool.present("http://192.0.2.5:11434", "phi4")
