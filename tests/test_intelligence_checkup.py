import json

import pytest

from lanxang.intelligence.checkup import MAX_TOKENS, _whole, check_up
from lanxang.intelligence.providers import AIProviderError

GB = 1024 ** 3
ENVIRONMENT = {
    "system": {"hostname": "nas"},
    "hardware": {"memory": {"used_percent": 5.1}},
    "storage": [{"device": "/dev/md0", "mountpoint": "/media/films", "used_percent": 60},
                {"device": "/dev/md0", "mountpoint": "/media", "used_percent": 60},
                {"device": "/dev/sda1", "mountpoint": "/data", "used_percent": 91.2}],
    "containers": {"Docker": {"available": True, "containers": [
        {"name": "sonarr", "image": ["example/sonarr:latest"], "status": "exited", "id": "abc"},
        {"name": "vault", "status": "exited"}, {"name": "jellyfin", "status": "running"}]}},
    "virtualization": {"nodes": [{"name": "pve", "status": "online", "mem": GB, "maxmem": 4 * GB,
                                  "storage": [{"storage": "bulk", "used": 88, "total": 100}, {"storage": "off", "total": 0}],
                                  "zfs": [{"name": "tank", "health": "DEGRADED"}, {"name": "fast", "health": "ONLINE"}],
                                  "disks": [{"dev": "/dev/sdb", "model": "Disk", "serial": "S3CR3T", "health": "PASSED"}]}],
                       "guests": [{"name": "template", "template": True}, {"name": "photos", "status": "running"}]},
}
ALERTS = [{"title": "sonarr stopped", "detail": "exit code 137", "expected": None},
          {"title": "TV is off", "detail": "", "expected": {"reason": "at night"}}]


class Provider:

    def __init__(self, **said):
        self.said, self.asked = said, None

    def structured(self, system, payload, schema, timeout=None, max_tokens=None):
        self.asked, self.schema, self.max_tokens = payload, schema, max_tokens
        one = {"detail": "Look at it.", "severity": "warning", "restart": None}
        return {"summary": "Some trouble.", **{key: one for key in payload["problems"]}, **self.said}


def test_lanxang_picks_the_problems_and_the_model_explains_them():
    provider = Provider(p1={"detail": "It crashed. And then the text was cut o", "severity": "critical", "restart": "sonarr"})
    result = check_up(provider, ENVIRONMENT, ALERTS)
    assert [r.title for r in result.recommendations] == ["sonarr stopped", "Pool tank on pve is DEGRADED", "/data is 91% full"]
    assert provider.asked["more_problems"] == 1                                     # bulk at 88%
    first = result.recommendations[0]
    assert first.detail == "It crashed." and (first.action.type, first.action.target) == ("restart_container", "sonarr")
    assert result.summary == "Some trouble." and result.plan is None


def test_the_request_is_small_and_the_reply_has_limits():
    provider = Provider()
    check_up(provider, ENVIRONMENT, ALERTS)
    sent = json.dumps(provider.asked)
    assert len(sent) < 1000 and not any(word in sent for word in ("S3CR3T", "example/sonarr", "template", "TV is off", "/media/films"))
    assert provider.max_tokens == MAX_TOKENS and provider.schema["properties"]["summary"]["maxLength"]
    fields = provider.schema["properties"]
    assert fields["p1"]["properties"]["restart"]["anyOf"][0]["enum"] == ["sonarr"]  # only what this problem names
    assert fields["p2"]["properties"]["restart"] == {"type": "null"}


def test_nothing_wrong_and_an_empty_environment():
    for environment in ({}, {"storage": [{"device": "a", "mountpoint": "/", "used_percent": 20}], "containers": {}}):
        provider = Provider()
        assert check_up(provider, environment).recommendations == [] and provider.asked["problems"] == {}


def test_a_reply_with_a_part_missing_is_a_failure():
    class Short(Provider):
        def structured(self, *args, **kwargs):
            return {"summary": "Fine."}
    with pytest.raises(AIProviderError):
        check_up(Short(), ENVIRONMENT, ALERTS)


def test_whole_sentences():
    assert _whole("One. Two is cut") == "One." and _whole("No stop") == "No stop" and _whole(" Done. ") == "Done."


def test_analyze_uses_it_for_ollama_only(isolated_cwd, temp_db):
    from unittest.mock import patch

    from typer.testing import CliRunner

    from lanxang.cli.main import app
    from lanxang.intelligence.context import LanxangEnvironmentContext
    from lanxang.intelligence.providers import AnalysisResult
    from lanxang.knowledge.queries import KnowledgeQueries
    from lanxang.knowledge.store import KnowledgeStore

    environment = LanxangEnvironmentContext()
    environment.update("storage", ENVIRONMENT["storage"])
    KnowledgeStore().save_environment(environment)

    class Both(Provider):
        def analyze(self, context, tools=None):
            return AnalysisResult(summary="The long way.", recommendations=[])

    for name, expected in (("ollama", "Some trouble."), ("anthropic", "The long way.")):
        (isolated_cwd / "lanxang.yaml").write_text(f"intelligence:\n  provider: {name}\n")
        with patch("lanxang.cli.ai.get_provider", return_value=Both()):
            result = CliRunner().invoke(app, ["analyze", "--json"])
        assert result.exit_code == 0 and json.loads(result.output)["summary"] == expected
        assert KnowledgeQueries().latest_analysis()["summary"] == expected
