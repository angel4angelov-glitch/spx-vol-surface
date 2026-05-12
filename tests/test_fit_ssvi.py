"""Tests for Slice F1: SSVI surface calibration (Gatheral-Jacquier 2014).

The Slice E1/E2 raw-SVI calibrator produces per-slice ATM total variances
``θ_T`` that seed SSVI. Slice F1 fits three global parameters
``(ρ, η, γ)`` of the power-law shape function ``φ(θ)``, holding the
isotonised ``θ_T`` vector fixed.

Test cases (mirroring the brief):
  1. Round-trip — synthesise SSVI surface with known (ρ, η, γ) over 6
     maturities + scattered (k, T); calibrate; recover within 1e-3.
  2. ``ssvi_phi`` strictly decreasing in θ for η > 0, γ ∈ (0, 1).
  3. Calendar-arb-free property — fitted (or truth) SSVI satisfies
     ``w(k, T_a) ≤ w(k, T_b)`` whenever T_a < T_b on the synthetic round-trip.
  4. Seed-quality guard — one slice with σ ≤ 1.02·SIGMA_MIN gets its θ
     replaced by linear interpolation between the nearest reliable
     tenors and is flagged "unreliable".
  5. Reparametrisation invariants — ρ ∈ [-1, 1] after tanh, η > 0 after
     softplus, γ ∈ (0, 1) after sigmoid for any finite z.
  6. ``ssvi_w`` matches the closed-form expression pointwise.
  7. Isotonic monotonisation produces a non-decreasing θ_T vector.
"""

from __future__ import annotations

import math
import warnings
from datetime import date

import numpy as np
import pandas as pd
import pytest

from volsurface.fit.ssvi import (
    SIGMA_MIN_FROM_E1,
    SsviParams,
    _isotonic_pav,
    _seed_theta_from_slices,
    _sigmoid,
    _softplus,
    calibrate_ssvi,
    ssvi_phi,
    ssvi_w,
)
from volsurface.fit.svi_raw import SviParams
from volsurface.pricing.black_scholes import bs_call_price, bs_put_price

# ---------------------------------------------------------------------------
# Synthetic SSVI surface + chain builder.
# ---------------------------------------------------------------------------

_QUOTE_DATE = date(2025, 6, 30)
_FORWARD = 5_900.0
_DISCOUNT = 0.998


def _ssvi_w_closed_form(
    k: np.ndarray, theta_T: float, rho: float, eta: float, gamma: float
) -> np.ndarray:
    """Plain SSVI evaluation matching the GJ14 power-law form."""
    k_arr = np.asarray(k, dtype=np.float64)
    phi = eta / (theta_T**gamma * (1.0 + theta_T) ** (1.0 - gamma))
    bracket = phi * k_arr + rho
    return (
        0.5 * theta_T * (1.0 + rho * phi * k_arr + np.sqrt(bracket * bracket + (1.0 - rho * rho)))
    )


def _bs_price_otm(F: float, K: float, T: float, sigma: float, D: float) -> tuple[float, str]:
    if K >= F:
        return bs_call_price(F, K, T, sigma, D), "C"
    return bs_put_price(F, K, T, sigma, D), "P"


def _build_chain_under_ssvi(
    *,
    theta_T_by_date: dict[date, tuple[float, float]],  # date -> (T_years, theta_T)
    rho: float,
    eta: float,
    gamma: float,
    n_strikes_per_slice: int = 31,
    k_lo: float = -0.30,
    k_hi: float = 0.25,
    forward: float = _FORWARD,
    discount: float = _DISCOUNT,
    half_spread_price_frac: float = 1e-4,
) -> pd.DataFrame:
    """Synthetic chain — exact SSVI prices with bid/ask = mid·(1 ± 1bp)."""
    rows: list[dict[str, object]] = []
    k_grid = np.linspace(k_lo, k_hi, n_strikes_per_slice)
    for expiry, (T, theta_T) in theta_T_by_date.items():
        w_true = _ssvi_w_closed_form(k_grid, theta_T, rho, eta, gamma)
        sigma_true = np.sqrt(np.maximum(w_true, 0.0) / T)
        K_arr = forward * np.exp(k_grid)
        for _ki, Ki, si in zip(k_grid, K_arr, sigma_true, strict=True):
            price, flag = _bs_price_otm(forward, float(Ki), T, float(si), discount)
            bid = price * (1.0 - half_spread_price_frac)
            ask = price * (1.0 + half_spread_price_frac)
            bid = max(bid, 0.01)
            ask = max(ask, bid + 0.01)
            rows.append(
                {
                    "quote_date": pd.Timestamp(_QUOTE_DATE),
                    "expiration": pd.Timestamp(expiry),
                    "strike": float(Ki),
                    "option_type": flag,
                    "bid": float(bid),
                    "ask": float(ask),
                    "mid": 0.5 * (float(bid) + float(ask)),
                    "T": float(T),
                    "forward": float(forward),
                    "discount": float(discount),
                    "iv": float(si),
                    "volume": 100,
                    "open_interest": 100,
                }
            )
    return pd.DataFrame(rows)


