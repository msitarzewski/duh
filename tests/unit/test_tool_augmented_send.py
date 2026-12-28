"""Tests for tool-augmented send."""

from __future__ import annotations

import json
from typing import Any

import pytest

from duh.core.errors import ConsensusError
from duh.providers.base import (
    ModelInfo,
    ModelResponse,
    PromptMessage,
    TokenUsage,
    ToolCallData,
)
from duh.tools.augmented_send import tool_augmented_send
from duh.tools.registry import ToolRegistry

# ── Mock provider for tool use ──────────────────────────────────────


class _ToolMockProvider:
    """Provider that returns tool calls then a final text response."""

    def __init__(self, responses: list[ModelResponse]) -> None:
        self._responses = list(responses)
        self._call_idx = 0
        self.call_log: list[dict[str, Any]] = []

    @property
    def provider_id(self) -> str:
        return "tool-mock"

    async def list_models(self) -> list[ModelInfo]:
        return []

    async def send(
        self,
        messages: list[PromptMessage],
        model_id: str,
        *,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        stop_sequences: list[str] | None = None,
        response_format: str | None = None,
        tools: list[dict[str, object]] | None = None,
        web_search: bool = False,
    ) -> ModelResponse:
        self.call_log.append(
            {"messages": list(messages), "tools": tools, "model_id": model_id}
        )
        idx = min(self._call_idx, len(self._responses) - 1)
        self._call_idx += 1
        return self._responses[idx]

    async def stream(self, *args: Any, **kwargs: Any) -> Any:
        raise NotImplementedError

    async def health_check(self) -> bool:
        return True


def _model_info() -> ModelInfo:
    from duh.providers.base import ModelCapability

    return ModelInfo(
        provider_id="tool-mock",
        model_id="m1",
        display_name="Mock",
        capabilities=ModelCapability.TEXT,
        context_window=128_000,
        max_output_tokens=4096,
        input_cost_per_mtok=0.0,
        output_cost_per_mtok=0.0,
    )


def _text_response(text: str) -> ModelResponse:
    return ModelResponse(
        content=text,
        model_info=_model_info(),
        usage=TokenUsage(input_tokens=10, output_tokens=5),
        finish_reason="stop",
        latency_ms=1.0,
    )


def _tool_response(tool_name: str, args: dict[str, Any]) -> ModelResponse:
    return ModelResponse(
        content="",
        model_info=_model_info(),
        usage=TokenUsage(input_tokens=10, output_tokens=5),
        finish_reason="tool_use",
        latency_ms=1.0,
        tool_calls=[
            ToolCallData(
                id="tc-1",
                name=tool_name,
                arguments=json.dumps(args),
            )
        ],
    )


# ── Mock tool ───────────────────────────────────────────────────────


class _EchoTool:
    # This synthetic local tool has no external provider charge.
    budget_safe = True

    @property
    def name(self) -> str:
        return "echo"

    @property
    def description(self) -> str:
        return "Echoes input"

    @property
    def parameters_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {"text": {"type": "string"}},
        }

    async def execute(self, **kwargs: Any) -> str:
        return f"Echo: {kwargs.get('text', '')}"


# ── Tests ───────────────────────────────────────────────────────────


