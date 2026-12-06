"""POST /api/ask -- run consensus query via REST."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, computed_field

from duh.core.errors import (
    ConsensusError,
    CostLimitExceededError,
    DuhError,
    ProviderError,
    TokenLimitExceededError,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api", tags=["consensus"])


class RefineRequest(BaseModel):
    question: str
    max_questions: int = 4


class RefineResponse(BaseModel):
    needs_refinement: bool
    questions: list[dict[str, str | None]] = []


class EnrichRequest(BaseModel):
    original_question: str
    clarifications: list[dict[str, str]]


class EnrichResponse(BaseModel):
    enriched_question: str


class AskRequest(BaseModel):
    question: str
    protocol: str = "consensus"  # consensus, voting, auto
    rounds: int = 3
    decompose: bool = False
    tools: bool = False
    panel: list[str] | None = None
    proposer: str | None = None
    challengers: list[str] | None = None
    budget: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    token_budget: int | None = Field(default=None, gt=0, strict=True)
    evidence_seeded: bool = Field(default=False, strict=True)


class UsageResponse(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = Field(default=0.0, ge=0, allow_inf_nan=False)
    uncertain_cost_usd: float = Field(default=0.0, ge=0, allow_inf_nan=False)

    @computed_field  # type: ignore[prop-decorator]
    @property
    def exposure_cost_usd(self) -> float:
        return self.cost_usd + self.uncertain_cost_usd

    @computed_field  # type: ignore[prop-decorator]
    @property
    def usage_final(self) -> bool:
        return self.uncertain_cost_usd == 0


class AskResponse(BaseModel):
    decision: str
    confidence: float
    rigor: float = 0.0
    dissent: str | None = None
    cost: float
    usage: UsageResponse = UsageResponse()
    thread_id: str | None = None
    protocol_used: str = "consensus"


@router.post("/ask", response_model=AskResponse)
async def ask(body: AskRequest, request: Request) -> AskResponse | JSONResponse:
    """Run a query with an isolated ledger shared by all of its child calls."""
    if request.app.state.config.local_only:
        if (
            body.budget is not None
            or body.token_budget is None
            or body.rounds != 1
            or body.decompose
        ):
            return JSONResponse(
                status_code=400,
                content={
                    "detail": "Local-only research requires one token-budgeted round"
                },
            )
        if body.token_budget > request.app.state.config.cost.token_hard_limit:
            return JSONResponse(
                status_code=400,
                content={"detail": "Request exceeds the local token limit"},
            )
    with request.app.state.provider_manager.usage_scope(
        budget=body.budget, token_budget=body.token_budget
    ):
        return await _ask_scoped(body, request)


async def _ask_scoped(body: AskRequest, request: Request) -> AskResponse | JSONResponse:
    """Dispatch within the request's existing usage scope."""
    config = request.app.state.config.model_copy(deep=True)
    pm = request.app.state.provider_manager

    # Override config from request
    config.general.max_rounds = body.rounds

    db_factory = getattr(request.app.state, "db_factory", None)
    tool_registry = getattr(request.app.state, "tool_registry", None)

    try:
        if body.decompose:
            return await _handle_decompose(body, config, pm)

        if body.protocol == "voting":
            return await _handle_voting(body, config, pm)

        # Default: consensus
        return await _handle_consensus(body, config, pm, db_factory, tool_registry)

    except (CostLimitExceededError, TokenLimitExceededError) as exc:
        return JSONResponse(
            status_code=402,
            content={
                "detail": str(exc),
                "code": "budget_exhausted",
                "usage": pm.usage_snapshot.to_wire(),
            },
        )
    except ProviderError as exc:
        logger.exception("Provider error during /api/ask")
        return JSONResponse(
            status_code=503,
            content={
                "detail": f"Provider error: {exc}",
                "code": "provider_failed",
                "usage": pm.usage_snapshot.to_wire(),
            },
        )
    except ConsensusError as exc:
        logger.exception("Consensus error during /api/ask")
        return JSONResponse(
            status_code=502,
            content={
                "detail": f"Consensus error: {exc}",
                "code": "consensus_failed",
                "usage": pm.usage_snapshot.to_wire(),
            },
        )
    except DuhError as exc:
        logger.exception("Error during /api/ask")
        return JSONResponse(
            status_code=400,
            content={
                "detail": str(exc),
                "code": "request_rejected",
                "usage": pm.usage_snapshot.to_wire(),
            },
        )

    except Exception:
        logger.exception("Unexpected error during /api/ask")
        return JSONResponse(
            status_code=500,
            content={
                "detail": "Consensus failed.",
                "code": "consensus_failed",
                "usage": pm.usage_snapshot.to_wire(),
            },
        )


