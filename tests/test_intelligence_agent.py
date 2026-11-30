from unittest.mock import patch

from lanxang.config.models import LanxangConfig
from lanxang.intelligence.agent import LanxangAgent
from lanxang.intelligence.providers.base import (
    AIProvider,
    ChatReply,
    PlanStep,
    SuggestedAction,
    SuggestedPlan,
)


class FakeProvider(AIProvider):

    def __init__(self, reply: ChatReply):

        self.reply = reply
        self.received_messages = None
        self.received_tools = None

    def analyze(self, context, tools=None):
        raise NotImplementedError

    def converse(self, messages, tools=None):

        self.received_messages = messages
        self.received_tools = tools

        return self.reply


def test_converse_keeps_action_when_target_is_a_known_container():

    reply = ChatReply(
        text="I'll flag plex for a restart.",
        action=SuggestedAction(type="restart_container", target="plex")
    )

    agent = LanxangAgent(FakeProvider(reply), LanxangConfig())

    with patch(
        "lanxang.docker.collect_containers",
        return_value={"available": True, "containers": [{"name": "plex"}]}
    ):

        result = agent.converse([{"role": "user", "content": "how's plex?"}])

    assert result.action is not None
    assert result.action.target == "plex"


def test_converse_drops_action_for_hallucinated_container():

    reply = ChatReply(
        text="I'll flag ghost for a restart.",
        action=SuggestedAction(type="restart_container", target="ghost")
    )

    agent = LanxangAgent(FakeProvider(reply), LanxangConfig())

    with patch(
        "lanxang.docker.collect_containers",
        return_value={"available": True, "containers": [{"name": "plex"}]}
    ):

        result = agent.converse([{"role": "user", "content": "how's ghost?"}])

    assert result.action is None


def test_converse_passes_no_action_through_unchanged():

    reply = ChatReply(text="Nothing stands out right now.", action=None)

    agent = LanxangAgent(FakeProvider(reply), LanxangConfig())

    with patch(
        "lanxang.docker.collect_containers",
        return_value={"available": True, "containers": []}
    ):

        result = agent.converse([{"role": "user", "content": "how's it going?"}])

    assert result.action is None
    assert result.text == "Nothing stands out right now."


def test_converse_keeps_plan_when_every_step_is_grounded():

    reply = ChatReply(
        text="Here's how to recover the media stack.",
        plan=SuggestedPlan(
            summary="Recover the media stack",
            steps=[
                PlanStep(
                    action=SuggestedAction(type="stop_container", target="sonarr"),
                    rationale="sonarr is holding a lock radarr needs"
                ),
                PlanStep(
                    action=SuggestedAction(type="restart_container", target="radarr"),
                    rationale="will pick up cleanly once sonarr is stopped"
                ),
            ]
        )
    )

    agent = LanxangAgent(FakeProvider(reply), LanxangConfig())

    with patch(
        "lanxang.docker.collect_containers",
        return_value={
            "available": True,
            "containers": [{"name": "sonarr"}, {"name": "radarr"}]
        }
    ):

        result = agent.converse([{"role": "user", "content": "help me recover"}])

    assert result.plan is not None
    assert len(result.plan.steps) == 2


def test_converse_clears_standalone_action_when_a_plan_is_also_present():
    """
    Seen against a real Ollama model: it filled in both a plan and a
    standalone action (a copy of the plan's first step), which would
    print as a redundant suggestion alongside the plan.
    """

    reply = ChatReply(
        text="Here's how to recover the media stack.",
        action=SuggestedAction(type="stop_container", target="sonarr"),
        plan=SuggestedPlan(
            summary="Recover the media stack",
            steps=[
                PlanStep(
                    action=SuggestedAction(type="stop_container", target="sonarr"),
                    rationale="sonarr is holding a lock radarr needs"
                ),
                PlanStep(
                    action=SuggestedAction(type="restart_container", target="radarr"),
                    rationale="will pick up cleanly once sonarr is stopped"
                ),
            ]
        )
    )

    agent = LanxangAgent(FakeProvider(reply), LanxangConfig())

    with patch(
        "lanxang.docker.collect_containers",
        return_value={
            "available": True,
            "containers": [{"name": "sonarr"}, {"name": "radarr"}]
        }
    ):

        result = agent.converse([{"role": "user", "content": "help me recover"}])

    assert result.plan is not None
    assert result.action is None


