"""Tool registry — manages available tools.

Provides registration, lookup, listing, and execution of tools
that implement the :class:`Tool` protocol.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from duh.providers.base import budgeted_call
from duh.tools.base import ToolDefinition, ToolResult

if TYPE_CHECKING:
    from duh.tools.base import Tool, ToolCall


class ToolRegistry:
    """Registry for managing available tools.

    Supports registration, lookup by name, listing definitions
    (for passing to provider APIs), and executing tool calls.
    """

    def __init__(self, *, max_rounds: int = 5, research: bool = False) -> None:
        if (
            isinstance(max_rounds, bool)
            or not isinstance(max_rounds, int)
            or max_rounds < 0
        ):
            raise ValueError("Tool round limit must be a non-negative integer")
        self.max_rounds = max_rounds
        self.research = research
        self._tools: dict[str, Tool] = {}

    def register(self, tool: Tool) -> None:
        """Register a tool.

        Raises:
            ValueError: If a tool with the same name is already registered.
        """
        if tool.name in self._tools:
            msg = f"Tool already registered: {tool.name}"
            raise ValueError(msg)
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        """Get a tool by name.

        Raises:
            KeyError: If the tool is not found.
        """
        if name not in self._tools:
            msg = f"Tool not found: {name}"
            raise KeyError(msg)
        return self._tools[name]

    def list_definitions(self) -> list[ToolDefinition]:
        """Return tool definitions for all registered tools.

        Suitable for passing to provider APIs as available tools.
        """
        return [
            ToolDefinition(
                name=t.name,
                description=t.description,
                parameters_schema=t.parameters_schema,
                budget_safe=self._budget_safe(t),
            )
            for t in self._tools.values()
        ]

    @staticmethod
    def _budget_safe(tool: Tool) -> bool:
        from duh.tools.file_read import FileReadTool

        # This built-in only reads bounded local bytes. Code execution is not
        # implicitly safe: arbitrary Python may contact paid services itself.
        if type(tool) is FileReadTool:
            return True
        # An unknown subclass must make its own declaration, rather than
        # inheriting a free backend's policy after overriding its execution.
        declared = "budget_safe" in type(tool).__dict__ or "budget_safe" in getattr(
            tool, "__dict__", {}
        )
        return declared and getattr(tool, "budget_safe", False) is True

    async def execute(self, tool_call: ToolCall) -> ToolResult:
        """Execute a tool call and return the result.

        If the tool is not found or execution fails, returns a
        :class:`ToolResult` with ``is_error=True``.
        """
        try:
            tool = self.get(tool_call.name)
        except KeyError:
            return ToolResult(
                tool_call_id=tool_call.id,
                content=f"Tool not found: {tool_call.name}",
                is_error=True,
            )
        if budgeted_call.get() and not self._budget_safe(tool):
            return ToolResult(
                tool_call_id=tool_call.id,
                content=(
                    f"Tool unavailable in a budgeted call: {tool_call.name}. "
                    "Its backend has no accounted cost bound."
                ),
                is_error=True,
            )
        try:
            execute_result = getattr(tool, "execute_result", None)
            if callable(execute_result):
                result = await execute_result(**tool_call.arguments)
                if not isinstance(result, ToolResult):
                    raise TypeError("Invalid structured tool result")
                return ToolResult(
                    tool_call_id=tool_call.id,
                    content=result.content,
                    is_error=result.is_error,
                    citations=result.citations,
                )
            result = await tool.execute(**tool_call.arguments)
        except Exception as exc:
            return ToolResult(
                tool_call_id=tool_call.id,
                content=f"Tool execution error: {exc}",
                is_error=True,
            )
        return ToolResult(
            tool_call_id=tool_call.id,
            content=result,
        )

    def __len__(self) -> int:
        return len(self._tools)

    def __contains__(self, name: str) -> bool:
        return name in self._tools

    def list_names(self) -> list[str]:
        """Return names of all registered tools."""
        return list(self._tools.keys())
