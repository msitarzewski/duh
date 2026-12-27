"""Incremental consensus persistence.

Writes a consensus thread to the database progressively — the thread is
created up front (status ``active``), each round is committed as soon as it
finishes, and the thread is finalized (status ``complete``) at the end. A run
that raises or is cancelled ends as ``failed`` and keeps the rounds it saved.
Only a process killed outright leaves its thread ``active``.

The per-round write logic lives in :meth:`IncrementalPersister.persist_round`
so every caller (CLI loop, WebSocket loop, and the batch
:func:`persist_consensus` convenience) shares one implementation.
"""

from __future__ import annotations

import inspect
import json
import logging
from dataclasses import replace
from typing import TYPE_CHECKING, Literal

from duh.memory.repository import MemoryRepository

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Iterable

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from duh.config.schema import DuhConfig
    from duh.consensus.engine import (
        ConsensusResult,
        ContributionUsage,
        EngineOptions,
        EventSink,
    )
    from duh.consensus.machine import RoundResult
    from duh.providers.manager import ProviderManager
    from duh.tools.registry import ToolRegistry

logger = logging.getLogger(__name__)


async def run_persisted_consensus(
    question: str,
    config: DuhConfig,
    pm: ProviderManager,
    *,
    options: EngineOptions | None = None,
    db_factory: async_sessionmaker[AsyncSession] | None = None,
    tool_registry: ToolRegistry | None = None,
    emit: EventSink | None = None,
    on_thread_created: Callable[[str], Awaitable[None] | None] | None = None,
) -> ConsensusResult:
    """Adapt the public engine to incremental thread storage for all clients."""
    from duh.consensus.engine import (
        Completed,
        ConsensusEvent,
        EngineOptions,
        RoundCommitted,
        run_consensus,
    )

    opts = options or EngineOptions()
    persister = (
        IncrementalPersister(db_factory, question) if db_factory is not None else None
    )
    if persister is not None:
        try:
            thread_id = await persister.start()
            opts = replace(opts, thread_id=thread_id)
        except Exception:
            logger.exception("Failed to create consensus thread")
            persister = None

    async def consume(event: ConsensusEvent) -> None:
        if isinstance(event, RoundCommitted) and persister is not None:
            try:
                await persister.persist_round(event.round, event.usage)
            except Exception:
                logger.exception("Failed to persist consensus round")
        if isinstance(event, Completed) and persister is not None:
            result = event.result
            try:
                await persister.finalize(
                    overview=result.overview,
                    followups=list(result.followups) or None,
                    usage=result.usage.to_wire(),
                )
            except Exception:
                logger.exception("Failed to finalize consensus thread")
        if emit is not None:
            await emit(event)

    with pm.usage_scope() as ledger:
        try:
            if persister is not None and on_thread_created is not None:
                created = on_thread_created(opts.thread_id)
                if inspect.isawaitable(created):
                    await created
            return await run_consensus(
                question,
                config,
                pm,
                options=opts,
                tool_registry=tool_registry,
                emit=consume,
            )
        except BaseException:
            if persister is not None:
                await persister.mark_failed(ledger.snapshot().to_wire())
            raise


def _citations_json(citations: object) -> str | None:
    """Serialize a list of citation dicts to JSON, or None if empty."""
    if not citations:
        return None
    return json.dumps(
        [{"url": c["url"], "title": c.get("title")} for c in citations]  # type: ignore[attr-defined]
    )


