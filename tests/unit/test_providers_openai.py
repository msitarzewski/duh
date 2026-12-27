"""Tests for OpenAI provider adapter (mocked SDK)."""

from __future__ import annotations

from typing import Any, ClassVar
from unittest.mock import AsyncMock, MagicMock

import openai
import pytest

from duh.core.errors import (
    ModelNotFoundError,
    ProviderAuthError,
    ProviderOverloadedError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from duh.providers.base import (
    ModelInfo,
    ModelProvider,
    ModelResponse,
    PromptMessage,
    TokenUsage,
)
from duh.providers.openai import (
    PROVIDER_ID,
    OpenAIProvider,
    _build_messages,
    _map_error,
)

# ─── Helpers ──────────────────────────────────────────────────


def _make_usage(prompt_tokens: int = 100, completion_tokens: int = 50) -> MagicMock:
    usage = MagicMock()
    usage.prompt_tokens = prompt_tokens
    usage.completion_tokens = completion_tokens
    usage.prompt_tokens_details = None
    return usage


def _make_response(
    text: str = "Hello world",
    finish_reason: str = "stop",
    prompt_tokens: int = 100,
    completion_tokens: int = 50,
) -> MagicMock:
    choice = MagicMock()
    choice.message.content = text
    choice.finish_reason = finish_reason

    response = MagicMock()
    response.choices = [choice]
    response.usage = _make_usage(prompt_tokens, completion_tokens)
    return response


def _make_client(response: Any = None) -> MagicMock:
    """Create a mocked AsyncOpenAI client."""
    client = MagicMock(spec=openai.AsyncOpenAI)
    client.base_url = "https://api.openai.com/v1/"
    client.chat = MagicMock()
    client.chat.completions = MagicMock()
    client.chat.completions.create = AsyncMock(
        return_value=response or _make_response(),
    )
    client.with_options.return_value = client
    return client


class _AsyncChunkIter:
    """Async iterator over mock stream chunks."""

    def __init__(self, chunks: list[Any]) -> None:
        self._chunks = chunks
        self._idx = 0

    def __aiter__(self) -> _AsyncChunkIter:
        return self

    async def __anext__(self) -> Any:
        if self._idx >= len(self._chunks):
            raise StopAsyncIteration
        chunk = self._chunks[self._idx]
        self._idx += 1
        return chunk


def _make_stream_chunk(
    content: str | None = None,
    finish_reason: str | None = None,
    usage: MagicMock | None = None,
) -> MagicMock:
    """Create a mock ChatCompletionChunk."""
    chunk = MagicMock()
    if content is not None:
        choice = MagicMock()
        choice.delta.content = content
        choice.finish_reason = finish_reason
        chunk.choices = [choice]
    else:
        chunk.choices = []
    chunk.usage = usage
    return chunk


# ─── Protocol ─────────────────────────────────────────────────


class TestProtocol:
    def test_provider_id(self):
        provider = OpenAIProvider(client=_make_client())
        assert provider.provider_id == PROVIDER_ID

    def test_satisfies_protocol(self):
        provider = OpenAIProvider(client=_make_client())
        assert isinstance(provider, ModelProvider)


# ─── list_models ──────────────────────────────────────────────


class TestListModels:
    async def test_returns_known_models(self):
        provider = OpenAIProvider(client=_make_client())
        models = await provider.list_models()
        assert len(models) >= 3
        assert all(isinstance(m, ModelInfo) for m in models)

    async def test_all_models_are_openai(self):
        provider = OpenAIProvider(client=_make_client())
        models = await provider.list_models()
        assert all(m.provider_id == PROVIDER_ID for m in models)

    async def test_gpt52_model_present(self):
        provider = OpenAIProvider(client=_make_client())
        models = await provider.list_models()
        ids = {m.model_id for m in models}
        assert "gpt-5.2" in ids

    async def test_models_have_costs(self):
        provider = OpenAIProvider(client=_make_client())
        models = await provider.list_models()
        for m in models:
            assert m.input_cost_per_mtok > 0
            assert m.output_cost_per_mtok > 0


# ─── _build_messages ──────────────────────────────────────────


class TestBuildMessages:
    def test_user_message_only(self):
        msgs = [PromptMessage(role="user", content="Hello")]
        api_msgs = _build_messages(msgs)
        assert api_msgs == [{"role": "user", "content": "Hello"}]

    def test_system_included_in_messages(self):
        msgs = [
            PromptMessage(role="system", content="Be helpful"),
            PromptMessage(role="user", content="Hi"),
        ]
        api_msgs = _build_messages(msgs)
        assert len(api_msgs) == 2
        assert api_msgs[0] == {"role": "system", "content": "Be helpful"}
        assert api_msgs[1] == {"role": "user", "content": "Hi"}

    def test_multi_turn(self):
        msgs = [
            PromptMessage(role="system", content="System"),
            PromptMessage(role="user", content="Q1"),
            PromptMessage(role="assistant", content="A1"),
            PromptMessage(role="user", content="Q2"),
        ]
        api_msgs = _build_messages(msgs)
        assert len(api_msgs) == 4
        assert api_msgs[0]["role"] == "system"
        assert api_msgs[1]["role"] == "user"
        assert api_msgs[2]["role"] == "assistant"
        assert api_msgs[3]["role"] == "user"


# ─── send ─────────────────────────────────────────────────────


class TestSend:
    async def test_returns_model_response(self):
        client = _make_client()
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "gpt-5.2")
        assert isinstance(resp, ModelResponse)

    async def test_content_extracted(self):
        client = _make_client(_make_response(text="The answer is 42"))
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "gpt-5.2")
        assert resp.content == "The answer is 42"

    async def test_usage_extracted(self):
        client = _make_client(
            _make_response(prompt_tokens=200, completion_tokens=80),
        )
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "gpt-5.2")
        assert isinstance(resp.usage, TokenUsage)
        assert resp.usage.input_tokens == 200
        assert resp.usage.output_tokens == 80

    async def test_latency_tracked(self):
        client = _make_client()
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "gpt-5.2")
        assert resp.latency_ms >= 0

    async def test_model_info_resolved(self):
        client = _make_client()
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "gpt-5.2")
        assert resp.model_info.model_id == "gpt-5.2"
        assert resp.model_info.provider_id == PROVIDER_ID

    async def test_unknown_model_gets_generic_info(self):
        client = _make_client()
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "gpt-unknown-99")
        assert resp.model_info.model_id == "gpt-unknown-99"
        assert resp.model_info.input_cost_per_mtok == 0.0

    async def test_passes_params_to_sdk(self):
        client = _make_client()
        provider = OpenAIProvider(client=client)
        msgs = [
            PromptMessage(role="system", content="Be concise"),
            PromptMessage(role="user", content="test"),
        ]
        await provider.send(
            msgs,
            "gpt-4o",
            max_tokens=1000,
            temperature=0.3,
            stop_sequences=["STOP"],
        )
        call_kwargs = client.chat.completions.create.call_args.kwargs
        assert call_kwargs["model"] == "gpt-4o"
        assert call_kwargs["max_completion_tokens"] == 1000
        assert call_kwargs["temperature"] == 0.3
        assert call_kwargs["stop"] == ["STOP"]
        # System message stays in messages array for OpenAI
        assert call_kwargs["messages"][0]["role"] == "system"
        assert call_kwargs["messages"][0]["content"] == "Be concise"

    async def test_raw_response_preserved(self):
        mock_resp = _make_response()
        client = _make_client(mock_resp)
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "gpt-5.2")
        assert resp.raw_response is mock_resp


