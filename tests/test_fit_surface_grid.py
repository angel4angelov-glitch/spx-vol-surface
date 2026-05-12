"""Tests for Slice F2: SSVI surface evaluated on the ADR-0004 PCA grid.

The Slice F1 calibrator (`volsurface.fit.ssvi.calibrate_ssvi`) produces a
single ``SsviParams`` per day. Slice F2 evaluates that surface on the
[ADR 0004](../docs/adr/0004_pca_grid.md) fixed (k, T) grid of 9 × 6 = 54
points, with eligibility gating and the area weights used downstream by
PCA.

Test cases (mirroring the brief):
  1. Shape & schema — exactly 54 rows, exact column set, one row per
     (k, T) combination.
  2. Area weights — sum to 0.60 ± 1e-12; per-point values per ADR 0004
     §"Area-weighting in the covariance" with the half-step edge
     convention adopted here.
  3. Round-trip — synthetic SSVI with θ = [0.04, 0.06, 0.08, 0.12, 0.18,
     0.30] at exactly T_GRID; ``w`` values on the grid match pointwise
     ``ssvi_w`` to 1e-14.
  4. Calendar arb sanity — ``w(k, T)`` non-decreasing in T at every fixed
     k for SSVI with η·(1+|ρ|) ≤ 2.
  5. Eligibility — thin strikes: only 3 chain strikes near k = -0.40
     at T_nearest ⇒ eligible=False, reason="thin_strikes".
  6. Eligibility — outside θ range: SSVI θ defined only on T ∈ [60d, 365d]
     ⇒ grid points at T=30d and T=730d ineligible with
     reason="outside_reliable_theta_range".
  7. bounds_error=True — reliable θ only up to T=500d; grid asks T=730d ⇒
     ValueError caught upstream, row flagged with the same reason.
"""

from __future__ import annotations

import math
import warnings
from datetime import date

import numpy as np
import pandas as pd
import pytest

from volsurface.fit.ssvi import SsviParams, ssvi_w
from volsurface.fit.surface_grid import (
    K_GRID,
    T_GRID_DAYS,
    _area_weights,
    evaluate_grid,
)

# ---------------------------------------------------------------------------
# Shared fixtures.
# ---------------------------------------------------------------------------

_QUOTE_DATE = date(2025, 6, 30)
_FORWARD = 5_900.0


def _make_params(
    theta_by_T_days: dict[int, float] | None = None,
    *,
    rho: float = -0.55,
    eta: float = 1.10,
    gamma: float = 0.40,
    quality_overrides: dict[int, str] | None = None,
) -> SsviParams:
    """Build SsviParams with θ keyed by date offsets from _QUOTE_DATE."""
    base = theta_by_T_days or {
        30: 0.04,
        60: 0.06,
        90: 0.08,
        180: 0.12,
        365: 0.18,
        730: 0.30,
    }
    theta: dict[date, float] = {}
    quality: dict[date, str] = {}
    for days, val in base.items():
        d = (pd.Timestamp(_QUOTE_DATE) + pd.Timedelta(days=days)).date()
        theta[d] = float(val)
        if quality_overrides and days in quality_overrides:
            quality[d] = quality_overrides[days]
        else:
            quality[d] = "ok"
    return SsviParams(
        rho=rho,
        eta=eta,
        gamma=gamma,
        theta=theta,
        theta_quality=quality,
        quote_date=_QUOTE_DATE,
    )


