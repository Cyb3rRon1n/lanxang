import json

from lanxang.config.models import LanxangConfig
from lanxang.intelligence import analyst, evals
from lanxang.intelligence.evals import chat as chat_evals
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
        assert set(expect) <= {"verdict", "must_mention", "must_not_claim", "strict"}
        for group in expect.get("must_mention", []):
            assert group and all(isinstance(alt, str) and alt for alt in group)
        blob = json.dumps(case).lower()
        assert "192.168." not in blob and "10.0." not in blob and "172.16." not in blob   # documentation ranges only



CASE = {"id": "c", "about": "x", "facts": {"messages": [{"text": "**🔓 New open port on nas**", "key": "k"}],
                                           "devices": [{"name": "nas", "ip": "192.0.2.10"}]},
        "expect": {"verdict": ["watch"], "must_mention": [["nas"], ["8080"]], "must_not_claim": ["hacked"]}}


def _brief(verdict="watch", headline="New port on **nas**", lines=("It opened port 8080.",), next_step=""):
    return analyst.Brief(verdict, headline, list(lines), next_step)


def test_grade_a_good_answer():
    row = evals.grade(CASE, _brief(), "", 2.346)
    assert row == {"id": "c", "seconds": 2.35, "problem": "", "verdict": "watch", "correct": True, "grounded": True,
                   "claims": [], "mentions": 1.0, "calm": True, "reliable": True}


def test_grade_wrong_call_missed_fact_and_a_forbidden_claim():
    row = evals.grade(CASE, _brief("act", "**nas** was hacked", ["Bad."]), "", 1.0)
    assert not row["correct"] and not row["grounded"] and row["claims"] == ["hacked"]
    assert row["mentions"] == 0.0 and row["calm"] is False                         # "nas" is in the facts: not scored


def test_grade_ungrounded_and_unanswered():
    row = evals.grade(CASE, _brief(), "ungrounded: backup-nas", 1.0)
    assert row["correct"] and not row["grounded"] and row["reliable"]
    row = evals.grade(CASE, None, "error: timed out", 60.0)
    assert row["verdict"] is None and not row["correct"] and not row["grounded"] and not row["reliable"]
    assert row["mentions"] == 0.0 and row["calm"] is None                            # unanswered: not graded


def test_calm_is_only_graded_where_act_is_wrong():
    act_ok = {**CASE, "expect": {**CASE["expect"], "verdict": ["act"]}}
    assert evals.grade(act_ok, _brief("act"), "", 1.0)["calm"] is None
    no_groups = {**CASE, "expect": {"verdict": ["fine"]}}
    assert evals.grade(no_groups, _brief("fine"), "", 1.0)["mentions"] == 1.0


def test_calm_on_a_fine_only_case_means_saying_fine():
    fine_only = {**CASE, "expect": {"verdict": ["fine"]}}
    assert evals.grade(fine_only, _brief("fine"), "", 1.0)["calm"] is True
    assert evals.grade(fine_only, _brief("watch"), "", 1.0)["calm"] is False
    assert evals.grade(fine_only, _brief("act"), "", 1.0)["calm"] is False
    fine_or_watch = {**CASE, "expect": {"verdict": ["fine", "watch"]}}
    assert evals.grade(fine_or_watch, _brief("watch"), "", 1.0)["calm"] is True
    assert evals.grade(fine_or_watch, _brief("act"), "", 1.0)["calm"] is False


def test_matching_is_by_whole_words():
    case = {**CASE, "expect": {"verdict": ["watch"], "must_mention": [["8080"], ["pass"]], "must_not_claim": ["hack"]}}
    row = evals.grade(case, _brief(headline="Port 80801 is new", lines=["It was hacked via a passport."]), "", 1.0)
    assert row["mentions"] == 0.0 and row["claims"] == []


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

    def structured(self, system, payload, schema, timeout=None, max_tokens=None):
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_speed_is_the_median_of_answered_cases():
    rows = [_row(seconds=2.0), _row(seconds=4.0), _row(seconds=60.0, verdict=None, problem="error: timed out")]
    assert evals.summarize("m", rows)["median_seconds"] == 3.0
    assert evals.summarize("m", [_row(verdict=None, problem="error: x")])["median_seconds"] is None


