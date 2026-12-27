# Cost Management

## Budget-compatible automatic selection — 2026-11-06

Automatic selection now uses the same active-budget eligibility policy as pre-send admission. Proposal, review, classification, refinement, synthesis, voting and memory-summary selectors omit native-search billing routes and unqualified pricing when their active budget cannot bound them. Public model discovery still returns the complete registered catalog. Explicit incompatible panel/proposer/reviewer selections fail before a proposal or sibling can incur cost; requests are never silently rerouted after an authentication failure.

The dispatch guard remains authoritative and shares its reason function with selection. Existing reservation/settlement, unknown exposure, endpoint qualification and paid-tool controls remain unchanged. Six new offline regression cases reproduce the selection/admission mismatch, preserve unbounded and token-only behavior, keep discovery intact and prove explicit rejection before any call. Three existing mock-based suites now stub the new selection interface.

Verification:1,865 backend tests passed;12opt-inloadtests excluded. Mypy checked65sourcefiles;Ruff and formatting passed. No dependency/schema/version change, frontend edit, key-value inspection, inference trial, deployment or publication. Prior uncommitted work is preserved through isolated before-image/hash guards. Live provider/billing and product quality remain separate acceptance work.

Prior dated checkpoints below are historical.


duh tracks every token spent across all providers and gives you full visibility into costs. The philosophy: show, don't hide.

## Per-model costs

Every model has known input and output costs per million tokens. When a model responds, duh calculates:

```
cost = (input_tokens / 1,000,000) * input_cost_per_mtok
     + (output_tokens / 1,000,000) * output_cost_per_mtok
```

Costs are accumulated per-provider and globally across the session.

## Running cost display

During consensus, duh shows the running cost after each round:

```
Round 1/3 | 6 models | $0.0342 | 4.2s
```

Disable this with:

```toml
[cost]
show_running_cost = false
```

## Warn threshold

When cumulative cost exceeds the warn threshold, duh displays a warning. Default: $1.00.

```toml
[cost]
warn_threshold = 1.00
```

## Hard limit

When cumulative cost exceeds the hard limit, duh stops immediately and raises `CostLimitExceededError`. Default: $10.00.

```toml
[cost]
hard_limit = 10.00
```

Set to `0` to disable the hard limit (not recommended for production use).

## Checking cumulative costs

View total spending across all stored sessions:

```bash
duh cost
```

```
Total cost: $1.2345
Total tokens: 45,230 input + 32,100 output

By model:
  anthropic:claude-opus-4-6: $0.8200 (15 calls)
  openai:gpt-5.2: $0.3145 (12 calls)
  openai:gpt-6-luna: $0.1000 (8 calls)
```

This reads from the database, so it covers every saved run, including failed ones. See [`duh cost`](../cli/cost.md) for what the total leaves out.

## Tips for cost-effective usage

- **Fewer rounds**: Set `max_rounds = 1` for simple questions. Multi-round is most valuable for complex, nuanced topics.
- **Cheaper challengers**: Challenger output cost doesn't need to match the proposer. GPT-6.1 Terra costs $5/Mtok output, against $30 for GPT-5.5.
- **Local challengers**: Use Ollama models for challenges (free). See the [Local Models guide](../guides/local-models.md).
- **Hard limits**: Set a hard limit appropriate for your budget to prevent runaway costs.

## Typical costs per query

Costs vary based on question complexity and response length. Rough estimates for a single-round consensus with Claude Opus 4.6 and GPT-5.2:

| Component | Typical cost |
|-----------|-------------|
| Proposer (Claude Opus 4.6) | $0.02 - $0.05 |
| 2 Challengers (GPT-5.2) | $0.01 - $0.03 |
| Reviser (Claude Opus 4.6) | $0.02 - $0.05 |
| **Total per round** | **$0.03 - $0.10** |

Multi-round consensus multiplies this by the number of rounds (typically 1-3).

## Next steps

- [CLI Reference: cost](../cli/cost.md) -- Cost command details
- [Config Reference](../reference/config-reference.md) -- All cost configuration options

## Run admission and unresolved usage (2026-11-05)

`ProviderManager.send` reserves a conservative input bound plus bounded output before awaiting the provider. Concurrent child calls share their run's ledger and cannot reserve the same allowance. REST `budget` (USD) and `token_budget` (combined input/output tokens) tighten configured limits; a positive configured limit cannot be raised by a request. A zero configured limit disables that configured bound, not an explicit request bound. Output is clamped to remaining allowance. This supersedes the historical post-call-only hard-limit description above.

A reservation settles only after token counters, cache categories, rates and computed cost validate. Timeout, cancellation, malformed usage and unknown completion retain unresolved exposure. Known invoices stay separate from those holds, including a reported invoice that unexpectedly exceeds admission; such a breach stops further calls and retains the actual accounting. Never reinterpret a hold as an invoice or release it merely because the consensus produced an answer.

Usage receipts appear in successful results, REST execution errors, WebSocket events, MCP results and stored thread `usage_json`:

```json
{
  "input_tokens": 120,
  "output_tokens": 60,
  "cost_usd": 0.001,
  "uncertain_cost_usd": 0.004,
  "exposure_cost_usd": 0.005,
  "usage_final": false
}
```

`exposure_cost_usd = cost_usd + uncertain_cost_usd`; `usage_final` means zero unresolved cost. It does not certify research quality or reconcile a provider invoice externally. Older stored threads can have absent/null receipt fields; consumers must retain that unknown status. No database migration is required. The web cost ticker shows unresolved exposure separately. Aggregate historical contribution costs are not a substitute for a run's complete exposure receipt.

Budgeted calls disable hidden SDK retries. Paid native search runs only on a route with a flat price per prompt. No current model has one (Gemini 3 bills each search it decides to run), so budgeted calls use generic search tools. Tools require an explicit trusted `budget_safe` declaration; arbitrary or unpriced tools are rejected before execution. The built-in file reader and the web search tool's `auto`, `brave` and `duckduckgo` backends qualify; Tavily and code execution do not. Brave Search API fees are billed to the operator's own `BRAVE_API_KEY` and are an operator cost, deliberately outside run budgets. Unbudgeted behavior remains compatible. A custom plugin's declaration is a trust assertion, not an operating-system sandbox or audited price quote.

Pricing is catalog based, not a provider-side billing cap. Unknown model pricing and unqualified custom provider endpoints cannot establish a bounded request. Official endpoint/model catalog assumptions still require maintenance when providers change prices or billing behavior. Budget accounting is independent of provider quality, credentials, availability and deployment readiness.

See [API budget and health fields](../api-reference.md#budget-receipts) and [Python error receipts](../python-client.md#budget-receipts).
