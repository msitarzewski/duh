"""Tests for configuration loading and validation."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import dotenv.main
import pytest
from pydantic import ValidationError

from duh.config import loader
from duh.config.loader import _deep_merge, load_config
from duh.config.schema import (
    ConsensusConfig,
    CostConfig,
    DatabaseConfig,
    DuhConfig,
    GeneralConfig,
    LoggingConfig,
    ProviderConfig,
)
from duh.core.errors import ConfigError

# ─── Schema Defaults ──────────────────────────────────────────


class TestSchemaDefaults:
    def test_duh_config_all_defaults(self):
        cfg = DuhConfig()
        assert cfg.general.max_rounds == 3
        assert cfg.general.stream_output is True
        assert cfg.database.url == "sqlite+aiosqlite:///~/.local/share/duh/duh.db"
        assert cfg.cost.warn_threshold == 1.00
        assert cfg.cost.hard_limit == 10.00
        assert "anthropic" in cfg.providers
        assert "openai" in cfg.providers
        assert cfg.providers["anthropic"].api_key_env == "ANTHROPIC_API_KEY"
        assert cfg.providers["openai"].api_key_env == "OPENAI_API_KEY"
        assert cfg.consensus.proposer_strategy == "round_robin"
        assert cfg.logging.level == "INFO"

    def test_general_config_defaults(self):
        cfg = GeneralConfig()
        assert cfg.max_rounds == 3
        assert cfg.decomposer_model == ""
        assert cfg.summary_model == ""
        assert cfg.stream_output is True

    def test_cost_config_defaults(self):
        cfg = CostConfig()
        assert cfg.warn_threshold == 1.00
        assert cfg.hard_limit == 10.00
        assert cfg.show_running_cost is True

    def test_database_config_defaults(self):
        cfg = DatabaseConfig()
        assert "sqlite" in cfg.url

    def test_consensus_config_defaults(self):
        cfg = ConsensusConfig()
        assert cfg.panel == []
        assert cfg.proposer_strategy == "round_robin"
        assert "flaw" in cfg.challenge_types
        assert "devils_advocate" in cfg.challenge_types
        assert cfg.min_challengers == 2

    def test_logging_config_defaults(self):
        cfg = LoggingConfig()
        assert cfg.level == "INFO"
        assert cfg.file == ""
        assert cfg.structured is False

    def test_provider_config_defaults(self):
        cfg = ProviderConfig()
        assert cfg.enabled is True
        assert cfg.api_key is None
        assert cfg.api_key_env is None
        assert cfg.base_url is None
        assert cfg.models == []


# ─── Schema Validation ────────────────────────────────────────


class TestSchemaValidation:
    def test_provider_config_with_values(self):
        cfg = ProviderConfig(
            enabled=True,
            api_key_env="ANTHROPIC_API_KEY",
            default_model="claude-sonnet-4-6",
            models=["claude-opus-4-6", "claude-sonnet-4-6"],
        )
        assert cfg.api_key_env == "ANTHROPIC_API_KEY"
        assert len(cfg.models) == 2

    def test_duh_config_from_dict(self):
        data = {
            "general": {"max_rounds": 5},
            "cost": {"hard_limit": 50.0},
            "providers": {
                "anthropic": {
                    "api_key_env": "ANTHROPIC_API_KEY",
                    "default_model": "claude-opus-4-6",
                }
            },
        }
        cfg = DuhConfig.model_validate(data)
        assert cfg.general.max_rounds == 5
        assert cfg.cost.hard_limit == 50.0
        assert "anthropic" in cfg.providers
        assert cfg.providers["anthropic"].api_key_env == "ANTHROPIC_API_KEY"

    def test_invalid_type_raises(self):
        with pytest.raises(ValidationError):
            DuhConfig.model_validate({"general": {"max_rounds": "not_a_number"}})

    def test_extra_fields_ignored_by_default(self):
        """Unknown keys in TOML should not crash config loading."""
        cfg = DuhConfig.model_validate({"unknown_section": {"foo": "bar"}})
        assert cfg.general.max_rounds == 3  # defaults preserved


# ─── Deep Merge ───────────────────────────────────────────────


class TestDeepMerge:
    def test_flat_merge(self):
        base = {"a": 1, "b": 2}
        override = {"b": 3, "c": 4}
        result = _deep_merge(base, override)
        assert result == {"a": 1, "b": 3, "c": 4}

    def test_nested_merge(self):
        base = {"general": {"max_rounds": 3, "stream_output": True}}
        override = {"general": {"max_rounds": 5}}
        result = _deep_merge(base, override)
        assert result["general"]["max_rounds"] == 5
        assert result["general"]["stream_output"] is True

    def test_override_replaces_non_dict(self):
        base = {"key": "old"}
        override = {"key": "new"}
        result = _deep_merge(base, override)
        assert result["key"] == "new"

    def test_base_unchanged(self):
        base = {"a": 1}
        override = {"a": 2}
        _deep_merge(base, override)
        assert base["a"] == 1  # original not mutated


# ─── TOML Loading ─────────────────────────────────────────────


class TestLoadConfig:
    def test_defaults_when_no_files(self, tmp_path, monkeypatch):
        """With no config files, returns all defaults."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("DUH_CONFIG", raising=False)
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

        cfg = load_config()
        assert cfg.general.max_rounds == 3
        assert "anthropic" in cfg.providers
        assert "openai" in cfg.providers

    def test_load_from_explicit_path(self, tmp_path):
        toml_file = tmp_path / "test.toml"
        toml_file.write_text("[general]\nmax_rounds = 7\n\n[cost]\nhard_limit = 25.0\n")
        cfg = load_config(path=toml_file)
        assert cfg.general.max_rounds == 7
        assert cfg.cost.hard_limit == 25.0
        assert cfg.general.stream_output is True  # default preserved

    def test_load_with_providers(self, tmp_path):
        toml_file = tmp_path / "test.toml"
        toml_file.write_text(
            "[providers.anthropic]\n"
            'api_key_env = "ANTHROPIC_API_KEY"\n'
            'default_model = "claude-opus-4-6"\n'
        )
        cfg = load_config(path=toml_file)
        assert "anthropic" in cfg.providers
        assert cfg.providers["anthropic"].default_model == "claude-opus-4-6"

    def test_explicit_path_not_found_raises(self, tmp_path):
        with pytest.raises(ConfigError, match="not found"):
            load_config(path=tmp_path / "nonexistent.toml")

    def test_invalid_toml_raises(self, tmp_path):
        bad = tmp_path / "bad.toml"
        bad.write_text("[invalid\n")
        with pytest.raises(ConfigError, match="Invalid TOML"):
            load_config(path=bad)

    def test_overrides_applied(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("DUH_CONFIG", raising=False)
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

        cfg = load_config(overrides={"general": {"max_rounds": 10}})
        assert cfg.general.max_rounds == 10

    def test_overrides_beat_file(self, tmp_path):
        toml_file = tmp_path / "test.toml"
        toml_file.write_text("[general]\nmax_rounds = 5\n")
        cfg = load_config(path=toml_file, overrides={"general": {"max_rounds": 99}})
        assert cfg.general.max_rounds == 99


# ─── Environment Variables ────────────────────────────────────


class TestEnvVarOverrides:
    def test_duh_config_env_path(self, tmp_path, monkeypatch):
        toml_file = tmp_path / "env.toml"
        toml_file.write_text("[general]\nmax_rounds = 12\n")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("DUH_CONFIG", str(toml_file))
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

        cfg = load_config()
        assert cfg.general.max_rounds == 12

    def test_duh_config_env_missing_file_raises(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.setenv("DUH_CONFIG", str(tmp_path / "nope.toml"))
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

        with pytest.raises(ConfigError, match="non-existent"):
            load_config()

    def test_api_key_resolved_from_env(self, tmp_path, monkeypatch):
        toml_file = tmp_path / "test.toml"
        toml_file.write_text(
            '[providers.anthropic]\napi_key_env = "ANTHROPIC_API_KEY"\n'
        )
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-key-123")
        cfg = load_config(path=toml_file)
        assert cfg.providers["anthropic"].api_key == "sk-test-key-123"

    def test_api_key_not_overwritten_if_set(self, tmp_path, monkeypatch):
        toml_file = tmp_path / "test.toml"
        toml_file.write_text(
            "[providers.anthropic]\n"
            'api_key = "sk-explicit"\n'
            'api_key_env = "ANTHROPIC_API_KEY"\n'
        )
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-from-env")
        cfg = load_config(path=toml_file)
        assert cfg.providers["anthropic"].api_key == "sk-explicit"

    def test_api_key_none_when_env_not_set(self, tmp_path, monkeypatch):
        toml_file = tmp_path / "test.toml"
        toml_file.write_text('[providers.anthropic]\napi_key_env = "MISSING_KEY_VAR"\n')
        monkeypatch.delenv("MISSING_KEY_VAR", raising=False)
        cfg = load_config(path=toml_file)
        assert cfg.providers["anthropic"].api_key is None


# ─── File Discovery ───────────────────────────────────────────


class TestFileDiscovery:
    def test_project_local_config(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("DUH_CONFIG", raising=False)
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

        (tmp_path / "duh.toml").write_text("[general]\nmax_rounds = 8\n")
        cfg = load_config()
        assert cfg.general.max_rounds == 8

    def test_user_config_xdg(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        monkeypatch.delenv("DUH_CONFIG", raising=False)

        xdg_dir = tmp_path / "xdg" / "duh"
        xdg_dir.mkdir(parents=True)
        (xdg_dir / "config.toml").write_text("[cost]\nhard_limit = 99.0\n")

        cfg = load_config()
        assert cfg.cost.hard_limit == 99.0

    def test_project_overrides_user(self, tmp_path, monkeypatch):
        """Project-local config takes precedence over user config."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        monkeypatch.delenv("DUH_CONFIG", raising=False)

        xdg_dir = tmp_path / "xdg" / "duh"
        xdg_dir.mkdir(parents=True)
        (xdg_dir / "config.toml").write_text("[general]\nmax_rounds = 2\n")
        (tmp_path / "duh.toml").write_text("[general]\nmax_rounds = 9\n")

        cfg = load_config()
        assert cfg.general.max_rounds == 9

    def test_merge_preserves_non_overlapping(self, tmp_path, monkeypatch):
        """Non-overlapping sections merge together."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        monkeypatch.delenv("DUH_CONFIG", raising=False)

        xdg_dir = tmp_path / "xdg" / "duh"
        xdg_dir.mkdir(parents=True)
        (xdg_dir / "config.toml").write_text("[cost]\nhard_limit = 50.0\n")
        (tmp_path / "duh.toml").write_text("[general]\nmax_rounds = 6\n")

        cfg = load_config()
        assert cfg.cost.hard_limit == 50.0
        assert cfg.general.max_rounds == 6


class TestCloudflareEnv:
    def _isolate(self, tmp_path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("DUH_CONFIG", raising=False)
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

    def test_cloudflare_configured_from_env(self, tmp_path, monkeypatch):
        """Both CLOUDFLARE_* env vars -> a cloudflare provider is configured."""
        self._isolate(tmp_path, monkeypatch)
        monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct123")
        monkeypatch.setenv("CLOUDFLARE_WORKERS_AI_TOKEN", "tok-secret")

        cfg = load_config()
        assert "cloudflare" in cfg.providers
        prov = cfg.providers["cloudflare"]
        assert prov.api_key == "tok-secret"
        assert prov.base_url == (
            "https://api.cloudflare.com/client/v4/accounts/acct123/ai/v1"
        )

    def test_cloudflare_absent_without_env(self, tmp_path, monkeypatch):
        """Missing either var -> no cloudflare provider.

        Set to empty rather than delete: load_config() runs load_dotenv(),
        which would otherwise repopulate these from the repo .env. An empty
        env var is treated as "existing" (not overridden) and as absent by
        _resolve_cloudflare.
        """
        self._isolate(tmp_path, monkeypatch)
        monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "")
        monkeypatch.setenv("CLOUDFLARE_WORKERS_AI_TOKEN", "")

        cfg = load_config()
        assert "cloudflare" not in cfg.providers

    def test_cloudflare_requires_both(self, tmp_path, monkeypatch):
        """Only the account ID (no token) -> not configured."""
        self._isolate(tmp_path, monkeypatch)
        monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "acct123")
        monkeypatch.setenv("CLOUDFLARE_WORKERS_AI_TOKEN", "")

        cfg = load_config()
        assert "cloudflare" not in cfg.providers


class TestUserEnvFile:
    @pytest.fixture
    def env_files(self, tmp_path, monkeypatch):
        """Real .env loading, with the checkout's file swapped for a temporary one.

        The bare load_dotenv() call would find a developer's own .env.
        """
        checkout = tmp_path / "checkout.env"
        user = tmp_path / "xdg" / "duh" / ".env"
        user.parent.mkdir(parents=True)
        (tmp_path / "cwd").mkdir()
        monkeypatch.chdir(tmp_path / "cwd")
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        monkeypatch.delenv("PYTHON_DOTENV_DISABLED")
        monkeypatch.setattr(
            loader,
            "load_dotenv",
            lambda path=checkout: dotenv.main.load_dotenv(path),
        )
        with patch.dict(os.environ):
            yield checkout, user

    def test_user_env_file_supplies_keys(self, env_files):
        _, user = env_files
        user.write_text(
            "OPENAI_API_KEY=user-key\n"
            "BRAVE_API_KEY=user-brave\n"
            "CLOUDFLARE_ACCOUNT_ID=acct\n"
            "CLOUDFLARE_WORKERS_AI_TOKEN=user-token\n"
        )
        cfg = load_config()
        assert cfg.providers["openai"].api_key == "user-key"
        assert cfg.providers["cloudflare"].api_key == "user-token"
        assert cfg.tools.web_search.brave_api_key == "user-brave"

    def test_environment_then_checkout_win_over_user_file(self, env_files, monkeypatch):
        checkout, user = env_files
        monkeypatch.setenv("OPENAI_API_KEY", "shell-key")
        checkout.write_text(
            "OPENAI_API_KEY=checkout-key\nANTHROPIC_API_KEY=checkout-key\n"
        )
        user.write_text(
            "OPENAI_API_KEY=user-key\n"
            "ANTHROPIC_API_KEY=user-key\n"
            "GOOGLE_API_KEY=user-key\n"
        )
        cfg = load_config()
        assert cfg.providers["openai"].api_key == "shell-key"
        assert cfg.providers["anthropic"].api_key == "checkout-key"
        assert cfg.providers["google"].api_key == "user-key"

    def test_missing_user_file_is_fine(self, env_files):
        assert load_config().providers["openai"].api_key is None

    def test_env_file_in_working_directory_is_not_read(self, env_files):
        Path(".env").write_text("OPENAI_API_KEY=untrusted-folder-key\n")
        assert load_config().providers["openai"].api_key is None

    def test_loading_can_be_disabled(self, env_files, monkeypatch):
        _, user = env_files
        user.write_text("OPENAI_API_KEY=user-key\n")
        monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
        assert load_config().providers["openai"].api_key is None


class TestBraveEnv:
    def _isolate(self, tmp_path, monkeypatch) -> None:
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("HOME", str(tmp_path))
        monkeypatch.delenv("DUH_CONFIG", raising=False)
        monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)

    def test_brave_key_comes_from_env(self, tmp_path, monkeypatch):
        self._isolate(tmp_path, monkeypatch)
        monkeypatch.setenv("BRAVE_API_KEY", "synthetic-brave-key")
        cfg = load_config()
        assert cfg.tools.web_search.brave_api_key == "synthetic-brave-key"
        assert cfg.tools.web_search.backend == "auto"

    def test_empty_brave_env_leaves_search_on_free_scrapers(
        self, tmp_path, monkeypatch
    ):
        self._isolate(tmp_path, monkeypatch)
        monkeypatch.setenv("BRAVE_API_KEY", "")
        cfg = load_config()
        assert cfg.tools.web_search.brave_api_key is None

    def test_configured_brave_key_is_not_replaced_by_env(self, tmp_path, monkeypatch):
        self._isolate(tmp_path, monkeypatch)
        (tmp_path / "duh.toml").write_text(
            '[tools.web_search]\nbrave_api_key = "synthetic-config-key"\n'
        )
        monkeypatch.setenv("BRAVE_API_KEY", "synthetic-env-key")
        cfg = load_config()
        assert cfg.tools.web_search.brave_api_key == "synthetic-config-key"


@pytest.mark.parametrize("collect_only", [True, False])
def test_collection_and_session_isolation(tmp_path, collect_only):
    """Verify isolation before collection, setup, execution, and teardown."""
    project = tmp_path / "project"
    project.mkdir()
    repository = Path(__file__).resolve().parents[2]
    (project / "conftest.py").write_bytes(
        (repository / "tests/conftest.py").read_bytes()
    )
    home = tmp_path / "home"
    home.mkdir()
    xdg = home / "config"
    (xdg / "duh").mkdir(parents=True)
    decoy = (
        "[general]\nmax_rounds = 97\n"
        '[providers.openai]\napi_key = "isolated-config-decoy"\n'
    )
    (project / "duh.toml").write_text(decoy)
    (xdg / "duh/config.toml").write_text(decoy)
    override = project / "override.toml"
    override.write_text(decoy)
    (project / ".env").write_text("OPENAI_API_KEY=isolated-dotenv-decoy\n")
    keys = [
        "OPENAI_API_KEY",
        "ANTHROPIC_API_KEY",
        "GOOGLE_APPLICATION_CREDENTIALS",
        "MISTRAL_API_KEY",
        "PERPLEXITY_API_KEY",
        "CLOUDFLARE_WORKERS_AI_TOKEN",
        "STRIPE_SECRET_KEY",
        "SENTRY_DSN",
        "DUH_JWT_SECRET",
        "DUH_MAIL_PASSWORD",
        "AWS_SECRET_ACCESS_KEY",
        "AZURE_OPENAI_API_KEY",
        "GITHUB_TOKEN",
        "DATABASE_URL",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
    ]
    probe = r"""
import os
import socket
import pytest
import dotenv
from duh.config.loader import load_config

KEYS = __KEYS__

def assert_isolated():
    assert all(key not in os.environ for key in KEYS)
    assert os.environ["PYTHON_DOTENV_DISABLED"] == "1"
    assert os.environ["DUH_DATABASE_URL"] == "sqlite+aiosqlite:///:memory:"
    assert dotenv.load_dotenv(".env") is False
    config = load_config()
    assert config.general.max_rounds == 3
    assert all(provider.api_key is None for provider in config.providers.values())
    for name in ("connect", "connect_ex", "send", "sendall"):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
            args = (("127.0.0.1", 9),) if name.startswith("connect") else (b"fixture",)
            with pytest.raises(pytest.fail.Exception):
                getattr(client, name)(*args)
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
        with pytest.raises(pytest.fail.Exception):
            client.sendto(b"fixture", ("127.0.0.1", 9))
        if hasattr(client, "sendmsg"):
            with pytest.raises(pytest.fail.Exception):
                client.sendmsg([b"fixture"], [], 0, ("127.0.0.1", 9))
    queries = [
        lambda: socket.getaddrinfo("127.0.0.1", 9, flags=socket.AI_NUMERICHOST),
        lambda: socket.gethostbyname("127.0.0.1"),
        lambda: socket.gethostbyname_ex("127.0.0.1"),
        lambda: socket.gethostbyaddr("127.0.0.1"),
        lambda: socket.getnameinfo(
            ("127.0.0.1", 9), socket.NI_NUMERICHOST | socket.NI_NUMERICSERV
        ),
    ]
    for query in queries:
        with pytest.raises(pytest.fail.Exception):
            query()
    left, right = socket.socketpair()
    try:
        left.sendall(b"fixture")
        assert right.recv(7) == b"fixture"
    finally:
        left.close()
        right.close()

assert_isolated()

@pytest.fixture(scope="session", autouse=True)
def session_probe():
    assert_isolated()
    yield
    assert_isolated()

def test_function_probe():
    assert_isolated()
""".replace("__KEYS__", repr(keys))
    probe += "\n"
    (project / "test_probe.py").write_text(probe)
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "PYTHONPATH": str(repository / "src"),
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "PYTHON_DOTENV_DISABLED": "0",
        "XDG_CONFIG_HOME": str(xdg),
        "DUH_CONFIG": str(override),
        "DUH_DATABASE_URL": "sqlite+aiosqlite:////isolated-decoy-never-open.db",
        **dict.fromkeys(keys, "isolated-environment-decoy"),
    }
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-p",
        "pytest_asyncio.plugin",
        "-o",
        "asyncio_mode=auto",
        "-q",
        "test_probe.py",
    ]
    if collect_only:
        command.append("--collect-only")
    result = subprocess.run(
        command, cwd=project, env=env, text=True, capture_output=True, timeout=30
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "fields",
    [
        {"hard_limit": -1},
        {"hard_limit": float("nan")},
        {"hard_limit": float("inf")},
        {"token_hard_limit": -1},
        {"token_hard_limit": 1.5},
        {"max_output_tokens": 0},
    ],
)
def test_budget_configuration_rejects_invalid_limits(fields):
    with pytest.raises(ValidationError):
        CostConfig(**fields)