# ─── stream ───────────────────────────────────────────────────


class TestReasoningEffort:
    TOOL: ClassVar[dict[str, object]] = {
        "name": "lookup",
        "description": "Look up a fact",
        "parameters": {"type": "object", "properties": {}},
    }

    @pytest.mark.parametrize(
        ("model_id", "with_tools", "without_tools"),
        [
            ("gpt-6.1-terra", "none", "high"),
            ("gpt-6-luna", "none", "high"),
            ("gpt-5.5", None, "high"),
            ("gpt-5.4-mini", None, None),
        ],
    )
    async def test_effort_sent_with_and_without_tools(
        self, model_id, with_tools, without_tools
    ):
        """GPT-6 rejects function tools unless reasoning is turned off."""
        client = _make_client()
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        for tools, expected in (([self.TOOL], with_tools), (None, without_tools)):
            await provider.send(msgs, model_id, tools=tools)
            call = client.chat.completions.create.call_args.kwargs
            assert call.get("reasoning_effort") == expected


class TestStream:
    async def test_yields_content_chunks(self):
        chunks = [
            _make_stream_chunk(content="Hello"),
            _make_stream_chunk(content=" world"),
            _make_stream_chunk(usage=_make_usage(100, 50)),
        ]
        client = _make_client()
        client.chat.completions.create = AsyncMock(
            return_value=_AsyncChunkIter(chunks),
        )
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]

        result = []
        async for chunk in provider.stream(msgs, "gpt-5.2"):
            result.append(chunk)

        assert len(result) == 3
        assert result[0].text == "Hello"
        assert result[1].text == " world"
        assert result[2].is_final
        assert result[2].text == ""

    async def test_final_chunk_has_usage(self):
        chunks = [
            _make_stream_chunk(content="Hi"),
            _make_stream_chunk(usage=_make_usage(150, 75)),
        ]
        client = _make_client()
        client.chat.completions.create = AsyncMock(
            return_value=_AsyncChunkIter(chunks),
        )
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]

        result = []
        async for chunk in provider.stream(msgs, "gpt-5.2"):
            result.append(chunk)

        final = result[-1]
        assert final.is_final
        assert final.usage is not None
        assert final.usage.input_tokens == 150
        assert final.usage.output_tokens == 75

    async def test_error_during_stream(self):
        client = _make_client()
        client.chat.completions.create = AsyncMock(
            side_effect=openai.AuthenticationError(
                message="bad key",
                response=MagicMock(status_code=401, headers={}),
                body=None,
            ),
        )
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        with pytest.raises(ProviderAuthError):
            async for _ in provider.stream(msgs, "gpt-5.2"):
                pass

    async def test_passes_stream_options(self):
        chunks = [_make_stream_chunk(usage=_make_usage(10, 5))]
        client = _make_client()
        client.chat.completions.create = AsyncMock(
            return_value=_AsyncChunkIter(chunks),
        )
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]

        async for _ in provider.stream(msgs, "gpt-5.2"):
            pass

        call_kwargs = client.chat.completions.create.call_args.kwargs
        assert call_kwargs["stream"] is True
        assert call_kwargs["stream_options"] == {"include_usage": True}