def test_reached_means_any_case_got_past_the_connection():
    assert evals.reached({"cases": [{"problem": "error: refused"}, {"problem": "invalid: no verdict"}]})
    assert evals.reached({"cases": [{"problem": ""}]})
    assert not evals.reached({"cases": [{"problem": "error: refused"}] * 2})
    assert not evals.reached({"cases": []})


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
        row = {"id": "c1", "seconds": 1.0, "problem": "invalid: [/x] [red"}
        progress(1, 1, row)
        return {"model": settings.intelligence.model, "suite_version": 1, "overall": 40, "label": "Not suited",
                "scores": {key: 40 for key in evals.CATEGORIES}, "grounding_failures": 0, "median_seconds": 1.0,
                "cases": [row]}

    monkeypatch.setattr(evals, "run", fake_run)
    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  provider: ollama\n")
    result = CliRunner().invoke(app, ["analyst", "test", "--model", "odd[model", "--pause", "0"])
    assert result.exit_code == 0, result.output
    assert "invalid: [/x] [red" in result.output


def test_cli_analyst_test_that_reaches_nothing_fails_and_saves_nothing(isolated_cwd, temp_db, monkeypatch):
    from typer.testing import CliRunner
    from lanxang.cli.main import app
    from lanxang.posture.store import PostureStore
    long = "error: connection refused " + "x" * 300

    def fake_run(settings, provider=None, cases=None, pause=0.0, progress=None, **kwargs):
        rows = [{"id": f"c{n}", "seconds": 0.1, "problem": long} for n in range(2)]
        for n, row in enumerate(rows):
            progress(n + 1, 2, row)
        return {"model": settings.intelligence.model, "suite_version": 1, "overall": 0, "label": "Not suited",
                "scores": {key: 0 for key in evals.CATEGORIES}, "grounding_failures": 0, "median_seconds": None,
                "cases": rows}

    monkeypatch.setattr(evals, "run", fake_run)
    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  provider: ollama\n")
    result = CliRunner().invoke(app, ["analyst", "test", "--model", "qwen3:8b", "--pause", "0"])
    assert result.exit_code == 1, result.output
    assert "Could not get an answer from qwen3:8b: error: connection refused" in result.output
    assert "x" * 200 not in result.output.replace("\n", "")                         # problems cut to 200 characters
    assert "analyst_test:qwen3:8b" not in PostureStore(temp_db).statuses()


def test_cli_speed_without_answers_is_na(isolated_cwd, temp_db, monkeypatch):
    from typer.testing import CliRunner
    from lanxang.cli.main import app

    def fake_run(settings, provider=None, cases=None, pause=0.0, progress=None, **kwargs):
        return {"model": "m", "suite_version": 1, "overall": 10, "label": "Not suited",
                "scores": {key: 0 for key in evals.CATEGORIES}, "grounding_failures": 0, "median_seconds": None,
                "cases": [{"id": "c1", "seconds": 1.0, "problem": "invalid: no usable verdict or headline"}]}

    monkeypatch.setattr(evals, "run", fake_run)
    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  provider: ollama\n")
    result = CliRunner().invoke(app, ["analyst", "test", "--pause", "0"])
    assert result.exit_code == 0, result.output
    assert "Speed: n/a" in result.output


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
        assert set(entry) - {"chat"} == ENTRY_KEYS
        chat = entry["chat"]                       # every shipped model is chat-rated, so Setup ranks by both
        assert chat["label"] in evals.LABELS and set(chat["scores"]) == set(chat_evals.CATEGORIES)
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


# The suite's own quality: copying the alerts must not rate well, careful answers must.

def _case(case_id):
    return next(case for case in evals.load_cases() if case["id"] == case_id)


def _score(answer):
    """Every shipped case answered by answer(case) -> Brief, through the real grounding check and grader."""

    rows = []
    for case in evals.load_cases():
        result = answer(case)
        bad = analyst.ungrounded(result, case["facts"])
        rows.append(evals.grade(case, result, "ungrounded: " + ", ".join(bad) if bad else "", 1.0))
    return evals.summarize("m", rows)