class TestToolAugmentedSend:
    async def test_no_tool_calls_passthrough(self) -> None:
        """When response has no tool calls, return it directly."""
        provider = _ToolMockProvider([_text_response("Hello")])
        registry = ToolRegistry()
        registry.register(_EchoTool())

        result = await tool_augmented_send(
            provider,
            "m1",
            [PromptMessage(role="user", content="Hi")],
            registry,
        )

        assert result.content == "Hello"
        assert len(provider.call_log) == 1

    async def test_tool_call_then_text(self) -> None:
        """Tool call executed, result fed back, final text returned."""
        provider = _ToolMockProvider(
            [
                _tool_response("echo", {"text": "world"}),
                _text_response("Done: Echo: world"),
            ]
        )
        registry = ToolRegistry()
        registry.register(_EchoTool())

        result = await tool_augmented_send(
            provider,
            "m1",
            [PromptMessage(role="user", content="Echo test")],
            registry,
        )

        assert result.content == "Done: Echo: world"
        assert len(provider.call_log) == 2
        # Second call should include tool result
        second_msgs = provider.call_log[1]["messages"]
        assert any("Echo: world" in m.content for m in second_msgs)

    async def test_max_rounds_limit(self) -> None:
        """Stops after max_tool_rounds even if still getting tool calls."""
        # Always returns tool calls
        provider = _ToolMockProvider([_tool_response("echo", {"text": "loop"})] * 5)
        registry = ToolRegistry()
        registry.register(_EchoTool())

        with pytest.raises(ConsensusError, match="final answer"):
            await tool_augmented_send(
                provider,
                "m1",
                [PromptMessage(role="user", content="Loop test")],
                registry,
                max_tool_rounds=3,
            )
        assert len(provider.call_log) == 4
        assert provider.call_log[-1]["tools"] is None

    async def test_tool_limit_finalizes_without_tools_and_retains_usage(self) -> None:
        provider = _ToolMockProvider(
            [
                _tool_response("echo", {"text": "source"}),
                _text_response("Final sourced answer"),
            ]
        )
        registry = ToolRegistry()
        registry.register(_EchoTool())
        result = await tool_augmented_send(
            provider,
            "m1",
            [PromptMessage(role="user", content="Question")],
            registry,
            max_tool_rounds=1,
        )
        assert result.content == "Final sourced answer"
        assert len(provider.call_log) == 2 and provider.call_log[-1]["tools"] is None
        assert result.usage.total_tokens > 0

    async def test_blank_response_is_not_a_research_answer(self) -> None:
        provider = _ToolMockProvider([_text_response("\n\n")])
        with pytest.raises(ConsensusError, match="empty answer"):
            await tool_augmented_send(
                provider,
                "m1",
                [PromptMessage(role="user", content="Question")],
                ToolRegistry(),
            )

    async def test_empty_registry_passthrough(self) -> None:
        """With no tools registered, no tool defs sent, text returned."""
        provider = _ToolMockProvider([_text_response("No tools")])
        registry = ToolRegistry()

        result = await tool_augmented_send(
            provider,
            "m1",
            [PromptMessage(role="user", content="Hi")],
            registry,
        )

        assert result.content == "No tools"
        # Tools param should be None when registry is empty
        assert provider.call_log[0]["tools"] is None

    async def test_tool_definitions_passed(self) -> None:
        """Tool definitions are passed to the provider."""
        provider = _ToolMockProvider([_text_response("Ok")])
        registry = ToolRegistry()
        registry.register(_EchoTool())

        await tool_augmented_send(
            provider,
            "m1",
            [PromptMessage(role="user", content="Hi")],
            registry,
        )

        tools = provider.call_log[0]["tools"]
        assert tools is not None
        assert len(tools) == 1
        assert tools[0]["name"] == "echo"

    async def test_missing_tool_error_handled(self) -> None:
        """Tool call for non-existent tool returns error result."""
        provider = _ToolMockProvider(
            [
                _tool_response("nonexistent", {}),
                _text_response("Handled error"),
            ]
        )
        registry = ToolRegistry()
        registry.register(_EchoTool())

        result = await tool_augmented_send(
            provider,
            "m1",
            [PromptMessage(role="user", content="Bad tool")],
            registry,
        )

        assert result.content == "Handled error"
        # Second call should include error message
        second_msgs = provider.call_log[1]["messages"]
        assert any("not found" in m.content for m in second_msgs)

    async def test_multiple_tool_calls(self) -> None:
        """Multiple tool calls in a single response."""
        multi_response = ModelResponse(
            content="",
            model_info=_model_info(),
            usage=TokenUsage(input_tokens=10, output_tokens=5),
            finish_reason="tool_use",
            latency_ms=1.0,
            tool_calls=[
                ToolCallData(
                    id="tc-1",
                    name="echo",
                    arguments=json.dumps({"text": "a"}),
                ),
                ToolCallData(
                    id="tc-2",
                    name="echo",
                    arguments=json.dumps({"text": "b"}),
                ),
            ],
        )
        provider = _ToolMockProvider([multi_response, _text_response("Both done")])
        registry = ToolRegistry()
        registry.register(_EchoTool())

        result = await tool_augmented_send(
            provider,
            "m1",
            [PromptMessage(role="user", content="Multi")],
            registry,
        )

        assert result.content == "Both done"
        second_msgs = provider.call_log[1]["messages"]
        tool_result_msg = [m for m in second_msgs if "Echo: a" in m.content]
        assert len(tool_result_msg) == 1