# ─── Error Mapping ────────────────────────────────────────────


class TestErrorMapping:
    def _make_api_error(self, cls: type, status_code: int = 400) -> openai.APIError:
        response = MagicMock()
        response.status_code = status_code
        response.headers = {}
        return cls(
            message="test error",
            response=response,
            body=None,
        )

    def test_auth_error(self):
        err = self._make_api_error(openai.AuthenticationError, 401)
        mapped = _map_error(err)
        assert isinstance(mapped, ProviderAuthError)

    def test_rate_limit_error(self):
        err = self._make_api_error(openai.RateLimitError, 429)
        mapped = _map_error(err)
        assert isinstance(mapped, ProviderRateLimitError)

    def test_rate_limit_with_retry_after(self):
        err = self._make_api_error(openai.RateLimitError, 429)
        err.response.headers = {"retry-after": "30"}
        mapped = _map_error(err)
        assert isinstance(mapped, ProviderRateLimitError)
        assert mapped.retry_after == 30.0

    def test_timeout_error(self):
        err = openai.APITimeoutError(request=MagicMock())
        mapped = _map_error(err)
        assert isinstance(mapped, ProviderTimeoutError)

    def test_internal_server_error(self):
        err = self._make_api_error(openai.InternalServerError, 500)
        mapped = _map_error(err)
        assert isinstance(mapped, ProviderOverloadedError)

    def test_not_found_error(self):
        err = self._make_api_error(openai.NotFoundError, 404)
        mapped = _map_error(err)
        assert isinstance(mapped, ModelNotFoundError)

    def test_unknown_api_error_maps_to_overloaded(self):
        err = self._make_api_error(openai.UnprocessableEntityError, 422)
        mapped = _map_error(err)
        assert isinstance(mapped, ProviderOverloadedError)

    async def test_send_raises_mapped_error(self):
        client = _make_client()
        client.chat.completions.create.side_effect = openai.AuthenticationError(
            message="bad key",
            response=MagicMock(status_code=401, headers={}),
            body=None,
        )
        provider = OpenAIProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        with pytest.raises(ProviderAuthError):
            await provider.send(msgs, "gpt-5.2")


