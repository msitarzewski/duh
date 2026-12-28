"""Provider manager: registration, model discovery, cost tracking, routing."""

from __future__ import annotations

import json
import logging
import math
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from decimal import Decimal
from typing import TYPE_CHECKING

from duh.core.errors import (
    ConfigError,
    CostLimitExceededError,
    InsufficientModelsError,
    ModelNotFoundError,
    ProviderError,
    TokenLimitExceededError,
)
from duh.providers.base import budgeted_call
from duh.providers.catalog import GROUNDING_FEE_PER_PROMPT

if TYPE_CHECKING:
    from collections.abc import Iterator

    from duh.providers.base import (
        ModelInfo,
        ModelProvider,
        ModelResponse,
        PromptMessage,
        TokenUsage,
    )
logger = logging.getLogger(__name__)

# Different models a helper call may try before giving up.
_HELPER_ATTEMPTS = 3


@dataclass(frozen=True, slots=True)
class UsageSnapshot:
    """Immutable totals for one execution, independent of global telemetry."""

    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    uncertain_cost_usd: float = 0.0

    @property
    def exposure_cost_usd(self) -> float:
        return self.cost_usd + self.uncertain_cost_usd

    @property
    def usage_final(self) -> bool:
        return self.uncertain_cost_usd == 0

    def to_wire(self) -> dict[str, int | float | bool]:
        """Keep known invoices distinct from unresolved maximum exposure."""
        return {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cost_usd": self.cost_usd,
            "uncertain_cost_usd": self.uncertain_cost_usd,
            "exposure_cost_usd": self.exposure_cost_usd,
            "usage_final": self.usage_final,
        }


@dataclass(slots=True)
class UsageLedger:
    """A run's mutable ledger, inherited by its asynchronous child tasks."""

    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    cost_by_provider: dict[str, float] = field(default_factory=dict)
    parent: UsageLedger | None = field(default=None, repr=False)
    cost_limit: float = 0.0
    token_limit: int = 0
    budget_cost: Decimal = field(default_factory=Decimal, repr=False)
    reserved_cost: Decimal = field(default_factory=Decimal, repr=False)
    reserved_tokens: int = 0

    def snapshot(self) -> UsageSnapshot:
        return UsageSnapshot(
            self.input_tokens,
            self.output_tokens,
            self.cost_usd,
            float(self.reserved_cost),
        )


class ProviderQuotaExceededError(ProviderError):
    """Raised when a provider's configured rate limit is exceeded.

    Distinct from ``ProviderRateLimitError`` in ``core.errors`` which
    represents rate limits returned by the external provider API.
    This error represents *our* configured per-provider quota.
    """

    def __init__(self, provider_id: str, rate_limit: int) -> None:
        super().__init__(
            provider_id,
            f"Provider quota exceeded: {rate_limit} requests per minute",
        )
        self.rate_limit = rate_limit