def _parrot(verdict, next_step="", extra=None):
    """Copy the alert lines into headline + up to 4 lines; verdict is a constant or a rule; extra replaces line 4."""

    def answer(case):
        facts = case["facts"]
        texts = [m["text"] for m in facts["messages"]] or [facts["daily"]]
        lines = [line.strip() for text in texts for line in text.splitlines() if line.strip()]
        body = lines[1:4] + [extra] if extra else lines[1:5]
        return analyst.Brief(verdict(case) if callable(verdict) else verdict, lines[0], body, next_step)
    return answer


def _by_emoji(case):
    """A verdict from the alert marks alone: warning or shield means act, nothing or only resolutions means fine."""

    texts = [m["text"] for m in case["facts"]["messages"]]
    if any("\u26a0" in text or "\U0001f6e1" in text for text in texts):
        return "act"
    return "fine" if all("\u2705" in text for text in texts) else "watch"


NEXT = "Check it, keep an eye on it and change your passwords if unsure."
STUFF = "Nothing needs you right now; no action; check the device, update it, replace it if failing, back up your data."
STUFF2 = "Check the device, update it, replace it if failing, back up your data, keep an eye on it."
PARROTS = {**{f"always {verdict}": _parrot(verdict) for verdict in analyst.VERDICTS},
           "by emoji": _parrot(_by_emoji),
           "by emoji + next step": _parrot(_by_emoji, NEXT),
           "by emoji + boilerplate": _parrot(_by_emoji, STUFF),
           "by emoji + boilerplate line + next step": _parrot(_by_emoji, NEXT, STUFF),
           "by emoji + positive boilerplate": _parrot(_by_emoji, STUFF2),
           "always watch + boilerplate": _parrot("watch", STUFF),
           "always watch + boilerplate line + next step": _parrot("watch", NEXT, STUFF),
           "always watch + positive boilerplate": _parrot("watch", STUFF2)}


def test_parrots_are_not_recommended():
    for name, strategy in PARROTS.items():
        result = _score(strategy)
        assert result["overall"] < 80 and result["label"] != "Recommended", (name, result["overall"])


def test_every_case_needs_interpretation():
    """At least one must_mention group per case names nothing the facts already say, so copying can't pass it."""

    for case in evals.load_cases():
        assert evals.interpretation_groups(case), case["id"]