# ─── health_check ─────────────────────────────────────────────


class TestHealthCheck:
    async def test_healthy_when_api_responds(self):
        client = _make_client()
        provider = OpenAIProvider(client=client)
        assert await provider.health_check() is True
        call = client.chat.completions.create.call_args.kwargs
        assert call["model"] in {m.model_id for m in await provider.list_models()}
        # OpenAI answers 400 when reasoning uses up the whole allowance.
        assert call["max_completion_tokens"] >= 64

    async def test_other_hosts_are_asked_for_their_own_model(self):
        client = _make_client()
        provider = OpenAIProvider(client=client, provider_id="cloudflare")
        assert await provider.health_check() is True
        call = client.chat.completions.create.call_args.kwargs
        assert call["model"].startswith("@cf/")

    async def test_unhealthy_on_error(self):
        client = _make_client()
        client.chat.completions.create.side_effect = Exception(
            "connection failed",
        )
        provider = OpenAIProvider(client=client)
        assert await provider.health_check() is False


# ─── base_url ─────────────────────────────────────────────────


class TestBaseUrl:
    def test_base_url_sets_default_api_key(self):
        """When base_url is provided without api_key, a placeholder
        is used so the SDK doesn't require OPENAI_API_KEY env var."""
        # This tests the constructor path, not an API call.
        # If AsyncOpenAI raises for missing key, this test fails.
        provider = OpenAIProvider(base_url="http://localhost:11434/v1")
        assert provider.provider_id == PROVIDER_ID


# ─── Custom provider id (OpenAI-compatible hosts) ─────────────


class TestCustomProviderId:
    def test_default_provider_id_unchanged(self):
        """Omitting provider_id keeps the adapter reporting 'openai'."""
        provider = OpenAIProvider(client=_make_client())
        assert provider.provider_id == PROVIDER_ID

    def test_custom_provider_id_reported(self):
        """A custom provider_id is reported as-is."""
        provider = OpenAIProvider(client=_make_client(), provider_id="cloudflare")
        assert provider.provider_id == "cloudflare"

    async def test_serves_cloudflare_catalog(self):
        """Cloudflare provider lists DeepSeek V4.1 Flash with its real pricing."""
        provider = OpenAIProvider(client=_make_client(), provider_id="cloudflare")
        models = await provider.list_models()
        ids = {m.model_id for m in models}
        assert "@cf/deepseek-ai/deepseek-v4.1-flash-1017" in ids
        ds = next(
            m
            for m in models
            if m.model_id == "@cf/deepseek-ai/deepseek-v4.1-flash-1017"
        )
        assert ds.provider_id == "cloudflare"
        assert ds.input_cost_per_mtok == 0.30
        assert ds.output_cost_per_mtok == 1.20
        assert ds.context_window == 1_048_576

    async def test_cost_resolution_for_cloudflare(self):
        """send() resolves Workers AI cost from the cloudflare catalog, not $0."""
        client = _make_client()
        provider = OpenAIProvider(client=client, provider_id="cloudflare")
        resp = await provider.send(
            [PromptMessage(role="user", content="hi")],
            "@cf/deepseek-ai/deepseek-v4.1-flash-1017",
        )
        assert resp.model_info.provider_id == "cloudflare"
        assert resp.model_info.input_cost_per_mtok == 0.30
        assert resp.model_info.output_cost_per_mtok == 1.20

    def test_unknown_provider_falls_back_to_openai_catalog(self):
        """An unrecognized provider_id falls back to the openai catalog."""
        provider = OpenAIProvider(client=_make_client(), provider_id="mystery")
        assert provider.provider_id == "mystery"
        # No catalog for "mystery" -> falls back to openai's known models.
        assert provider._known_models is not None
        assert provider._resolve_model_info("gpt-5.2").pricing_known is False