def _build_per_slice_with_truth_theta(
    theta_T_by_date: dict[date, tuple[float, float]],
) -> pd.DataFrame:
    """Per-slice rows whose ``a`` field equals ``θ_T`` so that ``svi_w(0, ·) = θ``.

    For a slice with b=0, ``svi_w(k) = a + b·(…) = a``; in particular
    ``svi_w(0) = a``. This lets us seed θ_T directly from any (rho, m, σ)
    irrelevant to the seeding logic.
    """
    rows: list[dict[str, object]] = []
    for expiry, (T, theta_T) in theta_T_by_date.items():
        rows.append(
            {
                "a": float(theta_T),
                "b": 0.0,
                "rho": 0.0,
                "m": 0.0,
                "sigma": 0.20,
                "T": float(T),
                "expiry": expiry,
                "quote_date": _QUOTE_DATE,
                "n_strikes": 31,
                "sigma_pegged": False,
            }
        )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 1. Round-trip — recover (rho, eta, gamma) within 1e-3.
# ---------------------------------------------------------------------------


def test_round_trip_recovers_rho_eta_gamma_within_1e_3() -> None:
    """6 maturities + scattered (k, T); synthesise quotes from SSVI;
    calibrator recovers (rho, eta, gamma) within 1e-3."""
    rho_true, eta_true, gamma_true = -0.65, 1.20, 0.35
    # Six maturities, monotone increasing θ_T (well-conditioned ATM term structure).
    theta_T_by_date: dict[date, tuple[float, float]] = {
        date(2025, 7, 30): (30.0 / 365.0, 0.0050),
        date(2025, 8, 29): (60.0 / 365.0, 0.0095),
        date(2025, 9, 28): (90.0 / 365.0, 0.0140),
        date(2025, 12, 27): (180.0 / 365.0, 0.0270),
        date(2026, 6, 25): (360.0 / 365.0, 0.0500),
        date(2027, 6, 25): (720.0 / 365.0, 0.0950),
    }
    chain = _build_chain_under_ssvi(
        theta_T_by_date=theta_T_by_date,
        rho=rho_true,
        eta=eta_true,
        gamma=gamma_true,
    )
    per_slice = _build_per_slice_with_truth_theta(theta_T_by_date)

    fit = calibrate_ssvi(per_slice, chain)

    assert math.isclose(fit.rho, rho_true, abs_tol=1e-3), f"rho={fit.rho} vs {rho_true}"
    assert math.isclose(fit.eta, eta_true, abs_tol=1e-3), f"eta={fit.eta} vs {eta_true}"
    assert math.isclose(fit.gamma, gamma_true, abs_tol=1e-3), f"gamma={fit.gamma} vs {gamma_true}"


# ---------------------------------------------------------------------------
# 2. ssvi_phi monotone (strictly decreasing) in θ for η > 0, γ ∈ (0, 1).
# ---------------------------------------------------------------------------


def test_ssvi_phi_strictly_decreasing_in_theta() -> None:
    """``φ(θ) = η / (θ^γ · (1+θ)^(1−γ))`` is strictly decreasing in θ for
    every (η > 0, γ ∈ (0, 1))."""
    theta_grid = np.linspace(0.005, 0.2, 25)
    for eta in (0.5, 1.0, 1.5, 2.0):
        for gamma in (0.1, 0.3, 0.5, 0.7, 0.9):
            phi = ssvi_phi(theta_grid, eta, gamma)
            diffs = np.diff(phi)
            assert np.all(diffs < 0.0), (
                f"φ not strictly decreasing in θ at η={eta}, γ={gamma}: "
                f"max diff = {diffs.max():.3e}"
            )


# ---------------------------------------------------------------------------
# 3. Calendar-arb-free property.
# ---------------------------------------------------------------------------


