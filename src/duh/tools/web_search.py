"""Web search tool — Brave Search API, ddgs scrapers, WebRouter, or Tavily.

Provides formatted search results for augmenting consensus
with real-time information from the web.
"""

from __future__ import annotations

import html
import logging
import re
import threading
import time
from contextvars import ContextVar
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from duh.providers.base import Citation, budgeted_call
from duh.tools.base import ToolResult

logger = logging.getLogger(__name__)

_search_citations: ContextVar[list[Citation] | None] = ContextVar(
    "duh_search_citations", default=None
)

if TYPE_CHECKING:
    from duh.config.schema import WebReadConfig, WebSearchConfig

BRAVE_SEARCH_URL = "https://api.search.brave.com/res/v1/web/search"

# WebRouter runs as its own process through uvx. The exact pin keeps the
# keyless provider order fixed until the pin is raised.
WEBROUTER_PACKAGE = "webrouter==0.19.0"
_WEBROUTER_MAX_RESULTS = 20
_WEBROUTER_TIMEOUT_SECONDS = 60
_WEBROUTER_ENV_ALLOWLIST = (
    "PATH",
    "HOME",
    "TMPDIR",
    "TEMP",
    "TMP",
    "LANG",
    "LC_ALL",
    # Windows: uv finds its cache and managed Pythons here.
    "SYSTEMROOT",
    "LOCALAPPDATA",
    "APPDATA",
    "USERPROFILE",
    "HTTPS_PROXY",
    "https_proxy",
    "HTTP_PROXY",
    "http_proxy",
    "ALL_PROXY",
    "all_proxy",
    "NO_PROXY",
    "no_proxy",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "UV_CACHE_DIR",
    "UV_PYTHON_INSTALL_DIR",
    "UV_INDEX_URL",
    "UV_EXTRA_INDEX_URL",
    "UV_DEFAULT_INDEX",
    "UV_INDEX",
    "UV_NATIVE_TLS",
)


def _webrouter_argv(query: str, count: int) -> list[str]:
    return [
        "uvx",
        "--python",
        ">=3.11",
        "--from",
        WEBROUTER_PACKAGE,
        "webrouter",
        "search",
        "-n",
        str(count),
        "--no-data-apis",
        "--",
        query,
    ]


def _webrouter_env() -> dict[str, str]:
    """Only what uv needs to run: no provider API keys."""
    import os

    return {
        name: value
        for name in _WEBROUTER_ENV_ALLOWLIST
        if (value := os.environ.get(name)) is not None
    }


# Brave caps `count` at 20 results per request.
_BRAVE_MAX_COUNT = 20
_TAG_RE = re.compile(r"<[^>]+>")
_REGION_RE = re.compile(r"^([a-z]{2})-([a-z]{2})$")