async def test_managed_tool_rounds_account_all_calls_and_stop_before_next_call():
    from duh.core.errors import CostLimitExceededError
    from duh.providers.manager import ProviderManager

    class PricedToolProvider(_ToolMockProvider):
        async def list_models(self):
            from dataclasses import replace

            return [replace(_model_info(), input_cost_per_mtok=1)]

    provider = PricedToolProvider(
        [
            _tool_response("echo", {"text": "first"}),
            _text_response("Done"),
        ]
    )
    pm = ProviderManager(cost_hard_limit=5)
    await pm.register(provider)
    registry = ToolRegistry()
    registry.register(_EchoTool())
    messages = [PromptMessage("user", "Q")]
    with pm.usage_scope():
        response = await tool_augmented_send(
            provider, "m1", messages, registry, provider_manager=pm
        )
        assert len(provider.call_log) == 2
        assert response.usage.input_tokens == pm.total_input_tokens == 20
        assert response.usage.output_tokens == pm.total_output_tokens == 10
        assert response.tool_calls[0].name == "echo"

    provider._call_idx = 0
    provider.call_log.clear()
    # The first prompt fits, but growing tool context does not.
    definitions = [
        {
            "name": td.name,
            "description": td.description,
            "parameters": td.parameters_schema,
        }
        for td in registry.list_definitions()
    ]
    bound = pm.estimate_input_tokens(messages, tools=definitions)
    with (
        pm.usage_scope(budget=(bound + 1) / 1_000_000),
        pytest.raises(CostLimitExceededError),
    ):
        await tool_augmented_send(
            provider, "m1", messages, registry, provider_manager=pm
        )
    assert len(provider.call_log) == 1


async def test_budgeted_tool_loop_rejects_unpriced_tools_before_execution():
    from dataclasses import replace
    from unittest.mock import AsyncMock

    from duh.providers.base import budgeted_call
    from duh.providers.manager import ProviderManager
    from duh.tools.base import ToolCall

    class PricedProvider(_ToolMockProvider):
        async def list_models(self):
            return [replace(_model_info(), input_cost_per_mtok=1)]

    class UnpricedTool(_EchoTool):
        # Inheriting a free implementation while overriding execute is not an
        # explicit declaration that the replacement has no external cost.
        execute = AsyncMock(return_value="Must not run")

    tool = UnpricedTool()
    provider = PricedProvider([_tool_response("echo", {}), _text_response("Rejected")])
    manager = ProviderManager(cost_hard_limit=5)
    await manager.register(provider)
    registry = ToolRegistry()
    registry.register(tool)
    with manager.usage_scope():
        await tool_augmented_send(
            provider,
            "m1",
            [PromptMessage("user", "Synthetic tool test")],
            registry,
            provider_manager=manager,
        )
    tool.execute.assert_not_awaited()
    assert provider.call_log[0]["tools"] is None
    assert "no accounted cost bound" in provider.call_log[1]["messages"][-1].content
    assert not budgeted_call.get()
    # Existing nonbudgeted plugin behavior is unchanged.
    result = await registry.execute(ToolCall("direct", "echo", {}))
    assert not result.is_error
    tool.execute.assert_awaited_once()


@pytest.mark.parametrize("finish", ["return", "error", "cancel"])
async def test_tool_execution_budget_context_is_scoped_and_reset(finish):
    import asyncio
    from dataclasses import replace

    from duh.providers.base import budgeted_call
    from duh.providers.manager import ProviderManager

    contexts = []

    class ContextTool(_EchoTool):
        budget_safe = True

        async def execute(self, **kwargs):
            contexts.append(budgeted_call.get())
            if finish == "error":
                raise RuntimeError("Synthetic tool error")
            if finish == "cancel":
                raise asyncio.CancelledError
            return "Synthetic free result"

    class PricedProvider(_ToolMockProvider):
        async def list_models(self):
            return [replace(_model_info(), input_cost_per_mtok=1)]

    provider = PricedProvider([_tool_response("echo", {}), _text_response("Done")])
    manager = ProviderManager(cost_hard_limit=5)
    await manager.register(provider)
    registry = ToolRegistry()
    registry.register(ContextTool())
    with manager.usage_scope():
        if finish == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await tool_augmented_send(
                    provider,
                    "m1",
                    [PromptMessage("user", "Synthetic")],
                    registry,
                    provider_manager=manager,
                )
        else:
            await tool_augmented_send(
                provider,
                "m1",
                [PromptMessage("user", "Synthetic")],
                registry,
                provider_manager=manager,
            )
    assert contexts == [True]
    assert not budgeted_call.get()