def test_fitted_ssvi_calendar_arb_free_on_round_trip() -> None:
    """``w(k, T_a) ≤ w(k, T_b)`` whenever T_a < T_b on the round-trip surface."""
    rho_true, eta_true, gamma_true = -0.65, 1.20, 0.35
    theta_T_by_date: dict[date, tuple[float, float]] = {
        date(2025, 7, 30): (30.0 / 365.0, 0.0050),
        date(2025, 8, 29): (60.0 / 365.0, 0.0095),
        date(2025, 9, 28): (90.0 / 365.0, 0.0140),
        date(2025, 12, 27): (180.0 / 365.0, 0.0270),
        date(2026, 6, 25): (360.0 / 365.0, 0.0500),
        date(2027, 6, 25): (720.0 / 365.0, 0.0950),
    }
    chain = _build_chain_under_ssvi(
        theta_T_by_date=theta_T_by_date,
        rho=rho_true,
        eta=eta_true,
        gamma=gamma_true,
    )
    per_slice = _build_per_slice_with_truth_theta(theta_T_by_date)

    fit = calibrate_ssvi(per_slice, chain)

    Ts_sorted = sorted({T for T, _ in theta_T_by_date.values()})
    k_grid = np.linspace(-0.40, 0.20, 25)
    for i in range(len(Ts_sorted) - 1):
        T_a = Ts_sorted[i]
        T_b = Ts_sorted[i + 1]
        # Look up θ for each from fitted dict.
        date_a = next(d for d, (T, _) in theta_T_by_date.items() if math.isclose(T, T_a))
        date_b = next(d for d, (T, _) in theta_T_by_date.items() if math.isclose(T, T_b))
        theta_a = fit.theta[date_a]
        theta_b = fit.theta[date_b]
        w_a = ssvi_w(k_grid, T_a, fit, theta_T=theta_a)
        w_b = ssvi_w(k_grid, T_b, fit, theta_T=theta_b)
        assert np.all(w_b + 1e-12 >= w_a), (
            f"calendar arb at (T_a={T_a:.4f}, T_b={T_b:.4f}): "
            f"max(w_a-w_b) = {(w_a - w_b).max():.3e}"
        )

    # Strict on a few spot points (k = -0.20, 0.0, +0.10).
    for k in (-0.20, 0.0, 0.10):
        prev_w = -math.inf
        for T_i in Ts_sorted:
            date_i = next(d for d, (T, _) in theta_T_by_date.items() if math.isclose(T, T_i))
            theta_i = fit.theta[date_i]
            w_i = float(ssvi_w(np.array([k]), T_i, fit, theta_T=theta_i)[0])
            assert w_i > prev_w, (
                f"calendar strict-monotone failed at k={k}, T={T_i:.4f}: "
                f"w_i={w_i:.6e}, prev={prev_w:.6e}"
            )
            prev_w = w_i


# ---------------------------------------------------------------------------
# 4. Seed-quality guard — pegged slice gets interpolated + flagged.
# ---------------------------------------------------------------------------


def test_seed_quality_guard_replaces_pegged_slice_with_interpolation() -> None:
    """One slice with sigma == SIGMA_MIN_FROM_E1 ⇒ θ replaced by linear
    interpolation between neighbours, theta_quality flag = 'unreliable'."""
    quote_date = _QUOTE_DATE
    expiries: list[tuple[date, float, SviParams]] = [
        (
            date(2025, 7, 30),
            30.0 / 365.0,
            SviParams(a=0.0050, b=0.10, rho=-0.5, m=-0.02, sigma=0.15),
        ),
        # Pegged slice: σ at the σ-min floor. Its a-value is artificially set
        # so its un-guarded θ-seed would be 0.999 (an obvious outlier in the
        # neighbouring tenors' θ ≈ 0.01–0.027).
        (
            date(2025, 8, 29),
            60.0 / 365.0,
            SviParams(a=0.999, b=0.0, rho=0.0, m=0.0, sigma=SIGMA_MIN_FROM_E1),
        ),
        (
            date(2025, 9, 28),
            90.0 / 365.0,
            SviParams(a=0.0140, b=0.10, rho=-0.5, m=-0.02, sigma=0.18),
        ),
    ]
    rows: list[dict[str, object]] = []
    for expiry, T, p in expiries:
        rows.append(
            {
                "a": p.a,
                "b": p.b,
                "rho": p.rho,
                "m": p.m,
                "sigma": p.sigma,
                "T": T,
                "expiry": expiry,
                "quote_date": quote_date,
                "n_strikes": 31,
                "sigma_pegged": p.sigma <= 1.02 * SIGMA_MIN_FROM_E1,
            }
        )
    per_slice = pd.DataFrame(rows)

    theta_dict, quality_dict, _, _ = _seed_theta_from_slices(per_slice)

    pegged_date = date(2025, 8, 29)
    assert quality_dict[pegged_date] == "unreliable"
    # Linear interp in T between the neighbours: midway in T-space.
    T_a, T_b = 30.0 / 365.0, 90.0 / 365.0
    T_mid = 60.0 / 365.0
    theta_a = 0.0050 + 0.10 * (-0.5 * (0.0 - (-0.02)) + math.sqrt((0.0 - (-0.02)) ** 2 + 0.15**2))
    theta_c = 0.0140 + 0.10 * (-0.5 * (0.0 - (-0.02)) + math.sqrt((0.0 - (-0.02)) ** 2 + 0.18**2))
    interp = theta_a + (theta_c - theta_a) * (T_mid - T_a) / (T_b - T_a)
    assert math.isclose(
        theta_dict[pegged_date], interp, rel_tol=1e-9, abs_tol=1e-12
    ), f"interp expected {interp}, got {theta_dict[pegged_date]}"
    # The 0.999 raw seed value MUST have been overridden.
    assert theta_dict[pegged_date] < 0.5
    # The reliable slices retain their own θ-seed.
    assert quality_dict[date(2025, 7, 30)] == "ok"
    assert quality_dict[date(2025, 9, 28)] == "ok"


