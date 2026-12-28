"""Tests for the Google (Gemini) provider adapter."""

from __future__ import annotations

import json
from typing import Any, ClassVar
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from google import genai

from duh.core.errors import (
    ModelNotFoundError,
    ProviderAuthError,
    ProviderOverloadedError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from duh.providers.base import ModelCapability, PromptMessage
from duh.providers.google import (
    PROVIDER_ID,
    GoogleProvider,
    _build_contents,
    _map_error,
)
from duh.tools.augmented_send import tool_augmented_send
from duh.tools.registry import ToolRegistry
from duh.tools.web_search import MCPWebReadTool, MCPWebSearchTool, WebSearchTool

# ── Helpers ─────────────────────────────────────────────────────


def _make_genai_error(cls_name: str, message: str) -> Exception:
    """Create a google.genai error with the right constructor signature."""
    from google.genai import errors as genai_errors

    cls = getattr(genai_errors, cls_name)
    try:
        return cls(message)
    except TypeError:
        # Newer SDK requires (message, response_json)
        return cls(message, {})


def _make_response(
    text: str = "Hello",
    prompt_tokens: int = 10,
    candidate_tokens: int = 20,
) -> MagicMock:
    resp = MagicMock()
    resp.text = text
    # Build candidates with text parts so the provider can extract
    # content from parts (needed for grounding-safe parsing).
    text_part = MagicMock()
    text_part.text = text
    text_part.function_call = None
    cand_content = MagicMock()
    cand_content.parts = [text_part]
    candidate = MagicMock()
    candidate.content = cand_content
    resp.candidates = [candidate]
    resp.usage_metadata = MagicMock()
    resp.usage_metadata.prompt_token_count = prompt_tokens
    resp.usage_metadata.candidates_token_count = candidate_tokens
    resp.usage_metadata.thoughts_token_count = 0
    return resp


def _make_client(response: Any = None) -> MagicMock:
    client = MagicMock()
    client.vertexai = False
    client._api_client._http_options.base_url = (
        "https://generativelanguage.googleapis.com/"
    )
    if response is None:
        response = _make_response()
    client.aio.models.generate_content = AsyncMock(return_value=response)
    return client


# ── Provider ID ─────────────────────────────────────────────────


def test_provider_id():
    prov = GoogleProvider(client=_make_client())
    assert prov.provider_id == PROVIDER_ID
    assert prov.provider_id == "google"


# ── list_models ─────────────────────────────────────────────────


async def test_list_models():
    prov = GoogleProvider(client=_make_client())
    models = await prov.list_models()
    assert len(models) == 6
    ids = {m.model_id for m in models}
    assert "gemini-3.5-flash" in ids
    assert "gemini-3.1-pro-preview" in ids
    assert "gemini-3-flash-preview" in ids
    assert "gemini-helium" in ids
    assert "gemini-3.8-flash" in ids
    assert "gemini-3.5-flash-lite" in ids
    # Bigger prompts cost more on Gemini 3.1 Pro.
    pro = next(m for m in models if m.model_id == "gemini-3.1-pro-preview")
    assert pro.long_context_threshold == 200_000
    assert pro.input_cost_per_mtok * pro.long_input_multiplier == 4.0
    assert pro.output_cost_per_mtok * pro.long_output_multiplier == 18.0
    for m in models:
        assert m.provider_id == "google"
        assert m.capabilities & ModelCapability.TEXT
        assert m.capabilities & ModelCapability.STREAMING
        assert m.context_window > 0
        assert m.input_cost_per_mtok >= 0


# ── _build_contents ─────────────────────────────────────────────


def test_build_contents_with_system():
    msgs = [
        PromptMessage(role="system", content="Be helpful."),
        PromptMessage(role="user", content="Hi"),
    ]
    system, contents = _build_contents(msgs)
    assert system == "Be helpful."
    assert len(contents) == 1
    assert contents[0]["role"] == "user"


def test_build_contents_no_system():
    msgs = [PromptMessage(role="user", content="Hi")]
    system, contents = _build_contents(msgs)
    assert system is None
    assert len(contents) == 1


def test_build_contents_assistant_maps_to_model():
    msgs = [
        PromptMessage(role="user", content="Hi"),
        PromptMessage(role="assistant", content="Hello"),
    ]
    _, contents = _build_contents(msgs)
    assert contents[1]["role"] == "model"


# ── send ────────────────────────────────────────────────────────


async def test_send_basic():
    client = _make_client(_make_response("Test answer", 100, 50))
    prov = GoogleProvider(client=client)
    resp = await prov.send(
        [PromptMessage(role="user", content="Hi")],
        "gemini-3.5-flash-lite",
    )
    assert resp.content == "Test answer"
    assert resp.usage.input_tokens == 100
    assert resp.usage.output_tokens == 50
    assert resp.model_info.provider_id == "google"
    assert resp.latency_ms > 0


async def test_send_with_system_prompt():
    client = _make_client()
    prov = GoogleProvider(client=client)
    await prov.send(
        [
            PromptMessage(role="system", content="Be terse."),
            PromptMessage(role="user", content="Hi"),
        ],
        "gemini-3.1-pro-preview",
    )
    call_kwargs = client.aio.models.generate_content.call_args
    config = call_kwargs.kwargs["config"]
    assert config.system_instruction == "Be terse."


async def test_send_with_stop_sequences():
    client = _make_client()
    prov = GoogleProvider(client=client)
    await prov.send(
        [PromptMessage(role="user", content="Hi")],
        "gemini-3.5-flash-lite",
        stop_sequences=["STOP"],
    )
    call_kwargs = client.aio.models.generate_content.call_args
    config = call_kwargs.kwargs["config"]
    assert config.stop_sequences == ["STOP"]


async def test_send_no_usage_metadata():
    resp = _make_response()
    resp.usage_metadata = None
    client = _make_client(resp)
    prov = GoogleProvider(client=client)
    result = await prov.send(
        [PromptMessage(role="user", content="Hi")],
        "gemini-3.5-flash-lite",
    )
    assert result.usage.input_tokens == 0
    assert result.usage.output_tokens == 0


async def test_send_empty_text():
    resp = _make_response()
    resp.text = None
    resp.candidates[0].content.parts[0].text = None
    client = _make_client(resp)
    prov = GoogleProvider(client=client)
    result = await prov.send(
        [PromptMessage(role="user", content="Hi")],
        "gemini-3.5-flash-lite",
    )
    assert result.content == ""


# ── stream ──────────────────────────────────────────────────────


async def test_stream_basic():
    chunk1 = MagicMock()
    chunk1.text = "Hello "
    chunk1.usage_metadata = None
    chunk2 = MagicMock()
    chunk2.text = "world"
    chunk2.usage_metadata = MagicMock()
    chunk2.usage_metadata.prompt_token_count = 10
    chunk2.usage_metadata.candidates_token_count = 5
    chunk2.usage_metadata.thoughts_token_count = 0

    async def mock_stream(*args: Any, **kwargs: Any) -> Any:
        for c in [chunk1, chunk2]:
            yield c

    client = MagicMock()
    client.aio.models.generate_content_stream = AsyncMock(return_value=mock_stream())
    prov = GoogleProvider(client=client)

    chunks = []
    async for c in prov.stream(
        [PromptMessage(role="user", content="Hi")],
        "gemini-3.5-flash-lite",
    ):
        chunks.append(c)

    assert len(chunks) == 3  # "Hello ", "world", final
    assert chunks[0].text == "Hello "
    assert chunks[1].text == "world"
    assert chunks[2].is_final
    assert chunks[2].usage is not None
    assert chunks[2].usage.input_tokens == 10


# ── error mapping ───────────────────────────────────────────────


def test_map_error_auth():
    e = _make_genai_error("ClientError", "API key not valid")
    mapped = _map_error(e)
    assert isinstance(mapped, ProviderAuthError)


def test_map_error_not_found():
    e = _make_genai_error("ClientError", "404 model not found")
    mapped = _map_error(e)
    assert isinstance(mapped, ModelNotFoundError)


def test_map_error_rate_limit():
    e = _make_genai_error("ClientError", "429 rate limit exceeded")
    mapped = _map_error(e)
    assert isinstance(mapped, ProviderRateLimitError)


def test_map_error_server():
    e = _make_genai_error("ServerError", "503 overloaded")
    mapped = _map_error(e)
    assert isinstance(mapped, ProviderOverloadedError)


def test_map_error_timeout():
    e = _make_genai_error("ClientError", "request timed out")
    mapped = _map_error(e)
    assert isinstance(mapped, ProviderTimeoutError)


# ── send error propagation ──────────────────────────────────────


async def test_send_client_error_raises():
    e = _make_genai_error("ClientError", "API key not valid")
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(side_effect=e)
    prov = GoogleProvider(client=client)
    with pytest.raises(ProviderAuthError):
        await prov.send(
            [PromptMessage(role="user", content="Hi")],
            "gemini-3.5-flash-lite",
        )


async def test_send_server_error_raises():
    e = _make_genai_error("ServerError", "503")
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(side_effect=e)
    prov = GoogleProvider(client=client)
    with pytest.raises(ProviderOverloadedError):
        await prov.send(
            [PromptMessage(role="user", content="Hi")],
            "gemini-3.5-flash-lite",
        )


# ── health_check ────────────────────────────────────────────────


async def test_health_check_success():
    client = _make_client()
    prov = GoogleProvider(client=client)
    assert await prov.health_check() is True
    used = client.aio.models.generate_content.call_args.kwargs["model"]
    assert used in {m.model_id for m in await prov.list_models()}


async def test_health_check_failure():
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(side_effect=Exception("fail"))
    prov = GoogleProvider(client=client)
    assert await prov.health_check() is False


# ── _resolve_model_info ─────────────────────────────────────────


def test_resolve_known_model():
    prov = GoogleProvider(client=_make_client())
    info = prov._resolve_model_info("gemini-3.1-pro-preview")
    assert info.display_name == "Gemini 3.1 Pro (Preview)"
    assert info.input_cost_per_mtok == 2.00


def test_resolve_unknown_model():
    prov = GoogleProvider(client=_make_client())
    info = prov._resolve_model_info("gemini-unknown-99")
    assert info.display_name == "Gemini (gemini-unknown-99)"
    assert info.input_cost_per_mtok == 0.0


async def test_budgeted_calls_disable_retries_and_include_thinking_tokens():
    from duh.providers.base import budgeted_call

    response = _make_response(candidate_tokens=20)
    response.usage_metadata.thoughts_token_count = 30
    client = _make_client(response)
    provider = GoogleProvider(client=client)
    token = budgeted_call.set(True)
    try:
        result = await provider.send(
            [PromptMessage("user", "Q")], "gemini-3.5-flash-lite"
        )
    finally:
        budgeted_call.reset(token)
    assert result.usage.output_tokens == 50
    config = client.aio.models.generate_content.call_args.kwargs["config"]
    assert config.http_options.retry_options.attempts == 1


@pytest.mark.parametrize(
    "endpoint,vertexai",
    [
        ("https://proxy.example/", False),
        ("http://generativelanguage.googleapis.com/", False),
        ("https://generativelanguage.googleapis.com/v1beta/", False),
        ("https://generativelanguage.googleapis.com.evil.example/", False),
        ("https://generativelanguage.googleapis.com/?proxy=1", False),
        ("https://generativelanguage.googleapis.com/", True),
        ("https://generativelanguage.googleapis.com/", None),
        (None, False),
    ],
)
async def test_bounded_manager_rejects_custom_vertex_and_unverifiable_google_routing(
    endpoint, vertexai
):
    from duh.core.errors import ConfigError
    from duh.providers.manager import ProviderManager

    client = _make_client()
    client.vertexai = vertexai
    client._api_client._http_options.base_url = endpoint
    provider = GoogleProvider(client=client)
    model = (await provider.list_models())[0]
    assert model.pricing_known is False
    manager = ProviderManager(cost_hard_limit=1)
    await manager.register(provider)
    with pytest.raises(ConfigError, match="known pricing"):
        await manager.send(model.model_ref, [PromptMessage("user", "Q")], max_tokens=8)
    client.aio.models.generate_content.assert_not_awaited()


async def test_official_google_routing_remains_qualified_offline():
    from duh.providers.manager import ProviderManager

    client = _make_client(_make_response(candidate_tokens=2))
    provider = GoogleProvider(client=client)
    model = (await provider.list_models())[0]
    manager = ProviderManager(cost_hard_limit=1)
    await manager.register(provider)
    assert model.pricing_known
    result = await manager.send(
        model.model_ref, [PromptMessage("user", "Q")], max_tokens=8
    )
    assert result.model_info.pricing_known
    client.aio.models.generate_content.assert_awaited_once()


async def test_google_sdk_proxy_metadata_is_rejected_before_transport():
    from google import genai

    from duh.core.errors import ConfigError
    from duh.providers.manager import ProviderManager

    client = genai.Client(
        api_key="synthetic-budget-test",
        vertexai=False,
        http_options={"base_url": "https://proxy.example/"},
    )
    client.aio.models.generate_content = AsyncMock()
    try:
        provider = GoogleProvider(client=client)
        model = (await provider.list_models())[0]
        manager = ProviderManager(cost_hard_limit=1)
        await manager.register(provider)
        with pytest.raises(ConfigError, match="known pricing"):
            await manager.send(model.model_ref, [PromptMessage("user", "Q")])
        client.aio.models.generate_content.assert_not_awaited()
    finally:
        await client.aio.aclose()
        client.close()


async def test_google_endpoint_change_after_registration_is_rechecked():
    from duh.core.errors import ConfigError
    from duh.providers.manager import ProviderManager

    client = _make_client()
    provider = GoogleProvider(client=client)
    model = (await provider.list_models())[0]
    manager = ProviderManager(cost_hard_limit=1)
    await manager.register(provider)
    client._api_client._http_options.base_url = "https://proxy.example/"
    with pytest.raises(ConfigError, match="catalog pricing"):
        await manager.send(model.model_ref, [PromptMessage("user", "Q")])
    client.aio.models.generate_content.assert_not_awaited()


async def test_unbudgeted_google_proxy_remains_available():
    client = _make_client()
    client.vertexai = True
    client._api_client._http_options.base_url = "https://proxy.example/"
    provider = GoogleProvider(client=client)
    model = (await provider.list_models())[0]
    result = await provider.send([PromptMessage("user", "Q")], model.model_id)
    assert result.model_info.pricing_known is False
    client.aio.models.generate_content.assert_awaited_once()


# ── Tool schemas ────────────────────────────────────────────────


class TestToolSchemas:
    @pytest.mark.parametrize("tool", [MCPWebReadTool, MCPWebSearchTool, WebSearchTool])
    async def test_request_carries_tool_schema_unchanged(self, tool: type) -> None:
        """Google answers 400 if JSON Schema keys land in `parameters`.

        This inspects the request the real SDK builds, which mocks would hide.
        """
        sent: list[dict[str, Any]] = []

        async def answer(request: httpx.Request) -> httpx.Response:
            sent.append(json.loads(request.content))
            part = {"content": {"role": "model", "parts": [{"text": "ok"}]}}
            return httpx.Response(200, json={"candidates": [part]})

        client = genai.Client(
            api_key="unused",
            http_options=genai.types.HttpOptions(
                async_client_args={"transport": httpx.MockTransport(answer)}
            ),
        )
        provider = GoogleProvider(client=client)
        schema = tool.parameters_schema.fget(object.__new__(tool))
        await provider.send(
            [PromptMessage(role="user", content="hi")],
            "gemini-3.5-flash-lite",
            tools=[{"name": "t", "description": "d", "parameters": schema}],
        )

        declared = sent[0]["tools"][0]["functionDeclarations"][0]
        assert declared == {
            "name": "t",
            "description": "d",
            "parameters_json_schema": schema,
        }


class TestToolHistory:
    async def test_calls_and_results_go_back_as_gemini_sent_them(self) -> None:
        """Gemini 3 answers 400 if a call comes back without its signature."""
        sent: list[dict[str, Any]] = []
        call = {"name": "web_search", "args": {"query": "q"}}
        turns = [
            [
                {"functionCall": call, "thoughtSignature": "c2lnbmF0dXJl"},
                {"functionCall": {**call, "id": "call-2"}},
            ],
            [{"text": "Sourced answer"}],
        ]

        async def answer(request: httpx.Request) -> httpx.Response:
            sent.append(json.loads(request.content))
            content = {"role": "model", "parts": turns[len(sent) - 1]}
            return httpx.Response(200, json={"candidates": [{"content": content}]})

        client = genai.Client(
            api_key="unused",
            http_options=genai.types.HttpOptions(
                async_client_args={"transport": httpx.MockTransport(answer)}
            ),
        )

        class Search:
            name = "web_search"
            description = "d"
            parameters_schema: ClassVar[dict[str, Any]] = {"type": "object"}

            async def execute(self, **kwargs: Any) -> str:
                return "found it"

        registry = ToolRegistry()
        registry.register(Search())
        result = await tool_augmented_send(
            GoogleProvider(client=client),
            "gemini-3.1-pro-preview",
            [PromptMessage(role="user", content="hi")],
            registry,
        )

        assert result.content == "Sourced answer"
        reply = {"name": "web_search", "response": {"result": "found it"}}
        assert sent[1]["contents"] == [
            {"role": "user", "parts": [{"text": "hi"}]},
            {"role": "model", "parts": turns[0]},
            {
                "role": "user",
                "parts": [
                    {"functionResponse": reply},
                    {"functionResponse": {**reply, "id": "call-2"}},
                ],
            },
        ]