def _make_chain(
    expirations_with_strike_count: list[tuple[int, int]],
    *,
    forward: float = _FORWARD,
    k_lo: float = -0.40,
    k_hi: float = 0.20,
) -> pd.DataFrame:
    """Synthetic chain with strikes evenly spaced in log-moneyness per expiry."""
    rows: list[dict[str, object]] = []
    for T_days, n_strikes in expirations_with_strike_count:
        T_years = T_days / 365.0
        k_arr = np.linspace(k_lo, k_hi, n_strikes)
        K_arr = forward * np.exp(k_arr)
        exp_ts = pd.Timestamp(_QUOTE_DATE) + pd.Timedelta(days=T_days)
        for K in K_arr:
            rows.append(
                {
                    "quote_date": pd.Timestamp(_QUOTE_DATE),
                    "expiration": exp_ts,
                    "strike": float(K),
                    "forward": float(forward),
                    "T": float(T_years),
                }
            )
    return pd.DataFrame(rows)


def _expected_columns() -> set[str]:
    return {
        "quote_date",
        "k",
        "T_years",
        "T_days",
        "T_lower_fitted",
        "T_upper_fitted",
        "interp_fraction",
        "theta_T_interp",
        "w",
        "sigma",
        "area_weight",
        "eligible",
        "eligibility_reason",
        "n_bracketing_strikes",
    }


# ---------------------------------------------------------------------------
# 1. Shape & schema.
# ---------------------------------------------------------------------------


def test_evaluate_grid_returns_54_rows_with_exact_columns() -> None:
    """Exactly 54 = 9 × 6 rows, the exact ADR-0004 column set."""
    params = _make_params()
    chain = _make_chain([(d, 31) for d in T_GRID_DAYS])
    grid_df = evaluate_grid(params, chain)
    assert grid_df.shape[0] == 54, f"expected 54 rows, got {grid_df.shape[0]}"
    assert set(grid_df.columns) == _expected_columns()
    # One row per (k, T_days) combination — no duplicates, no missing.
    assert grid_df[["k", "T_days"]].drop_duplicates().shape[0] == 54
    assert sorted(grid_df["T_days"].unique().tolist()) == sorted(T_GRID_DAYS)
    assert sorted(grid_df["k"].unique().tolist()) == sorted(K_GRID)


# ---------------------------------------------------------------------------
# 2. Area weights.
# ---------------------------------------------------------------------------


def test_area_weights_sum_to_0_60() -> None:
    """Sum of area weights = k_max − k_min = 0.60 ± 1e-12.

    Adopts the half-step edge convention (ADR 0004 leaves edges
    unspecified):
        Interior i: (K_GRID[i+1] − K_GRID[i−1]) / 2
        Left edge:  (K_GRID[1] − K_GRID[0]) / 2
        Right edge: (K_GRID[−1] − K_GRID[−2]) / 2
    """
    weights = _area_weights()
    assert weights.shape == (9,)
    assert math.isclose(float(weights.sum()), 0.60, abs_tol=1e-12)


def test_area_weights_per_point_match_half_step_convention() -> None:
    """Per-point area weights match the documented half-step convention."""
    weights = _area_weights()
    # k = (−0.40, −0.30, −0.20, −0.10, 0.00, +0.05, +0.10, +0.15, +0.20)
    expected = np.array(
        [
            (-0.30 - (-0.40)) / 2,  # 0.05  — left edge
            (-0.20 - (-0.40)) / 2,  # 0.10
            (-0.10 - (-0.30)) / 2,  # 0.10
            (0.00 - (-0.20)) / 2,  # 0.10
            (0.05 - (-0.10)) / 2,  # 0.075
            (0.10 - 0.00) / 2,  # 0.05
            (0.15 - 0.05) / 2,  # 0.05
            (0.20 - 0.10) / 2,  # 0.05
            (0.20 - 0.15) / 2,  # 0.025 — right edge
        ]
    )
    np.testing.assert_allclose(weights, expected, atol=1e-12)


def test_area_weights_attached_per_row() -> None:
    """Each output row carries the area weight that matches its k."""
    params = _make_params()
    chain = _make_chain([(d, 31) for d in T_GRID_DAYS])
    grid_df = evaluate_grid(params, chain)
    expected_by_k = dict(zip(K_GRID, _area_weights().tolist(), strict=True))
    for k_val, w_val in expected_by_k.items():
        sub = grid_df.loc[grid_df["k"] == k_val, "area_weight"].to_numpy()
        assert np.all(
            np.isclose(sub, w_val, atol=1e-12)
        ), f"area_weight at k={k_val}: {sub} != {w_val}"


