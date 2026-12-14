"""Mistral AI provider adapter."""

from __future__ import annotations

import json
import time
from typing import TYPE_CHECKING, Any

from mistralai.client import Mistral
from mistralai.client import errors as mistral_errors

from duh.core.errors import (
    ConfigError,
    ModelNotFoundError,
    ProviderAuthError,
    ProviderOverloadedError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from duh.providers.base import (
    ModelInfo,
    ModelResponse,
    StreamChunk,
    TokenUsage,
    ToolCallData,
    budgeted_call,
    official_endpoint_matches,
    with_deadline,
)
from duh.providers.catalog import MODEL_CATALOG, PROVIDER_CAPS

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from duh.providers.base import PromptMessage

PROVIDER_ID = "mistral"
_KNOWN_MODELS = MODEL_CATALOG[PROVIDER_ID]
_DEFAULT_CAPS = PROVIDER_CAPS[PROVIDER_ID]


def _map_error(e: Exception) -> Exception:
    """Map Mistral SDK errors to duh error hierarchy."""
    msg = str(e)
    lower = msg.lower()

    # HTTPValidationError (422) subclasses MistralError, so check it first.
    if isinstance(e, mistral_errors.HTTPValidationError):
        return ProviderOverloadedError(PROVIDER_ID, msg)

    if isinstance(e, mistral_errors.MistralError):
        status = e.status_code
        if status == 401 or "auth" in lower or "api key" in lower:
            return ProviderAuthError(PROVIDER_ID, msg)
        if status == 429 or "rate" in lower:
            return ProviderRateLimitError(PROVIDER_ID)
        if status == 408 or "timeout" in lower:
            return ProviderTimeoutError(PROVIDER_ID, msg)
        if status == 404 or "not found" in lower:
            return ModelNotFoundError(PROVIDER_ID, msg)
        return ProviderOverloadedError(PROVIDER_ID, msg)

    return ProviderOverloadedError(PROVIDER_ID, msg)


# Every SDK failure duh maps: HTTP error responses (MistralError and its
# subclasses) and requests that got no response at all.
_SDK_ERRORS = (mistral_errors.MistralError, mistral_errors.NoResponseError)


def _build_messages(
    messages: list[PromptMessage],
) -> list[dict[str, str]]:
    """Convert PromptMessages to Mistral chat message format.

    Mistral accepts system messages directly in the messages array,
    same as OpenAI.
    """
    return [{"role": msg.role, "content": msg.content} for msg in messages]


class MistralProvider:
    """Provider adapter for Mistral AI models."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        client: Mistral | None = None,
        timeout_seconds: float = 120.0,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        if client is not None:
            self._client = client
        else:
            kwargs: dict[str, Any] = {}
            if api_key is not None:
                kwargs["api_key"] = api_key
            self._client = Mistral(timeout_ms=int(timeout_seconds * 1000), **kwargs)

    @property
    def provider_id(self) -> str:
        return PROVIDER_ID

    def supports_native_search(self, model_id: str) -> bool:
        """Whether this adapter can search natively for this model."""
        return False

    def _catalog_pricing_qualified(self) -> bool:
        """Use the SDK's effective server selection, including custom overrides."""
        try:
            details = self._client.sdk_configuration.get_server_details()
            if not isinstance(details, tuple) or not details:
                return False
            return official_endpoint_matches(details[0], "api.mistral.ai", r"/?")
        except (AttributeError, TypeError, ValueError):
            return False

    async def list_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(
                provider_id=PROVIDER_ID,
                model_id=m["model_id"],
                display_name=m["display_name"],
                capabilities=_DEFAULT_CAPS,
                context_window=m["context_window"],
                max_output_tokens=m["max_output_tokens"],
                input_cost_per_mtok=m["input_cost_per_mtok"],
                output_cost_per_mtok=m["output_cost_per_mtok"],
                pricing_known=self._catalog_pricing_qualified(),
            )
            for m in _KNOWN_MODELS
        ]

    @with_deadline
    async def send(
        self,
        messages: list[PromptMessage],
        model_id: str,
        *,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        stop_sequences: list[str] | None = None,
        response_format: str | dict[str, object] | None = None,
        tools: list[dict[str, object]] | None = None,
        web_search: bool = False,
    ) -> ModelResponse:
        if budgeted_call.get() and not self._catalog_pricing_qualified():
            raise ConfigError(
                "Budget enforcement requires catalog pricing for this provider endpoint"
            )
        api_messages = _build_messages(messages)

        kwargs: dict[str, Any] = {
            "model": model_id,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": api_messages,
        }
        if stop_sequences:
            kwargs["stop"] = stop_sequences
        if response_format == "json":
            kwargs["response_format"] = {"type": "json_object"}
        elif isinstance(response_format, dict):
            kwargs["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": "response",
                    "schema": response_format,
                    "strict": True,
                },
            }
        if tools:
            kwargs["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": t.get("parameters") or t.get("input_schema", {}),
                    },
                }
                for t in tools
            ]

        if budgeted_call.get():
            kwargs["retries"] = None
        start = time.monotonic()
        try:
            response = await self._client.chat.complete_async(**kwargs)
        except _SDK_ERRORS as e:
            raise _map_error(e) from e

        latency_ms = (time.monotonic() - start) * 1000

        tool_calls_data: list[ToolCallData] | None = None
        if response and response.choices:
            choice = response.choices[0]
            # The SDK types a choice's message as optional.
            message = choice.message
            raw_content = message.content if message is not None else None
            content = raw_content if isinstance(raw_content, str) else ""
            finish_reason = choice.finish_reason or "stop"
            # Parse tool calls from response
            msg_tool_calls = message.tool_calls if message is not None else None
            if msg_tool_calls:
                tool_calls_data = [
                    ToolCallData(
                        id=tc.id or "",
                        name=tc.function.name,
                        arguments=(
                            tc.function.arguments
                            if isinstance(tc.function.arguments, str)
                            else json.dumps(tc.function.arguments)
                        ),
                    )
                    for tc in msg_tool_calls
                ]
        else:
            content = ""
            finish_reason = "stop"

        if response and response.usage:
            usage = TokenUsage(
                input_tokens=response.usage.prompt_tokens or 0,
                output_tokens=response.usage.completion_tokens or 0,
            )
        else:
            usage = TokenUsage(input_tokens=0, output_tokens=0)

        model_info = self._resolve_model_info(model_id)

        return ModelResponse(
            content=content,
            model_info=model_info,
            usage=usage,
            finish_reason=finish_reason,
            latency_ms=latency_ms,
            raw_response=response,
            tool_calls=tool_calls_data,
        )

    async def stream(
        self,
        messages: list[PromptMessage],
        model_id: str,
        *,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        stop_sequences: list[str] | None = None,
    ) -> AsyncIterator[StreamChunk]:
        api_messages = _build_messages(messages)

        kwargs: dict[str, Any] = {
            "model": model_id,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": api_messages,
        }
        if stop_sequences:
            kwargs["stop"] = stop_sequences

        try:
            response = await self._client.chat.stream_async(**kwargs)
            usage = None
            async for event in response:
                chunk = event.data
                # Usage arrives in the final chunk
                if chunk.usage is not None:
                    usage = TokenUsage(
                        input_tokens=chunk.usage.prompt_tokens,
                        output_tokens=chunk.usage.completion_tokens,
                    )

                if chunk.choices and chunk.choices[0].delta.content:
                    yield StreamChunk(
                        text=chunk.choices[0].delta.content,
                    )

            yield StreamChunk(text="", is_final=True, usage=usage)

        except _SDK_ERRORS as e:
            raise _map_error(e) from e

    async def health_check(self) -> bool:
        try:
            await self._client.chat.complete_async(
                model="mistral-small-latest",
                max_tokens=1,
                messages=[{"role": "user", "content": "ping"}],  # type: ignore[arg-type]
            )
        except Exception:
            return False
        return True

    def _resolve_model_info(self, model_id: str) -> ModelInfo:
        """Look up ModelInfo for a model_id, or create a generic one."""
        for m in _KNOWN_MODELS:
            if m["model_id"] == model_id:
                return ModelInfo(
                    provider_id=PROVIDER_ID,
                    model_id=model_id,
                    display_name=m["display_name"],
                    capabilities=_DEFAULT_CAPS,
                    context_window=m["context_window"],
                    max_output_tokens=m["max_output_tokens"],
                    input_cost_per_mtok=m["input_cost_per_mtok"],
                    output_cost_per_mtok=m["output_cost_per_mtok"],
                    pricing_known=self._catalog_pricing_qualified(),
                )
        # Unknown model — return generic info
        return ModelInfo(
            provider_id=PROVIDER_ID,
            model_id=model_id,
            display_name=f"Mistral ({model_id})",
            capabilities=_DEFAULT_CAPS,
            context_window=128_000,
            max_output_tokens=4096,
            input_cost_per_mtok=0.0,
            output_cost_per_mtok=0.0,
            pricing_known=False,
        )