class _RequestSpacer:
    """Process-wide minimum spacing between requests to one rate-limited API.

    Each caller reserves the next free slot under a lock, then sleeps outside
    it, so concurrent searches are staggered rather than serialized.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._next_slot = 0.0

    def wait(self, interval: float) -> None:
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next_slot)
            self._next_slot = slot + interval
        if slot > now:
            time.sleep(slot - now)


_BRAVE_SPACER = _RequestSpacer()


def _is_absolute_http_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def _plain_text(value: object) -> str:
    """Brave wraps matches in <strong> and escapes entities; return plain text."""
    return html.unescape(_TAG_RE.sub("", str(value or "")))


class WebSearchTool:
    """Web search tool: Brave Search API, free ddgs scrapers, or Tavily.

    Implements the :class:`Tool` protocol.
    """

    def __init__(self, config: WebSearchConfig | None = None) -> None:
        from duh.config.schema import WebSearchConfig as WSConfig

        self._config = config or WSConfig()

    @property
    def name(self) -> str:
        return "web_search"

    @property
    def budget_safe(self) -> bool:
        """Searches never charge the run budget.

        The ddgs scrapers are free. Brave Search API fees are billed to the
        operator's own key: an operator cost, deliberately outside run budgets.
        WebRouter is keyless and free. Tavily stays excluded from budgeted runs.
        """
        backends = ("auto", "brave", "duckduckgo", "webrouter")
        return self._config.backend in backends

    @property
    def description(self) -> str:
        return "Search the web for current information on a topic."

    @property
    def parameters_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "The search query.",
                },
            },
            "required": ["query"],
        }

    async def execute(self, **kwargs: Any) -> str:
        """Execute a web search.

        Args:
            **kwargs: Must include 'query' (str).

        Returns:
            Formatted search results as a string.

        Raises:
            ValueError: If 'query' is missing or empty.
            RuntimeError: If the search backend fails.
        """
        query = kwargs.get("query", "")
        if not query or not isinstance(query, str):
            msg = "Parameter 'query' is required and must be a non-empty string."
            raise ValueError(msg)

        if budgeted_call.get() and not self.budget_safe:
            msg = (
                "Budgeted web search requires the auto, brave, duckduckgo or "
                "webrouter backend. Tavily and unknown backends are not "
                "run-budget safe."
            )
            raise RuntimeError(msg)

        backend = self._config.backend
        if backend == "tavily":
            return await self._search_tavily(query)
        if backend == "brave":
            return await self._search_brave(query)
        if backend == "webrouter":
            return await self._search_webrouter(query)
        if backend == "auto" and self._config.brave_api_key:
            try:
                return await self._search_brave(query)
            except (OSError, ValueError, RuntimeError) as exc:
                # Never log the exception text: keep any request detail out.
                logger.warning(
                    "Brave Search API failed (%s); falling back to %s",
                    type(exc).__name__,
                    self._config.engines,
                )
        return await self._search_duckduckgo(query)

    async def _search_brave(self, query: str) -> str:
        """Search using the Brave Search API with the operator's key."""
        if not self._config.brave_api_key:
            msg = "Brave Search API key is required. Set BRAVE_API_KEY."
            raise RuntimeError(msg)

        import asyncio

        loop = asyncio.get_running_loop()
        results = await loop.run_in_executor(None, self._brave_sync_search, query)
        if not results:
            return f"No results found for: {query}"
        return self._format_results(results)

    def _brave_sync_search(self, query: str) -> list[dict[str, str]]:
        """Synchronous Brave Search API request (run in executor)."""
        import json
        from urllib.parse import urlencode
        from urllib.request import Request, urlopen

        params: dict[str, str | int] = {
            "q": query,
            "count": max(1, min(self._config.max_results, _BRAVE_MAX_COUNT)),
        }
        region = _REGION_RE.match(self._config.region.lower())
        if region and region.group(1) != "wt":
            params["country"] = region.group(1).upper()
            params["search_lang"] = region.group(2)
        req = Request(f"{BRAVE_SEARCH_URL}?{urlencode(params)}")
        req.add_header("Accept", "application/json")
        req.add_header("X-Subscription-Token", str(self._config.brave_api_key))

        _BRAVE_SPACER.wait(self._config.brave_min_interval_seconds)
        with urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())

        web = data.get("web") if isinstance(data, dict) else None
        items = web.get("results") if isinstance(web, dict) else None
        if not isinstance(items, list):
            return []
        return [
            {
                "title": _plain_text(item.get("title")),
                "href": str(item.get("url") or ""),
                "body": _plain_text(item.get("description")),
            }
            for item in items
            if isinstance(item, dict)
        ]

    async def execute_result(self, **kwargs: Any) -> ToolResult:
        # Context-local collector: simultaneous searches never mix their catalogs.
        collector: list[Citation] = []
        token = _search_citations.set(collector)
        try:
            content = await self.execute(**kwargs)
        finally:
            _search_citations.reset(token)
        return ToolResult(tool_call_id="", content=content, citations=tuple(collector))

    async def _search_duckduckgo(self, query: str) -> str:
        """Search using DuckDuckGo."""
        import asyncio

        try:
            import ddgs  # noqa: F401
        except ImportError:
            msg = (
                "ddgs package is required for web search. "
                "Install the project dependencies (ddgs)."
            )
            raise RuntimeError(msg) from None

        loop = asyncio.get_running_loop()
        results = await loop.run_in_executor(
            None,
            self._ddg_sync_search,
            query,
        )

        if not results:
            return f"No results found for: {query}"

        return self._format_results(results)

    def _ddg_sync_search(self, query: str) -> list[dict[str, str]]:
        """Synchronous DuckDuckGo search (run in executor)."""
        from ddgs import DDGS

        with DDGS() as ddgs:
            return list(
                ddgs.text(
                    query,
                    max_results=self._config.max_results,
                    region=self._config.region,
                    backend=self._config.engines,
                )
            )

    async def _search_webrouter(self, query: str) -> str:
        """Search through WebRouter's keyless providers (run via uvx)."""
        import asyncio

        loop = asyncio.get_running_loop()
        results = await loop.run_in_executor(None, self._webrouter_sync_search, query)

        if not results:
            return f"No results found for: {query}"

        return self._format_results(results)

    def _webrouter_sync_search(self, query: str) -> list[dict[str, str]]:
        """Run the WebRouter CLI as a separate process (run in executor).

        The child gets only the allowlisted environment variables, so no
        vendor API key reaches it, and it runs in the temp directory, away
        from any project .env file. Errors leave out the CLI's stderr: it
        can echo the query or a backend response.
        """
        import json
        import subprocess
        import tempfile

        count = max(1, min(self._config.max_results, _WEBROUTER_MAX_RESULTS))
        try:
            proc = subprocess.run(
                _webrouter_argv(query, count),
                cwd=tempfile.gettempdir(),
                env=_webrouter_env(),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=_WEBROUTER_TIMEOUT_SECONDS,
                check=False,
            )
        except FileNotFoundError:
            msg = (
                "The webrouter backend needs uv (uvx) on PATH: "
                "https://docs.astral.sh/uv/getting-started/installation/"
            )
            raise RuntimeError(msg) from None
        except subprocess.TimeoutExpired:
            raise RuntimeError("WebRouter search timed out") from None
        if proc.returncode != 0:
            raise RuntimeError("WebRouter search failed")
        try:
            data = json.loads(proc.stdout)
        except ValueError:
            raise RuntimeError("WebRouter returned invalid output") from None
        items = data.get("results") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise RuntimeError("WebRouter returned invalid output")
        return [
            {
                "title": _plain_text(item.get("title")) or "No title",
                "href": str(item.get("url") or ""),
                "body": _plain_text(item.get("description") or item.get("content"))
                or "No description",
            }
            for item in items[:count]
            if isinstance(item, dict)
        ]

    async def _search_tavily(self, query: str) -> str:
        """Search using Tavily API."""
        if budgeted_call.get():
            msg = (
                "Tavily is unavailable in a budgeted call: "
                "search costs are not accounted."
            )
            raise RuntimeError(msg)
        if not self._config.api_key:
            msg = "Tavily API key is required. Set tools.web_search.api_key in config."
            raise RuntimeError(msg)

        import asyncio
        import json
        from urllib.request import Request, urlopen

        def _fetch() -> list[dict[str, str]]:
            url = "https://api.tavily.com/search"
            payload = json.dumps(
                {
                    "api_key": self._config.api_key,
                    "query": query,
                    "max_results": self._config.max_results,
                }
            ).encode()
            req = Request(url, data=payload, method="POST")
            req.add_header("Content-Type", "application/json")
            with urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read().decode())
            return [
                {
                    "title": r.get("title", ""),
                    "href": r.get("url", ""),
                    "body": r.get("content", ""),
                }
                for r in data.get("results", [])
            ]

        loop = asyncio.get_running_loop()
        results = await loop.run_in_executor(None, _fetch)

        if not results:
            return f"No results found for: {query}"

        return self._format_results(results)

    def _format_results(self, results: list[dict[str, str]]) -> str:
        """Format search results into a readable string."""
        lines: list[str] = []
        for i, r in enumerate(results, 1):
            title = r.get("title", "No title")
            url = r.get("href", "")
            # Scraped engines can return site-relative redirects (e.g. Brave's
            # /go/v1/...) that no model or reader can open: keep the snippet,
            # drop the link and its citation.
            if url and not _is_absolute_http_url(url):
                url = ""
            snippet = r.get("body", "No description")
            collector = _search_citations.get()
            if collector is not None and url:
                collector.append(
                    Citation(
                        url=url,
                        title=title,
                        snippet=snippet,
                        source_type="search_result",
                    )
                )
            lines.append(f"{i}. {title}")
            if url:
                lines.append(f"   URL: {url}")
            lines.append(f"   {snippet}")
            lines.append("")
        return "\n".join(lines).strip()


