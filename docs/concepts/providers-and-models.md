# Providers and Models

## What's a provider?

A provider is an adapter that connects duh to an LLM API. Each provider implements a common protocol (`ModelProvider`) that handles:

- Listing available models with metadata (context window, pricing, capabilities)
- Sending prompts and receiving responses
- Streaming responses chunk-by-chunk
- Health checks to verify credentials

duh ships with five built-in providers:

| Provider | API | Models |
|----------|-----|--------|
| **Anthropic** | `api.anthropic.com` | Claude Opus 5.6, Claude Sonnet 5.6, Claude Haiku 5.5, Claude Opus 4.8, Claude Opus 4.7, Claude Opus 4.6, Claude Sonnet 4.6, Claude Haiku 4.5 |
| **OpenAI** | `api.openai.com` | GPT-6.1 Terra, GPT-6 Luna, GPT-5.5, GPT-5.4, GPT-5.4 mini, GPT-5.2 |
| **Google** | `generativelanguage.googleapis.com` | Gemini Helium, Gemini 3.8 Flash, Gemini 3.5 Flash, Gemini 3.5 Flash-Lite, Gemini 3.1 Pro, Gemini 3 Flash |
| **Mistral** | `api.mistral.ai` | Mistral Large, Mistral Medium, Mistral Small, Codestral |
| **Perplexity** | `api.perplexity.ai` | Sonar, Sonar Pro, Sonar Reasoning Pro, Sonar Deep Research (challenger-only) |

## Supported models

Prices are the providers' list prices, checked in December 2026, except Perplexity's: it no longer publishes prices for these models, so those are older figures. Some models charge more for long prompts, and duh accounts for that: Claude Haiku 5.5 above 100K tokens, Gemini 3.1 Pro above 200K and most GPT models above 272K.

### Anthropic (Claude)

| Model | Context | Max Output | Input $/Mtok | Output $/Mtok |
|-------|---------|------------|-------------|---------------|
| Claude Opus 5.6 | 1M | 128K | $4.00 | $20.00 |
| Claude Sonnet 5.6 | 1M | 128K | $2.00 | $10.00 |
| Claude Haiku 5.5 | 1M | 128K | $0.10 | $0.50 |
| Claude Opus 4.8 | 1M | 128K | $5.00 | $25.00 |
| Claude Opus 4.7 | 1M | 128K | $5.00 | $25.00 |
| Claude Opus 4.6 | 1M | 128K | $5.00 | $25.00 |
| Claude Sonnet 4.6 | 1M | 128K | $3.00 | $15.00 |
| Claude Haiku 4.5 | 200K | 64K | $1.00 | $5.00 |

### OpenAI (GPT)

| Model | Context | Max Output | Input $/Mtok | Output $/Mtok |
|-------|---------|------------|-------------|---------------|
| GPT-6.1 Terra | 1M | 128K | $1.00 | $5.00 |
| GPT-6 Luna | 1M | 128K | $0.10 | $0.50 |
| GPT-5.5 | 1M | 128K | $5.00 | $30.00 |
| GPT-5.4 | 1M | 128K | $2.50 | $15.00 |
| GPT-5.4 mini | 400K | 128K | $0.75 | $4.50 |
| GPT-5.2 | 400K | 128K | $1.75 | $14.00 |

### Google (Gemini)

| Model | Context | Max Output | Input $/Mtok | Output $/Mtok |
|-------|---------|------------|-------------|---------------|
| Gemini Helium | 1M | 66K | $1.50 | $7.50 |
| Gemini 3.8 Flash | 1M | 66K | $1.50 | $7.50 |
| Gemini 3.5 Flash | 1M | 66K | $1.50 | $7.50 |
| Gemini 3.5 Flash-Lite | 1M | 66K | $0.30 | $2.50 |
| Gemini 3.1 Pro (Preview) | 1M | 66K | $2.00 | $12.00 |
| Gemini 3 Flash (Preview) | 1M | 66K | $0.50 | $3.00 |

### Mistral

| Model | Context | Max Output | Input $/Mtok | Output $/Mtok |
|-------|---------|------------|-------------|---------------|
| Mistral Large | 1M | 32K | $0.70 | $2.10 |
| Mistral Medium | 262K | 32K | $1.50 | $7.50 |
| Mistral Small | 262K | 32K | $0.15 | $0.60 |
| Codestral | 256K | 32K | $0.30 | $0.90 |

