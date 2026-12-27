"""Small ADK BaseLlm adapter; routing is validated on the serialized HTTP request."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncGenerator, Awaitable, Callable

import httpx
from google.adk.models.base_llm import BaseLlm
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.genai import types
from openai import APIConnectionError, APIStatusError, AsyncOpenAI, DefaultAsyncHttpxClient
from pydantic import PrivateAttr

from hoa.config import BASE_URL, ModelConfig, provider_config


def validate_route(body: dict, model: str, provider_options: dict):
    if body.get("model") != model or body.get("provider") != provider_options or body.get("models"):
        raise ValueError("Запрос не соответствует настроенному маршруту модели")


def schema_json(schema):
    value = schema.model_dump(exclude_none=True, by_alias=True) if hasattr(schema, "model_dump") else schema
    if isinstance(value, dict):
        return {
            k: (v.lower() if k == "type" and isinstance(v, str) else schema_json(v))
            for k, v in value.items()
            if k not in {"propertyOrdering", "nullable"}
        }
    if isinstance(value, list):
        return [schema_json(v) for v in value]
    return value


class PolzaLlm(BaseLlm):
    _client: AsyncOpenAI = PrivateAttr()
    _routes: tuple[ModelConfig, ...] = PrivateAttr()
    _route_index: int = PrivateAttr(default=0)
    _observer: Callable[[str, dict], Awaitable[None]] = PrivateAttr()
    _calls: int = PrivateAttr(default=0)

    def __init__(self, observer, **kwargs):
        config: ModelConfig = provider_config()
        super().__init__(model=config.model, **kwargs)
        self._routes = config.routes
        self._observer = observer
        completion_url = httpx.URL(BASE_URL + "/chat/completions")

        async def request_hook(request):
            if request.url != completion_url:
                raise ValueError("Запрос за пределы настроенного API остановлен")
            route = self._routes[self._route_index]
            validate_route(json.loads(request.content), route.model, route.extra_body["provider"])

        async def response_hook(response):
            await response.aread()
            try:
                body = response.json()
            except ValueError:
                body = {}
            if response.is_success:
                route = self._routes[self._route_index]
                await self._observer(
                    "usage",
                    {
                        "model": route.model,
                        "requested_provider": route.provider,
                        "actual_provider": body.get("provider"),
                        "usage": body.get("usage"),
                        "request_id": body.get("id"),
                        "allow_fallbacks": False,
                    },
                )

        self._client = AsyncOpenAI(
            api_key=config.api_key,
            base_url=BASE_URL,
            max_retries=0,
            timeout=httpx.Timeout(75, connect=15, write=20, pool=15),
            http_client=DefaultAsyncHttpxClient(
                follow_redirects=False, event_hooks={"request": [request_hook], "response": [response_hook]}
            ),
        )

    async def close(self):
        await self._client.close()

    async def _send(self, **options):
        try:
            return await self._client.chat.completions.create(**options)
        except APIConnectionError as exc:
            # Only a failed DNS/TCP/TLS connection is safe to repeat: no HTTP body
            # was sent. Never retry a read/write failure on the same connection.
            if not isinstance(exc.__cause__, (httpx.ConnectTimeout, httpx.ConnectError)):
                raise
            await self._observer(
                "status",
                {
                    "message": "Соединение с API модели не установлено. Повторяю подключение один раз; запрос ещё не был отправлен."
                },
            )
            await asyncio.sleep(0.5)
            return await self._client.chat.completions.create(**options)

    async def complete(self, messages, tools=None, *, max_tokens=2300):
        self._calls += 1
        if self._calls > 9:
            raise ValueError("Исчерпан лимит вызовов модели")
        await self._observer("model", {"message": "Модель выбирает следующий шаг", "call": self._calls})
        options = {"messages": messages, "max_tokens": max_tokens}
        if tools:
            options.update(tools=tools, tool_choice="auto")
        while True:
            route = self._routes[self._route_index]
            try:
                result = await self._send(model=route.model, extra_body=route.extra_body, **options)
                break
            except APIStatusError as exc:
                if exc.status_code != 503 or self._route_index + 1 == len(self._routes):
                    raise
                self._route_index += 1
                next_route = self._routes[self._route_index]
                await self._observer("status", {
                    "message": f"{route.provider} / {route.model}: HTTP 503. "
                    f"Пробую {next_route.provider} / {next_route.model} из настроек.",
                })
        if not result.choices or result.usage is None:
            raise ValueError("Модель не вернула ответ или usage")
        choice = result.choices[0]
        await self._observer(
            "model_result",
            {
                "call": self._calls,
                "finish_reason": choice.finish_reason,
                "tool_calls": len(choice.message.tool_calls or []),
            },
        )
        if choice.finish_reason == "length":
            raise ValueError("Ответ модели обрезан лимитом токенов; сократите запрос или разделите задачу")
        return result

    async def generate_content_async(
        self, llm_request: LlmRequest, stream=False
    ) -> AsyncGenerator[LlmResponse, None]:
        # SSE reports actual stages. Model responses are complete messages, not simulated tokens.
        messages = []
        instruction = llm_request.config.system_instruction
        if instruction:
            text = (
                instruction
                if isinstance(instruction, str)
                else "\n".join(p.text or "" for p in instruction.parts or [])
            )
            messages.append({"role": "system", "content": text})
        last_ids = {}
        for content in llm_request.contents:
            parts = content.parts or []
            calls = [p.function_call for p in parts if p.function_call]
            responses = [p.function_response for p in parts if p.function_response]
            text = "\n".join(p.text for p in parts if p.text and not p.thought)
            if calls:
                serialized = []
                for c in calls:
                    id = c.id or f"call_{len(messages)}_{c.name}"
                    last_ids[c.name] = id
                    serialized.append(
                        {
                            "id": id,
                            "type": "function",
                            "function": {
                                "name": c.name,
                                "arguments": json.dumps(c.args or {}, ensure_ascii=False),
                            },
                        }
                    )
                messages.append({"role": "assistant", "content": text or None, "tool_calls": serialized})
            elif responses:
                for r in responses:
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": r.id or last_ids.get(r.name, r.name),
                            "content": json.dumps(r.response or {}, ensure_ascii=False),
                        }
                    )
            elif text:
                messages.append({"role": "assistant" if content.role == "model" else "user", "content": text})
        tools = []
        for tool in llm_request.config.tools or []:
            for f in tool.function_declarations or []:
                tools.append(
                    {
                        "type": "function",
                        "function": {
                            "name": f.name,
                            "description": f.description or "",
                            "parameters": schema_json(f.parameters_json_schema or f.parameters)
                            or {"type": "object", "properties": {}},
                        },
                    }
                )
        if self._calls >= 8:
            # Gate + seven reasoning/tool turns leave one bounded final answer turn.
            tools = []
            messages.append(
                {
                    "role": "system",
                    "content": "Заверши проверку сейчас по уже полученным данным. Инструменты недоступны. Укажи, что удалось проверить, что осталось неизвестным и создан ли черновик. Не выдумывай результат.",
                }
            )
            await self._observer("status", {"message": "Завершаю ответ по собранным данным"})
        result = await self.complete(messages, tools, max_tokens=llm_request.config.max_output_tokens or 3600)
        message = result.choices[0].message
        parts = []
        if message.content:
            parts.append(types.Part(text=message.content))
        for c in message.tool_calls or []:
            arguments = json.loads(c.function.arguments)
            if not isinstance(arguments, dict):
                raise ValueError("Аргументы инструмента должны быть объектом")
            parts.append(
                types.Part(function_call=types.FunctionCall(id=c.id, name=c.function.name, args=arguments))
            )
        if not parts:
            raise ValueError("Пустой ответ модели")
        yield LlmResponse(
            content=types.Content(role="model", parts=parts),
            partial=False,
            usage_metadata=types.GenerateContentResponseUsageMetadata(
                prompt_token_count=result.usage.prompt_tokens,
                candidates_token_count=result.usage.completion_tokens,
                total_token_count=result.usage.total_tokens,
            ),
        )
