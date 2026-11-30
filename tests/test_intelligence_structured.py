import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from lanxang.intelligence.providers.anthropic_provider import AnthropicProvider
from lanxang.intelligence.providers.base import AIProvider, AIProviderError
from lanxang.intelligence.providers.ollama_provider import OllamaProvider

SCHEMA = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"]}


def test_ollama_structured_sends_system_payload_schema_and_timeout():
    with patch("requests.post") as post:
        post.return_value.json.return_value = {"message": {"content": '{"ok": true}'}}
        data = OllamaProvider(model="qwen3:8b").structured("Be brief.", {"a": 1}, SCHEMA, timeout=60)
    assert data == {"ok": True}
    body = post.call_args.kwargs["json"]
    assert body["format"] == SCHEMA and "tools" not in body
    assert body["messages"] == [{"role": "system", "content": "Be brief."},
                                {"role": "user", "content": json.dumps({"a": 1})}]
    assert post.call_args.kwargs["timeout"] == 60


def test_ollama_structured_keeps_the_provider_timeout_by_default():
    with patch("requests.post") as post:
        post.return_value.json.return_value = {"message": {"content": '{"ok": true}'}}
        OllamaProvider(model="m", timeout=240).structured("s", {}, SCHEMA)
    assert post.call_args.kwargs["timeout"] == 240


def test_ollama_structured_bad_json_raises_provider_error():
    with patch("requests.post") as post:
        post.return_value.json.return_value = {"message": {"content": "not json"}}
        with pytest.raises(AIProviderError):
            OllamaProvider(model="m").structured("s", {}, SCHEMA)


def test_anthropic_structured_uses_system_schema_and_timeout():
    provider = AnthropicProvider.__new__(AnthropicProvider)
    provider.model, provider.client = "claude-opus-5", MagicMock()
    provider.client.messages.create.return_value = SimpleNamespace(
        stop_reason="end_turn", content=[SimpleNamespace(type="text", text='{"ok": false}')])
    assert provider.structured("Be brief.", {"a": 1}, SCHEMA, timeout=60) == {"ok": False}
    kwargs = provider.client.messages.create.call_args.kwargs
    assert kwargs["system"] == "Be brief." and kwargs["timeout"] == 60 and "tools" not in kwargs
    assert kwargs["output_config"]["format"]["schema"] == SCHEMA
    assert kwargs["messages"] == [{"role": "user", "content": json.dumps({"a": 1})}]


def test_a_provider_without_structured_says_so():
    class AnalyzeOnly(AIProvider):
        def analyze(self, context, tools=None):
            return None

    with pytest.raises(NotImplementedError):
        AnalyzeOnly().structured("s", {}, SCHEMA)
