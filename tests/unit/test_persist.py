"""Tests for incremental consensus persistence (duh.memory.persist)."""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from duh.config.schema import DuhConfig
from duh.consensus import handlers
from duh.consensus.engine import (
    Completed,
    ContributionUsage,
    EngineOptions,
    RoundCommitted,
)
from duh.consensus.machine import ChallengeResult, RoundResult
from duh.memory.models import Base
from duh.memory.persist import (
    IncrementalPersister,
    persist_consensus,
    run_persisted_consensus,
)
from duh.memory.repository import MemoryRepository, thread_usage
from duh.providers.manager import ProviderManager
from tests.fixtures.providers import MockProvider


async def _make_factory() -> async_sessionmaker:
    engine = create_async_engine("sqlite+aiosqlite://")

    @event.listens_for(engine.sync_engine, "connect")
    def _fks(dbapi_conn, _record):  # type: ignore[no-untyped-def]
        cur = dbapi_conn.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)


def _round(n: int = 1) -> RoundResult:
    return RoundResult(
        round_number=n,
        proposal=f"Proposal {n}",
        proposal_model="anthropic:claude-opus-4-8",
        challenges=(
            ChallengeResult(
                model_ref="openai:gpt-5.5",
                content=f"Challenge {n}",
                citations=({"url": "https://ex.com", "title": "Ex"},),
            ),
        ),
        revision=f"Revision {n}",
        decision=f"Decision {n}",
        confidence=0.8,
        rigor=0.7,
        dissent="Some dissent",
        proposal_citations=({"url": "https://p.com", "title": "P"},),
        revision_citations=(),
    )


class TestIncrementalPersister:
    async def test_start_creates_active_thread(self) -> None:
        factory = await _make_factory()
        p = IncrementalPersister(factory, "Q?")
        tid = await p.start()
        assert tid
        async with factory() as session:
            thread = await MemoryRepository(session).get_thread(tid)
            assert thread is not None
            assert thread.status == "active"

    async def test_round_visible_before_finalize(self) -> None:
        """A persisted round is durable even if finalize never runs (crash)."""
        factory = await _make_factory()
        p = IncrementalPersister(factory, "Q?")
        tid = await p.start()
        await p.persist_round(_round(1))
        # Simulate a crash here — no finalize.
        async with factory() as session:
            thread = await MemoryRepository(session).get_thread(tid)
            assert thread is not None
            assert thread.status == "active"  # not yet complete
            assert len(thread.turns) == 1
            turn = thread.turns[0]
            roles = sorted(c.role for c in turn.contributions)
            assert roles == ["challenger", "proposer", "reviser"]
            assert turn.decision is not None
            assert turn.decision.content == "Decision 1"
            # Citations persisted on the proposer contribution
            prop = next(c for c in turn.contributions if c.role == "proposer")
            assert prop.citations_json is not None
            assert "p.com" in prop.citations_json

    async def test_round_saves_question_type(self) -> None:
        from dataclasses import replace

        factory = await _make_factory()
        p = IncrementalPersister(factory, "Q?")
        tid = await p.start()
        taxonomy = {"intent": "factual", "category": "physics", "genus": ""}
        await p.persist_round(replace(_round(1), taxonomy=taxonomy))
        await p.persist_round(_round(2))
        async with factory() as session:
            decisions = await MemoryRepository(session).get_decisions(tid)
        assert {(d.intent, d.category, d.genus) for d in decisions} == {
            ("factual", "physics", None),
            (None, None, None),
        }

    async def test_finalize_completes_and_attaches_usage(self) -> None:
        factory = await _make_factory()
        p = IncrementalPersister(factory, "Q?")
        tid = await p.start()
        await p.persist_round(_round(1))
        await p.finalize(
            overview="Overview text",
            followups=["next?"],
            usage={"input_tokens": 100, "output_tokens": 50, "cost_usd": 0.01},
        )
        async with factory() as session:
            thread = await MemoryRepository(session).get_thread(tid)
            assert thread is not None
            assert thread.status == "complete"
            assert thread.usage_json is not None
            assert "100" in thread.usage_json
            assert thread.followups_json is not None
            assert "next?" in thread.followups_json

    async def test_persist_round_before_start_raises(self) -> None:
        factory = await _make_factory()
        p = IncrementalPersister(factory, "Q?")
        try:
            await p.persist_round(_round(1))
            raise AssertionError("expected RuntimeError")
        except RuntimeError:
            pass

    async def test_multiple_rounds_accumulate(self) -> None:
        factory = await _make_factory()
        p = IncrementalPersister(factory, "Q?")
        tid = await p.start()
        await p.persist_round(_round(1))
        await p.persist_round(_round(2))
        await p.finalize()
        async with factory() as session:
            thread = await MemoryRepository(session).get_thread(tid)
            assert thread is not None
            assert len(thread.turns) == 2
            assert {t.round_number for t in thread.turns} == {1, 2}


