"""OpenAI (GPT + Ollama via base_url) provider adapter."""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx
import openai

from duh.core.errors import (
    ConfigError,
    ModelNotFoundError,
    ProviderAuthError,
    ProviderOverloadedError,
    ProviderRateLimitError,
    ProviderTimeoutError,
)
from duh.providers.base import (
    Citation,
    ModelCapability,
    ModelInfo,
    ModelResponse,
    StreamChunk,
    TokenUsage,
    ToolCallData,
    budgeted_call,
    official_endpoint_matches,
    with_deadline,
)
from duh.providers.catalog import (
    MODEL_CATALOG,
    NO_TEMPERATURE_MODELS,
    PROVIDER_CAPS,
)
from duh.providers.temperature import (
    is_temperature_error,
    omit_temperature,
    record_no_temperature,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from duh.providers.base import PromptMessage

PROVIDER_ID = "openai"
_KNOWN_MODELS = MODEL_CATALOG[PROVIDER_ID]
_DEFAULT_CAPS = PROVIDER_CAPS[PROVIDER_ID]
_NO_TEMPERATURE_MODELS = NO_TEMPERATURE_MODELS
_SEARCH_MODELS: set[str] = {
    "gpt-5-search-api",
    "gpt-4o-search-preview",
    "gpt-4o-mini-search-preview",
}

# GPT-5.x models support reasoning_effort but don't always reason by default.
# Dedicated reasoning models (o3, o3-mini, o4-mini) always reason at full capacity.
_REASONING_EFFORT_MODELS: set[str] = {
    "gpt-5",
    "gpt-5-mini",
    "gpt-5-nano",
    "gpt-5.2",
    "gpt-5.4",
    "gpt-5.5",
}


def _map_error(e: openai.APIError) -> Exception:
    """Map OpenAI SDK errors to duh error hierarchy."""
    if isinstance(e, openai.AuthenticationError):
        return ProviderAuthError(PROVIDER_ID, str(e))
    if isinstance(e, openai.RateLimitError):
        retry_after = None
        if hasattr(e, "response") and e.response is not None:
            raw = e.response.headers.get("retry-after")
            if raw is not None:
                with contextlib.suppress(ValueError):
                    retry_after = float(raw)
        return ProviderRateLimitError(PROVIDER_ID, retry_after=retry_after)
    if isinstance(e, openai.APITimeoutError):
        return ProviderTimeoutError(PROVIDER_ID, str(e))
    if isinstance(e, openai.InternalServerError):
        return ProviderOverloadedError(PROVIDER_ID, str(e))
    if isinstance(e, openai.NotFoundError):
        return ModelNotFoundError(PROVIDER_ID, str(e))
    # Fallback for unknown API errors
    return ProviderOverloadedError(PROVIDER_ID, str(e))


def _build_messages(
    messages: list[PromptMessage],
) -> list[dict[str, Any]]:
    """Convert PromptMessages to OpenAI chat message format.

    Unlike Anthropic, OpenAI accepts system messages directly in the
    messages array — no separate system parameter needed.
    """
    return [msg.as_dict() for msg in messages]


def _ollama_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Preserve assistant calls and match each result to its native tool name."""
    native: list[dict[str, Any]] = []
    names: dict[str, str] = {}
    for original in messages:
        message = dict(original)
        calls = []
        for call in original.get("tool_calls", []):
            function = dict(call["function"])
            names[call["id"]] = function["name"]
            if isinstance(function.get("arguments"), str):
                function["arguments"] = json.loads(function["arguments"])
            calls.append({"type": "function", "function": function})
        if calls:
            message["tool_calls"] = calls
        if message.get("role") == "tool":
            identity = message.pop("tool_call_id", None)
            if identity not in names:
                raise ConfigError("A tool result has no matching assistant call")
            message["tool_name"] = names[identity]
        native.append(message)
    return native


class OpenAIProvider:
    """Provider adapter for OpenAI-compatible APIs.

    Covers OpenAI GPT models (api.openai.com), Ollama (via base_url),
    and any OpenAI-compatible API (LM Studio, vLLM, Azure, etc.).
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        client: openai.AsyncOpenAI | None = None,
        provider_id: str = PROVIDER_ID,
        timeout_seconds: float = 120.0,
        local_models: tuple[str, ...] = (),
        local_response_directory: str | None = None,
    ) -> None:
        self._local_response_directory: Path | None = None
        if local_response_directory is not None:
            directory = Path(local_response_directory)
            if (
                not local_models
                or not directory.is_absolute()
                or directory.is_symlink()
            ):
                raise ConfigError(
                    "Local response journal requires a private absolute directory"
                )
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            directory.chmod(0o700)
            self._local_response_directory = directory
        self._local_models = local_models
        self._local_thinking: set[str] = set()
        self._local_tools: set[str] = set()
        self._local_lock = asyncio.Lock()
        if local_models:
            if base_url != "http://127.0.0.1:11434/v1" or client is not None:
                raise ConfigError(
                    "Local Ollama mode requires its fixed loopback endpoint"
                )
            if (
                len(local_models) > 4
                or len(set(local_models)) != len(local_models)
                or any(
                    not m
                    or len(m) > 200
                    or "cloud" in m.lower()
                    or any(ord(c) < 32 for c in m)
                    for m in local_models
                )
            ):
                raise ConfigError(
                    "Choose a bounded allowlist of installed local models"
                )
        self.timeout_seconds = timeout_seconds
        # provider_id lets one adapter serve any OpenAI-compatible host under a
        # distinct id (e.g. "cloudflare" for Workers AI) so it can run alongside
        # real OpenAI without colliding. Models/caps come from that id's catalog.
        self._provider_id = provider_id
        self._known_models = MODEL_CATALOG.get(provider_id, _KNOWN_MODELS)
        self._caps = PROVIDER_CAPS.get(provider_id, _DEFAULT_CAPS)
        if client is not None:
            self._client = client
        else:
            kwargs: dict[str, Any] = {}
            if api_key is not None:
                kwargs["api_key"] = api_key
            if base_url is not None:
                kwargs["base_url"] = base_url
                # Local endpoints don't need a real API key
                if "api_key" not in kwargs:
                    kwargs["api_key"] = "not-required"
            self._client = openai.AsyncOpenAI(timeout=timeout_seconds, **kwargs)

    @property
    def provider_id(self) -> str:
        return self._provider_id

    @property
    def supports_tool_history(self) -> bool:
        return True

    def supports_native_search(self, model_id: str) -> bool:
        """Whether this adapter can search natively for this model."""
        return self._provider_id == PROVIDER_ID and model_id in _SEARCH_MODELS

    def _catalog_pricing_qualified(self) -> bool:
        """Bind catalog prices to the effective provider endpoint, not a proxy."""
        if self._local_models:
            return True  # explicit local execution has zero API price
        try:
            endpoint = str(self._client.base_url)
        except (AttributeError, TypeError, ValueError):
            return False
        if self._provider_id == PROVIDER_ID:
            return official_endpoint_matches(endpoint, "api.openai.com", r"/v1/?")
        if self._provider_id == "cloudflare":
            return official_endpoint_matches(
                endpoint,
                "api.cloudflare.com",
                r"/client/v4/accounts/[A-Za-z0-9_-]+/ai/v1/?",
            )
        return False

    async def list_models(self) -> list[ModelInfo]:
        if self._local_models:
            async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
                response = await client.get("http://127.0.0.1:11434/api/tags")
                response.raise_for_status()
                installed = response.json().get("models", [])
            result = []
            for name in self._local_models:
                found = next((m for m in installed if m.get("name") == name), None)
                if (
                    not found
                    or not found.get("digest")
                    or not 0 < found.get("size", 0) <= 32 * 1024**3
                    or any(
                        found.get(k) for k in ("remote_host", "remote_model", "remote")
                    )
                ):
                    raise ConfigError(
                        "The local model allowlist no longer matches installed weights"
                    )
                async with httpx.AsyncClient(trust_env=False, timeout=30) as client:
                    details = await client.post(
                        "http://127.0.0.1:11434/api/show", json={"model": name}
                    )
                    details.raise_for_status()
                    descriptor = details.json()
                if any(
                    descriptor.get(k) for k in ("remote_host", "remote_model")
                ) or "completion" not in descriptor.get("capabilities", []):
                    raise ConfigError(
                        "Local research requires installed text-generation weights"
                    )
                if not any(
                    k.endswith(".context_length") and isinstance(v, int) and v >= 65536
                    for k, v in descriptor.get("model_info", {}).items()
                ):
                    raise ConfigError(
                        "Local research requires at least a 64K declared context"
                    )
                if "thinking" in descriptor.get("capabilities", []):
                    self._local_thinking.add(name)
                if "tools" in descriptor.get("capabilities", []):
                    self._local_tools.add(name)
                result.append(self._resolve_model_info(name))
            return result
        return [
            ModelInfo(
                provider_id=self._provider_id,
                model_id=m["model_id"],
                display_name=m["display_name"],
                capabilities=self._caps,
                context_window=m["context_window"],
                max_output_tokens=m["max_output_tokens"],
                input_cost_per_mtok=m["input_cost_per_mtok"],
                output_cost_per_mtok=m["output_cost_per_mtok"],
                pricing_known=self._catalog_pricing_qualified(),
                cached_input_cost_per_mtok=m.get("cached_input_cost_per_mtok"),
                long_context_threshold=m.get("long_context_threshold"),
                long_input_multiplier=m.get("long_input_multiplier", 1.0),
                long_output_multiplier=m.get("long_output_multiplier", 1.0),
            )
            for m in self._known_models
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
        if self._local_models:
            if web_search:
                raise ConfigError("Local providers do not support hosted native search")
            async with self._local_lock:
                return await self._send_local(
                    api_messages,
                    model_id,
                    max_tokens,
                    temperature,
                    tools,
                    response_format,
                    stop_sequences,
                )

        kwargs: dict[str, Any] = {
            "model": model_id,
            "max_completion_tokens": max_tokens,
            "messages": api_messages,
        }
        if not omit_temperature(model_id, _NO_TEMPERATURE_MODELS):
            kwargs["temperature"] = temperature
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
        else:
            # reasoning_effort is incompatible with function tools on
            # /v1/chat/completions for gpt-5.x models.
            if model_id in _REASONING_EFFORT_MODELS:
                kwargs["reasoning_effort"] = "medium" if budgeted_call.get() else "high"
        if web_search and model_id in _SEARCH_MODELS:
            kwargs["web_search_options"] = {}

        if model_id in {"gpt-5.5", "gpt-5.4", "gpt-5.4-mini", "gpt-5.2", "gpt-5-mini"}:
            import hashlib

            # Stable per-question/role routing, never an API key or raw user text.
            prefix = []
            for message in api_messages:
                if message["role"] == "assistant":
                    break
                prefix.append(message)
            kwargs["prompt_cache_key"] = (
                "duh-"
                + hashlib.sha256(
                    json.dumps(prefix, sort_keys=True).encode()
                ).hexdigest()[:48]
            )

        client = (
            self._client.with_options(max_retries=0)
            if budgeted_call.get()
            else self._client
        )
        start = time.monotonic()
        try:
            response = await client.chat.completions.create(**kwargs)
        except openai.APIError as e:
            # Self-heal: a model that newly rejects temperature -> record it and
            # retry once without it (handles models not yet in the catalog set).
            if (
                isinstance(e, openai.BadRequestError)
                and "temperature" in kwargs
                and is_temperature_error(e)
            ):
                record_no_temperature(model_id)
                kwargs.pop("temperature", None)
                try:
                    response = await client.chat.completions.create(**kwargs)
                except openai.APIError as retry_exc:
                    raise _map_error(retry_exc) from retry_exc
            else:
                raise _map_error(e) from e

        latency_ms = (time.monotonic() - start) * 1000

        tool_calls_data: list[ToolCallData] | None = None
        citations_data: list[Citation] = []
        if response.choices:
            content = response.choices[0].message.content or ""
            finish_reason = response.choices[0].finish_reason or "stop"
            for annotation in response.choices[0].message.annotations or []:
                if annotation.type == "url_citation":
                    citations_data.append(
                        Citation(
                            url=annotation.url_citation.url,
                            title=annotation.url_citation.title,
                        )
                    )
            # Parse tool calls from response
            msg_tool_calls = response.choices[0].message.tool_calls
            if msg_tool_calls:
                tool_calls_data = [
                    ToolCallData(
                        id=tc.id,
                        name=tc.function.name,
                        arguments=tc.function.arguments,
                    )
                    for tc in msg_tool_calls
                ]
        else:
            content = ""
            finish_reason = "stop"

        if response.usage:
            details = response.usage.prompt_tokens_details
            cached = getattr(details, "cached_tokens", 0) if details is not None else 0
            writes = (
                getattr(details, "cache_write_tokens", 0) if details is not None else 0
            )
            usage = TokenUsage(
                input_tokens=response.usage.prompt_tokens,
                output_tokens=response.usage.completion_tokens,
                cache_read_tokens=0 if cached is None else cached,
                cache_write_tokens=0 if writes is None else writes,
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
            citations=citations_data or None,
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
        if self._local_models:
            raise ConfigError("Local-only mode uses bounded non-streaming requests")
        api_messages = _build_messages(messages)

        kwargs: dict[str, Any] = {
            "model": model_id,
            "max_completion_tokens": max_tokens,
            "messages": api_messages,
            "stream_options": {"include_usage": True},
        }
        if not omit_temperature(model_id, _NO_TEMPERATURE_MODELS):
            kwargs["temperature"] = temperature
        if model_id in _REASONING_EFFORT_MODELS:
            kwargs["reasoning_effort"] = "medium" if budgeted_call.get() else "high"
        if stop_sequences:
            kwargs["stop"] = stop_sequences

        try:
            response = await self._client.chat.completions.create(
                stream=True,
                **kwargs,
            )
            usage = None
            async for chunk in response:
                # Usage arrives in the final chunk (choices empty)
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

        except openai.APIError as e:
            raise _map_error(e) from e

    def _record_local_response(self, name: str, value: object) -> None:
        if self._local_response_directory is None:
            return
        target = self._local_response_directory / (name + ".json")
        payload = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
        descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())

    async def _send_local(
        self,
        messages: list[dict[str, Any]],
        model_id: str,
        max_tokens: int,
        temperature: float,
        tools: list[dict[str, object]] | None,
        response_format: str | dict[str, object] | None,
        stop_sequences: list[str] | None,
    ) -> ModelResponse:
        info = self._resolve_model_info(model_id)
        output = min(max_tokens, info.max_output_tokens)
        # Byte accounting is deliberately conservative; fail before Ollama can
        # silently truncate a research packet or allocate an unbounded context.
        size = len(json.dumps(messages, ensure_ascii=False).encode())
        size += len(json.dumps(tools or [], ensure_ascii=False).encode())
        size += len(json.dumps(response_format or {}, ensure_ascii=False).encode())
        if size + output + 512 > info.context_window:
            self._record_local_response(
                uuid.uuid4().hex + ".rejected",
                {
                    "model": model_id,
                    "error_code": "local_context_limit",
                    "input_bytes": size,
                    "output_tokens": output,
                    "context_tokens": info.context_window,
                    "request_sent": False,
                },
            )
            raise ConfigError(
                "Local research context limit reached; shorten the source packet"
            )
        native_messages = _ollama_messages(messages)
        body: dict[str, Any] = {
            "model": model_id,
            "messages": native_messages,
            "stream": False,
            "keep_alive": 0,
            "options": {
                "num_ctx": info.context_window,
                "num_predict": output,
                "temperature": temperature,
            },
        }
        if model_id in self._local_thinking:
            body["think"] = False
        if response_format is not None:
            body["format"] = response_format
        if stop_sequences:
            body["options"]["stop"] = stop_sequences
        if tools:
            body["tools"] = [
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
        call_id = uuid.uuid4().hex
        self._record_local_response(
            call_id + ".request", {"model": model_id, "request": body}
        )
        started = time.monotonic()
        async with (
            httpx.AsyncClient(trust_env=False, timeout=self.timeout_seconds) as client,
            client.stream(
                "POST", "http://127.0.0.1:11434/api/chat", json=body
            ) as response,
        ):
            status = response.status_code
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw) > 4 * 1024**2:
                    raise ConfigError("Local response exceeds its byte limit")
        try:
            result = json.loads(raw)
        except ValueError:
            self._record_local_response(
                call_id + ".response",
                {"http_status": status, "raw_text": raw.decode(errors="replace")},
            )
            raise ConfigError(
                "Local model returned an unreadable response. Its diagnostic is saved."
            ) from None
        self._record_local_response(
            call_id + ".response",
            {"model": model_id, "http_status": status, "response": result},
        )
        if not isinstance(result, dict):
            raise ConfigError(
                "Local model returned an unreadable response. Its diagnostic is saved."
            )
        if status != 200:
            raise ConfigError(
                f"Local model server rejected the request (HTTP {status}). "
                "Its response is saved."
            )
        if result.get("done") is not True or result.get("done_reason") != "stop":
            reason = result.get("done_reason")
            if reason == "length":
                raise ConfigError(
                    f"Local model {model_id} reached its {output}-token response "
                    "limit before finishing. The partial response is saved."
                )
            known = (
                reason
                if isinstance(reason, str)
                and reason in {"load", "unload", "error", "stop"}
                else "unknown"
            )
            raise ConfigError(
                f"Local model {model_id} stopped before finishing "
                f"(reason: {known}). The response is saved."
            )
        message = result["message"]
        calls = [
            ToolCallData(
                id=f"local-{i}",
                name=c["function"]["name"],
                arguments=json.dumps(c["function"]["arguments"]),
            )
            for i, c in enumerate(message.get("tool_calls", []))
        ]
        usage = TokenUsage(
            input_tokens=result["prompt_eval_count"], output_tokens=result["eval_count"]
        )
        usage.validate()
        return ModelResponse(
            content=message.get("content", ""),
            model_info=info,
            usage=usage,
            finish_reason="tool_calls" if calls else "stop",
            latency_ms=(time.monotonic() - started) * 1000,
            raw_response=result,
            tool_calls=calls or None,
        )

    async def health_check(self) -> bool:
        if self._local_models:
            return bool(await self.list_models())
        try:
            await self._client.chat.completions.create(
                model="gpt-5-mini",
                max_completion_tokens=1,
                messages=[{"role": "user", "content": "ping"}],
            )
        except Exception:
            return False
        return True

    def _resolve_model_info(self, model_id: str) -> ModelInfo:
        """Look up ModelInfo for a model_id, or create a generic one."""
        if self._local_models:
            if model_id not in self._local_models:
                raise ConfigError("Model is outside the local allowlist")
            return ModelInfo(
                provider_id=self._provider_id,
                model_id=model_id,
                display_name=model_id,
                capabilities=ModelCapability.SYSTEM_PROMPT
                | ModelCapability.JSON_MODE
                | (
                    ModelCapability.TOOL_USE
                    if model_id in self._local_tools
                    else ModelCapability(0)
                ),
                context_window=65536,
                # Reasoning can consume output even when think=False is requested.
                # Leave room for the final answer without changing the 64K context.
                max_output_tokens=16384,
                input_cost_per_mtok=0,
                output_cost_per_mtok=0,
                is_local=True,
            )
        for m in self._known_models:
            if m["model_id"] == model_id:
                return ModelInfo(
                    provider_id=self._provider_id,
                    model_id=model_id,
                    display_name=m["display_name"],
                    capabilities=self._caps,
                    context_window=m["context_window"],
                    max_output_tokens=m["max_output_tokens"],
                    input_cost_per_mtok=m["input_cost_per_mtok"],
                    output_cost_per_mtok=m["output_cost_per_mtok"],
                    pricing_known=self._catalog_pricing_qualified(),
                    cached_input_cost_per_mtok=m.get("cached_input_cost_per_mtok"),
                    long_context_threshold=m.get("long_context_threshold"),
                    long_input_multiplier=m.get("long_input_multiplier", 1.0),
                    long_output_multiplier=m.get("long_output_multiplier", 1.0),
                )
        # Unknown model — return generic info
        return ModelInfo(
            provider_id=self._provider_id,
            model_id=model_id,
            display_name=f"{self._provider_id} ({model_id})",
            capabilities=self._caps,
            context_window=200_000,
            max_output_tokens=4096,
            input_cost_per_mtok=0.0,
            output_cost_per_mtok=0.0,
            pricing_known=False,
        )
