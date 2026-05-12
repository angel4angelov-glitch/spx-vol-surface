"""SSVI surface evaluated on the ADR-0004 PCA grid (Slice F2).

The Slice F1 SSVI calibration ([volsurface.fit.ssvi.calibrate_ssvi](ssvi.py))
produces a single ``SsviParams`` per day. This module consumes that fit
and produces the 54-point surface artefact PCA consumes, with eligibility
gating per [ADR 0004 §"PCA eligibility gate"](
../../../docs/adr/0004_pca_grid.md):

  Grid:
    K_GRID = (−0.40, −0.30, −0.20, −0.10, 0.00, +0.05, +0.10, +0.15, +0.20)
    T_GRID_DAYS = (30, 60, 90, 180, 365, 730)
    T_GRID      = tuple(d / 365 for d in T_GRID_DAYS)

  Output (54 rows):
    quote_date, k, T_years, T_days,
    T_lower_fitted, T_upper_fitted, interp_fraction,
    theta_T_interp, w, sigma, area_weight,
    eligible, eligibility_reason, n_bracketing_strikes

θ-term-structure interpolation uses ``scipy.interpolate.interp1d`` with
``kind="linear"`` and ``bounds_error=True`` — out-of-range requests must
fail loudly rather than silently extrapolate. The wrapper catches the
``ValueError`` per requested T and flags
``eligibility_reason="outside_reliable_theta_range"`` on every k at that T.

Eligibility per ADR-0004:
  - **Theta range**: T must lie within the reliable θ-tenor span.
  - **Bracketing strikes**: at the chain expiry nearest to T, count
    strikes whose log-moneyness against the per-expiry forward sits in
    ``[k − k_band, k + k_band]``. Default ``k_band = 0.05`` and the
    minimum is 6 strikes.

Area weights per ADR-0004 §"Area-weighting in the covariance" use the
half-step convention at the edges (the ADR leaves edges unspecified;
this convention is codified here and asserted to sum to k_max − k_min
in the TDD).
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Final

import numpy as np
import pandas as pd
from scipy.interpolate import interp1d

from volsurface.fit.ssvi import SsviParams, ssvi_w

logger = logging.getLogger(__name__)

# ADR-0004 PCA grid axes.
K_GRID: Final[tuple[float, ...]] = (
    -0.40,
    -0.30,
    -0.20,
    -0.10,
    0.00,
    0.05,
    0.10,
    0.15,
    0.20,
)
T_GRID_DAYS: Final[tuple[int, ...]] = (30, 60, 90, 180, 365, 730)
T_GRID: Final[tuple[float, ...]] = tuple(d / 365.0 for d in T_GRID_DAYS)

# Defaults for the PCA eligibility gate (ADR-0004).
_DEFAULT_K_BAND: Final[float] = 0.05
_DEFAULT_MIN_STRIKES: Final[int] = 6

# Marker emitted by Slice F1 for θ values whose seed slice pegged σ.
_UNRELIABLE_LABEL: Final[str] = "unreliable"


# ---------------------------------------------------------------------------
# Area weights — ADR-0004 §"Area-weighting in the covariance".
# ---------------------------------------------------------------------------


def _area_weights() -> np.ndarray:
    """Per-k area weights with the half-step edge convention.

    Interior point i (1 ≤ i ≤ N−2):
        ``(K_GRID[i+1] − K_GRID[i−1]) / 2``
    Left edge (i = 0):
        ``(K_GRID[1] − K_GRID[0]) / 2``
    Right edge (i = N−1):
        ``(K_GRID[-1] − K_GRID[-2]) / 2``

    The sum equals ``K_GRID[-1] − K_GRID[0]`` (Riemann partition of the
    moneyness interval). The edge halving is the convention adopted here;
    ADR-0004 specifies only the interior, leaving the boundary unspecified.
    """
    k = np.asarray(K_GRID, dtype=np.float64)
    n = k.size
    w = np.empty(n, dtype=np.float64)
    w[0] = 0.5 * (k[1] - k[0])
    w[-1] = 0.5 * (k[-1] - k[-2])
    w[1:-1] = 0.5 * (k[2:] - k[:-2])
    return w


# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def _reliable_theta_arrays(params: SsviParams) -> tuple[np.ndarray, np.ndarray]:
    """``(T_sorted, θ_sorted)`` keeping only entries where the quality flag
    is *not* ``unreliable``."""
    quote_date = params.quote_date
    pairs: list[tuple[float, float]] = []
    for d, theta in params.theta.items():
        if params.theta_quality.get(d, "ok") == _UNRELIABLE_LABEL:
            continue
        T_years = (d - quote_date).days / 365.0
        pairs.append((T_years, float(theta)))
    if not pairs:
        return np.zeros(0, dtype=np.float64), np.zeros(0, dtype=np.float64)
    pairs.sort(key=lambda p: p[0])
    T_arr = np.array([p[0] for p in pairs], dtype=np.float64)
    theta_arr = np.array([p[1] for p in pairs], dtype=np.float64)
    return T_arr, theta_arr


def _bracket(T_sorted: np.ndarray, T: float) -> tuple[float, float, float]:
    """Find ``(T_lower, T_upper, interp_fraction)`` for ``T`` in ``T_sorted``.

    Returns ``(nan, nan, nan)`` when ``T`` falls outside the array; this
    keeps the bracket call total — the eligibility logic owns the
    out-of-range branch.
    """
    if T_sorted.size == 0:
        return math.nan, math.nan, math.nan
    if T_sorted[0] > T or T_sorted[-1] < T:
        return math.nan, math.nan, math.nan
    # idx is the first index where T_sorted[idx] >= T.
    idx = int(np.searchsorted(T_sorted, T, side="left"))
    if idx == T_sorted.size:
        # T equals the largest element via floating-point tie-breaking.
        idx = T_sorted.size - 1
    if math.isclose(float(T_sorted[idx]), T, rel_tol=0.0, abs_tol=0.0):
        return float(T_sorted[idx]), float(T_sorted[idx]), 0.0
    if idx == 0:
        # T equals the smallest element via floating-point tie-breaking.
        return float(T_sorted[0]), float(T_sorted[0]), 0.0
    T_lower = float(T_sorted[idx - 1])
    T_upper = float(T_sorted[idx])
    return T_lower, T_upper, (T - T_lower) / (T_upper - T_lower)


def _chain_index(chain_iv_df: pd.DataFrame) -> tuple[np.ndarray, list[float], list[np.ndarray]]:
    """Index the chain by expiration: ``(T_per_expiry, F_per_expiry, k_per_expiry)``.

    Each ``k_per_expiry[i]`` is the array of unique log-moneynesses at
    that expiry (deduplicated across call/put rows that share a strike).
    """
    T_list: list[float] = []
    F_list: list[float] = []
    k_list: list[np.ndarray] = []
    for _exp, group in chain_iv_df.groupby("expiration", sort=True):
        F = float(group["forward"].iloc[0])
        T = float(group["T"].iloc[0])
        strikes = np.unique(group["strike"].to_numpy(dtype=np.float64))
        T_list.append(T)
        F_list.append(F)
        k_list.append(np.log(strikes / F))
    return np.array(T_list, dtype=np.float64), F_list, k_list


# ---------------------------------------------------------------------------
# Public API.
# ---------------------------------------------------------------------------


def evaluate_grid(
    ssvi_params: SsviParams,
    chain_iv_df: pd.DataFrame,
    k_band_for_eligibility: float = _DEFAULT_K_BAND,
    min_strikes_for_eligibility: int = _DEFAULT_MIN_STRIKES,
) -> pd.DataFrame:
    """Evaluate the calibrated SSVI surface on the ADR-0004 (k, T) grid.

    Parameters
    ----------
    ssvi_params
        Calibrated SSVI parameters from Slice F1.
    chain_iv_df
        Per-day chain-IV dataframe (Slice C/E output). Must carry
        ``expiration``, ``strike``, ``forward``, ``T`` columns. Used only
        for the eligibility gate (bracketing-strikes count).
    k_band_for_eligibility
        Tolerance in log-moneyness for the bracketing-strikes count
        (default 0.05 per ADR-0004).
    min_strikes_for_eligibility
        Minimum number of bracketing strikes at the nearest fitted
        maturity (default 6 per ADR-0004).

    Returns
    -------
    pd.DataFrame
        Exactly 54 rows with the schema described in the module
        docstring.
    """
    reliable_T, reliable_theta = _reliable_theta_arrays(ssvi_params)
    if reliable_T.size >= 2:
        theta_interp = interp1d(reliable_T, reliable_theta, kind="linear", bounds_error=True)
    elif reliable_T.size == 1:
        # Single-point interp1d would itself fail; treat the lone value
        # as in-range only at exact equality.
        sole_T = float(reliable_T[0])
        sole_theta = float(reliable_theta[0])

        def theta_interp(T_query: float) -> float:
            if not math.isclose(float(T_query), sole_T, rel_tol=0.0, abs_tol=0.0):
                raise ValueError(f"T={T_query} outside reliable range [{sole_T}, {sole_T}]")
            return sole_theta
    else:
        # No reliable θ at all — every grid point is out of range.
        def theta_interp(T_query: float) -> float:
            raise ValueError("no reliable θ available")

    chain_T_arr, _F_list, k_list = _chain_index(chain_iv_df)
    area_weights = _area_weights()
    weight_by_k = dict(zip(K_GRID, area_weights.tolist(), strict=True))

    rows: list[dict[str, object]] = []
    for T_days, T_years in zip(T_GRID_DAYS, T_GRID, strict=True):
        T_lower, T_upper, interp_fraction = _bracket(reliable_T, T_years)

        try:
            theta_T = float(theta_interp(T_years))
            theta_ok = True
        except ValueError:
            theta_T = math.nan
            theta_ok = False

        # Find nearest chain expiry for the bracketing-strikes count.
        if chain_T_arr.size > 0:
            nearest_idx = int(np.argmin(np.abs(chain_T_arr - T_years)))
            k_chain_nearest = k_list[nearest_idx]
        else:
            k_chain_nearest = np.zeros(0, dtype=np.float64)

        for k_val in K_GRID:
            n_bracketing = (
                int(np.sum(np.abs(k_chain_nearest - k_val) <= k_band_for_eligibility))
                if k_chain_nearest.size > 0
                else 0
            )

            if theta_ok:
                w_val = float(ssvi_w(np.array([k_val]), T_years, ssvi_params, theta_T=theta_T)[0])
                sigma_val = math.sqrt(max(w_val, 0.0) / T_years)
            else:
                w_val = math.nan
                sigma_val = math.nan

            if not theta_ok:
                eligible = False
                reason = "outside_reliable_theta_range"
            elif n_bracketing < min_strikes_for_eligibility:
                eligible = False
                reason = "thin_strikes"
            else:
                eligible = True
                reason = "ok"

            rows.append(
                {
                    "quote_date": ssvi_params.quote_date,
                    "k": float(k_val),
                    "T_years": float(T_years),
                    "T_days": int(T_days),
                    "T_lower_fitted": T_lower,
                    "T_upper_fitted": T_upper,
                    "interp_fraction": interp_fraction,
                    "theta_T_interp": theta_T,
                    "w": w_val,
                    "sigma": sigma_val,
                    "area_weight": weight_by_k[k_val],
                    "eligible": bool(eligible),
                    "eligibility_reason": reason,
                    "n_bracketing_strikes": n_bracketing,
                }
            )

    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Parquet round-trip for the SsviParams artefact.
# ---------------------------------------------------------------------------


def _ssvi_params_from_parquet(path: Path) -> SsviParams:
    """Reconstruct ``SsviParams`` from the Slice F1 parquet."""
    ssvi_row_df = pd.read_parquet(path)
    if len(ssvi_row_df) != 1:
        raise ValueError(f"expected exactly 1 row in SSVI parquet {path}; got {len(ssvi_row_df)}")
    row = ssvi_row_df.iloc[0]
    theta_raw = json.loads(row["theta"])
    quality_raw = json.loads(row["theta_quality"])
    theta = {date.fromisoformat(k): float(v) for k, v in theta_raw.items()}
    quality = {date.fromisoformat(k): str(v) for k, v in quality_raw.items()}
    quote_date = pd.Timestamp(row["quote_date"]).date()
    return SsviParams(
        rho=float(row["rho"]),
        eta=float(row["eta"]),
        gamma=float(row["gamma"]),
        theta=theta,
        theta_quality=quality,
        quote_date=quote_date,
    )


# ---------------------------------------------------------------------------
# Plot.
# ---------------------------------------------------------------------------


def plot_surface_grid(
    grid_df: pd.DataFrame,
    ssvi_params: SsviParams,
    out_path: Path,
) -> None:
    """Three-panel plot: heatmap σ(k, T), per-T smile, ATM term structure.

    - Top: 2D heatmap of σ(k, T) with cell annotations to 3 decimal places;
      ineligible cells shaded grey.
    - Bottom-left: smile (σ vs k) per T_days, one line per maturity.
    - Bottom-right: ATM term structure (σ vs T_days at k=0) with the
      underlying fitted maturities' raw-SVI ATM σ scattered as markers
      (σ_ATM_raw = sqrt(θ_T / T) for each fitted expiry).
    """
    import matplotlib.pyplot as plt
    from matplotlib import colormaps
    from matplotlib.colors import Normalize

    fig = plt.figure(figsize=(13, 10))
    gs = fig.add_gridspec(2, 2, height_ratios=[1.4, 1.0], hspace=0.35, wspace=0.30)
    ax_heat = fig.add_subplot(gs[0, :])
    ax_smile = fig.add_subplot(gs[1, 0])
    ax_term = fig.add_subplot(gs[1, 1])

    # ---- Heatmap ----
    # Reshape σ into a (T_days × k) grid; ineligible cells become NaN
    # (rendered grey via cmap.set_bad). The (T_days, k) pairs are unique
    # by construction so .pivot is appropriate; ruff's PD010 prefers
    # .pivot_table but that path implies aggregation which we don't need.
    pivot_sigma = grid_df.pivot(index="T_days", columns="k", values="sigma")  # noqa: PD010
    pivot_eligible = grid_df.pivot(index="T_days", columns="k", values="eligible")  # noqa: PD010
    pivot_sigma = pivot_sigma.reindex(index=T_GRID_DAYS, columns=K_GRID)
    pivot_eligible = pivot_eligible.reindex(index=T_GRID_DAYS, columns=K_GRID)

    masked = np.where(pivot_eligible.to_numpy(dtype=bool), pivot_sigma.to_numpy(), np.nan)
    cmap = colormaps["viridis"].with_extremes(bad="lightgrey")

    eligible_vals = masked[np.isfinite(masked)]
    if eligible_vals.size > 0:
        norm = Normalize(vmin=float(eligible_vals.min()), vmax=float(eligible_vals.max()))
    else:
        norm = Normalize(vmin=0.0, vmax=1.0)

    im = ax_heat.imshow(
        masked,
        origin="lower",
        aspect="auto",
        cmap=cmap,
        norm=norm,
        extent=(-0.5, len(K_GRID) - 0.5, -0.5, len(T_GRID_DAYS) - 0.5),
    )
    ax_heat.set_xticks(np.arange(len(K_GRID)))
    ax_heat.set_xticklabels([f"{k:+.2f}" for k in K_GRID])
    ax_heat.set_yticks(np.arange(len(T_GRID_DAYS)))
    ax_heat.set_yticklabels([str(d) for d in T_GRID_DAYS])
    ax_heat.set_xlabel("k = log(K/F)")
    ax_heat.set_ylabel("T (days)")
    ax_heat.set_title(
        f"σ(k, T) on ADR-0004 grid — ρ={ssvi_params.rho:+.3f}, "
        f"η={ssvi_params.eta:.3f}, γ={ssvi_params.gamma:.3f}  "
        f"(grey = ineligible)"
    )
    fig.colorbar(im, ax=ax_heat, shrink=0.85, label="σ")

    # Cell annotations.
    sigma_grid = pivot_sigma.to_numpy(dtype=float)
    elig_grid = pivot_eligible.to_numpy(dtype=bool)
    for i in range(len(T_GRID_DAYS)):
        for j in range(len(K_GRID)):
            sigma_val = float(sigma_grid[i, j])
            eligible = bool(elig_grid[i, j])
            if not eligible or not np.isfinite(sigma_val):
                txt = "—"
                cell_colour = "black"
            else:
                txt = f"{sigma_val:.3f}"
                # White text on dark background, black on light.
                norm_val = norm(sigma_val)
                cell_colour = "white" if norm_val < 0.55 else "black"
            ax_heat.text(j, i, txt, ha="center", va="center", fontsize=7, color=cell_colour)

    # ---- Bottom-left: smiles ----
    cmap_smile = colormaps["plasma"]
    for i, T_days in enumerate(T_GRID_DAYS):
        sub = grid_df.loc[grid_df["T_days"] == T_days].sort_values("k")
        elig_mask = sub["eligible"].to_numpy(dtype=bool)
        k_eligible = sub["k"].to_numpy()[elig_mask]
        sigma_eligible = sub["sigma"].to_numpy()[elig_mask]
        line_colour = cmap_smile(i / max(1, len(T_GRID_DAYS) - 1))
        ax_smile.plot(
            k_eligible,
            sigma_eligible,
            marker="o",
            ms=4,
            lw=1.4,
            color=line_colour,
            label=f"{T_days}d",
        )
    ax_smile.set_xlabel("k = log(K/F)")
    ax_smile.set_ylabel("σ")
    ax_smile.set_title("Smile per maturity (eligible points only)")
    ax_smile.grid(True, alpha=0.3)
    ax_smile.legend(fontsize=8, loc="upper right", title="T", title_fontsize=8)

    # ---- Bottom-right: ATM term structure ----
    atm_df = grid_df.loc[grid_df["k"] == 0.0].sort_values("T_days")
    elig_mask = atm_df["eligible"].to_numpy(dtype=bool)
    T_days_atm = atm_df["T_days"].to_numpy()
    sigma_atm = atm_df["sigma"].to_numpy()
    ax_term.plot(
        T_days_atm[elig_mask],
        sigma_atm[elig_mask],
        marker="o",
        ms=6,
        lw=1.6,
        color="crimson",
        label="SSVI ATM (k=0)",
    )
    # Raw-SVI ATM σ scatter — σ_ATM_raw = sqrt(θ_T / T) per fitted maturity.
    raw_T_days = []
    raw_sigma_atm = []
    quote_date = ssvi_params.quote_date
    for d, theta in ssvi_params.theta.items():
        if ssvi_params.theta_quality.get(d, "ok") == _UNRELIABLE_LABEL:
            continue
        T_y = (d - quote_date).days / 365.0
        if T_y <= 0.0:
            continue
        raw_T_days.append(T_y * 365.0)
        raw_sigma_atm.append(math.sqrt(max(theta, 0.0) / T_y))
    ax_term.scatter(
        raw_T_days,
        raw_sigma_atm,
        s=18,
        color="steelblue",
        alpha=0.7,
        label="raw-SVI θ ⇒ σ_ATM",
    )
    ax_term.set_xscale("log")
    ax_term.set_xlabel("T (days, log)")
    ax_term.set_ylabel("σ_ATM")
    ax_term.set_title("ATM term structure")
    ax_term.grid(True, alpha=0.3, which="both")
    ax_term.legend(fontsize=8, loc="best")

    quote_date_str = ssvi_params.quote_date.isoformat()
    fig.suptitle(
        f"Slice F2 — SSVI surface on ADR-0004 grid (quote_date={quote_date_str})",
        fontsize=12,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=120, bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------
# CLI.
# ---------------------------------------------------------------------------


def _default_processed_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "processed"


def _default_plots_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "plots"


def _print_summary(grid_df: pd.DataFrame, ssvi_params: SsviParams) -> None:
    n_total = len(grid_df)
    n_eligible = int(grid_df["eligible"].sum())
    print(f"eligibility: {n_eligible}/{n_total}")
    reason_counts = grid_df["eligibility_reason"].value_counts().to_dict()
    print("eligibility_reason counts:")
    for reason, count in sorted(reason_counts.items(), key=lambda kv: -kv[1]):
        print(f"  {reason:<35s} {count}")

    print("--- θ_T per T_GRID maturity (interpolated values) ---")
    atm_df = grid_df.loc[grid_df["k"] == 0.0].sort_values("T_days")
    for _idx, row in atm_df.iterrows():
        flag = "OK" if bool(row["eligible"]) else "INELIGIBLE"
        theta_str = (
            f"{float(row['theta_T_interp']):.6f}"
            if np.isfinite(row["theta_T_interp"])
            else "      NaN"
        )
        T_lo = (
            f"{float(row['T_lower_fitted']):.4f}"
            if np.isfinite(row["T_lower_fitted"])
            else "  NaN "
        )
        T_hi = (
            f"{float(row['T_upper_fitted']):.4f}"
            if np.isfinite(row["T_upper_fitted"])
            else "  NaN "
        )
        frac = (
            f"{float(row['interp_fraction']):.3f}"
            if np.isfinite(row["interp_fraction"])
            else "  NaN"
        )
        print(
            f"  T={int(row['T_days']):>3d}d  "
            f"θ_T={theta_str}  "
            f"bracket=[{T_lo}, {T_hi}]  frac={frac}  ({flag})"
        )

    elig_mask = grid_df["eligible"].to_numpy(dtype=bool)
    if elig_mask.any():
        sigma_elig = grid_df.loc[elig_mask, "sigma"].to_numpy()
        print(f"σ on eligible grid: min={sigma_elig.min():.4f}  " f"max={sigma_elig.max():.4f}")
    else:
        print("σ on eligible grid: n/a (no eligible points)")

    print("--- n_bracketing_strikes < 6 by T_days ---")
    thin = grid_df.loc[grid_df["n_bracketing_strikes"] < 6]
    if len(thin) == 0:
        print("  (none)")
    else:
        counts = thin.groupby("T_days").size().to_dict()
        for T_days in T_GRID_DAYS:
            count = counts.get(T_days, 0)
            if count > 0:
                print(f"  T={T_days:>3d}d:  {count} thin points")

    arb_metric = ssvi_params.eta * (1.0 + abs(ssvi_params.rho))
    print(f"η·(1+|ρ|) = {arb_metric:.4f}  (Theorem-4.1 sufficient bound ≤ 2.00)")


def main(argv: list[str] | None = None) -> int:
    """CLI: evaluate SSVI on the ADR-0004 grid and write a 54-row parquet."""
    parser = argparse.ArgumentParser(
        description="Slice F2: evaluate SSVI surface on the ADR-0004 PCA grid.",
    )
    parser.add_argument(
        "--ssvi",
        type=Path,
        required=True,
        help="Slice F1 SSVI parquet (one row).",
    )
    parser.add_argument(
        "--chain",
        type=Path,
        required=True,
        help="Chain-IV (v2) parquet for the eligibility gate.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output directory. Default: <repo>/data/processed.",
    )
    parser.add_argument(
        "--plot-dir",
        type=Path,
        default=None,
        help="Plot output directory. Default: <repo>/plots.",
    )
    parser.add_argument(
        "--k-band",
        type=float,
        default=_DEFAULT_K_BAND,
        help="Eligibility log-moneyness band (default 0.05).",
    )
    parser.add_argument(
        "--min-strikes",
        type=int,
        default=_DEFAULT_MIN_STRIKES,
        help="Minimum bracketing strikes (default 6).",
    )
    parser.add_argument(
        "--date",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        default=None,
        help="Override quote-date label used in output filename.",
    )
    parser.add_argument(
        "--no-plot",
        action="store_true",
        help="Skip plot generation.",
    )
    args = parser.parse_args(argv)

    ssvi_params = _ssvi_params_from_parquet(args.ssvi)
    chain = pd.read_parquet(args.chain)

    grid_df = evaluate_grid(
        ssvi_params,
        chain,
        k_band_for_eligibility=float(args.k_band),
        min_strikes_for_eligibility=int(args.min_strikes),
    )

    quote_date = args.date if args.date is not None else ssvi_params.quote_date
    out_dir = args.out if args.out is not None else _default_processed_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"surface_grid_{quote_date.isoformat()}.parquet"
    grid_df.to_parquet(out_path, index=False)
    print(f"[surface_grid] wrote {out_path}", file=sys.stderr)

    _print_summary(grid_df, ssvi_params)

    if not args.no_plot:
        plots_dir = args.plot_dir if args.plot_dir is not None else _default_plots_dir()
        plot_path = plots_dir / f"surface_grid_{quote_date.isoformat()}.png"
        plot_surface_grid(grid_df, ssvi_params, plot_path)
        print(f"[surface_grid] wrote {plot_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
