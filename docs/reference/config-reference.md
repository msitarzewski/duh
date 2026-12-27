# Config Reference

Complete reference for all configuration fields in duh's TOML config files.

## `[general]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `max_rounds` | int | `3` | Maximum consensus rounds per query (1-10). |
| `protocol` | str | `"consensus"` | Default decision protocol: `consensus`, `voting`, or `auto`. Override per-query with `--protocol`. |
| `decompose` | bool | `false` | Decompose questions into subtasks by default. Override per-query with `--decompose`. |
| `decomposer_model` | str | `""` | Model for question decomposition. Uses cheapest model by input cost if empty. |
| `summary_model` | str | `""` | Model for generating summaries. Uses cheapest model by input cost if empty. |
| `stream_output` | bool | `true` | Stream model responses incrementally. |

## `[database]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `url` | str | `"sqlite+aiosqlite:///~/.local/share/duh/duh.db"` | SQLAlchemy async database URL. `~` is expanded to the home directory. Parent directories are created automatically for SQLite. |

## `[cost]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `warn_threshold` | float | `1.00` | Display a warning when cumulative cost exceeds this value (USD). |
| `hard_limit` | float | `10.00` | Stop execution when cumulative cost exceeds this value (USD). Set to `0` to disable. |
| `show_running_cost` | bool | `true` | Display running cost after each consensus round. |

## `[providers.<name>]`

Provider configuration is a dictionary keyed by provider name. Default providers are `anthropic`, `openai`, `google`, and `mistral`.

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | bool | `true` | Whether this provider is active. |
| `api_key` | str \| null | `null` | API key (set directly -- not recommended, use `api_key_env`). |
| `api_key_env` | str \| null | Varies | Environment variable name to read the API key from. Default: `"ANTHROPIC_API_KEY"` for anthropic, `"OPENAI_API_KEY"` for openai. |
| `base_url` | str \| null | `null` | Custom API base URL (for Ollama, LM Studio, Azure, etc.). |
| `default_model` | str \| null | `null` | Reserved for future use. |
| `models` | list[str] | `[]` | Reserved for future use. |
| `display_name` | str \| null | `null` | Reserved for future use. |

## `[consensus]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `panel` | list[str] | `[]` | Restrict consensus to these model refs only (e.g. `["anthropic:claude-opus-4-6", "openai:gpt-5.2"]`). Empty = all available models. Override per-query with `--panel`. |
| `proposer_strategy` | str | `"round_robin"` | Strategy for selecting the proposer model. |
| `challenge_types` | list[str] | `["flaw", "alternative", "risk", "devils_advocate"]` | Types of challenges to generate. |
| `min_challengers` | int | `2` | Minimum number of challenger models per round. |

## `[logging]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `level` | str | `"INFO"` | Log level: `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. |
| `file` | str | `""` | Path to log file. Empty = stderr only. |
| `structured` | bool | `false` | Use structured (JSON) log format. |

## `[tools]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | bool | `true` | Enable tool-augmented reasoning. Models can call tools during PROPOSE and CHALLENGE phases. Override per-query with `--tools` / `--no-tools`. |
| `max_rounds` | int | `5` | Maximum tool call iterations per phase. Prevents runaway tool loops. |
| `file_read_allowed_dir` | str \| null | `null` | Directory that models may read files from, including its subdirectories. The file read tool is off until this is set. Use an absolute path; `~` is not expanded. |

The file read tool opens UTF-8 text files of up to 100 KB, and rejects paths and symlinks that lead outside the allowed directory. Models aren't told which directory is allowed, so give the file's path in your question. A relative path is resolved from the directory duh is running in, not from the allowed directory.

!!! warning "File read safety"
    Models can read any text file in the allowed directory, including hidden files such as `.env`, and the contents are sent to your model providers. With `duh serve`, this applies to questions from every API user. Choose a directory that holds only files you are willing to share.

### `[tools.web_search]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `backend` | str | `"auto"` | `auto`: Brave Search API when a Brave key is set, otherwise (and whenever Brave fails) the free scrapers in `engines`. `brave`: Brave API only. `duckduckgo`: free scrapers only. `tavily`: Tavily API (not allowed in budgeted runs). `mcp`: a search service you run on the same machine, see [`[tools.web_search.mcp]`](#toolsweb_searchmcp). |
| `native` | bool | `true` | Let models with built-in web search use it instead of `backend`. Set to `false` to send every search through `backend`. |
| `engines` | str | `"yahoo"` | Scraper engine(s) for the free fallback, passed to `ddgs`. |
| `region` | str | `"us-en"` | Search region (`country-language`); also sets Brave's `country` and `search_lang`. |
| `brave_api_key` | str \| null | `null` | Brave Search API key. Falls back to the `BRAVE_API_KEY` environment variable. Fees are billed to this key, outside run budgets. |
| `brave_min_interval_seconds` | float | `1.1` | Minimum spacing between Brave requests across the process. Brave's free plan allows 1 request per second; paid plans can lower this. |
| `api_key` | str \| null | `null` | API key for the search backend (if required). |
| `max_results` | int | `5` | Maximum search results returned per query. |

