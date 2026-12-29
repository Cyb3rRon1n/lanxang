import json
import logging
import re
import time

import requests

from lanxang.intelligence.providers.base import (
    ACTION_INSTRUCTIONS,
    ACTION_SCHEMA,
    PLAN_INSTRUCTIONS,
    PLAN_SCHEMA,
    ANALYSIS_SCHEMA,
    CHAT_SCHEMA,
    CHAT_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    AIProvider,
    AIProviderError,
    AnalysisResult,
    ChatReply,
    chat_reply_from_dict,
    plan_from_dict,
    recommendation_from_dict,
)
from lanxang.intelligence.tools import execute_tool


MAX_TOOL_ITERATIONS = 6
# Longest reply Lanxang asks for, in tokens: a model stuck in a loop (or writing its reasoning into the answer) stops
# here - about 2 minutes on a small iGPU - instead of running on until the request times out.
MAX_REPLY_TOKENS = 2048
# Every action Lanxang can propose is a restart, a stop or a resize: a chat answer that mentions none of them carries
# no action, so it needs no second request to fill one in.
MENTIONS_ACTION = re.compile(r"\b(restart|reboot|stop|resiz|more (cpu|memory|ram)|(cpu|memory) limit)", re.I)

logger = logging.getLogger(__name__)

PICK_ACTION_PROMPT = (
    "Below is a reply Lanxang wrote to the operator. Fill in the structured "
    "action suggestion it makes, if any: only when the reply itself "
    "recommends one of the actions below on a target it names. Otherwise "
    "action and plan are null - most replies need neither.\n\n"
    + ACTION_INSTRUCTIONS + "\n\n" + PLAN_INSTRUCTIONS
)
PICK_ACTION_SCHEMA = {
    "type": "object",
    "properties": {"action": ACTION_SCHEMA, "plan": PLAN_SCHEMA},
    "required": ["action", "plan"],
    "additionalProperties": False
}


