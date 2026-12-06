"""Health check endpoints."""

from __future__ import annotations

import time
from typing import Any

from fastapi import APIRouter, Request

router = APIRouter(tags=["health"])

_START_TIME = time.monotonic()


@router.get("/api/health")
async def health(request: Request) -> dict[str, Any]:
    """Liveness and static API capabilities, without database or provider calls."""
    capabilities: dict[str, Any] = {}
    if getattr(request.app.state, "include_engine_routes", False):
        capabilities["research_stream"] = {"version": 1, "path": "/ws/ask"}
        capabilities["budgets"] = {
            "usd": True,
            "total_tokens": True,
            "scope": "run",
            "preflight_reservations": True,
            "pricing_basis": "catalog",
            "uncertain_cost_reporting": True,
            "atomic_usage_settlement": True,
            "tool_cost_policy": "priced_native_or_free",
            "native_search_policy": "gemini25-grounded-prompt-v1",
        }
    if getattr(getattr(request.app.state, "config", None), "local_only", False):
        capabilities["local_only"] = {
            "version": 3,
            "response_journal": all(
                p.local_response_directory
                for p in request.app.state.config.providers.values()
                if p.enabled
            ),
            "research_tools": {
                "version": 1,
                "guided": request.app.state.config.tools.research,
                "max_rounds": request.app.state.config.tools.max_rounds,
                "mcp_search": request.app.state.config.tools.web_search.backend
                == "mcp",
                "source_reader": bool(
                    request.app.state.config.tools.web_read.connection_file
                ),
            },
            "context_limit": 65536,
            "max_output_tokens": request.app.state.config.cost.max_output_tokens,
            "token_limit": request.app.state.config.cost.token_hard_limit,
            "models": [
                f"{name}:{model}"
                for name, p in request.app.state.config.providers.items()
                if p.enabled
                for model in p.models
            ],
        }
    return {"status": "ok", "capabilities": capabilities}


@router.get("/api/health/detailed")
async def health_detailed(request: Request) -> dict[str, Any]:
    """Detailed health check with component status."""
    from duh import __version__

    checks: dict[str, Any] = {
        "status": "ok",
        "version": __version__,
        "uptime_seconds": round(time.monotonic() - _START_TIME, 1),
        "components": {},
    }

    # Database check
    try:
        db_factory = request.app.state.db_factory
        async with db_factory() as session:
            from sqlalchemy import text

            await session.execute(text("SELECT 1"))
        checks["components"]["database"] = {"status": "ok"}
    except Exception as e:
        checks["components"]["database"] = {"status": "error", "detail": str(e)}
        checks["status"] = "degraded"

    # Provider health checks
    pm = getattr(request.app.state, "provider_manager", None)
    if pm is not None:
        provider_statuses: dict[str, dict[str, str]] = {}
        for pid, provider in pm._providers.items():
            try:
                healthy = await provider.health_check()
                provider_statuses[pid] = {"status": "ok" if healthy else "unhealthy"}
            except Exception:
                provider_statuses[pid] = {"status": "error"}
        checks["components"]["providers"] = provider_statuses

        # If all providers are unhealthy, status is degraded
        if provider_statuses and all(
            v["status"] != "ok" for v in provider_statuses.values()
        ):
            checks["status"] = "degraded"

    return checks