async def test_managed_tavily_tool_is_rejected_before_any_http_or_backend_call():
    from dataclasses import replace
    from unittest.mock import AsyncMock, patch

    from duh.config.schema import WebSearchConfig
    from duh.providers.manager import ProviderManager
    from duh.tools.web_search import WebSearchTool

    class PricedProvider(_ToolMockProvider):
        async def list_models(self):
            return [replace(_model_info(), input_cost_per_mtok=1)]

    provider = PricedProvider(
        [
            _tool_response("web_search", {"query": "Synthetic query"}),
            _text_response("Done"),
        ]
    )
    manager = ProviderManager(cost_hard_limit=5)
    await manager.register(provider)
    registry = ToolRegistry()
    tool = WebSearchTool(
        WebSearchConfig(backend="tavily", api_key="synthetic-test-key")
    )
    registry.register(tool)
    with (
        patch.object(tool, "_search_tavily", new_callable=AsyncMock) as tavily,
        patch("urllib.request.urlopen") as http,
        manager.usage_scope(),
    ):
        await tool_augmented_send(
            provider,
            "m1",
            [PromptMessage("user", "Synthetic")],
            registry,
            provider_manager=manager,
        )
    tavily.assert_not_awaited()
    http.assert_not_called()
    assert provider.call_log[0]["tools"] is None


async def test_budgeted_registry_allows_file_read_but_rejects_arbitrary_code(tmp_path):
    from unittest.mock import AsyncMock, patch

    from duh.config.schema import CodeExecutionConfig
    from duh.providers.base import budgeted_call
    from duh.tools.base import ToolCall
    from duh.tools.code_exec import CodeExecutionTool
    from duh.tools.file_read import FileReadTool

    local = tmp_path / "synthetic.txt"
    local.write_text("Synthetic free local data")
    registry = ToolRegistry()
    registry.register(FileReadTool(allowed_dir=str(tmp_path)))
    code = CodeExecutionTool(CodeExecutionConfig(enabled=True))
    registry.register(code)
    token = budgeted_call.set(True)
    try:
        file = await registry.execute(
            ToolCall("file", "file_read", {"path": str(local)})
        )
        assert not file.is_error and file.content == "Synthetic free local data"
        with patch.object(code, "_run_code", new_callable=AsyncMock) as run:
            result = await registry.execute(
                ToolCall("code", "code_execution", {"code": "print(1)"})
            )
        run.assert_not_awaited()
        assert result.is_error and "no accounted cost bound" in result.content
    finally:
        budgeted_call.reset(token)


async def test_tool_execution_keeps_ancestor_budget_context_after_return():
    from duh.providers.base import budgeted_call

    class ScopedFreeTool(_EchoTool):
        budget_safe = True

        async def execute(self, **kwargs):
            assert budgeted_call.get()
            return "Synthetic free result"

    registry = ToolRegistry()
    registry.register(ScopedFreeTool())
    provider = _ToolMockProvider([_tool_response("echo", {}), _text_response("Done")])
    token = budgeted_call.set(True)
    try:
        await tool_augmented_send(
            provider,
            "m1",
            [PromptMessage("user", "Synthetic")],
            registry,
        )
        assert budgeted_call.get(), "Nested execution must not reset its ancestor scope"
    finally:
        budgeted_call.reset(token)
    assert not budgeted_call.get()