class OllamaProvider(AIProvider):

    def __init__(
        self,
        model: str,
        host: str = "http://localhost:11434",
        timeout: int = 240,
        think: bool | None = False
    ):
        """
        timeout default was 120 before tool-use existed, when analyze()
        was always exactly one request. With tools enabled by default,
        a single analyze() call can now be several sequential requests
        (see _run_loop), each with a larger prompt (tool schemas) than
        before - measured against a real local llama3.1 with all six
        tools enabled, a single analyze() call took ~166s end to end,
        so 120s per individual request cut it close enough to actually
        fail. Doubled with headroom rather than tuned to the exact
        measurement.

        think=False keeps a thinking model (e.g. qwen3) from reasoning
        silently before answering - a real chat turn with thinking on
        took ~100s, close enough to Cloudflare's 100s limit to matter.
        None omits the field entirely, for an Ollama/model combination
        that rejects it outright.
        """

        self.model = model
        self.host = host.rstrip("/")
        self.timeout = timeout
        self.think = think

    def analyze(self, context: dict, tools: dict | None = None) -> AnalysisResult:

        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": json.dumps(context)}
        ]

        data = self._run_loop(messages, tools, ANALYSIS_SCHEMA)

        return AnalysisResult(
            summary=data["summary"],
            recommendations=[
                recommendation_from_dict(item)
                for item in data["recommendations"]
            ],
            plan=plan_from_dict(data.get("plan"))
        )

    def converse(self, messages: list, tools: dict | None = None) -> ChatReply:

        full_messages = [
            {"role": "system", "content": CHAT_SYSTEM_PROMPT},
            *messages
        ]

        data = self._run_loop(full_messages, tools, CHAT_SCHEMA, fallback=True, keep_draft=True)

        messages.append({
            "role": "assistant",
            "content": data["text"]
        })

        return chat_reply_from_dict(data)

    def structured(self, system, payload, schema, timeout=None, max_tokens=None):

        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": json.dumps(payload)}
        ]

        return self._parse(self._request(messages, schema, None, timeout=timeout, max_tokens=max_tokens))

    def _run_loop(self, messages, tools, schema, fallback=False, keep_draft=False):
        """
        Unlike AnthropicProvider, tools and the schema-constrained
        format are never sent in the same request - verified against
        a real local llama3.1: with both present, the model silently
        never emits tool_calls and just answers directly (not an
        error, just quietly wrong), rather than calling a tool first.
        So this runs a tools-only round-trip loop (no format) until
        the model stops asking for tools, then one dedicated
        format-only request (no tools) to get the final schema-shaped
        answer from whatever the conversation now contains. When no
        tools are offered at all, that reduces to the original single
        request - unchanged from before tool support existed.

        fallback (set for interactive chat) means the same final answer
        is still produced when the tool budget runs out, instead of
        raising: a chat turn should never dead-end. analyze keeps the
        strict raise, where a clear failure beats a guess.

        keep_draft (chat): the answer the model writes in its last tools
        round is kept as the reply, not thrown away and written again by the
        format request - that request also re-read the whole conversation,
        because dropping the tools changes the start of the prompt (Ollama
        0.40 refuses tools and format together). Measured on a small iGPU:
        the two cost 35-80 s of a chat turn. See _from_draft.
        """

        if not tools:
            return self._parse(self._request(messages, schema, None))

        ollama_tools = [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.input_schema
                }
            }
            for tool in tools.values()
        ]

        for _ in range(MAX_TOOL_ITERATIONS):

            message = self._request(messages, None, ollama_tools)

            tool_calls = message.get("tool_calls")

            if not tool_calls:
                if keep_draft and (message.get("content") or "").strip():
                    return self._from_draft(message["content"].strip())
                break

            messages.append(message)

            for call in tool_calls:

                function = call.get("function", {})

                result = execute_tool(
                    tools,
                    function.get("name"),
                    function.get("arguments") or {}
                )

                messages.append({
                    "role": "tool",
                    "content": json.dumps(result)
                })

        else:

            if not fallback:

                raise AIProviderError(
                    "Lanxang gave up after too many tool calls without a final answer."
                )

        return self._parse(self._request(messages, schema, None))

    def _from_draft(self, draft):
        """A chat reply from the answer the model already wrote. A model that wrote the JSON shape anyway is taken as
        is. Otherwise the answer is the text, and action/plan stay null unless it mentions an action Lanxang can
        propose: then one short request - that answer only, not the conversation - fills them in. The agent still
        grounds any action against live state before showing it."""

        try:
            data = json.loads(draft)
        except ValueError:
            data = None
        if isinstance(data, dict) and isinstance(data.get("text"), str):
            return {"text": data["text"], "action": data.get("action"), "plan": data.get("plan")}

        if not MENTIONS_ACTION.search(draft):
            return {"text": draft, "action": None, "plan": None}

        picked = self._parse(self._request([
            {"role": "system", "content": PICK_ACTION_PROMPT},
            {"role": "user", "content": draft}
        ], PICK_ACTION_SCHEMA, None))
        return {"text": draft, "action": picked.get("action"), "plan": picked.get("plan")}

    def _unload(self):
        """Have Ollama drop the model, so the next request loads a fresh copy. After a graphics driver fault a loaded
        model can keep answering with endless nonsense, and regular requests keep it loaded for good."""

        try:
            requests.post(f"{self.host}/api/generate", json={"model": self.model, "keep_alive": 0}, timeout=10)
        except requests.exceptions.RequestException as error:
            logger.warning("Couldn't ask Ollama to reload %s: %s", self.model, error)

    def _request(self, messages, schema, ollama_tools, timeout=None, max_tokens=None):

        timeout = timeout or self.timeout
        max_tokens = max_tokens or MAX_REPLY_TOKENS

        payload = {
            "model": self.model,
            "stream": False,
            "messages": messages,
            "options": {"num_predict": max_tokens}
        }

        if schema:
            payload["format"] = schema

        if ollama_tools:
            payload["tools"] = ollama_tools

        if self.think is not None:
            payload["think"] = self.think

        started = time.monotonic()

        try:
            response = requests.post(
                f"{self.host}/api/chat",
                json=payload,
                timeout=timeout
            )
            response.raise_for_status()
        except requests.exceptions.ConnectionError as error:
            raise AIProviderError(
                f"Could not reach Ollama at {self.host}. "
                "Is Ollama running?"
            ) from error
        except requests.exceptions.Timeout as error:
            self._unload()
            raise AIProviderError(
                f"Ollama request timed out after {timeout}s."
            ) from error
        except requests.exceptions.HTTPError as error:
            raise AIProviderError(
                f"Ollama API error: {error}"
            ) from error

        logger.debug("Ollama request to %s took %.2fs", self.host, time.monotonic() - started)
        data = response.json()
        if data.get("done_reason") == "length":
            logger.warning("Ollama reply from %s hit the %d-token limit and was cut off", self.model, max_tokens)
            self._unload()

        return data.get("message", {})

    def _parse(self, message):

        text = message.get("content")

        if not text:
            raise AIProviderError(
                "Ollama response did not contain any message content."
            )

        try:
            return json.loads(text)
        except json.JSONDecodeError as error:
            raise AIProviderError(
                f"Ollama response was not valid JSON (cut off, or the model is repeating itself): {error}"
            ) from error
