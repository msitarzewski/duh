# Memory Bank — Table of Contents

## Budget-compatible automatic selection — 2026-11-06

Automatic selection now uses the same active-budget eligibility policy as pre-send admission. Proposal, review, classification, refinement, synthesis, voting and memory-summary selectors omit native-search billing routes and unqualified pricing when their active budget cannot bound them. Public model discovery still returns the complete registered catalog. Explicit incompatible panel/proposer/reviewer selections fail before a proposal or sibling can incur cost; requests are never silently rerouted after an authentication failure.

The dispatch guard remains authoritative and shares its reason function with selection. Existing reservation/settlement, unknown exposure, endpoint qualification and paid-tool controls remain unchanged. Six new offline regression cases reproduce the selection/admission mismatch, preserve unbounded and token-only behavior, keep discovery intact and prove explicit rejection before any call. Three existing mock-based suites now stub the new selection interface.

Verification:1,865 backend tests passed;12opt-inloadtests excluded. Mypy checked65sourcefiles;Ruff and formatting passed. No dependency/schema/version change, frontend edit, key-value inspection, inference trial, deployment or publication. Prior uncommitted work is preserved through isolated before-image/hash guards. Live provider/billing and product quality remain separate acceptance work.

Prior dated checkpoints below are historical.


## Latest continuation — 2026-11-05

Read [active context](activeContext.md#budget-integration--2026-11-05), [cost management](../docs/concepts/cost-management.md#run-admission-and-unresolved-usage-2026-11-05), [API receipts](../docs/api-reference.md#budget-receipts) and the [dated continuation](tasks/2026-10/README.md#november-continuation--2026-11-05). Earlier rollout records below retain their original dates and acceptance scope.

## Core Files
- [projectbrief.md](./projectbrief.md) — Vision, tenets, architecture, build sequence
- [techContext.md](./techContext.md) — Tech stack decisions with rationale (Python, Docker, SQLAlchemy, frontend, tools, etc.)
- [decisions.md](./decisions.md) — Architectural decisions, including approved security and shared-engine/usage consolidation
- [activeContext.md](./activeContext.md) — Current state (2026-10-29), verified shared-engine source rollout
- [progress.md](./progress.md) — Milestone tracking, what's built, what's next
- [competitive-landscape.md](./competitive-landscape.md) — Research on existing tools, frameworks, and academic work
- [quick-start.md](./quick-start.md) — Current session entry point, public engine/usage interfaces, validation, and key file references
- [v03-build-status.md](./v03-build-status.md) — v0.3 build status, all 17 tasks complete

## Context Files
- [setup.md](./setup.md) — Original GPT-5.2 conversation that sparked the project

## Roadmap
- [roadmap.md](./roadmap.md) — Full versioned roadmap v1.5 (Phase 0 through 1.0, AI-time estimates, testing mandate, self-building milestone)

## Agent Team Analyses (Supporting Material)
- [tmp-product-strategy.md](./tmp-product-strategy.md) — Product strategist: releases, go-to-market, pricing
- [tmp-systems-architecture.md](./tmp-systems-architecture.md) — Systems architect: project structure, provider interface, state machine, SQLAlchemy models, Docker
- [tmp-devils-advocate.md](./tmp-devils-advocate.md) — Devil's advocate: scope creep, risks, "why not just..." challenges
- [tmp-research-analysis.md](./tmp-research-analysis.md) — Research analyst: competitive cross-reference, prior art, Self-MoA finding, recommendations

## Tasks

- [tasks/2026-10/README.md](./tasks/2026-10/README.md) — October 2026 approved modernization batches and rollout status
- [tasks/2026-10/261029_shared-engine.md](./tasks/2026-10/261029_shared-engine.md) — Approved shared engine, compatibility adapters, scoped accounting, and rollout status
- [tasks/2026-10/261029_security-foundation.md](./tasks/2026-10/261029_security-foundation.md) — Applied security foundation; validation and remaining work
- [tasks/2026-02/README.md](./tasks/2026-02/README.md) — February 2026 monthly summary
- [tasks/2026-02/150215_project-scaffolding.md](./tasks/2026-02/150215_project-scaffolding.md) — v0.1 Task 1: project scaffolding
- [tasks/2026-02/150215_core-errors.md](./tasks/2026-02/150215_core-errors.md) — v0.1 Task 2: core error hierarchy
- [tasks/2026-02/150215_provider-interface.md](./tasks/2026-02/150215_provider-interface.md) — v0.1 Task 3: provider adapter interface
- [tasks/2026-02/150215_configuration.md](./tasks/2026-02/150215_configuration.md) — v0.1 Task 4: configuration
- [tasks/2026-02/170217_v04-web-ui.md](./tasks/2026-02/170217_v04-web-ui.md) — v0.4: Web UI implementation (React, Three.js, WebSocket)
- [tasks/2026-03/README.md](./tasks/2026-03/README.md) — March 2026 monthly summary (password reset, refinement, citations, thread parity, PDF overhaul)
- [tasks/2026-06/README.md](./tasks/2026-06/README.md) — June 2026 monthly summary
- [tasks/2026-06/260621_token-usage-tracking.md](./tasks/2026-06/260621_token-usage-tracking.md) — token usage end-to-end + npm wrapper
- [tasks/2026-06/260622_model-catalog-refresh.md](./tasks/2026-06/260622_model-catalog-refresh.md) — catalog refresh, refresh tool, OpenAI/Anthropic temperature fixes
- [tasks/2026-06/260622_incremental-persistence.md](./tasks/2026-06/260622_incremental-persistence.md) — IncrementalPersister + REST unification
- [tasks/2026-06/260622_cloudflare-glm-provider.md](./tasks/2026-06/260622_cloudflare-glm-provider.md) — Cloudflare Workers AI + Zhipu GLM-5.2
- [tasks/2026-06/260622_unified-consensus-report.md](./tasks/2026-06/260622_unified-consensus-report.md) — shared ConsensusReport + overview in history
- [tasks/2026-06/260622_temperature-self-heal.md](./tasks/2026-06/260622_temperature-self-heal.md) — cross-provider self-healing temperature retry

## Phase 0 Code (not memory bank — in repo root)
- `phase0/` — Benchmark framework (config, models, prompts, methods, questions, runner, judge, analyze)
- `results/` — gitignored, generated by benchmark runs