# ─── Temperature self-heal (cross-provider safety net) ────────


class TestTemperatureSelfHeal:
    def _bad_request(self, msg: str) -> openai.BadRequestError:
        response = MagicMock()
        response.status_code = 400
        response.headers = {}
        return openai.BadRequestError(message=msg, response=response, body=None)

    async def test_retries_without_temperature_on_400(self):
        """A temperature-deprecated 400 is retried without temperature and
        the model is recorded so later calls skip it."""
        from duh.providers import temperature as temp_mod

        temp_mod._LEARNED_NO_TEMPERATURE.discard("brand-new-model")
        client = _make_client()
        client.chat.completions.create = AsyncMock(
            side_effect=[
                self._bad_request(
                    "Unsupported value: 'temperature' does not support 0.7"
                ),
                _make_response(),
            ]
        )
        provider = OpenAIProvider(client=client)
        try:
            resp = await provider.send(
                [PromptMessage(role="user", content="hi")],
                "brand-new-model",
                temperature=0.7,
            )
            assert resp.content
            assert client.chat.completions.create.call_count == 2
            first = client.chat.completions.create.call_args_list[0].kwargs
            second = client.chat.completions.create.call_args_list[1].kwargs
            assert "temperature" in first
            assert "temperature" not in second
            assert temp_mod.omit_temperature("brand-new-model", set())
        finally:
            temp_mod._LEARNED_NO_TEMPERATURE.discard("brand-new-model")

    async def test_non_temperature_400_not_retried(self):
        """A 400 unrelated to temperature is not retried."""
        client = _make_client()
        client.chat.completions.create = AsyncMock(
            side_effect=self._bad_request("messages: invalid role")
        )
        provider = OpenAIProvider(client=client)
        with pytest.raises(Exception):  # noqa: B017
            await provider.send(
                [PromptMessage(role="user", content="hi")], "gpt-4o", temperature=0.7
            )
        assert client.chat.completions.create.call_count == 1


async def test_extracts_url_citation_annotations():
    response = _make_response()
    response.choices[0].message.annotations = [
        MagicMock(
            type="url_citation",
            url_citation=MagicMock(
                url="https://example.com/source",
                title="Source",
            ),
        )
    ]
    provider = OpenAIProvider(client=_make_client(response))
    result = await provider.send(
        [PromptMessage(role="user", content="Q")], "gpt-5-search-api", web_search=True
    )
    assert result.citations is not None
    assert result.citations[0].url == "https://example.com/source"
    assert result.citations[0].title == "Source"


async def test_budgeted_calls_disable_sdk_retries():
    from duh.providers.base import budgeted_call

    client = _make_client()
    client.with_options.return_value = client
    provider = OpenAIProvider(client=client)
    token = budgeted_call.set(True)
    try:
        await provider.send([PromptMessage("user", "Q")], "gpt-5.2")
    finally:
        budgeted_call.reset(token)
    client.with_options.assert_called_once_with(max_retries=0)


@pytest.mark.parametrize(
    "provider_id,endpoint,model",
    [
        ("mystery", "https://api.openai.com/v1/", "gpt-5.2"),
        ("mystery", "https://proxy.example/v1/", "gpt-5.2"),
        ("openai", "https://proxy.example/v1/", "gpt-5.2"),
        ("openai", "http://api.openai.com/v1/", "gpt-5.2"),
        ("openai", "https://api.openai.com/v1/proxy/", "gpt-5.2"),
        ("openai", "https://api.openai.com.evil.example/v1/", "gpt-5.2"),
        ("openai", "https://api.openai.com/v1/?route=proxy", "gpt-5.2"),
        ("openai", "https://api.openai.com/v1/#alias", "gpt-5.2"),
        (
            "cloudflare",
            "https://proxy.example/client/v4/accounts/account/ai/v1",
            "@cf/deepseek-ai/deepseek-v4.1-flash-1017",
        ),
        (
            "cloudflare",
            "https://api.openai.com/v1/",
            "@cf/deepseek-ai/deepseek-v4.1-flash-1017",
        ),
        (
            "cloudflare",
            "https://api.cloudflare.com/client/v4/accounts/account/ai/v1/extra",
            "@cf/deepseek-ai/deepseek-v4.1-flash-1017",
        ),
    ],
)
async def test_bounded_manager_rejects_unqualified_catalog_endpoints_before_transport(
    provider_id, endpoint, model
):
    from duh.core.errors import ConfigError
    from duh.providers.manager import ProviderManager

    client = _make_client()
    client.base_url = endpoint
    provider = OpenAIProvider(client=client, provider_id=provider_id)
    manager = ProviderManager(cost_hard_limit=1)
    await manager.register(provider)
    assert manager.get_model_info(f"{provider_id}:{model}").pricing_known is False
    with pytest.raises(ConfigError, match="known pricing"):
        await manager.send(
            f"{provider_id}:{model}", [PromptMessage("user", "Q")], max_tokens=8
        )
    client.chat.completions.create.assert_not_awaited()
    client.with_options.assert_not_called()
    assert manager.usage_snapshot.exposure_cost_usd == 0


