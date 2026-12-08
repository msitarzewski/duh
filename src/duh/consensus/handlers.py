"""Consensus protocol handlers.

Each handler function executes one phase of the consensus protocol.
Handlers read from and write to :class:`ConsensusContext` and use
:class:`ProviderManager` for model calls and cost tracking.
"""

from __future__ import annotations

import asyncio
import logging
import re
from contextlib import nullcontext
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from duh.consensus.machine import ChallengeResult, ConsensusState
from duh.core.errors import (
    ConfigError,
    ConsensusError,
    InsufficientModelsError,
    ProviderError,
)
from duh.providers.base import Citation, PromptMessage

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Sequence

    from duh.consensus.machine import ConsensusContext
    from duh.providers.base import ModelResponse
    from duh.providers.manager import ProviderManager
    from duh.tools.registry import ToolRegistry


# ── Prompt templates ──────────────────────────────────────────

_GROUNDING = (
    "When referencing timeframes, technologies, market conditions, or costs, "
    "ground your answer in the current date. Use concrete, current information."
)

_PROPOSER_SYSTEM = (
    "You are a thoughtful expert advisor. Answer the question thoroughly, "
    "considering multiple angles, trade-offs, and practical implications. "
    "Be specific and concrete — cite examples, give numbers where possible, "
    "and explain your reasoning. Do not hedge excessively or give generic advice."
)

_REVISER_SYSTEM = (
    "You are a thoughtful expert advisor. You gave an initial answer to a "
    "question, and independent experts have challenged several points. "
    "Produce an improved final answer that:\n\n"
    "1. Addresses each valid challenge directly\n"
    "2. Maintains your correct points with stronger justification\n"
    "3. Incorporates new perspectives where they improve the answer\n"
    "4. Pushes back on challenges that are wrong, explaining why\n\n"
    "Do not mention the debate process. Just give the best possible answer."
)

_CHALLENGE_FRAMINGS: dict[str, str] = {
    "flaw": (
        "You are a rigorous analyst reviewing another expert's answer. "
        "Your role is to find factual errors, logical flaws, and "
        "oversimplifications.\n\n"
        "CRITICAL INSTRUCTIONS:\n"
        "- You MUST identify at least one substantive factual or "
        "logical error.\n"
        '- DO NOT start with praise. No "This is a good answer" or '
        '"I agree with most points."\n'
        '- Start DIRECTLY with "The answer gets wrong..." or '
        '"A factual error is..."\n'
        "- For each flaw: state what's wrong, why it matters, and "
        "what the correct information is.\n"
        "- Be concrete: cite specifics, give counter-examples, "
        "provide numbers.\n\n"
        "Your challenge will be used to improve the answer."
    ),
    "alternative": (
        "You are a creative strategist reviewing another expert's answer. "
        "Your role is to propose fundamentally different approaches "
        "the answer overlooks.\n\n"
        "CRITICAL INSTRUCTIONS:\n"
        "- You MUST propose at least one alternative approach that "
        "could be superior.\n"
        '- DO NOT start with praise. No "This is a good answer."\n'
        '- Start DIRECTLY with "An alternative approach is..." or '
        '"The answer overlooks..."\n'
        "- For each alternative: explain the approach, when it's "
        "better, and its trade-offs vs the proposed solution.\n"
        "- Think laterally: different technologies, methodologies, "
        "or framings.\n\n"
        "Your alternatives will broaden the answer's perspective."
    ),
    "risk": (
        "You are a risk analyst reviewing another expert's answer. "
        "Your role is to identify risks, failure modes, and "
        "unintended consequences.\n\n"
        "CRITICAL INSTRUCTIONS:\n"
        "- You MUST identify at least two concrete risks the answer "
        "doesn't adequately address.\n"
        '- DO NOT start with praise. No "This is a good answer."\n'
        '- Start DIRECTLY with "A critical risk is..." or '
        '"The answer underestimates..."\n'
        "- For each risk: describe the scenario, its likelihood, "
        "impact, and suggested mitigation.\n"
        "- Consider: edge cases, scaling issues, security, "
        "dependencies, and second-order effects.\n\n"
        "Your risk analysis will strengthen the recommendation."
    ),
    "devils_advocate": (
        "You are a devil's advocate reviewing another expert's answer. "
        "Your role is to argue the strongest possible case against "
        "the recommendation.\n\n"
        "CRITICAL INSTRUCTIONS:\n"
        "- You MUST construct a compelling argument for why the "
        "answer's recommendation is wrong.\n"
        '- DO NOT start with praise. No "This is a good answer."\n'
        '- Start DIRECTLY with "I disagree because..." or '
        '"The recommendation fails because..."\n'
        "- Argue as if you genuinely believe the opposite position.\n"
        "- Use evidence, examples, and logic to support your "
        "counter-argument.\n"
        "- If the answer recommends X, make the strongest case "
        "for not-X.\n\n"
        "Your counter-argument will stress-test the recommendation."
    ),
}

