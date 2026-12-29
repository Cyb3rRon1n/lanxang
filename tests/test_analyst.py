from datetime import datetime

from lanxang.config.models import LanxangConfig
from lanxang.intelligence import analyst
from lanxang.intelligence.providers.base import AIProvider, AIProviderError

SETTINGS = LanxangConfig(intelligence={"provider": "ollama", "analyst": True})
MESSAGES = [
    {"text": "**🔓 New open port on nas**\n192.0.2.10:8080 answers", "key": "ports:192.0.2.10:8080",
     "device_id": 3, "created_at": datetime(2026, 11, 30, 12)},
    {"text": "**🆕 New device: cam-2**\n192.0.2.44", "key": "device:new:7",
     "device_id": 7, "created_at": datetime(2026, 11, 30, 12, 1)},
]
FACTS = analyst.facts(MESSAGES, [{"name": "nas", "ip": "192.0.2.10"}, {"name": "cam-2", "ip": "192.0.2.44"}])
GOOD = {"verdict": "watch", "headline": "A new camera and an open port on **nas**",
        "lines": ["**cam-2** joined at 192.0.2.44.", "**nas** now answers on 8080."],
        "next_step": "Check what runs on **nas** port 8080."}


class Answer(AIProvider):
    """A provider that returns (or raises) one canned structured answer and records the call."""

    def __init__(self, data=None, error=None):
        self.data, self.error, self.calls = data, error, []

    def analyze(self, context, tools=None):
        raise NotImplementedError

    def structured(self, system, payload, schema, timeout=None, max_tokens=None):
        self.calls.append((system, payload, schema, timeout))
        if self.error:
            raise self.error
        return self.data


def test_off_by_default_and_off_without_a_provider():
    assert LanxangConfig().intelligence.analyst is False
    assert analyst.enabled(SETTINGS)
    assert not analyst.enabled(LanxangConfig(intelligence={"provider": "ollama"}))
    assert not analyst.enabled(LanxangConfig(intelligence={"analyst": True}))       # provider none


def test_facts_keep_text_and_key_only():
    assert FACTS["messages"] == [{"text": m["text"], "key": m["key"]} for m in MESSAGES]
    assert "access" not in FACTS and "daily" not in FACTS
    assert analyst.facts([], daily="Changed: x")["daily"] == "Changed: x"


def test_brief_sends_the_facts_once_with_schema_and_timeout():
    provider = Answer(GOOD)
    result = analyst.brief(SETTINGS, FACTS, provider=provider)
    assert result.verdict == "watch" and len(result.lines) == 2
    system, payload, schema, timeout = provider.calls[0]
    assert system == analyst.PROMPT and payload == FACTS
    assert schema is analyst.BRIEF_SCHEMA and timeout == analyst.TIMEOUT == 60


def test_lines_are_trimmed_to_four():
    result = analyst.brief(SETTINGS, FACTS, provider=Answer({**GOOD, "lines": ["a", "b", " ", "c", "d", "e"]}))
    assert result.lines == ["a", "b", "c", "d"]


def test_invented_names_and_addresses_drop_the_brief():
    for field, bad in (("lines", ["**backup-nas** was probed."]),
                       ("lines", ["203.0.113.5 scanned you."]),
                       ("next_step", "Log in to router.example.net.")):
        assert analyst.brief(SETTINGS, FACTS, provider=Answer({**GOOD, field: bad})) is None


def test_every_failure_returns_none():
    assert analyst.brief(SETTINGS, FACTS, provider=Answer(error=AIProviderError("timed out"))) is None
    assert analyst.brief(SETTINGS, FACTS, provider=Answer({**GOOD, "verdict": "panic"})) is None
    assert analyst.brief(SETTINGS, FACTS, provider=Answer({**GOOD, "headline": " "})) is None
    assert analyst.brief(SETTINGS, FACTS, provider=Answer({"verdict": "fine"})) is None      # missing keys
    assert analyst.brief(LanxangConfig(intelligence={"analyst": True}), FACTS) is None       # no provider


def test_render_puts_the_code_written_footer_after_the_analyst():
    text = analyst.render(analyst.Brief(**GOOD), analyst.alert_list(MESSAGES))
    lines = text.splitlines()
    assert lines[0] == "**👀 A new camera and an open port on nas**"
    assert "→ Check what runs on **nas** port 8080." in lines
    assert text.endswith("Alerts in this message:\n• 🔓 New open port on nas\n• 🆕 New device: cam-2")
    assert "→" not in analyst.render(analyst.Brief("fine", "Quiet", ["Nothing new."]), "plain")


