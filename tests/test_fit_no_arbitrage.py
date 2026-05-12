"""Tests for Slice F3: static no-arbitrage diagnostics on the F1 SSVI surface.

All numerics in this file are audited fixtures from
[research/ssvi_no_arb_math.md](../research/ssvi_no_arb_math.md) §9. Tolerance
gate 1e-4 throughout; tighter where the math note specifies.

Test cases:
  T1. Analytical w_k, w_kk match central FD to 1e-6 (w_k) / 1e-4 (w_kk).
  T2. Fixture A — ATM mid-tenor closed-form values (§9 Fixture A).
  T3. Fixture B — wing asymptote at large k (§9 Fixture B).
  T4. Calendar diagnostic on the F1 fit: 5 consecutive T-pairs all PASS;
      Theorem 4.1 metric matches 1.4404 ± 1e-4; θ-isotonic monotone.
  T5. Lee wings on F1: every grid T satisfies b_worst ≤ 2.
  T6. Butterfly on F1: every grid T satisfies min_g ≥ -1e-8 AND
      curvature_pass_i AND curvature_pass_ii — predicted by math note §5.2.
  T7. Truth-table cross-check (§6.1): (curvature_pass_i AND
      curvature_pass_ii) → pass_flag (Durrleman). The asymmetric direction
      that indicts the code.
  T8. Detector smoke test (§7.1): broken surface (γ=0.95) is flagged.
  T9. run_all_checks schema sanity.
"""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pytest

from volsurface.fit.no_arbitrage import (
    ButterflyResult,
    CalendarPairResult,
    LeeResult,
    check_butterfly,
    check_calendar,
    check_lee_wings,
    durrleman_g,
    run_all_checks,
    ssvi_w_at_theta,
    ssvi_w_k,
    ssvi_w_kk,
)
from volsurface.fit.ssvi import SsviParams, ssvi_phi
from volsurface.fit.surface_grid import T_GRID_DAYS, _ssvi_params_from_parquet

# ---------------------------------------------------------------------------
# Shared fixtures.
# ---------------------------------------------------------------------------

_TOL = 1e-4

# F1-calibrated parameters per Fixture A / §9 of the math note.
_RHO = -0.6528
_ETA = 0.8715
_GAMMA = 0.5724


def _f1_parquet_path() -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "processed" / "ssvi_2024-12-31.parquet"


@pytest.fixture(scope="module")
def f1_params() -> SsviParams:
    """Re-hydrate the Slice F1 SSVI fit from its parquet artefact."""
    path = _f1_parquet_path()
    if not path.exists():
        pytest.skip(f"F1 SSVI fit parquet not found at {path}; run Slice F1 first.")
    return _ssvi_params_from_parquet(path)


def _synthetic_params(
    *,
    rho: float = _RHO,
    eta: float = _ETA,
    gamma: float = _GAMMA,
    theta_values: tuple[float, ...] = (0.005, 0.010, 0.020, 0.040, 0.080, 0.120),
    quote_date: date = date(2025, 6, 30),
) -> SsviParams:
    """Build a fully populated SsviParams with arbitrary θ at 6 maturities."""
    t_days = (30, 60, 90, 180, 365, 730)
    theta = {
        quote_date + timedelta(days=int(td)): float(tv)
        for td, tv in zip(t_days, theta_values, strict=True)
    }
    quality = {d: "ok" for d in theta}
    return SsviParams(
        rho=rho,
        eta=eta,
        gamma=gamma,
        theta=theta,
        theta_quality=quality,
        quote_date=quote_date,
    )


# ---------------------------------------------------------------------------
# T1 — analytical k-derivatives vs central FD.
# ---------------------------------------------------------------------------


def test_t1_w_k_matches_central_fd():
    rng = np.random.default_rng(seed=12345)
    h = 1e-5
    for _ in range(50):
        k = float(rng.uniform(-0.5, 0.3))
        theta = float(rng.uniform(0.001, 0.05))
        rho = float(rng.uniform(-0.95, 0.95))
        eta = float(rng.uniform(0.1, 2.0))
        gamma = float(rng.uniform(0.05, 0.95))

        w_plus = float(ssvi_w_at_theta(np.array([k + h]), theta, rho, eta, gamma)[0])
        w_minus = float(ssvi_w_at_theta(np.array([k - h]), theta, rho, eta, gamma)[0])
        wk_fd = (w_plus - w_minus) / (2.0 * h)
        wk_analytic = float(ssvi_w_k(np.array([k]), theta, rho, eta, gamma)[0])
        np.testing.assert_allclose(wk_analytic, wk_fd, rtol=1e-6, atol=1e-9)