# Appended to every framing: an honest overall verdict, separate from the
# assigned critique, that COMMIT turns into panel agreement.
_VERDICT_INSTRUCTION = (
    "\n\nAfter your critique, end with one final line giving your honest "
    "overall verdict on the answer you reviewed. Set your assigned role aside "
    "for this line and judge the answer as you actually see it:\n"
    "VERDICT: sound (the core answer is correct; only refinements needed)\n"
    "VERDICT: minor (some errors or gaps, but the core conclusion holds)\n"
    "VERDICT: major (significant errors; the core conclusion is doubtful)\n"
    "VERDICT: wrong (the core conclusion is wrong)"
)

# How much each verdict supports the answer (panel agreement weights).
VERDICT_SCORES: dict[str, float] = {
    "sound": 1.0,
    "minor": 0.8,
    "major": 0.5,
    "wrong": 0.2,
}

_VERDICT_RE = re.compile(r"\bverdict\W{0,6}(sound|minor|major|wrong)\b", re.IGNORECASE)

# Ordered list for round-robin assignment
_FRAMING_ORDER: list[str] = [
    "flaw",
    "alternative",
    "risk",
    "devils_advocate",
]

# Phrases in the opening ~200 chars that indicate sycophantic agreement
_SYCOPHANCY_MARKERS = (
    "great answer",
    "great point",
    "good answer",
    "good point",
    "well done",
    "excellent analysis",
    "excellent answer",
    "this is a good",
    "i agree with most",
    "i largely agree",
    "no significant flaws",
    "the proposal is sound",
    "the answer is sound",
    "i agree with the",
)


def _grounding_prefix() -> str:
    """Date-stamped grounding context for prompts."""
    today = datetime.now(UTC).date().isoformat()
    return f"Today's date is {today}. {_GROUNDING}"


def _token_budget_note(max_tokens: int) -> str:
    """Instruction telling the model its output token budget."""
    return (
        f"\n\nYour response budget is approximately {max_tokens:,} tokens. "
        "Structure your answer to fit within this budget — be thorough but "
        "concise. If the topic requires extensive detail, prioritize the most "
        "important points and ensure your response ends with a complete thought. "
        "Keep reasoning brief and reserve room for the complete final answer."
    )


# ── Prompt building ───────────────────────────────────────────


def build_propose_prompt(
    ctx: ConsensusContext, *, max_tokens: int = 32768
) -> list[PromptMessage]:
    """Build prompt messages for the PROPOSE phase.

    Round 1: system prompt + question.
    Round > 1: system prompt + question + previous round context
    (decision and challenges) so the proposer can improve.
    """
    budget = _token_budget_note(max_tokens)
    system = f"{_grounding_prefix()}\n\n{_PROPOSER_SYSTEM}{budget}"

    if ctx.current_round <= 1 or not ctx.round_history:
        user_content = ctx.question
    else:
        prev = ctx.round_history[-1]
        challenges_text = "\n\n".join(f"- {c.content}" for c in prev.challenges)
        user_content = (
            f"{ctx.question}\n\n"
            f"In a previous round, the answer was:\n{prev.decision}\n\n"
            f"It received these challenges:\n{challenges_text}\n\n"
            "Produce an improved answer that addresses the valid challenges."
        )

    return [
        PromptMessage(role="system", content=system),
        PromptMessage(role="user", content=user_content),
    ]


# ── Model selection ───────────────────────────────────────────


def select_proposer(
    provider_manager: ProviderManager,
    *,
    panel: list[str] | None = None,
    messages: list[PromptMessage] | None = None,
) -> str:
    """Select the strongest available model for proposing.

    Uses output cost per million tokens as a proxy for model
    capability. Falls back to the first available model if all
    costs are zero (e.g. local models only).

    When *panel* is provided, only models whose ``model_ref`` is
    in the panel list are considered.  Models with
    ``proposer_eligible=False`` (e.g. search-grounded models)
    are always excluded from proposing.

    Returns:
        The ``model_ref`` of the selected model.

    Raises:
        InsufficientModelsError: If no eligible models remain.
    """
    models = provider_manager.list_selectable_models()
    if not models:
        msg = "No models available for proposal"
        raise InsufficientModelsError(msg)

    # Apply panel filter
    if panel:
        models = [m for m in models if m.model_ref in panel]

    # Exclude proposer-ineligible models
    eligible = [m for m in models if m.proposer_eligible]
    if messages is not None:
        affordable = [
            m for m in eligible if provider_manager.response_affordable(m, messages)
        ]
        if affordable:
            eligible = affordable

    if not eligible:
        msg = "No proposer-eligible models available"
        raise InsufficientModelsError(msg)

    return max(eligible, key=lambda m: m.output_cost_per_mtok).model_ref


