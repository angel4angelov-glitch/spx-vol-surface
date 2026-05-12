"""Slice F3 CLI — static no-arbitrage diagnostics on a calibrated SSVI surface.

Loads ``data/processed/ssvi_<date>.parquet``, re-hydrates ``SsviParams``,
runs the three F3 checks (butterfly via Durrleman's g(k) + Theorem 4.2
closed-form cross-check; calendar via empirical Δw(k) + Theorem 4.1;
Lee wing slopes), prints three summary tables, and — gated on no
Reversal Trigger 2 firing — writes a long-form parquet artefact and a
three-panel diagnostic PNG.

Reversal Trigger 2 (math note §10): any of the following stops the slice
from landing silently and prints a loud message instead.
  1. Calendar fail anywhere.
  2. Durrleman g(k) < 0 at any T.
  3. Lee b_worst > 2 at any T.
  4. Thm 4.2 (i)+(ii) PASS together with Durrleman FAIL at the same T
     (the (PASS, FAIL) row of §6.1's truth table).
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

from volsurface.fit.no_arbitrage import (
    ButterflyResult,
    CalendarPairResult,
    LeeResult,
    check_butterfly,
    check_calendar,
    check_lee_wings,
    plot_no_arb_diagnostics,
    reversal_triggers,
)
from volsurface.fit.surface_grid import _ssvi_params_from_parquet

# ---------------------------------------------------------------------------
# Helpers.
# ---------------------------------------------------------------------------


def _default_processed_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "processed"


def _default_plots_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "plots"


def _print_butterfly_table(results: list[ButterflyResult]) -> None:
    print("=" * 100)
    print("CHECK 1 — Butterfly (Durrleman g(k) + Thm 4.2 (i)+(ii) cross-check)")
    print("-" * 100)
    print(
        f"{'T_days':>7}  {'min_g':>12}  {'k_argmin':>9}  {'frac_neg':>9}  "
        f"{'g_pass':>7}  {'Thm4.2(i)':>10}  {'pass(i)':>8}  "
        f"{'Thm4.2(ii)':>11}  {'pass(ii)':>9}"
    )
    for r in results:
        print(
            f"{r.T_days:>7d}  {r.min_g:>12.4e}  {r.k_argmin:>+9.4f}  "
            f"{r.frac_negative:>9.4f}  {str(r.pass_flag):>7s}  "
            f"{r.curvature_metric_i:>10.4f}  {str(r.curvature_pass_i):>8s}  "
            f"{r.curvature_metric_ii:>11.4f}  {str(r.curvature_pass_ii):>9s}"
        )


def _print_calendar_table(results: list[CalendarPairResult], meta: dict[str, float | bool]) -> None:
    print("=" * 100)
    print("CHECK 2 — Calendar (empirical Δw + Theorem 4.1 sufficient bound)")
    print("-" * 100)
    print(f"{'T_lower':>8}  {'T_upper':>8}  {'min_Δw':>12}  " f"{'k_argmin':>9}  {'pass':>6}")
    for r in results:
        print(
            f"{r.T_lower_days:>8d}  {r.T_upper_days:>8d}  "
            f"{r.min_delta_w:>12.4e}  {r.k_argmin:>+9.4f}  {str(r.pass_flag):>6s}"
        )
    print(
        f"\n  Theorem 4.1 metric  η·(1+|ρ|) = {meta['theorem_4_1_metric']:.4f}  "
        f"≤ 2.00  ⇒  {'PASS' if meta['theorem_4_1_pass'] else 'FAIL'}"
    )
    print(f"  θ_T isotonic monotone: {meta['theta_monotone']}")


def _print_lee_table(results: list[LeeResult]) -> None:
    print("=" * 100)
    print("CHECK 3 — Lee wing asymptotes per T (PCA-readiness gate)")
    print("-" * 100)
    print(
        f"{'T_days':>7}  {'b_right':>9}  {'b_left':>9}  {'b_worst':>9}  "
        f"{'pass_R':>7}  {'pass_L':>7}  {'pass_W':>7}"
    )
    for r in results:
        print(
            f"{r.T_days:>7d}  {r.b_right:>9.4f}  {r.b_left:>9.4f}  {r.b_worst:>9.4f}  "
            f"{str(r.pass_right):>7s}  {str(r.pass_left):>7s}  {str(r.pass_worst):>7s}"
        )


# ---------------------------------------------------------------------------
# Long-form parquet builder.
# ---------------------------------------------------------------------------


def _to_long_form(
    butterfly: list[ButterflyResult],
    calendar: list[CalendarPairResult],
    lee: list[LeeResult],
    quote_date: date,
) -> pd.DataFrame:
    """Long-form output: one row per per-T or per-pair result, with
    check-specific columns filled and the rest left null."""
    rows: list[dict[str, object]] = []
    for r in butterfly:
        rows.append(
            {
                "quote_date": quote_date,
                "check_name": "butterfly",
                "T_days": int(r.T_days),
                "pair_T_lower": None,
                "pair_T_upper": None,
                "k_argmin": float(r.k_argmin),
                "residual": float(r.min_g),
                "pass_flag": bool(r.pass_flag),
                "frac_negative": float(r.frac_negative),
                "curvature_metric_i": float(r.curvature_metric_i),
                "curvature_metric_ii": float(r.curvature_metric_ii),
                "curvature_pass_i": bool(r.curvature_pass_i),
                "curvature_pass_ii": bool(r.curvature_pass_ii),
                "b_right": None,
                "b_left": None,
                "b_worst": None,
                "pass_right": None,
                "pass_left": None,
                "pass_worst": None,
            }
        )
    for r in calendar:
        rows.append(
            {
                "quote_date": quote_date,
                "check_name": "calendar",
                "T_days": None,
                "pair_T_lower": int(r.T_lower_days),
                "pair_T_upper": int(r.T_upper_days),
                "k_argmin": float(r.k_argmin),
                "residual": float(r.min_delta_w),
                "pass_flag": bool(r.pass_flag),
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
    for r in lee:
        rows.append(
            {
                "quote_date": quote_date,
                "check_name": "lee",
                "T_days": int(r.T_days),
                "pair_T_lower": None,
                "pair_T_upper": None,
                "k_argmin": None,
                "residual": None,
                "pass_flag": bool(r.pass_worst),
                "frac_negative": None,
                "curvature_metric_i": None,
                "curvature_metric_ii": None,
                "curvature_pass_i": None,
                "curvature_pass_ii": None,
                "b_right": float(r.b_right),
                "b_left": float(r.b_left),
                "b_worst": float(r.b_worst),
                "pass_right": bool(r.pass_right),
                "pass_left": bool(r.pass_left),
                "pass_worst": bool(r.pass_worst),
            }
        )
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# CLI.
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Slice F3: static no-arbitrage diagnostics on a calibrated SSVI surface.",
    )
    parser.add_argument(
        "--ssvi",
        type=Path,
        required=True,
        help="Slice F1 SSVI parquet (one row).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output directory for the parquet. Default: <repo>/data/processed.",
    )
    parser.add_argument(
        "--plot-dir",
        type=Path,
        default=None,
        help="Plot output directory. Default: <repo>/plots.",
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
    quote_date = args.date if args.date is not None else ssvi_params.quote_date

    butterfly = check_butterfly(ssvi_params)
    calendar, calendar_meta = check_calendar(ssvi_params)
    lee = check_lee_wings(ssvi_params)

    print(
        f"\nSlice F3 — no-arb diagnostics for SSVI fit on {quote_date}\n"
        f"  ρ = {ssvi_params.rho:+.6f}   η = {ssvi_params.eta:.6f}   "
        f"γ = {ssvi_params.gamma:.6f}\n"
    )
    _print_butterfly_table(butterfly)
    _print_calendar_table(calendar, calendar_meta)
    _print_lee_table(lee)

    triggers = reversal_triggers(butterfly, calendar, lee)
    print("=" * 100)
    if triggers:
        print("ADR 0003 REVERSAL TRIGGER 2: investigate")
        for t in triggers:
            print(f"  - {t}")
        print(
            "\nNo parquet or plot written. Per math note §10 the surface needs "
            "human review before downstream consumers (PCA, stress) trust it."
        )
        return 1

    print("Verdict: F1 surface is arb-free across the full ADR-0004 grid per math note §5.2.")

    out_dir = args.out if args.out is not None else _default_processed_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"no_arb_{quote_date.isoformat()}.parquet"
    long_df = _to_long_form(butterfly, calendar, lee, quote_date)
    long_df.to_parquet(out_path, index=False)
    print(f"[no_arbitrage] wrote {out_path}", file=sys.stderr)

    if not args.no_plot:
        plots_dir = args.plot_dir if args.plot_dir is not None else _default_plots_dir()
        plot_path = plots_dir / f"no_arb_{quote_date.isoformat()}.png"
        plot_no_arb_diagnostics(ssvi_params, butterfly, calendar, lee, plot_path)
        print(f"[no_arbitrage] wrote {plot_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
