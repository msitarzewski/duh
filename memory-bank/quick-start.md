# Quick Start — Session Entry Point

## Budgeted research and complete citations — 2026-11-09

Duh's existing consensus engine and streaming API now retain complete citations from every tool iteration and research phase, including titles, snippets and provenance. Search leads are distinguished from native grounding, actual reader results and model-returned links. The thread API preserves these fields. Catalogs are not limited to a final model answer or a small source count.

`tools.max_rounds = 0` opts into research that continues until completion or enforced run-budget admission; ordinary default remains five. A zero-price model requires a token guard for this mode. Per-provider request deadlines remain, while an entire multi-call investigation no longer inherits one provider-call timer.

Native grounding remains financial-policy aware. Qualified direct Gemini2.5 endpoints reserve the complete possible injected context, the higher long-context token tier where applicable, and$0.035per grounded prompt; actual usage settles atomically. Failed or malformed receipts retain exposure. Free allowances are not presumed. Qualification expires before the announced December1model rerouting. Unqualified native routes retain ordinary generic search instead of silently incurring unpriced tool charges. [Official pricing](https://ai.google.dev/gemini-api/docs/pricing).

Validation:1729unit tests,mypy65sourcefiles,scopedRuff passed. Fixtures verify175returned links across12tool cycles and native fee/context admission, settlement and failure exposure; they do not prove actual175source research or universal provider/model quality. No dependency/schema migration, credentials, commit or publication.


## Guided research integration checkpoint — 2026-11-09

Configured tool rounds, maintained free DDGS and optional private local MCP source reading are implemented. OpenAI/Ollama histories preserve native calls/results and budget their arguments; placeholder completion is bounded. Backend1723/mypy65/Ruff14passed. A real local three-role discussion completed17responses/$0API and idempotent replay, but only2seed documents were saved despite26requested searches. Broad/150-source research parity and cross-model quality remain unqualified. Existing native grounded search/citations remain a separate profile; bounded paid use still requires tool-cost accounting. See [active context](activeContext.md#guided-web-research-and-source-reading--2026-11-09) and the README release note for integration/security details. No paid fallback/commit/publication.

## Local response-budget integration completed — 2026-11-09

The native consumer’s same saved all-local project completed its full workflow after the response-budget correction. Its independent reviewer finished normally at8366tokens, beyond the former8Kceiling; the completed discussion retained six genuine response receipts and zero APIcost. The original failed review and partial output remain preserved, never reclassified as an accepted round. Native downstream bounded support checks also retained/recovered their own incomplete replies without partial approval or resetting counters.

Duh local metadata permits16Koutput within64Kcontext; the consumer retains120Ktotalresearchtokens/serialmodels/no paidfallback. ProviderManager.output_token_limit shares requested/configured/model ceilings with dispatch and allthreecorepromptbuilders; remainingrunbudget can still lower admission. Backend1711unit tests/mypy65/Ruff/format5passed. Fiveexisting backend source/test paths integrated,65unrelateddirtypaths and existing owner work preserved; owned documentation tracked separately. Current running consumer qualified16Ktransport; prompt-guidance alignment was tested independently because that research server had already loaded its previous prompts. No provider-wide quality, human listening, publication, credential/schema/dependency change, commit or push is claimed.

## Local research response and prompt budgets — 2026-11-08 (T132)

Fixed a real independent-review truncation: LFM generated substantial hidden reasoning despite think=false, exhausting8K before its answer ended. The explicit local route now permits16Koutput within unchanged64Kcontext/120Ktotalrun cap. Length-truncated results remain failures with private raw receipts, never partial approved research. A separate prompt bug advertised32K regardless of dispatch admission; proposal/challenge/revision now share ProviderManager.output_token_limit with dispatch, respecting requested, configured and model ceilings. Guidance asks for brief reasoning and a complete final answer. Remaining run budget can lower admission further.

1711backend unit tests, mypy65sourcefiles and Ruff/format5files passed. The native consumer passed34focusedSwiftchecks, signedCloudDebug/canonicalinstall, and verified actual16Krequests. A real LFMreview then finished normally at8366tokens; finalresearchrevision/bookproduction qualification still running. The failed first run, same saved book, financial/retakehistory and unrelated dirty edits are preserved. No partial-result acceptance, paid fallback, authentication migration, schema/dependency change, commit/push or public release.

## Local reasoning response allowance — 2026-11-08 (T132)

A native consumer app’s new same-subject research exposed an actual LFM 8192-output failure: reasoning consumed most of the budget despite think=false. Local ModelInfo now permits16384 output tokens within unchanged64Kcontext; the consumer explicitly configures/checks16K and retains120Ktotalrun cap, serial inference/keep_alive0, raw receipt privacy and rejection of length-truncated results. No partial answer is accepted. Isolated backend regression/fullQA inprogress; native same-book retry after signed installation pending. Original failed3receipts and queuedbook preserved; no paidfallback, no counter reset/DB rescue. Only provider and its tests edited; unrelated dirty files hash-verified. No commit/push/release.

## Optional metadata and local response budgets — 2026-11-08

Local research keeps context and output budgets separate:64Kactive context,8Kmaximum main output,120Krun-token allowance. The installed models used in the live integration declared128Kcontext. The executive overview has a separate2Koutput budget and now requests at most300words; it is ancillary to the committed research decision.

A live round completed before its overview hit that2Klimit. Optional taxonomy/overview/followups now handle local ConfigError responses gracefully while retaining existing cost-limit propagation. Core incomplete responses still fail; private local request/response journals retain stop reasons and partial output before validation. Raw local receipts are600permissions in a700directory; no APIcredentials are attached to loopback generation.

Integration evidence: substantive proposal, distinct-model review and revision were recovered from the real committed round via consumer GETs, with zero extra inference and unchanged original failure/engine receipts. No successful ask was fabricated. This qualifies one local research workflow, not universal model quality or publication originality. Native consumer source retrieval and manuscript processing remain separate responsibilities.

1,708backend unit tests, mypy65files and changed-path Ruff passed. No commit, push, paid fallback or publication.


## Local research false-success correction — 2026-11-08

Live integration exposed a false completion: exhausted tool requests were returned as an answer and blank proposals/revisions could reach commit. The tool loop now requires text, respects the local provider’s two-round cap, and makes at most one budget-admitted final text call with tools disabled after tool exhaustion. Empty or continued-tool finalization fails. Consensus handlers reject empty/placeholder proposals and revisions. JSON schema/stop requests are forwarded by the local adapter; actual local model tool/thinking/context capabilities are checked.

1,703 unit tests, mypy65files and changed-path Ruff passed. Live source-based discussion quality after the final fix has not yet been qualified. Earlier local HTTP200/COMMIT evidence contained an empty answer and is not accepted as product success. Raw attempts/usage were retained; no paid fallback, commit or publication.


## Explicit local-only Ollama research — 2026-11-08

An opt-in `local_only = true` configuration rejects enabled cloud providers and requires a finite token limit. A local provider uses the fixed `http://127.0.0.1:11434/v1` endpoint and an explicit installed-model allowlist, verified against Ollama metadata. The existing adapter sends bounded native Ollama requests with a capability-checked64K context, at most4,096 output tokens, serial execution and `keep_alive: 0`. No cloud catalog/model fallback is used. Local model metadata reports zero API price and local execution; this does not price hardware or electricity.

JSON schema and stop requirements are forwarded, and tool/thinking support is checked against actual model descriptors. `/api/health` advertises the version2 local policy, allowlisted model references and token limit without inference. Local `/api/ask` requires one non-decomposed round and an explicit token budget no larger than the configured cap; a USD request budget is rejected. Generic free web search may still use the network. Hosts requiring credential isolation should launch with `PYTHON_DOTENV_DISABLED=1` and a minimal environment. Existing paid-provider behavior and financial holds remain unchanged.

Verification:1,701 unit tests passed, mypy65files and changed-path Ruff passed. Live model quality and latency remain separate acceptance checks. No commit or publication performed.


## Budget-compatible automatic selection — 2026-11-06

Automatic selection now uses the same active-budget eligibility policy as pre-send admission. Proposal, review, classification, refinement, synthesis, voting and memory-summary selectors omit native-search billing routes and unqualified pricing when their active budget cannot bound them. Public model discovery still returns the complete registered catalog. Explicit incompatible panel/proposer/reviewer selections fail before a proposal or sibling can incur cost; requests are never silently rerouted after an authentication failure.

The dispatch guard remains authoritative and shares its reason function with selection. Existing reservation/settlement, unknown exposure, endpoint qualification and paid-tool controls remain unchanged. Six new offline regression cases reproduce the selection/admission mismatch, preserve unbounded and token-only behavior, keep discovery intact and prove explicit rejection before any call. Three existing mock-based suites now stub the new selection interface.

Verification:1,865 backend tests passed;12opt-inloadtests excluded. Mypy checked65sourcefiles;Ruff and formatting passed. No dependency/schema/version change, frontend edit, key-value inspection, inference trial, deployment or publication. Prior uncommitted work is preserved through isolated before-image/hash guards. Live provider/billing and product quality remain separate acceptance work.

Prior dated checkpoints below are historical.


## Budget integration — 2026-11-05

Implemented in an isolated copy after owner approval: atomic usage validation/settlement; distinct known, uncertain and total exposure across consensus, REST/WS/MCP, thread JSON, Python client and frontend; explicit free-or-rejected budgeted tool policy; truthful static health discovery. Unknown/overridden provider pricing is unqualified for bounded calls. Existing run-budget machinery and all unrelated working-tree changes are preserved. No schema migration, dependency/version change, provider call, credential-value inspection, deployment, commit or publication was performed by this batch.

Verification before final provider-endpoint additions: 1,807 backend tests passed with 12 opt-in load tests excluded; 31 Python client tests and 211 frontend tests passed; mypy for 65 source files, Ruff, TypeScript and frontend build passed. Final adapter qualification results are recorded in the completion entry below. Public documentation contains only reusable source behavior and evidence; private consumer implementations and operational access details stay out of this repository's memory.

Next: preserve source hash equivalence through guarded integration, then independently qualify provider pricing/billing assumptions and live production. Static health capabilities do not prove that an inference provider is configured or reachable. Prior modernization and release gates remain open.

**Last Updated**: 2026-10-29

---

## Where We Are

The security foundation and shared-engine/run-scoped-usage implementation are approved. Shared-engine source revision `0a4dc9f` is merged in PR #25; public CI and installed-source/export verification passed. Package metadata remains 0.6.0; no new release number was assigned.

- Latest checks: 1,733 Python tests passed; 12 load tests excluded; mypy for 65 source files, Ruff/formatting, and Docker smoke on Python 3.11 passed. Frontend source is unchanged by this batch; the preceding security batch recorded 204 frontend tests.
- Improvements: one typed public consensus API with compatibility adapters; isolated run budgets with child-task accounting; refinement cost retention; validated framing keys; occurrence-aware contribution usage; and fatal sink/iterator cleanup. Existing authentication, provider deadlines, sandbox boundaries, and installation fixes remain.
- Scope, compatibility, and remaining work: `memory-bank/tasks/2026-10/261029_shared-engine.md`; preceding security record: `memory-bank/tasks/2026-10/261029_security-foundation.md`.
- Repository license: AGPL-3.0 (`LICENSE:1`). Public documentation omits credentials, personal data, live infrastructure access, and restricted downstream details.

## Starting a Session

1. `memory-bank/activeContext.md#approved-shared-engine-and-run-scoped-usage` — current approved scope and rollout status.
2. `memory-bank/tasks/2026-10/README.md` — current monthly record.
3. `memory-bank/techContext.md#shared-engine-and-run-scoped-usage-2026-10-29` — implementation patterns and compatibility changes.
4. `memory-bank/decisions.md#2026-10-29-one-public-engine-and-run-scoped-usage` — approved design choices.

Use the older roadmap as planning history; it does not mean later modernization batches are complete.

## Project Commands

```bash
# CLI
duh ask "question"                         # standard consensus
duh ask "question" --decompose             # decompose into subtasks
duh ask "question" --protocol voting       # voting protocol
duh ask "question" --protocol auto         # auto-classify task type
duh ask "question" --tools                 # tool-augmented reasoning
duh feedback <thread_id> --result good     # record outcome
duh recall "query"                         # search past decisions
duh threads                                # list threads
duh show <thread_id>                       # show thread details
duh models                                 # list available models
duh cost                                   # show cost summary
duh serve                                  # start REST API + web UI
duh serve --reload                         # dev mode with hot reload
duh mcp                                    # start MCP server
duh batch questions.txt                    # batch mode
duh export <thread_id> --format json       # export thread
duh backup /path/to/backup.json           # backup database
duh restore /path/to/backup.json          # restore database
duh user-create                           # create user account
duh user-list                             # list users

# Backend Development
uv sync                                    # install deps
PYTHON_DOTENV_DISABLED=1 uv run pytest tests/ -v  # isolated test configuration
uv run mypy src/duh/                       # type check
uv run ruff check --fix src/ tests/        # lint + fix
uv run ruff format src/ tests/             # format
uv run alembic upgrade head                # run migrations

# Frontend Development
cd web && npm ci                           # install deps
cd web && npm run dev                      # Vite dev server; proxy config: web/vite.config.ts
cd web && npm run build                    # production build to dist/
cd web && npm test                         # run Vitest tests
cd web && npx tsc --noEmit                 # TypeScript check

# Docker
docker compose up                          # full stack on :8080
```

## Key Files

| Area | Files |
|------|-------|
| CLI | `src/duh/cli/app.py`, `src/duh/cli/display.py` |
| Consensus | `src/duh/consensus/engine.py`, `src/duh/consensus/machine.py`, `src/duh/consensus/handlers.py` |
| Voting | `src/duh/consensus/voting.py`, `src/duh/consensus/classifier.py` |
| Decomposition | `src/duh/consensus/decompose.py`, `src/duh/consensus/scheduler.py`, `src/duh/consensus/synthesis.py` |
| Tools | `src/duh/tools/base.py`, `src/duh/tools/registry.py`, `src/duh/tools/augmented_send.py` |
| Tool impls | `src/duh/tools/web_search.py`, `src/duh/tools/code_exec.py`, `src/duh/tools/file_read.py` |
| Providers | `src/duh/providers/base.py`, `anthropic.py`, `openai.py`, `google.py`, `mistral.py`, `perplexity.py` |
| Memory | `src/duh/memory/models.py`, `repository.py`, `context.py`, `summary.py` |
| Config | `src/duh/config/schema.py`, `src/duh/config/loader.py` |
| Core | `src/duh/core/errors.py`, `src/duh/core/retry.py` |
| REST API | `src/duh/api/app.py`, `src/duh/api/middleware.py`, `src/duh/api/routes/` |
| Auth/RBAC | `src/duh/api/auth.py`, `src/duh/api/rbac.py` |
| Monitoring | `src/duh/api/metrics.py`, `src/duh/api/health.py` |
| Backup | `src/duh/memory/backup.py` |
| MCP Server | `src/duh/mcp/server.py` |
| Client | `client/src/duh_client/client.py` |
| Migrations | `alembic/versions/001_v01_baseline.py` through `005_v05_users.py` |
| Frontend theme | `web/src/theme/duh-theme.css` (22 CSS vars, dark/light), `web/src/theme/animations.css` (keyframes + `.duh-prose`) |
| Markdown | `web/src/components/shared/Markdown.tsx` (react-markdown + highlight.js + mermaid lazy) |
| Frontend API | `web/src/api/client.ts`, `web/src/api/websocket.ts`, `web/src/api/types.ts` |
| Frontend stores | `web/src/stores/consensus.ts`, `threads.ts`, `decision-space.ts`, `preferences.ts` |
| Consensus UI | `web/src/components/consensus/ConsensusPanel.tsx`, `QuestionInput.tsx`, `PhaseCard.tsx`, `StreamingText.tsx` |
| Threads UI | `web/src/components/threads/ThreadBrowser.tsx`, `ThreadDetail.tsx` |
| Decision Space | `web/src/components/decision-space/DecisionSpace.tsx`, `Scene3D.tsx`, `DecisionCloud.tsx` |
| Layout | `web/src/components/layout/Shell.tsx`, `Sidebar.tsx`, `TopBar.tsx` |
| Shared | `web/src/components/shared/GlassPanel.tsx`, `GlowButton.tsx`, `Badge.tsx`, `PageTransition.tsx`, `Markdown.tsx` |
| Pages | `web/src/pages/ConsensusPage.tsx`, `ThreadsPage.tsx`, `DecisionSpacePage.tsx`, `PreferencesPage.tsx` |
| Vitest config | `web/vitest.config.ts`, `web/src/test-setup.ts` |
| Frontend tests | `web/src/__tests__/shared-components.test.tsx`, `stores.test.ts`, `api-client.test.ts`, `websocket.test.ts`, `consensus-components.test.tsx` |

### Key Architecture Patterns

- **Provider deadlines and cancellation**: `src/duh/providers/base.py:24` and `src/duh/providers/base.py:43`
- **HTTP/WS authentication**: `src/duh/api/auth.py:139`
- **Provider adapter**: `src/duh/providers/openai.py` — template for new adapters
- **CLI command**: `src/duh/cli/app.py` — Click commands, async wrappers
- **Config schema**: `src/duh/config/schema.py` — Pydantic models with defaults
- **Repository**: `src/duh/memory/repository.py` — async CRUD, flush-not-commit
- **Consensus loop**: `src/duh/consensus/engine.py:237` — `run_consensus()` typed result/events; `src/duh/cli/app.py:276` retains the eight-tuple compatibility adapter
- **Usage scope**: `src/duh/providers/manager.py:165` — per-run ledger with nested child accounting and a shared parent hard budget
- **Incremental storage**: `src/duh/memory/persist.py:37` — common public storage adapter around typed engine events
- **REST route**: `src/duh/api/routes/ask.py` — FastAPI endpoint wrapping consensus
- **MCP tool**: `src/duh/mcp/server.py` — direct Python calls, no REST dependency
- **Frontend component**: `web/src/components/shared/GlassPanel.tsx` — glassmorphism pattern
- **Zustand store**: `web/src/stores/consensus.ts` — WebSocket-driven state machine
- **3D visualization**: `web/src/components/decision-space/DecisionCloud.tsx` — InstancedMesh point cloud
