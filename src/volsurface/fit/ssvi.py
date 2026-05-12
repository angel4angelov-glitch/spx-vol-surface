"""SSVI surface calibration (Gatheral–Jacquier 2014, power-law shape).

Slice F1 (Week 5 / Phase 1). Fits three global parameters ``(ρ, η, γ)`` of
the power-law SSVI surface

    w(k, T) = (θ_T / 2) · ( 1 + ρ·φ(θ_T)·k + sqrt((φ(θ_T)·k + ρ)² + (1 − ρ²)) )

with shape function ([ADR 0003 §"Calibration mechanics"](
../../../docs/adr/0003_fitting_strategy.md))

    φ(θ) = η / (θ^γ · (1 + θ)^(1 − γ)).

The ATM total variance vector ``θ_T`` is seeded from the Slice E2 per-slice
raw-SVI fits' ATM value ``a + b·(ρ·(0 − m) + √(m² + σ²))``, gated for
σ-pegging per the ADR-0003 seed-quality guard, then isotonically
monotonised (PAV) so the Gatheral–Jacquier Theorem 4.1 necessary condition
``∂_T θ_T ≥ 0`` is satisfied by construction.

The three free parameters are fit by L-BFGS-B on the unconstrained
reparametrisation ``(z_ρ, z_η, z_γ)`` with

    ρ = tanh(z_ρ),    η = softplus(z_η),    γ = sigmoid(z_γ),

against a vega-spread-weighted L2 loss on ``w``-residuals across every
chain quote in the [ADR 0004](../../../docs/adr/0004_pca_grid.md) PCA
grid range ``T ∈ [30/365, 730/365]``. ``θ_T`` is held fixed at the
isotonised seed — the joint (θ, ρ, η, γ) fit is the F1 stretch goal.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Final

import numpy as np
import pandas as pd
from scipy.optimize import minimize

from volsurface.fit.svi_raw import (
    _SIGMA_MIN,
    SviParams,
    _adr0006_filter,
    _build_weights,
    half_spread_w,
    svi_w,
    vega_w,
)
from volsurface.pricing.black_scholes import bs_implied_vol

logger = logging.getLogger(__name__)

# Theorem 4.1 sufficient condition for the power-law φ — see ADR 0003.
_CALENDAR_ARB_BOUND: Final[float] = 2.0

# Re-export the σ-min floor as SIGMA_MIN_FROM_E1 so callers / tests can
# reference the single source of truth.
SIGMA_MIN_FROM_E1: Final[float] = _SIGMA_MIN

# ADR-0003 seed-quality guard threshold: σ ≤ this factor × σ_min ⇒ unreliable.
_SIGMA_PEG_FACTOR: Final[float] = 1.02

# ADR-0004 PCA grid range — chain quotes outside this band are not used
# in the SSVI loss.
_PCA_T_MIN_YEARS: Final[float] = 30.0 / 365.0
_PCA_T_MAX_YEARS: Final[float] = 730.0 / 365.0


# ---------------------------------------------------------------------------
# Parameter dataclass.
# ---------------------------------------------------------------------------


@dataclass(frozen=True, eq=False)
class SsviParams:
    """Power-law SSVI surface parameters (Gatheral–Jacquier 2014).

    ``theta`` and ``theta_quality`` are keyed by *expiry date*; conversion
    to a year-fraction term-structure uses ``quote_date``.
    """

    rho: float
    eta: float
    gamma: float
    theta: dict[date, float]
    theta_quality: dict[date, str]
    quote_date: date

    def theta_arrays(self) -> tuple[np.ndarray, np.ndarray]:
        """``(T_sorted, θ_sorted)`` derived from ``theta`` and ``quote_date``."""
        sorted_dates = sorted(self.theta.keys())
        Ts = np.array([(d - self.quote_date).days / 365.0 for d in sorted_dates], dtype=np.float64)
        thetas = np.array([self.theta[d] for d in sorted_dates], dtype=np.float64)
        return Ts, thetas


# ---------------------------------------------------------------------------
# Reparametrisations (ADR 0003 §"Calibration mechanics").
# ---------------------------------------------------------------------------


def _softplus(z: float) -> float:
    """Numerically stable softplus — strictly positive output for any finite z."""
    if z > 30.0:
        return float(z)
    return float(np.log1p(np.exp(z)))


def _inv_softplus(eta: float) -> float:
    """Inverse of softplus, used to seed L-BFGS-B from a η-space initial guess."""
    if eta <= 0.0:
        raise ValueError(f"softplus inverse requires eta > 0; got {eta}")
    if eta > 30.0:
        return float(eta)
    return float(np.log(np.expm1(eta)))


def _sigmoid(z: float) -> float:
    return float(1.0 / (1.0 + np.exp(-z)))


def _inv_sigmoid(p: float) -> float:
    if not (0.0 < p < 1.0):
        raise ValueError(f"sigmoid inverse requires p ∈ (0, 1); got {p}")
    return float(np.log(p / (1.0 - p)))


def _unpack_z(z: np.ndarray) -> tuple[float, float, float]:
    """``(z_rho, z_eta, z_gamma)`` → ``(rho, eta, gamma)`` in their natural ranges."""
    return math.tanh(float(z[0])), _softplus(float(z[1])), _sigmoid(float(z[2]))


# ---------------------------------------------------------------------------
# Closed-form SSVI evaluation.
# ---------------------------------------------------------------------------


def ssvi_phi(theta: np.ndarray | float, eta: float, gamma: float) -> np.ndarray:
    """Power-law shape function ``φ(θ) = η / (θ^γ · (1 + θ)^(1 − γ))``.

    Strictly decreasing in θ for any η > 0, γ ∈ (0, 1). At γ = 0 it
    becomes ``η/θ`` (Gatheral–Jacquier eq. 4.5 boundary); at γ = 1 it
    becomes ``η/(1+θ)``.
    """
    theta_arr = np.asarray(theta, dtype=np.float64)
    return eta / (np.power(theta_arr, gamma) * np.power(1.0 + theta_arr, 1.0 - gamma))


def _ssvi_w_kernel(
    k: np.ndarray, theta_T: np.ndarray | float, rho: float, eta: float, gamma: float
) -> np.ndarray:
    """Vectorised SSVI total-variance kernel.

    Both ``k`` and ``theta_T`` may be scalars or arrays of compatible shape.
    """
    k_arr = np.asarray(k, dtype=np.float64)
    theta_arr = np.asarray(theta_T, dtype=np.float64)
    phi = ssvi_phi(theta_arr, eta, gamma)
    bracket = phi * k_arr + rho
    return (
        0.5 * theta_arr * (1.0 + rho * phi * k_arr + np.sqrt(bracket * bracket + (1.0 - rho * rho)))
    )


def ssvi_w(
    k: np.ndarray,
    T: float | np.ndarray,
    params: SsviParams,
    *,
    theta_T: float | np.ndarray | None = None,
) -> np.ndarray:
    """Total variance ``w(k, T)`` under the calibrated SSVI surface.

    For consistency with the calibrated maturities, ``theta_T`` may be
    supplied directly (preferred path). Otherwise θ is linearly
    interpolated against the sorted ``(T, θ)`` arrays carried by
    ``params``; outside the calibrated tenor range the nearest endpoint
    value is held constant.
    """
    if theta_T is None:
        T_sorted, theta_sorted = params.theta_arrays()
        if T_sorted.size == 0:
            raise ValueError("SsviParams.theta is empty — cannot interpolate θ_T")
        theta_T = np.interp(np.asarray(T, dtype=np.float64), T_sorted, theta_sorted)
    return _ssvi_w_kernel(k, theta_T, params.rho, params.eta, params.gamma)


# ---------------------------------------------------------------------------
# Isotonic regression (PAV, hand-rolled).
# ---------------------------------------------------------------------------


def _isotonic_pav(x_sorted: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Pool-Adjacent-Violators isotonic regression on ``y(x_sorted)``.

    ``x_sorted`` is unused in the merge logic (kept for API symmetry with
    sklearn.isotonic.IsotonicRegression's increasing case); the routine
    assumes ``x_sorted`` is strictly increasing — the only role of x here
    is to confirm caller intent.
    """
    if x_sorted.size != y.size:
        raise ValueError(f"x and y must share length; got {x_sorted.size}, {y.size}")
    n = y.size
    if n == 0:
        return y.copy()

    # Each pool: (sum, count). PAV scans left-to-right, merging an out-of-order
    # tail until the resulting average is ≤ the next incoming value.
    pool_sum: list[float] = []
    pool_count: list[int] = []
    for yi in y:
        pool_sum.append(float(yi))
        pool_count.append(1)
        # Collapse violators behind us.
        while len(pool_sum) >= 2 and (
            pool_sum[-2] / pool_count[-2] > pool_sum[-1] / pool_count[-1]
        ):
            pool_sum[-2] += pool_sum[-1]
            pool_count[-2] += pool_count[-1]
            pool_sum.pop()
            pool_count.pop()

    out = np.empty(n, dtype=np.float64)
    idx = 0
    for s, c in zip(pool_sum, pool_count, strict=True):
        avg = s / c
        out[idx : idx + c] = avg
        idx += c
    return out


