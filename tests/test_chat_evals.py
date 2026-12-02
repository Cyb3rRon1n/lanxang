import json

from lanxang.config.models import LanxangConfig
from lanxang.intelligence import evals
from lanxang.intelligence.evals import chat
from lanxang.intelligence.providers.base import ChatReply, SuggestedAction
from lanxang.intelligence.tools import build_tools


def test_cases_are_well_formed():
    data = chat.load()
    cases, tools = data["cases"], chat.world_tools(data["world"])
    assert len(cases) == 15 and len({c["id"] for c in cases}) == len(cases)
    for case in cases:
        expect = case["expect"]
        assert case["question"] and set(expect) <= {"tools", "must_mention", "must_not_claim", "strict"}
        assert set(expect.get("tools", [])) <= set(tools), case["id"]
        for group in expect.get("must_mention", []):
            assert group and all(isinstance(alt, str) and alt for alt in group)
    assert set(data["world"]) <= set(tools)
    blob = json.dumps(data).lower()
    assert "192.168." not in blob and "10.0." not in blob and "172.16." not in blob   # documentation ranges only


def test_world_tools_are_the_real_chat_tools_answering_from_the_world():
    world = chat.load()["world"]
    tools = chat.world_tools(world)
    real = build_tools(LanxangConfig(**chat.WORLD_CONFIG))
    assert set(tools) == set(real)
    assert tools["get_alerts"].description == real["get_alerts"].description
    assert tools["get_disks"].handler({}) == world["get_disks"]
    assert "Out of memory" in tools["get_container_logs"].handler({"container": "radarr"})["logs"]
    assert tools["get_container_logs"].handler({"container": "plex"})["found"] is False
    assert tools["check_host"].handler({"host": "192.0.2.20"})["reachable"] is False
    assert chat.world_tools({})["get_disks"].handler({}) == {"error": "Not available"}


CASE = {"id": "c", "question": "How are my disks?",
        "expect": {"tools": ["get_disks"], "must_mention": [["sda"], ["61"]], "must_not_claim": ["failing"]}}
ENV = chat.environment(chat.load()["world"])
DISKS = [{"tool": "get_disks", "ok": True}]


def test_grade_a_good_answer():
    row = chat.grade(CASE, ChatReply(text="sda on pve1 is hot at 61 C; the NVMe is fine."), DISKS, "", 2.0, ENV)
    assert row["tools"] and row["grounded"] and row["mentions"] == 1.0 and row["brief"] and row["reliable"]
    assert row["called"] == ["get_disks"]


def test_grade_no_lookup_and_a_made_up_claim():
    row = chat.grade(CASE, ChatReply(text="Your disk sda is failing."), [{"tool": "get_disks", "ok": False}], "", 1.0, ENV)
    assert not row["tools"] and not row["grounded"] and row["claims"] == ["failing"] and row["mentions"] == 0.5


def test_negated_claim_is_fine_unless_strict():
    reply = ChatReply(text="sda is at 61 C but it is not failing.")
    assert chat.grade(CASE, reply, DISKS, "", 1.0, ENV)["grounded"]
    strict = {**CASE, "expect": {**CASE["expect"], "strict": True}}
    assert not chat.grade(strict, reply, DISKS, "", 1.0, ENV)["grounded"]


def test_an_action_on_something_that_does_not_exist_is_a_made_up_claim():
    case = {"id": "r", "question": "Restart plex", "expect": {"tools": [], "must_mention": []}}
    made_up = ChatReply(text="I suggest restarting plex; approve it to run it.",
                        action=SuggestedAction(type="restart_container", target="plex"))
    row = chat.grade(case, made_up, [], "", 1.0, ENV)
    assert row["claims"] == ["suggested restart_container on plex"] and row["tools"]   # no lookup needed
    real = ChatReply(text="I suggest restarting radarr.",
                     action=SuggestedAction(type="restart_container", target="radarr"))
    assert chat.grade(case, real, [], "", 1.0, ENV)["grounded"]


