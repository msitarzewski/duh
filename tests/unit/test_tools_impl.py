"""Tests for concrete tool implementations (web_search, code_exec, file_read)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from duh.config.schema import CodeExecutionConfig, WebSearchConfig
from duh.tools.base import Tool
from duh.tools.code_exec import CodeExecutionTool
from duh.tools.file_read import MAX_FILE_SIZE, FileReadTool
from duh.tools.web_search import WebSearchTool

# ── WebSearchTool ──────────────────────────────────────────────────


class TestWebSearchToolProtocol:
    def test_implements_tool_protocol(self) -> None:
        tool = WebSearchTool()
        assert isinstance(tool, Tool)

    def test_name(self) -> None:
        tool = WebSearchTool()
        assert tool.name == "web_search"

    def test_description_nonempty(self) -> None:
        tool = WebSearchTool()
        assert len(tool.description) > 0

    def test_parameters_schema(self) -> None:
        tool = WebSearchTool()
        schema = tool.parameters_schema
        assert schema["type"] == "object"
        assert "query" in schema["properties"]
        assert "query" in schema["required"]


class TestWebSearchToolExecute:
    async def test_missing_query_raises(self) -> None:
        tool = WebSearchTool()
        with pytest.raises(ValueError, match=r"query.*required"):
            await tool.execute()

    async def test_empty_query_raises(self) -> None:
        tool = WebSearchTool()
        with pytest.raises(ValueError, match=r"query.*required"):
            await tool.execute(query="")

    async def test_non_string_query_raises(self) -> None:
        tool = WebSearchTool()
        with pytest.raises(ValueError, match=r"query.*required"):
            await tool.execute(query=123)

    async def test_duckduckgo_search_success(self) -> None:
        tool = WebSearchTool()
        fake_results = [
            {"title": "Result 1", "href": "https://example.com", "body": "Snippet 1"},
            {"title": "Result 2", "href": "https://example.org", "body": "Snippet 2"},
        ]
        with patch.object(tool, "_ddg_sync_search", return_value=fake_results):
            result = await tool.execute(query="test query")
        assert "Result 1" in result
        assert "https://example.com" in result
        assert "Snippet 1" in result
        assert "Result 2" in result

    async def test_duckduckgo_no_results(self) -> None:
        tool = WebSearchTool()
        with patch.object(tool, "_ddg_sync_search", return_value=[]):
            result = await tool.execute(query="obscure query")
        assert "No results found" in result

    async def test_duckduckgo_import_error(self) -> None:
        tool = WebSearchTool()
        with (
            patch.object(
                tool,
                "_ddg_sync_search",
                side_effect=RuntimeError("ddgs package is required"),
            ),
            pytest.raises(RuntimeError, match=r"ddgs"),
        ):
            await tool.execute(query="test")

    async def test_tavily_missing_api_key(self) -> None:
        config = WebSearchConfig(backend="tavily", api_key=None)
        tool = WebSearchTool(config=config)
        with pytest.raises(RuntimeError, match=r"Tavily API key"):
            await tool.execute(query="test")

    def test_format_results(self) -> None:
        tool = WebSearchTool()
        results = [
            {"title": "Title A", "href": "https://a.com", "body": "Body A"},
            {"title": "Title B", "href": "", "body": "Body B"},
        ]
        formatted = tool._format_results(results)
        assert "1. Title A" in formatted
        assert "URL: https://a.com" in formatted
        assert "2. Title B" in formatted
        # No URL line for empty href
        lines = formatted.split("\n")
        title_b_idx = next(i for i, line in enumerate(lines) if "2. Title B" in line)
        assert "URL:" not in lines[title_b_idx + 1]

    def test_uses_config_max_results(self) -> None:
        config = WebSearchConfig(max_results=3)
        tool = WebSearchTool(config=config)
        assert tool._config.max_results == 3

    def test_default_config(self) -> None:
        tool = WebSearchTool()
        assert tool._config.backend == "auto"
        assert tool._config.engines == "yahoo"
        assert tool._config.brave_api_key is None
        assert tool._config.max_results == 5


# ── CodeExecutionTool ──────────────────────────────────────────────


class TestCodeExecutionToolProtocol:
    def test_implements_tool_protocol(self) -> None:
        tool = CodeExecutionTool()
        assert isinstance(tool, Tool)

    def test_name(self) -> None:
        tool = CodeExecutionTool()
        assert tool.name == "code_execution"

    def test_description_nonempty(self) -> None:
        tool = CodeExecutionTool()
        assert len(tool.description) > 0

    def test_parameters_schema(self) -> None:
        tool = CodeExecutionTool()
        schema = tool.parameters_schema
        assert schema["type"] == "object"
        assert "code" in schema["properties"]
        assert "code" in schema["required"]


class TestCodeExecutionToolExecute:
    async def test_disabled_raises(self) -> None:
        config = CodeExecutionConfig(enabled=False)
        tool = CodeExecutionTool(config=config)
        with pytest.raises(RuntimeError, match=r"disabled"):
            await tool.execute(code="print(1)")

    async def test_missing_code_raises(self) -> None:
        config = CodeExecutionConfig(enabled=True)
        tool = CodeExecutionTool(config=config)
        with pytest.raises(ValueError, match=r"code.*required"):
            await tool.execute()

    async def test_empty_code_raises(self) -> None:
        config = CodeExecutionConfig(enabled=True)
        tool = CodeExecutionTool(config=config)
        with pytest.raises(ValueError, match=r"code.*required"):
            await tool.execute(code="")

    async def test_non_string_code_raises(self) -> None:
        config = CodeExecutionConfig(enabled=True)
        tool = CodeExecutionTool(config=config)
        with pytest.raises(ValueError, match=r"code.*required"):
            await tool.execute(code=42)

    async def test_execute_simple_code(self) -> None:
        config = CodeExecutionConfig(enabled=True, timeout=10)
        tool = CodeExecutionTool(config=config)
        result = await tool.execute(code="print('hello world')")
        assert "hello world" in result

    async def test_execute_stderr_captured(self) -> None:
        config = CodeExecutionConfig(enabled=True, timeout=10)
        tool = CodeExecutionTool(config=config)
        result = await tool.execute(code="import sys; sys.stderr.write('err msg')")
        assert "STDERR" in result
        assert "err msg" in result

    async def test_execute_timeout(self) -> None:
        config = CodeExecutionConfig(enabled=True, timeout=1)
        tool = CodeExecutionTool(config=config)
        result = await tool.execute(code="import time; time.sleep(10)")
        assert "timed out" in result

    async def test_execute_custom_timeout(self) -> None:
        config = CodeExecutionConfig(enabled=True, timeout=30)
        tool = CodeExecutionTool(config=config)
        result = await tool.execute(code="print('fast')", timeout=5)
        assert "fast" in result

    async def test_execute_invalid_timeout_uses_default(self) -> None:
        config = CodeExecutionConfig(enabled=True, timeout=10)
        tool = CodeExecutionTool(config=config)
        result = await tool.execute(code="print('ok')", timeout=-1)
        assert "ok" in result

    async def test_execute_no_output(self) -> None:
        config = CodeExecutionConfig(enabled=True, timeout=10)
        tool = CodeExecutionTool(config=config)
        result = await tool.execute(code="x = 1")
        assert "no output" in result

    async def test_execute_syntax_error(self) -> None:
        config = CodeExecutionConfig(enabled=True, timeout=10)
        tool = CodeExecutionTool(config=config)
        result = await tool.execute(code="def")
        assert "STDERR" in result
        assert "SyntaxError" in result

    def test_truncate_short(self) -> None:
        config = CodeExecutionConfig(enabled=True, max_output=100)
        tool = CodeExecutionTool(config=config)
        text = "short text"
        assert tool._truncate(text) == text

    def test_truncate_long(self) -> None:
        config = CodeExecutionConfig(enabled=True, max_output=100)
        tool = CodeExecutionTool(config=config)
        text = "x" * 200
        truncated = tool._truncate(text)
        assert "truncated" in truncated
        assert len(truncated) < 200

    def test_default_config(self) -> None:
        tool = CodeExecutionTool()
        assert tool._config.enabled is False
        assert tool._config.timeout == 30


# ── FileReadTool ───────────────────────────────────────────────────


class TestFileReadToolProtocol:
    def test_implements_tool_protocol(self) -> None:
        tool = FileReadTool()
        assert isinstance(tool, Tool)

    def test_name(self) -> None:
        tool = FileReadTool()
        assert tool.name == "file_read"

    def test_description_nonempty(self) -> None:
        tool = FileReadTool()
        assert len(tool.description) > 0

    def test_parameters_schema(self) -> None:
        tool = FileReadTool()
        schema = tool.parameters_schema
        assert schema["type"] == "object"
        assert "path" in schema["properties"]
        assert "path" in schema["required"]


class TestFileReadToolExecute:
    async def test_missing_path_raises(self) -> None:
        tool = FileReadTool()
        with pytest.raises(ValueError, match=r"path.*required"):
            await tool.execute()

    async def test_empty_path_raises(self) -> None:
        tool = FileReadTool()
        with pytest.raises(ValueError, match=r"path.*required"):
            await tool.execute(path="")

    async def test_non_string_path_raises(self) -> None:
        tool = FileReadTool()
        with pytest.raises(ValueError, match=r"path.*required"):
            await tool.execute(path=123)

    async def test_read_text_file(self, tmp_path: Path) -> None:
        f = tmp_path / "test.txt"
        f.write_text("hello content", encoding="utf-8")
        tool = FileReadTool(allowed_dir=str(tmp_path))
        result = await tool.execute(path=str(f))
        assert result == "hello content"

    async def test_path_traversal_rejected(self) -> None:
        tool = FileReadTool()
        with pytest.raises(ValueError, match=r"traversal"):
            await tool.execute(path="../../../etc/passwd")

    async def test_path_traversal_normalized(self) -> None:
        tool = FileReadTool()
        # Absolute path with .. normalizes cleanly — caught by allowed_dir
        # instead. Test a relative path with .. that survives normpath.
        with pytest.raises(ValueError, match=r"traversal"):
            await tool.execute(path="foo/../../etc/passwd")

    async def test_outside_allowed_dir(self, tmp_path: Path) -> None:
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        outside = tmp_path / "outside.txt"
        outside.write_text("secret", encoding="utf-8")
        tool = FileReadTool(allowed_dir=str(allowed))
        with pytest.raises(ValueError, match=r"outside allowed"):
            await tool.execute(path=str(outside))

    async def test_file_not_found(self, tmp_path: Path) -> None:
        tool = FileReadTool(allowed_dir=str(tmp_path))
        with pytest.raises(FileNotFoundError, match=r"not found"):
            await tool.execute(path=str(tmp_path / "nonexistent.txt"))

    async def test_not_a_file(self, tmp_path: Path) -> None:
        d = tmp_path / "adir"
        d.mkdir()
        tool = FileReadTool(allowed_dir=str(tmp_path))
        with pytest.raises(ValueError, match=r"Not a regular file"):
            await tool.execute(path=str(d))

    async def test_file_too_large(self, tmp_path: Path) -> None:
        f = tmp_path / "large.txt"
        f.write_bytes(b"x" * (MAX_FILE_SIZE + 1))
        tool = FileReadTool(allowed_dir=str(tmp_path))
        with pytest.raises(ValueError, match=r"too large"):
            await tool.execute(path=str(f))

    async def test_binary_file_rejected(self, tmp_path: Path) -> None:
        f = tmp_path / "binary.bin"
        f.write_bytes(b"\x00\x01\x02\x03binary data")
        tool = FileReadTool(allowed_dir=str(tmp_path))
        with pytest.raises(ValueError, match=r"Binary file"):
            await tool.execute(path=str(f))

    async def test_symlink_within_allowed(self, tmp_path: Path) -> None:
        real = tmp_path / "real.txt"
        real.write_text("real content", encoding="utf-8")
        link = tmp_path / "link.txt"
        link.symlink_to(real)
        tool = FileReadTool(allowed_dir=str(tmp_path))
        result = await tool.execute(path=str(link))
        assert result == "real content"

    async def test_no_allowed_dir_reads_anywhere(self, tmp_path: Path) -> None:
        f = tmp_path / "anywhere.txt"
        f.write_text("anywhere", encoding="utf-8")
        tool = FileReadTool()
        result = await tool.execute(path=str(f))
        assert result == "anywhere"

    async def test_max_file_size_constant(self) -> None:
        assert MAX_FILE_SIZE == 100 * 1024


class TestFileReadToolPathValidation:
    def test_validate_path_simple(self) -> None:
        tool = FileReadTool()
        tool._validate_path("/some/valid/path.txt")

    def test_validate_path_traversal(self) -> None:
        tool = FileReadTool()
        with pytest.raises(ValueError, match=r"traversal"):
            tool._validate_path("../secret")

    def test_validate_path_embedded_traversal(self) -> None:
        tool = FileReadTool()
        with pytest.raises(ValueError, match=r"traversal"):
            tool._validate_path("foo/../../bar")

    def test_is_within_true(self) -> None:
        tool = FileReadTool()
        assert tool._is_within(Path("/a/b/c"), Path("/a/b"))

    def test_is_within_false(self) -> None:
        tool = FileReadTool()
        assert not tool._is_within(Path("/a/b"), Path("/a/b/c"))

    def test_is_binary_text(self, tmp_path: Path) -> None:
        f = tmp_path / "text.txt"
        f.write_text("hello", encoding="utf-8")
        tool = FileReadTool()
        assert not tool._is_binary(f)

    def test_is_binary_binary(self, tmp_path: Path) -> None:
        f = tmp_path / "bin.dat"
        f.write_bytes(b"\x00\x01\x02")
        tool = FileReadTool()
        assert tool._is_binary(f)


# ── Registry integration ──────────────────────────────────────────


class TestToolRegistryIntegration:
    async def test_all_tools_register(self) -> None:
        from duh.tools.registry import ToolRegistry

        reg = ToolRegistry()
        reg.register(WebSearchTool())
        reg.register(CodeExecutionTool())
        reg.register(FileReadTool())
        assert len(reg) == 3
        assert "web_search" in reg
        assert "code_execution" in reg
        assert "file_read" in reg

    async def test_definitions_generated(self) -> None:
        from duh.tools.registry import ToolRegistry

        reg = ToolRegistry()
        reg.register(WebSearchTool())
        reg.register(CodeExecutionTool())
        reg.register(FileReadTool())
        defs = reg.list_definitions()
        assert len(defs) == 3
        names = {d.name for d in defs}
        assert names == {"web_search", "code_execution", "file_read"}


@pytest.mark.parametrize("backend", ["tavily", "unknown-paid-plugin"])
async def test_budgeted_web_search_rejects_unpriced_backend_before_http(backend):
    from unittest.mock import AsyncMock

    from duh.providers.base import budgeted_call

    tool = WebSearchTool(WebSearchConfig(backend=backend, api_key="synthetic-test-key"))
    token = budgeted_call.set(True)
    try:
        with (
            patch("urllib.request.urlopen") as http,
            patch.object(tool, "_search_tavily", new_callable=AsyncMock) as tavily,
            patch.object(tool, "_search_duckduckgo", new_callable=AsyncMock) as ddg,
            pytest.raises(RuntimeError, match="Budgeted web search requires"),
        ):
            await tool.execute(query="Synthetic query")
        http.assert_not_called()
        tavily.assert_not_awaited()
        ddg.assert_not_awaited()
    finally:
        budgeted_call.reset(token)


async def test_budgeted_duckduckgo_search_remains_available():
    from unittest.mock import AsyncMock

    from duh.providers.base import budgeted_call

    tool = WebSearchTool(WebSearchConfig(backend="duckduckgo"))
    token = budgeted_call.set(True)
    try:
        with patch.object(
            tool,
            "_search_duckduckgo",
            new_callable=AsyncMock,
            return_value="Synthetic local search results",
        ) as ddg:
            assert (
                await tool.execute(query="Synthetic query")
                == "Synthetic local search results"
            )
        ddg.assert_awaited_once_with("Synthetic query")
        assert tool.budget_safe
    finally:
        budgeted_call.reset(token)


async def test_tavily_internal_dispatch_also_rejects_budgeted_calls_before_http():
    from duh.providers.base import budgeted_call

    tool = WebSearchTool(
        WebSearchConfig(backend="tavily", api_key="synthetic-test-key")
    )
    token = budgeted_call.set(True)
    try:
        with (
            patch("urllib.request.urlopen") as http,
            pytest.raises(RuntimeError, match="Tavily is unavailable"),
        ):
            await tool._search_tavily("Synthetic query")
        http.assert_not_called()
    finally:
        budgeted_call.reset(token)


def test_mcp_reader_refuses_public_or_redirectable_connections(tmp_path: Path) -> None:
    import json

    from duh.tools.web_search import MCPWebReadTool

    path = tmp_path / "connection.json"
    record = {
        "endpoint": "http://127.0.0.1:12345/mcp",
        "token": "a" * 64,
        "protocolVersion": "2026-07-28",
    }
    path.write_text(json.dumps(record))
    path.chmod(0o644)
    with pytest.raises(ValueError, match="private"):
        MCPWebReadTool._connection(str(path))
    path.chmod(0o600)
    assert MCPWebReadTool._connection(str(path))["endpoint"] == record["endpoint"]
    link = tmp_path / "symlink.json"
    link.symlink_to(path)
    with pytest.raises(OSError):
        MCPWebReadTool._connection(str(link))
    for endpoint in [
        "https://remote.example/mcp",
        "http://localhost:12345/mcp",
        "http://127.0.0.1:12345/mcp?redirect=other",
        "http://user@127.0.0.1:12345/mcp",
    ]:
        path.write_text(json.dumps({**record, "endpoint": endpoint}))
        with pytest.raises(ValueError, match="Invalid"):
            MCPWebReadTool._connection(str(path))


async def test_mcp_reader_uses_authenticated_stateless_protocol_without_token_in_result(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    import httpx

    from duh.config.schema import WebReadConfig
    from duh.tools.web_search import MCPWebReadTool

    path = tmp_path / "connection.json"
    token = "b" * 64
    path.write_text(
        json.dumps(
            {
                "endpoint": "http://127.0.0.1:12345/mcp",
                "token": token,
                "protocolVersion": "2026-07-28",
            }
        )
    )
    path.chmod(0o600)

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer " + token
        assert request.headers["mcp-protocol-version"] == "2026-07-28"
        assert request.headers["mcp-method"] == "tools/call"
        assert request.headers["mcp-name"] == "synthetic_source_reader"
        assert "text/event-stream" in request.headers["accept"]
        args = json.loads(request.content)["params"]["arguments"]
        assert args == {
            "request_id": "synthetic",
            "action": "read_web",
            "url": "https://example.org/evidence",
            "focus": "current release",
        }
        assert token not in request.content.decode()
        return httpx.Response(
            200,
            json={
                "jsonrpc": "2.0",
                "id": "source-read",
                "result": {
                    "structuredContent": {
                        "read": True,
                        "url": args["url"],
                        "snapshot_sha256": "c" * 64,
                    }
                },
            },
        )

    original = httpx.AsyncClient

    def client(**kwargs: object) -> httpx.AsyncClient:
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return original(**kwargs, transport=httpx.MockTransport(handle))

    monkeypatch.setattr(httpx, "AsyncClient", client)
    tool = MCPWebReadTool(
        WebReadConfig(
            connection_file=str(path),
            tool_name="synthetic_source_reader",
            budget_safe=True,
            arguments={"request_id": "synthetic", "action": "read_web"},
        )
    )
    result = await tool.execute(
        url="https://example.org/evidence", focus="current release"
    )
    assert json.loads(result)["read"] is True
    assert token not in result


def test_search_uses_maintained_engines_and_explicit_region() -> None:
    with patch("ddgs.DDGS") as factory:
        factory.return_value.__enter__.return_value.text.return_value = [
            {
                "title": "Synthetic primary source",
                "href": "https://example.org/source",
                "body": "Synthetic snippet",
            }
        ]
        tool = WebSearchTool(WebSearchConfig(max_results=5))
        result = tool._ddg_sync_search("synthetic query")
        assert result[0]["href"] == "https://example.org/source"
        factory.return_value.__enter__.return_value.text.assert_called_once_with(
            "synthetic query", max_results=5, region="us-en", backend="yahoo"
        )


def _brave_config(**overrides: object) -> WebSearchConfig:
    values: dict[str, object] = {
        "backend": "brave",
        "brave_api_key": "synthetic-brave-key",
        "brave_min_interval_seconds": 0,
    }
    values.update(overrides)
    return WebSearchConfig(**values)


def _http_response(payload: object):
    import json
    from unittest.mock import MagicMock

    resp = MagicMock()
    resp.read.return_value = json.dumps(payload).encode()
    resp.__enter__.return_value = resp
    return resp


async def test_brave_search_sends_key_header_and_returns_plain_text_results():
    from urllib.parse import parse_qs, urlsplit

    tool = WebSearchTool(_brave_config(max_results=3))
    payload = {
        "web": {
            "results": [
                {
                    "title": "Boiling &amp; <strong>point</strong>",
                    "url": "https://example.org/boiling",
                    "description": "Water <strong>boils</strong> at 100 &deg;C",
                }
            ]
        }
    }
    with patch("urllib.request.urlopen", return_value=_http_response(payload)) as http:
        result = await tool.execute_result(query="boiling point")

    request = http.call_args.args[0]
    assert request.get_header("X-subscription-token") == "synthetic-brave-key"
    query = parse_qs(urlsplit(request.full_url).query)
    assert query == {
        "q": ["boiling point"],
        "count": ["3"],
        "country": ["US"],
        "search_lang": ["en"],
    }
    assert "Boiling & point" in result.content
    assert "URL: https://example.org/boiling" in result.content
    assert "Water boils at 100 \u00b0C" in result.content
    assert "synthetic-brave-key" not in result.content
    assert [c.url for c in result.citations] == ["https://example.org/boiling"]


def test_brave_count_is_capped_at_the_api_maximum():
    from urllib.parse import parse_qs, urlsplit

    tool = WebSearchTool(_brave_config(max_results=50, region="wt-wt"))
    with patch(
        "urllib.request.urlopen", return_value=_http_response({"web": {"results": []}})
    ) as http:
        assert tool._brave_sync_search("synthetic query") == []
    query = parse_qs(urlsplit(http.call_args.args[0].full_url).query)
    assert query == {"q": ["synthetic query"], "count": ["20"]}


async def test_auto_backend_prefers_brave_when_a_key_is_set():
    from unittest.mock import AsyncMock

    tool = WebSearchTool(_brave_config(backend="auto"))
    with (
        patch.object(
            tool, "_search_brave", new_callable=AsyncMock, return_value="brave"
        ) as brave,
        patch.object(tool, "_search_duckduckgo", new_callable=AsyncMock) as ddg,
    ):
        assert await tool.execute(query="synthetic query") == "brave"
    brave.assert_awaited_once_with("synthetic query")
    ddg.assert_not_awaited()


async def test_auto_backend_without_a_brave_key_uses_free_scrapers():
    from unittest.mock import AsyncMock

    tool = WebSearchTool()
    with (
        patch.object(tool, "_search_brave", new_callable=AsyncMock) as brave,
        patch.object(
            tool, "_search_duckduckgo", new_callable=AsyncMock, return_value="free"
        ) as ddg,
    ):
        assert await tool.execute(query="synthetic query") == "free"
    brave.assert_not_awaited()
    ddg.assert_awaited_once_with("synthetic query")


async def test_auto_backend_falls_back_to_scrapers_when_brave_fails():
    from urllib.error import HTTPError

    from duh.tools import web_search

    tool = WebSearchTool(_brave_config(backend="auto"))
    rate_limited = HTTPError(
        "https://api.search.brave.com/res/v1/web/search", 429, "Too Many", {}, None
    )
    fallback = [{"title": "Free", "href": "https://example.org/free", "body": "Lead"}]
    with (
        patch("urllib.request.urlopen", side_effect=rate_limited),
        patch.object(tool, "_ddg_sync_search", return_value=fallback) as ddg,
        patch.object(web_search.logger, "warning") as warn,
    ):
        result = await tool.execute(query="synthetic query")
    assert "https://example.org/free" in result
    ddg.assert_called_once_with("synthetic query")
    warn.assert_called_once()
    assert warn.call_args.args[1:] == ("HTTPError", "yahoo")
    assert "synthetic-brave-key" not in repr(warn.call_args)


async def test_brave_backend_requires_a_key():
    tool = WebSearchTool(_brave_config(brave_api_key=None))
    with (
        patch("urllib.request.urlopen") as http,
        pytest.raises(RuntimeError, match="Brave Search API key is required"),
    ):
        await tool.execute(query="synthetic query")
    http.assert_not_called()


async def test_brave_backend_surfaces_failures_without_scraping():
    from urllib.error import URLError

    tool = WebSearchTool(_brave_config())
    with (
        patch("urllib.request.urlopen", side_effect=URLError("offline")),
        patch.object(tool, "_ddg_sync_search") as ddg,
        pytest.raises(URLError),
    ):
        await tool.execute(query="synthetic query")
    ddg.assert_not_called()


@pytest.mark.parametrize("backend", ["auto", "brave"])
async def test_budgeted_runs_may_search_through_the_operator_brave_key(backend):
    from unittest.mock import AsyncMock

    from duh.providers.base import budgeted_call

    tool = WebSearchTool(_brave_config(backend=backend))
    token = budgeted_call.set(True)
    try:
        with patch.object(
            tool, "_search_brave", new_callable=AsyncMock, return_value="brave"
        ) as brave:
            assert await tool.execute(query="synthetic query") == "brave"
        brave.assert_awaited_once_with("synthetic query")
        assert tool.budget_safe
    finally:
        budgeted_call.reset(token)


async def test_site_relative_redirect_links_never_reach_models_or_citations():
    tool = WebSearchTool(WebSearchConfig(backend="duckduckgo"))
    scraped = [
        {"title": "Redirected", "href": "/go/v1/AbweSynthetic", "body": "Kept lead"},
        {"title": "Direct", "href": "https://example.org/direct", "body": "Lead"},
    ]
    with patch.object(tool, "_ddg_sync_search", return_value=scraped):
        result = await tool.execute_result(query="synthetic query")
    assert "/go/v1/" not in result.content
    assert "Kept lead" in result.content
    assert [c.url for c in result.citations] == ["https://example.org/direct"]


def test_request_spacer_staggers_concurrent_callers():
    from duh.tools import web_search

    spacer = web_search._RequestSpacer()
    sleeps: list[float] = []
    with (
        patch.object(web_search.time, "monotonic", return_value=100.0),
        patch.object(web_search.time, "sleep", side_effect=sleeps.append),
    ):
        for _ in range(3):
            spacer.wait(1.1)
    assert sleeps == pytest.approx([1.1, 2.2])


async def test_search_catalog_preserves_each_returned_url_without_claiming_read():
    from duh.tools.base import ToolCall
    from duh.tools.registry import ToolRegistry

    tool = WebSearchTool(WebSearchConfig(max_results=20))
    registry = ToolRegistry()
    registry.register(tool)
    items = [
        {
            "title": f"Source {i}",
            "href": f"https://example.org/{i}",
            "body": f"Lead {i}",
        }
        for i in range(20)
    ]
    with patch.object(tool, "_ddg_sync_search", return_value=items):
        result = await registry.execute(
            ToolCall("s1", "web_search", {"query": "sources"})
        )
    assert len(result.citations) == 20
    assert result.citations[19].snippet == "Lead 19"
    assert result.citations[19].source_type == "search_result"
    assert result.tool_call_id == "s1"


@pytest.mark.asyncio
async def test_private_mcp_search_retains_leads_without_leaking_credentials(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json

    import httpx

    from duh.config.schema import WebReadConfig
    from duh.tools.web_search import MCPWebSearchTool

    token = "d" * 64
    path = tmp_path / "connection.json"
    path.write_text(
        json.dumps(
            {
                "endpoint": "http://127.0.0.1:12345/mcp",
                "token": token,
                "protocolVersion": "2026-07-28",
            }
        )
    )
    path.chmod(0o600)

    def handle(request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer " + token
        assert request.headers["mcp-name"] == "synthetic_search"
        body = json.loads(request.content)
        assert body["params"]["arguments"] == {
            "request_id": "synthetic",
            "action": "search_web",
            "query": "synthetic original records",
        }
        assert token not in request.content.decode()
        return httpx.Response(
            200,
            json={
                "result": {
                    "structuredContent": {
                        "results": [
                            {
                                "url": "https://example.org/record",
                                "title": "Synthetic source",
                                "description": "Synthetic search lead only",
                            }
                        ]
                    }
                }
            },
        )

    original = httpx.AsyncClient

    def client(**kwargs: object) -> httpx.AsyncClient:
        assert kwargs["trust_env"] is False and kwargs["follow_redirects"] is False
        return original(**kwargs, transport=httpx.MockTransport(handle))

    monkeypatch.setattr(httpx, "AsyncClient", client)
    tool = MCPWebSearchTool(
        WebReadConfig(
            connection_file=str(path),
            tool_name="synthetic_search",
            budget_safe=True,
            arguments={"request_id": "synthetic", "action": "search_web"},
        )
    )
    from duh.providers.base import budgeted_call
    from duh.tools.base import ToolCall
    from duh.tools.registry import ToolRegistry

    registry = ToolRegistry()
    registry.register(tool)
    assert registry.list_definitions()[0].budget_safe is True
    mark = budgeted_call.set(True)
    try:
        result = await registry.execute(
            ToolCall(
                id="search-admission",
                name="web_search",
                arguments={"query": "synthetic original records"},
            )
        )
    finally:
        budgeted_call.reset(mark)
    assert result.is_error is False
    assert result.tool_call_id == "search-admission"
    assert result.citations[0].url == "https://example.org/record"
    assert result.citations[0].title == "Synthetic source"
    assert result.citations[0].source_type == "search_lead"
    assert token not in result.content


@pytest.mark.asyncio
async def test_private_search_requires_operator_admission_and_bounded_query() -> None:
    from duh.config.schema import WebReadConfig
    from duh.providers.base import budgeted_call
    from duh.tools.web_search import MCPWebSearchTool

    tool = MCPWebSearchTool(WebReadConfig(connection_file="/not-read"))
    mark = budgeted_call.set(True)
    try:
        with pytest.raises(RuntimeError, match="admission"):
            await tool.execute(query="synthetic")
    finally:
        budgeted_call.reset(mark)
    for bad in [None, True, "", " " * 3, "x" * 2001]:
        with pytest.raises(ValueError):
            await tool.execute(query=bad)


# ── WebRouter backend ──────────────────────────────────────────────


def _fake_run(calls: dict[str, object], stdout: str, returncode: int = 0):
    import subprocess

    def run(argv, **kwargs):
        calls["argv"] = argv
        calls.update(kwargs)
        return subprocess.CompletedProcess(
            argv, returncode, stdout, "secret-ish stderr"
        )

    return run


def _cli_output(results: list[dict[str, object]]) -> str:
    import json

    return json.dumps({"provider": "nimble", "query": "q", "results": results})


async def test_webrouter_backend_runs_the_cli_keyless_and_formats_results(monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tvly-fake")
    monkeypatch.setenv("NIMBLE_API_KEY", "fake")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.example:3128")
    calls: dict[str, object] = {}
    out_json = _cli_output(
        [
            {
                "url": "https://example.org/a",
                "title": "Synthetic A",
                "description": "Snippet A",
            },
            {
                "url": "/go/v1/relative",
                "title": "Synthetic B",
                "description": "Snippet B",
            },
        ]
    )
    tool = WebSearchTool(WebSearchConfig(backend="webrouter", max_results=3))
    with patch("subprocess.run", _fake_run(calls, out_json)):
        out = await tool.execute(query="--synthetic query")

    argv = calls["argv"]
    assert argv[:5] == ["uvx", "--python", ">=3.11", "--from", "webrouter==0.19.0"]
    assert argv[-3:] == ["--no-data-apis", "--", "--synthetic query"]
    assert argv[argv.index("-n") + 1] == "3"
    env = calls["env"]
    assert "TAVILY_API_KEY" not in env and "NIMBLE_API_KEY" not in env  # type: ignore[operator]
    assert env["HTTPS_PROXY"] == "http://proxy.example:3128"  # type: ignore[index]
    assert calls["cwd"] != str(__import__("pathlib").Path.cwd())
    assert calls["stdin"] == __import__("subprocess").DEVNULL
    assert "1. Synthetic A" in out
    assert "URL: https://example.org/a" in out
    assert "/go/v1/relative" not in out


async def test_webrouter_backend_no_results():
    tool = WebSearchTool(WebSearchConfig(backend="webrouter"))
    with patch("subprocess.run", _fake_run({}, _cli_output([]))):
        assert await tool.execute(query="nothing") == "No results found for: nothing"


async def test_webrouter_backend_missing_uv_gives_install_hint():
    def run(*args, **kwargs):
        raise FileNotFoundError("uvx")

    tool = WebSearchTool(WebSearchConfig(backend="webrouter"))
    with patch("subprocess.run", run), pytest.raises(RuntimeError, match="uv"):
        await tool.execute(query="synthetic")


async def test_webrouter_backend_failure_does_not_leak_stderr():
    tool = WebSearchTool(WebSearchConfig(backend="webrouter"))
    with (
        patch("subprocess.run", _fake_run({}, "", returncode=1)),
        pytest.raises(RuntimeError, match="WebRouter search failed") as exc,
    ):
        await tool.execute(query="synthetic")
    assert "stderr" not in str(exc.value)


async def test_webrouter_backend_timeout_and_bad_output():
    import subprocess

    def slow(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

    tool = WebSearchTool(WebSearchConfig(backend="webrouter"))
    with patch("subprocess.run", slow), pytest.raises(RuntimeError, match="timed out"):
        await tool.execute(query="synthetic")
    with (
        patch("subprocess.run", _fake_run({}, "not json")),
        pytest.raises(RuntimeError, match="invalid output"),
    ):
        await tool.execute(query="synthetic")


async def test_webrouter_backend_is_budget_safe():
    from duh.providers.base import budgeted_call

    tool = WebSearchTool(WebSearchConfig(backend="webrouter"))
    assert tool.budget_safe
    token = budgeted_call.set(True)
    try:
        with patch("subprocess.run", _fake_run({}, _cli_output([]))):
            await tool.execute(query="synthetic")
    finally:
        budgeted_call.reset(token)