### `[tools.web_search.mcp]`

Used when `backend = "mcp"`. duh sends each search to an [MCP](https://modelcontextprotocol.io/) service that you run on the same machine, so the search provider, its API key and its dependencies stay outside duh.

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `connection_file` | str | *required* | Absolute path to the connection file described below. `~` is not expanded. |
| `tool_name` | str | `"web_read"` | Name of the tool to call on the service. Set this to your search tool's name. |
| `arguments` | dict[str, str] | `{}` | Fixed arguments sent with every call, alongside `query`. |
| `budget_safe` | bool | `false` | Allow this search in budgeted runs. duh can't see what the service spends, so set it to `true` only if its searches are free or you limit their cost yourself. |

```toml
[tools]
enabled = true

[tools.web_search]
backend = "mcp"
native = false   # Otherwise models with built-in search skip this backend

[tools.web_search.mcp]
connection_file = "/home/you/.config/duh/search-connection.json"
tool_name = "search"
```

The connection file is JSON:

```json
{
  "endpoint": "http://127.0.0.1:8765/mcp",
  "token": "<64 hexadecimal characters>",
  "protocolVersion": "2026-07-28"
}
```

- `endpoint` must be `http://127.0.0.1:<port>/mcp`. Any other host, including `localhost`, is rejected.
- `token` is sent as `Authorization: Bearer <token>`. `openssl rand -hex 32` generates one.
- The file must belong to the user running duh and be private to them (`chmod 600`). Symlinks are rejected.

The service has to work with these requests and replies:

- duh sends a single JSON-RPC `tools/call` request per search, with no `initialize` handshake or session.
- The reply must be a plain JSON body, not an event stream, of at most 256 KB.
- The tool result must carry `structuredContent` in this shape. `url` is required for each result, and only `https` links become citations.

```json
{
  "results": [
    {
      "url": "https://example.org/page",
      "title": "Page title",
      "description": "Short summary"
    }
  ]
}
```

duh never falls back from `mcp` to another backend. Without a `connection_file` it stops with an error, and a failed search is reported to the model as a tool error.

!!! note "Docker"
    Inside a container, `127.0.0.1` is the container itself, so the service must share duh's network namespace.

### `[tools.code_execution]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | bool | `false` | Enable code execution tool. Requires explicit opt-in for safety. The code isn't given duh's environment variables, such as API keys, beyond basics like `PATH` and `HOME`. That prevents accidental leaks but is not a sandbox: code that goes looking can still find them. |
| `timeout` | int | `30` | Maximum execution time in seconds. Models can ask for less, not more. |
| `max_output` | int | `10000` | Maximum output characters captured from execution. |

!!! warning "Code execution safety"
    Code written by the models runs as a normal Python process under your user account. There is no sandbox: it can use the network and read, change or delete anything your account can, including files that hold API keys. With `duh serve`, questions from any API user can trigger it. Leave it off unless you accept that, and prefer running duh in a container that holds only what it needs.

## `[voting]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | bool | `false` | Enable voting protocol availability. |
| `aggregation` | str | `"majority"` | Aggregation strategy: `majority` (meta-judge picks best) or `weighted` (synthesis weighted by model capability). |

## `[decompose]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `max_subtasks` | int | `7` | Maximum number of subtasks per decomposition (range: 2-7). |
| `parallel` | bool | `true` | Execute independent subtasks in parallel. |

## `[taxonomy]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `enabled` | bool | `false` | Auto-classify decisions with intent, category, and genus during COMMIT. |
| `model_ref` | str | `""` | Model to use for classification. Empty = cheapest available model. |

## `[api]`

| Key | Type | Default | Description |
|-----|------|---------|-------------|
| `host` | str | `"127.0.0.1"` | Host to bind the API server to. Use `"0.0.0.0"` to listen on all interfaces. |
| `port` | int | `8484` | Port to bind the API server to. |
| `cors_origins` | list[str] | `["http://localhost:3000"]` | Allowed CORS origins. |
| `rate_limit` | int | `60` | Max requests per API key per window. |
| `rate_limit_window` | int | `60` | Rate limit window in seconds. |

## Config file locations

Loaded in this order (later overrides earlier):

1. Built-in defaults (values in the Default column above)
2. User config: `~/.config/duh/config.toml`
3. Project config: `./duh.toml`
4. `$DUH_CONFIG` environment variable
5. `--config` CLI option
6. Programmatic overrides (library use)

See [Configuration](../getting-started/configuration.md) for merge behavior details.