class TestPersistConsensusConvenience:
    async def test_batch_wrapper_matches_incremental(self) -> None:
        factory = await _make_factory()
        tid = await persist_consensus(
            factory,
            "Q?",
            [_round(1), _round(2)],
            overview="ov",
            followups=["f1"],
            usage={"input_tokens": 9, "output_tokens": 3, "cost_usd": 0.001},
        )
        async with factory() as session:
            thread = await MemoryRepository(session).get_thread(tid)
            assert thread is not None
            assert thread.status == "complete"
            assert len(thread.turns) == 2
            assert thread.usage_json is not None and "9" in thread.usage_json


async def test_interrupted_consensus_is_failed_with_its_nonfinal_receipt(
    monkeypatch,
):
    from unittest.mock import AsyncMock

    from duh.consensus import engine
    from duh.core.errors import ProviderError
    from duh.providers.base import PromptMessage

    factory = await _make_factory()
    manager = ProviderManager(cost_hard_limit=1)
    provider = MockProvider(responses={"m": "answer"}, output_cost=1_000_000)
    await manager.register(provider)
    provider.send = AsyncMock(
        side_effect=ProviderError("mock", "Synthetic uncertain call")
    )

    async def interrupted(*args, **kwargs):
        await manager.send("mock:m", [PromptMessage("user", "Q")])

    monkeypatch.setattr(engine, "run_consensus", interrupted)
    with pytest.raises(ProviderError):
        await run_persisted_consensus(
            "Question", DuhConfig(), manager, db_factory=factory
        )
    async with factory() as session:
        threads = await MemoryRepository(session).list_threads()
        assert len(threads) == 1
        assert threads[0].status == "failed"
        receipt = json.loads(threads[0].usage_json)
        assert receipt["cost_usd"] == 0
        assert receipt["uncertain_cost_usd"] == 1
        assert receipt["usage_final"] is False


class TestReplyUsage:
    async def test_replies_keep_their_own_usage(self) -> None:
        """Challenges finish in any order, and one model can hold two seats."""
        from dataclasses import replace

        factory = await _make_factory()
        p = IncrementalPersister(factory, "Q?")
        tid = await p.start()
        round_ = replace(
            _round(1),
            challenges=(
                ChallengeResult("openai:x", "first seat", occurrence=0),
                ChallengeResult("openai:x", "third seat", occurrence=2),
            ),
        )
        await p.persist_round(
            round_,
            [
                ContributionUsage(1, "proposer", "anthropic:p", 10, 1, 0.1),
                ContributionUsage(1, "challenger", "openai:x", 30, 3, 0.3, "", 2),
                ContributionUsage(1, "challenger", "openai:x", 20, 2, 0.2, "", 0),
                ContributionUsage(1, "reviser", "anthropic:p", 40, 4, 0.4),
            ],
        )
        async with factory() as session:
            thread = await MemoryRepository(session).get_thread(tid)
        saved = {
            c.content: (c.input_tokens, c.output_tokens, c.cost_usd)
            for c in thread.turns[0].contributions
        }
        assert saved == {
            "Proposal 1": (10, 1, 0.1),
            "first seat": (20, 2, 0.2),
            "third seat": (30, 3, 0.3),
            "Revision 1": (40, 4, 0.4),
        }