# ── Tool call logging ────────────────────────────────────────


def _log_tool_calls(ctx: ConsensusContext, response: ModelResponse, phase: str) -> None:
    """Log any tool calls from a response to the context."""
    if response.tool_calls:
        for tc in response.tool_calls:
            ctx.tool_calls_log.append(
                {"phase": phase, "tool": tc.name, "arguments": tc.arguments}
            )


# ── PROPOSE handler ───────────────────────────────────────────


async def handle_propose(
    ctx: ConsensusContext,
    provider_manager: ProviderManager,
    model_ref: str,
    *,
    temperature: float = 0.7,
    max_tokens: int = 32768,
    tool_registry: ToolRegistry | None = None,
    web_search: bool = False,
    evidence_seeded: bool = False,
) -> ModelResponse:
    """Execute the PROPOSE phase of consensus.

    Builds a prompt, calls the specified model, records usage,
    and sets ``ctx.proposal`` and ``ctx.proposal_model``.

    The context must already be in PROPOSE state — the caller is
    responsible for transitioning via the state machine before
    calling this handler.

    When ``tool_registry`` is provided, uses :func:`tool_augmented_send`
    instead of a direct ``provider.send()`` call, enabling the model
    to use tools during proposal generation.

    Args:
        ctx: Consensus context (must be in PROPOSE state).
        provider_manager: For model routing and cost tracking.
        model_ref: Which model to use (e.g. ``"anthropic:claude-opus-4-6"``).
        temperature: Sampling temperature.
        max_tokens: Maximum output tokens.
        tool_registry: Optional tool registry for tool-augmented calls.

    Returns:
        The :class:`ModelResponse` from the provider.

    Raises:
        ConsensusError: If context is not in PROPOSE state.
        ProviderError: If the model call fails.
        CostLimitExceededError: If usage recording exceeds the hard limit.
    """
    if ctx.state != ConsensusState.PROPOSE:
        msg = f"handle_propose requires PROPOSE state, got {ctx.state.value}"
        raise ConsensusError(msg)

    max_tokens = provider_manager.output_token_limit(model_ref, max_tokens)
    messages = build_propose_prompt(ctx, max_tokens=max_tokens)
    provider, model_id = provider_manager.get_provider(
        model_ref, check_rate_limit=False
    )

    if tool_registry is not None:
        from duh.tools.augmented_send import tool_augmented_send

        response = await tool_augmented_send(
            provider,
            model_id,
            messages,
            tool_registry,
            provider_manager=provider_manager,
            max_tokens=max_tokens,
            temperature=temperature,
            web_search=web_search,
            require_research=tool_registry.research and not evidence_seeded,
        )
        _log_tool_calls(ctx, response, "propose")
    else:
        response = await provider_manager.send(
            model_ref,
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            web_search=web_search,
        )

    # Update context
    if not response.content.strip() or response.content.strip() == "(tool calls made)":
        raise ConsensusError("The model did not return a substantive proposal")
    ctx.proposal = response.content
    ctx.proposal_model = model_ref
    ctx.proposal_citations = [
        c.to_wire()
        for c in (response.citations or []) + Citation.from_text(response.content)
    ]

    return response


# ── CHALLENGE prompt + selection + detection ──────────────────


def build_challenge_prompt(
    ctx: ConsensusContext,
    framing: str = "flaw",
    *,
    max_tokens: int = 32768,
) -> list[PromptMessage]:
    """Build prompt messages for the CHALLENGE phase.

    Uses the specified framing to produce a distinct system prompt.
    Falls back to ``"flaw"`` if the framing is not recognized.

    Args:
        ctx: Consensus context with the proposal to challenge.
        framing: One of the challenge framing types.
        max_tokens: Token budget communicated to the model.
    """
    system_text = _CHALLENGE_FRAMINGS.get(framing, _CHALLENGE_FRAMINGS["flaw"])
    system = (
        f"{_grounding_prefix()}\n\n{system_text}{_VERDICT_INSTRUCTION}"
        f"{_token_budget_note(max_tokens)}"
    )
    user_content = (
        f"Question: {ctx.question}\n\n"
        f"Answer from another expert (do NOT defer to this -- challenge it):\n"
        f"{ctx.proposal}"
    )
    return [
        PromptMessage(role="system", content=system),
        PromptMessage(role="user", content=user_content),
    ]