class ProviderManager:
    """Central registry for provider adapters.

    Handles multi-provider registration, model discovery across all
    providers, routing by ``model_ref`` (``provider_id:model_id``),
    and cumulative cost tracking with hard-limit enforcement.
    """

    def __init__(
        self,
        *,
        cost_hard_limit: float = 0.0,
        token_hard_limit: int = 0,
        max_output_tokens: int = 32768,
        receipt_directory: str | None = None,
    ) -> None:
        """Create a new provider manager.

        Args:
            cost_hard_limit: Maximum run cost in USD. Unscoped callers retain
                cumulative enforcement for compatibility. 0 = no limit.
        """
        self._validate_limits(cost_hard_limit, token_hard_limit)
        if (
            isinstance(max_output_tokens, bool)
            or not isinstance(max_output_tokens, int)
            or max_output_tokens < 1
        ):
            raise ValueError("max_output_tokens must be positive")
        self._receipt_directory = receipt_directory
        self._token_hard_limit = token_hard_limit
        self._max_output_tokens = max_output_tokens
        self._unscoped_usage = UsageLedger(
            cost_limit=cost_hard_limit, token_limit=token_hard_limit
        )
        self._providers: dict[str, ModelProvider] = {}
        self._model_index: dict[str, ModelInfo] = {}  # model_ref -> ModelInfo
        self._cost_hard_limit = cost_hard_limit
        self._total_cost: float = 0.0
        self._aggregate_reserved_cost = Decimal(0)
        self._total_input_tokens: int = 0
        self._total_output_tokens: int = 0
        self._cost_by_provider: dict[str, float] = {}
        self._provider_rate_limits: dict[str, int] = {}  # provider_id -> rpm
        self._provider_requests: dict[str, list[float]] = {}  # pid -> ts
        self._run_usage: ContextVar[UsageLedger | None] = ContextVar(
            f"provider_manager_usage_{id(self)}", default=None
        )

    @property
    def research_receipts_enabled(self) -> bool:
        return self._receipt_directory is not None

    def record_research_event(
        self, kind: str, payload: dict[str, object], call_id: str | None = None
    ) -> str | None:
        """Private immutable data receipts, excluding clients/HTTP credentials.

        Optional administrator-owned path; synchronous writes do not yield
        between reservation checks. Never infer a missing receipt is zero cost.
        """
        if self._receipt_directory is None:
            return None
        import os
        import stat
        import uuid
        from pathlib import Path

        directory = Path(self._receipt_directory)
        if not directory.is_absolute():
            raise ConfigError("Research receipt path must be absolute")
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
                raise ConfigError("Research receipts require a private owned directory")
            identity = call_id or uuid.uuid4().hex
            if not identity.isalnum() or kind not in {
                "admitted",
                "received",
                "failed",
                "tool",
                "settled",
            }:
                raise ConfigError("Invalid research receipt identity")
            data = json.dumps(
                {"kind": kind, "at": time.time(), **payload},
                ensure_ascii=False,
                allow_nan=False,
            ).encode()
            out = os.open(
                identity + "-" + kind + ".json",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=fd,
            )
            with os.fdopen(out, "wb") as stream:
                stream.write(data)
            return identity
        finally:
            os.close(fd)

    # ── Registration ─────────────────────────────────────────────

    async def register(self, provider: ModelProvider) -> None:
        """Register a provider and index its models.

        Raises:
            ValueError: If a provider with the same provider_id is
                already registered.
        """
        pid = provider.provider_id
        if pid in self._providers:
            msg = f"Provider already registered: {pid}"
            raise ValueError(msg)

        self._providers[pid] = provider
        models = await provider.list_models()
        for model in models:
            self._model_index[model.model_ref] = model

    def unregister(self, provider_id: str) -> None:
        """Remove a provider and its models from the registry.

        Raises:
            KeyError: If the provider_id is not registered.
        """
        if provider_id not in self._providers:
            msg = f"Provider not registered: {provider_id}"
            raise KeyError(msg)

        del self._providers[provider_id]
        # Remove all models belonging to this provider
        self._model_index = {
            ref: info
            for ref, info in self._model_index.items()
            if info.provider_id != provider_id
        }

    # ── Discovery ────────────────────────────────────────────────

    def list_all_models(self) -> list[ModelInfo]:
        """Return metadata for all models across all registered providers."""
        return list(self._model_index.values())

    def list_selectable_models(self) -> list[ModelInfo]:
        """Automatic choices must be admissible under the active run's budget.

        Discovery still returns the full catalog. This only excludes routes
        that the same pre-send policy would reject, never authentication failures.
        """
        return [
            info
            for info in self.list_all_models()
            if self._model_budget_rejection(info) is None
        ]

    def validate_model_for_budget(self, model_ref: str) -> None:
        """Reject an explicit incompatible choice before any sibling call starts."""
        reason = self._model_budget_rejection(self.get_model_info(model_ref))
        if reason is not None:
            raise ConfigError(reason)

    def _model_budget_rejection(self, info: ModelInfo) -> str | None:
        for price in (info.input_cost_per_mtok, info.output_cost_per_mtok):
            if not math.isfinite(price) or price < 0:
                return f"Invalid pricing for {info.model_ref}"
        for optional_price in (
            info.cached_input_cost_per_mtok,
            info.cache_write_cost_per_mtok,
            info.long_input_multiplier,
            info.long_output_multiplier,
        ):
            if optional_price is not None and (
                not math.isfinite(optional_price) or optional_price < 0
            ):
                return f"Invalid pricing for {info.model_ref}"
        if not self.budget_enabled:
            return None
        if not info.pricing_known and any(
            ledger.cost_limit for ledger in self._budget_ledgers()
        ):
            return f"Budget enforcement requires known pricing for {info.model_ref}"
        if info.provider_id == "perplexity" or "search" in info.model_id.lower():
            return f"Cannot bound native search charges for {info.model_ref}"
        return None

    @property
    def remaining_cost(self) -> float | None:
        available = [
            float(Decimal(str(x.cost_limit)) - x.budget_cost - x.reserved_cost)
            for x in self._budget_ledgers()
            if x.cost_limit
        ]
        return max(0.0, min(available)) if available else None

    @contextmanager
    def research_allocation(
        self, *, weight: int, remaining_weight: int
    ) -> Iterator[None]:
        available = self.remaining_cost
        if available is None:
            yield
            return
        allowance = available * weight / remaining_weight
        if allowance <= 0:
            raise CostLimitExceededError(0, 0)
        with self.usage_scope(child=True, budget=allowance):
            yield

    def completion_reservation(
        self, model_ref: str, messages: list[PromptMessage], requested: int
    ) -> float:
        info = self.get_model_info(model_ref)
        tokens = self.estimate_input_tokens(messages) + 512
        output = self.output_token_limit(model_ref, requested)
        input_rate = info.cold_input_cost_per_mtok
        output_rate = info.output_cost_per_mtok
        if (
            info.long_context_threshold is not None
            and tokens > info.long_context_threshold
        ):
            input_rate *= info.long_input_multiplier
            output_rate *= info.long_output_multiplier
        return (tokens * input_rate + output * output_rate) / 1_000_000

    def response_affordable(
        self, info: ModelInfo, messages: list[PromptMessage]
    ) -> bool:
        available = self.remaining_cost
        if available is None:
            return True
        tokens = self.estimate_input_tokens(messages) + 2048
        output = self.output_token_limit(info.model_ref, 32768)
        input_rate = info.cold_input_cost_per_mtok
        output_rate = info.output_cost_per_mtok
        if (
            info.long_context_threshold is not None
            and tokens > info.long_context_threshold
        ):
            input_rate *= info.long_input_multiplier
            output_rate *= info.long_output_multiplier
        return (tokens * input_rate + output * output_rate) / 1_000_000 <= available

    def research_budget_bounds(self, model_ref: str) -> bool:
        """A zero-price model needs a token budget to bound open-ended research."""
        info = self.get_model_info(model_ref)
        ledgers = self._budget_ledgers()
        return any(ledger.token_limit > 0 for ledger in ledgers) or (
            info.input_cost_per_mtok + info.output_cost_per_mtok > 0
            and any(ledger.cost_limit > 0 for ledger in ledgers)
        )

    def budgeted_native_search(self, model_ref: str) -> bool:
        """True only when the adapter's routing and native search envelope qualify.

        Only a flat fee per grounded prompt can be reserved; a charge per query
        has no ceiling. Never infer this policy from a generic capability or
        proxy URL.
        """
        from duh.providers.google import GoogleProvider

        provider, model_id = self.get_provider(model_ref)
        return (
            isinstance(provider, GoogleProvider)
            and type(provider) is GoogleProvider
            and provider._catalog_pricing_qualified()
            and model_id in GROUNDING_FEE_PER_PROMPT
        )

    def output_token_limit(self, model_ref: str, requested: int) -> int:
        """Effective per-response ceiling shared by prompt guidance and dispatch.

        Remaining run budget can reduce it further during send admission.
        """
        if (
            isinstance(requested, bool)
            or not isinstance(requested, int)
            or requested < 1
        ):
            raise ValueError("max_tokens must be a positive integer")
        info = self.get_model_info(model_ref)
        return min(requested, self._max_output_tokens, info.max_output_tokens)

    def get_model_info(self, model_ref: str) -> ModelInfo:
        """Look up model metadata by ``provider_id:model_id``.

        Raises:
            ModelNotFoundError: If the model_ref is not in the index.
        """
        info = self._model_index.get(model_ref)
        if info is None:
            provider_id, _, model_id = model_ref.partition(":")
            pid = provider_id or "unknown"
            mid = model_id or model_ref
            raise ModelNotFoundError(pid, f"Model not found: {mid}")
        return info

    # ── Routing ──────────────────────────────────────────────────

    def get_provider(
        self, model_ref: str, *, check_rate_limit: bool = True
    ) -> tuple[ModelProvider, str]:
        """Resolve a model_ref to its provider and model_id.

        Also checks provider-level rate limits before returning.

        Returns:
            (provider, model_id) tuple for direct send/stream calls.

        Raises:
            ModelNotFoundError: If the model_ref is not in the index.
            ProviderQuotaExceededError: If the provider's rate limit is exceeded.
        """
        info = self.get_model_info(model_ref)
        if check_rate_limit:
            self.check_provider_rate_limit(info.provider_id)
        provider = self._providers[info.provider_id]
        return provider, info.model_id

    # ── Cost tracking ────────────────────────────────────────────

    @staticmethod
    def _validate_limits(budget: float | None, token_budget: int | None) -> None:
        if budget is not None and (
            isinstance(budget, bool)
            or not isinstance(budget, (int, float))
            or not math.isfinite(budget)
            or budget < 0
        ):
            raise ValueError("Budget must be a finite, non-negative dollar amount")
        if token_budget is not None and (
            isinstance(token_budget, bool)
            or not isinstance(token_budget, int)
            or token_budget < 0
        ):
            raise ValueError("Token budget must be a non-negative integer")

    @staticmethod
    def _minimum_limit(configured: float, requested: float | None) -> float:
        limits = [value for value in (configured, requested) if value and value > 0]
        return min(limits, default=0.0)

    def _budget_ledgers(self) -> list[UsageLedger]:
        ledger = self._run_usage.get()
        ledgers = []
        while ledger is not None:
            ledgers.append(ledger)
            ledger = ledger.parent
        return ledgers or [self._unscoped_usage]

    @property
    def budget_enabled(self) -> bool:
        """Whether this execution has either a monetary or token ceiling."""
        return any(
            ledger.cost_limit or ledger.token_limit for ledger in self._budget_ledgers()
        )

    @staticmethod
    def estimate_input_tokens(
        messages: list[PromptMessage],
        *,
        tools: list[dict[str, object]] | None = None,
        response_format: str | dict[str, object] | None = None,
    ) -> int:
        """Conservatively reserve UTF-8 bytes plus request-format overhead.

        Include tool definitions and structured-output schemas, not just the
        visible question. Actual usage replaces this reservation on success.
        """
        payload = {
            "messages": [m.as_dict() for m in messages],
            "tools": tools,
            "response_format": response_format,
        }
        signatures = sum(len(t.signature or "") for m in messages for t in m.tool_calls)
        return (
            len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
            + signatures
            + (32 * len(messages) + 256)
        )

    async def send(
        self,
        model_ref: str,
        messages: list[PromptMessage],
        *,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        stop_sequences: list[str] | None = None,
        response_format: str | dict[str, object] | None = None,
        tools: list[dict[str, object]] | None = None,
        web_search: bool = False,
    ) -> ModelResponse:
        """Reserve before dispatch, cap output, and settle every model call.

        Reservation updates contain no awaits, so asynchronous siblings cannot
        spend the same allowance. Failed/cancelled calls retain their reservation:
        an upstream provider may already have charged for an incomplete request.
        """
        info = self.get_model_info(model_ref)
        if (
            isinstance(max_tokens, bool)
            or not isinstance(max_tokens, int)
            or max_tokens < 1
        ):
            raise ValueError("max_tokens must be a positive integer")
        reason = self._model_budget_rejection(info)
        if reason is not None:
            raise ConfigError(reason)
        ledgers = self._budget_ledgers()
        bounded = self.budget_enabled
        if bounded and any(
            tool.get("type") not in (None, "function") for tool in tools or []
        ):
            raise ConfigError("Budget enforcement requires locally executed tools")
        # Unsupported native routes retain their generic search tools. Qualified
        # native grounding reserves its entire server-side context and fee.
        web_search = web_search and (
            not bounded or self.budgeted_native_search(model_ref)
        )
        input_tokens = self.estimate_input_tokens(
            messages, tools=tools, response_format=response_format
        )
        output_tokens = self.output_token_limit(model_ref, max_tokens)
        search_reservation = Decimal(0)
        if web_search and bounded:
            input_tokens = max(input_tokens, info.context_window)
            search_reservation = Decimal(str(GROUNDING_FEE_PER_PROMPT[info.model_id]))
        input_rate = Decimal(str(info.cold_input_cost_per_mtok)) / 1_000_000
        output_rate = Decimal(str(info.output_cost_per_mtok)) / 1_000_000
        # Admission assumes a cold cache and the highest possible context tier.
        # A cache hit is a received settlement fact, never a pre-send promise.
        if (
            info.long_context_threshold is not None
            and input_tokens > info.long_context_threshold
        ):
            input_rate *= Decimal(str(info.long_input_multiplier))
            output_rate *= Decimal(str(info.long_output_multiplier))
        input_cost = input_tokens * input_rate + search_reservation
        for ledger in ledgers:
            if ledger.token_limit:
                remaining = ledger.token_limit - (
                    ledger.input_tokens + ledger.output_tokens + ledger.reserved_tokens
                )
                if remaining <= input_tokens:
                    raise TokenLimitExceededError(
                        ledger.token_limit,
                        ledger.token_limit - remaining + input_tokens + 1,
                    )
                output_tokens = min(output_tokens, remaining - input_tokens)
            if ledger.cost_limit:
                remaining_cost = Decimal(str(ledger.cost_limit)) - (
                    ledger.budget_cost + ledger.reserved_cost
                )
                if input_cost > remaining_cost or (
                    output_rate and input_cost + output_rate > remaining_cost
                ):
                    raise CostLimitExceededError(
                        ledger.cost_limit,
                        float(
                            ledger.budget_cost
                            + ledger.reserved_cost
                            + input_cost
                            + output_rate
                        ),
                    )
                if output_rate:
                    output_tokens = min(
                        output_tokens, int((remaining_cost - input_cost) / output_rate)
                    )
        if output_tokens < 1:
            raise ConfigError(f"No output token allowance for {model_ref}")
        reserved_cost = input_cost + output_tokens * output_rate
        reserved_tokens = input_tokens + output_tokens
        provider, model_id = self.get_provider(model_ref)
        call_id = self.record_research_event(
            "admitted",
            {
                "model": model_ref,
                "messages": [m.as_dict() for m in messages],
                "tools": tools,
                "max_tokens": output_tokens,
                "cold_input_token_bound": input_tokens,
                "reserved_usd": float(reserved_cost),
            },
        )
        for ledger in ledgers:
            ledger.reserved_cost += reserved_cost
            ledger.reserved_tokens += reserved_tokens
        self._aggregate_reserved_cost += reserved_cost
        token = budgeted_call.set(bounded)
        try:
            response = await provider.send(
                messages,
                model_id,
                max_tokens=output_tokens,
                temperature=temperature,
                stop_sequences=stop_sequences,
                response_format=response_format,
                tools=tools,
                web_search=web_search,
            )
        except BaseException as exc:
            if call_id is not None:
                cause = exc.__cause__ or exc
                status = getattr(cause, "status_code", getattr(cause, "code", None))
                self.record_research_event(
                    "failed",
                    {
                        "model": model_ref,
                        "error_type": type(exc).__name__,
                        "status_code": status
                        if type(status) is int and 100 <= status <= 599
                        else None,
                        "reservation_retained": True,
                    },
                    call_id,
                )
            raise
        finally:
            budgeted_call.reset(token)
        from dataclasses import asdict

        if call_id is not None:
            sdk = getattr(
                getattr(response.raw_response, "usage", None), "model_dump", None
            )
            self.record_research_event(
                "received",
                {
                    "model": model_ref,
                    "usage": asdict(response.usage),
                    "sdk_usage": sdk(mode="json") if callable(sdk) else None,
                    "content": response.content,
                    "finish_reason": response.finish_reason,
                    "citations": [c.to_wire() for c in response.citations or []],
                    "tool_calls": [asdict(t) for t in response.tool_calls or []],
                },
                call_id,
            )
        exact_cost = self._usage_cost(info, response.usage)
        if bounded and (response.usage.search_cost_usd and not web_search):
            raise ProviderError(
                info.provider_id,
                "Unexpected search charge; budget reservation retained",
            )
        if bounded and web_search and exact_cost > reserved_cost:
            # The observed invoice cannot release a smaller hold. Recording the
            # overrun is still essential; stop before any subsequent dispatch.
            self._record_validated_usage(info, response.usage, exact_cost, ledgers)
            raise ProviderError(
                info.provider_id,
                "Provider exceeded its qualified cost envelope; reservation retained",
            )
        if bounded and response.usage.total_tokens == 0 and not info.is_local:
            raise ProviderError(
                info.provider_id,
                "Missing or invalid usage; budget reservation retained",
            )
        # Validate and compute before releasing anything. No suspension occurs
        # between hold release and actual recording, including parent ledgers.
        for ledger in ledgers:
            ledger.reserved_cost -= reserved_cost
            ledger.reserved_tokens -= reserved_tokens
        self._aggregate_reserved_cost -= reserved_cost
        self._record_validated_usage(info, response.usage, exact_cost, ledgers)
        response.cost_usd = float(exact_cost)
        if call_id is not None:
            self.record_research_event(
                "settled",
                {
                    "model": model_ref,
                    "cost_usd": float(exact_cost),
                    "input_rate_per_million": info.input_cost_per_mtok,
                    "cached_input_rate_per_million": info.cached_input_cost_per_mtok,
                    "cache_write_rate_per_million": info.cache_write_cost_per_mtok,
                    "output_rate_per_million": info.output_cost_per_mtok,
                },
                call_id,
            )
        return response

    async def send_to_cheapest(
        self,
        messages: list[PromptMessage],
        *,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        response_format: str | dict[str, object] | None = None,
    ) -> ModelResponse:
        """Send a helper request to the cheapest model that can answer it.

        Providers retire models without warning duh, so a model that fails is
        skipped for the next cheapest. A missing model says nothing about its
        provider's other models; any other failure skips the whole provider.

        Raises:
            InsufficientModelsError: If no models are available.
            ProviderError: The last failure, if every attempt failed.
        """
        failure: ProviderError | None = None
        attempts = 0
        failed_providers: set[str] = set()
        for info in sorted(
            self.list_selectable_models(), key=lambda m: m.input_cost_per_mtok
        ):
            if info.provider_id in failed_providers:
                continue
            if attempts == _HELPER_ATTEMPTS:
                break
            attempts += 1
            try:
                return await self.send(
                    info.model_ref,
                    messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    response_format=response_format,
                )
            except ProviderError as exc:
                logger.warning("Helper model %s failed: %s", info.model_ref, exc)
                failure = exc
                if not isinstance(exc, ModelNotFoundError):
                    failed_providers.add(info.provider_id)
        if failure is None:
            raise InsufficientModelsError("No models available")
        raise failure

    @contextmanager
    def usage_scope(
        self,
        *,
        child: bool = False,
        budget: float | None = None,
        token_budget: int | None = None,
    ) -> Iterator[UsageLedger]:
        """Isolate a run while retaining its budget across nested operations.

        Child tasks inherit the same ledger. Independent request tasks create
        different ledgers even when they share this provider manager. Nested
        engines/subtasks reuse the current ledger instead of resetting budget.
        ``child=True`` measures a subtask separately while also charging its
        parent ledger and enforcing the outermost run's hard limit.
        """
        self._validate_limits(budget, token_budget)
        existing = self._run_usage.get()
        if existing is not None and not child:
            existing.cost_limit = self._minimum_limit(existing.cost_limit, budget)
            existing.token_limit = int(
                self._minimum_limit(existing.token_limit, token_budget)
            )
            yield existing
            return
        ledger = UsageLedger(
            parent=existing,
            cost_limit=self._minimum_limit(self._cost_hard_limit, budget),
            token_limit=int(self._minimum_limit(self._token_hard_limit, token_budget)),
        )
        token = self._run_usage.set(ledger)
        try:
            yield ledger
        finally:
            self._run_usage.reset(token)

    @property
    def aggregate_usage(self) -> UsageSnapshot:
        """All-time telemetry, which is never used as another run's budget."""
        return UsageSnapshot(
            self._total_input_tokens,
            self._total_output_tokens,
            self._total_cost,
            float(self._aggregate_reserved_cost),
        )

    @property
    def usage_snapshot(self) -> UsageSnapshot:
        """Current run receipt; aggregate telemetry only outside a run."""
        ledger = self._run_usage.get()
        return ledger.snapshot() if ledger is not None else self.aggregate_usage

    @property
    def total_cost(self) -> float:
        """Active scope cost, or cumulative telemetry outside an execution."""
        ledger = self._run_usage.get()
        return ledger.cost_usd if ledger is not None else self._total_cost

    @property
    def total_input_tokens(self) -> int:
        """Active scope input tokens, or cumulative telemetry when unscoped."""
        ledger = self._run_usage.get()
        return ledger.input_tokens if ledger is not None else self._total_input_tokens

    @property
    def total_output_tokens(self) -> int:
        """Active scope output tokens, or cumulative telemetry when unscoped."""
        ledger = self._run_usage.get()
        return ledger.output_tokens if ledger is not None else self._total_output_tokens

    @property
    def cost_by_provider(self) -> dict[str, float]:
        """Active scope cost by provider, or cumulative telemetry when unscoped."""
        ledger = self._run_usage.get()
        return dict(
            ledger.cost_by_provider if ledger is not None else self._cost_by_provider
        )

    def record_usage(self, model_info: ModelInfo, usage: TokenUsage) -> float:
        """Record token usage and accumulate cost.

        Args:
            model_info: Model metadata (contains pricing).
            usage: Token counts from the call.

        Returns:
            The cost of this individual call in USD.

        Raises:
            CostLimitExceededError: If the outer run's cost exceeds its hard
                limit (or cumulative cost for legacy unscoped callers).
        """
        exact_cost = self._usage_cost(model_info, usage)
        return self._record_validated_usage(
            model_info, usage, exact_cost, self._budget_ledgers()
        )

    @staticmethod
    def _usage_cost(model_info: ModelInfo, usage: TokenUsage) -> Decimal:
        try:
            usage.validate()
            # Without qualified category pricing a nonzero cache receipt is not a
            # known invoice.
            if (
                usage.cache_write_tokens
                and model_info.cache_write_cost_per_mtok is None
            ) or (
                usage.cache_read_tokens
                and model_info.cached_input_cost_per_mtok is None
            ):
                raise ValueError("Cache usage has no qualified category pricing")
            full_price_tokens = (
                usage.input_tokens - usage.cache_read_tokens - usage.cache_write_tokens
            )
            if full_price_tokens < 0:
                raise ValueError("Cache usage exceeds the input it is part of")
            input_rate = Decimal(str(model_info.input_cost_per_mtok))
            output_rate = Decimal(str(model_info.output_cost_per_mtok))
            cached_rate = Decimal(str(model_info.cached_input_cost_per_mtok or 0))
            write_rate = Decimal(str(model_info.cache_write_cost_per_mtok or 0))
            if (
                model_info.long_context_threshold is not None
                and usage.input_tokens > model_info.long_context_threshold
            ):
                input_rate *= Decimal(str(model_info.long_input_multiplier))
                cached_rate *= Decimal(str(model_info.long_input_multiplier))
                write_rate *= Decimal(str(model_info.long_input_multiplier))
                output_rate *= Decimal(str(model_info.long_output_multiplier))
            exact_cost = (
                full_price_tokens * input_rate
                + usage.cache_read_tokens * cached_rate
                + usage.cache_write_tokens * write_rate
                + usage.output_tokens * output_rate
            ) / 1_000_000
            exact_cost += Decimal(str(usage.search_cost_usd))
            if (
                not exact_cost.is_finite()
                or exact_cost < 0
                or not math.isfinite(float(exact_cost))
            ):
                raise ValueError("Invalid token cost")
            return exact_cost
        except (AttributeError, ArithmeticError, TypeError, ValueError) as exc:
            raise ProviderError(
                model_info.provider_id,
                "Missing or invalid usage or unpriced cache usage; "
                "budget reservation retained",
            ) from exc

    def _record_validated_usage(
        self,
        model_info: ModelInfo,
        usage: TokenUsage,
        exact_cost: Decimal,
        ledgers: list[UsageLedger],
    ) -> float:
        call_cost = float(exact_cost)

        self._total_cost += call_cost
        self._total_input_tokens += usage.input_tokens
        self._total_output_tokens += usage.output_tokens
        pid = model_info.provider_id
        self._cost_by_provider[pid] = self._cost_by_provider.get(pid, 0.0) + call_cost

        if self._run_usage.get() is not None:
            self._unscoped_usage.cost_usd += call_cost
            self._unscoped_usage.budget_cost += exact_cost
            self._unscoped_usage.input_tokens += usage.input_tokens
            self._unscoped_usage.output_tokens += usage.output_tokens

        for ledger in ledgers:
            ledger.cost_usd += call_cost
            ledger.input_tokens += usage.input_tokens
            ledger.output_tokens += usage.output_tokens
            ledger.cost_by_provider[pid] = (
                ledger.cost_by_provider.get(pid, 0.0) + call_cost
            )
            ledger.budget_cost += exact_cost

        self._check_recorded_limits(ledgers)
        return call_cost

    @staticmethod
    def _check_recorded_limits(ledgers: list[UsageLedger]) -> None:
        # A valid reported invoice is recorded even if it unexpectedly exceeds
        # its admitted bound; stopping must never hide a known charge.
        for ledger in ledgers:
            if (
                ledger.cost_limit
                and ledger.budget_cost + ledger.reserved_cost
                > Decimal(str(ledger.cost_limit))
            ):
                raise CostLimitExceededError(
                    ledger.cost_limit, float(ledger.budget_cost + ledger.reserved_cost)
                )
            tokens = ledger.input_tokens + ledger.output_tokens + ledger.reserved_tokens
            if ledger.token_limit and tokens > ledger.token_limit:
                raise TokenLimitExceededError(ledger.token_limit, tokens)

    def reset_cost(self) -> None:
        """Reset the cost and token accumulators to zero."""
        if (
            self._run_usage.get() is not None
            or self._unscoped_usage.reserved_tokens
            or self._aggregate_reserved_cost
        ):
            raise RuntimeError("Cannot reset usage during an active run")
        self._total_cost = 0.0
        self._total_input_tokens = 0
        self._total_output_tokens = 0
        self._cost_by_provider.clear()
        self._unscoped_usage = UsageLedger(
            cost_limit=self._cost_hard_limit, token_limit=self._token_hard_limit
        )

    # ── Provider rate limiting ───────────────────────────────────

    def set_provider_rate_limit(self, provider_id: str, rpm: int) -> None:
        """Set a per-minute rate limit for a provider.

        Args:
            provider_id: The provider identifier.
            rpm: Requests per minute. 0 = unlimited.
        """
        self._provider_rate_limits[provider_id] = rpm
        if provider_id not in self._provider_requests:
            self._provider_requests[provider_id] = []

    def check_provider_rate_limit(self, provider_id: str) -> None:
        """Check if a provider's rate limit has been exceeded.

        Raises:
            ProviderQuotaExceededError: If the provider's rate limit is exceeded.
        """
        rpm = self._provider_rate_limits.get(provider_id, 0)
        if rpm <= 0:
            return  # unlimited

        now = time.monotonic()
        window = 60.0  # 1 minute

        # Clean old entries
        self._provider_requests.setdefault(provider_id, [])
        self._provider_requests[provider_id] = [
            t for t in self._provider_requests[provider_id] if now - t < window
        ]

        if len(self._provider_requests[provider_id]) >= rpm:
            raise ProviderQuotaExceededError(provider_id, rpm)

        # Record this request
        self._provider_requests[provider_id].append(now)

    def get_provider_rate_limit_remaining(self, provider_id: str) -> int | None:
        """Get remaining requests for a provider in the current window.

        Returns:
            Number of remaining requests, or None if no limit is set.
        """
        rpm = self._provider_rate_limits.get(provider_id, 0)
        if rpm <= 0:
            return None

        now = time.monotonic()
        window = 60.0
        self._provider_requests.setdefault(provider_id, [])
        current = [t for t in self._provider_requests[provider_id] if now - t < window]
        return max(0, rpm - len(current))