def test_converse_drops_entire_plan_when_one_step_is_ungrounded():

    reply = ChatReply(
        text="Here's how to recover the media stack.",
        plan=SuggestedPlan(
            summary="Recover the media stack",
            steps=[
                PlanStep(
                    action=SuggestedAction(type="stop_container", target="sonarr"),
                    rationale="sonarr is holding a lock radarr needs"
                ),
                PlanStep(
                    action=SuggestedAction(type="restart_container", target="ghost"),
                    rationale="will pick up cleanly once sonarr is stopped"
                ),
            ]
        )
    )

    agent = LanxangAgent(FakeProvider(reply), LanxangConfig())

    with patch(
        "lanxang.docker.collect_containers",
        return_value={"available": True, "containers": [{"name": "sonarr"}]}
    ):

        result = agent.converse([{"role": "user", "content": "help me recover"}])

    assert result.plan is None


def test_agent_builds_tools_from_config_once():

    config = LanxangConfig()
    config.monitoring.enabled = True

    agent = LanxangAgent(FakeProvider(ChatReply(text="ok")), config)

    assert "get_monitoring" in agent.tools
    assert "get_proxmox_status" not in agent.tools


def test_live_environment_carries_proxmox_error_for_503_gating():
    """
    lanxang/web/chat.py's execute_step() needs to tell "Proxmox is down" (503)
    apart from "this target genuinely doesn't exist" (409) - it does that by
    reading environment["virtualization"]["error"], which _live_environment()
    only sets when get_proxmox_status's own tool call came back with one.
    """

    config = LanxangConfig()
    config.proxmox.enabled = True

    agent = LanxangAgent(FakeProvider(ChatReply(text="ok")), config)

    with patch("lanxang.docker.collect_containers", return_value={"available": True, "containers": []}), \
         patch("lanxang.intelligence.agent.execute_tool", return_value={"error": "Could not reach Proxmox at https://pve:8006."}):

        environment = agent._live_environment()

    assert environment["virtualization"]["error"] == "Could not reach Proxmox at https://pve:8006."
    assert environment["virtualization"]["guests"] == []


def test_live_environment_omits_error_key_when_proxmox_is_healthy():

    config = LanxangConfig()
    config.proxmox.enabled = True

    agent = LanxangAgent(FakeProvider(ChatReply(text="ok")), config)

    with patch("lanxang.docker.collect_containers", return_value={"available": True, "containers": []}), \
         patch("lanxang.intelligence.agent.execute_tool", return_value={"guests": [{"vmid": 100}]}):

        environment = agent._live_environment()

    assert "error" not in environment["virtualization"]


def test_live_environment_grounds_libvirt_guest_restart_action():
    """
    _live_environment() never collected libvirt guests, so
    restart_libvirt_guest/stop_libvirt_guest suggestions were always
    dropped as ungrounded - known_libvirt_guest_names() already reads
    the plugin-keyed shape (environment["virtualization"]["Libvirt"]),
    this just needs to actually be populated from collect_guests().
    """

    from lanxang.actions import is_action_grounded
    from lanxang.intelligence.providers.base import SuggestedAction

    agent = LanxangAgent(FakeProvider(ChatReply(text="ok")), LanxangConfig())

    with patch("lanxang.docker.collect_containers", return_value={"available": True, "containers": []}), \
         patch(
             "lanxang.libvirt.collect_guests",
             return_value={"available": True, "guests": [{"name": "win11", "state": "running"}]}
         ):

        environment = agent._live_environment()

    assert is_action_grounded(
        SuggestedAction(type="restart_libvirt_guest", target="win11"),
        environment
    )


