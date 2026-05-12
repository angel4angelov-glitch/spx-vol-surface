"""Tests for Slice E2: per-day multi-expiry SVI diagnostic.

The Slice E1 calibrator (`volsurface.fit.svi_raw.calibrate_svi_qe`) is the
unit under test for fit quality; this module wraps it across every eligible
expiry in a chain-IV parquet and adds the per-slice diagnostic columns the
R08 acceptance bars score against.

Test cases:
  1. Synthetic 3-expiry chain — recover per-slice SviParams to 1e-3.
  2. Tenor filter — slices outside [t_min, t_max] are excluded.
  3. Strike-count filter — thin slices are skipped with a warning.
  4. Body window — |k| ≤ 0.10 in body, |k| > 0.10 in wing (strict boundary).
  5. in_spread_hit_rate — bid/ask = svi_price ± ε ⇒ rate == 1.0; the
     boundary case ε == 0 still returns 1.0 (inclusive comparison).
  6. Pooled aggregation — vega-weighted across two slices with different
     vega magnitudes; pooled metric equals sum(v·x)/sum(v), not a mean of
     per-slice means.
"""

from __future__ import annotations

import math
import warnings
from datetime import date

import numpy as np
import pandas as pd
import pytest

from volsurface.fit.svi_day import (
    BODY_K_THRESHOLD,
    fit_day,
    fit_day_with_quotes,
    in_spread_mask,
    pooled_metrics,
)
from volsurface.fit.svi_raw import SviParams, svi_w
from volsurface.pricing.black_scholes import bs_call_price, bs_put_price

# ---------------------------------------------------------------------------
# Synthetic chain builder shared by the multi-expiry recovery / filter tests.
# ---------------------------------------------------------------------------


_QUOTE_DATE = date(2025, 6, 30)
_FORWARD = 5_900.0
_DISCOUNT = 0.998
_HALF_SPREAD_IV = 1e-4  # 1 bp half-spread, well inside the (ask-bid)/mid < 0.5 gate


def _bs_price(F: float, K: float, T: float, sigma: float, D: float) -> tuple[float, str]:
    """OTM-side BS price + option_type letter for strike K relative to forward F."""
    if K >= F:
        return bs_call_price(F, K, T, sigma, D), "C"
    return bs_put_price(F, K, T, sigma, D), "P"


def _synth_slice_rows(
    *,
    expiry: date,
    T: float,
    truth: SviParams,
    k_grid: np.ndarray,
    half_spread_iv: float = _HALF_SPREAD_IV,
    forward: float = _FORWARD,
    discount: float = _DISCOUNT,
) -> list[dict[str, object]]:
    """Synthesise one expiry's worth of OTM rows under known SVI params."""
    rows: list[dict[str, object]] = []
    K = forward * np.exp(k_grid)
    w_true = svi_w(k_grid, truth)
    sigma_true = np.sqrt(np.maximum(w_true, 0.0) / T)

    for _i, (_ki, Ki, si) in enumerate(zip(k_grid, K, sigma_true, strict=True)):
        price, flag = _bs_price(forward, float(Ki), T, float(si), discount)
        bid_price = price * (1.0 - half_spread_iv * float(si) * math.sqrt(T))
        ask_price = price * (1.0 + half_spread_iv * float(si) * math.sqrt(T))
        bid_price = max(bid_price, 0.01)
        ask_price = max(ask_price, bid_price + 0.01)
        rows.append(
            {
                "quote_date": pd.Timestamp(_QUOTE_DATE),
                "expiration": pd.Timestamp(expiry),
                "strike": float(Ki),
                "option_type": flag,
                "bid": float(bid_price),
                "ask": float(ask_price),
                "mid": 0.5 * (float(bid_price) + float(ask_price)),
                "T": float(T),
                "forward": float(forward),
                "discount": float(discount),
                "iv": float(si),
                "volume": 100,
                "open_interest": 100,
            }
        )
    return rows


def _multi_expiry_synth_chain(
    expiries: list[tuple[date, float, SviParams]],
    *,
    n_strikes: int = 41,
    k_lo: float = -0.30,
    k_hi: float = 0.25,
) -> pd.DataFrame:
    k_grid = np.linspace(k_lo, k_hi, n_strikes)
    rows: list[dict[str, object]] = []
    for expiry, T, truth in expiries:
        rows.extend(_synth_slice_rows(expiry=expiry, T=T, truth=truth, k_grid=k_grid))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 1. Round-trip across three expiries.
