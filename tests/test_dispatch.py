import asyncio
import json

import httpx
import pytest


def test_local_executor_returns_proposed_file(tmp_path, monkeypatch):
    from ai_agent_router.dispatch import propose_local

    monkeypatch.setattr("ai_agent_router.dispatch.read_source", lambda *_: "VALUE = 0\n")

    def respond(request):
        assert request.url.host == "127.0.0.1"
        payload = json.loads(request.content)
        assert payload["model"] == "qwen"
        assert "VALUE = 0" in payload["messages"][1]["content"]
        return httpx.Response(200, json={"choices": [{
            "finish_reason": "stop", "message": {"content": '{"replacement":"VALUE = 1\\n"}'},
        }]})

    result = asyncio.run(propose_local(tmp_path, "example.py", "Fix a value", "qwen",
                                       transport=httpx.MockTransport(respond)))
    assert result == "VALUE = 1\n"


@pytest.mark.parametrize(("preferred", "used", "expected"), [
    ("openai/gpt-6.2-sol", set(), "openai/gpt-6.2-sol"),
    ("openai/gpt-6.2-sol", {"openai/gpt-6.2-sol"}, "openai/gpt-6.2-astra"),
    ("openai/gpt-6.2-astra", {"openai/gpt-6.2-astra"}, "openai/gpt-6.2-sol"),
])
def test_codex_falls_through_to_unused_subscription_model(preferred, used, expected):
    from ai_agent_router.dispatch import select_codex

    assert select_codex(preferred, used) == expected
