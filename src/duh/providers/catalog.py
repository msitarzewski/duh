"""Centralized model catalog for all providers.

One file to update when models change.  Each provider imports its
models from here instead of defining its own ``_KNOWN_MODELS`` list.
"""

from __future__ import annotations

from typing import Any

from duh.providers.base import ModelCapability

# ── Per-provider default capabilities ──────────────────────────

PROVIDER_CAPS: dict[str, ModelCapability] = {
    "anthropic": (
        ModelCapability.TEXT
        | ModelCapability.STREAMING
        | ModelCapability.SYSTEM_PROMPT
        | ModelCapability.JSON_MODE
        | ModelCapability.WEB_SEARCH
    ),
    "openai": (
        ModelCapability.TEXT
        | ModelCapability.STREAMING
        | ModelCapability.SYSTEM_PROMPT
        | ModelCapability.JSON_MODE
    ),
    "google": (
        ModelCapability.TEXT
        | ModelCapability.STREAMING
        | ModelCapability.SYSTEM_PROMPT
        | ModelCapability.JSON_MODE
        | ModelCapability.WEB_SEARCH
    ),
    "mistral": (
        ModelCapability.TEXT
        | ModelCapability.STREAMING
        | ModelCapability.SYSTEM_PROMPT
        | ModelCapability.JSON_MODE
    ),
    "perplexity": (
        ModelCapability.TEXT
        | ModelCapability.STREAMING
        | ModelCapability.SYSTEM_PROMPT
        | ModelCapability.JSON_MODE
        | ModelCapability.WEB_SEARCH
    ),
    # Cloudflare Workers AI (OpenAI-compatible endpoint), e.g. DeepSeek V4.1 Flash
    "cloudflare": (
        ModelCapability.TEXT
        | ModelCapability.STREAMING
        | ModelCapability.SYSTEM_PROMPT
        | ModelCapability.JSON_MODE
    ),
}

# ── Model catalog keyed by provider_id ─────────────────────────

