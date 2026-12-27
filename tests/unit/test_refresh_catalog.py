"""Tests for the model list check in scripts/refresh_catalog.py."""

from __future__ import annotations

import importlib.util
import json
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

_PATH = Path(__file__).parents[2] / "scripts" / "refresh_catalog.py"
_spec = importlib.util.spec_from_file_location("refresh_catalog", _PATH)
assert _spec is not None and _spec.loader is not None
check = importlib.util.module_from_spec(_spec)
sys.modules["refresh_catalog"] = check
_spec.loader.exec_module(check)

TODAY = date(2026, 12, 26)


def _model(model_id: str = "gpt-a", **changes: Any) -> dict[str, Any]:
    return {
        "model_id": model_id,
        "display_name": model_id,
        "context_window": 1_000_000,
        "max_output_tokens": 64_000,
        "input_cost_per_mtok": 1.0,
        "output_cost_per_mtok": 5.0,
        **changes,
    }


def _lite(**changes: Any) -> dict[str, Any]:
    return {
        "input_cost_per_token": 1e-06,
        "output_cost_per_token": 5e-06,
        "max_input_tokens": 1_000_000,
        "max_output_tokens": 64_000,
        **changes,
    }


def _dev(released: str = "2026-06-01", **changes: Any) -> dict[str, Any]:
    return {
        "family": "gpt",
        "release_date": released,
        "canonical_model_id": "openai/x",
        "modalities": {"output": ["text"]},
        "cost": {"input": 1, "output": 5},
        "limit": {"context": 1_000_000, "output": 64_000},
        **changes,
    }


def _compare(
    model: dict[str, Any],
    lite: dict[str, Any] | None,
    dev: dict[str, Any] | None,
    **others: dict[str, Any],
) -> Any:
    """Compare one model; a second, matching one keeps both lists believable."""
    lites = {"gpt-ok": _lite()} | ({model["model_id"]: lite} if lite else {})
    devs = {"gpt-ok": _dev()} | ({model["model_id"]: dev} if dev else {}) | others
    catalog = {"openai": [_model("gpt-ok"), model]}
    return check.compare(catalog, lites, {"openai": {"models": devs}}, TODAY)


def test_nothing_to_report_when_everything_matches():
    report = _compare(_model(), _lite(), _dev())
    assert not report


def test_one_agreeing_list_is_enough():
    """Each list is late sometimes, so only a value nobody agrees with counts."""
    assert not _compare(_model(), _lite(output_cost_per_token=9e-06), _dev())
    assert not _compare(_model(), _lite(), _dev(cost={"input": 2, "output": 9}))


def test_price_that_matches_neither_list():
    report = _compare(
        _model(output_cost_per_mtok=6.0),
        _lite(),
        _dev(cost={"input": 1, "output": 7}),
    )
    assert report.mismatches == ["| `openai:gpt-a` | Output $/Mtok | $6 | $5 | $7 |"]


@pytest.mark.parametrize(
    ("ours", "lite", "cost", "name"),
    [
        (
            {"cached_input_cost_per_mtok": 0.2},
            {"cache_read_input_token_cost": 1e-07},
            {"cache_read": 0.1},
            "Cached input",
        ),
        (
            {"cache_write_cost_per_mtok": 1.0},
            {"cache_creation_input_token_cost": 1.25e-06},
            {"cache_write": 1.25},
            "Cache write",
        ),
    ],
)
def test_cache_prices_are_checked(ours, lite, cost, name):
    dev = _dev(cost={"input": 1, "output": 5, **cost})
    report = _compare(_model(**ours), _lite(**lite), dev)
    assert len(report.mismatches) == 1
    assert name in report.mismatches[0]


def test_long_prompt_prices_are_checked():
    lite = _lite(
        input_cost_per_token_above_200k_tokens=2e-06,
        output_cost_per_token_above_200k_tokens=7.5e-06,
    )
    tier = {"input": 2, "output": 7.5, "tier": {"type": "context", "size": 200_000}}
    dev = _dev(cost={"input": 1, "output": 5, "tiers": [tier]})
    ours = {
        "long_context_threshold": 200_000,
        "long_input_multiplier": 2.0,
        "long_output_multiplier": 1.5,
    }
    assert not _compare(_model(**ours), lite, dev)
    [row] = _compare(_model(), lite, dev).mismatches
    assert "no higher price | over 200,000: $2 in, $7.5 out" in row


def test_only_an_output_limit_above_both_lists_is_reported():
    assert not _compare(_model(max_output_tokens=32_000), _lite(), _dev())
    [row] = _compare(_model(max_output_tokens=99_000), _lite(), _dev()).mismatches
    assert row == "| `openai:gpt-a` | Max output | 99,000 | 64,000 | 64,000 |"


def test_retirement_dates():
    def retiring(day: str) -> Any:
        return _compare(_model(), _lite(deprecation_date=day), _dev())

    assert retiring("2026-12-31").retiring == ["- `openai:gpt-a`: 2026-12-31"]
    assert retiring("2026-11-30").retiring == ["- `openai:gpt-a`: 2026-11-30"]
    assert not retiring("2027-06-01")


