"""Tests for the epistemic confidence scoring system.

Tests _compute_rigor(), _domain_cap(), panel agreement from challenger
verdicts, and the combined
confidence = min(domain_cap * panel_agreement, rigor) formula.
"""

from __future__ import annotations

import pytest

from duh.consensus.handlers import (
    DOMAIN_CAPS,
    VERDICT_SCORES,
    _compute_confidence,
    _compute_rigor,
    _domain_cap,
    _panel_agreement,
)
from duh.consensus.machine import ChallengeResult

# ── Rigor computation (renamed from _compute_confidence) ─────


class TestComputeRigor:
    def test_all_genuine(self) -> None:
        challenges = [
            ChallengeResult("m1", "real issue"),
            ChallengeResult("m2", "another issue"),
        ]
        assert _compute_rigor(challenges) == 1.0

    def test_all_sycophantic(self) -> None:
        challenges = [
            ChallengeResult("m1", "great", sycophantic=True),
            ChallengeResult("m2", "good", sycophantic=True),
        ]
        assert _compute_rigor(challenges) == 0.5

    def test_mixed(self) -> None:
        challenges = [
            ChallengeResult("m1", "real issue"),
            ChallengeResult("m2", "great", sycophantic=True),
        ]
        assert _compute_rigor(challenges) == 0.75

    def test_empty(self) -> None:
        assert _compute_rigor([]) == 0.5

    def test_range_always_half_to_one(self) -> None:
        for n_genuine in range(5):
            for n_syc in range(5):
                if n_genuine + n_syc == 0:
                    continue
                challenges = [
                    ChallengeResult(f"g{i}", "issue") for i in range(n_genuine)
                ] + [
                    ChallengeResult(f"s{i}", "good", sycophantic=True)
                    for i in range(n_syc)
                ]
                rigor = _compute_rigor(challenges)
                assert 0.5 <= rigor <= 1.0, f"{n_genuine}g/{n_syc}s -> {rigor}"


# ── Domain cap lookup ────────────────────────────────────────


class TestDomainCap:
    def test_factual(self) -> None:
        assert _domain_cap("factual") == 0.95

    def test_technical(self) -> None:
        assert _domain_cap("technical") == 0.90

    def test_creative(self) -> None:
        assert _domain_cap("creative") == 0.85

    def test_judgment(self) -> None:
        assert _domain_cap("judgment") == 0.80

    def test_strategic(self) -> None:
        assert _domain_cap("strategic") == 0.70

    def test_unknown_intent(self) -> None:
        assert _domain_cap("nonexistent") == 0.85

    def test_none_intent(self) -> None:
        assert _domain_cap(None) == 0.85

    def test_all_caps_below_one(self) -> None:
        for intent, cap in DOMAIN_CAPS.items():
            assert cap < 1.0, f"{intent} cap {cap} >= 1.0"

    def test_all_caps_above_zero(self) -> None:
        for intent, cap in DOMAIN_CAPS.items():
            assert cap > 0.0, f"{intent} cap {cap} <= 0.0"


# ── Panel agreement ──────────────────────────────────────────


def _verdicts(*verdicts: str | None) -> list[ChallengeResult]:
    return [
        ChallengeResult(f"m{i}", "issue", verdict=v) for i, v in enumerate(verdicts)
    ]


class TestPanelAgreement:
    def test_scores_ordered_from_sound_to_wrong(self) -> None:
        scores = [VERDICT_SCORES[v] for v in ("sound", "minor", "major", "wrong")]
        assert scores == sorted(scores, reverse=True)
        assert scores[0] == 1.0
        assert scores[-1] > 0.0

    def test_average_of_verdicts(self) -> None:
        assert _panel_agreement(_verdicts("sound", "minor")) == pytest.approx(0.9)

    def test_missing_verdicts_ignored(self) -> None:
        assert _panel_agreement(_verdicts("major", None)) == 0.5

    def test_no_verdicts_returns_none(self) -> None:
        assert _panel_agreement(_verdicts(None, None)) is None
        assert _panel_agreement([]) is None

    def test_sycophantic_verdicts_excluded(self) -> None:
        challenges = [
            ChallengeResult("m1", "great answer", sycophantic=True, verdict="sound"),
            ChallengeResult("m2", "real issue", verdict="major"),
        ]
        assert _panel_agreement(challenges) == 0.5

    def test_unknown_verdict_ignored(self) -> None:
        assert _panel_agreement(_verdicts("maybe", "wrong")) == 0.2


# ── Combined epistemic confidence ────────────────────────────


class TestEpistemicConfidence:
    """confidence = min(domain_cap * panel_agreement, rigor)."""

    def test_technical_sound_and_minor(self) -> None:
        """0.90 cap x 0.9 agreement = 0.81."""
        conf = _compute_confidence("technical", _verdicts("sound", "minor"), 1.0)
        assert conf == 0.81

    def test_strategic_minor_and_major(self) -> None:
        """0.70 cap x 0.65 agreement = 0.455."""
        conf = _compute_confidence("strategic", _verdicts("minor", "major"), 1.0)
        assert conf == 0.455

    def test_full_agreement_reaches_cap(self) -> None:
        conf = _compute_confidence("factual", _verdicts("sound", "sound"), 1.0)
        assert conf == 0.95

    def test_panel_rejection_is_low(self) -> None:
        conf = _compute_confidence("factual", _verdicts("wrong", "wrong"), 1.0)
        assert conf == pytest.approx(0.19)

    def test_rigor_caps_confidence(self) -> None:
        """A deferring challenger lowers rigor, which still caps confidence."""
        challenges = [
            ChallengeResult("m1", "issue", verdict="sound"),
            ChallengeResult("m2", "great", sycophantic=True, verdict="sound"),
        ]
        rigor = _compute_rigor(challenges)
        assert rigor == 0.75
        assert _compute_confidence("factual", challenges, rigor) == 0.75

    def test_verdicts_spread_confidence_within_one_domain(self) -> None:
        """Regression: every answer used to read the same 85%."""
        mixes = [("sound", "sound"), ("sound", "minor"), ("minor", "major")]
        confidences = {_compute_confidence(None, _verdicts(*mix), 1.0) for mix in mixes}
        assert len(confidences) == len(mixes)

    def test_rigor_below_cap_without_verdicts(self) -> None:
        """With no verdicts, confidence = min(cap, rigor) as before."""
        challenges = [
            ChallengeResult("m1", "issue"),
            ChallengeResult("m2", "great", sycophantic=True),
        ]
        rigor = _compute_rigor(challenges)
        assert _compute_confidence("factual", challenges, rigor) == 0.75

    @pytest.mark.parametrize(
        ("intent", "expected_cap"),
        [
            ("factual", 0.95),
            ("technical", 0.90),
            ("creative", 0.85),
            ("judgment", 0.80),
            ("strategic", 0.70),
            (None, 0.85),
        ],
    )
    def test_no_verdicts_gives_domain_cap(
        self, intent: str | None, expected_cap: float
    ) -> None:
        """Genuine challenges without verdicts: confidence equals the cap."""
        challenges = [ChallengeResult("m1", "issue"), ChallengeResult("m2", "issue")]
        assert _compute_confidence(intent, challenges, 1.0) == expected_cap
