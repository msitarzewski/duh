#!/usr/bin/env python3
"""Check duh's model list against two public price lists.

Compares ``duh.providers.catalog.MODEL_CATALOG`` with LiteLLM and models.dev
and reports:

- models that are retired, about to be, or marked as deprecated
- prices and limits that neither list agrees with
- models neither list knows, whose prices can't be checked
- new models from providers duh supports

It only reports; it never edits the catalog. It needs no API keys. The weekly
workflow (``.github/workflows/model-check.yml``) runs it with ``--issue``.

The lists can be late to mark a model as retired. Only a real request shows
that a model still answers, so ``--live`` sends one small request to each,
using your own keys. That costs a few cents.

Usage:
    uv run python scripts/refresh_catalog.py          # print the report
    uv run python scripts/refresh_catalog.py --live   # and try every model
    uv run python scripts/refresh_catalog.py --issue  # open or update the issue
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import re
import subprocess
import urllib.request
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from duh.providers.catalog import MODEL_CATALOG

LITELLM_URL = (
    "https://raw.githubusercontent.com/BerriAI/litellm/main/"
    "model_prices_and_context_window.json"
)
MODELS_DEV_URL = "https://models.dev/api.json"

# How each list names duh's providers.
_LITELLM_PREFIX = {
    "anthropic": "",
    "openai": "",
    "google": "gemini/",
    "mistral": "mistral/",
    "perplexity": "perplexity/",
    "cloudflare": "cloudflare/",
}
_MODELS_DEV_ID = {"cloudflare": "cloudflare-workers-ai"}

# Models someone looked at and decided about, with the reason. They are no
# longer reported as new or deprecated; a retirement date still is.
REVIEWED: dict[str, str] = {
    "anthropic:claude-fable-5-2": "At $40 output it would become a default debater.",
    "openai:gpt-6.3-astra": "Can't use tools through Chat Completions; $40 output.",
    "openai:gpt-6.2-sol": "Can't use tools through Chat Completions.",
}

ISSUE_TITLE = "Model list needs a review"
_NEW_FOR = timedelta(days=90)
_RETIRES_WITHIN = timedelta(days=90)
# Versions for one industry, which duh's general questions don't need.
_SPECIALIZED = re.compile(r"-healthcare$")
# Ids come from other people's lists and end up in a GitHub issue.
_SAFE_ID = re.compile(r"[@\w./:-]+")
# One question costs far more here than on every other model together.
_NOT_TRIED_LIVE = {"sonar-deep-research"}


class CheckError(Exception):
    """The check couldn't run, so a quiet result would be misleading."""


@dataclass(frozen=True)
class Listing:
    """What one public list says about a model. Prices are USD per Mtok."""

    prices: dict[str, float]
    long_prompt: tuple[int, float, float] | None  # threshold, input, output
    context: int | None
    max_output: int | None
    retires: str | None = None
    deprecated: bool = False


@dataclass
class Report:
    retiring: list[str] = field(default_factory=list)
    deprecated: list[str] = field(default_factory=list)
    mismatches: list[str] = field(default_factory=list)
    unlisted: list[str] = field(default_factory=list)
    new: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return any(vars(self).values())

    def markdown(self) -> str:
        """The report. It carries no run date: a changed text means news."""
        parts = [
            f"duh's model list was compared with [LiteLLM]({LITELLM_URL}) and "
            f"[models.dev]({MODELS_DEV_URL}). Check the provider's own page "
            "before changing a price."
        ]
        table = "| Model | What | duh | LiteLLM | models.dev |\n|---|---|---|---|---|"
        for title, head, rows in (
            ("Retired or retiring soon", None, self.retiring),
            ("Marked as deprecated", None, self.deprecated),
            ("Matches neither list", table, self.mismatches),
            ("In neither list, so not checked", None, self.unlisted),
            ("New models", None, self.new),
        ):
            if rows:
                body = "\n".join([head, *rows] if head else rows)
                parts.append(f"### {title}\n\n{body}")
        parts.append(
            "Models are listed in `src/duh/providers/catalog.py`. To keep one as it "
            "is or leave it out on purpose, add it to `REVIEWED` in "
            "`scripts/refresh_catalog.py` with the reason. This issue updates every "
            "week and closes itself when nothing is left."
        )
        return "\n\n".join(parts)


