"""SSVI static no-arbitrage diagnostics (Slice F3).

Three independent measure-then-report checks on a calibrated power-law
SSVI surface, all derived in [research/ssvi_no_arb_math.md](
../../../research/ssvi_no_arb_math.md) (audited math reference for this
slice):

  Check 1 — Butterfly via Durrleman's g(k) (§3, §6) PLUS the Gatheral–
            Jacquier 2014 Theorem 4.2 (i)+(ii) closed-form cross-check
            (§5).
  Check 2 — Calendar arbitrage: empirical Δw(k) on consecutive T-pairs
            (§4.3), plus Theorem 4.1 metric η·(1+|ρ|) and θ-monotonicity.
  Check 3 — Lee wing asymptotes per T (§2, §3.3).

All k-derivatives use the analytical boxed formulas of §1.1, §1.2 — no
finite differences in production. The dense k-grid is fixed at 401 points
on [-0.60, +0.40] per the F3 brief.

θ_T at each grid maturity is linearly interpolated from the calibrated
SSVI fit's reliable θ subset (unreliable entries from the F1 seed-quality
guard are dropped). Outside the reliable range we extrapolate along the
last linear segment — without this, T_GRID's 730d point cannot be
evaluated for any F1 fit whose deepest reliable θ tenor falls short of
two years (e.g. the 2024-12-31 chain tops out at 1.964y). The
extrapolation is a small, documented relaxation of the surface_grid
"never extrapolate" gate; the eligibility gate remains in F2's hands.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final, TypedDict

import numpy as np
from scipy.interpolate import interp1d

from volsurface.fit.ssvi import SsviParams, _ssvi_w_kernel, ssvi_phi
from volsurface.fit.surface_grid import T_GRID_DAYS, _reliable_theta_arrays

# Dense k-grid for the butterfly + calendar empirical checks (math note §10).
_K_DENSE: Final[np.ndarray] = np.linspace(-0.60, 0.40, 401)

# Tolerance gates per math note §10 / no_arb_notes.md §6.2.
_BUTTERFLY_TOL: Final[float] = 1e-8
_CALENDAR_TOL: Final[float] = 1e-10

# Lee bound (Lee 2004) and the SSVI sufficient bounds (GJ14 Thm 4.1, 4.2).
_LEE_BOUND: Final[float] = 2.0
_THM_41_BOUND: Final[float] = 2.0
_THM_42_I_BOUND: Final[float] = 4.0
_THM_42_II_BOUND: Final[float] = 4.0


# ---------------------------------------------------------------------------
# Result dataclasses.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ButterflyResult:
    """Per-T butterfly diagnostic.

    ``min_g``, ``k_argmin``, ``frac_negative``, ``pass_flag`` come from the
    Durrleman g(k) sweep over the dense k-grid. The four curvature_* fields
    are the Gatheral–Jacquier 2014 Theorem 4.2 closed-form cross-check at
    the same θ_T — see math note §5 and §6.1.
    """

    T_days: int
    min_g: float
    k_argmin: float
    frac_negative: float
    pass_flag: bool
    curvature_metric_i: float
    curvature_metric_ii: float
    curvature_pass_i: bool
    curvature_pass_ii: bool


@dataclass(frozen=True)
class CalendarPairResult:
    """Per-consecutive-pair calendar-arb diagnostic on Δw(k)."""

    T_lower_days: int
    T_upper_days: int
    min_delta_w: float
    k_argmin: float
    pass_flag: bool


@dataclass(frozen=True)
class LeeResult:
    """Per-T Lee wing-slope diagnostic. ``b_*`` carry the (1±ρ)/2 factor
    already — do NOT multiply ``b_worst`` by ``(1+|ρ|)`` again."""

    T_days: int
    b_right: float
    b_left: float
    b_worst: float
    pass_right: bool
    pass_left: bool
    pass_worst: bool


# ---------------------------------------------------------------------------
# Closed-form derivatives (math note §1.1, §1.2 boxed formulas).
# ---------------------------------------------------------------------------


def ssvi_w_at_theta(
    k: np.ndarray, theta: float, rho: float, eta: float, gamma: float
) -> np.ndarray:
    """Total variance ``w(k)`` at a fixed ``θ`` and shape parameters.

    Thin wrapper around the SSVI kernel that accepts scalar θ — used by
    F3 to evaluate one slice at a time without constructing an
    ``SsviParams`` carrier.
    """
    return _ssvi_w_kernel(k, theta, rho, eta, gamma)


def ssvi_w_k(k: np.ndarray, theta: float, rho: float, eta: float, gamma: float) -> np.ndarray:
    """``w_k = (θ·φ/2) · [ρ + u/D]`` — math note §1.1 boxed formula."""
    k_arr = np.asarray(k, dtype=np.float64)
    phi = float(ssvi_phi(theta, eta, gamma))
    u = phi * k_arr + rho
    D = np.sqrt(u * u + (1.0 - rho * rho))
    return 0.5 * theta * phi * (rho + u / D)


def ssvi_w_kk(k: np.ndarray, theta: float, rho: float, eta: float, gamma: float) -> np.ndarray:
    """``w_kk = (θ·φ²/2) · (1 − ρ²) / D³`` — math note §1.2 boxed formula."""
    k_arr = np.asarray(k, dtype=np.float64)
    phi = float(ssvi_phi(theta, eta, gamma))
    u = phi * k_arr + rho
    D2 = u * u + (1.0 - rho * rho)
    D3 = np.power(D2, 1.5)
    return 0.5 * theta * phi * phi * (1.0 - rho * rho) / D3


def durrleman_g(k: np.ndarray, theta: float, rho: float, eta: float, gamma: float) -> np.ndarray:
    """Durrleman's ``g(k)`` (no_arb_notes.md §3, math note §6).

        g(k) = (1 − k·w_k / (2w))² − (w_k² / 4)·(1/w + 1/4) + w_kk / 2

    Butterfly-arbitrage-free on this slice ⇔ g(k) ≥ 0 everywhere.
    """
    k_arr = np.asarray(k, dtype=np.float64)
    w = ssvi_w_at_theta(k_arr, theta, rho, eta, gamma)
    w_k = ssvi_w_k(k_arr, theta, rho, eta, gamma)
    w_kk = ssvi_w_kk(k_arr, theta, rho, eta, gamma)
    term1 = (1.0 - k_arr * w_k / (2.0 * w)) ** 2
    term2 = -(w_k * w_k / 4.0) * (1.0 / w + 0.25)
    term3 = w_kk / 2.0
    return term1 + term2 + term3


# ---------------------------------------------------------------------------
# θ_T interpolator (linear, with extrapolation along the last segment).
# ---------------------------------------------------------------------------


def _theta_interpolator(params: SsviParams):
    """Build a θ(T) interpolator from the calibrated reliable subset."""
    T_arr, theta_arr = _reliable_theta_arrays(params)
    if T_arr.size == 0:
        raise ValueError("no reliable θ in SsviParams — F1 seed-quality guard flagged every slice")
    if T_arr.size == 1:
        sole_T = float(T_arr[0])
        sole_theta = float(theta_arr[0])

        def _single(T_query: float) -> float:
            return sole_theta if np.isclose(T_query, sole_T) else sole_theta

        return _single

    return interp1d(
        T_arr,
        theta_arr,
        kind="linear",
        bounds_error=False,
        fill_value="extrapolate",
    )


# ---------------------------------------------------------------------------
# Check 1 — Butterfly via Durrleman g(k) + Thm 4.2 cross-check.
# ---------------------------------------------------------------------------


def check_butterfly(
    ssvi_params: SsviParams,
    t_days_grid: tuple[int, ...] | None = None,
    k_dense: np.ndarray | None = None,
) -> list[ButterflyResult]:
    """Per-T butterfly diagnostic on the calibrated SSVI surface."""
    if t_days_grid is None:
        t_days_grid = T_GRID_DAYS
    if k_dense is None:
        k_dense = _K_DENSE

    rho, eta, gamma = ssvi_params.rho, ssvi_params.eta, ssvi_params.gamma
    theta_at = _theta_interpolator(ssvi_params)
    one_plus_abs_rho = 1.0 + abs(rho)

    results: list[ButterflyResult] = []
    for T_days in t_days_grid:
        T_year = T_days / 365.0
        theta_T = float(theta_at(T_year))

        g = durrleman_g(k_dense, theta_T, rho, eta, gamma)
        idx_min = int(np.argmin(g))
        min_g = float(g[idx_min])
        k_argmin = float(k_dense[idx_min])
        frac_negative = float(np.mean(g < 0.0))
        pass_flag = bool(min_g >= -_BUTTERFLY_TOL)

        phi = float(ssvi_phi(theta_T, eta, gamma))
        curv_i = theta_T * phi * one_plus_abs_rho
        curv_ii = theta_T * phi * phi * one_plus_abs_rho

        results.append(
            ButterflyResult(
                T_days=int(T_days),
                min_g=min_g,
                k_argmin=k_argmin,
                frac_negative=frac_negative,
                pass_flag=pass_flag,
                curvature_metric_i=float(curv_i),
                curvature_metric_ii=float(curv_ii),
                curvature_pass_i=bool(curv_i < _THM_42_I_BOUND),
                curvature_pass_ii=bool(curv_ii <= _THM_42_II_BOUND),
            )
        )
    return results


# ---------------------------------------------------------------------------
# Check 2 — Calendar arbitrage: empirical Δw + Thm 4.1 + θ monotonicity.
# ---------------------------------------------------------------------------


def check_calendar(
    ssvi_params: SsviParams,
    t_days_grid: tuple[int, ...] | None = None,
    k_dense: np.ndarray | None = None,
) -> tuple[list[CalendarPairResult], dict[str, float | bool]]:
    """Per-consecutive-pair calendar diagnostic + Thm 4.1 + θ-monotone meta."""
    if t_days_grid is None:
        t_days_grid = T_GRID_DAYS
    if k_dense is None:
        k_dense = _K_DENSE

    rho, eta, gamma = ssvi_params.rho, ssvi_params.eta, ssvi_params.gamma
    theta_at = _theta_interpolator(ssvi_params)

    sorted_t_days = sorted(int(t) for t in t_days_grid)
    pairs = list(zip(sorted_t_days[:-1], sorted_t_days[1:], strict=True))

    results: list[CalendarPairResult] = []
    for T_lo_d, T_hi_d in pairs:
        theta_lo = float(theta_at(T_lo_d / 365.0))
        theta_hi = float(theta_at(T_hi_d / 365.0))
        w_lo = ssvi_w_at_theta(k_dense, theta_lo, rho, eta, gamma)
        w_hi = ssvi_w_at_theta(k_dense, theta_hi, rho, eta, gamma)
        dw = w_hi - w_lo
        idx_min = int(np.argmin(dw))
        min_dw = float(dw[idx_min])
        k_argmin = float(k_dense[idx_min])
        results.append(
            CalendarPairResult(
                T_lower_days=int(T_lo_d),
                T_upper_days=int(T_hi_d),
                min_delta_w=min_dw,
                k_argmin=k_argmin,
                pass_flag=bool(min_dw >= -_CALENDAR_TOL),
            )
        )

    thm_41_metric = float(eta * (1.0 + abs(rho)))

    # θ-monotonicity on the reliable subset (the only one PAV was applied to).
    _T_rel, theta_rel = _reliable_theta_arrays(ssvi_params)
    theta_monotone = bool(np.all(np.diff(theta_rel) >= -1e-12)) if theta_rel.size >= 2 else True

    meta: dict[str, float | bool] = {
        "theorem_4_1_metric": thm_41_metric,
        "theorem_4_1_pass": bool(thm_41_metric <= _THM_41_BOUND),
        "theta_monotone": theta_monotone,
    }
    return results, meta


# ---------------------------------------------------------------------------
# Check 3 — Lee wing asymptotes per T (math note §2, §3.3).
# ---------------------------------------------------------------------------


def check_lee_wings(
    ssvi_params: SsviParams,
    t_days_grid: tuple[int, ...] | None = None,
) -> list[LeeResult]:
    """Per-T Lee wing-slope diagnostic."""
    if t_days_grid is None:
        t_days_grid = T_GRID_DAYS

    rho, eta, gamma = ssvi_params.rho, ssvi_params.eta, ssvi_params.gamma
    theta_at = _theta_interpolator(ssvi_params)

    results: list[LeeResult] = []
    for T_days in t_days_grid:
        theta_T = float(theta_at(T_days / 365.0))
        phi = float(ssvi_phi(theta_T, eta, gamma))
        b_right = theta_T * phi * (1.0 + rho) / 2.0
        b_left = theta_T * phi * (1.0 - rho) / 2.0
        b_worst = max(b_right, b_left)
        results.append(
            LeeResult(
                T_days=int(T_days),
                b_right=float(b_right),
                b_left=float(b_left),
                b_worst=float(b_worst),
                pass_right=bool(b_right <= _LEE_BOUND),
                pass_left=bool(b_left <= _LEE_BOUND),
                pass_worst=bool(b_worst <= _LEE_BOUND),
            )
        )
    return results


# ---------------------------------------------------------------------------
# Aggregate.
# ---------------------------------------------------------------------------


class AllChecksResult(TypedDict):
    butterfly: list[ButterflyResult]
    calendar: list[CalendarPairResult]
    calendar_meta: dict[str, float | bool]
    lee: list[LeeResult]


def run_all_checks(
    ssvi_params: SsviParams,
) -> AllChecksResult:
    """Run all three checks; return a dict with the three result lists plus
    ``calendar_meta``."""
    butterfly = check_butterfly(ssvi_params)
    calendar, calendar_meta = check_calendar(ssvi_params)
    lee = check_lee_wings(ssvi_params)
    return {
        "butterfly": butterfly,
        "calendar": calendar,
        "calendar_meta": calendar_meta,
        "lee": lee,
    }


# ---------------------------------------------------------------------------
# Reversal-trigger gate (math note §10).
# ---------------------------------------------------------------------------


def reversal_triggers(
    butterfly: list[ButterflyResult],
    calendar: list[CalendarPairResult],
    lee: list[LeeResult],
) -> list[str]:
    """List of fired ADR-0003 Reversal-Trigger-2 descriptions; empty = clean.

    Triggers (per [research/ssvi_no_arb_math.md §10](
    ../../../research/ssvi_no_arb_math.md)):
      1. Calendar fail anywhere.
      2. Durrleman g(k) < 0 at any T.
      3. Lee b_worst > 2 at any T.
      4. Thm 4.2 (i)+(ii) PASS together with Durrleman FAIL at the same T
         (the (PASS, FAIL) row of §6.1's truth table).
    """
    triggers: list[str] = []
    for r_cal in calendar:
        if not r_cal.pass_flag:
            triggers.append(
                f"calendar FAIL at {r_cal.T_lower_days}d → {r_cal.T_upper_days}d: "
                f"min Δw = {r_cal.min_delta_w:.3e} at k = {r_cal.k_argmin:+.4f}"
            )
    for r_bf in butterfly:
        if not r_bf.pass_flag:
            triggers.append(
                f"Durrleman g(k) FAIL at T = {r_bf.T_days}d: "
                f"min_g = {r_bf.min_g:.3e} at k = {r_bf.k_argmin:+.4f}"
            )
    for r_lee in lee:
        if not r_lee.pass_worst:
            triggers.append(
                f"Lee b_worst FAIL at T = {r_lee.T_days}d: " f"b_worst = {r_lee.b_worst:.4f} > 2.0"
            )
    for r_bf in butterfly:
        # (PASS, FAIL) asymmetry row of §6.1.
        if r_bf.curvature_pass_i and r_bf.curvature_pass_ii and not r_bf.pass_flag:
            triggers.append(
                f"Thm 4.2 (i)+(ii) PASS but Durrleman FAIL at T = {r_bf.T_days}d "
                f"(min_g = {r_bf.min_g:.3e} at k = {r_bf.k_argmin:+.4f}) "
                "— §6.1 truth table"
            )
    return triggers


# ---------------------------------------------------------------------------
# Three-panel diagnostic plot — public helper shared by the F3 CLI and the
# Slice G per-date orchestrator.
# ---------------------------------------------------------------------------


def plot_no_arb_diagnostics(
    ssvi_params: SsviParams,
    butterfly: list[ButterflyResult],
    calendar: list[CalendarPairResult],
    lee: list[LeeResult],
    out_path: Path,
) -> None:
    """Three stacked panels: g(k) per T, min Δw per pair, Lee b per T."""
    import matplotlib.pyplot as plt
    from matplotlib import colormaps

    from volsurface.viz.style import apply_style

    apply_style()

    theta_at = _theta_interpolator(ssvi_params)
    rho, eta, gamma = ssvi_params.rho, ssvi_params.eta, ssvi_params.gamma

    fig = plt.figure(figsize=(12, 12))
    gs = fig.add_gridspec(3, 1, height_ratios=[1.2, 1.0, 1.0], hspace=0.35)
    ax_g = fig.add_subplot(gs[0, 0])
    ax_cal = fig.add_subplot(gs[1, 0])
    ax_lee = fig.add_subplot(gs[2, 0])

    cmap = colormaps["viridis"]
    for i, r in enumerate(butterfly):
        theta_T = float(theta_at(r.T_days / 365.0))
        g = durrleman_g(_K_DENSE, theta_T, rho, eta, gamma)
        colour = cmap(i / max(1, len(butterfly) - 1))
        ax_g.plot(
            _K_DENSE,
            g,
            lw=1.4,
            color=colour,
            label=f"T={r.T_days}d  (min g={r.min_g:.3e} @ k={r.k_argmin:+.3f})",
        )
    ax_g.axhline(0.0, color="black", lw=0.8, ls="--", alpha=0.7)
    ax_g.set_xlabel("k = log(K/F)")
    ax_g.set_ylabel("g(k)")
    ax_g.set_title("Check 1 — Durrleman g(k) per maturity (must stay ≥ 0)")
    ax_g.grid(True, alpha=0.3)
    ax_g.legend(fontsize=8, loc="lower right")

    labels = [f"{r.T_lower_days}→{r.T_upper_days}d" for r in calendar]
    min_dws = [r.min_delta_w for r in calendar]
    colors = ["tab:green" if r.pass_flag else "tab:red" for r in calendar]
    bar_x = np.arange(len(calendar))
    ax_cal.bar(bar_x, min_dws, color=colors, edgecolor="black", lw=0.6)
    ax_cal.axhline(0.0, color="black", lw=0.8, ls="--", alpha=0.7)
    ax_cal.set_xticks(bar_x)
    ax_cal.set_xticklabels(labels)
    ax_cal.set_ylabel("min Δw across k")
    ax_cal.set_title("Check 2 — min Δw per consecutive T-pair (must stay ≥ 0)")
    ax_cal.grid(True, axis="y", alpha=0.3)
    for x, val in zip(bar_x, min_dws, strict=True):
        ax_cal.text(
            float(x),
            val,
            f"{val:.2e}",
            ha="center",
            va="bottom" if val >= 0 else "top",
            fontsize=8,
        )

    Ts = [r.T_days for r in lee]
    width = 0.4
    bar_x = np.arange(len(lee))
    ax_lee.bar(
        bar_x - width / 2,
        [r.b_right for r in lee],
        width=width,
        color="tab:blue",
        label="b_right",
        edgecolor="black",
        lw=0.6,
    )
    ax_lee.bar(
        bar_x + width / 2,
        [r.b_left for r in lee],
        width=width,
        color="tab:red",
        label="b_left",
        edgecolor="black",
        lw=0.6,
    )
    ax_lee.axhline(2.0, color="black", lw=0.8, ls="--", alpha=0.7, label="Lee bound = 2")
    ax_lee.set_xticks(bar_x)
    ax_lee.set_xticklabels([f"{t}d" for t in Ts])
    ax_lee.set_ylabel("wing slope β")
    ax_lee.set_title("Check 3 — Lee wing slopes per maturity (must stay ≤ 2)")
    ax_lee.grid(True, axis="y", alpha=0.3)
    ax_lee.legend(fontsize=8, loc="upper left")

    fig.suptitle(
        f"Slice F3 — SSVI no-arb diagnostics (quote_date={ssvi_params.quote_date}, "
        f"ρ={rho:+.3f}, η={eta:.3f}, γ={gamma:.3f})",
        fontsize=12,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=120, bbox_inches="tight")
    plt.close(fig)
