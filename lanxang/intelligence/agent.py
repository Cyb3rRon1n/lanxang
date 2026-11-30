from dataclasses import replace

from lanxang.actions import is_action_grounded
from lanxang.config.models import LanxangConfig
from lanxang.intelligence.providers import AIProvider, ChatReply
from lanxang.intelligence.tools import ToolDefinition, build_tools, execute_tool


def summarize_result(result) -> str:
    """
    One short, generic phrase for what a tool returned, so "How I got
    this" can say "40 rows" without any per-tool code: the size of the
    biggest list in the result, else a plain "returned data".
    """

    if not isinstance(result, dict):
        return "returned data"

    if result.get("error"):
        return "error: " + str(result["error"])[:120]

    sizes = [len(value) for value in result.values() if isinstance(value, list)]

    if sizes:
        return f"{max(sizes)} {'row' if max(sizes) == 1 else 'rows'}"

    return "returned data"


class _RecordingTools(dict):
    """
    The tools dict a provider gets for one turn. Wrapped handlers log each
    call to `steps`; get() also answers for names that aren't tools, so a
    hallucinated tool name is logged too (execute_tool reports it as an
    error either way). Providers only call .values() and execute_tool().
    """

    def __init__(self, tools: dict, steps: list):

        super().__init__({name: replace(tool, handler=self._wrap(name, tool.handler)) for name, tool in tools.items()})
        self.steps = steps

    def _wrap(self, name, handler):

        def recorded(arguments):

            try:
                result = handler(arguments)

            except Exception as error:
                self._record(name, arguments, False, "error: " + str(error)[:120])
                raise

            failed = isinstance(result, dict) and bool(result.get("error"))
            self._record(name, arguments, not failed, summarize_result(result))

            return result

        return recorded

    def _record(self, name, arguments, ok, summary):

        self.steps.append({"tool": name, "arguments": arguments, "ok": ok, "summary": summary})

    def get(self, name, default=None):
        # default is accepted for dict compatibility; an unknown name always gets the recording stub

        if name in self:
            return super().get(name)

        def unknown(arguments):

            self._record(name, arguments, False, f"error: Unknown tool: {name}")

            return {"error": f"Unknown tool: {name}"}

        return ToolDefinition(name=name, description="", input_schema={}, handler=unknown)


class LanxangAgent:
    """
    Runs a multi-turn conversation through an AI provider's tool-use
    loop, backing lanxang chat. Plays the same orchestration role
    LanxangAnalyzer plays for lanxang analyze's single-shot flow, but for
    an ongoing session that has no guaranteed prior lanxang discover.
    """

    def __init__(self, provider: AIProvider, config: LanxangConfig):

        self.provider = provider
        self.config = config
        self.tools = build_tools(config)

    def converse(self, messages: list, tools: bool = True) -> ChatReply:

        steps = []
        offered = _RecordingTools(self.tools, steps) if tools else {}

        reply = self.provider.converse(self._with_notes(messages, steps), offered)
        reply.steps = steps

        if not reply.action and not reply.plan:
            return reply

        environment = self._live_environment()

        if reply.action and not is_action_grounded(reply.action, environment):
            reply.action = None

        if reply.plan and not all(
            is_action_grounded(step.action, environment)
            for step in reply.plan.steps
        ):

            # Same "drop the whole plan on one bad step" rule
            # LanxangAnalyzer applies - see its analyze() for why.
            reply.plan = None

        if reply.plan and reply.action:

            # Seen in real testing: the model can propose a plan and
            # still fill in the standalone action (usually a copy of
            # the plan's own first step), which would print as a
            # redundant "suggested action" alongside the plan. The
            # prompt asks the model not to do this, but that's not
            # enforced - same reasoning as grounding above.
            reply.action = None

        return reply

    def _with_notes(self, messages: list, steps: list | None = None) -> list:
        """
        Attach pinned notes + the best-matching note sections to the latest
        question, instead of trusting the model to call search_notes -
        found live: a small local model often skips the lookup and answers
        from generic knowledge (or misreads a failed tool call). Works on a
        copy, so the session history doesn't accumulate the excerpts.
        """

        knowledge = self.config.knowledge

        if not (knowledge.pinned_paths or (knowledge.notes_paths and knowledge.auto_context)):
            return messages

        last = next(
            (index for index in range(len(messages) - 1, -1, -1)
             if messages[index].get("role") == "user" and isinstance(messages[index].get("content"), str)),
            None
        )

        if last is None:
            return messages

        question = messages[last]["content"]
        parts = []

        for path in knowledge.pinned_paths:

            try:
                with open(path, errors="replace") as handle:
                    parts.append(f"[Pinned: {path}]\n{handle.read()[:3000]}")
                self._note_step(steps, path, "")

            except OSError:
                continue

        if knowledge.notes_paths and knowledge.auto_context:

            from lanxang.knowledge.notes import search_notes

            for hit in search_notes(knowledge.notes_paths, question, limit=knowledge.auto_context)["results"]:
                parts.append(f"[Note: {hit['file']} - {hit['section']}]\n{hit['excerpt'][:900]}")
                self._note_step(steps, hit["file"], hit["section"])

        if not parts:
            return messages

        augmented = list(messages)
        augmented[last] = {
            **messages[last],
            "content": (
                "Background from the operator's own notes (use it if relevant, "
                "verify with tools, ignore if unrelated):\n\n"
                + "\n\n".join(parts)
                + f"\n\nQuestion: {question}"
            )
        }

        return augmented

    @staticmethod
    def _note_step(steps, file, section):
        """Notes are added to the question, not fetched by the model, but the owner should still see them."""

        if steps is not None:
            steps.append({"tool": "notes", "arguments": {"file": file, "section": section}, "ok": True,
                          "summary": "added to the question"})

    def _live_environment(self) -> dict:
        """
        A minimal, freshly-queried stand-in for the saved environment
        snapshot lanxang analyze grounds suggested actions against.
        Chat has no guaranteed prior lanxang discover to read a
        snapshot from, so it grounds against current live state
        instead - the same read paths the get_containers/
        get_proxmox_status tools already use, not a second copy of
        the connection logic.
        """

        from lanxang.docker import collect_containers

        environment = {
            "containers": {
                "Docker": collect_containers()
            }
        }

        if "get_proxmox_status" in self.tools:

            proxmox_data = execute_tool(self.tools, "get_proxmox_status", {})

            environment["virtualization"] = {
                "guests": proxmox_data.get("guests", [])
            }

            if "error" in proxmox_data:

                # Lets lanxang/web/chat.py's execute_step() tell "Proxmox is
                # down" (503) apart from "this target genuinely doesn't
                # exist" (409) - known_guest_ids()/the CLI only ever read
                # "guests", so this extra key doesn't affect them.
                environment["virtualization"]["error"] = proxmox_data["error"]

        from lanxang.libvirt import collect_guests

        libvirt = collect_guests()

        if libvirt.get("available"):

            # Plugin-keyed, same shape lanxang discover's LibvirtPlugin already
            # writes - known_libvirt_guest_names() reads this directly, and
            # known_guest_ids()'s own flat "guests" read (set just above, for
            # Proxmox) is unaffected since that's a different dict key.
            environment.setdefault("virtualization", {})["Libvirt"] = libvirt

        return environment