# ── Reading the lists ──────────────────────────────────────────


def fetch(url: str) -> dict[str, Any]:
    failure: Exception | None = None
    for _ in range(3):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "duh"})
            with urllib.request.urlopen(request, timeout=30) as response:
                data = json.load(response)
            if isinstance(data, dict):
                return data
            failure = TypeError("expected a JSON object")
        except (OSError, ValueError) as exc:
            failure = exc
    raise CheckError(f"Could not read {url}: {failure}")


def litellm_listing(feed: dict[str, Any], provider: str, model: str) -> Listing | None:
    entry = feed.get(_LITELLM_PREFIX.get(provider, f"{provider}/") + model)
    if not isinstance(entry, dict):
        return None

    def per_mtok(key: str) -> float | None:
        value = entry.get(key)
        return None if value is None else float(value) * 1_000_000

    tiers = sorted(
        int(match[1])
        for key in entry
        if (match := re.fullmatch(r"input_cost_per_token_above_(\d+)k_tokens", key))
    )
    long_prompt = None
    if tiers:
        above = f"_above_{tiers[0]}k_tokens"
        long_prompt = (
            tiers[0] * 1000,
            per_mtok("input_cost_per_token" + above) or 0.0,
            per_mtok("output_cost_per_token" + above) or 0.0,
        )
    prices = {
        "Input": per_mtok("input_cost_per_token"),
        "Output": per_mtok("output_cost_per_token"),
        "Cached input": per_mtok("cache_read_input_token_cost"),
        "Cache write": per_mtok("cache_creation_input_token_cost"),
    }
    return Listing(
        prices={k: v for k, v in prices.items() if v is not None},
        long_prompt=long_prompt,
        context=entry.get("max_input_tokens"),
        max_output=entry.get("max_output_tokens"),
        retires=entry.get("deprecation_date"),
    )


def models_dev_models(feed: dict[str, Any], provider: str) -> dict[str, Any]:
    entry = feed.get(_MODELS_DEV_ID.get(provider, provider)) or {}
    models = entry.get("models")
    return models if isinstance(models, dict) else {}


def models_dev_listing(
    feed: dict[str, Any], provider: str, model: str
) -> Listing | None:
    entry = models_dev_models(feed, provider).get(model)
    if not isinstance(entry, dict):
        return None
    cost = entry.get("cost") or {}
    limit = entry.get("limit") or {}
    tiers = sorted(
        (int(t["tier"]["size"]), float(t["input"]), float(t["output"]))
        for t in cost.get("tiers") or []
        if t["tier"]["type"] == "context"
    )
    names = {
        "Input": "input",
        "Output": "output",
        "Cached input": "cache_read",
        "Cache write": "cache_write",
    }
    return Listing(
        prices={k: float(cost[v]) for k, v in names.items() if v in cost},
        long_prompt=tiers[0] if tiers else None,
        context=limit.get("context"),
        max_output=limit.get("output"),
        deprecated=entry.get("status") == "deprecated",
    )


def our_listing(model: dict[str, Any]) -> Listing:
    prices = {
        "Input": model["input_cost_per_mtok"],
        "Output": model["output_cost_per_mtok"],
        "Cached input": model.get("cached_input_cost_per_mtok"),
        "Cache write": model.get("cache_write_cost_per_mtok"),
    }
    threshold = model.get("long_context_threshold")
    return Listing(
        prices={k: v for k, v in prices.items() if v is not None},
        long_prompt=threshold
        and (
            threshold,
            model["input_cost_per_mtok"] * model.get("long_input_multiplier", 1.0),
            model["output_cost_per_mtok"] * model.get("long_output_multiplier", 1.0),
        ),
        context=model["context_window"],
        max_output=model["max_output_tokens"],
    )


# ── Comparing ──────────────────────────────────────────────────


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, tuple) and isinstance(b, tuple):
        return all(_same(x, y) for x, y in zip(a, b, strict=True))
    if a is None or b is None:
        return a is b
    return math.isclose(a, b, rel_tol=1e-6)