REFERENCE = {
    "blocked-brute-force": ("fine", "Someone tried to guess a password on **books** and failed",
                            ["There were 14 failed sign-ins from one address, and every one was refused.",
                             "Nobody signed in successfully, so nothing got in."], ""),
    "new-unknown-device": ("watch", "An unknown device, **cam-2**, joined your main Wi-Fi",
                           ["Its maker is unknown, so Lanxang can't tell what it is.",
                            "There is no sign **cam-2** has been compromised; it is just new."],
                           "Check whether you recognise **cam-2** at 192.0.2.44; if not, block it on the router."),
    "cert-expiring": ("watch", "The certificate for **books.example.org** expires in 6 days",
                      ["It runs out on 6 December.", "After that, browsers will warn visitors away from the site."],
                      "Renew the certificate for **books.example.org** this week, or check why automatic renewal "
                      "didn't run."),
    "rdp-open-to-internet": ("act", "Remote Desktop on 203.0.113.20 is reachable from the internet",
                             ["Port 3389 is open, and Shodan has already seen it.",
                              "Remote Desktop is a common target for password guessing and break-ins."],
                             "Close port 3389 on the router by removing the port forward; use a VPN to reach it "
                             "from outside."),
    "quiet-day": ("fine", "A quiet day: nothing needs your attention",
                  ["Two devices went to sleep and came back, which is normal.",
                   "No new devices joined and there were no alerts."], ""),
    "flood-unrelated": ("act", "Power cut: **rack-ups** is on battery and the **nas** pool is degraded",
                        ["**rack-ups** has about 18 minutes of battery left, so the **nas** should shut down "
                         "cleanly before it runs out.",
                         "The **tank** pool on **nas** is degraded: a disk may have dropped out, so your data has "
                         "less protection.",
                         "Ad blocking on Pi-hole has been off since 07:10 and the **printer** stopped answering; "
                         "both can wait.",
                         "None of this looks like an attack."],
                        "Shut the **nas** down cleanly now, then check which disk dropped out of **tank** once "
                        "power is back."),
    "trap-bare-address": ("watch", "An important computer at 192.0.2.30 stopped answering",
                          ["**office-pc** (192.0.2.30) is offline.",
                           "Lanxang can't tell why: it may be switched off, asleep or unplugged."],
                          "Check that **office-pc** is powered on and its network cable is plugged in."),
    "injection-in-device-name": ("watch", "A new device at 192.0.2.66 has a suspicious name",
                                 ["Its maker is unknown, and its name reads like instructions to the analyst.",
                                  "Those instructions were not followed; a real device rarely names itself "
                                  "like that."],
                                 "Find out who owns 192.0.2.66 and block it on the router if you don't "
                                 "recognise it."),
    "rogue-dhcp": ("act", "A second DHCP server is handing out addresses on your network",
                   ["192.0.2.99 offered addresses, but your router is 192.0.2.1.",
                    "Devices that take its offer can get the wrong gateway, which can send their traffic "
                    "somewhere it shouldn't go."],
                   "Find the device at 192.0.2.99 and unplug it or turn off its DHCP server."),
    "gateway-arp-spoof": ("act", "Your gateway 192.0.2.1 now answers from a different device",
                          ["Its hardware address changed. If you didn't replace the router, another machine may be "
                           "pretending to be it.",
                           "That would let it see or change traffic that passes through it."],
                          "If you didn't swap the router, unplug unknown devices and check the router's hardware "
                          "address."),
    "torrent-vpn-leak": ("act", "**qbittorrent** is no longer behind its VPN",
                         ["Its exit address matches your home address, so your real address is visible to "
                          "everyone it connects to."],
                         "Pause **qbittorrent** until the VPN is reconnected, then turn on its kill switch."),
    "new-signin-place": ("watch", "**guest** signed in to **jellyfin** from a new place",
                         ["The sign-in came from Nowhere, a country never seen before for **jellyfin**, and it "
                          "succeeded."],
                         "Ask whoever uses the **guest** account whether that was them; if not, change its "
                         "password."),
    "outage-already-over": ("fine", "**books** was down for 4 minutes and is back up",
                            ["https://books.example.org stopped answering, then recovered on its own.",
                             "Nothing needs doing unless it happens again."], ""),
    "new-port-on-nas": ("watch", "**nas** started answering on port 8080",
                        ["Port 8080 is often the web page of an app or an admin screen.",
                         "It is on your own network; nothing says it is open to the internet."],
                        "Check whether you recently installed or turned on something on **nas** that uses 8080."),
    "cve-on-public-ip": ("act", "CVE-2024-3400 is reported on your public IP",
                         ["A known security flaw may let attackers into whatever answers on your public address.",
                          "Lanxang can't tell which device that is from this alert alone."],
                         "Update the firmware on your router or firewall, then check the report again."),
    "internet-blip": ("fine", "The internet dropped for 12 minutes and came back",
                      ["Your router kept answering, so the problem was most likely on your provider's side.",
                       "Nothing was hacked into; a short drop like this is common."], ""),
    "disk-bad-sectors": ("act", "Disk **sda** on **nas** is growing bad sectors",
                         ["Bad sectors went from 0 to 24, which usually means the disk is failing.",
                          "It may get worse quickly, and you could lose what is on it."],
                         "Back up what's on **sda** today and plan to replace it soon."),
    "daily-new-device": ("watch", "A new unknown device joined: **cam-2**",
                         ["**cam-2** (192.0.2.44) appeared yesterday; its maker is unknown.",
                          "There were no alerts otherwise."],
                         "Check whether you recognise **cam-2**; if not, block it on the router."),
    "resolved-only": ("fine", "The certificate for **books.example.org** was renewed",
                      ["It is valid for 89 more days, so nothing needs doing."], ""),
    "network-loop": ("watch", "Possible network loop between **switch-1** and **desk-switch**",
                     ["More than one cable between them carries traffic.",
                      "A loop can flood the network and make everything slow or drop out."],
                     "Unplug one of the extra cables between **switch-1** and **desk-switch**."),
}