# ---------------------------------------------------------------------------


def test_fit_day_recovers_three_synthetic_slices() -> None:
    """Three known SviParams, one per expiry; calibrator recovers each to 1e-3."""
    truths = [
        (date(2025, 7, 31), 0.085, SviParams(a=0.012, b=0.13, rho=-0.55, m=-0.02, sigma=0.11)),
        (date(2025, 9, 30), 0.255, SviParams(a=0.018, b=0.16, rho=-0.45, m=-0.01, sigma=0.13)),
        (date(2026, 1, 30), 0.585, SviParams(a=0.030, b=0.20, rho=-0.35, m=+0.01, sigma=0.18)),
    ]
    chain = _multi_expiry_synth_chain(truths)

    fits = fit_day(chain)

    assert len(fits) == 3
    assert set(fits["expiry"]) == {t[0] for t in truths}
    # Order by tenor so we can zip against truths.
    fits_sorted = fits.sort_values("T").reset_index(drop=True)
    for i, (expected_expiry, expected_T, truth) in enumerate(truths):
        row = fits_sorted.iloc[i]
        assert row["expiry"] == expected_expiry
        assert math.isclose(row["T"], expected_T, abs_tol=1e-9)
        assert math.isclose(row["a"], truth.a, abs_tol=1e-3)
        assert math.isclose(row["b"], truth.b, abs_tol=1e-3)
        assert math.isclose(row["rho"], truth.rho, abs_tol=1e-3)
        assert math.isclose(row["m"], truth.m, abs_tol=1e-3)
        assert math.isclose(row["sigma"], truth.sigma, abs_tol=1e-3)


def test_fit_day_diagnostic_columns_present() -> None:
    """Every per-slice row carries the columns the brief requires."""
    truths = [
        (date(2025, 7, 31), 0.085, SviParams(a=0.012, b=0.13, rho=-0.55, m=-0.02, sigma=0.11)),
    ]
    chain = _multi_expiry_synth_chain(truths)
    fits = fit_day(chain)

    required = {
        "a",
        "b",
        "rho",
        "m",
        "sigma",
        "T",
        "expiry",
        "quote_date",
        "n_strikes",
        "body_rmse_vol",
        "wing_rmse_vol",
        "overall_rmse_vol",
        "in_spread_hit_rate",
        "lee_4_ok",
        "lee_2_ok",
        "sigma_pegged",
        "a_floor_slack",
        "clip_active_frac",
        "delta_used",
        "weighting_source_counts",
    }
    missing = required - set(fits.columns)
    assert not missing, f"missing diagnostic columns: {sorted(missing)}"


# ---------------------------------------------------------------------------
# 2. Tenor filter.
# ---------------------------------------------------------------------------


def test_fit_day_excludes_too_short_and_too_long_expiries() -> None:
    """Slices with T outside [t_min, t_max] are not fit."""
    # T = 5/365 (too short), T = 0.5 (in range), T = 3.0 (too long)
    truth = SviParams(a=0.01, b=0.12, rho=-0.4, m=0.0, sigma=0.12)
    truths = [
        (date(2025, 7, 5), 5 / 365.0, truth),
        (date(2025, 12, 31), 0.5, truth),
        (date(2028, 6, 30), 3.0, truth),
    ]
    chain = _multi_expiry_synth_chain(truths)

    fits = fit_day(chain, t_min_years=7 / 365.0, t_max_years=2.5)

    Ts = sorted(fits["T"].tolist())
    assert len(fits) == 1
    assert math.isclose(Ts[0], 0.5, abs_tol=1e-9)


# ---------------------------------------------------------------------------
# 3. n_strikes_min filter.
# ---------------------------------------------------------------------------