class MCPWebReadTool:
    """Read public sources through an explicitly configured local MCP service.

    The service owns URL, DNS, robots, extraction and persistence policy. Its
    private connection token never enters tool arguments or model context.
    """

    def __init__(self, config: WebReadConfig) -> None:
        self._config = config

    @property
    def name(self) -> str:
        return "web_read"

    @property
    def budget_safe(self) -> bool:
        # Explicit administrator declaration, never inferred from loopback.
        return self._config.budget_safe

    @property
    def description(self) -> str:
        return (
            "Read a public HTTPS source, retaining its snapshot and provenance. "
            "Supply a focus to select relevant whole passages. Search results "
            "are leads; use this tool before citing a discovered page as read."
        )

    @property
    def parameters_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Public HTTPS source URL."},
                "focus": {
                    "type": "string",
                    "description": "Question or evidence gap to inspect.",
                },
            },
            "required": ["url"],
            "additionalProperties": False,
        }

    async def execute_result(self, **kwargs: Any) -> ToolResult:
        import json

        content = await self.execute(**kwargs)
        citations: tuple[Citation, ...] = ()
        try:
            record = json.loads(content)
            if record.get("read") is True and isinstance(record.get("url"), str):
                citations = (
                    Citation(
                        url=record["url"],
                        snippet=record.get("excerpts"),
                        source_type="source_read",
                    ),
                )
        except (ValueError, AttributeError):
            pass
        return ToolResult(tool_call_id="", content=content, citations=citations)

    @staticmethod
    def _connection(path: str) -> dict[str, Any]:
        import json
        import os
        import stat
        from urllib.parse import urlsplit

        if not os.path.isabs(path):
            raise ValueError(
                "The source reader needs an absolute private connection path"
            )
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or not 0 < info.st_size <= 8192
            ):
                raise ValueError(
                    "The source reader connection must be a private owned file"
                )
            with os.fdopen(fd, "rb", closefd=False) as stream:
                value = json.loads(stream.read(8193))
        finally:
            os.close(fd)
        if not isinstance(value, dict):
            raise ValueError("Invalid source reader connection")
        url = urlsplit(value.get("endpoint", ""))
        token = value.get("token")
        if (
            url.scheme != "http"
            or url.hostname != "127.0.0.1"
            or not url.port
            or url.path != "/mcp"
            or url.query
            or url.fragment
            or url.username
            or url.password
            or not isinstance(token, str)
            or len(token) != 64
            or any(c not in "0123456789abcdefABCDEF" for c in token)
            or value.get("protocolVersion") != "2026-07-28"
        ):
            raise ValueError("Invalid local source reader connection")
        return value

    async def execute(self, **kwargs: Any) -> str:
        from urllib.parse import urlsplit

        url = kwargs.get("url", "")
        focus = kwargs.get("focus", "")
        if not isinstance(url, str) or not 1 <= len(url) <= 4096:
            raise ValueError("Provide a public HTTPS source URL")
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.password
        ):
            raise ValueError("Provide a public HTTPS source URL")
        if not isinstance(focus, str) or len(focus) > 2000:
            raise ValueError("The source focus is too long")
        if budgeted_call.get() and not self.budget_safe:
            raise RuntimeError(
                "This source reader has no declared free-operation policy"
            )
        return await self._request(
            {**self._config.arguments, "url": url, "focus": focus}
        )

    async def _request(self, arguments: dict[str, Any]) -> str:
        """Shared private authenticated MCP transport; no arbitrary HTTP endpoint."""
        import json

        import httpx

        if not self._config.connection_file:
            raise RuntimeError("A private tool connection is not configured")
        connection = self._connection(self._config.connection_file)
        payload = {
            "jsonrpc": "2.0",
            "id": "source-read",
            "method": "tools/call",
            "params": {
                "name": self._config.tool_name,
                "arguments": arguments,
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                },
            },
        }
        async with (
            httpx.AsyncClient(
                timeout=90, trust_env=False, follow_redirects=False
            ) as client,
            client.stream(
                "POST",
                connection["endpoint"],
                json=payload,
                headers={
                    "Authorization": "Bearer " + connection["token"],
                    "Accept": "application/json, text/event-stream",
                    "MCP-Protocol-Version": "2026-07-28",
                    "MCP-Method": "tools/call",
                    "MCP-Name": self._config.tool_name,
                },
            ) as response,
        ):
            response.raise_for_status()
            data = bytearray()
            async for chunk in response.aiter_bytes():
                data.extend(chunk)
                if len(data) > 262144:
                    raise ValueError(
                        "Source reader response exceeds its transport allowance"
                    )
        reply = json.loads(data)
        result = reply.get("result", {})
        if reply.get("error") or result.get("isError"):
            # Never reflect authentication headers or arbitrary server errors.
            return "Source reading failed. The page was not admitted as evidence."
        content = result.get("structuredContent")
        if not isinstance(content, dict):
            raise ValueError("The source reader returned no provenance record")
        return json.dumps(content, ensure_ascii=False)