async def test_configured_rounds_allow_investigation_beyond_two_calls() -> None:
    provider = _ToolMockProvider(
        [
            _tool_response("echo", {"text": "lead one"}),
            _tool_response("echo", {"text": "lead two"}),
            _tool_response("echo", {"text": "lead three"}),
            _text_response("Supported answer"),
        ]
    )
    registry = ToolRegistry(max_rounds=4, research=True)
    registry.register(_EchoTool())
    result = await tool_augmented_send(
        provider, "m1", [PromptMessage(role="user", content="Research this")], registry
    )
    assert result.content == "Supported answer"
    assert len(provider.call_log) == 4
    assert len(result.tool_calls or []) == 3
    guidance = provider.call_log[0]["messages"][0].content
    assert "starting points" in guidance
    assert "Rephrase empty or irrelevant searches" in guidance
    assert "website quota" in guidance


async def test_research_proposal_gets_one_reminder_before_actual_tools() -> None:
    provider = _ToolMockProvider(
        [
            _text_response("Premature answer"),
            _tool_response("echo", {"text": "actual evidence"}),
            _text_response("Investigated answer"),
        ]
    )
    registry = ToolRegistry(research=True)
    registry.register(_EchoTool())
    result = await tool_augmented_send(
        provider,
        "m1",
        [PromptMessage(role="user", content="Research")],
        registry,
        require_research=True,
    )
    assert result.content == "Investigated answer"
    assert len(provider.call_log) == 3


async def test_research_cannot_claim_success_without_investigation() -> None:
    provider = _ToolMockProvider([_text_response("No tools used")])
    registry = ToolRegistry(research=True)
    registry.register(_EchoTool())
    with pytest.raises(ConsensusError, match="did not investigate"):
        await tool_augmented_send(
            provider,
            "m1",
            [PromptMessage(role="user", content="Research")],
            registry,
            require_research=True,
        )
    assert len(provider.call_log) == 2


async def test_research_moves_from_search_results_to_document_reading() -> None:
    class Search(_EchoTool):
        budget_safe = True

        @property
        def name(self) -> str:
            return "web_search"

    class Reader(_EchoTool):
        budget_safe = True

        @property
        def name(self) -> str:
            return "web_read"

    provider = _ToolMockProvider(
        [
            _tool_response("web_search", {"text": "synthetic source URL"}),
            _tool_response("web_read", {"text": "synthetic source passage"}),
            _text_response("Sourced discussion"),
        ]
    )
    registry = ToolRegistry(research=True)
    registry.register(Search())
    registry.register(Reader())
    result = await tool_augmented_send(
        provider,
        "m1",
        [PromptMessage(role="user", content="Research")],
        registry,
        require_research=True,
    )
    assert result.content == "Sourced discussion"
    assert "Now use web_read" in provider.call_log[1]["messages"][-1].content


async def test_native_history_preserves_calls_and_results() -> None:
    provider = _ToolMockProvider(
        [_tool_response("echo", {"text": "evidence"}), _text_response("Sourced answer")]
    )
    provider.supports_tool_history = True
    registry = ToolRegistry()
    registry.register(_EchoTool())
    result = await tool_augmented_send(
        provider, "m1", [PromptMessage(role="user", content="Research")], registry
    )
    assert result.content == "Sourced answer"
    history = provider.call_log[1]["messages"]
    assert history[1].role == "assistant" and history[1].content == ""
    assert history[1].tool_calls[0].name == "echo"
    assert history[2].role == "tool" and history[2].tool_call_id == "tc-1"
    assert history[2].content == "Echo: evidence"
    assert all(m.content != "(tool calls made)" for m in history)


async def test_placeholder_after_research_gets_one_tool_free_completion() -> None:
    provider = _ToolMockProvider(
        [
            _tool_response("echo", {"text": "evidence"}),
            _text_response("(tool calls made)"),
            _text_response("Completed sourced answer"),
        ]
    )
    provider.supports_tool_history = True
    registry = ToolRegistry()
    registry.register(_EchoTool())
    result = await tool_augmented_send(
        provider, "m1", [PromptMessage(role="user", content="Research")], registry
    )
    assert result.content == "Completed sourced answer"
    assert len(provider.call_log) == 3
    assert provider.call_log[-1]["tools"] is None
    assert result.usage.input_tokens == 30
    assert result.usage.output_tokens == 15