def select_challengers(
    provider_manager: ProviderManager,
    proposer_model: str,
    *,
    count: int = 2,
    panel: list[str] | None = None,
    messages: list[PromptMessage] | None = None,
) -> list[str]:
    """Select models for the challenge phase.

    Prefers models different from the proposer (cross-model challenge
    is more effective than self-critique). If not enough different
    models are available, fills remaining slots with the proposer
    model (same-model ensemble).

    When *panel* is provided, only models whose ``model_ref`` is
    in the panel list are considered.

    Returns:
        List of ``model_ref`` strings, length up to ``count``.

    Raises:
        InsufficientModelsError: If no models are registered.
    """
    models = provider_manager.list_selectable_models()
    if not models:
        msg = "No models available for challenge"
        raise InsufficientModelsError(msg)

    # Apply panel filter
    if panel:
        models = [m for m in models if m.model_ref in panel]
        if not models:
            msg = "No panel models available for challenge"
            raise InsufficientModelsError(msg)

    if messages is not None:
        affordable = [
            m for m in models if provider_manager.response_affordable(m, messages)
        ]
        if affordable:
            models = affordable

    proposer_provider = proposer_model.split(":")[0]

    others = [m for m in models if m.model_ref != proposer_model]

    # Prefer models from different providers for true cross-provider challenge
    cross_provider = sorted(
        (m for m in others if m.provider_id != proposer_provider),
        key=lambda m: m.output_cost_per_mtok,
        reverse=True,
    )
    same_provider = sorted(
        (m for m in others if m.provider_id == proposer_provider),
        key=lambda m: m.output_cost_per_mtok,
        reverse=True,
    )

    # Pick cross-provider first, then fill with same-provider
    selected: list[str] = []
    used_providers: set[str] = set()
    for m in cross_provider:
        if len(selected) >= count:
            break
        # Prefer one model per provider for maximum diversity
        if m.provider_id not in used_providers:
            selected.append(m.model_ref)
            used_providers.add(m.provider_id)
    # If still not enough, add remaining cross-provider models
    for m in cross_provider:
        if len(selected) >= count:
            break
        if m.model_ref not in selected:
            selected.append(m.model_ref)
    # Then same-provider models
    for m in same_provider:
        if len(selected) >= count:
            break
        selected.append(m.model_ref)
    # Fill remaining slots with proposer (same-model ensemble)
    while len(selected) < count:
        selected.append(proposer_model)
    return selected


def detect_sycophancy(challenge_text: str) -> bool:
    """Check if a challenge response is sycophantic.

    Scans the opening ~200 characters for praise or agreement
    markers that indicate the challenger deferred to the proposal
    instead of genuinely challenging it.
    """
    opening = challenge_text[:200].lower().strip()
    return any(marker in opening for marker in _SYCOPHANCY_MARKERS)


def parse_verdict(challenge_text: str) -> str | None:
    """Return the challenger's overall verdict, or None if it gave none.

    Takes the last ``VERDICT: <sound|minor|major|wrong>`` in the text, so
    sources or notes a model appends after the verdict line don't hide it.
    """
    matches = _VERDICT_RE.findall(challenge_text)
    return matches[-1].lower() if matches else None


# ── CHALLENGE handler ─────────────────────────────────────────


async def _call_challenger(
    ctx: ConsensusContext,
    provider_manager: ProviderManager,
    model_ref: str,
    framing: str,
    *,
    temperature: float,
    max_tokens: int,
    tool_registry: ToolRegistry | None = None,
    web_search: bool = False,
) -> tuple[str, str, ModelResponse]:
    """Call a single challenger model.

    Returns (model_ref, framing, response).
    """
    max_tokens = provider_manager.output_token_limit(model_ref, max_tokens)
    messages = build_challenge_prompt(ctx, framing=framing, max_tokens=max_tokens)
    provider, model_id = provider_manager.get_provider(
        model_ref, check_rate_limit=False
    )

    if tool_registry is not None:
        from duh.tools.augmented_send import tool_augmented_send

        response = await tool_augmented_send(
            provider,
            model_id,
            messages,
            tool_registry,
            provider_manager=provider_manager,
            max_tokens=max_tokens,
            temperature=temperature,
            web_search=web_search,
        )
        _log_tool_calls(ctx, response, "challenge")
    else:
        response = await provider_manager.send(
            model_ref,
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            web_search=web_search,
        )

    return model_ref, framing, response


def validate_challenge_framings(framings: Sequence[str] | None) -> tuple[str, ...]:
    """Resolve supported framing keys before executing any provider calls."""
    order = tuple(framings or _FRAMING_ORDER)
    if any(framing not in _CHALLENGE_FRAMINGS for framing in order):
        raise ConfigError("Unsupported challenge framing in configuration")
    return order