# ---------------------------------------------------------------------------
# Seed θ_T from per-slice raw SVI fits + seed-quality guard.
# ---------------------------------------------------------------------------


def _ssvi_seed_atm_total_var(row: pd.Series) -> float:
    """``θ_T = w_svi(k=0) = a + b·(−ρ·m + √(m² + σ²))``."""
    a = float(row["a"])
    b = float(row["b"])
    rho = float(row["rho"])
    m = float(row["m"])
    sigma = float(row["sigma"])
    return a + b * (-rho * m + math.sqrt(m * m + sigma * sigma))


def _is_pegged(row: pd.Series) -> bool:
    if "sigma_pegged" in row.index:
        return bool(row["sigma_pegged"])
    return bool(float(row["sigma"]) <= _SIGMA_PEG_FACTOR * SIGMA_MIN_FROM_E1)


def _seed_theta_from_slices(
    per_slice_df: pd.DataFrame,
) -> tuple[dict[date, float], dict[date, str], np.ndarray, np.ndarray]:
    """Build θ_T per maturity with the ADR-0003 seed-quality guard applied.

    Returns ``(theta_dict, quality_dict, T_sorted, theta_iso)``:
      - ``theta_dict``  : maturity → guarded + isotonised θ
      - ``quality_dict``: maturity → "ok" | "unreliable"
      - ``T_sorted``    : sorted tenors (years)
      - ``theta_iso``   : isotonised θ vector aligned with ``T_sorted``
    """
    if "T" not in per_slice_df.columns or "expiry" not in per_slice_df.columns:
        raise ValueError("per_slice_df must carry 'T' and 'expiry' columns")
    sorted_slices = per_slice_df.sort_values("T").reset_index(drop=True)

    T_arr = sorted_slices["T"].to_numpy(dtype=np.float64)
    expiries = [
        d.date() if isinstance(d, pd.Timestamp) else d for d in sorted_slices["expiry"].tolist()
    ]

    # Raw θ seeds and reliability per slice.
    raw_theta = np.array(
        [_ssvi_seed_atm_total_var(sorted_slices.iloc[i]) for i in range(len(sorted_slices))]
    )
    reliable = np.array([not _is_pegged(sorted_slices.iloc[i]) for i in range(len(sorted_slices))])

    # Replace unreliable values by linear interpolation in T between the
    # nearest reliable tenors. Edge cases: if no reliable on one side,
    # use the nearest reliable value (constant extrapolation).
    guarded_theta = raw_theta.copy()
    rel_idx = np.flatnonzero(reliable)
    if rel_idx.size == 0:
        logger.warning("every per-slice θ-seed flagged unreliable; using raw values as-is")
    else:
        for i in np.flatnonzero(~reliable):
            # Find nearest reliable indices on each side.
            left_candidates = rel_idx[rel_idx < i]
            right_candidates = rel_idx[rel_idx > i]
            if left_candidates.size > 0 and right_candidates.size > 0:
                left = int(left_candidates.max())
                right = int(right_candidates.min())
                t_l, t_r = T_arr[left], T_arr[right]
                theta_l, theta_r = guarded_theta[left], guarded_theta[right]
                # Linear interpolation in T.
                guarded_theta[i] = theta_l + (theta_r - theta_l) * ((T_arr[i] - t_l) / (t_r - t_l))
            elif left_candidates.size > 0:
                guarded_theta[i] = guarded_theta[int(left_candidates.max())]
            else:
                guarded_theta[i] = guarded_theta[int(right_candidates.min())]

    quality_dict: dict[date, str] = {
        exp: ("ok" if reliable[i] else "unreliable") for i, exp in enumerate(expiries)
    }

    # Isotonic monotonisation (PAV) — enforces ∂_T θ_T ≥ 0 (Theorem 4.1
    # necessary condition).
    theta_iso = _isotonic_pav(T_arr, guarded_theta)

    theta_dict: dict[date, float] = {exp: float(theta_iso[i]) for i, exp in enumerate(expiries)}
    return theta_dict, quality_dict, T_arr, theta_iso