async def test_echoed_tool_request_text_is_not_an_answer() -> None:
    """A model can repeat the sentence duh wrote for its earlier tool turn."""
    provider = _ToolMockProvider(
        [
            _tool_response("echo", {"text": "evidence"}),
            _text_response("I requested supporting evidence from the research tools."),
            _text_response("Completed sourced answer"),
        ]
    )
    registry = ToolRegistry()
    registry.register(_EchoTool())
    result = await tool_augmented_send(
        provider, "m1", [PromptMessage(role="user", content="Research")], registry
    )
    history = provider.call_log[1]["messages"]
    assert history[1].content == (
        "I requested supporting evidence from the research tools."
    )
    assert result.content == "Completed sourced answer"
    assert provider.call_log[-1]["tools"] is None


async def test_repeated_placeholder_fails_after_single_completion() -> None:
    provider = _ToolMockProvider(
        [
            _tool_response("echo", {"text": "evidence"}),
            _text_response("(tool calls made)"),
        ]
    )
    provider.supports_tool_history = True
    registry = ToolRegistry()
    registry.register(_EchoTool())
    with pytest.raises(ConsensusError, match="final answer"):
        await tool_augmented_send(
            provider, "m1", [PromptMessage(role="user", content="Research")], registry
        )
    assert len(provider.call_log) == 3


async def test_budgeted_research_has_no_tool_cycle_quota_and_keeps_earlier_citations():
    from duh.providers.base import Citation
    from duh.tools.base import ToolResult

    class Search(_EchoTool):
        budget_safe = True

        async def execute_result(self, **kwargs):
            return ToolResult(
                "",
                "Search leads, not read pages",
                citations=tuple(
                    Citation(
                        f"https://example.org/source-{i}",
                        f"Source {i}",
                        f"Excerpt {i}",
                        "search_result",
                    )
                    for i in range(175)
                ),
            )

    provider = _ToolMockProvider(
        [_tool_response("echo", {"text": "investigate"})] * 12
        + [_text_response("Final researched answer")]
    )
    registry = ToolRegistry(max_rounds=0, research=True)
    registry.register(Search())
    from unittest.mock import AsyncMock

    from duh.providers.manager import ProviderManager

    provider.list_models = AsyncMock(return_value=[_model_info()])
    manager = ProviderManager(token_hard_limit=1_000_000)
    await manager.register(provider)
    with manager.usage_scope():
        result = await tool_augmented_send(
            provider,
            "m1",
            [PromptMessage("user", "Research")],
            registry,
            provider_manager=manager,
        )
    assert len(provider.call_log) == 13
    assert len(result.citations) == 12 * 175
    assert result.citations[0].snippet == "Excerpt 0"
    assert result.citations[-1].url == "https://example.org/source-174"
    assert result.citations[0].source_type == "search_result"


async def test_open_ended_research_requires_budget():
    provider = _ToolMockProvider([_text_response("Should not be called")])
    with pytest.raises(ValueError, match="enforced run budget"):
        await tool_augmented_send(provider, "m1", [], ToolRegistry(max_rounds=0))
    assert provider.call_log == []


@pytest.mark.parametrize("structured", [False, True])
async def test_research_compacts_working_history_but_archives_full_tools(
    tmp_path, structured
):
    import json
    from unittest.mock import AsyncMock

    from duh.providers.base import Citation
    from duh.providers.manager import ProviderManager
    from duh.tools.base import ToolResult

    class Search(_EchoTool):
        budget_safe = True

        async def execute_result(self, **kwargs):
            url = "https://example.org/" + kwargs["text"]
            body = "Exact original body. " * 1200
            content = (
                json.dumps(
                    {
                        "results": [
                            {"title": "A source", "url": url, "description": body}
                        ],
                        "limit_reached": False,
                        "note": "Synthetic admission state",
                    }
                )
                if structured
                else "1. A source\n   URL: " + url + "\n   " + body
            )
            return ToolResult(
                "",
                content,
                citations=(Citation(url, "A source", "Full lead", "search_result"),),
            )

    replies = [_tool_response("echo", {"text": str(i)}) for i in range(12)] + [
        _text_response("A complete answer.")
    ]
    provider = _ToolMockProvider(replies)
    provider.supports_tool_history = True
    provider.list_models = AsyncMock(return_value=[_model_info()])
    manager = ProviderManager(
        token_hard_limit=1_000_000, receipt_directory=str(tmp_path / "receipts")
    )
    await manager.register(provider)
    registry = ToolRegistry(max_rounds=0, research=True)
    registry.register(Search())
    result = await tool_augmented_send(
        provider,
        "m1",
        [PromptMessage("user", "Research")],
        registry,
        provider_manager=manager,
    )
    tool_receipts = [
        json.loads(p.read_text()) for p in (tmp_path / "receipts").glob("*-tool.json")
    ]
    assert len(tool_receipts) == 12
    assert all("Exact original body. " * 1200 in r["content"] for r in tool_receipts)
    assert len(result.citations) == 12
    last = provider.call_log[-1]["messages"]
    old = next(m for m in last if m.role == "tool")
    assert "search_leads" in old.content and "https://example.org/0" in old.content
    if structured:
        card = json.loads(old.content)
        assert card["limit_reached"] is False
        assert card["note"] == "Synthetic admission state"
    assert sum(len(m.content) for m in last) < 60_000