### Perplexity (challenger-only)

All Perplexity models are search-grounded and marked as **challenger-only** -- they participate in the CHALLENGE phase but are never selected as proposers.

| Model | Context | Max Output | Input $/Mtok | Output $/Mtok |
|-------|---------|------------|-------------|---------------|
| Sonar | 128K | 8K | $1.00 | $1.00 |
| Sonar Pro | 200K | 8K | $3.00 | $15.00 |
| Sonar Reasoning Pro | 128K | 8K | $2.00 | $8.00 |
| Sonar Deep Research | 128K | 8K | $2.00 | $8.00 |

## Model selection strategy

duh automatically selects models for each phase:

**Proposer selection**: The model with the highest output cost per million tokens is chosen as the proposer, using cost as a proxy for capability. Models marked as `proposer_eligible=False` (e.g. Perplexity's search-grounded models) are excluded from proposer selection. With every provider configured, GPT-5.5 proposes.

**Challenger selection**: Models different from the proposer are preferred (cross-model challenges are more effective). Challengers are sorted by output cost (strongest first) and the top N are selected (default: 2). If not enough different models exist, the proposer model fills remaining slots for same-model ensemble. All models (including challenger-only models) can participate as challengers.

**Helper steps**: Classifying a question, splitting it into subtasks, and writing overviews, summaries and follow-up suggestions go to the model with the lowest input cost. If it fails, for example because its provider retired it, duh tries the next cheapest, up to three models.

**Reviser**: Always the same model that proposed, since it's revising its own work.

## Controlling model selection

You can control which models participate in consensus:

**Panel** -- Restrict to a subset of models. Only models in the panel are considered for both proposer and challenger roles:

```bash
duh ask --panel anthropic:claude-opus-4-6,openai:gpt-5.2 "Your question"
```

Or in config:

```toml
[consensus]
panel = ["anthropic:claude-opus-4-6", "openai:gpt-5.2", "google:gemini-3.1-pro-preview"]
```

**Proposer override** -- Force a specific model as proposer:

```bash
duh ask --proposer openai:gpt-5.2 "Your question"
```

**Challenger override** -- Force specific challenger models:

```bash
duh ask --challengers google:gemini-3.1-pro-preview,perplexity:sonar-pro "Your question"
```

These options are also available in the REST API and WebSocket interface.

## Model capabilities

All built-in models support:

- **TEXT** -- Text generation
- **STREAMING** -- Incremental response delivery
- **SYSTEM_PROMPT** -- System message support
- **JSON_MODE** -- Structured JSON output

Additional capability flags exist for future use: **TOOL_USE** and **VISION**.

## OpenAI-compatible providers

The OpenAI provider supports any API that implements the OpenAI chat completions interface. This includes:

- **Ollama** -- Local models via `http://localhost:11434/v1`
- **LM Studio** -- Local models via `http://localhost:1234/v1`
- **vLLM** -- Self-hosted inference
- **Azure OpenAI** -- Microsoft's hosted OpenAI models
- **Any OpenAI-compatible API**

Configure via `base_url` in the provider config:

```toml
[providers.openai]
base_url = "http://localhost:11434/v1"
```

See the [Local Models guide](../guides/local-models.md) for detailed setup instructions.

## Model references

Throughout duh, models are identified by their **model reference** (`model_ref`): a `provider_id:model_id` string.

Examples:

- `anthropic:claude-opus-4-6`
- `openai:gpt-5.2`
- `openai:llama3.1:70b` (Ollama model via OpenAI provider)

Model references appear in CLI output, cost tracking, thread history, and the Python API.

## Keeping the model list current

Providers retire models and change prices, so the list needs regular attention. Every week a GitHub workflow compares it with two public price lists, LiteLLM and models.dev, and keeps one issue open while something needs a look: a model that is retired or about to be, a price or limit that neither list agrees with, or a new model. It uses no API keys and never edits the list itself.

To run the same check from a clone of the repository:

```bash
uv run python scripts/refresh_catalog.py
```

Add `--live` to also send one small request to each model you have a key for, which costs a few cents at most. That is the only sure way to find out that a model has stopped answering.

## Next steps

- [Local Models](../guides/local-models.md) -- Set up Ollama or LM Studio
- [How Consensus Works](how-consensus-works.md) -- How models are used in the protocol
- [Cost Management](cost-management.md) -- Per-model cost tracking
