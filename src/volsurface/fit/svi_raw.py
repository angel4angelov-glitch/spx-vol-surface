"""Raw SVI per-slice calibration via Zeliade quasi-explicit reduction.

Slice E1 (Week 4 / Phase 1) brings Slice D's calibrator to
[ADR 0006](../../../docs/adr/0006_weighting_scheme.md) spec:
vega-spread-weighted Huber loss in `w`-units with an auditable fallback
chain. The Zeliade two-loop ([ADR 0003 §"Calibration mechanics"](
../../../docs/adr/0003_fitting_strategy.md)) is preserved; only the
inner objective and the weight construction change.

    Outer (2D, non-convex): minimise Huber loss over (m, σ).
    Inner (3D):             3-step IRLS-Huber on closed-form weighted LS
                            in (ã, d, c) at fixed (m, σ).

Convention footnote (carried over from Slice D): research/svi_notes.md §4
carries an extra ``T`` factor on (ã, c, d) because Zeliade write SVI for
*variance* ``v = σ²`` and then multiply through by ``T`` for total
variance. This module uses the GJ14 convention where ``w(k; χ)`` is
total variance directly; the ``T`` factor is already baked into the
slice parameters ``(a, b)``, so ``a = ã``, ``b = c/σ``, ``ρ = d/c``
with no ``T`` divisions on recovery.
"""

from __future__ import annotations

import argparse
import logging
import math
import sys
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final

import numpy as np
import pandas as pd
from scipy.optimize import minimize

logger = logging.getLogger(__name__)

# Numerical guards. _SIGMA_MIN avoids the Zeliade σ→0 pathology
# (research/svi_notes.md §2 "limiting cases"); _RHO_CLIP keeps the
# substitution well-conditioned when the unconstrained LS pushes |d| → c.
_SIGMA_MIN: Final[float] = 1e-4
_SIGMA_MAX: Final[float] = 10.0
_RHO_CLIP: Final[float] = 1.0 - 1e-9

# ADR 0006 §"Formal specification" constants.
_EPS_SPREAD_W: Final[float] = 1e-6
_VEGA_FLOOR_W: Final[float] = 1e-6
_WEIGHT_CLIP_LO: Final[float] = 1e-3
_WEIGHT_CLIP_HI: Final[float] = 25.0
_DELTA_W_FLOOR_FRAC: Final[float] = 0.01  # 1% of median(w_market)
_DELTA_HSPREAD_FRAC: Final[float] = 0.5  # 0.5 of median(half_spread_w)
_IRLS_N_ITERS: Final[int] = 3

# SPX option minimum tick — used by the "mid < intrinsic + 1 tick" /
# "mid > S + 1 tick" filters per ADR 0006. Penny pilot $0.05.
_TICK: Final[float] = 0.05


@dataclass(frozen=True)
class SviParams:
    """The five raw-SVI parameters of a single slice (GJ14 eq. 3.1)."""

    a: float
    b: float
    rho: float
    m: float
    sigma: float


def svi_w(k: np.ndarray, params: SviParams) -> np.ndarray:
    """Total-variance smile ``w(k)`` under raw SVI (GJ14 eq. 3.1)."""
    k_arr = np.asarray(k, dtype=np.float64)
    dk = k_arr - params.m
    return params.a + params.b * (params.rho * dk + np.sqrt(dk * dk + params.sigma**2))


# ---------------------------------------------------------------------------
# Unit-conversion helpers (ADR 0006 §"Unit convention").
# ---------------------------------------------------------------------------


def vega_w(F: float, K: np.ndarray, T: float, sigma_hat: np.ndarray, D: float) -> np.ndarray:
    """BS vega in total-variance (w) units: ``T · vega_IV``.

    From ``w = σ²·T`` ⇒ ``∂w/∂σ = 2σ·T`` and ``vega_IV = D·F·φ(d1)·√T``.
    The chain-rule factor that maps "IV-perturbation" residuals to
    "w-perturbation" residuals is ``T``, not ``2σT``. See ADR 0006
    §"Unit convention": ``vega_i^{(w)} := T · vega_i^{(IV)}``.
    """
    sqrt_T = math.sqrt(T)
    d1 = (np.log(F / K) + 0.5 * sigma_hat * sigma_hat * T) / (sigma_hat * sqrt_T)
    phi = np.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi)
    vega_iv = D * F * phi * sqrt_T
    return T * vega_iv


