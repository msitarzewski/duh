"""Tests for ProviderManager: registration, discovery, routing, cost tracking."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest

from duh.core.errors import (
    CostLimitExceededError,
    InsufficientModelsError,
    ModelNotFoundError,
    ProviderAuthError,
    ProviderError,
    ProviderOverloadedError,
)
from duh.providers.base import ModelInfo, TokenUsage
from duh.providers.manager import ProviderManager
from tests.fixtures.providers import MockProvider


class TestRunUsageScopes:
    async def test_concurrent_runs_have_independent_budgets_and_child_totals(self):
        import asyncio

        manager = ProviderManager(cost_hard_limit=1.0)
        info = _make_model_info(input_cost=1.0, output_cost=0.0)
        barrier = asyncio.Barrier(2)

        async def run(tokens):
            with manager.usage_scope() as ledger:
                manager.record_usage(info, TokenUsage(tokens, 0))
                await barrier.wait()

                async def child():
                    manager.record_usage(info, TokenUsage(tokens, 0))

                await asyncio.create_task(child())
                assert manager.total_input_tokens == tokens * 2
                return ledger.snapshot()

        first, second = await asyncio.gather(run(100_000), run(300_000))
        assert first.input_tokens == 200_000
        assert second.input_tokens == 600_000
        assert first.cost_usd == pytest.approx(0.2)
        assert second.cost_usd == pytest.approx(0.6)
        assert manager.aggregate_usage.input_tokens == 800_000

    async def test_nested_child_ledgers_keep_parent_budget_and_separate_costs(self):
        import asyncio

        manager = ProviderManager(cost_hard_limit=0.5)
        info = _make_model_info(input_cost=1.0, output_cost=0.0)
        with manager.usage_scope() as parent:
            manager.record_usage(info, TokenUsage(100_000, 0))

            async def child():
                with manager.usage_scope(child=True) as ledger:
                    manager.record_usage(info, TokenUsage(200_000, 0))
                    return ledger.snapshot()

            snapshots = await asyncio.gather(child(), child())
            assert [s.cost_usd for s in snapshots] == pytest.approx([0.2, 0.2])
            assert parent.cost_usd == pytest.approx(0.5)
            with manager.usage_scope(), pytest.raises(CostLimitExceededError):
                manager.record_usage(info, TokenUsage(1, 0))
            with pytest.raises(RuntimeError, match="active run"):
                manager.reset_cost()

        with manager.usage_scope() as next_run:
            assert next_run.cost_usd == 0.0
            manager.record_usage(info, TokenUsage(100_000, 0))
        assert next_run.cost_usd == pytest.approx(0.1)

    async def test_cancelled_scope_restores_context(self):
        import asyncio

        manager = ProviderManager()
        info = _make_model_info(input_cost=1.0)
        started = asyncio.Event()

        async def run():
            with manager.usage_scope():
                manager.record_usage(info, TokenUsage(10, 0))
                started.set()
                await asyncio.Event().wait()

        task = asyncio.create_task(run())
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        with manager.usage_scope() as ledger:
            assert ledger.input_tokens == 0
        assert manager.aggregate_usage.input_tokens == 10


# ── Helpers ──────────────────────────────────────────────────────


def _make_provider(
    provider_id: str = "mock",
    models: dict[str, str] | None = None,
) -> MockProvider:
    """Create a MockProvider with deterministic responses."""
    return MockProvider(
        provider_id=provider_id,
        responses=models or {"model-a": "response a", "model-b": "response b"},
    )


# ── Registration ─────────────────────────────────────────────────


class TestRegistration:
    async def test_register_single_provider(self) -> None:
        mgr = ProviderManager()
        provider = _make_provider("alpha")
        await mgr.register(provider)

        models = mgr.list_all_models()
        assert len(models) == 2
        refs = {m.model_ref for m in models}
        assert refs == {"alpha:model-a", "alpha:model-b"}

    async def test_register_multiple_providers(self) -> None:
        mgr = ProviderManager()
        await mgr.register(_make_provider("alpha"))
        await mgr.register(_make_provider("beta", {"m1": "r1"}))

        models = mgr.list_all_models()
        assert len(models) == 3
        provider_ids = {m.provider_id for m in models}
        assert provider_ids == {"alpha", "beta"}

    async def test_register_duplicate_provider_raises(self) -> None:
        mgr = ProviderManager()
        await mgr.register(_make_provider("alpha"))

        with pytest.raises(ValueError, match="already registered"):
            await mgr.register(_make_provider("alpha"))

    async def test_unregister_removes_provider_and_models(self) -> None:
        mgr = ProviderManager()
        await mgr.register(_make_provider("alpha"))
        await mgr.register(_make_provider("beta", {"m1": "r1"}))

        mgr.unregister("alpha")
        models = mgr.list_all_models()
        assert len(models) == 1
        assert models[0].provider_id == "beta"

    def test_unregister_unknown_provider_raises(self) -> None:
        mgr = ProviderManager()
        with pytest.raises(KeyError, match="not registered"):
            mgr.unregister("nonexistent")


# ── Model Discovery ─────────────────────────────────────────────


class TestModelDiscovery:
    async def test_list_all_models_empty(self) -> None:
        mgr = ProviderManager()
        assert mgr.list_all_models() == []

    async def test_list_all_models_aggregates(self) -> None:
        mgr = ProviderManager()
        await mgr.register(_make_provider("a", {"m1": "r1", "m2": "r2"}))
        await mgr.register(_make_provider("b", {"m3": "r3"}))

        models = mgr.list_all_models()
        assert len(models) == 3
        refs = {m.model_ref for m in models}
        assert refs == {"a:m1", "a:m2", "b:m3"}

    async def test_get_model_info_found(self) -> None:
        mgr = ProviderManager()
        await mgr.register(_make_provider("alpha"))

        info = mgr.get_model_info("alpha:model-a")
        assert isinstance(info, ModelInfo)
        assert info.provider_id == "alpha"
        assert info.model_id == "model-a"

    async def test_get_model_info_unknown_ref_raises(self) -> None:
        mgr = ProviderManager()
        await mgr.register(_make_provider("alpha"))

        with pytest.raises(ModelNotFoundError, match="no-such-model"):
            mgr.get_model_info("alpha:no-such-model")

    async def test_get_model_info_unknown_provider_raises(self) -> None:
        mgr = ProviderManager()
        with pytest.raises(ModelNotFoundError):
            mgr.get_model_info("nope:model-a")

    async def test_get_model_info_malformed_ref_raises(self) -> None:
        mgr = ProviderManager()
        with pytest.raises(ModelNotFoundError):
            mgr.get_model_info("no-colon-here")


# ── Routing ──────────────────────────────────────────────────────


class TestRouting:
    async def test_get_provider_returns_tuple(self) -> None:
        mgr = ProviderManager()
        provider = _make_provider("alpha")
        await mgr.register(provider)

        resolved_provider, model_id = mgr.get_provider("alpha:model-a")
        assert resolved_provider is provider
        assert model_id == "model-a"

    async def test_get_provider_unknown_ref_raises(self) -> None:
        mgr = ProviderManager()
        with pytest.raises(ModelNotFoundError):
            mgr.get_provider("unknown:model")

    async def test_routing_after_unregister_raises(self) -> None:
        mgr = ProviderManager()
        await mgr.register(_make_provider("alpha"))
        mgr.unregister("alpha")

        with pytest.raises(ModelNotFoundError):
            mgr.get_provider("alpha:model-a")


# ── Cost Tracking ────────────────────────────────────────────────


def _make_model_info(
    provider_id: str = "test",
    model_id: str = "model",
    input_cost: float = 3.0,
    output_cost: float = 15.0,
) -> ModelInfo:
    """Create a ModelInfo with specified pricing."""
    from duh.providers.base import ModelCapability

    return ModelInfo(
        provider_id=provider_id,
        model_id=model_id,
        display_name=f"Test {model_id}",
        capabilities=ModelCapability.TEXT,
        context_window=200_000,
        max_output_tokens=4096,
        input_cost_per_mtok=input_cost,
        output_cost_per_mtok=output_cost,
    )


class TestCostTracking:
    def test_initial_cost_is_zero(self) -> None:
        mgr = ProviderManager()
        assert mgr.total_cost == 0.0
        assert mgr.cost_by_provider == {}

    def test_record_usage_computes_cost(self) -> None:
        mgr = ProviderManager()
        info = _make_model_info(input_cost=3.0, output_cost=15.0)
        usage = TokenUsage(input_tokens=1_000_000, output_tokens=100_000)

        call_cost = mgr.record_usage(info, usage)
        # 1M * $3/M + 100K * $15/M = $3 + $1.5 = $4.5
        assert call_cost == pytest.approx(4.5)
        assert mgr.total_cost == pytest.approx(4.5)

    def test_record_usage_accumulates(self) -> None:
        mgr = ProviderManager()
        info = _make_model_info(input_cost=1.0, output_cost=1.0)
        usage = TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)

        mgr.record_usage(info, usage)  # $2.0
        mgr.record_usage(info, usage)  # $2.0
        assert mgr.total_cost == pytest.approx(4.0)

    def test_record_usage_accumulates_token_counts(self) -> None:
        mgr = ProviderManager()
        info = _make_model_info(input_cost=1.0, output_cost=1.0)

        mgr.record_usage(info, TokenUsage(input_tokens=1000, output_tokens=500))
        mgr.record_usage(info, TokenUsage(input_tokens=200, output_tokens=300))

        assert mgr.total_input_tokens == 1200
        assert mgr.total_output_tokens == 800

    def test_reset_cost_clears_token_counts(self) -> None:
        mgr = ProviderManager()
        info = _make_model_info(input_cost=1.0, output_cost=1.0)
        mgr.record_usage(info, TokenUsage(input_tokens=1000, output_tokens=500))

        mgr.reset_cost()

        assert mgr.total_input_tokens == 0
        assert mgr.total_output_tokens == 0
        assert mgr.total_cost == 0.0

    def test_cost_by_provider_tracks_separately(self) -> None:
        mgr = ProviderManager()
        info_a = _make_model_info(provider_id="alpha", input_cost=1.0, output_cost=1.0)
        info_b = _make_model_info(provider_id="beta", input_cost=2.0, output_cost=2.0)
        usage = TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)

        mgr.record_usage(info_a, usage)  # alpha: $2
        mgr.record_usage(info_b, usage)  # beta: $4
        mgr.record_usage(info_a, usage)  # alpha: $2 more

        assert mgr.cost_by_provider["alpha"] == pytest.approx(4.0)
        assert mgr.cost_by_provider["beta"] == pytest.approx(4.0)
        assert mgr.total_cost == pytest.approx(8.0)

    def test_cost_by_provider_returns_copy(self) -> None:
        mgr = ProviderManager()
        info = _make_model_info()
        usage = TokenUsage(input_tokens=1_000, output_tokens=1_000)
        mgr.record_usage(info, usage)

        costs = mgr.cost_by_provider
        costs["test"] = 999.0
        assert mgr.cost_by_provider["test"] != 999.0

    def test_record_usage_zero_cost_for_local(self) -> None:
        mgr = ProviderManager()
        info = _make_model_info(input_cost=0.0, output_cost=0.0)
        usage = TokenUsage(input_tokens=1_000_000, output_tokens=500_000)

        call_cost = mgr.record_usage(info, usage)
        assert call_cost == 0.0
        assert mgr.total_cost == 0.0

    def test_hard_limit_raises_when_exceeded(self) -> None:
        mgr = ProviderManager(cost_hard_limit=5.0)
        info = _make_model_info(input_cost=3.0, output_cost=15.0)
        usage = TokenUsage(input_tokens=1_000_000, output_tokens=100_000)

        # First call: $4.5 — within limit
        mgr.record_usage(info, usage)
        assert mgr.total_cost == pytest.approx(4.5)

        # Second call: $4.5 more = $9.0 total — over $5 limit
        with pytest.raises(CostLimitExceededError, match=r"5\.00") as exc_info:
            mgr.record_usage(info, usage)

        assert exc_info.value.limit == 5.0
        assert exc_info.value.current == pytest.approx(9.0)

    def test_no_hard_limit_when_zero(self) -> None:
        mgr = ProviderManager(cost_hard_limit=0.0)
        info = _make_model_info(input_cost=100.0, output_cost=100.0)
        usage = TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)

        # Should not raise even with huge cost
        mgr.record_usage(info, usage)
        assert mgr.total_cost == pytest.approx(200.0)

    def test_reset_cost_clears_all(self) -> None:
        mgr = ProviderManager()
        info = _make_model_info()
        usage = TokenUsage(input_tokens=1_000_000, output_tokens=1_000_000)
        mgr.record_usage(info, usage)
        assert mgr.total_cost > 0

        mgr.reset_cost()
        assert mgr.total_cost == 0.0
        assert mgr.cost_by_provider == {}

    def test_reset_cost_allows_spending_again(self) -> None:
        mgr = ProviderManager(cost_hard_limit=5.0)
        info = _make_model_info(input_cost=3.0, output_cost=15.0)
        usage = TokenUsage(input_tokens=1_000_000, output_tokens=100_000)

        mgr.record_usage(info, usage)  # $4.5
        mgr.reset_cost()

        # After reset, same call should succeed (under limit again)
        call_cost = mgr.record_usage(info, usage)
        assert call_cost == pytest.approx(4.5)
        assert mgr.total_cost == pytest.approx(4.5)


# ── Integration: Register + Route + Cost ─────────────────────────


class TestEndToEnd:
    async def test_register_route_and_track_cost(self) -> None:
        mgr = ProviderManager(cost_hard_limit=1.0)
        provider = _make_provider("alpha")
        await mgr.register(provider)

        # Route to provider
        p, model_id = mgr.get_provider("alpha:model-a")
        assert p is provider
        assert model_id == "model-a"

        # Get model info for cost tracking
        info = mgr.get_model_info("alpha:model-a")
        assert info.provider_id == "alpha"

        # Mock provider has 0.0 pricing, so no cost limit hit
        usage = TokenUsage(input_tokens=1000, output_tokens=500)
        cost = mgr.record_usage(info, usage)
        assert cost == 0.0


class TestBudgetAdmission:
    async def test_caps_output_and_settles_actual_usage(self):
        from duh.providers.base import PromptMessage

        pm = ProviderManager(cost_hard_limit=0.01, max_output_tokens=20)
        provider = MockProvider(
            responses={"m": "answer"}, input_cost=1, output_cost=1000
        )
        await pm.register(provider)
        messages = [PromptMessage("user", "Question")]
        with pm.usage_scope() as ledger:
            await pm.send("mock:m", messages, max_tokens=1000)
            sent = provider.call_log[0]["max_tokens"]
            assert 0 < sent < 20
            assert pm.total_cost == pytest.approx(0.0011)
            assert ledger.reserved_cost == 0
            assert ledger.reserved_tokens == 0
            await pm.send("mock:m", messages, max_tokens=1000)
            assert provider.call_log[1]["max_tokens"] < sent

    async def test_unaffordable_input_never_dispatches(self):
        from duh.providers.base import PromptMessage

        pm = ProviderManager(cost_hard_limit=0.00001)
        provider = MockProvider(responses={"m": "answer"}, input_cost=1)
        await pm.register(provider)
        with pytest.raises(CostLimitExceededError):
            await pm.send("mock:m", [PromptMessage("user", "Large question" * 100)])
        assert not provider.call_log
        assert pm.total_cost == 0

    async def test_token_cap_counts_input_and_output(self):
        from duh.core.errors import TokenLimitExceededError
        from duh.providers.base import PromptMessage

        messages = [PromptMessage("user", "Question")]
        bound = ProviderManager.estimate_input_tokens(messages)
        pm = ProviderManager(token_hard_limit=bound + 10)
        provider = _make_provider(models={"m": "answer"})
        await pm.register(provider)
        with pm.usage_scope():
            await pm.send("mock:m", messages, max_tokens=100)
            assert provider.call_log[0]["max_tokens"] == 10
            with pytest.raises(TokenLimitExceededError):
                await pm.send("mock:m", messages)
        assert len(provider.call_log) == 1

    async def test_parallel_calls_cannot_reserve_the_same_dollars(self):
        import asyncio

        from duh.providers.base import PromptMessage

        pm = ProviderManager(cost_hard_limit=1)
        provider = MockProvider(responses={"m": "answer"}, output_cost=1_000_000)
        await pm.register(provider)
        original = provider.send
        started = asyncio.Event()
        finish = asyncio.Event()

        async def delayed(*args, **kwargs):
            started.set()
            await finish.wait()
            return await original(*args, **kwargs)

        provider.send = delayed
        with pm.usage_scope() as ledger:
            first = asyncio.create_task(pm.send("mock:m", [PromptMessage("user", "Q")]))
            await started.wait()
            try:
                with pytest.raises(CostLimitExceededError):
                    await pm.send("mock:m", [PromptMessage("user", "Q")])
            finally:
                finish.set()
                await first
            assert pm.total_cost == 1
            assert ledger.reserved_cost == 0
        assert len(provider.call_log) == 1

    @pytest.mark.parametrize("cancel", [False, True])
    async def test_uncertain_failed_calls_keep_reservations(self, cancel, tmp_path):
        import asyncio

        from duh.providers.base import PromptMessage

        pm = ProviderManager(
            cost_hard_limit=1, receipt_directory=str(tmp_path / "receipts")
        )
        provider = MockProvider(responses={"m": "answer"}, output_cost=1_000_000)
        await pm.register(provider)
        started = asyncio.Event()

        async def fail(*args, **kwargs):
            started.set()
            if cancel:
                await asyncio.Event().wait()
            raise RuntimeError("Provider disconnected")

        provider.send = fail
        with pm.usage_scope() as ledger:
            task = asyncio.create_task(pm.send("mock:m", [PromptMessage("user", "Q")]))
            await started.wait()
            if cancel:
                task.cancel()
            with pytest.raises(asyncio.CancelledError if cancel else RuntimeError):
                await task
            with pytest.raises(CostLimitExceededError):
                await pm.send("mock:m", [PromptMessage("user", "Q")])
            assert ledger.reserved_cost == 1
            assert pm.total_cost == 0  # Unknown charges are not invented telemetry.
        import json

        files = list((tmp_path / "receipts").glob("*-failed.json"))
        assert len(files) == 1
        receipt = json.loads(files[0].read_text())
        assert receipt["reservation_retained"] is True
        assert receipt["error_type"] == ("CancelledError" if cancel else "RuntimeError")
        assert "Provider disconnected" not in files[0].read_text()

    async def test_nested_scopes_keep_spend_and_cannot_loosen_caps(self):
        pm = ProviderManager(cost_hard_limit=5, token_hard_limit=1000)
        info = _make_model_info(input_cost=1, output_cost=0)
        with pm.usage_scope(budget=2, token_budget=500) as outer:
            pm.record_usage(info, TokenUsage(100, 0))
            with pm.usage_scope(budget=100, token_budget=10000) as nested:
                assert nested is outer
                assert pm.total_input_tokens == 100
                assert nested.cost_limit == 2
                assert nested.token_limit == 500
            with pm.usage_scope(child=True):
                pm.record_usage(info, TokenUsage(100, 0))
            assert pm.total_input_tokens == 200

    def test_estimate_includes_unicode_tools_and_schemas(self):
        from duh.providers.base import PromptMessage

        messages = [PromptMessage("user", "日本語")]
        plain = ProviderManager.estimate_input_tokens(messages)
        rich = ProviderManager.estimate_input_tokens(
            messages,
            tools=[{"name": "search", "description": "D" * 500}],
            response_format={"type": "object", "description": "S" * 500},
        )
        assert rich > plain + 1000

    @pytest.mark.parametrize("budget", [-1, float("nan"), float("inf"), True])
    def test_rejects_invalid_budgets(self, budget):
        with pytest.raises(ValueError):
            ProviderManager(cost_hard_limit=budget)

    async def test_unknown_pricing_rejected_before_dispatch(self):
        from dataclasses import replace

        from duh.core.errors import ConfigError
        from duh.providers.base import PromptMessage

        pm = ProviderManager(cost_hard_limit=5)
        provider = _make_provider(models={"m": "answer"})
        await pm.register(provider)
        pm._model_index["mock:m"] = replace(
            pm.get_model_info("mock:m"), pricing_known=False
        )
        with pytest.raises(ConfigError, match="known pricing"):
            await pm.send("mock:m", [PromptMessage("user", "Q")])
        assert not provider.call_log


@pytest.mark.parametrize(
    "field",
    ["input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"],
)
@pytest.mark.parametrize("value", [True, -1, 1.5, float("nan"), float("inf")])
async def test_invalid_usage_keeps_the_paid_call_reservation(monkeypatch, field, value):
    from dataclasses import replace

    from duh.core.errors import ProviderError
    from duh.providers.base import PromptMessage

    manager = ProviderManager(cost_hard_limit=1)
    provider = MockProvider(responses={"m": "answer"}, input_cost=1, output_cost=1)
    await manager.register(provider)
    original = provider.send

    async def malformed(*args, **kwargs):
        response = await original(*args, **kwargs)
        return replace(response, usage=replace(response.usage, **{field: value}))

    monkeypatch.setattr(provider, "send", malformed)
    with manager.usage_scope() as ledger:
        with pytest.raises(ProviderError, match="reservation retained"):
            await manager.send(
                "mock:m", [PromptMessage("user", "Synthetic audit")], max_tokens=10
            )
        assert ledger.reserved_cost > 0
        assert ledger.reserved_tokens > 0
        assert ledger.cost_usd == 0
        receipt = manager.usage_snapshot
        assert receipt.cost_usd == 0
        assert receipt.uncertain_cost_usd == float(ledger.reserved_cost)
        assert receipt.exposure_cost_usd == receipt.uncertain_cost_usd
        assert receipt.usage_final is False
    assert manager.aggregate_usage.uncertain_cost_usd > 0
    with pytest.raises(RuntimeError):
        manager.reset_cost()


@pytest.mark.parametrize("field", ["cache_read_tokens", "cache_write_tokens"])
async def test_unpriced_cache_receipt_retains_original_exposure(monkeypatch, field):
    from dataclasses import replace

    from duh.core.errors import ProviderError
    from duh.providers.base import PromptMessage

    manager = ProviderManager(cost_hard_limit=1)
    provider = MockProvider(responses={"m": "answer"}, input_cost=1)
    await manager.register(provider)
    original = provider.send

    async def cached(*args, **kwargs):
        response = await original(*args, **kwargs)
        return replace(response, usage=replace(response.usage, **{field: 10}))

    monkeypatch.setattr(provider, "send", cached)
    with manager.usage_scope() as ledger:
        with pytest.raises(ProviderError, match="unpriced cache"):
            await manager.send("mock:m", [PromptMessage("user", "Q")])
        assert ledger.reserved_cost > 0
        assert manager.total_cost == 0


def test_legacy_usage_snapshot_constructor_keeps_known_cost_and_final_receipt():
    from duh.providers.manager import UsageSnapshot

    snapshot = UsageSnapshot(10, 2, 0.1)
    assert snapshot.to_wire() == {
        "input_tokens": 10,
        "output_tokens": 2,
        "cost_usd": 0.1,
        "uncertain_cost_usd": 0.0,
        "exposure_cost_usd": 0.1,
        "usage_final": True,
    }


async def test_selectable_catalog_matches_dispatch_and_preserves_discovery():
    from dataclasses import replace

    from duh.core.errors import ConfigError
    from duh.providers.base import PromptMessage

    pm = ProviderManager()
    await pm.register(MockProvider(provider_id="safe", responses={"plain": "fixture"}))
    await pm.register(
        MockProvider(provider_id="perplexity", responses={"sonar": "fixture"})
    )
    await pm.register(
        MockProvider(provider_id="unpriced", responses={"plain": "fixture"})
    )
    pm._model_index["unpriced:plain"] = replace(
        pm._model_index["unpriced:plain"], pricing_known=False, is_local=False
    )
    assert len(pm.list_selectable_models()) == 3
    with pm.usage_scope(budget=1):
        assert [m.model_ref for m in pm.list_selectable_models()] == ["safe:plain"]
        assert len(pm.list_all_models()) == 3
        for ref in ["perplexity:sonar", "unpriced:plain"]:
            with pytest.raises(ConfigError):
                await pm.send(
                    ref,
                    [PromptMessage(role="user", content="offline eligibility check")],
                )
    with pm.usage_scope(token_budget=1000):
        assert {m.model_ref for m in pm.list_selectable_models()} == {
            "safe:plain",
            "unpriced:plain",
        }
    assert len(pm.list_selectable_models()) == 3


@pytest.fixture
def flat_grounding_fee(monkeypatch):
    """Give one Gemini model a flat grounding fee, the only kind that qualifies."""
    from duh.providers.catalog import GROUNDING_FEE_PER_PROMPT

    monkeypatch.setitem(GROUNDING_FEE_PER_PROMPT, "gemini-3.5-flash-lite", 0.035)


async def test_native_grounding_reserves_injected_context_and_search_fee(
    flat_grounding_fee,
):
    from unittest.mock import MagicMock

    from duh.providers.base import PromptMessage
    from duh.providers.google import GoogleProvider
    from tests.unit.test_providers_google import _make_client, _make_response

    response = _make_response(prompt_tokens=1000, candidate_tokens=100)
    response.candidates[0].grounding_metadata.web_search_queries = ["primary evidence"]
    web = MagicMock(uri="https://example.org/evidence", title="Evidence")
    response.candidates[0].grounding_metadata.grounding_chunks = [MagicMock(web=web)]
    client = _make_client(response)
    provider = GoogleProvider(client=client)
    manager = ProviderManager(cost_hard_limit=5)
    await manager.register(provider)
    original = client.aio.models.generate_content

    async def check_reservation(**kwargs):
        receipt = manager.usage_snapshot
        assert receipt.uncertain_cost_usd >= 0.035 + 1_048_576 * 0.30 / 1_000_000
        assert kwargs["config"].tools[0].google_search is not None
        return await original(**kwargs)

    client.aio.models.generate_content = check_reservation
    with manager.usage_scope() as ledger:
        result = await manager.send(
            "google:gemini-3.5-flash-lite",
            [PromptMessage("user", "Research")],
            web_search=True,
            max_tokens=1024,
        )
        assert result.usage.search_cost_usd == pytest.approx(0.035)
        assert ledger.cost_usd == pytest.approx(0.03555)
        assert ledger.reserved_cost == 0
        assert ledger.snapshot().usage_final
        assert result.citations[0].url == "https://example.org/evidence"


async def test_native_search_cannot_dispatch_with_only_token_price_allowance(
    flat_grounding_fee,
):
    from duh.providers.base import PromptMessage
    from duh.providers.google import GoogleProvider
    from tests.unit.test_providers_google import _make_client

    client = _make_client()
    manager = ProviderManager(cost_hard_limit=0.03)
    await manager.register(GoogleProvider(client=client))
    with pytest.raises(CostLimitExceededError):
        await manager.send(
            "google:gemini-3.5-flash-lite",
            [PromptMessage("user", "Research")],
            web_search=True,
        )
    client.aio.models.generate_content.assert_not_called()


async def test_failed_native_search_keeps_context_and_fee_reserved(
    flat_grounding_fee,
):
    from duh.core.errors import ProviderTimeoutError
    from duh.providers.base import PromptMessage
    from duh.providers.google import GoogleProvider
    from tests.unit.test_providers_google import _make_client

    client = _make_client()
    client.aio.models.generate_content.side_effect = ProviderTimeoutError(
        "google", "disconnected"
    )
    manager = ProviderManager(cost_hard_limit=5)
    await manager.register(GoogleProvider(client=client))
    with manager.usage_scope() as ledger:
        with pytest.raises(ProviderTimeoutError):
            await manager.send(
                "google:gemini-3.5-flash-lite",
                [PromptMessage("user", "Research")],
                web_search=True,
            )
        assert ledger.snapshot().uncertain_cost_usd > 0.035
        assert not ledger.snapshot().usage_final


async def test_per_query_grounding_stays_out_of_budgeted_runs():
    from duh.providers.base import PromptMessage
    from duh.providers.google import GoogleProvider
    from tests.unit.test_providers_google import _make_client

    client = _make_client()
    manager = ProviderManager(cost_hard_limit=5)
    await manager.register(GoogleProvider(client=client))
    assert not any(
        manager.budgeted_native_search(m.model_ref) for m in manager.list_all_models()
    )
    with manager.usage_scope() as ledger:
        result = await manager.send(
            "google:gemini-3.5-flash-lite",
            [PromptMessage("user", "Research")],
            web_search=True,
            max_tokens=64,
        )
        # A bounded call dispatches without native grounding
        # and reserves no search fee.
        config = client.aio.models.generate_content.call_args.kwargs["config"]
        assert not any(tool.google_search for tool in config.tools or [])
        assert result.usage.search_cost_usd == 0
        assert ledger.cost_usd < 0.035


async def test_cached_usage_settles_only_reported_cached_tokens_and_keeps_receipt(
    tmp_path,
):
    import json

    from openai.types.completion_usage import CompletionUsage, PromptTokensDetails

    from duh.providers.base import PromptMessage
    from duh.providers.openai import OpenAIProvider
    from tests.unit.test_providers_openai import _make_client, _make_response

    response = _make_response()
    response.usage = CompletionUsage(
        prompt_tokens=10000,
        completion_tokens=1000,
        total_tokens=11000,
        prompt_tokens_details=PromptTokensDetails(cached_tokens=9000),
    )
    manager = ProviderManager(
        cost_hard_limit=5, receipt_directory=str(tmp_path / "receipts")
    )
    client = _make_client(response)
    await manager.register(OpenAIProvider(client=client))
    with manager.usage_scope() as ledger:
        await manager.send(
            "openai:gpt-5.5",
            [PromptMessage("user", "evidence " * 5000)],
            max_tokens=2000,
        )
        assert ledger.cost_usd == pytest.approx(0.0395)
        assert ledger.reserved_cost == 0
    received = list((tmp_path / "receipts").glob("*-received.json"))
    assert len(received) == 1
    record = json.loads(received[0].read_text())
    assert record["usage"]["cache_read_tokens"] == 9000
    assert record["sdk_usage"]["prompt_tokens_details"]["cached_tokens"] == 9000
    assert received[0].stat().st_mode & 0o777 == 0o600
    assert "prompt_cache_key" in client.chat.completions.create.call_args.kwargs


def test_long_context_cache_tier_and_invalid_cached_counter():
    from duh.core.errors import ProviderError
    from duh.providers.base import ModelCapability, ModelInfo

    info = ModelInfo(
        "openai",
        "gpt-5.5",
        "fixture",
        ModelCapability.TEXT,
        1_050_000,
        128000,
        5,
        30,
        cached_input_cost_per_mtok=0.5,
        long_context_threshold=272000,
        long_input_multiplier=2,
        long_output_multiplier=1.5,
    )
    cost = ProviderManager._usage_cost(
        info, TokenUsage(272001, 1000, cache_read_tokens=272000)
    )
    assert float(cost) == pytest.approx(0.31701)
    with pytest.raises(ProviderError):
        ProviderManager._usage_cost(info, TokenUsage(10, 1, cache_read_tokens=11))
    with pytest.raises(ProviderError):
        ProviderManager._usage_cost(info, TokenUsage(10, 1, cache_write_tokens=1))


async def test_cold_cache_long_context_admission_never_presumes_discount():
    from duh.providers.base import PromptMessage
    from duh.providers.openai import OpenAIProvider
    from tests.unit.test_providers_openai import _make_client

    manager = ProviderManager(cost_hard_limit=3)
    client = _make_client()
    await manager.register(OpenAIProvider(client=client))
    with pytest.raises(CostLimitExceededError):
        await manager.send("openai:gpt-5.5", [PromptMessage("user", "x" * 300000)])
    client.chat.completions.create.assert_not_called()


async def test_cache_writes_settle_at_their_own_price():
    """GPT-6 bills most of a first prompt as a cache write."""
    from duh.providers.openai import OpenAIProvider
    from tests.unit.test_providers_openai import _make_client

    provider = OpenAIProvider(client=_make_client())
    terra = provider._resolve_model_info("gpt-6.1-terra")
    usage = TokenUsage(10_000, 1000, cache_read_tokens=2000, cache_write_tokens=7000)
    # 1,000 at $1.00, 2,000 at $0.05, 7,000 at $1.25 and 1,000 out at $5.00.
    assert float(ProviderManager._usage_cost(terra, usage)) == pytest.approx(0.01485)
    # Past 272K tokens, input doubles and output is half as much again.
    large = TokenUsage(300_000, 1000, cache_write_tokens=300_000)
    assert float(ProviderManager._usage_cost(terra, large)) == pytest.approx(0.7575)
    with pytest.raises(ProviderError, match="cache usage"):
        ProviderManager._usage_cost(
            terra, TokenUsage(10, 1, cache_read_tokens=6, cache_write_tokens=5)
        )


async def test_budget_reserves_the_price_of_a_cache_write():
    """A hold at the plain input price could be smaller than the bill."""
    from duh.providers.base import PromptMessage
    from duh.providers.openai import OpenAIProvider
    from tests.unit.test_providers_openai import _make_client

    client = _make_client()
    client.base_url = "https://api.openai.com/v1/"
    client.with_options.return_value = client
    manager = ProviderManager(cost_hard_limit=5)
    await manager.register(OpenAIProvider(client=client))
    held = []
    original = client.chat.completions.create

    async def record_hold(**kwargs):
        held.append(manager.usage_snapshot.uncertain_cost_usd)
        return await original(**kwargs)

    client.chat.completions.create = record_hold
    message = [PromptMessage("user", "word " * 50_000)]
    tokens = manager.estimate_input_tokens(message)
    with manager.usage_scope():
        await manager.send("openai:gpt-6.1-terra", message, max_tokens=1000)
    assert held == [pytest.approx((tokens * 1.25 + 1000 * 5.00) / 1_000_000)]


async def test_long_prompts_cost_more_on_haiku():
    from unittest.mock import MagicMock

    from duh.providers.anthropic import AnthropicProvider

    provider = AnthropicProvider(client=MagicMock())
    haiku = provider._resolve_model_info("claude-haiku-5-5")
    cost = ProviderManager._usage_cost
    assert float(cost(haiku, TokenUsage(100_000, 1000))) == pytest.approx(0.0105)
    assert float(cost(haiku, TokenUsage(100_001, 1000))) == pytest.approx(0.0525005)


class TestSendToCheapest:
    """Helper calls survive a model being retired."""

    async def _manager(self, *providers):
        manager = ProviderManager()
        for provider_id, cost, models in providers:
            provider = MockProvider(
                provider_id, dict.fromkeys(models, "ok"), input_cost=cost
            )
            await manager.register(provider)
        return manager

    def _fail(self, monkeypatch, manager, failures):
        """Make some models fail, and record every model that was tried."""
        tried = []
        real = manager.send

        async def send(model_ref, *args, **kwargs):
            tried.append(model_ref)
            for prefix, error in failures.items():
                if model_ref.startswith(prefix):
                    raise error("p", "boom")
            return await real(model_ref, *args, **kwargs)

        monkeypatch.setattr(manager, "send", send)
        return tried

    async def test_missing_model_moves_to_the_next_cheapest(self, monkeypatch):
        manager = await self._manager(("b", 2.0, ["m"]), ("a", 1.0, ["old", "new"]))
        tried = self._fail(monkeypatch, manager, {"a:old": ModelNotFoundError})
        response = await manager.send_to_cheapest([])
        assert response.model_info.model_ref == "a:new"
        assert tried == ["a:old", "a:new"]

    @pytest.mark.parametrize("error", [ProviderAuthError, ProviderOverloadedError])
    async def test_other_failures_skip_the_whole_provider(self, monkeypatch, error):
        manager = await self._manager(("b", 2.0, ["m"]), ("a", 1.0, ["x", "y"]))
        tried = self._fail(monkeypatch, manager, {"a:": error})
        response = await manager.send_to_cheapest([])
        assert response.model_info.model_ref == "b:m"
        assert tried == ["a:x", "b:m"]

    async def test_gives_up_after_three_models(self, monkeypatch):
        manager = await self._manager(("a", 1.0, ["1", "2", "3", "4"]))
        tried = self._fail(monkeypatch, manager, {"a:": ModelNotFoundError})
        with pytest.raises(ModelNotFoundError):
            await manager.send_to_cheapest([])
        assert tried == ["a:1", "a:2", "a:3"]

    async def test_budget_errors_are_not_retried(self, monkeypatch):
        manager = await self._manager(("a", 1.0, ["1", "2"]))
        send = AsyncMock(side_effect=CostLimitExceededError(1, 2))
        monkeypatch.setattr(manager, "send", send)
        with pytest.raises(CostLimitExceededError):
            await manager.send_to_cheapest([])
        assert send.await_count == 1

    async def test_no_models(self):
        with pytest.raises(InsufficientModelsError):
            await ProviderManager().send_to_cheapest([])


async def test_default_debaters_only_change_on_purpose():
    """The priciest models debate by default, so a new entry can raise costs."""
    from unittest.mock import MagicMock

    from duh.consensus.handlers import select_challengers, select_proposer
    from duh.providers.anthropic import AnthropicProvider
    from duh.providers.google import GoogleProvider
    from duh.providers.mistral import MistralProvider
    from duh.providers.openai import OpenAIProvider
    from duh.providers.perplexity import PerplexityProvider

    manager = ProviderManager()
    for provider in (
        AnthropicProvider,
        OpenAIProvider,
        GoogleProvider,
        MistralProvider,
        PerplexityProvider,
    ):
        await manager.register(provider(client=MagicMock()))
    proposer = select_proposer(manager)
    assert proposer == "openai:gpt-5.5"
    assert select_challengers(manager, proposer, count=4) == [
        "anthropic:claude-opus-4-8",
        "perplexity:sonar-pro",
        "google:gemini-3.1-pro-preview",
        "mistral:mistral-medium-latest",
    ]