class MCPWebSearchTool(MCPWebReadTool):
    """Opt-in search through a consumer's authenticated, admission-controlled tool.

    Credentials stay with that consumer. budget_safe must be explicitly declared
    by its operator; loopback transport never implies that search is uncharged.
    """

    @property
    def budget_safe(self) -> bool:
        # The registry requires each concrete implementation to declare its
        # policy; this adapter owns its explicit external admission contract.
        return self._config.budget_safe

    @property
    def name(self) -> str:
        return "web_search"

    @property
    def description(self) -> str:
        return (
            "Search the configured service for source leads; "
            "read material pages before treating them as evidence."
        )

    @property
    def parameters_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        }

    async def execute(self, **kwargs: Any) -> str:
        query = kwargs.get("query")
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 2000:
            raise ValueError("Provide a bounded nonempty search query")
        if budgeted_call.get() and not self.budget_safe:
            raise RuntimeError(
                "The configured search has no declared external admission policy"
            )
        return await self._request({**self._config.arguments, "query": query})

    async def execute_result(self, **kwargs: Any) -> ToolResult:
        import json
        from urllib.parse import urlsplit

        content = await self.execute(**kwargs)
        record = json.loads(content)
        results = record.get("results")
        if not isinstance(results, list):
            raise ValueError("Configured search returned no structured source leads")
        citations: list[Citation] = []
        for row in results:
            if not isinstance(row, dict) or not isinstance(row.get("url"), str):
                raise ValueError("Configured search returned an invalid source lead")
            url = urlsplit(row["url"])
            if (
                url.scheme != "https"
                or not url.hostname
                or url.username
                or url.password
            ):
                continue
            title = row.get("title") if isinstance(row.get("title"), str) else None
            snippet = (
                row.get("description")
                if isinstance(row.get("description"), str)
                else None
            )
            citations.append(
                Citation(
                    url=row["url"],
                    title=title,
                    snippet=snippet,
                    source_type="search_lead",
                )
            )
        return ToolResult(tool_call_id="", content=content, citations=tuple(citations))