def half_spread_w(half_spread_IV: np.ndarray, sigma_hat: np.ndarray, T: float) -> np.ndarray:
    """IV half-spread → w half-spread via ``Δw ≈ 2σ·T·Δσ``."""
    return 2.0 * sigma_hat * T * np.asarray(half_spread_IV, dtype=np.float64)


# ---------------------------------------------------------------------------
# Weight construction (ADR 0006 §"Formal specification").
# ---------------------------------------------------------------------------


def _build_weights(
    vega_w_arr: np.ndarray,
    half_spread_w_arr: np.ndarray | None,
    spread_wide_mask: np.ndarray | None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
    """Apply the ADR-0006 fallback chain and produce normalised, clipped weights.

    Returns ``(weights, source_codes, fallback_codes, clip_active_frac)``.

    ``source_codes`` ∈ {0=vega_spread, 1=vega, 2=uniform} per quote.
    ``fallback_codes`` ∈ {0=ok, 1=spread_missing, 2=spread_wide, 3=vega_below_floor}.
    """
    n = vega_w_arr.shape[0]
    source = np.zeros(n, dtype=np.int8)
    reason = np.zeros(n, dtype=np.int8)
    weights = np.empty(n, dtype=np.float64)

    if half_spread_w_arr is None:
        spread_present = np.zeros(n, dtype=bool)
    else:
        spread_present = np.isfinite(half_spread_w_arr) & (half_spread_w_arr > 0.0)
    wide_mask = spread_wide_mask if spread_wide_mask is not None else np.zeros(n, dtype=bool)

    # Step 1: primary = vega_spread where spread present & not wide.
    primary_mask = spread_present & ~wide_mask
    if primary_mask.any():
        # ``primary_mask`` is True only at entries where ``spread_present`` is
        # True, which by construction requires ``half_spread_w_arr is not None``.
        # The guard below makes that invariant explicit to type-checkers and
        # survives ``python -O`` (where ``assert`` would be stripped).
        if half_spread_w_arr is None:  # pragma: no cover — guarded by spread_present
            raise RuntimeError("invariant violated: primary_mask True with no half_spread_w")
        denom = np.maximum(half_spread_w_arr[primary_mask], _EPS_SPREAD_W)
        weights[primary_mask] = vega_w_arr[primary_mask] / denom
        source[primary_mask] = 0
        reason[primary_mask] = 0

    # Step 2: fallback A = vega where spread missing or wide.
    fallback_a_mask = ~primary_mask
    if fallback_a_mask.any():
        weights[fallback_a_mask] = vega_w_arr[fallback_a_mask]
        source[fallback_a_mask] = 1
        reason[fallback_a_mask] = np.where(
            spread_present[fallback_a_mask] & wide_mask[fallback_a_mask], 2, 1
        )

    # Step 3: fallback B = uniform where vega_w < floor (overrides whatever
    # the previous two assigned).
    low_vega = vega_w_arr < _VEGA_FLOOR_W
    if low_vega.any():
        weights[low_vega] = 1.0
        source[low_vega] = 2
        reason[low_vega] = 3

    # Normalise to mean 1 over surviving quotes, then clip to [1e-3, 25].
    mean_w = float(np.mean(weights))
    if mean_w > 0.0:
        weights = weights / mean_w
    weights_pre_clip = weights.copy()
    weights = np.clip(weights, _WEIGHT_CLIP_LO, _WEIGHT_CLIP_HI)
    clip_hit = (weights_pre_clip <= _WEIGHT_CLIP_LO) | (weights_pre_clip >= _WEIGHT_CLIP_HI)
    clip_active_frac = float(np.mean(clip_hit)) if n > 0 else 0.0

    return weights, source, reason, clip_active_frac


# ---------------------------------------------------------------------------
# Inner loop — IRLS-Huber over closed-form weighted LS in (ã, d, c).
# ---------------------------------------------------------------------------


def _inner_design(y: np.ndarray) -> np.ndarray:
    """Design matrix ``[1, y, sqrt(y²+1)]`` for the linear inner problem."""
    return np.column_stack([np.ones_like(y), y, np.sqrt(y * y + 1.0)])


def _solve_inner(
    y: np.ndarray,
    w_market: np.ndarray,
    weights: np.ndarray,
) -> tuple[float, float, float]:
    """Constrained weighted LS for ``(ã, d, c)`` at fixed (m, σ).

    Constraints (mapped from the brief-mandated b ≥ 0, |ρ| ≤ 1,
    a + b·σ·√(1 − ρ²) ≥ 0 via ã = a, c = b·σ, d = c·ρ):

        c ≥ 0,    c − d ≥ 0,    c + d ≥ 0,    ã + √(c² − d²) ≥ 0.

    Closed-form unconstrained → feasibility check → SLSQP polish if needed.
    """
    X = _inner_design(y)
    sqrt_w = np.sqrt(np.maximum(weights, 0.0))
    a_uc, _residuals, _rank, _sv = np.linalg.lstsq(
        X * sqrt_w[:, None], w_market * sqrt_w, rcond=None
    )
    a_hat, d, c = (float(a_uc[0]), float(a_uc[1]), float(a_uc[2]))

    if _inner_feasible(a_hat, d, c):
        return a_hat, d, c

    c0 = max(c, abs(d), _SIGMA_MIN)
    d0 = float(np.clip(d, -c0, c0))
    floor = -math.sqrt(max(0.0, c0 * c0 - d0 * d0))
    a0 = max(a_hat, floor)
    theta0 = np.array([a0, d0, c0], dtype=np.float64)

    def obj(theta: np.ndarray) -> float:
        r = X @ theta - w_market
        return float(np.sum(weights * r * r))

    def obj_grad(theta: np.ndarray) -> np.ndarray:
        r = X @ theta - w_market
        return 2.0 * X.T @ (weights * r)

    constraints = (
        {"type": "ineq", "fun": lambda t: t[2]},
        {"type": "ineq", "fun": lambda t: t[2] - t[1]},
        {"type": "ineq", "fun": lambda t: t[2] + t[1]},
        {
            "type": "ineq",
            "fun": lambda t: t[0] + math.sqrt(max(0.0, t[2] * t[2] - t[1] * t[1])),
        },
    )

    res = minimize(
        obj,
        theta0,
        jac=obj_grad,
        method="SLSQP",
        constraints=constraints,
        options={"maxiter": 50, "ftol": 1e-9},
    )
    if not res.success:
        logger.warning("SLSQP inner solve did not converge: %s", res.message)
    a_hat, d, c = (float(res.x[0]), float(res.x[1]), float(res.x[2]))
    c = max(c, 0.0)
    d = float(np.clip(d, -c, c))
    floor = -math.sqrt(max(0.0, c * c - d * d))
    a_hat = max(a_hat, floor)
    return a_hat, d, c


def _inner_feasible(a_hat: float, d: float, c: float) -> bool:
    if c < -1e-12 or abs(d) > c + 1e-12:
        return False
    return a_hat + math.sqrt(max(0.0, c * c - d * d)) >= -1e-12


def _huber_irls_factor(r: np.ndarray, delta: float) -> np.ndarray:
    """ρ_δ'(r) / r — the IRLS re-weighting factor for Huber.

    ρ_δ'(r) = r for |r| ≤ δ, δ·sign(r) for |r| > δ. The ratio is
    ``min(1, δ/|r|)`` with the convention 0/0 → 1.
    """
    abs_r = np.abs(r)
    # Use a safe denominator to avoid divide-by-zero warnings; result is
    # overwritten where r == 0.
    safe_abs = np.where(abs_r > 0.0, abs_r, 1.0)
    factor = np.where(abs_r > 0.0, np.minimum(1.0, delta / safe_abs), 1.0)
    return factor


def _solve_inner_irls_huber(
    y: np.ndarray,
    w_market: np.ndarray,
    base_weights: np.ndarray,
    delta: float,
    n_iters: int = _IRLS_N_ITERS,
) -> tuple[float, float, float]:
    """IRLS-Huber: ``n_iters`` calls to ``_solve_inner`` with re-weighted weights.

    Iter 0 uses base weights; subsequent iters multiply base weights by
    the Huber influence ρ_δ'(r)/r evaluated at the previous fit's residuals.
    """
    current_weights = base_weights.copy()
    a_hat, d, c = _solve_inner(y, w_market, current_weights)
    for _ in range(max(0, n_iters - 1)):
        w_hat = a_hat + d * y + c * np.sqrt(y * y + 1.0)
        r = w_hat - w_market
        factor = _huber_irls_factor(r, delta)
        current_weights = base_weights * factor
        a_hat, d, c = _solve_inner(y, w_market, current_weights)
    return a_hat, d, c


def _huber_loss(r: np.ndarray, delta: float, base_weights: np.ndarray) -> float:
    abs_r = np.abs(r)
    quad = 0.5 * r * r
    lin = delta * (abs_r - 0.5 * delta)
    rho = np.where(abs_r <= delta, quad, lin)
    return float(np.sum(base_weights * rho))


def _outer_loss(
    ms: np.ndarray,
    k: np.ndarray,
    w_market: np.ndarray,
    base_weights: np.ndarray,
    delta: float,
) -> float:
    m, sigma = float(ms[0]), float(ms[1])
    sigma = max(sigma, _SIGMA_MIN)
    y = (k - m) / sigma
    a_hat, d, c = _solve_inner_irls_huber(y, w_market, base_weights, delta)
    w_hat = a_hat + d * y + c * np.sqrt(y * y + 1.0)
    r = w_hat - w_market
    return _huber_loss(r, delta, base_weights)


# ---------------------------------------------------------------------------
# Calibrator.
# ---------------------------------------------------------------------------


def _adaptive_delta(
    w_market: np.ndarray,
    half_spread_w_arr: np.ndarray | None,
) -> float:
    """Adaptive Huber threshold in w-units (ADR 0006 §"Huber threshold")."""
    median_w = float(np.median(np.abs(w_market))) if w_market.size > 0 else 0.0
    floor_model = _DELTA_W_FLOOR_FRAC * median_w
    if half_spread_w_arr is None or half_spread_w_arr.size == 0:
        floor_spread = 0.0
    else:
        finite = np.isfinite(half_spread_w_arr) & (half_spread_w_arr > 0.0)
        if finite.any():
            floor_spread = _DELTA_HSPREAD_FRAC * float(np.median(half_spread_w_arr[finite]))
        else:
            floor_spread = 0.0
    delta = max(floor_model, floor_spread)
    # Strictly positive — a zero δ would collapse Huber to L1, which is
    # not the ADR-0006 specification.
    return max(delta, 1e-12)


def calibrate_svi_qe(
    k: np.ndarray,
    w_market: np.ndarray,
    weights: np.ndarray,
    *,
    half_spread_IV: np.ndarray | None = None,
    T: float | None = None,
    spread_wide_mask: np.ndarray | None = None,
) -> tuple[SviParams, dict[str, Any]]:
    """Zeliade-QE raw SVI calibration with ADR-0006 vega-spread Huber loss.

    Inputs:
      - ``k``:        log-moneyness, shape ``(n,)``.
      - ``w_market``: market total variance ``σ²·T``, shape ``(n,)``.
      - ``weights``:  ADR-0006 *vega in w-units* (``T · vega_IV``).
                      Relative scale only; mean-1 normalisation is applied.
      - ``half_spread_IV`` (keyword): IV-half-spread per quote. If ``None``,
        all quotes are treated as spread-missing → fallback A (vega-only).
        When provided, ``T`` must also be provided so the IV→w conversion
        can be performed via ``half_spread_w``.
      - ``T`` (keyword): tenor in years; required iff ``half_spread_IV``
        is not ``None``.
      - ``spread_wide_mask`` (keyword): optional boolean mask of quotes
        whose ``(ask−bid)/mid > 0.5`` (per ADR 0006 fallback A). Defaults
        to no wide spreads.

    Returns ``(SviParams, aux)`` where ``aux`` carries the ADR-0006
    diagnostic dataframe-columns (weighting source/reason per quote,
    clip-active fraction, δ used, IRLS iter count).
    """
    k_arr = np.asarray(k, dtype=np.float64)
    w_arr = np.asarray(w_market, dtype=np.float64)
    weight_in = np.asarray(weights, dtype=np.float64)
    if k_arr.shape != w_arr.shape or k_arr.shape != weight_in.shape:
        raise ValueError(
            f"k, w_market, weights must share shape; got "
            f"{k_arr.shape}, {w_arr.shape}, {weight_in.shape}"
        )
    if k_arr.size < 5:
        raise ValueError(f"need ≥ 5 strikes to identify 5 SVI parameters; got {k_arr.size}")

    # Convert half_spread_IV → half_spread_w via the chain rule.
    if half_spread_IV is not None:
        if T is None:
            raise ValueError("T (tenor) must be provided when half_spread_IV is given")
        half_spread_IV_arr = np.asarray(half_spread_IV, dtype=np.float64)
        if half_spread_IV_arr.shape != k_arr.shape:
            raise ValueError(
                f"half_spread_IV must share shape with k; got "
                f"{half_spread_IV_arr.shape} vs {k_arr.shape}"
            )
        sigma_hat_arr = np.sqrt(np.maximum(w_arr, 0.0) / max(T, 1e-12))
        half_spread_w_arr: np.ndarray | None = half_spread_w(half_spread_IV_arr, sigma_hat_arr, T)
    else:
        half_spread_w_arr = None

    base_weights, source_codes, reason_codes, clip_frac = _build_weights(
        weight_in, half_spread_w_arr, spread_wide_mask
    )
    delta = _adaptive_delta(w_arr, half_spread_w_arr)

    span = float(k_arr.max() - k_arr.min())
    span = max(span, 1e-3)
    m_seed = float(k_arr[int(np.argmin(w_arr))])
    sigma_seed = max(span / 4.0, _SIGMA_MIN * 10)

    # Multistart seed grid. ADR 0003 §"Calibration mechanics" prescribes a
    # 7-seed structured grid (heuristic + QE-split + JW perturbations); we
    # follow that pattern. Slice E2 adds two large-σ seeds (sigma_seed × 5
    # and × 10) to escape the σ → σ_min collapse basin observed on the
    # 2025-03-31 / 2025-04-17 slices of SPX 2024-12-31 — the IRLS-Huber
    # landscape on those slices has a deep V-shape pseudo-minimum at
    # σ ≈ σ_min that the smaller seeds get sucked into. The extra seeds
    # cost ~1s per slice and recover the body fit cleanly.
    seeds: list[tuple[float, float]] = [
        (m_seed, sigma_seed),
        (m_seed, sigma_seed / 3.0),
        (m_seed, sigma_seed * 3.0),
        (m_seed, sigma_seed * 5.0),
        (m_seed, sigma_seed * 10.0),
        (0.0, sigma_seed),
        (float(k_arr.mean()), sigma_seed),
        (m_seed - 0.5 * span, sigma_seed),
        (m_seed + 0.5 * span, sigma_seed),
    ]

    # Track best seed two ways: globally and restricted to non-σ-pegged
    # iterates. The Huber-loss landscape on extreme-asymmetry slices can
    # have a degenerate minimum at σ → σ_min where the SVI form collapses
    # to a V-shape ([ADR 0003 §"SSVI seed-quality guard"](
    # ../../../docs/adr/0003_fitting_strategy.md)). Prefer the non-pegged
    # solution when one exists; only fall back to the pegged iterate if
    # *every* seed converged below the σ_min × 1.02 threshold.
    sigma_peg_thresh = 1.02 * _SIGMA_MIN
    # Upper-σ sanity guard. Nelder-Mead is unconstrained, so it can wander
    # to σ ≫ data span — in which case SVI degenerates to ``a + b·ρ·(k-m)
    # + b·σ`` (a constant + linear-in-k) and the fit becomes meaningless.
    # Empirically on SPX 2024-12-31 the 2025-04-17 slice converges to
    # ``σ = 10`` (the global cap) on one seed; without this guard that
    # seed wins on Huber loss but body_rmse > 40 vol-fraction.
    # 3× the strike-span is a generous cap: typical raw SVI σ on SPX is
    # 0.1–0.3, span is 0.5–0.8 ⇒ cap 1.5–2.4, well above any real fit.
    sigma_cap_unreasonable = 3.0 * span
    best_x: np.ndarray | None = None
    best_loss = math.inf
    best_x_clean: np.ndarray | None = None
    best_loss_clean = math.inf
    convergence_failures = 0
    for seed in seeds:
        res = minimize(
            _outer_loss,
            x0=np.array(seed, dtype=np.float64),
            args=(k_arr, w_arr, base_weights, delta),
            method="Nelder-Mead",
            options={
                "xatol": 1e-6,
                "fatol": 1e-12,
                "maxiter": 600,
                "adaptive": True,
            },
        )
        if not res.success:
            convergence_failures += 1
        if res.fun < best_loss:
            best_loss = float(res.fun)
            best_x = res.x
        clean = (
            res.x[1] > sigma_peg_thresh
            and res.x[1] < sigma_cap_unreasonable
            and math.isfinite(res.fun)
        )
        if clean and res.fun < best_loss_clean:
            best_loss_clean = float(res.fun)
            best_x_clean = res.x

    if best_x_clean is not None:
        best_x = best_x_clean
        best_loss = best_loss_clean
        seed_quality = "ok"
    else:
        seed_quality = "all_pegged_or_unreasonable"
        logger.warning(
            "all %d seeds converged outside σ ∈ (%.3e, %.3e); returning best-loss iterate",
            len(seeds),
            sigma_peg_thresh,
            sigma_cap_unreasonable,
        )

    if best_x is None or not math.isfinite(best_loss):
        raise RuntimeError(
            f"outer Nelder–Mead failed on all {len(seeds)} seeds (best_loss={best_loss})"
        )
    if convergence_failures == len(seeds):
        logger.warning(
            "outer Nelder–Mead did not flag success on any of %d seeds; "
            "best_loss=%.3e (returning best iterate)",
            len(seeds),
            best_loss,
        )
    m_fit = float(best_x[0])
    sigma_fit = float(np.clip(best_x[1], _SIGMA_MIN, _SIGMA_MAX))

    y = (k_arr - m_fit) / sigma_fit
    a_hat, d, c = _solve_inner_irls_huber(y, w_arr, base_weights, delta)
    a = a_hat
    b = c / sigma_fit
    rho = float(np.clip(d / c, -_RHO_CLIP, _RHO_CLIP)) if c > 1e-12 else 0.0

    sources = np.array(["vega_spread", "vega", "uniform"], dtype=object)[source_codes]
    reasons = np.array(["ok", "spread_missing", "spread_wide", "vega_below_floor"], dtype=object)[
        reason_codes
    ]
    aux: dict[str, Any] = {
        "weighting_source": sources,
        "fallback_reason": reasons,
        "clip_active_frac": clip_frac,
        "delta_used": float(delta),
        "n_irls_iters": _IRLS_N_ITERS,
        "base_weights": base_weights,
        "seed_quality": seed_quality,
    }
    return SviParams(a=a, b=b, rho=rho, m=m_fit, sigma=sigma_fit), aux


# ---------------------------------------------------------------------------
# Diagnostics + CLI.
# ---------------------------------------------------------------------------


def _rmse_vol_points(
    k: np.ndarray,
    sig_market: np.ndarray,
    T: float,
    params: SviParams,
    *,
    body_mask: np.ndarray | None = None,
) -> float:
    """RMSE in σ-fraction (0.005 = 0.5 vol points) on ``body_mask`` strikes."""
    w_model = svi_w(k, params)
    sig_model = np.sqrt(np.maximum(w_model, 0.0) / T)
    diff = sig_model - sig_market
    if body_mask is not None:
        diff = diff[body_mask]
    return float(np.sqrt(np.mean(diff * diff)))


def _default_out_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "processed"


def _pick_expiry(df: pd.DataFrame, expiry: date | None, min_strikes: int = 20) -> pd.Timestamp:
    counts = df.groupby("expiration").size()
    if expiry is not None:
        ts = pd.Timestamp(expiry)
        if ts not in counts.index:
            raise SystemExit(f"expiry {ts.date()} not present in chain")
        if counts[ts] < min_strikes:
            raise SystemExit(f"expiry {ts.date()} has {counts[ts]} < {min_strikes} strikes")
        return ts
    eligible = counts[counts >= min_strikes]
    if eligible.empty:
        raise SystemExit(f"no expiry has ≥ {min_strikes} strikes in chain")
    sub = df.loc[df["expiration"].isin(eligible.index), ["expiration", "T"]]
    return sub.sort_values("T").iloc[0]["expiration"]


def _adr0006_filter(slice_df: pd.DataFrame, tick: float = _TICK) -> pd.DataFrame:
    """ADR-0006 §"Spread / quote filters" pre-fit gate (Slice E1 extended).

    Drops:
      - bid ≤ 0 (zero-bid noise);
      - (ask − bid)/mid > 0.5 (informational-only wide spreads);
      - volume == 0 AND open_interest == 0 (dead contract);
      - mid < intrinsic + 1 tick (call: max(F−K,0); put: max(K−F,0));
      - mid > F + 1 tick (forward used as proxy for spot, per ADR 0006).
    """
    mid = slice_df["mid"]
    # Guard against mid == 0 (bid=ask=0 edge case) — the bid>0 filter below
    # would drop those rows, but the division would emit a numpy warning
    # and produce NaN/inf in the intermediate Series.
    safe_mid = mid.where(mid > 0, np.nan)
    spread_rel = (slice_df["ask"] - slice_df["bid"]) / safe_mid
    is_call = slice_df["option_type"].str[:1].str.upper() == "C"
    F = slice_df["forward"]
    K = slice_df["strike"]
    intrinsic = np.where(is_call, np.maximum(F - K, 0.0), np.maximum(K - F, 0.0))
    keep = (
        (slice_df["bid"] > 0)
        & (spread_rel <= 0.5)
        & ~((slice_df["volume"] == 0) & (slice_df["open_interest"] == 0))
        & (mid >= intrinsic + tick)
        & (mid <= F + tick)
    )
    return slice_df.loc[keep].copy()


def _slice_half_spread_iv(slice_df: pd.DataFrame) -> np.ndarray:
    """Compute IV half-spread per quote via independent BS inversion of bid/ask.

    Returns ``NaN`` for quotes where either bid or ask is outside the
    BS no-arb band — the caller (calibrator) maps NaN → "spread missing"
    via the fallback chain.
    """
    from volsurface.pricing.black_scholes import bs_implied_vol  # local import to keep CLI light

    n = len(slice_df)
    out = np.full(n, np.nan, dtype=np.float64)
    F_arr = slice_df["forward"].to_numpy()
    K_arr = slice_df["strike"].to_numpy()
    T_arr = slice_df["T"].to_numpy()
    D_arr = slice_df["discount"].to_numpy()
    bid_arr = slice_df["bid"].to_numpy()
    ask_arr = slice_df["ask"].to_numpy()
    opt_arr = slice_df["option_type"].to_numpy()
    for i in range(n):
        try:
            iv_bid = bs_implied_vol(
                float(bid_arr[i]),
                float(F_arr[i]),
                float(K_arr[i]),
                float(T_arr[i]),
                str(opt_arr[i]),
                float(D_arr[i]),
            )
            iv_ask = bs_implied_vol(
                float(ask_arr[i]),
                float(F_arr[i]),
                float(K_arr[i]),
                float(T_arr[i]),
                str(opt_arr[i]),
                float(D_arr[i]),
            )
        except ValueError:
            continue
        if math.isfinite(iv_bid) and math.isfinite(iv_ask) and iv_ask > iv_bid:
            out[i] = 0.5 * (iv_ask - iv_bid)
    return out


def main(argv: list[str] | None = None) -> int:
    """CLI: ``python -m volsurface.fit.svi_raw --in <parquet> [--expiry YYYY-MM-DD]``.

    Reads the chain-IV parquet, picks the requested expiry, runs the
    ADR-0006-spec calibrator (vega-spread Huber in w-units), and writes
    ``data/processed/svi_params_<quote_date>_<expiry>.parquet``.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Slice E1: raw SVI per-slice calibration with ADR-0006 vega-spread "
            "Huber loss on a chain-IV parquet."
        )
    )
    parser.add_argument("--in", dest="in_path", type=Path, required=True, help="Input parquet.")
    parser.add_argument(
        "--expiry",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        default=None,
        help="Expiry date (YYYY-MM-DD). Defaults to the shortest with ≥ 20 strikes.",
    )
    parser.add_argument(
        "--out", type=Path, default=None, help="Output directory. Default: <repo>/data/processed."
    )
    args = parser.parse_args(argv)

    chain_df = pd.read_parquet(args.in_path)
    expiry_ts = _pick_expiry(chain_df, args.expiry)
    raw_slice = chain_df.loc[chain_df["expiration"] == expiry_ts].copy()
    slice_df = _adr0006_filter(raw_slice)

    F = float(slice_df["forward"].iloc[0])
    T = float(slice_df["T"].iloc[0])
    D = float(slice_df["discount"].iloc[0])
    sig_market = slice_df["iv"].to_numpy()
    K = slice_df["strike"].to_numpy()
    k = np.log(K / F)
    w_market = sig_market * sig_market * T

    vega_w_arr = vega_w(F, K, T, sig_market, D)
    half_spread_iv = _slice_half_spread_iv(slice_df)

    fit, aux = calibrate_svi_qe(
        k,
        w_market,
        vega_w_arr,
        half_spread_IV=half_spread_iv,
        T=T,
    )

    body_mask = np.abs(k) < 0.5
    rmse_body = _rmse_vol_points(k, sig_market, T, fit, body_mask=body_mask)
    rmse_all = _rmse_vol_points(k, sig_market, T, fit)
    quote_date = pd.Timestamp(slice_df["quote_date"].iloc[0]).date()
    expiry_date = pd.Timestamp(expiry_ts).date()

    sources = aux["weighting_source"]
    source_counts = {s: int(np.sum(sources == s)) for s in ("vega_spread", "vega", "uniform")}

    out_row = {
        **asdict(fit),
        "n_strikes": int(len(slice_df)),
        "n_strikes_raw": int(len(raw_slice)),
        "n_body_strikes": int(body_mask.sum()),
        "rmse_vol": float(rmse_body),
        "rmse_vol_all": float(rmse_all),
        "T": T,
        "forward": F,
        "discount": D,
        "expiry": expiry_date,
        "quote_date": quote_date,
        "delta_used": float(aux["delta_used"]),
        "clip_active_frac": float(aux["clip_active_frac"]),
        "n_irls_iters": int(aux["n_irls_iters"]),
        "n_src_vega_spread": source_counts["vega_spread"],
        "n_src_vega": source_counts["vega"],
        "n_src_uniform": source_counts["uniform"],
    }
    out_df = pd.DataFrame([out_row])

    out_dir = args.out if args.out is not None else _default_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"svi_params_{quote_date.isoformat()}_{expiry_date.isoformat()}.parquet"
    out_df.to_parquet(out_path, index=False)

    print(
        f"[svi_raw] expiry={expiry_date} T={T:.6f} "
        f"n_kept={len(slice_df)}/{len(raw_slice)} (ADR-0006 filter) → {out_path}",
        file=sys.stderr,
    )
    print(
        f"a={fit.a:+.6f}  b={fit.b:.6f}  rho={fit.rho:+.6f}  m={fit.m:+.6f}  sigma={fit.sigma:.6f}"
    )
    print(
        f"RMSE body (|k|<0.5, n={int(body_mask.sum())}): "
        f"{rmse_body:.6f}  ({rmse_body * 100:.3f} vol points)"
    )
    print(f"RMSE all  (n={len(slice_df)}): {rmse_all:.6f}  ({rmse_all * 100:.3f} vol points)")
    print(
        f"δ_used={aux['delta_used']:.3e}  clip_frac={aux['clip_active_frac']:.3f}  "
        f"sources: vega_spread={source_counts['vega_spread']} "
        f"vega={source_counts['vega']} uniform={source_counts['uniform']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