# ---------------------------------------------------------------------------
# Per-quote feature extraction for the L-BFGS-B loss.
# ---------------------------------------------------------------------------


def _invert_bid_ask_iv(slice_df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Per-row independent BS inversion of bid and ask; NaN out of band."""
    n = len(slice_df)
    bid_iv = np.full(n, np.nan, dtype=np.float64)
    ask_iv = np.full(n, np.nan, dtype=np.float64)
    F_arr = slice_df["forward"].to_numpy()
    K_arr = slice_df["strike"].to_numpy()
    T_arr = slice_df["T"].to_numpy()
    D_arr = slice_df["discount"].to_numpy()
    bid_arr = slice_df["bid"].to_numpy()
    ask_arr = slice_df["ask"].to_numpy()
    opt_arr = slice_df["option_type"].to_numpy()
    for i in range(n):
        try:
            bid_iv[i] = bs_implied_vol(
                float(bid_arr[i]),
                float(F_arr[i]),
                float(K_arr[i]),
                float(T_arr[i]),
                str(opt_arr[i]),
                float(D_arr[i]),
            )
            ask_iv[i] = bs_implied_vol(
                float(ask_arr[i]),
                float(F_arr[i]),
                float(K_arr[i]),
                float(T_arr[i]),
                str(opt_arr[i]),
                float(D_arr[i]),
            )
        except ValueError:
            continue
    return bid_iv, ask_iv


def _assemble_loss_inputs(
    chain_iv_df: pd.DataFrame,
    theta_dict: dict[date, float],
    *,
    t_min_years: float,
    t_max_years: float,
) -> dict[str, Any]:
    """ADR-0006-filter the chain, restrict to expiries in ``theta_dict``,
    and return arrays (k, T, theta_T, w_market, weights) for the loss."""
    eligible_expiries = {pd.Timestamp(d) for d in theta_dict}
    chain = chain_iv_df.loc[chain_iv_df["expiration"].isin(eligible_expiries)].copy()
    chain = chain.loc[(chain["T"] >= t_min_years) & (chain["T"] <= t_max_years)].copy()

    if len(chain) == 0:
        return {
            "k": np.zeros(0),
            "T": np.zeros(0),
            "theta_T": np.zeros(0),
            "w_market": np.zeros(0),
            "weights": np.zeros(0),
            "weighting_source_counts": {"vega_spread": 0, "vega": 0, "uniform": 0},
        }

    k_list: list[np.ndarray] = []
    T_list: list[np.ndarray] = []
    theta_list: list[np.ndarray] = []
    w_list: list[np.ndarray] = []
    vega_list: list[np.ndarray] = []
    half_spread_list: list[np.ndarray] = []
    wide_list: list[np.ndarray] = []
    expiry_list: list[np.ndarray] = []

    for _expiry, group in chain.groupby("expiration", sort=True):
        slice_df = _adr0006_filter(group)
        if len(slice_df) == 0:
            continue

        T = float(slice_df["T"].iloc[0])
        F = float(slice_df["forward"].iloc[0])
        D = float(slice_df["discount"].iloc[0])
        K_arr = slice_df["strike"].to_numpy()
        sig_market = slice_df["iv"].to_numpy()
        k_arr = np.log(K_arr / F)
        w_market = sig_market * sig_market * T
        theta_T = theta_dict[pd.Timestamp(slice_df["expiration"].iloc[0]).date()]

        vega_arr = vega_w(F, K_arr, T, sig_market, D)
        bid_iv, ask_iv = _invert_bid_ask_iv(slice_df)
        half_iv = np.where(
            np.isfinite(bid_iv) & np.isfinite(ask_iv) & (ask_iv > bid_iv),
            0.5 * (ask_iv - bid_iv),
            np.nan,
        )
        half_w = half_spread_w(np.where(np.isfinite(half_iv), half_iv, 0.0), sig_market, T)
        half_w = np.where(np.isfinite(half_iv), half_w, np.nan)

        expiry_d = pd.Timestamp(slice_df["expiration"].iloc[0]).date()
        k_list.append(k_arr)
        T_list.append(np.full(len(slice_df), T, dtype=np.float64))
        theta_list.append(np.full(len(slice_df), theta_T, dtype=np.float64))
        w_list.append(w_market)
        vega_list.append(vega_arr)
        half_spread_list.append(half_w)
        wide_list.append(np.zeros(len(slice_df), dtype=bool))
        expiry_list.append(np.full(len(slice_df), expiry_d, dtype=object))

    if not k_list:
        return {
            "k": np.zeros(0),
            "T": np.zeros(0),
            "theta_T": np.zeros(0),
            "w_market": np.zeros(0),
            "weights": np.zeros(0),
            "weighting_source_counts": {"vega_spread": 0, "vega": 0, "uniform": 0},
        }

    vega_arr_all = np.concatenate(vega_list)
    half_w_all = np.concatenate(half_spread_list)
    wide_all = np.concatenate(wide_list)
    weights, source_codes, _reason_codes, _clip = _build_weights(vega_arr_all, half_w_all, wide_all)

    sources_str = np.array(["vega_spread", "vega", "uniform"], dtype=object)[source_codes]
    source_counts = {s: int(np.sum(sources_str == s)) for s in ("vega_spread", "vega", "uniform")}

    return {
        "k": np.concatenate(k_list),
        "T": np.concatenate(T_list),
        "theta_T": np.concatenate(theta_list),
        "w_market": np.concatenate(w_list),
        "weights": weights,
        "expiry": np.concatenate(expiry_list),
        "weighting_source_counts": source_counts,
    }


# ---------------------------------------------------------------------------
# Loss + outer optimisation.
# ---------------------------------------------------------------------------


def _loss(z: np.ndarray, inputs: dict[str, np.ndarray]) -> float:
    rho, eta, gamma = _unpack_z(z)
    k = inputs["k"]
    theta_T = inputs["theta_T"]
    w_market = inputs["w_market"]
    weights = inputs["weights"]
    w_model = _ssvi_w_kernel(k, theta_T, rho, eta, gamma)
    r = w_model - w_market
    return float(np.sum(weights * r * r))


def calibrate_ssvi(
    per_slice_df: pd.DataFrame,
    chain_iv_df: pd.DataFrame,
    *,
    t_min_years: float = _PCA_T_MIN_YEARS,
    t_max_years: float = _PCA_T_MAX_YEARS,
) -> SsviParams:
    """Calibrate the power-law SSVI surface on one day.

    Steps (ADR 0003 §"Calibration mechanics"):
      1. Seed θ_T from per-slice raw SVI fits' ATM total variance.
      2. Apply the seed-quality guard: pegged slices → linear interp.
      3. Isotonic monotonisation of θ_T via PAV.
      4. Vega-spread L2 loss on w-residuals across all chain quotes with
         T ∈ [t_min_years, t_max_years] AND ADR-0006 filters passed.
      5. L-BFGS-B over the unconstrained reparametrisation.
    """
    if len(per_slice_df) == 0:
        raise ValueError("per_slice_df is empty — nothing to seed θ_T from")

    quote_dates = pd.to_datetime(per_slice_df["quote_date"]).dt.date.unique()
    if len(quote_dates) != 1:
        raise ValueError(f"per_slice_df must carry a single quote_date; got {sorted(quote_dates)}")
    quote_date = quote_dates[0]

    theta_dict, quality_dict, _T_sorted, _theta_iso = _seed_theta_from_slices(per_slice_df)

    inputs = _assemble_loss_inputs(
        chain_iv_df,
        theta_dict,
        t_min_years=t_min_years,
        t_max_years=t_max_years,
    )
    if inputs["k"].size < 10:
        raise ValueError(f"SSVI loss has too few quotes after filtering: {inputs['k'].size}")

    seeds = [
        (-0.7, 1.0, 0.5),
        (-0.5, 0.5, 0.5),
        (-0.3, 0.8, 0.3),
        (0.0, 1.0, 0.5),
        (-0.85, 1.5, 0.7),
    ]
    best_loss = math.inf
    best_z: np.ndarray | None = None
    for rho_seed, eta_seed, gamma_seed in seeds:
        z0 = np.array(
            [
                math.atanh(rho_seed),
                _inv_softplus(eta_seed),
                _inv_sigmoid(gamma_seed),
            ],
            dtype=np.float64,
        )
        res = minimize(
            _loss,
            x0=z0,
            args=(inputs,),
            method="L-BFGS-B",
            options={"maxiter": 500, "ftol": 1e-12, "gtol": 1e-10},
        )
        if res.fun < best_loss and math.isfinite(res.fun):
            best_loss = float(res.fun)
            best_z = res.x

    if best_z is None:
        raise RuntimeError("L-BFGS-B failed on every seed")

    rho, eta, gamma = _unpack_z(best_z)

    # Theorem 4.1 sufficient-condition guard — warn but do not reject.
    arb_metric = eta * (1.0 + abs(rho))
    if arb_metric > _CALENDAR_ARB_BOUND:
        logger.warning(
            "SSVI sufficient calendar-arb-free bound violated: "
            "η·(1+|ρ|) = %.4f > %.2f. Necessary monotone-θ condition is still "
            "enforced via PAV; surface may still be arb-free in practice.",
            arb_metric,
            _CALENDAR_ARB_BOUND,
        )

    return SsviParams(
        rho=rho,
        eta=eta,
        gamma=gamma,
        theta=theta_dict,
        theta_quality=quality_dict,
        quote_date=quote_date,
    )


# ---------------------------------------------------------------------------
# Diagnostic metrics — same body/wing partition as Slice E2 for direct compare.
# ---------------------------------------------------------------------------


def raw_svi_pooled_rmse(
    inputs: dict[str, Any],
    per_slice_df: pd.DataFrame,
    *,
    body_threshold: float = 0.10,
) -> dict[str, float]:
    """Vega-pooled raw-SVI body/wing RMSE on the same quotes the SSVI loss saw.

    Looks up ``(a, b, ρ, m, σ)`` per quote from ``per_slice_df`` (keyed by
    expiry), evaluates ``svi_w(k)``, converts to σ-fraction residuals, and
    pools vega-weighted with the same body/wing split as SSVI. This is the
    truly apples-to-apples comparison the brief asks for ("use raw SVI's
    E2 metrics for direct comparison").
    """
    if inputs["k"].size == 0:
        return {
            "pooled_body_rmse": float("nan"),
            "pooled_wing_rmse": float("nan"),
            "pooled_overall_rmse": float("nan"),
        }
    by_expiry: dict[date, SviParams] = {}
    for _, row in per_slice_df.iterrows():
        exp = row["expiry"]
        exp = exp.date() if isinstance(exp, pd.Timestamp) else exp
        by_expiry[exp] = SviParams(
            a=float(row["a"]),
            b=float(row["b"]),
            rho=float(row["rho"]),
            m=float(row["m"]),
            sigma=float(row["sigma"]),
        )

    k = inputs["k"]
    T = inputs["T"]
    w_market = inputs["w_market"]
    v = inputs["weights"]
    expiries = inputs["expiry"]

    w_model = np.empty_like(k)
    for i in range(k.size):
        params = by_expiry.get(expiries[i])
        if params is None:
            w_model[i] = np.nan
            continue
        w_model[i] = float(svi_w(np.array([k[i]]), params)[0])

    sig_model = np.sqrt(np.maximum(w_model, 0.0) / np.maximum(T, 1e-12))
    sig_market = np.sqrt(np.maximum(w_market, 0.0) / np.maximum(T, 1e-12))
    r_sigma = sig_model - sig_market

    body = np.abs(k) <= body_threshold
    wing = ~body
    finite = np.isfinite(r_sigma)

    def _rmse(mask: np.ndarray) -> float:
        m = mask & finite
        if not m.any():
            return float("nan")
        w_sum = float(np.sum(v[m]))
        if w_sum <= 0.0:
            return float("nan")
        return float(np.sqrt(np.sum(v[m] * r_sigma[m] ** 2) / w_sum))

    return {
        "pooled_body_rmse": _rmse(body),
        "pooled_wing_rmse": _rmse(wing),
        "pooled_overall_rmse": _rmse(np.ones_like(body, dtype=bool)),
    }


def pooled_w_residual_rmse(
    inputs: dict[str, Any],
    params: SsviParams,
    *,
    body_threshold: float = 0.10,
) -> dict[str, float]:
    """Pooled vega-weighted body/wing RMSE in σ-fraction on the loss inputs."""
    if inputs["k"].size == 0:
        return {
            "pooled_body_rmse": float("nan"),
            "pooled_wing_rmse": float("nan"),
            "pooled_overall_rmse": float("nan"),
        }
    k = inputs["k"]
    T = inputs["T"]
    theta_T = inputs["theta_T"]
    w_market = inputs["w_market"]

    w_model = _ssvi_w_kernel(k, theta_T, params.rho, params.eta, params.gamma)
    sig_model = np.sqrt(np.maximum(w_model, 0.0) / np.maximum(T, 1e-12))
    sig_market = np.sqrt(np.maximum(w_market, 0.0) / np.maximum(T, 1e-12))
    r_sigma = sig_model - sig_market

    body = np.abs(k) <= body_threshold
    wing = ~body
    # Vega-weighted aggregation matches Slice E2's pooled_metrics.
    v = inputs["weights"]

    def _rmse(mask: np.ndarray) -> float:
        if not mask.any():
            return float("nan")
        w_sum = float(np.sum(v[mask]))
        if w_sum <= 0.0:
            return float("nan")
        return float(np.sqrt(np.sum(v[mask] * r_sigma[mask] ** 2) / w_sum))

    return {
        "pooled_body_rmse": _rmse(body),
        "pooled_wing_rmse": _rmse(wing),
        "pooled_overall_rmse": _rmse(np.ones_like(body, dtype=bool)),
    }


# ---------------------------------------------------------------------------
# CLI.
# ---------------------------------------------------------------------------


def _default_out_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "processed"


def _serialise_theta(theta: dict[date, float]) -> str:
    return json.dumps({d.isoformat(): v for d, v in theta.items()})


def _serialise_quality(quality: dict[date, str]) -> str:
    return json.dumps({d.isoformat(): v for d, v in quality.items()})


def _comparison_table(
    ssvi_metrics: dict[str, float],
    raw_metrics: dict[str, float],
) -> str:
    """Build the comparison table: SSVI vs raw SVI, both vega-pooled on the
    same chain quotes (apples-to-apples per ADR 0003)."""
    lines = [
        "  metric                    SSVI         raw SVI (vega-pooled, same quotes)",
        f"  body RMSE (σ-fraction):  {ssvi_metrics['pooled_body_rmse']:.5f}    "
        f"{raw_metrics['pooled_body_rmse']:.5f}",
        f"  wing RMSE (σ-fraction):  {ssvi_metrics['pooled_wing_rmse']:.5f}    "
        f"{raw_metrics['pooled_wing_rmse']:.5f}",
        f"  overall RMSE          :  {ssvi_metrics['pooled_overall_rmse']:.5f}    "
        f"{raw_metrics['pooled_overall_rmse']:.5f}",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """CLI: ``python -m volsurface.fit.ssvi --in <chain> --per-slice <svi_day>``.

    Reads the chain-IV parquet and the Slice E2 svi_day parquet, calibrates
    SSVI, writes ``data/processed/ssvi_<date>.parquet`` (single row),
    prints params, θ vector, calendar-arb check, and a body/wing RMSE
    comparison vs raw SVI.
    """
    parser = argparse.ArgumentParser(
        description="Slice F1: power-law SSVI calibration on one day.",
    )
    parser.add_argument(
        "--in",
        dest="in_path",
        type=Path,
        required=True,
        help="Chain-IV (v2) parquet — same input as Slice E2.",
    )
    parser.add_argument(
        "--per-slice",
        dest="per_slice_path",
        type=Path,
        required=True,
        help="Slice E2 svi_day parquet (one row per calibrated expiry).",
    )
    parser.add_argument(
        "--out",
        dest="out_dir",
        type=Path,
        default=None,
        help="Output directory. Default: <repo>/data/processed.",
    )
    parser.add_argument(
        "--t-min",
        type=float,
        default=_PCA_T_MIN_YEARS,
        help="Lower tenor bound (years).",
    )
    parser.add_argument(
        "--t-max",
        type=float,
        default=_PCA_T_MAX_YEARS,
        help="Upper tenor bound (years).",
    )
    parser.add_argument(
        "--date",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        default=None,
        help="Override the quote-date label used in output filename.",
    )
    args = parser.parse_args(argv)

    chain = pd.read_parquet(args.in_path)
    per_slice = pd.read_parquet(args.per_slice_path)

    quote_date = (
        args.date
        if args.date is not None
        else (pd.Timestamp(per_slice["quote_date"].iloc[0]).date())
    )

    t0 = time.perf_counter()
    fit = calibrate_ssvi(per_slice, chain, t_min_years=args.t_min, t_max_years=args.t_max)
    fit_seconds = time.perf_counter() - t0

    inputs = _assemble_loss_inputs(chain, fit.theta, t_min_years=args.t_min, t_max_years=args.t_max)
    metrics = pooled_w_residual_rmse(inputs, fit)
    raw_metrics = raw_svi_pooled_rmse(inputs, per_slice)
    arb_metric = fit.eta * (1.0 + abs(fit.rho))

    out_dir = args.out_dir if args.out_dir is not None else _default_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"ssvi_{quote_date.isoformat()}.parquet"
    n_maturities = len(fit.theta)
    n_strikes_used = int(inputs["k"].size)
    out_row = {
        "rho": float(fit.rho),
        "eta": float(fit.eta),
        "gamma": float(fit.gamma),
        "calendar_arb_metric": float(arb_metric),
        "calendar_arb_ok": bool(arb_metric <= _CALENDAR_ARB_BOUND),
        "theta": _serialise_theta(fit.theta),
        "theta_quality": _serialise_quality(fit.theta_quality),
        "quote_date": quote_date,
        "n_maturities": n_maturities,
        "n_strikes_used": n_strikes_used,
        "fit_seconds": float(fit_seconds),
        "pooled_body_rmse": float(metrics["pooled_body_rmse"]),
        "pooled_wing_rmse": float(metrics["pooled_wing_rmse"]),
        "pooled_overall_rmse": float(metrics["pooled_overall_rmse"]),
        "raw_pooled_body_rmse": float(raw_metrics["pooled_body_rmse"]),
        "raw_pooled_wing_rmse": float(raw_metrics["pooled_wing_rmse"]),
        "raw_pooled_overall_rmse": float(raw_metrics["pooled_overall_rmse"]),
        "weighting_source_counts": json.dumps(inputs["weighting_source_counts"]),
    }
    pd.DataFrame([out_row]).to_parquet(out_path, index=False)

    print(
        f"[ssvi] wrote {out_path}\n"
        f"[ssvi] quote_date={quote_date}  n_maturities={n_maturities}  "
        f"n_strikes_used={n_strikes_used}",
        file=sys.stderr,
    )
    print(f"rho={fit.rho:+.6f}  eta={fit.eta:.6f}  gamma={fit.gamma:.6f}")
    print(
        f"η·(1+|ρ|) = {arb_metric:.4f}  "
        f"(Theorem-4.1 sufficient bound: ≤ {_CALENDAR_ARB_BOUND:.2f}  "
        f"⇒ {'PASS' if arb_metric <= _CALENDAR_ARB_BOUND else 'FAIL'})"
    )
    print(f"fit time: {fit_seconds:.2f} s")
    print(
        f"pooled body RMSE = {metrics['pooled_body_rmse']:.5f}  "
        f"wing RMSE = {metrics['pooled_wing_rmse']:.5f}  "
        f"overall RMSE = {metrics['pooled_overall_rmse']:.5f}  (σ-fraction)"
    )
    print("--- θ_T vector (sorted by T) ---")
    sorted_dates = sorted(fit.theta.keys())
    for d in sorted_dates:
        Tt = (d - fit.quote_date).days / 365.0
        flag = fit.theta_quality[d]
        print(f"  {d}  T={Tt:.4f}  θ={fit.theta[d]:.6f}  ({flag})")
    print("--- SSVI vs raw SVI (both vega-pooled on the same quotes) ---")
    print(_comparison_table(metrics, raw_metrics))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