# ---------------------------------------------------------------------------
# 3. Round-trip w-values match pointwise ssvi_w.
# ---------------------------------------------------------------------------


def test_w_matches_pointwise_ssvi_w_to_1e_14() -> None:
    """θ defined at exactly T_GRID; the grid w-values match ssvi_w pointwise."""
    theta_by_days = {30: 0.04, 60: 0.06, 90: 0.08, 180: 0.12, 365: 0.18, 730: 0.30}
    params = _make_params(theta_by_days)
    chain = _make_chain([(d, 31) for d in T_GRID_DAYS])
    grid_df = evaluate_grid(params, chain)
    for _idx, row in grid_df.iterrows():
        k = float(row["k"])
        T = float(row["T_years"])
        T_days = int(row["T_days"])
        theta_T_truth = theta_by_days[T_days]
        # First check: theta_T_interp equals the exact node value to 1e-14.
        assert math.isclose(
            float(row["theta_T_interp"]), theta_T_truth, abs_tol=1e-14, rel_tol=1e-14
        ), f"theta_T_interp mismatch at T_days={T_days}: {row['theta_T_interp']} vs {theta_T_truth}"
        # Second check: w matches a direct ssvi_w call to 1e-14.
        w_expected = float(ssvi_w(np.array([k]), T, params, theta_T=theta_T_truth)[0])
        assert math.isclose(
            float(row["w"]), w_expected, abs_tol=1e-14, rel_tol=1e-14
        ), f"w mismatch at (k={k}, T_days={T_days}): {row['w']} vs {w_expected}"
        sigma_expected = math.sqrt(max(w_expected, 0.0) / T)
        assert math.isclose(float(row["sigma"]), sigma_expected, abs_tol=1e-14, rel_tol=1e-14)


# ---------------------------------------------------------------------------
# 4. Calendar-arb sanity.
# ---------------------------------------------------------------------------


def test_w_non_decreasing_in_T_at_each_fixed_k() -> None:
    """w(k, T) non-decreasing in T at every k under SSVI with η·(1+|ρ|) ≤ 2.

    Uses η=1.10, |ρ|=0.55 ⇒ 1.705 ≤ 2.
    """
    params = _make_params()
    arb_metric = params.eta * (1.0 + abs(params.rho))
    assert arb_metric <= 2.0, f"test fixture violates Thm 4.1: {arb_metric}"
    chain = _make_chain([(d, 31) for d in T_GRID_DAYS])
    grid_df = evaluate_grid(params, chain)
    for k_val in K_GRID:
        sub = grid_df.loc[grid_df["k"] == k_val].sort_values("T_years")
        w_vals = sub["w"].to_numpy()
        diffs = np.diff(w_vals)
        assert np.all(diffs >= -1e-12), f"calendar arb violated at k={k_val}: w diffs = {diffs}"


# ---------------------------------------------------------------------------
# 5. Eligibility — thin strikes.
# ---------------------------------------------------------------------------