def _money(value: Any) -> str:
    return "not listed" if value is None else f"${value:.4f}".rstrip("0").rstrip(".")


def _tokens(value: Any) -> str:
    return "not listed" if value is None else f"{value:,}"


def _long(value: Any) -> str:
    if value is None:
        return "no higher price"
    return f"over {value[0]:,}: {_money(value[1])} in, {_money(value[2])} out"


def _mismatches(ref: str, ours: Listing, lists: list[Listing | None]) -> list[str]:
    """One table row for every value that no list agrees with."""
    checks: list[tuple[str, Any, list[Any], Any]] = [
        (f"{name} $/Mtok", price, [li and li.prices.get(name) for li in lists], _money)
        for name, price in ours.prices.items()
    ]
    checks.append(
        (
            "Long prompts",
            ours.long_prompt,
            [li and li.long_prompt for li in lists],
            _long,
        )
    )
    checks.append(
        ("Context", ours.context, [li and li.context for li in lists], _tokens)
    )
    rows = []
    for what, value, theirs, show in checks:
        known = [t for t, li in zip(theirs, lists, strict=True) if li is not None]
        if not any(_same(value, t) for t in known):
            cells = [
                "not listed" if li is None else show(t)
                for t, li in zip(theirs, lists, strict=True)
            ]
            rows.append(f"| `{ref}` | {what} | {show(value)} | {' | '.join(cells)} |")
    # A lower output limit is a choice; a higher one gets requests rejected.
    limits = [li.max_output for li in lists if li and li.max_output]
    if limits and ours.max_output and ours.max_output > max(limits):
        cells = [_tokens(li.max_output if li else None) for li in lists]
        rows.append(
            f"| `{ref}` | Max output | {ours.max_output:,} | {' | '.join(cells)} |"
        )
    return rows


def _new_models(
    provider: str, ours: set[str], feed: dict[str, Any], today: date
) -> list[str]:
    """Models newer than everything duh already knows in the same family."""
    models = models_dev_models(feed, provider)
    known = ours | {
        ref.split(":", 1)[1] for ref in REVIEWED if ref.startswith(f"{provider}:")
    }
    newest: dict[str, str] = {}
    for model in known & models.keys():
        family = models[model].get("family") or model
        released = models[model].get("release_date") or ""
        newest[family] = max(newest.get(family, ""), released)
    rows = []
    for model, entry in sorted(models.items()):
        released = entry.get("release_date") or ""
        family = entry.get("family") or model
        maker = (entry.get("canonical_model_id") or f"{provider}/").split("/")[0]
        if (
            model in known
            or released < (today - _NEW_FOR).isoformat()
            or released <= newest.get(family, "")
            # Some providers also host other makers' models.
            or (maker != provider and family not in newest)
            or entry.get("status") == "deprecated"
            or (entry.get("modalities") or {}).get("output") != ["text"]
            or _SPECIALIZED.search(model)
            or not _SAFE_ID.fullmatch(model)
            or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", released)
        ):
            continue
        cost = entry.get("cost") or {}
        rows.append(
            f"- `{provider}:{model}`: released {released}, "
            f"{_money(cost.get('input'))} in and {_money(cost.get('output'))} out "
            "per million tokens"
        )
    return rows


def compare(
    catalog: dict[str, list[dict[str, Any]]],
    litellm: dict[str, Any],
    models_dev: dict[str, Any],
    today: date,
) -> Report:
    report = Report()
    found = {"LiteLLM": 0, "models.dev": 0}
    total = 0
    for provider, models in catalog.items():
        for model in models:
            total += 1
            model_id = model["model_id"]
            ref = f"{provider}:{model_id}"
            lite = litellm_listing(litellm, provider, model_id)
            dev = models_dev_listing(models_dev, provider, model_id)
            found["LiteLLM"] += lite is not None
            found["models.dev"] += dev is not None
            if lite is None and dev is None:
                report.unlisted.append(f"- `{ref}`")
                continue
            retires = lite.retires if lite else None
            if retires and date.fromisoformat(retires) <= today + _RETIRES_WITHIN:
                report.retiring.append(f"- `{ref}`: {date.fromisoformat(retires)}")
            elif dev and dev.deprecated and ref not in REVIEWED:
                when = f", retires {date.fromisoformat(retires)}" if retires else ""
                report.deprecated.append(f"- `{ref}`{when}")
            report.mismatches += _mismatches(ref, our_listing(model), [lite, dev])
        ours = {m["model_id"] for m in models}
        report.new += _new_models(provider, ours, models_dev, today)
    for name, count in found.items():
        # A renamed field or key would otherwise look like a clean result.
        if count * 2 < total:
            raise CheckError(
                f"{name} lists only {count} of duh's {total} models. "
                "Its format has probably changed."
            )
    return report


