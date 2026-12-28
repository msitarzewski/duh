"""Provider adapter interface and data classes.

All provider adapters implement the ``ModelProvider`` protocol.
Data classes are immutable where possible (frozen dataclasses with slots).
"""

from __future__ import annotations

import asyncio
import enum
import re
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
from typing import TYPE_CHECKING, Any, ParamSpec, Protocol, TypeVar, runtime_checkable
from urllib.parse import urlsplit

from duh.core.errors import ProviderError, ProviderTimeoutError

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable, Sequence

P = ParamSpec("P")
T = TypeVar("T")


def official_endpoint_matches(endpoint: object, host: str, path_pattern: str) -> bool:
    """Match an effective SDK endpoint to qualified catalog routing, without IO."""
    if not isinstance(endpoint, str) or any(
        char.isspace() or ord(char) < 32 or ord(char) == 127 for char in endpoint
    ):
        return False
    try:
        parsed = urlsplit(endpoint)
        return (
            parsed.scheme == "https"
            and parsed.hostname == host
            and parsed.port in (None, 443)
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
            and re.fullmatch(path_pattern, parsed.path) is not None
        )
    except (TypeError, ValueError):
        return False


budgeted_call: ContextVar[bool] = ContextVar("duh_budgeted_call", default=False)


def with_deadline(method: Callable[P, Awaitable[T]]) -> Callable[P, Awaitable[T]]:
    """Bound a complete provider call, including SDK retries and stream collection."""

    @wraps(method)
    async def bounded(*args: P.args, **kwargs: P.kwargs) -> T:
        provider = args[0]
        timeout = float(getattr(provider, "timeout_seconds", 120.0))
        try:
            async with asyncio.timeout(timeout):
                return await method(*args, **kwargs)
        except TimeoutError as exc:
            raise ProviderTimeoutError(
                str(getattr(provider, "provider_id", "unknown")),
                f"Call exceeded {timeout:g}s deadline",
            ) from exc

    return bounded


async def gather_provider_calls(
    calls: Sequence[Awaitable[T]],
    *,
    recover_provider_errors: bool = True,
) -> list[T | ProviderError]:
    """Collect provider failures; cancel siblings on fatal errors or cancellation."""

    async def recover(call: Awaitable[T]) -> T | ProviderError:
        try:
            return await call
        except ProviderError as exc:
            if not recover_provider_errors:
                raise
            return exc

    tasks = [asyncio.create_task(recover(call)) for call in calls]
    try:
        return list(await asyncio.gather(*tasks))
    except BaseException:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        raise


class ModelCapability(enum.Flag):
    """Capabilities a model may or may not support."""

    TEXT = enum.auto()
    STREAMING = enum.auto()
    TOOL_USE = enum.auto()
    VISION = enum.auto()
    JSON_MODE = enum.auto()
    SYSTEM_PROMPT = enum.auto()
    WEB_SEARCH = enum.auto()


@dataclass(frozen=True, slots=True)
class ModelInfo:
    """Static metadata about a model available through a provider."""

    provider_id: str  # e.g. "anthropic", "openai", "ollama"
    model_id: str  # e.g. "claude-opus-4-6", "gpt-5.2"
    display_name: str  # Human-readable: "Claude Opus 4.6"
    capabilities: ModelCapability
    context_window: int  # Max tokens (input + output)
    max_output_tokens: int  # Max output tokens
    input_cost_per_mtok: float  # USD per million input tokens (0.0 for local)
    output_cost_per_mtok: float  # USD per million output tokens (0.0 for local)
    is_local: bool = False
    proposer_eligible: bool = True  # False = challenger-only (e.g. search-grounded)
    pricing_known: bool = True
    cached_input_cost_per_mtok: float | None = None
    cache_write_cost_per_mtok: float | None = None  # None = no known price
    long_context_threshold: int | None = None
    long_input_multiplier: float = 1.0
    long_output_multiplier: float = 1.0

    @property
    def model_ref(self) -> str:
        """Canonical reference: ``provider_id:model_id``."""
        return f"{self.provider_id}:{self.model_id}"

    @property
    def cold_input_cost_per_mtok(self) -> float:
        """Highest price per million input tokens when nothing is cached yet."""
        return max(self.input_cost_per_mtok, self.cache_write_cost_per_mtok or 0.0)