# ---------------------------------------------------------------------------
# 5. Reparametrisation invariants.
# ---------------------------------------------------------------------------


def test_reparametrisation_invariants_for_any_finite_z() -> None:
    """tanh(z) ∈ (-1, 1), softplus(z) > 0, sigmoid(z) ∈ (0, 1) for any z in
    a generous optimisation-relevant range. Tested up to |z| = 15 (the
    practical L-BFGS-B excursion bound — math.tanh saturates to ±1.0 in
    float64 only past |z| ≈ 18)."""
    zs = np.array([-15.0, -10.0, -1.0, 0.0, 1.0, 10.0, 15.0])
    for z in zs:
        rho = math.tanh(float(z))
        eta = _softplus(float(z))
        gamma = _sigmoid(float(z))
        assert -1.0 < rho < 1.0, f"rho={rho} at z={z}"
        assert eta > 0.0, f"eta={eta} at z={z}"
        assert 0.0 < gamma < 1.0, f"gamma={gamma} at z={z}"


# ---------------------------------------------------------------------------
# 6. ssvi_w matches the closed-form expression pointwise.
# ---------------------------------------------------------------------------


def test_ssvi_w_matches_closed_form_pointwise() -> None:
    """Verify ssvi_w(k, T, params, theta_T=θ) against the GJ14 formula."""
    expiry = date(2025, 8, 29)
    T = 60.0 / 365.0
    theta_T = 0.012
    params = SsviParams(
        rho=-0.55,
        eta=1.10,
        gamma=0.40,
        theta={expiry: theta_T},
        theta_quality={expiry: "ok"},
        quote_date=_QUOTE_DATE,
    )
    k = np.linspace(-0.30, 0.20, 11)
    got = ssvi_w(k, T, params, theta_T=theta_T)
    expected = _ssvi_w_closed_form(k, theta_T, params.rho, params.eta, params.gamma)
    np.testing.assert_allclose(got, expected, atol=1e-14, rtol=1e-14)


# ---------------------------------------------------------------------------
# 7. Isotonic monotonisation produces non-decreasing θ.
# ---------------------------------------------------------------------------


def test_isotonic_pav_makes_theta_non_decreasing() -> None:
    """Hand-rolled PAV on (T_sorted, θ_sorted) returns a non-decreasing sequence."""
    T = np.array([0.1, 0.2, 0.3, 0.4, 0.5])
    theta_raw = np.array([0.005, 0.020, 0.010, 0.030, 0.025])  # bumps at idx 2 and 4
    theta_iso = _isotonic_pav(T, theta_raw)
    diffs = np.diff(theta_iso)
    assert np.all(diffs >= -1e-12), f"theta not non-decreasing: {theta_iso}"
    # Preserves total mass on a weight-balanced PAV (within absolute tolerance).
    assert math.isclose(float(theta_iso.sum()), float(theta_raw.sum()), abs_tol=1e-12)


def test_isotonic_pav_identity_on_already_monotone() -> None:
    T = np.array([0.1, 0.2, 0.3, 0.4])
    theta = np.array([0.005, 0.010, 0.020, 0.030])
    iso = _isotonic_pav(T, theta)
    np.testing.assert_allclose(iso, theta, atol=1e-14)


# ---------------------------------------------------------------------------
# 8. Suppress benign numpy/pandas FP warnings emitted by inverter on synthetic
# deep-OTM quotes.
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _quiet_brentq() -> None:
    warnings.filterwarnings("ignore", category=RuntimeWarning)