@pytest.mark.parametrize(
    "provider_id,endpoint,model",
    [
        ("openai", "https://api.openai.com/v1/", "gpt-5.2"),
        ("openai", "https://api.openai.com:443/v1", "gpt-5.2"),
        (
            "cloudflare",
            "https://api.cloudflare.com/client/v4/accounts/account/ai/v1/",
            "@cf/deepseek-ai/deepseek-v4.1-flash-1017",
        ),
    ],
)
async def test_bounded_manager_accepts_official_catalog_endpoints_offline(
    provider_id, endpoint, model
):
    from duh.providers.manager import ProviderManager

    client = _make_client(_make_response(completion_tokens=2))
    client.base_url = endpoint
    provider = OpenAIProvider(client=client, provider_id=provider_id)
    manager = ProviderManager(cost_hard_limit=1)
    await manager.register(provider)
    assert manager.get_model_info(f"{provider_id}:{model}").pricing_known
    result = await manager.send(
        f"{provider_id}:{model}", [PromptMessage("user", "Q")], max_tokens=8
    )
    assert result.model_info.pricing_known
    client.chat.completions.create.assert_awaited_once()
    assert manager.usage_snapshot.usage_final is True


async def test_sdk_effective_override_is_unqualified_even_without_explicit_base_url(
    monkeypatch,
):
    from duh.core.errors import ConfigError
    from duh.providers.manager import ProviderManager

    monkeypatch.setenv("OPENAI_BASE_URL", "https://proxy.example/v1/")
    provider = OpenAIProvider(api_key="synthetic-budget-test")
    provider._client.chat.completions.create = AsyncMock()
    try:
        manager = ProviderManager(cost_hard_limit=1)
        await manager.register(provider)
        assert not manager.get_model_info("openai:gpt-5.2").pricing_known
        with pytest.raises(ConfigError, match="known pricing"):
            await manager.send("openai:gpt-5.2", [PromptMessage("user", "Q")])
        provider._client.chat.completions.create.assert_not_awaited()
    finally:
        await provider._client.close()


async def test_endpoint_change_after_registration_cannot_bypass_bounded_pricing():
    from duh.core.errors import ConfigError
    from duh.providers.manager import ProviderManager

    client = _make_client()
    provider = OpenAIProvider(client=client)
    manager = ProviderManager(cost_hard_limit=1)
    await manager.register(provider)
    assert manager.get_model_info("openai:gpt-5.2").pricing_known
    client.base_url = "https://proxy.example/v1/"
    with pytest.raises(ConfigError, match="catalog pricing"):
        await manager.send("openai:gpt-5.2", [PromptMessage("user", "Q")])
    client.chat.completions.create.assert_not_awaited()


async def test_unbudgeted_compatibility_catalog_and_transport_remain_available():
    client = _make_client()
    client.base_url = "https://proxy.example/v1/"
    provider = OpenAIProvider(client=client, provider_id="mystery")
    response = await provider.send([PromptMessage("user", "Q")], "gpt-5.2")
    assert response.content == "Hello world"
    assert response.model_info.pricing_known is False
    client.chat.completions.create.assert_awaited_once()