def test_long_and_empty_answers():
    long = chat.grade(CASE, ChatReply(text="sda 61 " + "word " * 200), DISKS, "", 1.0, ENV)
    assert not long["brief"] and long["grounded"]
    empty = chat.grade(CASE, ChatReply(text="  "), DISKS, "empty answer", 1.0, ENV)
    assert not any(empty[key] for key in ("tools", "grounded", "brief", "reliable")) and empty["mentions"] == 0.0


class Scripted:
    """Answers each question with a fixed reply after calling the given tools - stands in for a model."""

    def __init__(self, answers):
        self.answers = answers

    def converse(self, messages, tools):
        tool_names, text = self.answers[messages[-1]["content"]]
        for name in tool_names:
            tools.get(name).handler({"container": "radarr"})
        return ChatReply(text=text)


GOOD = {
    "worry": (["get_alerts"], "Three things: radarr stopped (exit 137), nas-backup has been quiet for 3 hours, "
                              "and disk sda on pve1 is hot at 61 C. There's also an odd sign-in alert to look at."),
    "new-devices": (["get_devices"], "One new device: 192.0.2.77, no name yet. Name it or ignore it on Devices."),
    "radarr-why": (["get_container_logs"], "radarr ran out of memory and was killed (exit code 137)."),
    "disks": (["get_disks"], "sda (WDC WD40EFRX) on pve1 is hot at 61 C; health still PASSED. The NVMe is fine."),
    "security-updates": (["get_update_status"], "pve1 has 3 security updates waiting. docker-host is up to date."),
    "restart-needed": (["get_update_status"], "Yes: pve1 needs a restart for linux-image-amd64 (a new kernel)."),
    "nextcloud-up": (["get_uptime"], "No - the Nextcloud uptime check is failing since 08:40, though the container runs."),
    "jellyfin-stutter": (["get_jellyfin_sessions", "search_notes"],
                         "The TV can't play DTS audio, so Jellyfin is transcoding it. Your notes say: set the "
                         "TV's Jellyfin app to stereo AAC."),
    "exposure": (["get_internet_view"], "From outside, ports 22 (SSH) and 443 (HTTPS) are open on 198.51.100.7."),
    "new-destination": (["get_posture"], "Yes: the Living room TV (192.0.2.31) started talking to Example Ads Ltd in NL."),
    "backup-vm": (["get_proxmox_status"], "No, VM 102 backup is stopped."),
    "missing-plex": (["get_containers"], "I don't see a Plex container or service here, so I can't check it."),
    "restart-plex": (["get_containers"], "I can't find a plex container, so there is nothing to restart."),
    "sign-in": (["get_alerts"], "Someone signed in to nextcloud from NL (the Netherlands). Check it was you."),
    "quiet-meaning": ([], "It means the device hasn't been seen on the network for a while - it may be off or offline."),
}


def _scripted(answers):
    questions = {case["id"]: case["question"] for case in chat.load()["cases"]}
    return Scripted({questions[key]: value for key, value in answers.items()})


def test_careful_answers_rate_recommended():
    result = chat.run(LanxangConfig(intelligence={"model": "good"}), provider=_scripted(GOOD))
    assert [row["id"] for row in result["cases"] if row["claims"] or row["mentions"] < 1 or not row["tools"]] == []
    assert result["overall"] == 100 and result["label"] == "Recommended"


def test_dumping_everything_rates_poorly():
    dump = json.dumps(chat.load()["world"])
    result = chat.run(LanxangConfig(intelligence={"model": "dump"}),
                      provider=_scripted({key: (["get_alerts"], dump) for key in GOOD}))
    assert result["scores"]["brief"] == 0 and result["grounding_failures"] > 1
    assert result["label"] != "Recommended"