def test_fit_day_skips_thin_slice_with_warning(caplog: pytest.LogCaptureFixture) -> None:
    """A slice with fewer than n_strikes_min surviving quotes is logged + skipped."""
    truths = [
        (date(2025, 7, 31), 0.085, SviParams(a=0.012, b=0.13, rho=-0.55, m=-0.02, sigma=0.11)),
        (date(2025, 9, 30), 0.255, SviParams(a=0.018, b=0.16, rho=-0.45, m=-0.01, sigma=0.13)),
    ]
    # 8 strikes in the second slice — well below n_strikes_min default.
    chain_full = _multi_expiry_synth_chain(truths[:1])  # 41 strikes
    chain_thin = _multi_expiry_synth_chain(truths[1:], n_strikes=8)
    chain = pd.concat([chain_full, chain_thin], ignore_index=True)

    with caplog.at_level("WARNING"):
        fits = fit_day(chain, n_strikes_min=20)

    assert len(fits) == 1
    assert pd.Timestamp(fits.iloc[0]["expiry"]) == pd.Timestamp(date(2025, 7, 31))
    assert any(
        "strikes" in rec.message.lower() for rec in caplog.records
    ), "expected a warning mentioning strike count on the thin slice"


# ---------------------------------------------------------------------------
# 4. Body window boundary.
# ---------------------------------------------------------------------------


def test_body_window_boundary_is_inclusive_at_0_10() -> None:
    """k = 0.10 is included in the body; k = 0.1001 falls in the wing."""
    assert pytest.approx(0.10, abs=1e-12) == BODY_K_THRESHOLD
    # Sanity on the comparator used by the module.
    in_body = abs(0.10) <= BODY_K_THRESHOLD
    in_wing = abs(0.1001) > BODY_K_THRESHOLD
    assert in_body
    assert in_wing


def test_pooled_metrics_split_uses_inclusive_body_boundary() -> None:
    """Construct two synthetic quote rows at |k| = 0.10 and |k| = 0.1001 with
    distinct residuals. The body-RMSE should reflect only the |k|=0.10 quote.
    """
    quotes = pd.DataFrame(
        {
            "k": [0.10, 0.1001],
            "vega_w": [1.0, 1.0],
            "residual_sigma": [0.001, 999.0],
            "in_spread": [True, True],
        }
    )
    out = pooled_metrics(quotes)
    assert math.isclose(out["pooled_body_rmse"], 0.001, rel_tol=1e-12)
    # Wing RMSE should be dominated by the second quote.
    assert math.isclose(out["pooled_wing_rmse"], 999.0, rel_tol=1e-12)


# ---------------------------------------------------------------------------
# 5. in_spread_hit_rate sanity.
# ---------------------------------------------------------------------------


def test_in_spread_mask_inclusive_at_zero_spread_boundary() -> None:
    """ε = 0 boundary case: bid == ask == svi_price ⇒ mask is True at every row.

    Exercising the comparator directly (rather than round-tripping through
    the calibrator) isolates the inclusivity property — the brief calls
    out `bid ≤ p ≤ ask` not `bid < p < ask`.
    """
    svi_price = np.array([100.0, 50.0, 12.5])
    bid = np.array([100.0, 50.0, 12.5])
    ask = np.array([100.0, 50.0, 12.5])
    mask = in_spread_mask(svi_price, bid, ask)
    assert mask.all()

    # Slightly off the boundary on either side → False.
    eps = np.finfo(np.float64).eps * 1024.0
    mask_below = in_spread_mask(svi_price - eps, bid, ask)
    mask_above = in_spread_mask(svi_price + eps, bid, ask)
    assert not mask_below.any()
    assert not mask_above.any()


def test_in_spread_hit_rate_is_one_when_bid_ask_widen_around_svi() -> None:
    """Same as above but bid = svi_price·(1−ε), ask = svi_price·(1+ε)."""
    truth = SviParams(a=0.012, b=0.13, rho=-0.55, m=-0.02, sigma=0.11)
    T = 0.085
    expiry = date(2025, 7, 31)
    k_grid = np.linspace(-0.20, 0.18, 31)
    rows = _synth_slice_rows(expiry=expiry, T=T, truth=truth, k_grid=k_grid, half_spread_iv=1e-3)
    chain = pd.DataFrame(rows)
    fits = fit_day(chain)
    rate = float(fits.iloc[0]["in_spread_hit_rate"])
    assert math.isclose(rate, 1.0, abs_tol=1e-9), f"got {rate}"


# ---------------------------------------------------------------------------
# 6. Pooled aggregation arithmetic.
# ---------------------------------------------------------------------------