class TestLocalOnlyOllama:
    def provider(self) -> OpenAIProvider:
        return OpenAIProvider(
            base_url="http://127.0.0.1:11434/v1",
            provider_id="ollama",
            local_models=("local-a", "local-b"),
        )

    def test_rejects_external_or_ambiguous_endpoint(self) -> None:
        from duh.core.errors import ConfigError

        for url in (
            "https://api.openai.com/v1",
            "http://localhost:11434/v1",
            "http://127.0.0.1:11434/v1?x=1",
        ):
            with pytest.raises(ConfigError):
                OpenAIProvider(base_url=url, local_models=("local-a",))
        with pytest.raises(ConfigError):
            OpenAIProvider(
                base_url="http://127.0.0.1:11434/v1", local_models=("gpt-cloud",)
            )

    def test_local_identity_zero_price_and_no_cloud_fallback(self) -> None:
        from duh.core.errors import ConfigError

        provider = self.provider()
        info = provider._resolve_model_info("local-a")
        assert info.is_local and info.pricing_known
        assert info.input_cost_per_mtok == info.output_cost_per_mtok == 0
        assert info.context_window == 65536
        with pytest.raises(ConfigError):
            provider._resolve_model_info("gpt-5")

    async def test_context_overflow_rejected_before_http(self, tmp_path: Any) -> None:
        import json

        from duh.core.errors import ConfigError

        directory = tmp_path / "responses"
        provider = OpenAIProvider(
            base_url="http://127.0.0.1:11434/v1",
            provider_id="ollama",
            local_models=("local-a",),
            local_response_directory=str(directory),
        )
        with pytest.raises(ConfigError, match="context limit"):
            await provider.send(
                [PromptMessage(role="user", content="private-input" * 7000)], "local-a"
            )
        records = list(directory.glob("*.rejected.json"))
        assert len(records) == 1
        record = json.loads(records[0].read_text())
        assert record["error_code"] == "local_context_limit"
        assert record["request_sent"] is False
        assert record["input_bytes"] > record["context_tokens"]
        assert "private-input" not in records[0].read_text()

    async def test_native_web_search_rejected(self) -> None:
        from duh.core.errors import ConfigError

        with pytest.raises(ConfigError, match="hosted native search"):
            await self.provider().send(
                [PromptMessage(role="user", content="question")],
                "local-a",
                web_search=True,
            )

    async def test_local_http_never_sends_authorization_and_bounds_context(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import httpx

        real_client = httpx.AsyncClient
        requests: list[httpx.Request] = []

        def respond(request: httpx.Request) -> httpx.Response:
            import json

            requests.append(request)
            body = json.loads(request.content)
            assert body["keep_alive"] == 0
            assert body["format"] == "json"
            assert body["options"]["stop"] == ["END"]
            assert body["options"]["num_ctx"] == 65536
            assert body["options"]["num_predict"] == 16384
            return httpx.Response(
                200,
                json={
                    "done": True,
                    "done_reason": "stop",
                    "message": {"content": "Local answer"},
                    "prompt_eval_count": 100,
                    "eval_count": 20,
                },
            )

        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda **kwargs: real_client(
                transport=httpx.MockTransport(respond), **kwargs
            ),
        )
        response = await self.provider().send(
            [PromptMessage(role="user", content="Question")],
            "local-a",
            max_tokens=20000,
            response_format="json",
            stop_sequences=["END"],
        )
        assert response.content == "Local answer" and response.model_info.is_local
        assert response.usage.total_tokens == 120
        assert all(
            r.url.host == "127.0.0.1" and "authorization" not in r.headers
            for r in requests
        )

    async def test_reasoning_uses_allowance_without_becoming_visible_answer(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import json

        import httpx

        real_client = httpx.AsyncClient

        def respond(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            assert body["options"]["num_predict"] == 16384
            return httpx.Response(
                200,
                json={
                    "done": True,
                    "done_reason": "stop",
                    "message": {
                        "thinking": "Private reasoning " * 2000,
                        "content": "A complete independent review.",
                    },
                    "prompt_eval_count": 5805,
                    "eval_count": 10000,
                },
            )

        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda **kwargs: real_client(
                transport=httpx.MockTransport(respond), **kwargs
            ),
        )
        response = await self.provider().send(
            [PromptMessage(role="user", content="Review this proposal")],
            "local-a",
            max_tokens=20000,
        )
        assert response.content == "A complete independent review."
        assert response.usage.output_tokens == 10000
        assert response.usage.total_tokens == 15805
        assert response.finish_reason == "stop"

    async def test_setup_local_policy_rejects_cloud_configuration(self) -> None:
        from duh.cli.app import _setup_providers
        from duh.config.schema import DuhConfig

        config = DuhConfig(local_only=True)
        config.cost.token_hard_limit = 120000
        with pytest.raises(ValueError, match="cloud providers"):
            await _setup_providers(config)


class TestLocalResponseJournal:
    async def test_unfinished_response_is_saved_with_private_permissions(
        self, tmp_path: Any, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import json
        import stat

        import httpx

        from duh.core.errors import ConfigError

        directory = tmp_path / "responses"
        provider = OpenAIProvider(
            base_url="http://127.0.0.1:11434/v1",
            provider_id="ollama",
            local_models=("local-a",),
            local_response_directory=str(directory),
        )
        real_client = httpx.AsyncClient

        def respond(request: httpx.Request) -> httpx.Response:
            body = json.loads(request.content)
            assert body["options"]["num_predict"] == 16384
            assert "authorization" not in request.headers
            return httpx.Response(
                200,
                json={
                    "model": "local-a",
                    "done": True,
                    "done_reason": "length",
                    "message": {
                        "content": "Partial review",
                        "thinking": "Partial thought",
                    },
                    "prompt_eval_count": 200,
                    "eval_count": 16384,
                },
            )

        monkeypatch.setattr(
            httpx,
            "AsyncClient",
            lambda **kwargs: real_client(
                transport=httpx.MockTransport(respond), **kwargs
            ),
        )
        with pytest.raises(ConfigError, match="16384-token response limit"):
            await provider.send(
                [PromptMessage(role="user", content="Review the sources")],
                "local-a",
                max_tokens=20000,
            )
        records = list(directory.glob("*.response.json"))
        assert len(records) == 1 and len(list(directory.glob("*.request.json"))) == 1
        saved = json.loads(records[0].read_text())
        assert saved["response"]["done_reason"] == "length"
        assert saved["response"]["message"]["content"] == "Partial review"
        assert saved["response"]["eval_count"] == 16384
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700
        assert stat.S_IMODE(records[0].stat().st_mode) == 0o600

    def test_cloud_provider_cannot_enable_local_journal(self, tmp_path: Any) -> None:
        from duh.core.errors import ConfigError

        with pytest.raises(ConfigError, match="private absolute directory"):
            OpenAIProvider(local_response_directory=str(tmp_path / "responses"))


def test_native_tool_messages_follow_ollama_wire_and_keep_budget_arguments() -> None:
    from duh.providers.base import PromptMessage, ToolCallData
    from duh.providers.manager import ProviderManager
    from duh.providers.openai import _build_messages, _ollama_messages

    messages = [
        PromptMessage(role="user", content="Synthetic research"),
        PromptMessage(
            role="assistant",
            content="",
            tool_calls=(
                ToolCallData(
                    id="call-1",
                    name="web_read",
                    arguments='{"url":"https://example.org/evidence"}',
                ),
            ),
        ),
        PromptMessage(
            role="tool", content="Synthetic source passage", tool_call_id="call-1"
        ),
    ]
    standard = _build_messages(messages)
    assert standard[1]["tool_calls"][0]["id"] == "call-1"
    assert standard[2]["tool_call_id"] == "call-1"
    native = _ollama_messages(standard)
    assert native[1]["tool_calls"][0]["function"]["arguments"] == {
        "url": "https://example.org/evidence"
    }
    assert native[2] == {
        "role": "tool",
        "tool_name": "web_read",
        "content": "Synthetic source passage",
    }
    assert standard[2]["tool_call_id"] == "call-1"  # conversion must not mutate history
    assert ProviderManager.estimate_input_tokens(
        messages
    ) > ProviderManager.estimate_input_tokens(
        [PromptMessage(m.role, m.content) for m in messages]
    )