def test_t1_w_kk_matches_central_fd():
    rng = np.random.default_rng(seed=54321)
    # Central w_kk has roundoff error O(eps / h^2); use h=1e-4 so combined error
    # (truncation O(h^2) + roundoff) ≈ 1e-8, comfortably inside the 1e-4 gate.
    h = 1e-4
    for _ in range(50):
        k = float(rng.uniform(-0.5, 0.3))
        theta = float(rng.uniform(0.001, 0.05))
        rho = float(rng.uniform(-0.95, 0.95))
        eta = float(rng.uniform(0.1, 2.0))
        gamma = float(rng.uniform(0.05, 0.95))

        w_zero = float(ssvi_w_at_theta(np.array([k]), theta, rho, eta, gamma)[0])
        w_plus = float(ssvi_w_at_theta(np.array([k + h]), theta, rho, eta, gamma)[0])
        w_minus = float(ssvi_w_at_theta(np.array([k - h]), theta, rho, eta, gamma)[0])
        wkk_fd = (w_plus - 2.0 * w_zero + w_minus) / (h * h)
        wkk_analytic = float(ssvi_w_kk(np.array([k]), theta, rho, eta, gamma)[0])
        np.testing.assert_allclose(wkk_analytic, wkk_fd, rtol=_TOL, atol=1e-6)


# ---------------------------------------------------------------------------
# T2 — Fixture A: ATM mid-tenor closed-form values (§9).
# ---------------------------------------------------------------------------


def test_t2_fixture_a_phi_and_atm_values():
    theta = 0.025
    rho, eta, gamma = _RHO, _ETA, _GAMMA

    phi = float(ssvi_phi(theta, eta, gamma))
    np.testing.assert_allclose(phi, 7.123599, atol=_TOL)

    w_atm = float(ssvi_w_at_theta(np.array([0.0]), theta, rho, eta, gamma)[0])
    np.testing.assert_allclose(w_atm, 0.025, atol=1e-15)

    wk_atm = float(ssvi_w_k(np.array([0.0]), theta, rho, eta, gamma)[0])
    np.testing.assert_allclose(wk_atm, -0.116258, atol=_TOL)

    wkk_atm = float(ssvi_w_kk(np.array([0.0]), theta, rho, eta, gamma)[0])
    np.testing.assert_allclose(wkk_atm, 0.364009, atol=_TOL)


# ---------------------------------------------------------------------------
# T3 — Fixture B: wing asymptote at large k.
# ---------------------------------------------------------------------------


def test_t3_fixture_b_wing_asymptote():
    theta = 0.10
    rho, eta, gamma = _RHO, _ETA, _GAMMA

    phi = float(ssvi_phi(theta, eta, gamma))
    np.testing.assert_allclose(phi, 3.125848, atol=_TOL)

    beta_R = theta * phi * (1.0 + rho) / 2.0
    beta_L = theta * phi * (1.0 - rho) / 2.0
    np.testing.assert_allclose(beta_R, 0.054265, atol=_TOL)
    np.testing.assert_allclose(beta_L, 0.258318, atol=_TOL)

    # w(k=50)/50 within 1% of β_R per Fixture B audit.
    k = 50.0
    w_far = float(ssvi_w_at_theta(np.array([k]), theta, rho, eta, gamma)[0])
    rel_dev = abs(w_far / k - beta_R) / beta_R
    assert rel_dev < 0.01, f"w(50)/50={w_far/k:.6f}, β_R={beta_R:.6f}, dev={rel_dev:.4f}"


# ---------------------------------------------------------------------------
# T4 — calendar check on the F1 fit.
# ---------------------------------------------------------------------------


def test_t4_calendar_passes_on_f1(f1_params: SsviParams):
    results, meta = check_calendar(f1_params)

    assert len(results) == len(T_GRID_DAYS) - 1, "expect 5 consecutive T-pairs"
    for r in results:
        assert r.pass_flag, (
            f"calendar FAIL at ({r.T_lower_days}d → {r.T_upper_days}d): "
            f"min Δw = {r.min_delta_w:.3e} at k = {r.k_argmin:+.4f}"
        )

    np.testing.assert_allclose(meta["theorem_4_1_metric"], 1.4404, atol=_TOL)
    assert meta["theorem_4_1_pass"] is True
    assert meta["theta_monotone"] is True


# ---------------------------------------------------------------------------
# T5 — Lee wings on F1.
# ---------------------------------------------------------------------------