def test_thin_strikes_near_k_minus_0_40_flagged_ineligible() -> None:
    """Chain has only 3 strikes at T_nearest near k=-0.40 ⇒ eligible=False,
    reason='thin_strikes', n_bracketing_strikes=3."""
    params = _make_params()
    # Build a chain whose 30d slice has only 3 strikes, all near k = −0.40,
    # but the other maturities have ample coverage.
    rows: list[dict[str, object]] = []
    forward = _FORWARD
    for T_days in T_GRID_DAYS:
        T_years = T_days / 365.0
        exp_ts = pd.Timestamp(_QUOTE_DATE) + pd.Timedelta(days=T_days)
        k_arr = np.array([-0.42, -0.40, -0.38]) if T_days == 30 else np.linspace(-0.40, 0.20, 31)
        K_arr = forward * np.exp(k_arr)
        for K in K_arr:
            rows.append(
                {
                    "quote_date": pd.Timestamp(_QUOTE_DATE),
                    "expiration": exp_ts,
                    "strike": float(K),
                    "forward": float(forward),
                    "T": float(T_years),
                }
            )
    chain = pd.DataFrame(rows)
    grid_df = evaluate_grid(params, chain)
    target = grid_df.loc[(grid_df["k"] == -0.40) & (grid_df["T_days"] == 30)]
    assert len(target) == 1
    row = target.iloc[0]
    assert not bool(row["eligible"])
    assert row["eligibility_reason"] == "thin_strikes"
    assert int(row["n_bracketing_strikes"]) == 3


# ---------------------------------------------------------------------------
# 6. Eligibility — outside reliable θ range.
# ---------------------------------------------------------------------------


def test_grid_points_outside_reliable_theta_range_flagged_ineligible() -> None:
    """SSVI θ defined only on T ∈ [60d, 365d]; grid asks T=30d and T=730d
    → both ends ineligible with reason='outside_reliable_theta_range'."""
    params = _make_params({60: 0.06, 90: 0.08, 180: 0.12, 365: 0.18})
    chain = _make_chain([(d, 31) for d in T_GRID_DAYS])
    grid_df = evaluate_grid(params, chain)
    for T_days in (30, 730):
        sub = grid_df.loc[grid_df["T_days"] == T_days]
        assert len(sub) == len(K_GRID)
        for _idx, row in sub.iterrows():
            assert not bool(
                row["eligible"]
            ), f"row at (k={row['k']}, T_days={T_days}) should be ineligible"
            assert row["eligibility_reason"] == "outside_reliable_theta_range"
            assert math.isnan(float(row["theta_T_interp"]))


# ---------------------------------------------------------------------------
# 7. bounds_error=True — out-of-range raises ValueError, caught upstream.
# ---------------------------------------------------------------------------


def test_bounds_error_caught_and_marked_as_eligibility_reason() -> None:
    """SSVI with reliable θ only up to T=500d; grid asks T=730d ⇒ the
    underlying interp1d raises ValueError, ``evaluate_grid`` catches it
    and sets ``eligibility_reason='outside_reliable_theta_range'`` on
    that row — the function as a whole must not raise."""
    params = _make_params({30: 0.04, 60: 0.06, 90: 0.08, 180: 0.12, 365: 0.18, 500: 0.22})
    # 51 strikes over k ∈ [−0.40, 0.20] ⇒ ≥6 strikes in any 0.05-wide window,
    # so the 365d row remains eligible to assert against below.
    chain = _make_chain([(d, 51) for d in (30, 60, 90, 180, 365, 500, 730)])
    # The call itself must not raise.
    grid_df = evaluate_grid(params, chain)
    sub = grid_df.loc[grid_df["T_days"] == 730]
    assert len(sub) == len(K_GRID)
    for _idx, row in sub.iterrows():
        assert not bool(row["eligible"])
        assert row["eligibility_reason"] == "outside_reliable_theta_range"
        assert math.isnan(float(row["theta_T_interp"]))
        assert math.isnan(float(row["w"]))
        assert math.isnan(float(row["sigma"]))
    # The in-range 365d row should still be marked eligible (chain has 31 strikes).
    in_range = grid_df.loc[(grid_df["T_days"] == 365) & (grid_df["k"] == 0.0)].iloc[0]
    assert bool(in_range["eligible"])
    assert in_range["eligibility_reason"] == "ok"


# ---------------------------------------------------------------------------
# Numerical-warning fixture.
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _quiet_numeric_warnings() -> None:
    warnings.filterwarnings("ignore", category=RuntimeWarning)
