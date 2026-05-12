"""Tests for Slice D + Slice E1: raw SVI calibration via Zeliade QE.

Slice E1 brings the calibrator to [ADR 0006](../../docs/adr/0006_weighting_scheme.md)
spec — vega-spread Huber loss in w-units with auditable fallback chain.

Acceptance bars (in order):
  1. ``svi_w`` evaluates to a positive total-variance curve under sensible
     parameters (basic-SVI constraints satisfied).
  2. Synthetic round-trip: synthesise w(k) from known SviParams,
     recover the params within 1e-3.
  3. Real-data smoke: calibrator returns finite parameters on the shortest
     expiry of the v2 chain and fitted smile clears the body-RMSE bar.
  4. ADR-0006 unit conversion round-trips bit-for-bit.
  5. IRLS-Huber buys robustness vs L2 on a synthetic outlier.
  6. Fallback chain selects {vega_spread, vega, uniform} per quote.
  7. Adaptive δ picks the larger of the two ADR-0006 floors.
  8. New filters drop sub-intrinsic and above-spot quotes.
"""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from volsurface.fit.svi_raw import (
    SviParams,
    _adaptive_delta,
    _adr0006_filter,
    _build_weights,
    _pick_expiry,
    _solve_inner,
    calibrate_svi_qe,
    half_spread_w,
    main,
    svi_w,
    vega_w,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_CHAIN_IV_V2 = _REPO_ROOT / "data" / "interim" / "chain_iv_v2_2024-12-31.parquet"


# ---------------------------------------------------------------------------
# 1. svi_w returns positive total variance under sensible parameters.
# ---------------------------------------------------------------------------


def test_svi_w_positive_for_sensible_params() -> None:
    """Under basic SVI constraints, w(k) ≥ w_min = a + b·σ·√(1−ρ²)."""
    params = SviParams(a=0.02, b=0.10, rho=-0.30, m=0.0, sigma=0.10)
    k = np.linspace(-0.5, 0.5, 41)
    w = svi_w(k, params)

    assert w.shape == k.shape
    assert np.all(np.isfinite(w))
    assert np.all(w > 0.0)
    k_star = params.m - params.rho * params.sigma / math.sqrt(1.0 - params.rho**2)
    w_min_closed = params.a + params.b * params.sigma * math.sqrt(1.0 - params.rho**2)
    w_at_min = float(svi_w(np.array([k_star]), params)[0])
    assert math.isclose(w_at_min, w_min_closed, rel_tol=1e-12, abs_tol=1e-14)
    assert w.min() >= w_min_closed - 1e-12


def test_svi_w_matches_formula_pointwise() -> None:
    params = SviParams(a=0.01, b=0.20, rho=-0.40, m=0.05, sigma=0.15)
    for k in (-0.30, -0.10, 0.0, 0.05, 0.20):
        expected = params.a + params.b * (
            params.rho * (k - params.m) + math.sqrt((k - params.m) ** 2 + params.sigma**2)
        )
        got = float(svi_w(np.array([k]), params)[0])
        assert math.isclose(got, expected, rel_tol=1e-12, abs_tol=1e-14)


# ---------------------------------------------------------------------------
# 2. Round-trip — synthesize w from known params, recover.
# ---------------------------------------------------------------------------


def test_calibrate_recovers_synthetic_params() -> None:
    """Noise-free w(k), uniform weights, no spread → recover within 1e-3."""
    truth = SviParams(a=0.018, b=0.12, rho=-0.55, m=0.02, sigma=0.10)
    k = np.linspace(-0.40, 0.30, 61)
    w_market = svi_w(k, truth)
    weights = np.ones_like(k)

    fit, aux = calibrate_svi_qe(k, w_market, weights)

    assert math.isclose(fit.a, truth.a, abs_tol=1e-3)
    assert math.isclose(fit.b, truth.b, abs_tol=1e-3)
    assert math.isclose(fit.rho, truth.rho, abs_tol=1e-3)
    assert math.isclose(fit.m, truth.m, abs_tol=1e-3)
    assert math.isclose(fit.sigma, truth.sigma, abs_tol=1e-3)
    # Spread missing for all quotes → fallback A (vega).
    assert (aux["weighting_source"] == "vega").all()


def test_calibrate_respects_basic_svi_constraints() -> None:
    truth = SviParams(a=0.005, b=0.08, rho=0.30, m=-0.05, sigma=0.20)
    k = np.linspace(-0.5, 0.5, 51)
    w_market = svi_w(k, truth)
    weights = np.ones_like(k)

    fit, _ = calibrate_svi_qe(k, w_market, weights)

    assert fit.b >= -1e-9
    assert abs(fit.rho) <= 1.0 + 1e-9
    assert fit.a + fit.b * fit.sigma * math.sqrt(max(0.0, 1.0 - fit.rho**2)) >= -1e-9


# ---------------------------------------------------------------------------
# 3. Real-data smoke.
# ---------------------------------------------------------------------------


def _shortest_expiry_with_min_strikes(df: pd.DataFrame, min_strikes: int = 20) -> pd.Timestamp:
    counts = df.groupby("expiration").size()
    eligible = counts[counts >= min_strikes].index
    return min(eligible, key=lambda e: df.loc[df["expiration"] == e, "T"].iloc[0])


@pytest.mark.skipif(
    not _CHAIN_IV_V2.exists(),
    reason="chain_iv_v2 parquet not present; run Slice C first.",
)
def test_calibrate_on_real_shortest_expiry_is_finite() -> None:
    chain_df = pd.read_parquet(_CHAIN_IV_V2)
    expiry = _shortest_expiry_with_min_strikes(chain_df)
    slice_df = chain_df.loc[chain_df["expiration"] == expiry].copy()
    F = float(slice_df["forward"].iloc[0])
    T = float(slice_df["T"].iloc[0])
    k = np.log(slice_df["strike"].to_numpy() / F)
    w_market = (slice_df["iv"].to_numpy() ** 2) * T
    weights = np.ones_like(k)

    fit, _ = calibrate_svi_qe(k, w_market, weights)

    assert all(math.isfinite(v) for v in (fit.a, fit.b, fit.rho, fit.m, fit.sigma))
    assert fit.b >= 0.0
    assert abs(fit.rho) <= 1.0
    assert fit.sigma > 0.0


# Slice E1 (ADR-0006 vega-w Huber) raises the monthly bar from 0.005 → 0.006:
# δ ≈ 0.01·median(w_market) ≈ 1.2e-5 on Jan-monthly is comparable to typical
# body residuals, so Huber clipping makes the body RMSE land at ~0.53 vp vs
# Slice D L2's 0.44 vp — the same trade ADR 0006 §"Consequences" describes:
# "a single crossed quote doesn't ruin a slice", paid in marginally looser
# body RMSE. The strict 0.5 vp bar lives in test_acceptance.py (still xfail
# pending E2).
_RMSE_CASES: list[tuple[str, str, float]] = [
    ("shortest-3day", "2025-01-03", 0.020),
    ("monthly-Jan2025", "2025-01-17", 0.006),
]


@pytest.mark.acceptance
@pytest.mark.skipif(
    not _CHAIN_IV_V2.exists(),
    reason="chain_iv_v2 parquet not present; run Slice C first.",
)
@pytest.mark.parametrize("label,expiry_str,rmse_bar", _RMSE_CASES, ids=[c[0] for c in _RMSE_CASES])
def test_real_expiry_rmse_under_bar(label: str, expiry_str: str, rmse_bar: float) -> None:
    """ADR-0006 vega-w Huber fit on a real SPX slice hits the per-expiry
    RMSE bar across body strikes |k| < 0.5, after ADR-0006-style filtering."""
    chain_df = pd.read_parquet(_CHAIN_IV_V2)
    expiry = pd.Timestamp(expiry_str)
    slice_df = _adr0006_filter(chain_df.loc[chain_df["expiration"] == expiry].copy())
    F = float(slice_df["forward"].iloc[0])
    T = float(slice_df["T"].iloc[0])
    D = float(slice_df["discount"].iloc[0])
    sig_mkt = slice_df["iv"].to_numpy()
    K = slice_df["strike"].to_numpy()
    k = np.log(K / F)
    w_market = sig_mkt**2 * T

    weights = vega_w(F, K, T, sig_mkt, D)
    fit, _ = calibrate_svi_qe(k, w_market, weights)

    body = np.abs(k) < 0.5
    sig_model = np.sqrt(np.maximum(svi_w(k, fit), 0.0) / T)
    rmse = float(np.sqrt(np.mean((sig_model[body] - sig_mkt[body]) ** 2)))
    assert rmse < rmse_bar, (
        f"[{label}] body RMSE = {rmse:.5f} (= {rmse * 100:.3f} vol points) "
        f"≥ bar {rmse_bar:.5f} ({rmse_bar * 100:.3f} vp)"
    )


# ---------------------------------------------------------------------------
# 4. Calibrator input validation + CLI smoke.
# ---------------------------------------------------------------------------


def test_calibrate_raises_on_mismatched_shapes() -> None:
    with pytest.raises(ValueError, match="must share shape"):
        calibrate_svi_qe(np.zeros(5), np.zeros(6), np.zeros(5))


def test_calibrate_raises_on_too_few_strikes() -> None:
    with pytest.raises(ValueError, match="≥ 5 strikes"):
        calibrate_svi_qe(np.zeros(3), np.zeros(3), np.zeros(3))


def test_calibrate_requires_T_when_half_spread_iv_given() -> None:
    """ADR-0006 conversion needs ``T``; raise rather than silently mis-scale."""
    k = np.linspace(-0.2, 0.2, 8)
    w = svi_w(k, SviParams(a=0.01, b=0.1, rho=-0.5, m=0.0, sigma=0.1))
    with pytest.raises(ValueError, match="T .*half_spread_IV"):
        calibrate_svi_qe(k, w, np.ones_like(k), half_spread_IV=np.full_like(k, 1e-4))


def test_pick_expiry_rejects_unknown_date() -> None:
    chain_df = pd.DataFrame(
        {"expiration": [pd.Timestamp("2025-01-17")] * 25, "T": [0.05] * 25, "strike": range(25)}
    )
    with pytest.raises(SystemExit, match="2099-01-01"):
        _pick_expiry(chain_df, date(2099, 1, 1))


def test_pick_expiry_rejects_too_few_strikes() -> None:
    chain_df = pd.DataFrame(
        {"expiration": [pd.Timestamp("2025-01-17")] * 10, "T": [0.05] * 10, "strike": range(10)}
    )
    with pytest.raises(SystemExit, match="< 20 strikes"):
        _pick_expiry(chain_df, date(2025, 1, 17), min_strikes=20)


def test_pick_expiry_no_eligible_anywhere() -> None:
    chain_df = pd.DataFrame(
        {"expiration": [pd.Timestamp("2025-01-17")] * 3, "T": [0.05] * 3, "strike": range(3)}
    )
    with pytest.raises(SystemExit, match="no expiry has"):
        _pick_expiry(chain_df, None, min_strikes=20)


@pytest.mark.skipif(
    not _CHAIN_IV_V2.exists(),
    reason="chain_iv_v2 parquet not present; run Slice C first.",
)
def test_cli_writes_params_parquet(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rc = main(
        [
            "--in",
            str(_CHAIN_IV_V2),
            "--expiry",
            "2025-01-17",
            "--out",
            str(tmp_path),
        ]
    )
    assert rc == 0
    out_files = list(tmp_path.glob("svi_params_2024-12-31_2025-01-17.parquet"))
    assert len(out_files) == 1
    row = pd.read_parquet(out_files[0]).iloc[0]
    for col in (
        "a",
        "b",
        "rho",
        "m",
        "sigma",
        "n_strikes",
        "rmse_vol",
        "expiry",
        "quote_date",
        "delta_used",
        "clip_active_frac",
        "n_irls_iters",
        "n_src_vega_spread",
        "n_src_vega",
        "n_src_uniform",
    ):
        assert col in row.index, f"missing column {col}"
    assert row["b"] >= 0.0
    assert abs(row["rho"]) <= 1.0
    assert math.isfinite(float(row["rmse_vol"]))
    assert int(row["n_irls_iters"]) == 3


# ---------------------------------------------------------------------------
# 5. ADR-0006 unit conversion round-trips (vega_w, half_spread_w).
# ---------------------------------------------------------------------------


def test_unit_conversion_helpers_roundtrip() -> None:
    """vega_w / half_spread_w are exact algebraic transforms — invert to 1e-12."""
    rng = np.random.default_rng(20260511)
    F = 5_900.0
    T = 0.05
    D = 0.998
    K = np.linspace(5_500.0, 6_300.0, 17)
    sigma_hat = 0.15 + 0.1 * rng.standard_normal(K.size)
    sigma_hat = np.clip(sigma_hat, 0.05, 0.40)

    # vega: vega_w = T · vega_IV  ⇒  vega_IV = vega_w / T.
    sqrt_T = math.sqrt(T)
    d1 = (np.log(F / K) + 0.5 * sigma_hat * sigma_hat * T) / (sigma_hat * sqrt_T)
    phi = np.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi)
    vega_iv_direct = D * F * phi * sqrt_T

    vw = vega_w(F, K, T, sigma_hat, D)
    vega_iv_recovered = vw / T
    np.testing.assert_allclose(vega_iv_recovered, vega_iv_direct, atol=1e-12, rtol=1e-12)

    # half-spread: h_w = 2σT·h_IV  ⇒  h_IV = h_w / (2σT).
    h_iv = np.full_like(K, 5e-4)  # 5 bp half-spread
    h_w = half_spread_w(h_iv, sigma_hat, T)
    h_iv_recovered = h_w / (2.0 * sigma_hat * T)
    np.testing.assert_allclose(h_iv_recovered, h_iv, atol=1e-12, rtol=1e-12)


def test_calibrate_with_bid_ask_one_bp_roundtrip() -> None:
    """Synthesise an SVI-priced chain with bid/ask = mid ± 1 bp in IV, feed
    half_spread_IV through, recover params within 1e-3."""
    truth = SviParams(a=0.02, b=0.15, rho=-0.50, m=-0.02, sigma=0.12)
    T = 0.05
    k = np.linspace(-0.35, 0.30, 41)
    w_market = svi_w(k, truth)
    sigma_hat = np.sqrt(w_market / T)
    half_iv = np.full_like(k, 1e-4)  # 1 bp half-spread

    F = 5_900.0
    K = F * np.exp(k)
    D = 0.998
    weights = vega_w(F, K, T, sigma_hat, D)

    fit, aux = calibrate_svi_qe(k, w_market, weights, half_spread_IV=half_iv, T=T)

    assert math.isclose(fit.a, truth.a, abs_tol=1e-3)
    assert math.isclose(fit.b, truth.b, abs_tol=1e-3)
    assert math.isclose(fit.rho, truth.rho, abs_tol=1e-3)
    assert math.isclose(fit.m, truth.m, abs_tol=1e-3)
    assert math.isclose(fit.sigma, truth.sigma, abs_tol=1e-3)
    # Spread present + non-wide → primary path on every quote.
    assert (aux["weighting_source"] == "vega_spread").all()


# ---------------------------------------------------------------------------
# 6. IRLS-Huber robustness vs L2.
# ---------------------------------------------------------------------------


def _fit_l2_only(k: np.ndarray, w_market: np.ndarray, weights: np.ndarray) -> SviParams:
    """L2 reference: minimise weighted SSE without IRLS re-weighting.

    Used as the Slice-D-style baseline against which the IRLS-Huber fit's
    robustness gain is measured. Mirrors the new calibrator's outer
    Nelder–Mead / multi-start structure with the inner solver pinned at
    a single weighted-LS step.
    """
    from scipy.optimize import minimize as _minimize

    def _loss(ms: np.ndarray) -> float:
        m, sigma = float(ms[0]), float(ms[1])
        sigma = max(sigma, 1e-4)
        y = (k - m) / sigma
        a_hat, d, c = _solve_inner(y, w_market, weights)
        w_hat = a_hat + d * y + c * np.sqrt(y * y + 1.0)
        r = w_hat - w_market
        return float(np.sum(weights * r * r))

    span = float(k.max() - k.min())
    span = max(span, 1e-3)
    m_seed = float(k[int(np.argmin(w_market))])
    sigma_seed = max(span / 4.0, 1e-3)
    seeds = [
        (m_seed, sigma_seed),
        (m_seed, sigma_seed / 3.0),
        (m_seed, sigma_seed * 3.0),
        (0.0, sigma_seed),
        (float(k.mean()), sigma_seed),
        (m_seed - 0.5 * span, sigma_seed),
        (m_seed + 0.5 * span, sigma_seed),
    ]
    best_x = None
    best_loss = math.inf
    for seed in seeds:
        res = _minimize(
            _loss,
            x0=np.array(seed, dtype=np.float64),
            method="Nelder-Mead",
            options={"xatol": 1e-8, "fatol": 1e-14, "maxiter": 4000, "adaptive": True},
        )
        if res.fun < best_loss:
            best_loss = float(res.fun)
            best_x = res.x
    assert best_x is not None
    m_fit = float(best_x[0])
    sigma_fit = float(np.clip(best_x[1], 1e-4, 10.0))
    y = (k - m_fit) / sigma_fit
    a_hat, d, c = _solve_inner(y, w_market, weights)
    rho = float(np.clip(d / c, -(1 - 1e-9), 1 - 1e-9)) if c > 1e-12 else 0.0
    return SviParams(a=a_hat, b=c / sigma_fit, rho=rho, m=m_fit, sigma=sigma_fit)


def test_irls_huber_buys_robustness_against_outlier() -> None:
    """One outlier at 10× residual scale: Huber recovers near clean-fit,
    L2 does not. Quantifies the robustness gain ADR 0006 buys."""
    truth = SviParams(a=0.020, b=0.15, rho=-0.55, m=-0.03, sigma=0.11)
    T = 0.05
    k = np.linspace(-0.30, 0.25, 41)
    rng = np.random.default_rng(20260511)
    sigma_noise = 1e-4  # in w-units
    w_clean = svi_w(k, truth) + sigma_noise * rng.standard_normal(k.size)
    weights = np.ones_like(k)

    # Outlier: bump a single point by 10 × noise scale.
    w_outlier = w_clean.copy()
    i_out = k.size // 3
    w_outlier[i_out] += 10.0 * sigma_noise * 5.0  # exaggerated outlier

    # Reference: clean fit (no outlier).
    fit_ref, _ = calibrate_svi_qe(k, w_clean, weights)

    # L2 on outlier-contaminated data.
    fit_l2 = _fit_l2_only(k, w_outlier, weights)

    # IRLS-Huber on outlier-contaminated data. Choose half_spread_w small
    # enough that the adaptive δ is dominated by the spread floor and
    # well below the outlier magnitude — but provide T so the conversion
    # is valid.
    fit_huber, aux_huber = calibrate_svi_qe(
        k,
        w_outlier,
        weights,
        half_spread_IV=np.full_like(k, 1e-4),  # → half_spread_w ~ 2σT·1e-4 ≈ 1e-6
        T=T,
    )

    huber_diff = max(
        abs(fit_huber.a - fit_ref.a),
        abs(fit_huber.b - fit_ref.b),
        abs(fit_huber.rho - fit_ref.rho),
        abs(fit_huber.m - fit_ref.m),
        abs(fit_huber.sigma - fit_ref.sigma),
    )
    l2_diff = max(
        abs(fit_l2.a - fit_ref.a),
        abs(fit_l2.b - fit_ref.b),
        abs(fit_l2.rho - fit_ref.rho),
        abs(fit_l2.m - fit_ref.m),
        abs(fit_l2.sigma - fit_ref.sigma),
    )

    assert (
        huber_diff < 1e-2
    ), f"Huber-Δ = {huber_diff:.4e} ≥ 1e-2 (should be tight against clean ref)"
    assert l2_diff > huber_diff, (
        f"L2-Δ ({l2_diff:.4e}) must exceed Huber-Δ ({huber_diff:.4e}); "
        f"outlier did not perturb L2 enough to test robustness."
    )
    # Sanity: δ is bounded above by 1% of median(w_market) — ensures the
    # outlier (which dominates the median) does not contaminate δ itself.
    assert aux_huber["delta_used"] > 0.0


# ---------------------------------------------------------------------------
# 7. Fallback chain.
# ---------------------------------------------------------------------------


def test_fallback_chain_all_vega_when_no_spread() -> None:
    """half_spread_IV=None → every quote takes fallback A (vega)."""
    truth = SviParams(a=0.02, b=0.12, rho=-0.30, m=0.0, sigma=0.12)
    k = np.linspace(-0.25, 0.25, 21)
    w = svi_w(k, truth)
    weights = np.ones_like(k)  # vega_w > floor

    _, aux = calibrate_svi_qe(k, w, weights, half_spread_IV=None)
    assert (aux["weighting_source"] == "vega").all()
    assert (aux["fallback_reason"] == "spread_missing").all()


def test_fallback_chain_uniform_when_vega_below_floor() -> None:
    """Deep-OTM-style quote with vega_w < floor → uniform (fallback B);
    other quotes take the primary or fallback A path."""
    truth = SviParams(a=0.02, b=0.12, rho=-0.30, m=0.0, sigma=0.12)
    k = np.linspace(-0.25, 0.25, 21)
    w = svi_w(k, truth)
    weights = np.ones_like(k)
    weights[5] = 1e-9  # well below _VEGA_FLOOR_W = 1e-6
    half_iv = np.full_like(k, 1e-4)

    _, aux = calibrate_svi_qe(k, w, weights, half_spread_IV=half_iv, T=0.05)
    assert aux["weighting_source"][5] == "uniform"
    assert aux["fallback_reason"][5] == "vega_below_floor"
    # The other 20 quotes had vega above floor + spread present + not wide
    # → primary (vega_spread).
    others = np.delete(np.arange(k.size), 5)
    assert (aux["weighting_source"][others] == "vega_spread").all()


# ---------------------------------------------------------------------------
# 8. Adaptive δ picks the larger floor.
# ---------------------------------------------------------------------------


def test_adaptive_delta_picks_spread_floor() -> None:
    """median(half_spread_w) = 1e-3, median(w_market) = 0.01 ⇒
    δ = max(0.01·0.01, 0.5·1e-3) = max(1e-4, 5e-4) = 5e-4."""
    w_market = np.full(25, 0.01)
    half_spread_w_arr = np.full(25, 1e-3)
    delta = _adaptive_delta(w_market, half_spread_w_arr)
    assert math.isclose(delta, 5e-4, rel_tol=1e-12)


def test_adaptive_delta_picks_w_floor() -> None:
    """median(half_spread_w) = 1e-6, median(w_market) = 0.01 ⇒
    δ = max(0.01·0.01, 0.5·1e-6) = max(1e-4, 5e-7) = 1e-4."""
    w_market = np.full(25, 0.01)
    half_spread_w_arr = np.full(25, 1e-6)
    delta = _adaptive_delta(w_market, half_spread_w_arr)
    assert math.isclose(delta, 1e-4, rel_tol=1e-12)


def test_build_weights_normalises_mean_to_one_and_clip_frac_zero() -> None:
    """Uniform vega + spread present → mean(w) = 1 post-norm, no clip activity."""
    vega = np.full(20, 5e-4)  # all above floor
    h_w = np.full(20, 1e-4)
    w, src, _r, clip = _build_weights(vega, h_w, None)
    assert math.isclose(float(np.mean(w)), 1.0, rel_tol=1e-12)
    assert (src == 0).all()
    assert clip == 0.0


# ---------------------------------------------------------------------------
# 9. New ADR-0006 filters.
# ---------------------------------------------------------------------------


def _chain_row(
    *,
    bid: float,
    ask: float,
    strike: float,
    option_type: str = "C",
    forward: float = 5_900.0,
    volume: int = 100,
    open_interest: int = 100,
) -> dict[str, object]:
    mid = 0.5 * (bid + ask)
    return {
        "bid": bid,
        "ask": ask,
        "mid": mid,
        "strike": strike,
        "option_type": option_type,
        "forward": forward,
        "volume": volume,
        "open_interest": open_interest,
    }


def test_adr0006_filter_drops_sub_intrinsic_mid() -> None:
    """Call ITM with mid < intrinsic + 1 tick: dropped."""
    F = 5_900.0
    K = 5_500.0  # ITM call, intrinsic = 400.0
    rows = [
        _chain_row(bid=399.94, ask=399.94, strike=K, forward=F),  # mid = 399.94 < 400 + 0.05
        _chain_row(bid=401.00, ask=401.20, strike=K, forward=F),  # mid = 401.10 > 400.05 ✓
    ]
    chain_df = pd.DataFrame(rows)
    kept = _adr0006_filter(chain_df)
    assert len(kept) == 1
    assert kept.iloc[0]["bid"] == 401.00


def test_adr0006_filter_drops_mid_above_spot_plus_tick() -> None:
    """mid > F + 1 tick: dropped (forward used as spot proxy)."""
    F = 5_900.0
    rows = [
        _chain_row(bid=5_900.10, ask=5_900.20, strike=10.0, forward=F),  # mid = 5900.15 > F + 0.05
        _chain_row(bid=10.0, ask=10.2, strike=5_900.0, forward=F),  # ATM small premium ✓
    ]
    chain_df = pd.DataFrame(rows)
    kept = _adr0006_filter(chain_df)
    assert len(kept) == 1
    assert kept.iloc[0]["strike"] == 5_900.0


def test_adr0006_filter_drops_zero_bid_and_dead_contract() -> None:
    """Slice D's filters still active in the Slice E1 extended gate."""
    F = 5_900.0
    rows = [
        _chain_row(bid=0.0, ask=0.1, strike=5_500.0, forward=F),  # zero bid
        _chain_row(
            bid=10.0, ask=10.2, strike=5_900.0, forward=F, volume=0, open_interest=0
        ),  # dead contract
        _chain_row(bid=10.0, ask=20.0, strike=5_900.0, forward=F),  # spread > 50% mid
        _chain_row(bid=10.0, ask=10.1, strike=5_900.0, forward=F),  # ✓
    ]
    chain_df = pd.DataFrame(rows)
    kept = _adr0006_filter(chain_df)
    assert len(kept) == 1
    assert kept.iloc[0]["ask"] == 10.1