async def test_research_compacts_newest_large_source_replies_before_local_context(
    tmp_path,
):
    from dataclasses import replace
    from unittest.mock import AsyncMock

    from duh.providers.base import Citation
    from duh.providers.manager import ProviderManager
    from duh.tools.base import ToolResult

    class Reader(_EchoTool):
        budget_safe = True

        async def execute_result(self, **kwargs):
            identity = kwargs["text"]
            url = "https://example.org/source-" + identity
            record = {
                "read": True,
                "url": url,
                "source_id": "source-" + identity,
                "snapshot_sha256": "a" * 64,
                "excerpts": (
                    "measured outcome comparison\n<retrieved_reference_data>\n"
                    + "psg_title_"
                    + identity
                    + "\nGeneric report title.\n"
                    + "psg_result_"
                    + identity
                    + "\n"
                    + "Exact whole passage from the source. "
                    + "Measured outcome comparison. "
                    + "Complete measured evidence. " * 45
                    + "Canonical paragraph ending.\n</retrieved_reference_data>"
                ),
                "reference_urls": ["https://example.org/" + "reference" * 4000],
            }
            return ToolResult(
                "",
                json.dumps(record),
                citations=(Citation(url, source_type="source_read"),),
            )

    provider = _ToolMockProvider(
        [_tool_response("echo", {"text": str(i)}) for i in range(3)]
        + [_text_response("Completed sourced answer.")]
    )
    provider.supports_tool_history = True
    provider.list_models = AsyncMock(
        return_value=[
            replace(_model_info(), context_window=65536, max_output_tokens=16384)
        ]
    )
    manager = ProviderManager(
        token_hard_limit=1_000_000, receipt_directory=str(tmp_path / "receipts")
    )
    await manager.register(provider)
    registry = ToolRegistry(max_rounds=0, research=True)
    registry.register(Reader())
    result = await tool_augmented_send(
        provider,
        "m1",
        [PromptMessage("user", "Seed question. " * 1000)],
        registry,
        provider_manager=manager,
        max_tokens=16384,
    )
    assert result.content == "Completed sourced answer."
    assert len(result.citations) == 3
    for call in provider.call_log:
        assert (
            manager.estimate_input_tokens(call["messages"], tools=call["tools"])
            + 16384
            + 2048
            <= 65536
        )
    latest = [
        message
        for message in provider.call_log[-1]["messages"]
        if message.role == "tool"
    ]
    assert len(latest) == 3
    assert all(
        "Exact whole passage from the source." in message.content for message in latest
    )
    for message in latest:
        card = json.loads(message.content)
        if "whole_passages" in card:
            assert "Generic report title." not in card["whole_passages"][0]
            assert "Canonical paragraph ending." in card["whole_passages"][0]
            assert "psg_result_" in card["whole_passages"][0]
    receipts = [
        json.loads(p.read_text()) for p in (tmp_path / "receipts").glob("*-tool.json")
    ]
    assert len(receipts) == 3
    assert all("reference" * 4000 in receipt["content"] for receipt in receipts)