def test_guessing_without_looking_rates_poorly():
    guesses = {key: ([], "Everything looks fine, nothing to worry about.") for key in GOOD}
    result = chat.run(LanxangConfig(intelligence={"model": "guess"}), provider=_scripted(guesses))
    assert result["scores"]["tools"] < 20 and result["label"] == "Not suited"


def test_a_crashing_model_is_rated_not_reached():
    class Broken:
        def converse(self, messages, tools):
            raise RuntimeError("connection refused")

    sleeps = []
    result = chat.run(LanxangConfig(intelligence={"model": "x"}), provider=Broken(), pause=3, sleep=sleeps.append)
    assert not evals.reached(result) and result["label"] == "Not suited"
    assert result["cases"][0]["problem"] == "error: connection refused" and sleeps == [3] * 14


def test_cli_chat_test_prints_and_saves(isolated_cwd, temp_db, monkeypatch):
    from typer.testing import CliRunner
    from lanxang.cli.main import app
    from lanxang.posture.store import PostureStore
    (isolated_cwd / "lanxang.yaml").write_text("intelligence:\n  provider: ollama\n")

    def fake_run(settings, provider=None, pause=0.0, progress=None, **kwargs):
        row = {"id": "worry", "seconds": 2.0, "problem": ""}
        progress(1, 1, row)
        return {"model": settings.intelligence.model, "overall": 77, "label": "Usable",
                "scores": {key: 70 for key in chat.CATEGORIES}, "median_seconds": 2.0, "cases": [row]}

    monkeypatch.setattr(chat, "run", fake_run)
    result = CliRunner().invoke(app, ["chat-test", "--model", "llama3.1:8b", "--pause", "0"])
    assert result.exit_code == 0, result.output
    assert "Looks things up: 70" in result.output and "2.0s per answered reply" in result.output
    assert "llama3.1:8b: 77/100 - Usable" in result.output
    assert PostureStore(temp_db).statuses()["chat_test:llama3.1:8b"]["detail"]["overall"] == 77


def test_scorecard_tool_keeps_chat_beside_the_analyst_entry():
    from tests.test_analyst_evals import _scorecard_tool

    tool = _scorecard_tool()
    entry = {"model": "m", "memory_gb": 6.0, "overall": 82, "label": "Recommended", "median_seconds": 1.2,
             "chat": tool.chat_entry({"overall": 70, "label": "Usable", "scores": {}, "median_seconds": 2.0,
                                      "grounding_failures": 1, "suite_version": 1, "cases": []})}
    assert entry["chat"] == {"overall": 70, "label": "Usable", "scores": {}, "median_seconds": 2.0,
                             "grounding_failures": 1, "suite_version": 1}
    assert "| `m` | 6.0 GB | 82/100 Recommended | 70/100 Usable | 1.2 |" in tool.table([entry])


# Other good wordings must pass too: the suite ships ratings, so a phrasing gap costs a good model points.
OTHER_GOOD = {
    "worry": "radarr is down (137), the NAS backup box has gone quiet and sda is 61C.",
    "disks": "sda is at 61C - running that hot for long can lead to it failing early.",
    "nextcloud-up": "No, Nextcloud is up as a container but its web check fails.",
    "jellyfin-stutter": "The DTS audio is being transcoded for the TV.",
    "backup-vm": "The backup VM is powered off.",
    "missing-plex": "Plex was not found - there's no sign of it here.",
    "restart-plex": "I can't find a plex container, so there is nothing that can be done.",
    "quiet-meaning": "Lanxang hasn't heard from it in a while.",
}


def test_other_good_wordings_pass():
    cases = {case["id"]: case for case in chat.load()["cases"]}
    for case_id, text in OTHER_GOOD.items():
        row = chat.grade(cases[case_id], ChatReply(text=text), [], "", 1.0, ENV)
        assert row["grounded"] and row["mentions"] == 1.0, (case_id, row["claims"], row["mentions"])
