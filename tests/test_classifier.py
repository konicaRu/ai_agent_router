import asyncio
import json
from time import perf_counter

import httpx
import pytest

from ai_agent_router.routing import Request, Rules


@pytest.mark.parametrize(("reply", "route", "outcome"), [
    ('{"route":"codex"}', "codex", "classified"),
    ('{"route":"diagnose"}', "diagnose", "classified"),
    ('{"route":"local"}', "diagnose", "invalid_response"),
    ('not json', "diagnose", "invalid_response"),
    ('{"route":"codex","reason":"untrusted"}', "diagnose", "invalid_response"),
])
def test_validates_response(reply, route, outcome):
    from ai_agent_router.classifier import ClassifierConfig, route_task

    def respond(request):
        assert request.url == "http://127.0.0.1:1234/v1/chat/completions"
        body = json.loads(request.content)
        assert body["max_tokens"] <= 100
        assert body["response_format"]["type"] == "json_schema"
        return httpx.Response(200, json={"choices": [{"message": {"content": reply}}]})

    result = asyncio.run(route_task(
        Request(task="Найди причину неверного итога"), Rules(), ClassifierConfig(model="qwen"),
        transport=httpx.MockTransport(respond),
    ))
    assert result.decision.route == route
    assert result.outcome == outcome


@pytest.mark.parametrize(("request_data", "expected"), [
    ({"task": "deploy production"}, "diagnose"),
    ({"task": "rename field"}, "local"),
    ({"task": "unknown", "override": "local"}, "diagnose"),
    ({"task": "unknown", "diagnose_only": True}, "diagnose"),
])
def test_rules_and_overrides_take_precedence(request_data, expected):
    from ai_agent_router.classifier import ClassifierConfig, route_task

    def unexpected(_request):
        pytest.fail("Classifier called despite deterministic decision")

    result = asyncio.run(route_task(
        Request(**request_data), Rules(local=["rename"], high_risk=["deploy"]),
        ClassifierConfig(model="qwen"), transport=httpx.MockTransport(unexpected),
    ))
    assert result.decision.route == expected
    assert result.outcome == "rules"


def test_deadline_cancels_request():
    from ai_agent_router.classifier import ClassifierConfig, route_task

    async def delayed(_request):
        await asyncio.sleep(5)
        pytest.fail("The classifier should have cancelled this request")

    start = perf_counter()
    result = asyncio.run(route_task(
        Request(task="ambiguous"), Rules(), ClassifierConfig(model="qwen", timeout_seconds=0.05),
        transport=httpx.MockTransport(delayed),
    ))
    assert perf_counter() - start < 1
    assert result.decision.route == "diagnose"
    assert result.outcome == "timeout"


def test_server_error_returns_to_diagnostics():
    from ai_agent_router.classifier import ClassifierConfig, route_task

    result = asyncio.run(route_task(
        Request(task="ambiguous"), Rules(), ClassifierConfig(model="qwen"),
        transport=httpx.MockTransport(lambda _: httpx.Response(503)),
    ))
    assert result.decision.route == "diagnose"
    assert result.outcome == "unavailable"