async def _handle_consensus(  # type: ignore[no-untyped-def]
    body: AskRequest, config, pm, db_factory=None, tool_registry=None
) -> AskResponse:
    """Run the public engine through its incremental storage adapter."""
    from duh.consensus.engine import EngineOptions
    from duh.memory.persist import run_persisted_consensus

    result = await run_persisted_consensus(
        body.question,
        config,
        pm,
        options=EngineOptions(
            evidence_seeded=body.evidence_seeded,
            panel=tuple(body.panel) if body.panel else None,
            proposer=body.proposer,
            challengers=tuple(body.challengers) if body.challengers else None,
            web_search=config.tools.enabled and config.tools.web_search.native,
        ),
        tool_registry=tool_registry,
        db_factory=db_factory,
    )
    return AskResponse(
        decision=result.decision,
        confidence=result.confidence,
        rigor=result.rigor,
        dissent=result.dissent,
        cost=result.usage.cost_usd,
        usage=UsageResponse.model_validate(result.usage.to_wire()),
        thread_id=result.thread_id or None,
        protocol_used="consensus",
    )


async def _handle_voting(body: AskRequest, config, pm) -> AskResponse:  # type: ignore[no-untyped-def]
    """Run the voting protocol."""
    from duh.consensus.voting import run_voting

    result = await run_voting(body.question, pm, aggregation=config.voting.aggregation)
    return AskResponse(
        decision=result.decision,
        confidence=result.confidence,
        rigor=result.rigor,
        cost=pm.total_cost,
        usage=UsageResponse.model_validate(pm.usage_snapshot.to_wire()),
        protocol_used="voting",
    )


async def _handle_decompose(body: AskRequest, config, pm) -> AskResponse:  # type: ignore[no-untyped-def]
    """Run the decompose protocol."""
    from duh.consensus.decompose import handle_decompose
    from duh.consensus.machine import (
        ConsensusContext,
        ConsensusState,
        ConsensusStateMachine,
    )
    from duh.consensus.scheduler import schedule_subtasks
    from duh.consensus.synthesis import synthesize

    ctx = ConsensusContext(
        thread_id="",
        question=body.question,
        max_rounds=config.general.max_rounds,
    )
    sm = ConsensusStateMachine(ctx)
    sm.transition(ConsensusState.DECOMPOSE)

    subtask_specs = await handle_decompose(
        ctx, pm, max_subtasks=config.decompose.max_subtasks
    )

    # Single-subtask optimization: run normal consensus
    if len(subtask_specs) == 1:
        from duh.consensus.engine import run_consensus

        result = await run_consensus(body.question, config, pm)
        return AskResponse(
            decision=result.decision,
            confidence=result.confidence,
            rigor=result.rigor,
            dissent=result.dissent,
            cost=result.usage.cost_usd,
            usage=UsageResponse.model_validate(result.usage.to_wire()),
            protocol_used="decompose",
        )

    subtask_results = await schedule_subtasks(subtask_specs, body.question, config, pm)

    synthesis_result = await synthesize(body.question, subtask_results, pm)

    return AskResponse(
        decision=synthesis_result.content,
        confidence=synthesis_result.confidence,
        rigor=synthesis_result.rigor,
        cost=pm.total_cost,
        usage=UsageResponse.model_validate(pm.usage_snapshot.to_wire()),
        protocol_used="decompose",
    )


@router.post("/refine", response_model=RefineResponse)
async def refine(body: RefineRequest, request: Request) -> RefineResponse:
    """Analyze a question for ambiguity and suggest clarifications."""
    from duh.consensus.refine import analyze_question

    pm = request.app.state.provider_manager
    with pm.usage_scope():
        result = await analyze_question(
            body.question, pm, max_questions=body.max_questions
        )
    return RefineResponse(
        needs_refinement=result.get("needs_refinement", False),
        questions=result.get("questions", []),
    )


@router.post("/enrich", response_model=EnrichResponse)
async def enrich(body: EnrichRequest, request: Request) -> EnrichResponse:
    """Rewrite a question incorporating clarification answers."""
    from duh.consensus.refine import enrich_question

    pm = request.app.state.provider_manager
    with pm.usage_scope():
        enriched = await enrich_question(
            body.original_question, body.clarifications, pm
        )
    return EnrichResponse(enriched_question=enriched)
