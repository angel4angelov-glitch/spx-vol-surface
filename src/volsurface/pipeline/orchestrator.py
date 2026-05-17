"""Slice G — multi-date pipeline orchestrator.

Loops the F1 (SSVI calibration) → F2 (surface grid) → F3 (no-arb
diagnostics) cascade across N dates, persists per-date artefacts under
``data/processed/per_date/{date}/``, and aggregates results into a
single long-form parquet (one row per (date, tenor_days)) + a six-panel
multi-date diagnostic plot.

Pipeline per date:

  1. Read ``data/raw/spx_chain_{date}.parquet``.
  2. ``preprocess.forward_discount.extract_forward_discount`` → per-expiry
     parity-implied ``F̂(T)``, ``D̂(T)``.
  3. Build the chain-IV frame (chain_iv_v2 schema): merge ``(F, D)``,
     apply OTM-only + sanity filters, BS-invert per quote.
  4. ``fit.svi_day.fit_day_with_quotes`` → per-slice raw-SVI seeds.
  5. ``fit.ssvi.calibrate_ssvi`` → SSVI surface (F1).
  6. ``fit.surface_grid.evaluate_grid`` → 54-point grid (F2).
  7. ``fit.no_arbitrage`` butterfly / calendar / Lee diagnostics (F3).

Each successful date emits ``ssvi_params.parquet``, ``surface_grid.parquet``,
``no_arb.parquet``, ``result.json``, and ``plots/no_arb.png`` under the
date's per-date subdirectory. ADR 0003 Reversal-Trigger 2 firings (per
[research/ssvi_no_arb_math.md §10](../../../research/ssvi_no_arb_math.md))
do **not** mark the date a failure — they are recorded via
``trigger_2_fired=True`` and the date is retained for downstream
diagnostics (excluded from PCA later per Slice I).
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from volsurface.fit.no_arbitrage import (
    ButterflyResult,
    CalendarPairResult,
    LeeResult,
    _theta_interpolator,
    check_butterfly,
    check_calendar,
    check_lee_wings,
    plot_no_arb_diagnostics,
    reversal_triggers,
)
from volsurface.fit.ssvi import (
    SsviParams,
    _assemble_loss_inputs,
    calibrate_ssvi,
    pooled_w_residual_rmse,
    raw_svi_pooled_rmse,
)
from volsurface.fit.surface_grid import (
    T_GRID_DAYS,
    _reliable_theta_arrays,
    evaluate_grid,
)
from volsurface.fit.svi_day import fit_day_with_quotes
from volsurface.preprocess.chain_quality_gate import (
    ChainQualityResult,
    assess_chain_quality,
)
from volsurface.preprocess.forward_discount import extract_forward_discount
from volsurface.pricing.black_scholes import bs_implied_vol

logger = logging.getLogger(__name__)

# Default I/O roots — overridable via kwargs for test isolation.
_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_RAW_DIR = _REPO_ROOT / "data" / "raw"
_DEFAULT_PROCESSED_DIR = _REPO_ROOT / "data" / "processed"
_DEFAULT_PLOTS_DIR = _REPO_ROOT / "plots"

_DAYS_PER_YEAR = 365.0

# Theorem 4.1 sufficient-bound and Lee bound — duplicated locally so we
# stamp the same threshold the F1 CLI uses without coupling to private
# names in another module.
_CALENDAR_ARB_BOUND = 2.0


# ---------------------------------------------------------------------------
# Result dataclasses (frozen — immutability per the project's coding style).
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class DateResult:
    """Outcome of a single-date pipeline run.

    ``chain_quality_rejected`` distinguishes the ADR-0008 pre-flight
    rejection (thin-data gate fired) from F1/F2/F3 failures. Both have
    ``success=False``, but the aggregate / summary code paths treat them
    differently: rejected dates are an audited skip, failures are bugs
    or genuine data loss.
    """

    date: date
    success: bool
    error: str | None
    duration_sec: float
    ssvi_params_path: Path | None
    surface_grid_path: Path | None
    no_arb_path: Path | None
    trigger_2_fired: bool
    chain_quality_rejected: bool = False


@dataclass(frozen=True)
class PipelineResult:
    """Outcome of a multi-date orchestration run."""

    dates_attempted: tuple[date, ...]
    date_results: tuple[DateResult, ...]
    aggregate_path: Path | None
    aggregate_plot_path: Path | None


# ---------------------------------------------------------------------------
# Path helpers.
# ---------------------------------------------------------------------------


def _per_date_dir(date_: date, processed_dir: Path) -> Path:
    return processed_dir / "per_date" / date_.isoformat()


def _raw_chain_path(date_: date, raw_dir: Path) -> Path:
    return raw_dir / f"spx_chain_{date_.isoformat()}.parquet"


def _is_cached(date_: date, processed_dir: Path) -> bool:
    """True when all three per-date parquets are present on disk."""
    d = _per_date_dir(date_, processed_dir)
    return (
        (d / "ssvi_params.parquet").exists()
        and (d / "surface_grid.parquet").exists()
        and (d / "no_arb.parquet").exists()
    )


# ---------------------------------------------------------------------------
# chain_iv_v2 builder — bridges Slice C (forward extraction) and Slice E1/E2.
# Mirrors the schema produced by the existing ad-hoc CLI chain that wrote
# ``data/interim/chain_iv_v2_<date>.parquet`` during Slice C+; no public
# builder exists today, so it lives here.
# ---------------------------------------------------------------------------


def _build_chain_iv(
    raw_chain: pd.DataFrame, forwards: pd.DataFrame, quote_date: date
) -> pd.DataFrame:
    """Merge parity-implied (F, D) onto the raw chain, filter, BS-invert."""
    if len(forwards) == 0:
        return pd.DataFrame()

    quote_ts = pd.Timestamp(quote_date)
    fd = forwards[["expiration", "F", "D"]].rename(columns={"F": "forward", "D": "discount"})
    chain = raw_chain.merge(fd, on="expiration", how="inner")

    sane = (
        (chain["bid"] > 0)
        & (chain["ask"] > 0)
        & (chain["ask"] >= chain["bid"])
        & (chain["strike"] > 0)
    )
    otm_call = (chain["option_type"] == "C") & (chain["strike"] > chain["forward"])
    otm_put = (chain["option_type"] == "P") & (chain["strike"] < chain["forward"])
    kept = chain.loc[sane & (otm_call | otm_put)].copy()

    kept["mid"] = 0.5 * (kept["bid"] + kept["ask"])
    kept["T"] = (kept["expiration"] - quote_ts).dt.days.astype("float64") / _DAYS_PER_YEAR
    kept = kept.loc[kept["T"] > 0].copy()

    if len(kept) == 0:
        return pd.DataFrame()

    strikes = kept["strike"].to_numpy()
    tenors = kept["T"].to_numpy()
    flags = kept["option_type"].to_numpy()
    prices = kept["mid"].to_numpy()
    F_arr = kept["forward"].to_numpy()
    D_arr = kept["discount"].to_numpy()
    iv = np.empty(len(kept), dtype="float64")
    for i in range(len(kept)):
        try:
            iv[i] = bs_implied_vol(
                float(prices[i]),
                float(F_arr[i]),
                float(strikes[i]),
                float(tenors[i]),
                str(flags[i]),
                float(D_arr[i]),
            )
        except ValueError:
            iv[i] = float("nan")
    kept["iv"] = iv
    kept = kept.loc[kept["iv"].notna()].copy()
    return kept.reset_index(drop=True)


# ---------------------------------------------------------------------------
# Per-date serialisation helpers — match the F1/F2/F3 single-date schemas.
# ---------------------------------------------------------------------------


def _ssvi_row(
    params: SsviParams,
    fit_seconds: float,
    inputs: dict[str, Any],
    per_slice_df: pd.DataFrame,
) -> pd.DataFrame:
    """Single-row parquet identical to the Slice F1 CLI output."""
    metrics = pooled_w_residual_rmse(inputs, params)
    raw_metrics = raw_svi_pooled_rmse(inputs, per_slice_df)
    arb_metric = params.eta * (1.0 + abs(params.rho))
    row: dict[str, object] = {
        "rho": float(params.rho),
        "eta": float(params.eta),
        "gamma": float(params.gamma),
        "calendar_arb_metric": float(arb_metric),
        "calendar_arb_ok": bool(arb_metric <= _CALENDAR_ARB_BOUND),
        "theta": json.dumps({d.isoformat(): v for d, v in params.theta.items()}),
        "theta_quality": json.dumps({d.isoformat(): v for d, v in params.theta_quality.items()}),
        "quote_date": params.quote_date,
        "n_maturities": int(len(params.theta)),
        "n_strikes_used": int(inputs["k"].size),
        "fit_seconds": float(fit_seconds),
        "pooled_body_rmse": float(metrics["pooled_body_rmse"]),
        "pooled_wing_rmse": float(metrics["pooled_wing_rmse"]),
        "pooled_overall_rmse": float(metrics["pooled_overall_rmse"]),
        "raw_pooled_body_rmse": float(raw_metrics["pooled_body_rmse"]),
        "raw_pooled_wing_rmse": float(raw_metrics["pooled_wing_rmse"]),
        "raw_pooled_overall_rmse": float(raw_metrics["pooled_overall_rmse"]),
        "weighting_source_counts": json.dumps(inputs["weighting_source_counts"]),
    }
    return pd.DataFrame([row])


def _no_arb_long_form(
    butterfly: list[ButterflyResult],
    calendar: list[CalendarPairResult],
    lee: list[LeeResult],
    quote_date: date,
) -> pd.DataFrame:
    """Long-form schema mirrors scripts/check_no_arbitrage._to_long_form."""
    rows: list[dict[str, object]] = []
    for bf in butterfly:
        rows.append(
            {
                "quote_date": quote_date,
                "check_name": "butterfly",
                "T_days": int(bf.T_days),
                "pair_T_lower": None,
                "pair_T_upper": None,
                "k_argmin": float(bf.k_argmin),
                "residual": float(bf.min_g),
                "pass_flag": bool(bf.pass_flag),
                "frac_negative": float(bf.frac_negative),
                "curvature_metric_i": float(bf.curvature_metric_i),
                "curvature_metric_ii": float(bf.curvature_metric_ii),
                "curvature_pass_i": bool(bf.curvature_pass_i),
                "curvature_pass_ii": bool(bf.curvature_pass_ii),
                "b_right": None,
                "b_left": None,
                "b_worst": None,
                "pass_right": None,
                "pass_left": None,
                "pass_worst": None,
            }
        )
    for cal in calendar:
        rows.append(
            {
                "quote_date": quote_date,
                "check_name": "calendar",
                "T_days": None,
                "pair_T_lower": int(cal.T_lower_days),
                "pair_T_upper": int(cal.T_upper_days),
                "k_argmin": float(cal.k_argmin),
                "residual": float(cal.min_delta_w),
                "pass_flag": bool(cal.pass_flag),
                "frac_negative": None,
                "curvature_metric_i": None,
                "curvature_metric_ii": None,
                "curvature_pass_i": None,
                "curvature_pass_ii": None,
                "b_right": None,
                "b_left": None,
                "b_worst": None,
                "pass_right": None,
                "pass_left": None,
                "pass_worst": None,
            }
        )
    for lw in lee:
        rows.append(
            {
                "quote_date": quote_date,
                "check_name": "lee",
                "T_days": int(lw.T_days),
                "pair_T_lower": None,
                "pair_T_upper": None,
                "k_argmin": None,
                "residual": None,
                "pass_flag": bool(lw.pass_worst),
                "frac_negative": None,
                "curvature_metric_i": None,
                "curvature_metric_ii": None,
                "curvature_pass_i": None,
                "curvature_pass_ii": None,
                "b_right": float(lw.b_right),
                "b_left": float(lw.b_left),
                "b_worst": float(lw.b_worst),
                "pass_right": bool(lw.pass_right),
                "pass_left": bool(lw.pass_left),
                "pass_worst": bool(lw.pass_worst),
            }
        )
    return pd.DataFrame(rows)


def _write_result_json(per_date_dir: Path, result: DateResult) -> None:
    per_date_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "date": result.date.isoformat(),
        "success": result.success,
        "error": result.error,
        "duration_sec": float(result.duration_sec),
        "trigger_2_fired": bool(result.trigger_2_fired),
        "chain_quality_rejected": bool(result.chain_quality_rejected),
    }
    (per_date_dir / "result.json").write_text(json.dumps(payload, indent=2))


def _write_chain_quality_json(per_date_dir: Path, quality: ChainQualityResult) -> None:
    """Persist the ADR-0008 gate result so rejection / pass is auditable.

    Written on every date the gate runs against (both pass and reject)
    so the run-level history captures the full picture, not just the
    drops.
    """
    per_date_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "date": quality.date.isoformat(),
        "n_expiries_raw": int(quality.n_expiries_raw),
        "n_expiries_fittable": int(quality.n_expiries_fittable),
        "threshold": int(quality.threshold),
        "passes": bool(quality.passes),
        "reason": quality.reason,
    }
    (per_date_dir / "chain_quality.json").write_text(json.dumps(payload, indent=2))


def _cached_result(date_: date, processed_dir: Path) -> DateResult:
    """Rehydrate a DateResult from disk; called when all parquets exist
    and overwrite=False."""
    d = _per_date_dir(date_, processed_dir)
    result_path = d / "result.json"
    trigger_fired = False
    if result_path.exists():
        meta = json.loads(result_path.read_text())
        trigger_fired = bool(meta.get("trigger_2_fired", False))
    return DateResult(
        date=date_,
        success=True,
        error=None,
        duration_sec=0.0,
        ssvi_params_path=d / "ssvi_params.parquet",
        surface_grid_path=d / "surface_grid.parquet",
        no_arb_path=d / "no_arb.parquet",
        trigger_2_fired=trigger_fired,
        chain_quality_rejected=False,
    )


# ---------------------------------------------------------------------------
# Run-one-date.
# ---------------------------------------------------------------------------


def run_one_date(
    date_: date,
    *,
    overwrite: bool = False,
    raw_dir: Path | None = None,
    processed_dir: Path | None = None,
    plots_dir: Path | None = None,
) -> DateResult:
    """Run the full F1 → F2 → F3 cascade for one quote date.

    Idempotent: when ``overwrite=False`` and all three per-date parquets
    already exist, returns a cached DateResult with ``duration_sec=0.0``.
    Otherwise reads the raw chain, runs the cascade, persists artefacts,
    and reports actual wall time.
    """
    raw_dir = raw_dir or _DEFAULT_RAW_DIR
    processed_dir = processed_dir or _DEFAULT_PROCESSED_DIR
    plots_dir = plots_dir or _DEFAULT_PLOTS_DIR

    if not overwrite and _is_cached(date_, processed_dir):
        return _cached_result(date_, processed_dir)

    raw_path = _raw_chain_path(date_, raw_dir)
    if not raw_path.exists():
        result = DateResult(
            date=date_,
            success=False,
            error=f"Raw chain missing: {raw_path}",
            duration_sec=0.0,
            ssvi_params_path=None,
            surface_grid_path=None,
            no_arb_path=None,
            trigger_2_fired=False,
        )
        # Persist the failure record under per-date dir so re-runs see it.
        _write_result_json(_per_date_dir(date_, processed_dir), result)
        return result

    t0 = time.perf_counter()
    raw_chain = pd.read_parquet(raw_path)

    # ADR-0008 pre-flight gate: reject thin-data dates before any fit work.
    # Rejection is fail-soft and retained as an audit record via
    # chain_quality.json; no ssvi_params / surface_grid / no_arb parquets
    # are written, and the date is excluded from the aggregate.
    quality = assess_chain_quality(raw_chain)
    per_date = _per_date_dir(date_, processed_dir)
    _write_chain_quality_json(per_date, quality)
    if not quality.passes:
        # Clear any stale fit artefacts from a previous pre-gate run so
        # ``_is_cached`` does not later mistake a half-state for a
        # successful cached fit. Idempotent: ``missing_ok=True``.
        for name in ("ssvi_params.parquet", "surface_grid.parquet", "no_arb.parquet"):
            (per_date / name).unlink(missing_ok=True)
        duration = time.perf_counter() - t0
        result = DateResult(
            date=date_,
            success=False,
            error=quality.reason,
            duration_sec=float(duration),
            ssvi_params_path=None,
            surface_grid_path=None,
            no_arb_path=None,
            trigger_2_fired=False,
            chain_quality_rejected=True,
        )
        _write_result_json(per_date, result)
        return result

    try:
        forwards = extract_forward_discount(raw_chain)
        if forwards.empty:
            raise ValueError("forward extraction produced no usable expiries")

        chain_iv = _build_chain_iv(raw_chain, forwards, date_)
        if chain_iv.empty:
            raise ValueError("chain-IV frame empty after BS inversion")

        per_slice_df, _per_quote_df = fit_day_with_quotes(chain_iv)
        if len(per_slice_df) == 0:
            raise ValueError("no eligible slices after svi_day filter")

        ssvi_t0 = time.perf_counter()
        ssvi_params = calibrate_ssvi(per_slice_df, chain_iv)
        ssvi_seconds = time.perf_counter() - ssvi_t0

        inputs = _assemble_loss_inputs(
            chain_iv,
            ssvi_params.theta,
            t_min_years=30.0 / _DAYS_PER_YEAR,
            t_max_years=730.0 / _DAYS_PER_YEAR,
        )

        grid_df = evaluate_grid(ssvi_params, chain_iv)

        butterfly = check_butterfly(ssvi_params)
        calendar, _calendar_meta = check_calendar(ssvi_params)
        lee = check_lee_wings(ssvi_params)
        trigger_fired = bool(reversal_triggers(butterfly, calendar, lee))
    except Exception as e:  # noqa: BLE001 — fail-soft happens at run_dates layer
        duration = time.perf_counter() - t0
        result = DateResult(
            date=date_,
            success=False,
            error=f"{type(e).__name__}: {e}",
            duration_sec=duration,
            ssvi_params_path=None,
            surface_grid_path=None,
            no_arb_path=None,
            trigger_2_fired=False,
        )
        _write_result_json(_per_date_dir(date_, processed_dir), result)
        return result

    # Persist artefacts. ``per_date`` was already created by the gate's
    # chain_quality.json writer above; no second mkdir needed.
    ssvi_path = per_date / "ssvi_params.parquet"
    _ssvi_row(ssvi_params, ssvi_seconds, inputs, per_slice_df).to_parquet(ssvi_path, index=False)

    grid_path = per_date / "surface_grid.parquet"
    grid_df.to_parquet(grid_path, index=False)

    no_arb_path = per_date / "no_arb.parquet"
    _no_arb_long_form(butterfly, calendar, lee, date_).to_parquet(no_arb_path, index=False)

    plot_no_arb_diagnostics(
        ssvi_params, butterfly, calendar, lee, per_date / "plots" / "no_arb.png"
    )

    duration = time.perf_counter() - t0
    result = DateResult(
        date=date_,
        success=True,
        error=None,
        duration_sec=float(duration),
        ssvi_params_path=ssvi_path,
        surface_grid_path=grid_path,
        no_arb_path=no_arb_path,
        trigger_2_fired=trigger_fired,
    )
    _write_result_json(per_date, result)
    return result


# ---------------------------------------------------------------------------
# Aggregate builder + plot.
# ---------------------------------------------------------------------------


def _theta_quality_at_grid_tenor(ssvi_params: SsviParams, tenor_years: float) -> tuple[float, str]:
    """Linear-interpolate θ at a grid tenor; flag as ok / extrapolated."""
    T_rel, theta_rel = _reliable_theta_arrays(ssvi_params)
    if T_rel.size == 0:
        return float("nan"), "unreliable"
    interp = _theta_interpolator(ssvi_params)
    theta_val = float(interp(tenor_years))
    if T_rel.size >= 2 and (tenor_years < T_rel[0] or tenor_years > T_rel[-1]):
        return theta_val, "extrapolated"
    return theta_val, "ok"


def _aggregate_row_for_date(
    date_result: DateResult,
    processed_dir: Path,
) -> pd.DataFrame | None:
    """Build the per-date slice of the aggregate frame by reading the per-date
    parquets back from disk. Returns None when the date failed."""
    if not date_result.success:
        return None
    d = _per_date_dir(date_result.date, processed_dir)
    ssvi_df = pd.read_parquet(d / "ssvi_params.parquet")
    no_arb_df = pd.read_parquet(d / "no_arb.parquet")

    ssvi_params = _ssvi_params_from_disk(ssvi_df.iloc[0])

    # F3 long-form has check_name in {butterfly, calendar, lee}.
    butterfly_df = (
        no_arb_df.loc[no_arb_df["check_name"] == "butterfly"]
        .sort_values("T_days")
        .reset_index(drop=True)
    )
    calendar_df = (
        no_arb_df.loc[no_arb_df["check_name"] == "calendar"]
        .sort_values("pair_T_upper")
        .reset_index(drop=True)
    )
    lee_df = (
        no_arb_df.loc[no_arb_df["check_name"] == "lee"].sort_values("T_days").reset_index(drop=True)
    )

    sorted_tenors = sorted(T_GRID_DAYS)
    shortest_tenor = sorted_tenors[0]

    # Calendar Δw is keyed by the *upper* tenor of each consecutive pair.
    cal_by_upper: dict[int, float] = {
        int(row["pair_T_upper"]): float(row["residual"]) for _, row in calendar_df.iterrows()
    }

    rho = float(ssvi_df.iloc[0]["rho"])
    eta = float(ssvi_df.iloc[0]["eta"])
    gamma = float(ssvi_df.iloc[0]["gamma"])
    duration = float(date_result.duration_sec)
    trigger_fired = bool(date_result.trigger_2_fired)

    rows: list[dict[str, object]] = []
    for tenor_days in sorted_tenors:
        tenor_years = tenor_days / _DAYS_PER_YEAR
        theta_val, theta_quality = _theta_quality_at_grid_tenor(ssvi_params, tenor_years)

        butterfly_row = butterfly_df.loc[butterfly_df["T_days"] == float(tenor_days)]
        lee_row = lee_df.loc[lee_df["T_days"] == float(tenor_days)]

        if len(butterfly_row) == 0 or len(lee_row) == 0:
            # Defensive: skip tenors absent from F3 (shouldn't happen on
            # the canonical T_GRID_DAYS but keeps row count predictable).
            continue
        bf = butterfly_row.iloc[0]
        ll = lee_row.iloc[0]

        calendar_dw = (
            float("nan")
            if tenor_days == shortest_tenor
            else cal_by_upper.get(int(tenor_days), float("nan"))
        )

        rows.append(
            {
                "date": date_result.date,
                "tenor_days": int(tenor_days),
                "theta_t": float(theta_val),
                "theta_t_quality": str(theta_quality),
                "rho": rho,
                "eta": eta,
                "gamma": gamma,
                "lee_b_right": float(ll["b_right"]),
                "lee_b_left": float(ll["b_left"]),
                "lee_b_worst": float(ll["b_worst"]),
                "thm_4_2_i_metric": float(bf["curvature_metric_i"]),
                "thm_4_2_ii_metric": float(bf["curvature_metric_ii"]),
                "durrleman_min_g": float(bf["residual"]),
                "durrleman_frac_negative": float(bf["frac_negative"]),
                "calendar_min_delta_w": calendar_dw,
                "trigger_2_fired": trigger_fired,
                "duration_sec": duration,
            }
        )
    return pd.DataFrame(rows) if rows else None


def _ssvi_params_from_disk(row: pd.Series) -> SsviParams:
    """Reconstruct an SsviParams from the per-date single-row parquet."""
    theta_raw = json.loads(row["theta"])
    quality_raw = json.loads(row["theta_quality"])
    theta = {date.fromisoformat(k): float(v) for k, v in theta_raw.items()}
    quality = {date.fromisoformat(k): str(v) for k, v in quality_raw.items()}
    quote_date = (
        pd.Timestamp(row["quote_date"]).date()
        if not isinstance(row["quote_date"], date)
        else row["quote_date"]
    )
    return SsviParams(
        rho=float(row["rho"]),
        eta=float(row["eta"]),
        gamma=float(row["gamma"]),
        theta=theta,
        theta_quality=quality,
        quote_date=quote_date,
    )


def _build_aggregate(date_results: Sequence[DateResult], processed_dir: Path) -> pd.DataFrame:
    """Concatenate per-date rows for every successful date."""
    frames: list[pd.DataFrame] = []
    for r in date_results:
        slice_df = _aggregate_row_for_date(r, processed_dir)
        if slice_df is not None and len(slice_df) > 0:
            frames.append(slice_df)
    if not frames:
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True)


def _plot_aggregate(aggregate_df: pd.DataFrame, out_path: Path) -> None:
    """Six-panel multi-date summary plot."""
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib import colormaps
    from matplotlib.axes import Axes
    from matplotlib.colors import Normalize
    from matplotlib.ticker import FuncFormatter, MaxNLocator

    from volsurface.viz.style import apply_style

    apply_style()

    if len(aggregate_df) == 0:
        logger.warning("aggregate plot skipped — empty dataframe")
        return

    per_date = (
        aggregate_df.drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)
    )
    dates = per_date["date"].tolist()
    date_strs = [d.isoformat() if isinstance(d, date) else str(d) for d in dates]
    dates_dt = pd.to_datetime(per_date["date"])

    def _apply_date_axis(ax: Axes) -> None:
        # Quarterly majors + monthly minors keep tick density readable across
        # a multi-year daily series; without this the 500-day arange used to
        # drive set_xticks produced an unreadable black bar of overlapping
        # labels under each panel. Rotation is applied via tick_params (not
        # plt.setp on get_xticklabels) so that it survives the draw-time tick
        # regeneration triggered by the new locator.
        ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=[1, 4, 7, 10]))
        ax.xaxis.set_minor_locator(mdates.MonthLocator())
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
        ax.tick_params(axis="x", rotation=30, labelsize=8)

    fig = plt.figure(figsize=(15, 12))
    gs = fig.add_gridspec(3, 3, hspace=0.55, wspace=0.30)
    ax_rho = fig.add_subplot(gs[0, 0])
    ax_eta = fig.add_subplot(gs[0, 1])
    ax_gamma = fig.add_subplot(gs[0, 2])
    ax_theta = fig.add_subplot(gs[1, :])
    ax_lee = fig.add_subplot(gs[2, 0:2])
    ax_trig = fig.add_subplot(gs[2, 2])

    ax_rho.plot(dates_dt, per_date["rho"], marker="o", lw=1.4, color="tab:blue")
    ax_rho.set_title("ρ across dates")
    _apply_date_axis(ax_rho)
    ax_rho.grid(True, alpha=0.3)

    ax_eta.plot(dates_dt, per_date["eta"], marker="o", lw=1.4, color="tab:orange")
    ax_eta.set_title("η across dates")
    _apply_date_axis(ax_eta)
    ax_eta.grid(True, alpha=0.3)

    ax_gamma.plot(dates_dt, per_date["gamma"], marker="o", lw=1.4, color="tab:green")
    ax_gamma.set_title("γ across dates")
    _apply_date_axis(ax_gamma)
    ax_gamma.grid(True, alpha=0.3)

    # θ heatmap: rows = date, cols = tenor.
    theta_pivot = aggregate_df.pivot(index="date", columns="tenor_days", values="theta_t").reindex(  # noqa: PD010
        index=dates, columns=sorted(T_GRID_DAYS)
    )
    finite_vals = theta_pivot.to_numpy()
    finite_vals = finite_vals[np.isfinite(finite_vals)]
    if finite_vals.size > 0:
        norm = Normalize(vmin=float(finite_vals.min()), vmax=float(finite_vals.max()))
    else:
        norm = Normalize(vmin=0.0, vmax=1.0)
    im = ax_theta.imshow(
        theta_pivot.to_numpy(),
        aspect="auto",
        cmap=colormaps["viridis"],
        norm=norm,
        origin="lower",
    )
    # Heatmap uses imshow with positional integer y-indexing, so the date
    # axis is not date-native (cannot use mdates locators directly as on the
    # other panels). Same defect as J1.5 x-axis: 500 set_yticklabels stack
    # into a black bar. Mirror the J1.5 fix via MaxNLocator(~8 bins) +
    # FuncFormatter mapping integer-tick → date label.
    ax_theta.yaxis.set_major_locator(MaxNLocator(nbins=8, integer=True))
    ax_theta.yaxis.set_major_formatter(
        FuncFormatter(lambda i, _: dates[int(i)].strftime("%Y-%m") if 0 <= i < len(dates) else "")
    )
    ax_theta.tick_params(axis="y", labelrotation=0, labelsize=8)
    ax_theta.set_xticks(np.arange(len(theta_pivot.columns)))
    ax_theta.set_xticklabels([f"{t}d" for t in theta_pivot.columns], fontsize=8)
    ax_theta.set_title("θ_T heatmap (date × tenor)")
    fig.colorbar(im, ax=ax_theta, shrink=0.85, label="θ_T")

    # Max lee_b_worst per date (worst across the six tenors).
    worst = aggregate_df.groupby("date")["lee_b_worst"].max().reindex(dates).to_numpy()
    ax_lee.bar(dates_dt, worst, color="tab:purple", edgecolor="black", lw=0.5)
    ax_lee.axhline(2.0, color="black", lw=0.8, ls="--", alpha=0.7, label="Lee bound = 2")
    _apply_date_axis(ax_lee)
    ax_lee.set_ylabel("max b_worst across tenors")
    ax_lee.set_title("Lee b_worst per date (max across tenors)")
    ax_lee.grid(True, axis="y", alpha=0.3)
    ax_lee.legend(fontsize=8)

    trigger_vals = per_date["trigger_2_fired"].astype(int).to_numpy()
    colours = ["tab:red" if v else "tab:green" for v in trigger_vals]
    ax_trig.bar(dates_dt, trigger_vals, color=colours, edgecolor="black", lw=0.5)
    _apply_date_axis(ax_trig)
    ax_trig.set_yticks([0, 1])
    ax_trig.set_yticklabels(["no", "FIRED"])
    ax_trig.set_title("ADR-0003 trigger-2 per date")

    fig.suptitle(
        f"Slice G — multi-date aggregate ({date_strs[0]} → {date_strs[-1]}, " f"n={len(per_date)})",
        fontsize=13,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=120, bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------
# Public top-level entry: run_dates.
# ---------------------------------------------------------------------------


def run_dates(
    dates: Sequence[date],
    *,
    fail_soft: bool = True,
    overwrite: bool = False,
    write_aggregate: bool = True,
    raw_dir: Path | None = None,
    processed_dir: Path | None = None,
    plots_dir: Path | None = None,
) -> PipelineResult:
    """Run the F1 → F2 → F3 cascade for every date in ``dates``.

    Per-date failures with ``fail_soft=True`` produce a DateResult with
    ``success=False`` and a populated ``error`` field; the loop continues.
    With ``fail_soft=False`` the first exception re-raises after the
    per-date result.json has been persisted (so the partial state is
    inspectable on disk).
    """
    raw_dir = raw_dir or _DEFAULT_RAW_DIR
    processed_dir = processed_dir or _DEFAULT_PROCESSED_DIR
    plots_dir = plots_dir or _DEFAULT_PLOTS_DIR

    dates_tuple = tuple(dates)
    if len(dates_tuple) == 0:
        return PipelineResult(
            dates_attempted=(),
            date_results=(),
            aggregate_path=None,
            aggregate_plot_path=None,
        )

    results: list[DateResult] = []
    for d in dates_tuple:
        r = run_one_date(
            d,
            overwrite=overwrite,
            raw_dir=raw_dir,
            processed_dir=processed_dir,
            plots_dir=plots_dir,
        )
        results.append(r)
        if not r.success and not fail_soft:
            raise RuntimeError(
                f"run_dates fail_soft=False: date {d.isoformat()} failed with "
                f"error={r.error!r}. Partial results: {len(results)}/{len(dates_tuple)}."
            )

    aggregate_path: Path | None = None
    aggregate_plot_path: Path | None = None
    if write_aggregate:
        agg_df = _build_aggregate(results, processed_dir)
        if len(agg_df) > 0:
            first = min(r.date for r in results if r.success)
            last = max(r.date for r in results if r.success)
            processed_dir.mkdir(parents=True, exist_ok=True)
            aggregate_path = (
                processed_dir / f"aggregate_{first.isoformat()}_{last.isoformat()}.parquet"
            )
            agg_df.to_parquet(aggregate_path, index=False)
            plots_dir.mkdir(parents=True, exist_ok=True)
            aggregate_plot_path = (
                plots_dir / f"aggregate_{first.isoformat()}_{last.isoformat()}.png"
            )
            _plot_aggregate(agg_df, aggregate_plot_path)

    return PipelineResult(
        dates_attempted=dates_tuple,
        date_results=tuple(results),
        aggregate_path=aggregate_path,
        aggregate_plot_path=aggregate_plot_path,
    )
