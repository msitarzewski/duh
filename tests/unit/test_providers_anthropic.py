"""Tests for Anthropic provider adapter (mocked SDK)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import anthropic
import pytest

from duh.core.errors import (
    ModelNotFoundError,
    ProviderAuthError,
    ProviderOverloadedError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from duh.providers.anthropic import (
    PROVIDER_ID,
    AnthropicProvider,
    _build_messages,
    _map_error,
)
from duh.providers.base import (
    ModelInfo,
    ModelProvider,
    ModelResponse,
    PromptMessage,
    TokenUsage,
)

# ─── Helpers ──────────────────────────────────────────────────


def _make_usage(input_tokens: int = 100, output_tokens: int = 50) -> MagicMock:
    usage = MagicMock()
    usage.input_tokens = input_tokens
    usage.output_tokens = output_tokens
    usage.cache_read_input_tokens = 0
    usage.cache_creation_input_tokens = 0
    return usage


def _make_response(
    text: str = "Hello world",
    stop_reason: str = "end_turn",
    input_tokens: int = 100,
    output_tokens: int = 50,
) -> MagicMock:
    content_block = MagicMock()
    content_block.text = text

    response = MagicMock()
    response.content = [content_block]
    response.usage = _make_usage(input_tokens, output_tokens)
    response.stop_reason = stop_reason
    return response


def _make_client(response: Any = None) -> MagicMock:
    """Create a mocked AsyncAnthropic client.

    Mocks both ``messages.create`` (for direct calls) and
    ``messages.stream`` (used by ``_collect_stream`` in ``send()``).
    """
    resp = response or _make_response()
    client = MagicMock(spec=anthropic.AsyncAnthropic)
    client.base_url = "https://api.anthropic.com/"
    client.with_options.return_value = client
    client.messages = MagicMock()
    client.messages.create = AsyncMock(return_value=resp)

    # _collect_stream uses: async with client.messages.stream(**kw) as s:
    #     return await s.get_final_message()
    stream_cm = MagicMock()
    stream_cm.get_final_message = AsyncMock(return_value=resp)
    stream_cm.__aenter__ = AsyncMock(return_value=stream_cm)
    stream_cm.__aexit__ = AsyncMock(return_value=False)
    client.messages.stream = MagicMock(return_value=stream_cm)
    return client


# ─── Protocol ─────────────────────────────────────────────────


class TestProtocol:
    def test_provider_id(self):
        provider = AnthropicProvider(client=_make_client())
        assert provider.provider_id == PROVIDER_ID

    def test_satisfies_protocol(self):
        provider = AnthropicProvider(client=_make_client())
        assert isinstance(provider, ModelProvider)


# ─── list_models ──────────────────────────────────────────────


class TestListModels:
    async def test_returns_known_models(self):
        provider = AnthropicProvider(client=_make_client())
        models = await provider.list_models()
        assert len(models) >= 3
        assert all(isinstance(m, ModelInfo) for m in models)

    async def test_all_models_are_anthropic(self):
        provider = AnthropicProvider(client=_make_client())
        models = await provider.list_models()
        assert all(m.provider_id == PROVIDER_ID for m in models)

    async def test_opus_model_present(self):
        provider = AnthropicProvider(client=_make_client())
        models = await provider.list_models()
        ids = {m.model_id for m in models}
        assert "claude-opus-4-6" in ids

    async def test_models_have_costs(self):
        provider = AnthropicProvider(client=_make_client())
        models = await provider.list_models()
        for m in models:
            assert m.input_cost_per_mtok > 0
            assert m.output_cost_per_mtok > 0


# ─── _build_messages ──────────────────────────────────────────


class TestBuildMessages:
    def test_user_message_only(self):
        msgs = [PromptMessage(role="user", content="Hello")]
        system, api_msgs = _build_messages(msgs)
        assert system is anthropic.NOT_GIVEN
        assert api_msgs == [{"role": "user", "content": "Hello"}]

    def test_system_extracted(self):
        msgs = [
            PromptMessage(role="system", content="Be helpful"),
            PromptMessage(role="user", content="Hi"),
        ]
        system, api_msgs = _build_messages(msgs)
        assert system == "Be helpful"
        assert len(api_msgs) == 1
        assert api_msgs[0]["role"] == "user"

    def test_multi_turn(self):
        msgs = [
            PromptMessage(role="system", content="System"),
            PromptMessage(role="user", content="Q1"),
            PromptMessage(role="assistant", content="A1"),
            PromptMessage(role="user", content="Q2"),
        ]
        system, api_msgs = _build_messages(msgs)
        assert system == "System"
        assert len(api_msgs) == 3
        assert api_msgs[0]["role"] == "user"
        assert api_msgs[1]["role"] == "assistant"
        assert api_msgs[2]["role"] == "user"


# ─── send ─────────────────────────────────────────────────────


class TestSend:
    async def test_returns_model_response(self):
        client = _make_client()
        provider = AnthropicProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "claude-opus-4-6")
        assert isinstance(resp, ModelResponse)

    async def test_content_extracted(self):
        client = _make_client(_make_response(text="The answer is 42"))
        provider = AnthropicProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "claude-opus-4-6")
        assert resp.content == "The answer is 42"

    async def test_usage_extracted(self):
        client = _make_client(_make_response(input_tokens=200, output_tokens=80))
        provider = AnthropicProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "claude-opus-4-6")
        assert isinstance(resp.usage, TokenUsage)
        assert resp.usage.input_tokens == 200
        assert resp.usage.output_tokens == 80

    async def test_latency_tracked(self):
        client = _make_client()
        provider = AnthropicProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "claude-opus-4-6")
        assert resp.latency_ms >= 0

    async def test_model_info_resolved(self):
        client = _make_client()
        provider = AnthropicProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "claude-opus-4-6")
        assert resp.model_info.model_id == "claude-opus-4-6"
        assert resp.model_info.provider_id == PROVIDER_ID

    async def test_unknown_model_gets_generic_info(self):
        client = _make_client()
        provider = AnthropicProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "claude-unknown-99")
        assert resp.model_info.model_id == "claude-unknown-99"
        assert resp.model_info.input_cost_per_mtok == 0.0

    async def test_passes_params_to_sdk(self):
        client = _make_client()
        provider = AnthropicProvider(client=client)
        msgs = [
            PromptMessage(role="system", content="Be concise"),
            PromptMessage(role="user", content="test"),
        ]
        await provider.send(
            msgs,
            "claude-opus-4-6",
            max_tokens=1000,
            temperature=0.3,
            stop_sequences=["STOP"],
        )
        call_kwargs = client.messages.stream.call_args.kwargs
        assert call_kwargs["model"] == "claude-opus-4-6"
        assert call_kwargs["max_tokens"] == 1000
        assert call_kwargs["temperature"] == 0.3
        assert call_kwargs["system"] == "Be concise"
        assert call_kwargs["stop_sequences"] == ["STOP"]

    async def test_raw_response_preserved(self):
        mock_resp = _make_response()
        client = _make_client(mock_resp)
        provider = AnthropicProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        resp = await provider.send(msgs, "claude-opus-4-6")
        assert resp.raw_response is mock_resp


# ─── Error Mapping ────────────────────────────────────────────


class TestErrorMapping:
    def _make_api_error(self, cls: type, status_code: int = 400) -> anthropic.APIError:
        response = MagicMock()
        response.status_code = status_code
        response.headers = {}
        return cls(
            message="test error",
            response=response,
            body=None,
        )

    def test_auth_error(self):
        err = self._make_api_error(anthropic.AuthenticationError, 401)
        mapped = _map_error(err)
        assert isinstance(mapped, ProviderAuthError)

    def test_rate_limit_error(self):
        err = self._make_api_error(anthropic.RateLimitError, 429)
        mapped = _map_error(err)
        assert isinstance(mapped, ProviderRateLimitError)

    def test_rate_limit_with_retry_after(self):
        err = self._make_api_error(anthropic.RateLimitError, 429)
        err.response.headers = {"retry-after": "30"}
        mapped = _map_error(err)
        assert isinstance(mapped, ProviderRateLimitError)
        assert mapped.retry_after == 30.0

    def test_timeout_error(self):
        err = anthropic.APITimeoutError(request=MagicMock())
        mapped = _map_error(err)
        assert isinstance(mapped, ProviderTimeoutError)

    def test_internal_server_error(self):
        err = self._make_api_error(anthropic.InternalServerError, 500)
        mapped = _map_error(err)
        assert isinstance(mapped, ProviderOverloadedError)

    def test_not_found_error(self):
        err = self._make_api_error(anthropic.NotFoundError, 404)
        mapped = _map_error(err)
        assert isinstance(mapped, ModelNotFoundError)

    def test_unknown_api_error_maps_to_overloaded(self):
        err = self._make_api_error(anthropic.UnprocessableEntityError, 422)
        mapped = _map_error(err)
        assert isinstance(mapped, ProviderOverloadedError)

    async def test_send_raises_mapped_error(self):
        client = _make_client()
        client.messages.stream.side_effect = anthropic.AuthenticationError(
            message="bad key",
            response=MagicMock(status_code=401, headers={}),
            body=None,
        )
        provider = AnthropicProvider(client=client)
        msgs = [PromptMessage(role="user", content="test")]
        with pytest.raises(ProviderAuthError):
            await provider.send(msgs, "claude-opus-4-6")


# ─── health_check ─────────────────────────────────────────────


class TestHealthCheck:
    async def test_healthy_when_api_responds(self):
        client = _make_client()
        provider = AnthropicProvider(client=client)
        assert await provider.health_check() is True

    async def test_unhealthy_on_error(self):
        client = _make_client()
        client.messages.create.side_effect = Exception("connection failed")
        provider = AnthropicProvider(client=client)
        assert await provider.health_check() is False


# ── Temperature handling (newest models reject it) ───────────────


class TestTemperatureHandling:
    async def test_omits_temperature_for_no_temp_model(self):
        """Opus 4.8 rejects temperature -> it must not be sent."""
        client = _make_client()
        provider = AnthropicProvider(client=client)
        await provider.send(
            [PromptMessage(role="user", content="hi")],
            "claude-opus-4-8",
            temperature=0.7,
        )
        call_kwargs = client.messages.stream.call_args.kwargs
        assert "temperature" not in call_kwargs

    async def test_sends_temperature_for_regular_model(self):
        """Opus 4.6 still accepts temperature -> it is sent."""
        client = _make_client()
        provider = AnthropicProvider(client=client)
        await provider.send(
            [PromptMessage(role="user", content="hi")],
            "claude-opus-4-6",
            temperature=0.55,
        )
        call_kwargs = client.messages.stream.call_args.kwargs
        assert call_kwargs["temperature"] == 0.55

    async def test_stream_omits_temperature_for_no_temp_model(self):
        """The streaming path also omits temperature for Opus 4.8."""
        client = _make_client()
        provider = AnthropicProvider(client=client)
        async for _ in provider.stream(
            [PromptMessage(role="user", content="hi")],
            "claude-opus-4-8",
            temperature=0.7,
        ):
            pass
        call_kwargs = client.messages.stream.call_args.kwargs
        assert "temperature" not in call_kwargs


# ─── Temperature self-heal (cross-provider safety net) ────────


class TestTemperatureSelfHeal:
    def _bad_request(self, msg: str) -> anthropic.BadRequestError:
        response = MagicMock()
        response.status_code = 400
        response.headers = {}
        return anthropic.BadRequestError(message=msg, response=response, body=None)

    async def test_retries_without_temperature_on_400(self):
        """A 'temperature is deprecated' 400 is retried without temperature and
        the model is recorded so later calls skip it."""
        from duh.providers import temperature as temp_mod

        temp_mod._LEARNED_NO_TEMPERATURE.discard("brand-new-claude")
        client = _make_client()
        stream_cm = client.messages.stream.return_value
        client.messages.stream = MagicMock(
            side_effect=[
                self._bad_request("`temperature` is deprecated for this model"),
                stream_cm,
            ]
        )
        provider = AnthropicProvider(client=client)
        try:
            resp = await provider.send(
                [PromptMessage(role="user", content="hi")],
                "brand-new-claude",
                temperature=0.7,
            )
            assert resp.content is not None
            assert client.messages.stream.call_count == 2
            first = client.messages.stream.call_args_list[0].kwargs
            second = client.messages.stream.call_args_list[1].kwargs
            assert "temperature" in first
            assert "temperature" not in second
            assert temp_mod.omit_temperature("brand-new-claude", set())
        finally:
            temp_mod._LEARNED_NO_TEMPERATURE.discard("brand-new-claude")

    async def test_non_temperature_400_not_retried(self):
        """A 400 unrelated to temperature is not retried."""
        client = _make_client()
        client.messages.stream = MagicMock(
            side_effect=self._bad_request("invalid request: bad messages")
        )
        provider = AnthropicProvider(client=client)
        with pytest.raises(Exception):  # noqa: B017
            await provider.send(
                [PromptMessage(role="user", content="hi")],
                "claude-opus-4-6",
                temperature=0.7,
            )
        assert client.messages.stream.call_count == 1


async def test_schema_constrained_json_is_sent_to_sdk():
    schema = {
        "type": "object",
        "properties": {"answer": {"type": "string"}},
        "required": ["answer"],
        "additionalProperties": False,
    }
    client = _make_client()
    provider = AnthropicProvider(client=client)
    await provider.send(
        [PromptMessage(role="user", content="Q")],
        "claude-sonnet-4-6",
        response_format=schema,
    )
    kwargs = client.messages.stream.call_args.kwargs
    assert kwargs["output_config"] == {
        "format": {"type": "json_schema", "schema": schema}
    }


async def test_unconstrained_json_request_fails_explicitly():
    from duh.core.errors import ProviderError

    client = _make_client()
    provider = AnthropicProvider(client=client)
    with pytest.raises(ProviderError, match="explicit schema"):
        await provider.send(
            [PromptMessage(role="user", content="Q")],
            "claude-sonnet-4-6",
            response_format="json",
        )
    client.messages.stream.assert_not_called()


async def test_budgeted_calls_disable_sdk_retries():
    from duh.providers.base import budgeted_call

    client = _make_client()
    client.with_options.return_value = client
    provider = AnthropicProvider(client=client)
    token = budgeted_call.set(True)
    try:
        await provider.send([PromptMessage("user", "Q")], "claude-sonnet-4-6")
    finally:
        budgeted_call.reset(token)
    client.with_options.assert_called_once_with(max_retries=0)


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://proxy.example/",
        "http://api.anthropic.com/",
        "https://api.anthropic.com.evil.example/",
        "https://api.anthropic.com/v1/",
        "https://api.anthropic.com/?route=proxy",
        "https://api.anthropic.com/#route",
        "https://api.anthropic.com:8443/",
    ],
)
async def test_bounded_manager_rejects_overridden_anthropic_endpoints(endpoint):
    from duh.core.errors import ConfigError
    from duh.providers.manager import ProviderManager

    client = _make_client()
    client.base_url = endpoint
    provider = AnthropicProvider(client=client)
    manager = ProviderManager(cost_hard_limit=1)
    await manager.register(provider)
    assert not manager.get_model_info("anthropic:claude-opus-4-6").pricing_known
    with pytest.raises(ConfigError, match="known pricing"):
        await manager.send(
            "anthropic:claude-opus-4-6", [PromptMessage("user", "Q")], max_tokens=8
        )
    client.messages.stream.assert_not_called()
    client.messages.create.assert_not_awaited()
    client.with_options.assert_not_called()


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://api.anthropic.com",
        "https://api.anthropic.com/",
        "https://api.anthropic.com:443/",
    ],
)
async def test_bounded_manager_accepts_official_anthropic_endpoint_offline(endpoint):
    from duh.providers.manager import ProviderManager

    client = _make_client(_make_response(output_tokens=2))
    client.base_url = endpoint
    provider = AnthropicProvider(client=client)
    manager = ProviderManager(cost_hard_limit=1)
    await manager.register(provider)
    assert manager.get_model_info("anthropic:claude-opus-4-6").pricing_known
    result = await manager.send(
        "anthropic:claude-opus-4-6", [PromptMessage("user", "Q")], max_tokens=8
    )
    assert result.model_info.pricing_known
    client.messages.stream.assert_called_once()
    assert manager.usage_snapshot.usage_final is True


async def test_injected_anthropic_sdk_proxy_has_unqualified_pricing():
    from duh.core.errors import ConfigError
    from duh.providers.manager import ProviderManager

    client = anthropic.AsyncAnthropic(
        api_key="synthetic-budget-test", base_url="https://proxy.example/"
    )
    client.messages.stream = MagicMock()
    try:
        provider = AnthropicProvider(client=client)
        manager = ProviderManager(cost_hard_limit=1)
        await manager.register(provider)
        with pytest.raises(ConfigError, match="known pricing"):
            await manager.send(
                "anthropic:claude-opus-4-6", [PromptMessage("user", "Q")]
            )
        client.messages.stream.assert_not_called()
    finally:
        await client.close()


async def test_anthropic_endpoint_change_after_registration_is_rechecked():
    from duh.core.errors import ConfigError
    from duh.providers.manager import ProviderManager

    client = _make_client()
    provider = AnthropicProvider(client=client)
    manager = ProviderManager(cost_hard_limit=1)
    await manager.register(provider)
    client.base_url = "https://proxy.example/"
    with pytest.raises(ConfigError, match="catalog pricing"):
        await manager.send("anthropic:claude-opus-4-6", [PromptMessage("user", "Q")])
    client.messages.stream.assert_not_called()


async def test_unbudgeted_anthropic_proxy_remains_available():
    client = _make_client()
    client.base_url = "https://proxy.example/"
    response = await AnthropicProvider(client=client).send(
        [PromptMessage("user", "Q")], "claude-opus-4-6"
    )
    assert response.model_info.pricing_known is False
    client.messages.stream.assert_called_once()