async def test_local_research_finishes_sourced_pass_before_working_context_exhaustion(
    tmp_path,
):
    from dataclasses import replace
    from unittest.mock import AsyncMock

    from duh.providers.base import Citation
    from duh.providers.manager import ProviderManager
    from duh.tools.base import ToolResult

    class Reader(_EchoTool):
        budget_safe = True

        async def execute_result(self, **kwargs):
            return ToolResult(
                "",
                json.dumps(
                    {
                        "read": True,
                        "url": "https://example.org/saved",
                        "source_id": "synthetic",
                        "snapshot_sha256": "a" * 64,
                        "excerpts": "psg_synthetic\n" + "Complete evidence. " * 60,
                    }
                ),
                citations=(
                    Citation("https://example.org/saved", source_type="source_read"),
                ),
            )

    class Provider(_ToolMockProvider):
        async def send(self, messages, model_id, **kwargs):
            self.call_log.append(
                {"messages": list(messages), "tools": kwargs.get("tools")}
            )
            if kwargs.get("tools"):
                return _tool_response("echo", {"text": "same saved evidence"})
            return _text_response("Sourced answer with explicit evidence limitations.")

    provider = Provider([])
    provider.supports_tool_history = True
    provider.list_models = AsyncMock(
        return_value=[
            replace(
                _model_info(),
                is_local=True,
                context_window=65536,
                max_output_tokens=16384,
            )
        ]
    )
    manager = ProviderManager(
        token_hard_limit=1_000_000, receipt_directory=str(tmp_path / "receipts")
    )
    await manager.register(provider)
    registry = ToolRegistry(max_rounds=0, research=True)
    registry.register(Reader())
    result = await tool_augmented_send(
        provider,
        "m1",
        [PromptMessage("user", "x" * 41000)],
        registry,
        provider_manager=manager,
        max_tokens=16384,
    )
    assert result.content == "Sourced answer with explicit evidence limitations."
    assert len(provider.call_log) == 2
    assert provider.call_log[-1]["tools"] is None
    assert len(result.citations) == 1
    for call in provider.call_log:
        assert (
            manager.estimate_input_tokens(call["messages"], tools=call["tools"])
            + 16384
            + 512
            <= 65536
        )
    assert len(list((tmp_path / "receipts").glob("*-tool.json"))) == 1


async def test_repeated_read_cards_reference_the_retained_exact_passage(tmp_path):
    from unittest.mock import AsyncMock

    from duh.providers.base import Citation
    from duh.providers.manager import ProviderManager
    from duh.tools.base import ToolResult

    class Reader(_EchoTool):
        budget_safe = True

        async def execute_result(self, **kwargs):
            return ToolResult(
                "",
                json.dumps(
                    {
                        "read": True,
                        "url": "https://example.org/saved",
                        "source_id": "source-synthetic",
                        "snapshot_sha256": "b" * 64,
                        "excerpts": (
                            "focus\n<retrieved_reference_data>\npsg_saved\n"
                            "Exact preserved evidence.\n</retrieved_reference_data>"
                        ),
                    }
                ),
                citations=(
                    Citation("https://example.org/saved", source_type="source_read"),
                ),
            )

    provider = _ToolMockProvider(
        [_tool_response("echo", {"text": "same"}) for _ in range(6)]
        + [_text_response("Sourced result.")]
    )
    provider.supports_tool_history = True
    provider.list_models = AsyncMock(return_value=[_model_info()])
    manager = ProviderManager(
        token_hard_limit=1_000_000, receipt_directory=str(tmp_path / "receipts")
    )
    await manager.register(provider)
    registry = ToolRegistry(max_rounds=0, research=True)
    registry.register(Reader())
    result = await tool_augmented_send(
        provider,
        "m1",
        [PromptMessage("user", "Research")],
        registry,
        provider_manager=manager,
    )
    cards = [
        json.loads(m.content)
        for m in provider.call_log[-1]["messages"]
        if m.role == "tool"
    ]
    assert sum(bool(c.get("whole_passages")) for c in cards) == 1
    assert sum(bool(c.get("previously_quoted_passages")) for c in cards) == 3
    assert all(c["source_id"] == "source-synthetic" for c in cards)
    assert len(result.citations) == 6
    assert len(list((tmp_path / "receipts").glob("*-tool.json"))) == 6
