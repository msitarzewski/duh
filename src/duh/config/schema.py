"""Pydantic models for duh configuration."""

from __future__ import annotations

from typing import Literal, TypeAlias

from pydantic import BaseModel, Field

ChallengeFraming: TypeAlias = Literal["flaw", "alternative", "risk", "devils_advocate"]


def _default_challenge_types() -> list[ChallengeFraming]:
    return ["flaw", "alternative", "risk", "devils_advocate"]


class ProviderConfig(BaseModel):
    """Configuration for a single LLM provider."""

    enabled: bool = True
    local_only: bool = False
    local_response_directory: str | None = None
    api_key: str | None = None
    api_key_env: str | None = None
    base_url: str | None = None
    default_model: str | None = None
    models: list[str] = Field(default_factory=list)
    display_name: str | None = None
    rate_limit: int = 0  # 0 = unlimited, >0 = requests per minute
    timeout_seconds: float = Field(default=120.0, gt=0)


class ConsensusConfig(BaseModel):
    """Configuration for the consensus protocol."""

    panel: list[str] = Field(default_factory=list)
    proposer_strategy: str = "round_robin"
    challenge_types: list[ChallengeFraming] = Field(
        default_factory=_default_challenge_types
    )
    min_challengers: int = 2


class CostConfig(BaseModel):
    """Cost tracking and limits."""

    warn_threshold: float = 1.00
    hard_limit: float = Field(default=10.00, ge=0, allow_inf_nan=False)
    token_hard_limit: int = Field(default=0, ge=0, strict=True)
    max_output_tokens: int = Field(default=32768, gt=0, strict=True)
    show_running_cost: bool = True
    receipt_directory: str | None = None


class DatabaseConfig(BaseModel):
    """Database connection settings."""

    url: str = "sqlite+aiosqlite:///~/.local/share/duh/duh.db"
    pool_size: int = 5
    max_overflow: int = 10
    pool_timeout: int = 30
    pool_recycle: int = 3600


class LoggingConfig(BaseModel):
    """Logging configuration."""

    level: str = "INFO"
    file: str = ""
    structured: bool = False


class WebReadConfig(BaseModel):
    """Opt-in authenticated local MCP source reader; never an arbitrary URL proxy."""

    connection_file: str | None = None
    budget_safe: bool = False
    tool_name: str = "web_read"
    arguments: dict[str, str] = Field(default_factory=dict)


class WebSearchConfig(BaseModel):
    """Web search tool configuration."""

    # "auto": Brave Search API when brave_api_key is set, else (and on any Brave
    # failure) the free ddgs scrapers in `engines`. "brave": Brave API only.
    # "duckduckgo": ddgs scrapers only. "tavily": Tavily API (unbudgeted only).
    # "webrouter": WebRouter's keyless providers (optional `webrouter` extra).
    backend: str = "auto"
    engines: str = "yahoo"
    region: str = "us-en"
    api_key: str | None = None
    # Falls back to the BRAVE_API_KEY env var. Brave fees are the operator's
    # cost (their own key), outside any run budget.
    brave_api_key: str | None = None
    # Brave's free plan allows 1 request/second; paid plans can lower this.
    brave_min_interval_seconds: float = Field(default=1.1, ge=0)
    max_results: int = 5
    native: bool = True
    mcp: WebReadConfig | None = None


class CodeExecutionConfig(BaseModel):
    """Code execution tool configuration."""

    enabled: bool = False
    timeout: int = 30
    max_output: int = 10_000


class ToolsConfig(BaseModel):
    """Tool framework configuration."""

    enabled: bool = True
    max_rounds: int = Field(default=5, ge=0, strict=True)
    research: bool = False
    web_read: WebReadConfig = Field(default_factory=WebReadConfig)
    file_read_allowed_dir: str | None = None
    web_search: WebSearchConfig = Field(default_factory=WebSearchConfig)
    code_execution: CodeExecutionConfig = Field(default_factory=CodeExecutionConfig)


class VotingConfig(BaseModel):
    """Voting protocol configuration."""

    enabled: bool = False
    aggregation: str = "majority"


class DecomposeConfig(BaseModel):
    """Query decomposition configuration."""

    max_subtasks: int = 7
    parallel: bool = True


class TaxonomyConfig(BaseModel):
    """Decision taxonomy classification configuration."""

    enabled: bool = False
    model_ref: str = ""


class MailConfig(BaseModel):
    """Mail (SMTP) configuration for transactional emails."""

    host: str = ""
    port: int = 587
    username: str = ""
    password: str = ""
    encryption: str = ""  # "tls", "ssl", or "" for none
    from_address: str = ""
    from_name: str = "duh"


class AuthConfig(BaseModel):
    """Authentication configuration."""

    jwt_secret: str = ""  # must be set in production
    token_expiry_hours: int = 24
    registration_enabled: bool = True
    reset_token_expiry_minutes: int = 15
    public_base_url: str = "http://localhost:8484"


class APIConfig(BaseModel):
    """REST API server configuration."""

    host: str = "127.0.0.1"
    port: int = 8484
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])
    rate_limit: int = 60  # requests per minute per API key
    rate_limit_window: int = 60  # window in seconds


class GeneralConfig(BaseModel):
    """General engine settings."""

    max_rounds: int = 3
    decomposer_model: str = ""
    summary_model: str = ""
    stream_output: bool = True
    protocol: str = "consensus"
    decompose: bool = False


class DuhConfig(BaseModel):
    """Top-level configuration for duh."""

    local_only: bool = False
    general: GeneralConfig = Field(default_factory=GeneralConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)
    cost: CostConfig = Field(default_factory=CostConfig)
    providers: dict[str, ProviderConfig] = Field(
        default_factory=lambda: {
            "anthropic": ProviderConfig(api_key_env="ANTHROPIC_API_KEY"),
            "openai": ProviderConfig(api_key_env="OPENAI_API_KEY"),
            "google": ProviderConfig(api_key_env="GOOGLE_API_KEY"),
            "mistral": ProviderConfig(api_key_env="MISTRAL_API_KEY"),
            "perplexity": ProviderConfig(api_key_env="PERPLEXITY_API_KEY"),
        }
    )
    consensus: ConsensusConfig = Field(default_factory=ConsensusConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    tools: ToolsConfig = Field(default_factory=ToolsConfig)
    voting: VotingConfig = Field(default_factory=VotingConfig)
    decompose: DecomposeConfig = Field(default_factory=DecomposeConfig)
    taxonomy: TaxonomyConfig = Field(default_factory=TaxonomyConfig)
    api: APIConfig = Field(default_factory=APIConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    mail: MailConfig = Field(default_factory=MailConfig)