def test_t5_lee_wings_pass_on_f1(f1_params: SsviParams):
    results = check_lee_wings(f1_params)
    assert len(results) == len(T_GRID_DAYS)
    # Print all six tuples for visibility per the brief.
    print("\nLee wing diagnostic on F1 fit:")
    for r in results:
        print(
            f"  T={r.T_days:>3d}d  b_right={r.b_right:.4f}  "
            f"b_left={r.b_left:.4f}  b_worst={r.b_worst:.4f}"
        )
    for r in results:
        assert r.pass_worst, f"Lee FAIL at T={r.T_days}d: b_worst={r.b_worst:.4f} > 2.0"


# ---------------------------------------------------------------------------
# T6 — butterfly on F1: predicted PASS per math note §5.2.
# ---------------------------------------------------------------------------


def test_t6_butterfly_passes_on_f1(f1_params: SsviParams):
    results = check_butterfly(f1_params)
    assert len(results) == len(T_GRID_DAYS)

    failures: list[str] = []
    for r in results:
        details_ok = r.pass_flag and r.curvature_pass_i and r.curvature_pass_ii
        if not details_ok:
            failures.append(
                f"T={r.T_days}d: min_g={r.min_g:.3e} at k={r.k_argmin:+.4f} "
                f"(frac_neg={r.frac_negative:.3f}), "
                f"Thm 4.2(i)={r.curvature_metric_i:.3f} pass={r.curvature_pass_i}, "
                f"Thm 4.2(ii)={r.curvature_metric_ii:.3f} pass={r.curvature_pass_ii}, "
                f"Durrleman pass={r.pass_flag}"
            )

    if failures:
        # Reversal Trigger 2: report ALL details and fail hard.
        msg = "ADR 0003 REVERSAL TRIGGER 2 (butterfly on F1):\n" + "\n".join(failures)
        pytest.fail(msg)


# ---------------------------------------------------------------------------
# T7 — truth-table cross-check (§6.1).
# ---------------------------------------------------------------------------


def test_t7_truth_table_thm42_implies_durrleman(f1_params: SsviParams):
    """If Thm 4.2 (i) AND (ii) both PASS at a T, Durrleman g(k) must also PASS.

    This is the (PASS, FAIL) row of §6.1 — its violation indicates a derivation
    or implementation bug, NOT a market property.
    """
    results = check_butterfly(f1_params)
    for r in results:
        if r.curvature_pass_i and r.curvature_pass_ii:
            assert r.pass_flag, (
                f"Asymmetry at T={r.T_days}d: Thm 4.2 (i)+(ii) PASS but "
                f"Durrleman FAIL (min_g={r.min_g:.3e} at k={r.k_argmin:+.4f}). "
                "§6.1 truth table says this indicates a code bug."
            )


# ---------------------------------------------------------------------------
# T8 — detector smoke test (§7.1).
# ---------------------------------------------------------------------------


def test_t8_detector_flags_broken_surface(f1_params: SsviParams):
    broken = dataclasses.replace(f1_params, gamma=0.95)
    results = check_butterfly(broken)
    assert any(not r.pass_flag for r in results), (
        "detector did not flag the γ=0.95 counterexample — §7.1 predicts Durrleman "
        "g(k) < 0 somewhere in the put wing at short θ"
    )


# ---------------------------------------------------------------------------
# T9 — run_all_checks schema sanity.
# ---------------------------------------------------------------------------


def test_t9_run_all_checks_schema(f1_params: SsviParams):
    out = run_all_checks(f1_params)
    assert set(out.keys()) >= {"butterfly", "calendar", "calendar_meta", "lee"}
    assert len(out["butterfly"]) == 6
    assert len(out["calendar"]) == 5
    assert len(out["lee"]) == 6
    assert all(isinstance(r, ButterflyResult) for r in out["butterfly"])
    assert all(isinstance(r, CalendarPairResult) for r in out["calendar"])
    assert all(isinstance(r, LeeResult) for r in out["lee"])
    meta = out["calendar_meta"]
    assert {"theorem_4_1_metric", "theorem_4_1_pass", "theta_monotone"} <= set(meta.keys())


# ---------------------------------------------------------------------------
# Synthetic-fixture sanity (not in the brief's T1-T9 but cheap belt-and-braces).
# ---------------------------------------------------------------------------


def test_durrleman_g_atm_value_fixture_a():
    """Spot-check g(k=0) for Fixture A — pure-numerical sanity."""
    theta = 0.025
    g_val = float(durrleman_g(np.array([0.0]), theta, _RHO, _ETA, _GAMMA)[0])
    # No audited value in §9 for g(0), but it must be strictly positive on a
    # convex SSVI slice (w_kk > 0 per §1.2; the slope-penalty term is O(ρ²φ²θ)).
    assert g_val > 0.0, f"g(0) = {g_val} should be > 0 on Fixture A"