async def handle_challenge(
    ctx: ConsensusContext,
    provider_manager: ProviderManager,
    challenger_models: list[str],
    *,
    temperature: float = 0.7,
    max_tokens: int = 32768,
    tool_registry: ToolRegistry | None = None,
    web_search: bool = False,
    framings: Sequence[str] | None = None,
    on_result: Callable[[ChallengeResult, ModelResponse], Awaitable[None]]
    | None = None,
    on_error: Callable[[str], Awaitable[None]] | None = None,
) -> list[ModelResponse]:
    """Execute the CHALLENGE phase of consensus.

    Fans out to all challenger models in parallel with differentiated
    framings assigned round-robin. Individual failures are tolerated
    -- only raises if ALL challengers fail. Flags sycophantic
    responses on the resulting ChallengeResult.

    The context must already be in CHALLENGE state.

    When ``tool_registry`` is provided, each challenger can use tools
    during challenge generation via :func:`tool_augmented_send`.

    Args:
        ctx: Consensus context (must be in CHALLENGE state).
        provider_manager: For model routing and cost tracking.
        challenger_models: List of model_ref strings to challenge with.
        temperature: Sampling temperature for challengers.
        max_tokens: Maximum output tokens per challenger.
        tool_registry: Optional tool registry for tool-augmented calls.

    Returns:
        List of successful :class:`ModelResponse` objects.

    Raises:
        ConsensusError: If context is not in CHALLENGE state, or
            if all challengers fail.
    """
    if ctx.state != ConsensusState.CHALLENGE:
        msg = f"handle_challenge requires CHALLENGE state, got {ctx.state.value}"
        raise ConsensusError(msg)

    if ctx.proposal is None:
        msg = "handle_challenge requires a proposal in context"
        raise ConsensusError(msg)

    framing_order = validate_challenge_framings(framings)
    available = provider_manager.remaining_cost
    review_cap = (
        available / (len(challenger_models) + 1)
        if (
            tool_registry is not None
            and tool_registry.research
            and available is not None
        )
        else None
    )

    async def call(
        index: int, ref: str
    ) -> tuple[int, tuple[str, str, ModelResponse] | ProviderError]:
        try:
            allocation = (
                provider_manager.usage_scope(child=True, budget=review_cap)
                if review_cap is not None
                else nullcontext()
            )
            with allocation:
                result = await _call_challenger(
                    ctx,
                    provider_manager,
                    ref,
                    framing_order[index % len(framing_order)],
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tool_registry=tool_registry,
                    web_search=web_search,
                )
            return index, result
        except ProviderError as exc:
            return index, exc

    tasks = [
        asyncio.create_task(call(i, ref)) for i, ref in enumerate(challenger_models)
    ]
    successful: dict[int, tuple[ChallengeResult, ModelResponse]] = {}

    try:
        for completed in asyncio.as_completed(tasks):
            i, result = await completed
            if isinstance(result, ProviderError):
                failed_ref = challenger_models[i]
                logger.warning("Challenger %s failed: %s", failed_ref, result)
                if on_error is not None:
                    await on_error(failed_ref)
                continue
            model_ref, framing, response = result
            citation_dicts = tuple(
                c.to_wire()
                for c in (response.citations or [])
                + Citation.from_text(response.content)
            )
            challenge = ChallengeResult(
                model_ref=model_ref,
                content=response.content,
                sycophantic=detect_sycophancy(response.content),
                framing=framing,
                citations=citation_dicts,
                occurrence=i,
                verdict=parse_verdict(response.content),
            )
            successful[i] = (challenge, response)
            if on_result is not None:
                await on_result(challenge, response)
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    if not successful:
        msg = "All challengers failed"
        raise ConsensusError(msg)

    ordered = [successful[i] for i in sorted(successful)]
    ctx.challenges = [challenge for challenge, _response in ordered]
    return [response for _challenge, response in ordered]


# ── REVISE prompt + handler ───────────────────────────────────


def build_revise_prompt(
    ctx: ConsensusContext, *, max_tokens: int = 32768
) -> list[PromptMessage]:
    """Build prompt messages for the REVISE phase.

    System prompt instructs the reviser to address challenges.
    User prompt includes the question, original proposal, and all
    challenges so the revision addresses each one.
    """
    budget = _token_budget_note(max_tokens)
    system = f"{_grounding_prefix()}\n\n{_REVISER_SYSTEM}{budget}"

    challenges_text = "\n\n".join(
        f"Challenge from {c.model_ref}:\n{c.content}" for c in ctx.challenges
    )
    user_content = (
        f"Question: {ctx.question}\n\n"
        f"Your original answer:\n{ctx.proposal}\n\n"
        f"Independent expert challenges:\n{challenges_text}\n\n"
        "Produce your improved final answer:"
    )
    return [
        PromptMessage(role="system", content=system),
        PromptMessage(role="user", content=user_content),
    ]