async def _consensus_run(monkeypatch, *, emit=None, factory=None, on_created=None):
    """Run one real consensus round against mock models."""

    async def commit(ctx, pm):
        ctx.decision, ctx.confidence, ctx.rigor = ctx.revision, 0.9, 1.0

    monkeypatch.setattr(handlers, "handle_commit", commit)
    manager = ProviderManager()
    await manager.register(
        MockProvider(
            responses={"a": "An answer.", "b": "It misses a constraint."},
            input_cost=1.0,
        )
    )
    return await run_persisted_consensus(
        "Question",
        DuhConfig(),
        manager,
        options=EngineOptions(max_rounds=1),
        db_factory=factory,
        emit=emit,
        on_thread_created=on_created,
    )


class TestRunStatusAndCost:
    async def test_completed_run_accounts_for_every_dollar(self, monkeypatch) -> None:
        factory = await _make_factory()
        result = await _consensus_run(monkeypatch, factory=factory)
        async with factory() as session:
            repo = MemoryRepository(session)
            thread = await repo.get_thread(result.thread_id)
            summary = await repo.get_cost_summary()
        assert thread.status == "complete"
        replies = [c for turn in thread.turns for c in turn.contributions]
        assert all(c.input_tokens == 100 and c.cost_usd > 0 for c in replies)
        assert thread_usage(thread).cost_usd == result.usage.cost_usd
        assert summary.totals.cost_usd == result.usage.cost_usd
        # The overview and follow-ups cost money but aren't saved as replies.
        assert summary.unattributed_cost_usd > 0
        assert sum(m.cost_usd for m in summary.by_model) + (
            summary.unattributed_cost_usd
        ) == pytest.approx(result.usage.cost_usd)
        assert sum(m.calls for m in summary.by_model) == len(replies)

    async def test_cancelled_run_is_failed_and_keeps_its_rounds(
        self, monkeypatch
    ) -> None:
        """Ctrl-C reaches the run as a cancellation."""
        factory = await _make_factory()
        saved = asyncio.Event()

        async def hang_after_round(event):
            if isinstance(event, RoundCommitted):
                saved.set()
                await asyncio.Event().wait()

        run = asyncio.create_task(
            _consensus_run(monkeypatch, factory=factory, emit=hang_after_round)
        )
        await saved.wait()
        run.cancel()
        with pytest.raises(asyncio.CancelledError):
            await run
        async with factory() as session:
            repo = MemoryRepository(session)
            (listed,) = await repo.list_threads(status="failed")
            thread = await repo.get_thread(listed.id)
            summary = await repo.get_cost_summary()
        assert len(thread.turns) == 1
        assert json.loads(thread.usage_json)["input_tokens"] == 400
        assert summary.totals.input_tokens == 400

    async def test_error_delivering_the_answer_keeps_run_complete(
        self, monkeypatch
    ) -> None:
        """A client that leaves at the last moment doesn't undo the answer."""
        factory = await _make_factory()

        async def disconnect_at_end(event):
            if isinstance(event, Completed):
                raise ConnectionError("Client left")

        with pytest.raises(ConnectionError):
            await _consensus_run(monkeypatch, factory=factory, emit=disconnect_at_end)
        async with factory() as session:
            (thread,) = await MemoryRepository(session).list_threads()
        assert thread.status == "complete"

    async def test_client_gone_before_first_round_is_failed(self, monkeypatch) -> None:
        factory = await _make_factory()

        async def gone(thread_id):
            raise ConnectionError("Client left")

        with pytest.raises(ConnectionError):
            await _consensus_run(monkeypatch, factory=factory, on_created=gone)
        async with factory() as session:
            (thread,) = await MemoryRepository(session).list_threads()
        assert thread.status == "failed"

    async def test_storage_error_does_not_hide_the_real_one(self, monkeypatch) -> None:
        from unittest.mock import AsyncMock

        factory = await _make_factory()
        monkeypatch.setattr(
            MemoryRepository, "get_thread", AsyncMock(side_effect=OSError("disk"))
        )

        async def fail(event):
            raise ConnectionError("The real error")

        with pytest.raises(ConnectionError, match="The real error"):
            await _consensus_run(monkeypatch, factory=factory, emit=fail)