def test_live_environment_omits_libvirt_key_when_unavailable():

    agent = LanxangAgent(FakeProvider(ChatReply(text="ok")), LanxangConfig())

    with patch("lanxang.docker.collect_containers", return_value={"available": True, "containers": []}), \
         patch("lanxang.libvirt.collect_guests", return_value={"available": False, "guests": []}):

        environment = agent._live_environment()

    assert "Libvirt" not in environment.get("virtualization", {})


def test_live_environment_keeps_proxmox_guests_grounded_alongside_libvirt():

    from lanxang.actions import is_action_grounded
    from lanxang.intelligence.providers.base import SuggestedAction

    config = LanxangConfig()
    config.proxmox.enabled = True

    agent = LanxangAgent(FakeProvider(ChatReply(text="ok")), config)

    with patch("lanxang.docker.collect_containers", return_value={"available": True, "containers": []}), \
         patch("lanxang.intelligence.agent.execute_tool", return_value={"guests": [{"vmid": 100}]}), \
         patch(
             "lanxang.libvirt.collect_guests",
             return_value={"available": True, "guests": [{"name": "win11", "state": "running"}]}
         ):

        environment = agent._live_environment()

    assert is_action_grounded(
        SuggestedAction(type="restart_guest", target="100"),
        environment
    )

    assert is_action_grounded(
        SuggestedAction(type="restart_libvirt_guest", target="win11"),
        environment
    )


class ToolCallingProvider(AIProvider):
    """Calls tools the way the real providers do: through execute_tool()."""

    def __init__(self, calls):

        self.calls = calls

    def analyze(self, context, tools=None):
        raise NotImplementedError

    def converse(self, messages, tools=None):

        from lanxang.intelligence.tools import execute_tool

        for name, arguments in self.calls:
            execute_tool(tools, name, arguments)

        return ChatReply(text="done")


def test_converse_records_every_tool_call_as_a_step():

    from lanxang.intelligence.tools import ToolDefinition

    def boom(arguments):
        raise RuntimeError("proxmox is down")

    agent = LanxangAgent(ToolCallingProvider([
        ("good", {"container": "jellyfin"}),
        ("soft", {}),
        ("boom", {"x": 1}),
        ("ghost", {"y": 2}),
    ]), LanxangConfig())
    agent.tools = {
        "good": ToolDefinition("good", "", {}, lambda arguments: {"rows": [1, 2, 3]}),
        "soft": ToolDefinition("soft", "", {}, lambda arguments: {"error": "no luck"}),
        "boom": ToolDefinition("boom", "", {}, boom),
    }

    steps = agent.converse([{"role": "user", "content": "hi"}]).steps

    assert [(s["tool"], s["ok"], s["summary"]) for s in steps] == [
        ("good", True, "3 rows"),
        ("soft", False, "error: no luck"),
        ("boom", False, "error: proxmox is down"),
        ("ghost", False, "error: Unknown tool: ghost"),
    ]
    assert steps[0]["arguments"] == {"container": "jellyfin"}
    assert agent.tools["good"].handler is not None     # the shared tools are not replaced


def test_converse_records_notes_added_to_the_question(tmp_path):

    note = tmp_path / "pinned.md"
    note.write_text("router lives in the hall")
    config = LanxangConfig()
    config.knowledge.pinned_paths = [str(note)]

    steps = LanxangAgent(FakeProvider(ChatReply(text="ok")), config).converse(
        [{"role": "user", "content": "where?"}]).steps

    assert steps == [{"tool": "notes", "arguments": {"file": str(note), "section": ""},
                      "ok": True, "summary": "added to the question"}]


def test_reply_to_dict_includes_steps():

    from lanxang.web.chat import reply_to_dict

    reply = ChatReply(text="x", steps=[{"tool": "a", "arguments": {}, "ok": True, "summary": "1 row"}])

    assert reply_to_dict(reply)["steps"] == reply.steps
