"""MCP server for duh consensus engine."""

from __future__ import annotations

from mcp.server import Server
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, TextContent, Tool

server = Server("duh")


def _get_tools() -> list[Tool]:
    """Define the MCP tools."""
    return [
        Tool(
            name="duh_ask",
            description=(
                "Run multi-model consensus on a question. "
                "Returns a decision that multiple LLMs agree on."
            ),
            inputSchema={
                "type": "object",
                "properties": {
                    "question": {
                        "type": "string",
                        "description": "The question to get consensus on",
                    },
                    "protocol": {
                        "type": "string",
                        "enum": ["consensus", "voting", "auto"],
                        "default": "consensus",
                        "description": "Protocol to use",
                    },
                    "rounds": {
                        "type": "integer",
                        "default": 3,
                        "description": "Max consensus rounds",
                    },
                    "budget": {
                        "type": "number",
                        "exclusiveMinimum": 0,
                        "description": "Maximum spend in USD for this execution",
                    },
                    "token_budget": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "Maximum combined input and output tokens",
                    },
                },
                "required": ["question"],
            },
        ),
        Tool(
            name="duh_recall",
            description="Search past consensus decisions by keyword.",
            inputSchema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Search query",
                    },
                    "limit": {
                        "type": "integer",
                        "default": 10,
                        "description": "Max results",
                    },
                },
                "required": ["query"],
            },
        ),
        Tool(
            name="duh_threads",
            description="List past consensus threads.",
            inputSchema={
                "type": "object",
                "properties": {
                    "status": {
                        "type": "string",
                        "enum": ["active", "complete", "failed"],
                        "description": "Filter by status",
                    },
                    "limit": {
                        "type": "integer",
                        "default": 20,
                        "description": "Max results",
                    },
                },
            },
        ),
    ]


@server.list_tools()  # type: ignore[no-untyped-call, untyped-decorator]
async def list_tools() -> list[Tool]:
    """List available MCP tools."""
    return _get_tools()


@server.call_tool()  # type: ignore[untyped-decorator]
async def call_tool(name: str, arguments: dict) -> list[TextContent] | CallToolResult:  # type: ignore[type-arg]
    """Handle tool calls."""
    if name == "duh_ask":
        return await _handle_ask(arguments)
    elif name == "duh_recall":
        return await _handle_recall(arguments)
    elif name == "duh_threads":
        return await _handle_threads(arguments)
    else:
        return [TextContent(type="text", text=f"Unknown tool: {name}")]


async def _handle_ask(args: dict) -> list[TextContent] | CallToolResult:  # type: ignore[type-arg]
    """Run consensus and return decision."""
    import json

    from duh.cli.app import _setup_providers
    from duh.config.loader import load_config
    from duh.consensus.engine import run_consensus

    question = args["question"]
    protocol = args.get("protocol", "consensus")
    rounds = args.get("rounds", 3)

    config = load_config()
    config.general.max_rounds = rounds
    pm = await _setup_providers(config)

    from duh.core.errors import CostLimitExceededError, TokenLimitExceededError

    with pm.usage_scope(
        budget=args.get("budget"), token_budget=args.get("token_budget")
    ) as ledger:
        try:
            if protocol == "voting":
                from duh.consensus.voting import run_voting

                result = await run_voting(
                    question, pm, aggregation=config.voting.aggregation
                )
                payload = {
                    "decision": result.decision,
                    "confidence": result.confidence,
                    "rigor": result.rigor,
                    "votes": len(result.votes),
                    "cost": pm.total_cost,
                    "usage": pm.usage_snapshot.to_wire(),
                }
            else:
                consensus_result = await run_consensus(question, config, pm)
                payload = {
                    "decision": consensus_result.decision,
                    "confidence": consensus_result.confidence,
                    "rigor": consensus_result.rigor,
                    "dissent": consensus_result.dissent,
                    "cost": consensus_result.usage.cost_usd,
                    "usage": consensus_result.usage.to_wire(),
                }
            return [TextContent(type="text", text=json.dumps(payload))]
        except Exception as exc:
            code = (
                "budget_exhausted"
                if isinstance(exc, (CostLimitExceededError, TokenLimitExceededError))
                else "consensus_failed"
            )
            return CallToolResult(
                isError=True,
                content=[
                    TextContent(
                        type="text",
                        text=json.dumps(
                            {
                                "code": code,
                                "message": str(exc)
                                if code == "budget_exhausted"
                                else "Consensus failed.",
                                "usage": ledger.snapshot().to_wire(),
                            }
                        ),
                    )
                ],
            )


async def _handle_recall(args: dict) -> list[TextContent]:  # type: ignore[type-arg]
    """Search past decisions."""
    import json

    from duh.cli.app import _create_db
    from duh.config.loader import load_config
    from duh.memory.repository import MemoryRepository

    query = args["query"]
    limit = args.get("limit", 10)

    config = load_config()
    factory, engine = await _create_db(config)

    async with factory() as session:
        repo = MemoryRepository(session)
        threads = await repo.search(query, limit=limit)
        results = []
        for thread in threads:
            await session.refresh(thread, ["decisions"])
            entry: dict[str, object] = {
                "thread_id": thread.id,
                "question": thread.question,
                "status": thread.status,
            }
            if thread.decisions:
                latest = thread.decisions[-1]
                entry["decision"] = latest.content[:200]
                entry["confidence"] = latest.confidence
                entry["rigor"] = latest.rigor
            results.append(entry)

    await engine.dispose()
    return [TextContent(type="text", text=json.dumps(results))]


async def _handle_threads(args: dict) -> list[TextContent]:  # type: ignore[type-arg]
    """List threads."""
    import json

    from duh.cli.app import _create_db
    from duh.config.loader import load_config
    from duh.memory.repository import MemoryRepository

    status = args.get("status")
    limit = args.get("limit", 20)

    config = load_config()
    factory, engine = await _create_db(config)

    async with factory() as session:
        repo = MemoryRepository(session)
        thread_list = await repo.list_threads(status=status, limit=limit)
        results = [
            {
                "thread_id": t.id,
                "question": t.question[:100],
                "status": t.status,
                "created_at": t.created_at.isoformat(),
            }
            for t in thread_list
        ]

    await engine.dispose()
    return [TextContent(type="text", text=json.dumps(results))]


async def run_server() -> None:
    """Start the MCP server on stdio."""
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream,
            write_stream,
            server.create_initialization_options(),
        )