MODEL_CATALOG: dict[str, list[dict[str, Any]]] = {
    "anthropic": [
        {
            "model_id": "claude-opus-5-6",
            "display_name": "Claude Opus 5.6",
            "context_window": 1_000_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 4.00,
            "output_cost_per_mtok": 20.00,
        },
        {
            "model_id": "claude-sonnet-5-6",
            "display_name": "Claude Sonnet 5.6",
            "context_window": 1_000_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 2.00,
            "output_cost_per_mtok": 10.00,
        },
        {
            "model_id": "claude-haiku-5-5",
            "display_name": "Claude Haiku 5.5",
            "context_window": 1_000_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 0.10,
            "output_cost_per_mtok": 0.50,
            "long_context_threshold": 100_000,
            "long_input_multiplier": 5.0,
            "long_output_multiplier": 5.0,
        },
        {
            "model_id": "claude-opus-4-8",
            "display_name": "Claude Opus 4.8",
            "context_window": 1_000_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 5.00,
            "output_cost_per_mtok": 25.00,
        },
        {
            "model_id": "claude-opus-4-7",
            "display_name": "Claude Opus 4.7",
            "context_window": 1_000_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 5.00,
            "output_cost_per_mtok": 25.00,
        },
        {
            "model_id": "claude-opus-4-6",
            "display_name": "Claude Opus 4.6",
            "context_window": 1_000_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 5.00,
            "output_cost_per_mtok": 25.00,
        },
        {
            "model_id": "claude-sonnet-4-6",
            "display_name": "Claude Sonnet 4.6",
            "context_window": 1_000_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 3.00,
            "output_cost_per_mtok": 15.00,
        },
        {
            "model_id": "claude-haiku-4-5-20251001",
            "display_name": "Claude Haiku 4.5",
            "context_window": 200_000,
            "max_output_tokens": 64_000,
            "input_cost_per_mtok": 1.00,
            "output_cost_per_mtok": 5.00,
        },
    ],
    "openai": [
        {
            "model_id": "gpt-6.1-terra",
            "display_name": "GPT-6.1 Terra",
            "context_window": 1_050_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 1.00,
            "output_cost_per_mtok": 5.00,
            "cached_input_cost_per_mtok": 0.05,
            "cache_write_cost_per_mtok": 1.25,
            "long_context_threshold": 272_000,
            "long_input_multiplier": 2.0,
            "long_output_multiplier": 1.5,
        },
        {
            "model_id": "gpt-6-luna",
            "display_name": "GPT-6 Luna",
            "context_window": 1_050_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 0.10,
            "output_cost_per_mtok": 0.50,
            "cached_input_cost_per_mtok": 0.01,
            "cache_write_cost_per_mtok": 0.125,
            "long_context_threshold": 272_000,
            "long_input_multiplier": 2.0,
            "long_output_multiplier": 1.5,
        },
        {
            "model_id": "gpt-5.5",
            "display_name": "GPT-5.5",
            "context_window": 1_050_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 5.00,
            "output_cost_per_mtok": 30.00,
            "cached_input_cost_per_mtok": 0.5,
            "long_context_threshold": 272_000,
            "long_input_multiplier": 2.0,
            "long_output_multiplier": 1.5,
        },
        {
            "model_id": "gpt-5.4",
            "display_name": "GPT-5.4",
            "context_window": 1_050_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 2.50,
            "output_cost_per_mtok": 15.00,
            "cached_input_cost_per_mtok": 0.25,
            "long_context_threshold": 272_000,
            "long_input_multiplier": 2.0,
            "long_output_multiplier": 1.5,
        },
        {
            "model_id": "gpt-5.4-mini",
            "display_name": "GPT-5.4 mini",
            "context_window": 400_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 0.75,
            "output_cost_per_mtok": 4.50,
            "cached_input_cost_per_mtok": 0.075,
        },
        {
            "model_id": "gpt-5.2",
            "display_name": "GPT-5.2",
            "context_window": 400_000,
            "max_output_tokens": 128_000,
            "input_cost_per_mtok": 1.75,
            "output_cost_per_mtok": 14.00,
            "cached_input_cost_per_mtok": 0.175,
        },
    ],
    "google": [
        {
            "model_id": "gemini-helium",
            "display_name": "Gemini Helium",
            "context_window": 1_048_576,
            "max_output_tokens": 65_536,
            "input_cost_per_mtok": 1.50,
            "output_cost_per_mtok": 7.50,
        },
        {
            # Half this price through 2026-12-31. The standard price keeps budgets safe.
            "model_id": "gemini-3.8-flash",
            "display_name": "Gemini 3.8 Flash",
            "context_window": 1_048_576,
            "max_output_tokens": 65_536,
            "input_cost_per_mtok": 1.50,
            "output_cost_per_mtok": 7.50,
        },
        {
            # Google answers these requests with Gemini 3.6 Flash; priced to match.
            "model_id": "gemini-3.5-flash",
            "display_name": "Gemini 3.5 Flash",
            "context_window": 1_048_576,
            "max_output_tokens": 65_536,
            "input_cost_per_mtok": 1.50,
            "output_cost_per_mtok": 7.50,
        },
        {
            "model_id": "gemini-3.5-flash-lite",
            "display_name": "Gemini 3.5 Flash-Lite",
            "context_window": 1_048_576,
            "max_output_tokens": 65_536,
            "input_cost_per_mtok": 0.30,
            "output_cost_per_mtok": 2.50,
        },
        {
            "model_id": "gemini-3.1-pro-preview",
            "display_name": "Gemini 3.1 Pro (Preview)",
            "context_window": 1_048_576,
            "max_output_tokens": 65_536,
            "input_cost_per_mtok": 2.00,
            "output_cost_per_mtok": 12.00,
            "long_context_threshold": 200_000,
            "long_input_multiplier": 2.0,
            "long_output_multiplier": 1.5,
        },
        {
            "model_id": "gemini-3-flash-preview",
            "display_name": "Gemini 3 Flash (Preview)",
            "context_window": 1_048_576,
            "max_output_tokens": 65_536,
            "input_cost_per_mtok": 0.50,
            "output_cost_per_mtok": 3.00,
        },
    ],
    "mistral": [
        {
            "model_id": "mistral-large-latest",
            "display_name": "Mistral Large",
            "context_window": 1_048_576,
            "max_output_tokens": 32_000,
            "input_cost_per_mtok": 0.7,
            "output_cost_per_mtok": 2.1,
        },
        {
            "model_id": "mistral-medium-latest",
            "display_name": "Mistral Medium",
            "context_window": 262_144,
            "max_output_tokens": 32_000,
            "input_cost_per_mtok": 1.5,
            "output_cost_per_mtok": 7.5,
        },
        {
            "model_id": "mistral-small-latest",
            "display_name": "Mistral Small",
            "context_window": 262_144,
            "max_output_tokens": 32_000,
            "input_cost_per_mtok": 0.15,
            "output_cost_per_mtok": 0.6,
        },
        {
            "model_id": "codestral-latest",
            "display_name": "Codestral",
            "context_window": 256_000,
            "max_output_tokens": 32_000,
            "input_cost_per_mtok": 0.3,
            "output_cost_per_mtok": 0.9,
        },
    ],
    "perplexity": [
        {
            "model_id": "sonar",
            "display_name": "Sonar",
            "context_window": 128_000,
            "max_output_tokens": 8_192,
            "input_cost_per_mtok": 1.0,
            "output_cost_per_mtok": 1.0,
        },
        {
            "model_id": "sonar-pro",
            "display_name": "Sonar Pro",
            "context_window": 200_000,
            "max_output_tokens": 8_192,
            "input_cost_per_mtok": 3.0,
            "output_cost_per_mtok": 15.0,
        },
        {
            "model_id": "sonar-reasoning-pro",
            "display_name": "Sonar Reasoning Pro",
            "context_window": 128_000,
            "max_output_tokens": 8_192,
            "input_cost_per_mtok": 2.0,
            "output_cost_per_mtok": 8.0,
        },
        {
            "model_id": "sonar-deep-research",
            "display_name": "Sonar Deep Research",
            "context_window": 128_000,
            "max_output_tokens": 8_192,
            "input_cost_per_mtok": 2.0,
            "output_cost_per_mtok": 8.0,
        },
    ],
    "cloudflare": [
        {
            # DeepSeek V4.1 Flash served on Cloudflare Workers AI. Replaces
            # GLM-5.2, which Workers AI retired on 2026-11-20. Pricing/context
            # per the Workers AI model page (max_output not published; conservative).
            "model_id": "@cf/deepseek-ai/deepseek-v4.1-flash-1017",
            "display_name": "DeepSeek V4.1 Flash (Cloudflare)",
            "context_window": 1_048_576,
            "max_output_tokens": 32_768,
            "input_cost_per_mtok": 0.30,
            "output_cost_per_mtok": 1.20,
            "cached_input_cost_per_mtok": 0.006,
        },
    ],
}