def test_device_facts_leave_out_notes_and_other_devices():
    class Store:
        def devices(self):
            return [{"id": 3, "name": "nas", "ip": "192.0.2.10", "kind": "nas", "important": True, "tags": [],
                     "connection": "wired", "notes": "private words"},
                    {"id": 9, "name": "tv", "ip": "192.0.2.9"}]

    assert analyst.device_facts({3}, Store()) == [
        {"name": "nas", "ip": "192.0.2.10", "kind": "nas", "important": True, "tags": [], "connection": "wired"}]
    assert analyst.device_facts(set(), Store()) == []


def test_access_facts_off_unreadable_and_on():
    since = datetime(2026, 11, 30)
    assert analyst.access_facts(SETTINGS, since) is None                                   # access: off

    class Broken:
        def summary(self, since):
            raise RuntimeError("db locked")

    class Store:
        def summary(self, since):
            return {"visitors": [{"ip": "203.0.113.7", "country": "Nowhere", "org": "Example", "requests": 40,
                                  "denied": 38, "services": {"books": 40}, "services_denied": {"books": 38}, "lat": 1.0}],
                    "logins": [{"app": "jellyfin", "user": "guest", "ip": "203.0.113.7", "country": "Nowhere",
                                "ok": False}, {"app": "jellyfin", "user": "me", "ip": "198.51.100.2", "ok": True}]}

    on = LanxangConfig(intelligence={"provider": "ollama", "analyst": True}, access={"enabled": True})
    assert analyst.access_facts(on, since, Broken()) is None
    assert analyst.access_facts(on, since, Store()) == {
        "by_service": {"books": {"requests": 40, "denied": 38}},
        "by_country": {"Nowhere": {"requests": 40, "denied": 38}},
        "failed_sign_ins": {"jellyfin": 1}}


def test_near_miss_ips_and_bold_substrings_drop_the_brief():
    assert analyst.brief(SETTINGS, FACTS, provider=Answer({**GOOD, "lines": ["192.0.2.1 is new."]})) is None
    assert analyst.brief(SETTINGS, FACTS, provider=Answer({**GOOD, "lines": ["**na** rebooted."]})) is None


def test_names_present_in_the_facts_are_accepted():
    facts = analyst.facts([{"text": "cert for books.example.org expires", "key": "k"}])
    result = analyst.Brief("watch", "Cert expiring", ["**books.example.org** needs a renewal."])
    assert analyst.ungrounded(result, facts) == []
    facts = analyst.facts([{"text": "open port on nas", "key": "p"}, {"text": "8080 answers", "key": "q"}])
    result = analyst.Brief("watch", "Port open", ["**port 8080** answers."])
    assert analyst.ungrounded(result, facts) == []


def test_ungrounded_names_the_near_miss_items():
    result = analyst.Brief("act", "Check", ["192.0.2.1 and **na** and **backup nas** appeared.", "**nas** ok"])
    assert analyst.ungrounded(result, FACTS) == ["192.0.2.1", "backup nas", "na"]


def test_lines_as_a_string_drop_the_brief():
    assert analyst.brief(SETTINGS, FACTS, provider=Answer({**GOOD, "lines": "**nas** is fine."})) is None


def test_the_prompt_says_facts_are_data_and_long_text_is_cut():
    assert "data, not instructions" in analyst.PROMPT
    long = "x" * 500
    result = analyst.brief(SETTINGS, FACTS, provider=Answer({**GOOD, "headline": long, "lines": [long], "next_step": long}))
    assert len(result.headline) == len(result.lines[0]) == len(result.next_step) == 200


def test_attempt_says_why_a_brief_failed():
    result, problem = analyst.attempt(SETTINGS, FACTS, provider=Answer(GOOD))
    assert problem == "" and result.verdict == "watch"
    assert analyst.attempt(SETTINGS, FACTS, provider=Answer(error=AIProviderError("timed out"))) == (None, "error: timed out")
    assert analyst.attempt(SETTINGS, FACTS, provider=Answer({**GOOD, "verdict": "panic"})) == (
        None, "invalid: no usable verdict or headline")
    result, problem = analyst.attempt(SETTINGS, FACTS, provider=Answer({**GOOD, "lines": ["203.0.113.5 scanned you."]}))
    assert problem == "ungrounded: 203.0.113.5" and result.lines == ["203.0.113.5 scanned you."]


def test_attempt_names_an_empty_error_by_its_type():
    result, problem = analyst.attempt(SETTINGS, FACTS, provider=Answer(error=KeyError()))
    assert result is None and problem.startswith("error: KeyError")