class IncrementalPersister:
    """Persist a consensus thread one round at a time.

    Each method opens its own session and commits independently, so a round
    that has been persisted survives a later crash.
    """

    def __init__(
        self, db_factory: async_sessionmaker[AsyncSession], question: str
    ) -> None:
        self._db_factory = db_factory
        self._question = question
        self.thread_id: str | None = None

    async def start(self) -> str:
        """Create the thread (status ``active``) and return its ID."""
        async with self._db_factory() as session:
            repo = MemoryRepository(session)
            thread = await repo.create_thread(self._question)
            thread.status = "active"
            await session.commit()
            self.thread_id = str(thread.id)
            return self.thread_id

    async def persist_round(
        self, rr: RoundResult, usage: Iterable[ContributionUsage] = ()
    ) -> None:
        """Write a single finished round (turn + contributions + decision).

        *usage* holds what each reply cost. Challenges finish in any order, so
        they are matched by their position in the challenger list.
        """
        if self.thread_id is None:
            msg = "persist_round called before start()"
            raise RuntimeError(msg)
        async with self._db_factory() as session:
            repo = MemoryRepository(session)
            turn = await repo.create_turn(self.thread_id, rr.round_number, "COMMIT")
            measured = {(u.role, u.occurrence): u for u in usage}

            async def add(
                role: Literal["proposer", "challenger", "reviser"],
                model_ref: str,
                content: str,
                citations: object,
                occurrence: int = 0,
            ) -> None:
                spent = measured.get((role, occurrence))
                await repo.add_contribution(
                    turn.id,
                    model_ref,
                    role,
                    content,
                    input_tokens=spent.input_tokens if spent else 0,
                    output_tokens=spent.output_tokens if spent else 0,
                    cost_usd=spent.cost_usd if spent else 0.0,
                    citations_json=_citations_json(citations),
                )

            await add("proposer", rr.proposal_model, rr.proposal, rr.proposal_citations)
            for ch in rr.challenges:
                await add(
                    "challenger", ch.model_ref, ch.content, ch.citations, ch.occurrence
                )
            await add("reviser", rr.proposal_model, rr.revision, rr.revision_citations)
            taxonomy = rr.taxonomy or {}
            await repo.save_decision(
                turn.id,
                self.thread_id,
                rr.decision,
                rr.confidence,
                rigor=rr.rigor,
                dissent=rr.dissent,
                intent=taxonomy.get("intent") or None,
                category=taxonomy.get("category") or None,
                genus=taxonomy.get("genus") or None,
            )
            await session.commit()

    async def persist_answer(
        self, content: str, confidence: float, *, rigor: float = 0.0
    ) -> None:
        """Save an answer that wasn't reached through consensus rounds."""
        if self.thread_id is None:
            msg = "persist_answer called before start()"
            raise RuntimeError(msg)
        async with self._db_factory() as session:
            repo = MemoryRepository(session)
            turn = await repo.create_turn(self.thread_id, 1, "COMMIT")
            await repo.save_decision(
                turn.id, self.thread_id, content, confidence, rigor=rigor
            )
            await session.commit()

    async def mark_failed(self, usage: dict[str, int | float | bool]) -> None:
        """Mark an interrupted run failed, keeping what it had cost so far.

        A finished run stays ``complete``: its answer is saved, so an error
        while delivering that answer doesn't make the run a failure. Storage
        errors are logged, because the caller is already raising the real one.
        """
        if self.thread_id is None:
            msg = "mark_failed called before start()"
            raise RuntimeError(msg)
        try:
            async with self._db_factory() as session:
                thread = await MemoryRepository(session).get_thread(self.thread_id)
                if thread is None:
                    logger.warning("mark_failed: thread %s vanished", self.thread_id)
                    return
                if thread.status == "active":
                    thread.status = "failed"
                thread.usage_json = json.dumps(usage)
                await session.commit()
        except Exception:
            logger.exception("Failed to record interrupted consensus run")

    async def finalize(
        self,
        *,
        overview: str | None = None,
        followups: list[str] | None = None,
        usage: dict[str, int | float | bool] | None = None,
    ) -> None:
        """Mark the thread complete and attach overview/followups/usage."""
        if self.thread_id is None:
            msg = "finalize called before start()"
            raise RuntimeError(msg)
        async with self._db_factory() as session:
            repo = MemoryRepository(session)
            thread = await repo.get_thread(self.thread_id)
            if thread is None:
                logger.warning("finalize: thread %s vanished", self.thread_id)
                return
            thread.status = "complete"
            if overview:
                await repo.save_thread_summary(thread.id, overview, "overview")
            if followups:
                thread.followups_json = json.dumps(followups)
            if usage:
                thread.usage_json = json.dumps(usage)
            await session.commit()


async def persist_consensus(
    db_factory: async_sessionmaker[AsyncSession],
    question: str,
    round_history: list[RoundResult],
    *,
    overview: str | None = None,
    followups: list[str] | None = None,
    usage: dict[str, int | float | bool] | None = None,
) -> str:
    """Persist a full round history at once and return the thread ID.

    Convenience wrapper over :class:`IncrementalPersister` for callers that
    already hold the complete history (batch runs, tests). Internally this is
    still the same incremental path: start -> persist each round -> finalize.
    """
    persister = IncrementalPersister(db_factory, question)
    thread_id = await persister.start()
    for rr in round_history:
        await persister.persist_round(rr)
    await persister.finalize(overview=overview, followups=followups, usage=usage)
    return thread_id