def test_reviewed_models_stay_quiet_until_they_have_a_date(monkeypatch):
    dev = _dev(status="deprecated")
    assert _compare(_model(), _lite(), dev).deprecated == ["- `openai:gpt-a`"]
    monkeypatch.setitem(check.REVIEWED, "openai:gpt-a", "Still fine.")
    assert not _compare(_model(), _lite(), dev)
    soon = _lite(deprecation_date="2027-01-15")
    assert _compare(_model(), soon, dev).retiring == ["- `openai:gpt-a`: 2027-01-15"]


def test_model_in_neither_list():
    assert _compare(_model(), None, None).unlisted == ["- `openai:gpt-a`"]


def test_new_models():
    newer = {"released": "2026-12-01"}
    report = _compare(
        _model(),
        _lite(),
        _dev(),
        **{
            "gpt-b": _dev(**newer),
            "sol-a": _dev(**newer, family="gpt-sol"),
            "gpt-older": _dev("2026-05-01"),
            "sol-old": _dev("2026-08-01", family="gpt-sol"),
            "gpt-b-healthcare": _dev(**newer),
            "gpt-draw": _dev(**newer, modalities={"output": ["image"]}),
            "gpt-gone": _dev(**newer, status="deprecated"),
            "other-maker": _dev(**newer, family="glm", canonical_model_id="z/glm"),
            "bad`id @someone": _dev(**newer),
        },
    )
    assert report.new == [
        "- `openai:gpt-b`: released 2026-12-01, $1 in and $5 out per million tokens",
        "- `openai:sol-a`: released 2026-12-01, $1 in and $5 out per million tokens",
    ]


def test_a_reviewed_model_also_covers_older_ones_in_its_family(monkeypatch):
    monkeypatch.setitem(check.REVIEWED, "openai:sol-b", "Left out.")
    sols = {
        "sol-a": _dev("2026-11-01", family="gpt-sol"),
        "sol-b": _dev("2026-12-01", family="gpt-sol"),
    }
    assert not _compare(_model(), _lite(), _dev(), **sols)
    sols["sol-c"] = _dev("2026-12-20", family="gpt-sol")
    [row] = _compare(_model(), _lite(), _dev(), **sols).new
    assert "sol-c" in row


def test_a_list_that_changed_format_is_an_error():
    """Otherwise the models would just look unlisted."""
    catalog = {"openai": [_model()]}
    good = {"openai": {"models": {"gpt-a": _dev()}}}
    with pytest.raises(check.CheckError, match="LiteLLM lists only 0"):
        check.compare(catalog, {"models": {}}, good, TODAY)
    with pytest.raises(check.CheckError, match=r"models\.dev lists only 0"):
        check.compare(catalog, {"gpt-a": _lite()}, {"data": []}, TODAY)


def test_unreadable_list_is_an_error(monkeypatch):
    def offline(*_args: Any, **_kwargs: Any) -> None:
        raise OSError("offline")

    monkeypatch.setattr(check.urllib.request, "urlopen", offline)
    monkeypatch.setattr(sys, "argv", ["refresh_catalog.py", "--issue"])
    assert check.main() == 2


class TestIssue:
    @pytest.fixture
    def gh(self, monkeypatch):
        """A stand-in for the gh command that remembers what it was asked."""

        class FakeGh:
            issues: list[dict[str, Any]] = []  # noqa: RUF012
            calls: list[tuple[str, ...]] = []  # noqa: RUF012

            def __call__(self, *args: str, stdin: str | None = None) -> str:
                if args[:2] == ("issue", "list"):
                    return json.dumps(self.issues)
                self.calls.append((*args[1:3], *([stdin] if stdin else [])))
                return "https://example.test/1\n"

        fake = FakeGh()
        fake.issues, fake.calls = [], []
        monkeypatch.setattr(check, "_gh", fake)
        return fake

    def _issue(self, body: str, title: str = check.ISSUE_TITLE) -> dict[str, Any]:
        return {"number": 7, "title": title, "body": body}

    def test_opens_one(self, gh):
        report = check.Report(unlisted=["- `a:b`"])
        gh.issues = [self._issue("x", title="Something else")]
        check.sync_issue(report)
        assert gh.calls == [("create", "--title", report.markdown())]

    def test_same_report_changes_nothing(self, gh):
        report = check.Report(unlisted=["- `a:b`"])
        gh.issues = [self._issue(report.markdown().replace("\n", "\r\n") + "\r\n")]
        check.sync_issue(report)
        assert gh.calls == []

    def test_changed_report_updates_and_comments(self, gh):
        report = check.Report(unlisted=["- `a:b`"])
        gh.issues = [self._issue("old")]
        check.sync_issue(report)
        assert gh.calls == [("edit", "7", report.markdown()), ("comment", "7")]

    def test_closes_when_nothing_is_left(self, gh):
        check.sync_issue(check.Report())
        assert gh.calls == []
        gh.issues = [self._issue("old")]
        check.sync_issue(check.Report())
        assert gh.calls == [("close", "7")]