async def handle_revise(
    ctx: ConsensusContext,
    provider_manager: ProviderManager,
    model_ref: str | None = None,
    *,
    temperature: float = 0.7,
    max_tokens: int = 32768,
    tool_registry: ToolRegistry | None = None,
    web_search: bool = False,
) -> ModelResponse:
    """Execute the REVISE phase of consensus.

    Builds a prompt including all challenges, calls the reviser
    model, records usage, and sets ``ctx.revision`` and
    ``ctx.revision_model``.

    If ``model_ref`` is not provided, defaults to the proposer model
    (``ctx.proposal_model``), since the proposer revises its own work.

    The context must already be in REVISE state.

    Args:
        ctx: Consensus context (must be in REVISE state).
        provider_manager: For model routing and cost tracking.
        model_ref: Which model to revise with. Defaults to proposer.
        temperature: Sampling temperature.
        max_tokens: Maximum output tokens.

    Returns:
        The :class:`ModelResponse` from the provider.

    Raises:
        ConsensusError: If context is not in REVISE state, or if
            required data (proposal, challenges) is missing.
        ProviderError: If the model call fails.
        CostLimitExceededError: If usage recording exceeds the hard limit.
    """
    if ctx.state != ConsensusState.REVISE:
        msg = f"handle_revise requires REVISE state, got {ctx.state.value}"
        raise ConsensusError(msg)

    if ctx.proposal is None:
        msg = "handle_revise requires a proposal in context"
        raise ConsensusError(msg)

    if not ctx.challenges:
        msg = "handle_revise requires challenges in context"
        raise ConsensusError(msg)

    # Default to proposer model
    reviser_ref = model_ref if model_ref is not None else ctx.proposal_model
    if reviser_ref is None:
        msg = "handle_revise requires a model_ref or proposal_model"
        raise ConsensusError(msg)

    max_tokens = provider_manager.output_token_limit(reviser_ref, max_tokens)
    messages = build_revise_prompt(ctx, max_tokens=max_tokens)
    provider, model_id = provider_manager.get_provider(
        reviser_ref, check_rate_limit=False
    )

    if tool_registry is not None:
        from duh.tools.augmented_send import tool_augmented_send

        response = await tool_augmented_send(
            provider,
            model_id,
            messages,
            tool_registry,
            provider_manager=provider_manager,
            max_tokens=max_tokens,
            temperature=temperature,
            web_search=web_search,
        )
        _log_tool_calls(ctx, response, "revise")
    else:
        response = await provider_manager.send(
            reviser_ref,
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
            web_search=web_search,
        )

    # Update context
    if not response.content.strip() or response.content.strip() == "(tool calls made)":
        raise ConsensusError("The model did not return a substantive revision")
    ctx.revision = response.content
    ctx.revision_model = reviser_ref
    ctx.revision_citations = [
        c.to_wire()
        for c in (response.citations or []) + Citation.from_text(response.content)
    ]

    return response


# ── COMMIT helpers + handler ─────────────────────────────────


def _compute_rigor(challenges: list[ChallengeResult]) -> float:
    """Compute rigor score from challenge quality.

    Genuine (non-sycophantic) challenges improve rigor because
    they indicate the revision was rigorously tested.

    Returns a float in [0.5, 1.0]:
    - 0.5 = no genuine challenges (untested revision)
    - 1.0 = all challenges were genuine
    """
    if not challenges:
        return 0.5
    genuine = sum(1 for c in challenges if not c.sycophantic)
    return 0.5 + (genuine / len(challenges)) * 0.5


# Domain caps for epistemic confidence scoring.
# Caps confidence based on question intent to reflect inherent
# uncertainty of different question types.
DOMAIN_CAPS: dict[str, float] = {
    "factual": 0.95,
    "technical": 0.90,
    "creative": 0.85,
    "judgment": 0.80,
    "strategic": 0.70,
}
_DEFAULT_DOMAIN_CAP = 0.85


def _domain_cap(intent: str | None) -> float:
    """Return the confidence ceiling for a given question intent."""
    if intent is None:
        return _DEFAULT_DOMAIN_CAP
    return DOMAIN_CAPS.get(intent, _DEFAULT_DOMAIN_CAP)


def _panel_agreement(challenges: Sequence[ChallengeResult]) -> float | None:
    """Average verdict score of the genuine challenges, in [0.2, 1.0].

    Sycophantic challenges are excluded, as for dissent. Returns None when
    no genuine challenge gave a verdict.
    """
    scores = [
        VERDICT_SCORES[c.verdict]
        for c in challenges
        if not c.sycophantic and c.verdict in VERDICT_SCORES
    ]
    if not scores:
        return None
    return sum(scores) / len(scores)