@dataclass(frozen=True, slots=True)
class TokenUsage:
    """Token counts from a single model call."""

    input_tokens: int
    output_tokens: int
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    search_cost_usd: float = 0.0

    def validate(self) -> None:
        """Validate every counter before it can settle a paid reservation."""
        for value in (
            self.input_tokens,
            self.output_tokens,
            self.cache_read_tokens,
            self.cache_write_tokens,
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 0:
                raise ValueError("Token usage must contain non-negative integers")
        import math

        if (
            isinstance(self.search_cost_usd, bool)
            or not isinstance(self.search_cost_usd, (int, float))
            or not math.isfinite(self.search_cost_usd)
            or self.search_cost_usd < 0
        ):
            raise ValueError("Search cost must be finite and non-negative")

    @property
    def total_tokens(self) -> int:
        """Total tokens consumed (input + output)."""
        return self.input_tokens + self.output_tokens


@dataclass(frozen=True, slots=True)
class Citation:
    """A single citation from a web search result."""

    url: str
    title: str | None = None
    snippet: str | None = None
    # Provenance, not an assertion that a search hit was read or verified.
    source_type: str | None = None

    @staticmethod
    def from_text(content: str) -> list[Citation]:
        """Retain answer links as model links, never promote them to read evidence."""
        citations = []
        seen = set()
        for match in re.finditer(r'https?://[^\s<>"\]\[]+', content):
            url = match.group(0).rstrip(".,;:!?")
            while url.endswith(")") and url.count(")") > url.count("("):
                url = url[:-1]
            if url not in seen:
                seen.add(url)
                citations.append(Citation(url=url, source_type="model_link"))
        return citations

    def to_wire(self) -> dict[str, str | None]:
        result = {"url": self.url, "title": self.title, "snippet": self.snippet}
        if self.source_type is not None:
            result["source_type"] = self.source_type
        return result


@dataclass(frozen=True, slots=True)
class ToolCallData:
    """A tool call from a model response."""

    id: str
    name: str
    arguments: str  # JSON string of arguments
    # Opaque provider token that must be returned unchanged with this call.
    signature: str | None = field(default=None, repr=False)


@dataclass(slots=True)
class ModelResponse:
    """Complete response from a model call."""

    content: str
    model_info: ModelInfo
    usage: TokenUsage
    finish_reason: str  # "stop", "max_tokens", "tool_use"
    latency_ms: float  # Wall-clock time for the call
    raw_response: object = field(default=None, repr=False)
    tool_calls: list[ToolCallData] | None = None
    citations: list[Citation] | None = None
    cost_usd: float | None = (
        None  # Settled call cost; tool loops sum calls, not tiers on cumulative tokens.
    )


@dataclass(frozen=True, slots=True)
class StreamChunk:
    """A single chunk from a streaming response."""

    text: str
    is_final: bool = False
    usage: TokenUsage | None = None  # Only populated on final chunk


@dataclass(frozen=True, slots=True)
class PromptMessage:
    """A single message in a prompt sequence."""

    role: str  # "system", "user", "assistant", "tool"
    content: str
    tool_calls: tuple[ToolCallData, ...] = ()
    tool_call_id: str | None = None

    def as_dict(self) -> dict[str, Any]:
        """Lossless OpenAI-compatible history, also used for budget admission."""
        value: dict[str, Any] = {"role": self.role, "content": self.content}
        if self.tool_calls:
            value["tool_calls"] = [
                {
                    "id": t.id,
                    "type": "function",
                    "function": {"name": t.name, "arguments": t.arguments},
                }
                for t in self.tool_calls
            ]
        if self.tool_call_id is not None:
            value["tool_call_id"] = self.tool_call_id
        return value


@runtime_checkable
class ModelProvider(Protocol):
    """Protocol that all provider adapters must satisfy.

    Implementations are stateless — they hold connection config but no
    conversation state. The consensus engine manages all state.
    """

    @property
    def provider_id(self) -> str:
        """Unique identifier for this provider (e.g. 'anthropic', 'openai')."""
        ...

    async def list_models(self) -> list[ModelInfo]:
        """Return metadata for all models available through this provider.

        Should be cached after first call (models don't change mid-session).
        """
        ...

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
        """Send a prompt and wait for complete response.

        Args:
            messages: Prompt messages.
            model_id: Model to use.
            max_tokens: Max output tokens.
            temperature: Sampling temperature.
            stop_sequences: Sequences that stop generation.
            response_format: If ``"json"``, request JSON output mode.
            tools: Tool definitions for function calling.
            web_search: Enable provider-native web search.

        Raises ProviderError on failure.
        """
        ...

    async def stream(
        self,
        messages: list[PromptMessage],
        model_id: str,
        *,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        stop_sequences: list[str] | None = None,
    ) -> AsyncIterator[StreamChunk]:
        """Send a prompt and yield response chunks as they arrive.

        Final chunk has ``is_final=True`` and includes usage.
        Raises ProviderError on failure.
        """
        ...

    async def health_check(self) -> bool:
        """Verify the provider is reachable and credentials are valid.

        Returns True if healthy, False otherwise. Must not raise.
        """
        ...
