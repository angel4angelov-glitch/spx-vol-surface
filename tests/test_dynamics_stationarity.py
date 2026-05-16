"""Tests for the Slice pre-I dynamics/stationarity module.

Five unit tests covering:

  T1. Known stationary series (white noise) → ADF rejects unit-root at α=0.05.
  T2. Known non-stationary series (cumulative-sum random walk) → ADF fails
      to reject.
  T3. ``holm_correct`` on a hand-built p-value vector matches the
      manually-computed step-down acceptance pattern.
  T4. ``adf_per_column`` on a mixed (stationary, random-walk, random-walk)
      matrix returns the expected per-column rejection pattern.
  T5. ``AdfResult`` and ``StationarityReport`` are frozen — mutation raises
      ``FrozenInstanceError``.
"""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import numpy as np
import pytest

from volsurface.dynamics.stationarity import (
    AdfResult,
    StationarityReport,
    adf,
    adf_per_column,
    holm_correct,
)


def _stationary_series(n: int = 500, seed: int = 0) -> np.ndarray:
    return np.random.RandomState(seed).randn(n)


def _random_walk(n: int = 500, seed: int = 1) -> np.ndarray:
    return np.cumsum(np.random.RandomState(seed).randn(n))


# ---------------------------------------------------------------------------
# T1
# ---------------------------------------------------------------------------


def test_adf_rejects_unit_root_on_white_noise() -> None:
    """White noise is stationary by construction — ADF must reject H0."""
    result = adf(_stationary_series())
    assert isinstance(result, AdfResult)
    assert result.pvalue < 0.05, f"expected p < 0.05 on white noise; got {result.pvalue}"
    assert result.nobs > 0
    assert "5%" in result.critical_values


# ---------------------------------------------------------------------------
# T2
# ---------------------------------------------------------------------------


def test_adf_fails_to_reject_on_random_walk() -> None:
    """A cumulative-sum random walk has a unit root — ADF must NOT reject."""
    result = adf(_random_walk())
    assert result.pvalue > 0.05, f"expected p > 0.05 on random walk; got {result.pvalue}"


# ---------------------------------------------------------------------------
# T3
# ---------------------------------------------------------------------------


def test_holm_correct_matches_manual_step_down() -> None:
    """
    Holm-Bonferroni step-down at α=0.05 on
        p = [0.001, 0.012, 0.030, 0.10, 0.50]   (m = 5)

    Sort ascending (already sorted). Adjusted thresholds:
        0.001  <= 0.05/5  = 0.0100   → reject
        0.012  <= 0.05/4  = 0.0125   → reject
        0.030  <= 0.05/3  ≈ 0.01667  → ACCEPT (stop; remaining ACCEPT)
        0.10                          → accept
        0.50                          → accept

    Expected rejection pattern (in original order): [T, T, F, F, F].
    """
    pvalues = np.array([0.001, 0.012, 0.030, 0.10, 0.50])
    reject = holm_correct(pvalues, alpha=0.05)
    expected = np.array([True, True, False, False, False])
    assert reject.dtype == bool
    np.testing.assert_array_equal(reject, expected)


# ---------------------------------------------------------------------------
# T4
# ---------------------------------------------------------------------------


def test_adf_per_column_returns_per_feature_decisions() -> None:
    """3-column matrix: col 0 stationary, cols 1+2 random walks."""
    n = 500
    rng = np.random.RandomState(42)
    col_stationary = rng.randn(n)
    col_walk_1 = np.cumsum(rng.randn(n))
    col_walk_2 = np.cumsum(rng.randn(n))
    matrix = np.column_stack([col_stationary, col_walk_1, col_walk_2])

    result_df = adf_per_column(matrix)
    assert result_df.shape == (3, 4)
    assert list(result_df.columns) == ["statistic", "pvalue", "nobs", "usedlag"]
    pvals = result_df["pvalue"].to_numpy()
    assert float(pvals[0]) < 0.05  # stationary
    assert float(pvals[1]) > 0.05  # random walk
    assert float(pvals[2]) > 0.05  # random walk


# ---------------------------------------------------------------------------
# T5
# ---------------------------------------------------------------------------


def test_dataclasses_are_frozen() -> None:
    """Both result types must be immutable (defensive against mutation)."""
    adf_result = AdfResult(
        statistic=-3.5,
        pvalue=0.01,
        nobs=499,
        usedlag=0,
        critical_values={"1%": -3.44, "5%": -2.87, "10%": -2.57},
    )
    with pytest.raises(FrozenInstanceError):
        adf_result.pvalue = 0.99  # type: ignore[misc]

    report = StationarityReport(
        n_nodes=54,
        n_rejected_uncorrected=40,
        n_rejected_holm=37,
        alpha=0.05,
        pvalues=(0.001, 0.002, 0.03),
    )
    with pytest.raises(FrozenInstanceError):
        report.n_nodes = 0  # type: ignore[misc]