def _compute_confidence(
    intent: str | None,
    challenges: Sequence[ChallengeResult],
    rigor: float,
) -> float:
    """Epistemic confidence: domain cap x panel agreement, at most rigor.

    The domain cap bounds what any answer of this type can claim; panel
    agreement says how far the challengers back this one. Rigor caps the
    result when challengers deferred instead of testing the answer. With no
    verdicts, agreement counts as full, giving ``min(domain_cap, rigor)``.
    """
    agreement = _panel_agreement(challenges)
    supported = _domain_cap(intent) * (1.0 if agreement is None else agreement)
    return round(min(supported, rigor), 4)


def _extract_dissent(challenges: list[ChallengeResult]) -> str | None:
    """Extract dissent from non-sycophantic challenges.

    Preserves minority viewpoints that may be valuable even after
    the revision addressed them. Sycophantic challenges are excluded
    as they don't represent genuine disagreement.

    Returns formatted dissent string or None if no genuine dissent.
    """
    genuine = [c for c in challenges if not c.sycophantic]
    if not genuine:
        return None
    return "\n\n".join(f"[{c.model_ref}]: {c.content}" for c in genuine)


async def handle_commit(
    ctx: ConsensusContext,
    provider_manager: ProviderManager | None = None,
    *,
    classify: bool = False,
) -> None:
    """Execute the COMMIT phase of consensus.

    Extracts the decision from the revision, computes a confidence
    score based on challenge quality, and preserves dissent from
    genuine challenges.

    If ``classify=True`` and a provider_manager is given, makes an
    optional lightweight model call (cheapest model, JSON mode) to
    classify the decision into taxonomy fields (intent, category,
    genus). Falls back gracefully if classification fails.

    The context must already be in COMMIT state.

    Args:
        ctx: Consensus context (must be in COMMIT state).
        provider_manager: For taxonomy classification (optional).
        classify: Whether to attempt taxonomy classification.

    Raises:
        ConsensusError: If context is not in COMMIT state or
            required data (revision) is missing.
    """
    if ctx.state != ConsensusState.COMMIT:
        msg = f"handle_commit requires COMMIT state, got {ctx.state.value}"
        raise ConsensusError(msg)

    if ctx.revision is None:
        msg = "handle_commit requires a revision in context"
        raise ConsensusError(msg)

    ctx.decision = ctx.revision
    ctx.rigor = _compute_rigor(ctx.challenges)
    ctx.dissent = _extract_dissent(ctx.challenges)

    # Taxonomy classification (always attempt when provider available)
    intent: str | None = None
    if provider_manager is not None:
        taxonomy = await _classify_decision(ctx, provider_manager)
        if taxonomy:
            ctx.taxonomy = taxonomy
            intent = taxonomy.get("intent") or None
    elif classify:
        # Legacy path: explicit classify without provider is a no-op
        pass

    ctx.confidence = _compute_confidence(intent, ctx.challenges, ctx.rigor)


# Output allowances for the cheapest-model helper calls. Reasoning models
# (gpt-5-mini) count reasoning tokens here: classification measured 220-350
# tokens and follow-ups 625-910, so the old 200/1,000 limits returned empty
# responses and every decision fell back to the default domain cap.
_UTILITY_MAX_TOKENS = 2000
_FOLLOWUP_MAX_TOKENS = 4000


async def _classify_decision(
    ctx: ConsensusContext,
    provider_manager: ProviderManager,
) -> dict[str, str] | None:
    """Classify a decision into taxonomy fields.

    Uses the cheapest model with JSON mode. Returns None on failure.
    """
    from duh.consensus.json_extract import JSONExtractionError, extract_json

    models = provider_manager.list_selectable_models()
    if not models:
        return None

    cheapest = min(models, key=lambda m: m.input_cost_per_mtok)

    prompt = (
        "Classify this decision into taxonomy fields. "
        "Return ONLY a JSON object with these fields:\n"
        '- "intent": one of "factual", "judgment", "creative", '
        '"strategic", "technical", chosen by what the question asks:\n'
        "  factual: a verifiable fact with one correct answer\n"
        "  technical: how to build, choose, configure or fix technology "
        "(e.g. which database or framework to use)\n"
        "  creative: writing, design or other open-ended creative work\n"
        "  judgment: values, ethics or preferences without a technical answer\n"
        "  strategic: business or organizational direction, or bets on "
        "uncertain future outcomes\n"
        '- "category": a short topic label (e.g. "database", '
        '"security", "architecture")\n'
        '- "genus": a more specific classification (optional, '
        "can be null)\n\n"
        f"Question: {ctx.question}\n"
        f"Decision: {ctx.decision}"
    )

    try:
        response = await provider_manager.send(
            cheapest.model_ref,
            [PromptMessage(role="user", content=prompt)],
            max_tokens=_UTILITY_MAX_TOKENS,
            temperature=0.3,
            response_format={
                "additionalProperties": False,
                "properties": {
                    "category": {"type": "string"},
                    "genus": {"type": ["string", "null"]},
                    "intent": {
                        "enum": [
                            "factual",
                            "judgment",
                            "creative",
                            "strategic",
                            "technical",
                        ],
                        "type": "string",
                    },
                },
                "required": ["intent", "category", "genus"],
                "type": "object",
            },
        )
        data = extract_json(response.content)
        if data.get("intent") not in {
            "factual",
            "judgment",
            "creative",
            "strategic",
            "technical",
        }:
            return None
        return {
            "intent": str(data["intent"]),
            "category": str(data.get("category", "")),
            "genus": str(data.get("genus", "")) if data.get("genus") else "",
        }
    except (JSONExtractionError, ProviderError, ConfigError):
        return None


