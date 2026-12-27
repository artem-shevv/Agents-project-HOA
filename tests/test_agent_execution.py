import json
from types import SimpleNamespace

import httpx
import pytest
from google.adk.models.llm_request import LlmRequest
from google.genai import types
from openai import APIConnectionError, BadRequestError

from hoa.config import ModelConfig
from hoa.model import PolzaLlm


async def test_adapter_reserves_last_call_for_answer(monkeypatch):
    monkeypatch.setattr("hoa.model.provider_config", lambda: ModelConfig(api_key="test-key", provider="test-route"))

    async def observe(*args):
        pass

    model = PolzaLlm(observe)
    model._calls = 8
    captured = {}

    async def complete(messages, tools=None, **kwargs):
        captured.update(messages=messages, tools=tools)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Данных недостаточно.", tool_calls=[]))],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
        )

    monkeypatch.setattr(PolzaLlm, "complete", lambda self, *args, **kwargs: complete(*args, **kwargs))
    request = LlmRequest(
        contents=[types.Content(role="user", parts=[types.Part(text="График работ")])],
        config=types.GenerateContentConfig(
            tools=[types.Tool(function_declarations=[types.FunctionDeclaration(name="plan_maintenance")])]
        ),
    )
    async for response in model.generate_content_async(request):
        assert response.content.parts[0].text
    assert not captured["tools"]
    assert any("Заверши" in str(m.get("content")) for m in captured["messages"])
    await model.close()


async def test_real_adk_loop_finishes_and_caches_repeated_tool_reads(store, monkeypatch):
    from google.adk.sessions import InMemorySessionService

    from hoa.agent import execute_run
    from hoa.domain import Domain

    monkeypatch.setattr("hoa.model.provider_config", lambda: ModelConfig(api_key="test-key", provider="test-route"))
    queries = []
    original = Domain.consumption

    def counted(self, zone="all"):
        queries.append(zone)
        return original(self, zone)

    monkeypatch.setattr(Domain, "consumption", counted)

    async def response(self, messages, tools=None, *, max_tokens=2300):
        self._calls += 1
        if max_tokens == 60:
            content, calls = '{"allowed":true}', []
        elif tools:
            content = None
            calls = [
                SimpleNamespace(
                    id=f"call-{self._calls}",
                    function=SimpleNamespace(name="analyze_consumption", arguments='{"zone_id":"all"}'),
                )
            ]
        else:
            content, calls = "Показания проверены. Причина роста требует дополнительного осмотра.", []
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=calls))],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
        )

    monkeypatch.setattr(PolzaLlm, "complete", response)
    with store.connection() as db:
        db.execute("INSERT INTO users VALUES('manager','hash','manager','H1')")
        db.execute("INSERT INTO sessions VALUES('loop-session','manager','Проверка',0)")
    run_id = store.enqueue(
        "manager", "loop-session", "Проверь потребление", "loop-test-123", scenario="consumption"
    )
    run = store.claim()
    sessions = InMemorySessionService()
    await execute_run(store, None, sessions, run)
    result = store.one("SELECT status,answer FROM runs WHERE id=?", (run_id,))
    assert result["status"] == "done" and result["answer"]
    assert len(queries) == 1
    assert store.all("SELECT * FROM events WHERE run=? AND type='tool_result'", (run_id,))


async def test_missing_evidence_is_a_soft_answer_without_a_false_saved_draft_claim(store, monkeypatch):
    from google.adk.sessions import InMemorySessionService

    from hoa.agent import execute_run

    monkeypatch.setattr("hoa.model.provider_config", lambda: ModelConfig(api_key="test-key", provider="test-route"))

    async def response(self, messages, tools=None, *, max_tokens=2300):
        self._calls += 1
        calls = []
        if max_tokens == 60:
            content = '{"allowed":true}'
        elif self._calls == 2:
            content = None
            calls = [
                SimpleNamespace(
                    id="bad-draft",
                    function=SimpleNamespace(
                        name="prepare_action",
                        arguments='{"kind":"ticket","title":"Осмотр","body":"Проверить свет","evidence_ids":["UNKNOWN"]}',
                    ),
                )
            ]
        else:
            content = "Черновик сохранён."
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content, tool_calls=calls))],
            usage=SimpleNamespace(prompt_tokens=1, completion_tokens=1, total_tokens=2),
        )

    monkeypatch.setattr(PolzaLlm, "complete", response)
    with store.connection() as db:
        db.execute("INSERT INTO users VALUES('manager','hash','manager','H1')")
        db.execute("INSERT INTO sessions VALUES('draft-session','manager','Проверка',0)")
    run_id = store.enqueue(
        "manager", "draft-session", "Подготовь заявку на осмотр", "draft-guard-123", scenario="incidents"
    )
    await execute_run(store, None, InMemorySessionService(), store.claim())
    run = store.one("SELECT status,answer,error FROM runs WHERE id=?", (run_id,))
    assert run["status"] == "done" and not run["error"]
    assert "Черновик не сохранён" in run["answer"]
    assert not store.all("SELECT * FROM drafts")


def test_network_error_is_not_reported_as_balance_problem():
    from hoa.agent import failure_message

    error = APIConnectionError(request=httpx.Request("POST", "https://polza.ai/api/v1/chat/completions"))
    message = failure_message(error)
    assert "соединение" in message.lower() and "баланс" not in message.lower()