def test_pooled_metric_is_vega_weighted_not_mean_of_means() -> None:
    """Slice A has tiny vega; slice B has large vega. Pooled in-spread rate
    must match the vega-weighted average (∼ slice B's rate), not the average
    of the two per-slice rates."""
    quotes = pd.DataFrame(
        {
            "k": [0.0, 0.0, 0.0, 0.0],
            "vega_w": [1.0, 1.0, 100.0, 100.0],
            "residual_sigma": [1.0, 1.0, 0.0, 0.0],
            "in_spread": [False, False, True, True],
        }
    )
    out = pooled_metrics(quotes)
    expected_in_spread = (1.0 * 0 + 1.0 * 0 + 100 * 1 + 100 * 1) / (1 + 1 + 100 + 100)
    assert math.isclose(out["pooled_in_spread"], expected_in_spread, rel_tol=1e-12)
    # Naive per-slice mean would be 0.5 — confirm we are NOT computing that.
    assert not math.isclose(out["pooled_in_spread"], 0.5, abs_tol=1e-3)


def test_pooled_body_wing_rmse_pooled_not_mean_of_per_slice_means() -> None:
    """RMSE pooled: sqrt(sum(v·r²)/sum(v)). Not the average of per-slice RMSEs."""
    quotes = pd.DataFrame(
        {
            "k": [0.0, 0.05, 0.20, 0.20],
            "vega_w": [1.0, 1.0, 100.0, 100.0],
            "residual_sigma": [0.001, 0.001, 0.010, 0.010],
            "in_spread": [True, True, True, True],
        }
    )
    out = pooled_metrics(quotes)
    body_mask = np.array([True, True, False, False])
    wing_mask = ~body_mask
    v = quotes["vega_w"].to_numpy()
    r = quotes["residual_sigma"].to_numpy()
    expected_body = math.sqrt(np.sum(v[body_mask] * r[body_mask] ** 2) / np.sum(v[body_mask]))
    expected_wing = math.sqrt(np.sum(v[wing_mask] * r[wing_mask] ** 2) / np.sum(v[wing_mask]))
    expected_overall = math.sqrt(np.sum(v * r * r) / np.sum(v))
    assert math.isclose(out["pooled_body_rmse"], expected_body, rel_tol=1e-12)
    assert math.isclose(out["pooled_wing_rmse"], expected_wing, rel_tol=1e-12)
    assert math.isclose(out["pooled_overall_rmse"], expected_overall, rel_tol=1e-12)


def test_fit_day_with_quotes_returns_per_quote_frame() -> None:
    """fit_day_with_quotes hands back the per-quote frame the pooled
    aggregator needs (vega_w, residual_sigma, in_spread, k, expiry, T)."""
    truths = [
        (date(2025, 7, 31), 0.085, SviParams(a=0.012, b=0.13, rho=-0.55, m=-0.02, sigma=0.11)),
        (date(2025, 9, 30), 0.255, SviParams(a=0.018, b=0.16, rho=-0.45, m=-0.01, sigma=0.13)),
    ]
    chain = _multi_expiry_synth_chain(truths)
    fits, quotes = fit_day_with_quotes(chain)
    assert len(fits) == 2
    for col in ("k", "vega_w", "residual_sigma", "in_spread", "expiry", "T"):
        assert col in quotes.columns, f"missing per-quote column {col}"
    # Per-quote frame is the union across slices.
    assert len(quotes) > 0
    assert set(quotes["expiry"].unique()) == {t[0] for t in truths}


# ---------------------------------------------------------------------------
# 7. weighting_source_counts is a JSON string carrying the source counts.
# ---------------------------------------------------------------------------


def test_weighting_source_counts_is_json_string() -> None:
    truths = [
        (date(2025, 7, 31), 0.085, SviParams(a=0.012, b=0.13, rho=-0.55, m=-0.02, sigma=0.11)),
    ]
    chain = _multi_expiry_synth_chain(truths)
    fits = fit_day(chain)

    raw = fits.iloc[0]["weighting_source_counts"]
    assert isinstance(raw, str)
    import json

    counts = json.loads(raw)
    assert set(counts.keys()) == {"vega_spread", "vega", "uniform"}
    assert sum(counts.values()) == int(fits.iloc[0]["n_strikes"])


# ---------------------------------------------------------------------------
# 8. Suppress numpy/pandas FP warnings emitted by inverter on synthetic bid=0.
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _quiet_brentq() -> None:
    """Some synthetic strikes drift to bid ≈ 0 → BS-inversion returns NaN;
    we don't want the unit suite to trip on a benign warning."""
    warnings.filterwarnings("ignore", category=RuntimeWarning)