# ── The GitHub issue ───────────────────────────────────────────


def _gh(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(
        ["gh", *args], input=stdin, check=True, stdout=subprocess.PIPE, text=True
    ).stdout


def sync_issue(report: Report) -> str:
    """Keep one issue up to date, and comment only when the report changes."""
    found = json.loads(
        _gh(
            *("issue", "list", "--app", "github-actions", "--state", "open"),
            *("--limit", "200", "--json", "number,title,body"),
        )
    )
    current = next((i for i in found if i["title"] == ISSUE_TITLE), None)
    if not report:
        if current is None:
            return "Nothing to report."
        number = str(current["number"])
        _gh("issue", "close", number, "--comment", "Nothing left to review.")
        return f"Closed issue {number}."
    body = report.markdown()
    if current is None:
        url = _gh(
            "issue", "create", "--title", ISSUE_TITLE, "--body-file", "-", stdin=body
        )
        return f"Opened {url.strip()}"
    number = str(current["number"])
    if current["body"].replace("\r\n", "\n").strip() == body.strip():
        return f"Issue {number} is up to date."
    _gh("issue", "edit", number, "--body-file", "-", stdin=body)
    _gh("issue", "comment", number, "--body", "The report above has changed.")
    return f"Updated issue {number}."


# ── Real requests ──────────────────────────────────────────────


async def try_models() -> list[str]:
    """Send every configured model one small request, and list the failures."""
    from duh.cli.app import _setup_providers
    from duh.config.loader import load_config
    from duh.core.errors import DuhError
    from duh.providers.base import PromptMessage
    from duh.providers.temperature import _LEARNED_NO_TEMPERATURE

    config = load_config()
    # With a limit set, duh never sends requests whose search fees it can't cap.
    config.cost.hard_limit = 0
    manager = await _setup_providers(config)
    by_provider: dict[str, list[str]] = {}
    for info in manager.list_all_models():
        if info.model_id not in _NOT_TRIED_LIVE:
            by_provider.setdefault(info.provider_id, []).append(info.model_ref)

    async def try_provider(refs: list[str]) -> list[str]:
        failures = []
        for ref in refs:  # one at a time: some providers limit parallel requests
            try:
                question = [PromptMessage(role="user", content="Reply with ok.")]
                await manager.send(ref, question, max_tokens=256)
            except DuhError as exc:
                failures.append(f"{ref}: {exc}")
        return failures

    results = await asyncio.gather(*map(try_provider, by_provider.values()))
    failures = [failure for result in results for failure in result]
    failures += [
        f"{model}: rejects temperature; add it to the no-temperature set"
        for model in sorted(_LEARNED_NO_TEMPERATURE)
    ]
    tried = sum(map(len, by_provider.values()))
    print(f"\nTried {tried} models for ${manager.total_cost:.4f}.")
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Check duh's model list against two public price lists."
    )
    parser.add_argument(
        "--live", action="store_true", help="also send each model a small request"
    )
    parser.add_argument(
        "--issue", action="store_true", help="open, update or close the GitHub issue"
    )
    args = parser.parse_args()
    try:
        report = compare(
            MODEL_CATALOG, fetch(LITELLM_URL), fetch(MODELS_DEV_URL), date.today()
        )
    except CheckError as exc:
        print(f"Check failed: {exc}")
        return 2
    print(report.markdown() if report else "Nothing to report.")
    if args.issue:
        print("\n" + sync_issue(report))
        return 0
    failures = asyncio.run(try_models()) if args.live else []
    if failures:
        print("\n".join(["Failed:", *failures]))
    return 1 if report or failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