@pytest.mark.parametrize("nested", [False, True])
def test_polza_bad_request_reports_trace_without_exposing_upstream_body(nested):
    from hoa.agent import failure_message

    trace = "01d2a771-e639-41c9-aef1-ab14e6fe6796"
    payload = {"trace_id": trace, "message": "untrusted upstream text"}
    error = BadRequestError(
        "test",
        response=httpx.Response(
            400, request=httpx.Request("POST", "https://polza.ai/api/v1/chat/completions")
        ),
        body={"error": payload} if nested else payload,
    )
    message = failure_message(error)
    assert "HTTP 400" in message and trace in message
    assert "untrusted upstream text" not in message
    payload["trace_id"] = "not-a-trace"
    assert "not-a-trace" not in failure_message(error)


@pytest.mark.parametrize("cause_type,expected_calls", [(httpx.ConnectTimeout, 2), (httpx.ReadError, 1)])
async def test_transport_repeats_only_a_connection_failure_before_send(
    monkeypatch, cause_type, expected_calls
):
    from unittest.mock import AsyncMock

    monkeypatch.setattr("hoa.model.provider_config", lambda: ModelConfig(api_key="test-key", provider="test-route"))
    events = []

    async def observe(kind, data):
        events.append(kind)

    model = PolzaLlm(observe)
    error = APIConnectionError(request=httpx.Request("POST", "https://polza.ai/api/v1/chat/completions"))
    error.__cause__ = cause_type("test connection failure")
    message = SimpleNamespace(content="Готово", tool_calls=[])
    result = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=SimpleNamespace()
    )
    create = AsyncMock(side_effect=[error, result])
    monkeypatch.setattr(model._client.chat.completions, "create", create)
    try:
        if expected_calls == 2:
            assert await model.complete([{"role": "user", "content": "Проверь дом"}]) is result
            assert "status" in events
        else:
            with pytest.raises(APIConnectionError):
                await model.complete([{"role": "user", "content": "Проверь дом"}])
        assert create.call_count == expected_calls
    finally:
        await model.close()


async def test_provider_display_name_does_not_reject_successful_completion(monkeypatch):
    config = ModelConfig(
        api_key="fixture-key", provider="relace/prime", model="deepseek/deepseek-v4.1-flash",
        fallbacks="backup/route|backup/model",
    )
    monkeypatch.setattr("hoa.model.provider_config", lambda: config)
    events = []
    requests = []

    async def observe(kind, data):
        events.append((kind, data))

    def gateway(request):
        body = json.loads(request.content)
        requests.append(body)
        assert body["model"] == config.model
        assert body["provider"] == {"only": ["relace/prime"], "order": ["relace/prime"], "allow_fallbacks": False}
        return httpx.Response(200, json={
            "id": "fixture-generation",
            "object": "chat.completion",
            "created": 1,
            "model": config.model,
            "provider": "Relace",
            "choices": [{
                "index": 0, "finish_reason": "stop",
                "message": {"role": "assistant", "content": "Готово"},
            }],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
        })

    monkeypatch.setattr(
        "hoa.model.DefaultAsyncHttpxClient",
        lambda **kwargs: httpx.AsyncClient(transport=httpx.MockTransport(gateway), **kwargs),
    )
    model = PolzaLlm(observe)
    try:
        result = await model.complete([{"role": "user", "content": "Проверь дом"}])
        assert result.choices[0].message.content == "Готово"
        assert len(requests) == 1
        usage, = [payload for kind, payload in events if kind == "usage"]
        assert (usage["requested_provider"], usage["actual_provider"]) == ("relace/prime", "Relace")
    finally:
        await model.close()


@pytest.mark.parametrize("status", [503, 401])
async def test_fallback_is_explicit_and_stays_on_successful_route(monkeypatch, status):
    from unittest.mock import AsyncMock

    from openai import APIStatusError

    config = ModelConfig(
        api_key="fixture-key", provider="primary/route", model="primary/model",
        fallbacks="backup/route|backup/model,primary/route|primary/model",
    )
    monkeypatch.setattr("hoa.model.provider_config", lambda: config)
    events = []

    async def observe(kind, data):
        events.append(kind)

    model = PolzaLlm(observe)
    request = httpx.Request("POST", "https://polza.ai/api/v1/chat/completions")
    error = APIStatusError("unavailable", response=httpx.Response(status, request=request), body=None)
    message = SimpleNamespace(content="Готово", tool_calls=[])
    success = SimpleNamespace(
        provider="backup/route",
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=SimpleNamespace(),
    )
    create = AsyncMock(side_effect=[error, success, success])
    monkeypatch.setattr(model._client.chat.completions, "create", create)
    try:
        if status == 503:
            assert await model.complete([]) is success
            assert await model.complete([]) is success
            expected = [("primary/route", "primary/model"), ("backup/route", "backup/model")] + [
                ("backup/route", "backup/model")
            ]
            assert "status" in events
        else:
            with pytest.raises(APIStatusError):
                await model.complete([])
            expected = [("primary/route", "primary/model")]
        assert len(create.await_args_list) == len(expected)
        for call, (provider, name) in zip(create.await_args_list, expected, strict=True):
            assert call.kwargs["model"] == name
            assert call.kwargs["extra_body"]["provider"] == {
                "only": [provider], "order": [provider], "allow_fallbacks": False,
            }
    finally:
        await model.close()