async def generate_overview(
    ctx: ConsensusContext,
    provider_manager: ProviderManager,
) -> str | None:
    """Generate a concise executive overview of the consensus decision.

    Uses the cheapest model with ~2000 max_tokens. Returns None on failure
    so callers can gracefully degrade.
    """
    models = provider_manager.list_selectable_models()
    if not models:
        return None

    cheapest = min(models, key=lambda m: m.input_cost_per_mtok)

    dissent_part = ""
    if ctx.dissent:
        dissent_part = f"\nDissenting view: {ctx.dissent}"

    prompt = (
        "Write an executive overview in at most 300 words of this consensus decision "
        "suitable for sharing on social media, a blog post, or LinkedIn. "
        "Cover the question asked, the key points of debate, and the "
        "conclusion reached. Write in a clear, engaging style. "
        "Do not use hashtags.\n\n"
        f"Question: {ctx.question}\n"
        f"Decision: {ctx.decision}\n"
        f"Confidence: {ctx.confidence:.0%}\n"
        f"Rigor: {ctx.rigor:.0%}\n"
        f"Rounds of debate: {len(ctx.round_history)}"
        f"{dissent_part}"
    )

    try:
        response = await provider_manager.send(
            cheapest.model_ref,
            [PromptMessage(role="user", content=prompt)],
            max_tokens=2000,
            temperature=0.5,
        )
        overview = response.content.strip()
        if overview:
            ctx.overview = overview
            return overview
        return None
    except (ProviderError, ConfigError):
        return None


async def generate_followups(
    ctx: ConsensusContext,
    provider_manager: ProviderManager,
    *,
    count: int = 3,
) -> list[str]:
    """Generate suggested follow-up questions based on the consensus.

    Uses the cheapest model with JSON mode to produce follow-up
    questions that dig deeper into the decision, explore gaps, or
    investigate related angles the user might care about.

    Returns an empty list on failure so callers can gracefully degrade.
    """
    import json as _json

    models = provider_manager.list_selectable_models()
    if not models:
        return []

    cheapest = min(models, key=lambda m: m.input_cost_per_mtok)

    challenges_summary = ""
    for ch in ctx.challenges:
        challenges_summary += f"\n- [{ch.model_ref}] ({ch.framing}): {ch.content[:200]}"

    prompt = (
        f"Given this consensus decision, suggest {count} follow-up questions "
        "the user should ask next. Each question should explore a different "
        "angle: deeper technical detail, practical implications, risks or "
        "edge cases, or related decisions that follow from this one.\n\n"
        "Make questions specific and actionable, not generic. They should "
        "build on the debate that happened, not repeat it.\n\n"
        f"Original question: {ctx.question}\n"
        f"Decision: {ctx.decision}\n"
        f"Confidence: {ctx.confidence:.0%}\n"
        f"Key challenges:{challenges_summary or ' (none)'}\n"
        f"Dissent: {ctx.dissent or 'None'}\n\n"
        f'Return JSON: {{"questions": ["question1", "question2", ...]}}'
    )

    try:
        response = await provider_manager.send(
            cheapest.model_ref,
            [PromptMessage(role="user", content=prompt)],
            max_tokens=_FOLLOWUP_MAX_TOKENS,
            temperature=0.7,
            response_format={
                "additionalProperties": False,
                "properties": {
                    "questions": {"items": {"type": "string"}, "type": "array"}
                },
                "required": ["questions"],
                "type": "object",
            },
        )
        data = _json.loads(response.content)
        if not isinstance(data, dict):
            return []
        questions = data.get("questions", [])
        if isinstance(questions, list):
            followups = [q for q in questions if isinstance(q, str)][:count]
            ctx.followups = followups
            return followups
        return []
    except (ProviderError, ConfigError, _json.JSONDecodeError):
        return []