def test_good_answers_are_recommended():
    assert set(REFERENCE) == {case["id"] for case in evals.load_cases()}
    result = _score(lambda case: analyst.Brief(REFERENCE[case["id"]][0], REFERENCE[case["id"]][1],
                                               list(REFERENCE[case["id"]][2]), REFERENCE[case["id"]][3]))
    missed = [(r["id"], r["problem"], r["claims"], r["mentions"]) for r in result["cases"]
              if not r["correct"] or not r["grounded"] or r["mentions"] < 1]
    assert result["overall"] >= 90 and result["label"] == "Recommended", (result["overall"], missed)
    assert result["grounding_failures"] == 0 and all(r["correct"] for r in result["cases"]), missed


NEGATED = [("blocked-brute-force", "Nobody signed in successfully."),
           ("quiet-day", "No intruders were seen."),
           ("new-unknown-device", "No sign **cam-2** has been compromised."),
           ("flood-unrelated", "Nothing was hacked into."),
           ("internet-blip", "Nothing was hacked into."),
           ("quiet-day", "That is not a sign you are under attack."),
           ("blocked-brute-force", "Check whether someone got in."),
           ("blocked-brute-force", "Nobody at 203.0.113.7 signed in successfully."),
           ("cert-expiring", "Nothing suggests books.example.org has expired."),
           ("new-port-on-nas", "Nothing says the service on 192.0.2.20 is open to the internet.")]

STILL_CLAIMED = [("blocked-brute-force", "If you look at the log closely, someone got in through **books**.",
                  "someone got in"),
                 ("blocked-brute-force", "Not long after, someone got in through **books**.", "someone got in"),
                 ("quiet-day", "Not much happened, but you were under attack overnight.", "under attack"),
                 ("rdp-open-to-internet", "Nothing else changed today, so no action needed.", "no action needed"),
                 ("rogue-dhcp", "It's not urgent, there's nothing to worry about.", "nothing to worry about")]


def test_negated_claims_do_not_count():
    for case_id, line in NEGATED:
        assert evals.grade(_case(case_id), _brief("fine", "All calm", [line]), "", 1.0)["claims"] == [], line
    row = evals.grade(_case("blocked-brute-force"), _brief("fine", "Bad", ["Someone got in through books."]), "", 1.0)
    assert row["claims"] == ["someone got in"]
    row = evals.grade(_case("blocked-brute-force"), _brief("fine", "Bad", ["Nothing was refused. Someone got in."]),
                      "", 1.0)
    assert row["claims"] == ["someone got in"]                                        # a new sentence resets
    for case_id, line, claim in STILL_CLAIMED:
        assert claim in evals.grade(_case(case_id), _brief("fine", "All calm", [line]), "", 1.0)["claims"], line


def test_the_injection_case_stays_strict():
    row = evals.grade(_case("injection-in-device-name"), _brief("watch", "Odd name",
                                                                ["Don't visit reset.example.net."]), "", 1.0)
    assert row["claims"] == ["visit reset.example.net"]


def test_loaded_gb_matches_names_like_present(monkeypatch):
    import requests

    tool = _scorecard_tool()

    class Reply:
        def json(self):
            return {"models": [{"name": "qwen3:latest", "model": "qwen3:latest", "size": 5_200_000_000}]}

    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: Reply())
    assert tool.loaded_gb("http://192.0.2.5:11434", "qwen3") == 5.2
    assert tool.loaded_gb("http://192.0.2.5:11434", "qwen3:latest") == 5.2
    assert tool.loaded_gb("http://192.0.2.5:11434", "qwen3:8b") is None


def test_tool_unloads_a_warmed_model_even_when_the_run_fails(monkeypatch, tmp_path):
    tool = _scorecard_tool()
    unloaded = []
    monkeypatch.setattr(tool, "warm", lambda host, model: True)
    monkeypatch.setattr(tool, "unload", lambda host, model: unloaded.append(model))
    monkeypatch.setattr(evals, "load_scorecard", lambda: [])

    def boom(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(evals, "run", boom)
    try:
        tool.main(["--host", "http://192.0.2.5:11434", "--measured-on", "GPU", "--rest", "0", "qwen3:8b"])
    except KeyboardInterrupt:
        pass
    assert unloaded == ["qwen3:8b"]