# ── OpenAI reasoning models (no temperature support) ───────────

NO_TEMPERATURE_MODELS: set[str] = {
    "o3",
    "o3-mini",
    "o4-mini",
    "gpt-5",
    "gpt-5-nano",
    "gpt-5.2",
    "gpt-5.4",
    "gpt-5.5",
    "gpt-6-luna",
    "gpt-6.1-terra",
}

# ── OpenAI models that take reasoning_effort ───────────────────
# Dedicated reasoning models (o3, o4-mini) always reason at full capacity.

REASONING_EFFORT_MODELS: set[str] = {
    "gpt-5",
    "gpt-5-nano",
    "gpt-5.2",
    "gpt-5.4",
    "gpt-5.5",
    "gpt-6-luna",
    "gpt-6.1-terra",
}

# Chat Completions rejects function tools on these unless reasoning is off.
# GPT-6.2 Sol can't turn it off, so it can't be listed until duh uses the
# Responses API.
TOOLS_WITHOUT_REASONING_MODELS: set[str] = {"gpt-6-luna", "gpt-6.1-terra"}

# ── Anthropic models that reject the temperature param ─────────
# Claude 4.7 and later deprecated `temperature`; older models (Opus 4.6,
# Sonnet 4.6, Haiku 4.5) still accept it. Verified empirically.

ANTHROPIC_NO_TEMPERATURE_MODELS: set[str] = {
    "claude-opus-5-6",
    "claude-sonnet-5-6",
    "claude-haiku-5-5",
    "claude-opus-4-8",
    "claude-opus-4-7",
}

# ── Google Search grounding with a flat fee per prompt (USD) ───
# Only a flat fee can be reserved up front, so only these models may search
# natively in a budgeted run. Empty because Gemini 3 and later bill for every
# query the model decides to make.

GROUNDING_FEE_PER_PROMPT: dict[str, float] = {}

# ── Providers that are challenger-only (not proposer-eligible) ──

CHALLENGER_ONLY_PROVIDERS: set[str] = {"perplexity"}


def cheapest_model_id(models: list[dict[str, Any]]) -> str:
    """The cheapest catalog model, for health checks that only need a reply."""
    return str(min(models, key=lambda m: m["input_cost_per_mtok"])["model_id"])
