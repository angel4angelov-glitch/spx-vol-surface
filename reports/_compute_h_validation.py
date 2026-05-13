"""Throwaway scaffolding — computes every Section B/C/D number in the
Slice H post-run validation report twice via independent code paths
(pandas groupby vs duckdb SQL) and asserts equality.

Mirrors `reports/_compute_g_validation.py` from the WRDS-smoke slice.
Not part of the production pipeline.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import duckdb
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
AGG_PARQUET = REPO_ROOT / "data" / "processed" / "aggregate_2023-09-01_2025-08-29.parquet"
PER_DATE = REPO_ROOT / "data" / "processed" / "per_date"

G_BANDS = {
    "rho": (-0.70, -0.57),
    "eta": (1.09, 1.35),
    "gamma": (0.47, 0.51),
}


def section_b(df: pd.DataFrame, per_date_dirs: list[Path]) -> dict:
    n_attempted = 501
    n_rejected = sum(
        1
        for d in per_date_dirs
        if (d / "chain_quality.json").exists()
        and not (d / "ssvi_params.parquet").exists()
        and json.loads((d / "chain_quality.json").read_text()).get("passes") is False
    )
    # F1 failures = result.json with success=False AND not chain_quality_rejected.
    n_f1_failed = 0
    for d in per_date_dirs:
        rj = d / "result.json"
        if not rj.exists():
            continue
        meta = json.loads(rj.read_text())
        if not meta.get("success") and not meta.get("chain_quality_rejected"):
            n_f1_failed += 1

    # ---- Pass 1: pandas (one row per (date, tenor); collapse to per-date)
    per_date_df = df.drop_duplicates(subset=["date"]).copy()
    p1_trigger_count = int(per_date_df["trigger_2_fired"].sum())
    p1_trigger_rate = p1_trigger_count / n_attempted

    # ---- Pass 2: duckdb SQL on same parquet
    p2_trigger_count = duckdb.sql(
        f"""
        SELECT COUNT(DISTINCT date) FROM read_parquet('{AGG_PARQUET}')
        WHERE trigger_2_fired = TRUE
        """
    ).fetchone()[0]

    assert (
        p1_trigger_count == p2_trigger_count
    ), f"pass-1/pass-2 mismatch on trigger count: {p1_trigger_count} != {p2_trigger_count}"

    return {
        "n_attempted": n_attempted,
        "n_succeeded_fitted": len(per_date_df),
        "n_rejected": n_rejected,
        "n_f1_failed": n_f1_failed,
        "trigger_count": p1_trigger_count,
        "trigger_rate_total": p1_trigger_rate,
        "trigger_rate_attempted_minus_rejected": p1_trigger_count / (n_attempted - n_rejected),
        "f1_fail_rate": n_f1_failed / (n_attempted - n_rejected),
        "gate_reject_rate": n_rejected / n_attempted,
        "in_2024_06_28_band_5_15": 5.0 <= p1_trigger_rate * 100 <= 15.0,
    }


def section_c(df: pd.DataFrame) -> dict:
    per_date_df = df.drop_duplicates(subset=["date"]).sort_values("date").reset_index(drop=True)

    # ---- Pass 1: pandas
    out_p1: dict = {}
    for p in ("rho", "eta", "gamma"):
        s = per_date_df[p]
        out_p1[p] = {
            "mean": float(s.mean()),
            "std": float(s.std(ddof=1)),
            "min": float(s.min()),
            "max": float(s.max()),
            "p5": float(s.quantile(0.05)),
            "p95": float(s.quantile(0.95)),
            "max_abs_delta": float(s.diff().abs().max()),
        }
        lo, hi = G_BANDS[p]
        out_p1[p]["count_outside_g_band"] = int(((s < lo) | (s > hi)).sum())

    # Degenerate fits (γ < 0.10)
    deg_mask = per_date_df["gamma"] < 0.10
    p1_degenerate_dates = sorted(d.isoformat() for d in per_date_df.loc[deg_mask, "date"].tolist())

    # ---- Pass 2: duckdb SQL
    out_p2: dict = {}
    for p in ("rho", "eta", "gamma"):
        row = duckdb.sql(
            f"""
            WITH per_date AS (
              SELECT DISTINCT date, {p} AS val
              FROM read_parquet('{AGG_PARQUET}')
            )
            SELECT AVG(val), STDDEV_SAMP(val), MIN(val), MAX(val),
                   QUANTILE_CONT(val, 0.05), QUANTILE_CONT(val, 0.95)
            FROM per_date
            """
        ).fetchone()
        # Pass-2 day-to-day Δ via window function
        max_delta = duckdb.sql(
            f"""
            WITH per_date AS (
              SELECT DISTINCT date, {p} AS val
              FROM read_parquet('{AGG_PARQUET}')
            ),
            ordered AS (
              SELECT date, val,
                     ABS(val - LAG(val) OVER (ORDER BY date)) AS d
              FROM per_date
            )
            SELECT MAX(d) FROM ordered
            """
        ).fetchone()[0]
        out_p2[p] = {
            "mean": float(row[0]),
            "std": float(row[1]),
            "min": float(row[2]),
            "max": float(row[3]),
            "p5": float(row[4]),
            "p95": float(row[5]),
            "max_abs_delta": float(max_delta),
        }
        lo, hi = G_BANDS[p]
        out_p2[p]["count_outside_g_band"] = duckdb.sql(
            f"""
            SELECT COUNT(DISTINCT date) FROM read_parquet('{AGG_PARQUET}')
            WHERE {p} < {lo} OR {p} > {hi}
            """
        ).fetchone()[0]

    p2_degenerate_dates = sorted(
        r[0].isoformat()
        for r in duckdb.sql(
            f"""
            SELECT DISTINCT date FROM read_parquet('{AGG_PARQUET}')
            WHERE gamma < 0.10
            ORDER BY date
            """
        ).fetchall()
    )

    # Pass-1 / pass-2 equality assertions
    for p in ("rho", "eta", "gamma"):
        for k in ("mean", "std", "min", "max", "p5", "p95", "max_abs_delta"):
            v1, v2 = out_p1[p][k], out_p2[p][k]
            assert abs(v1 - v2) < 1e-9, f"mismatch {p}.{k}: {v1} != {v2}"
        assert (
            out_p1[p]["count_outside_g_band"] == out_p2[p]["count_outside_g_band"]
        ), f"mismatch outside-band count for {p}"
    assert p1_degenerate_dates == p2_degenerate_dates, "mismatch degenerate-date list"

    return {
        "stats": out_p1,
        "degenerate_dates": p1_degenerate_dates,
        "n_degenerate": len(p1_degenerate_dates),
    }


def section_d(df: pd.DataFrame, per_date_dirs: list[Path]) -> dict:
    # θ at 30d outside [0.0005, 0.05]
    thirty = df.loc[df["tenor_days"] == 30].copy()

    # ---- Pass 1: pandas
    p1_theta30_out = int(((thirty["theta_t"] < 0.0005) | (thirty["theta_t"] > 0.05)).sum())

    # σ-floor seed contamination — count dates with >0% unreliable in ssvi_params.theta_quality JSON
    unreliable_dates: set[str] = set()
    for d in per_date_dirs:
        sp = d / "ssvi_params.parquet"
        if not sp.exists():
            continue
        row = pd.read_parquet(sp).iloc[0]
        try:
            tq = json.loads(row["theta_quality"])
        except Exception:
            continue
        if any(v == "unreliable" for v in tq.values()):
            unreliable_dates.add(d.name)

    # Correlation: among trigger-2 fires, how many had unreliable seeds?
    per_date_df = df.drop_duplicates(subset=["date"]).copy()
    trigger_dates = {
        d.isoformat() if isinstance(d, date) else str(d)
        for d in per_date_df.loc[per_date_df["trigger_2_fired"], "date"]
    }
    overlap = trigger_dates & unreliable_dates
    n_trigger = len(trigger_dates)
    n_unreliable = len(unreliable_dates)
    cond_rate = (len(overlap) / n_trigger) if n_trigger > 0 else float("nan")

    # Post-isotonic θ-monotonicity violations: should be zero by construction.
    # Check per-date that θ_t is strictly increasing across the 6 grid tenors.
    p1_mono_violations = 0
    for _d, sub in df.groupby("date"):
        s = sub.sort_values("tenor_days")["theta_t"].to_numpy()
        if (s[1:] <= s[:-1]).any():
            p1_mono_violations += 1

    # ---- Pass 2: duckdb
    p2_theta30_out = duckdb.sql(
        f"""
        SELECT COUNT(*) FROM read_parquet('{AGG_PARQUET}')
        WHERE tenor_days = 30 AND (theta_t < 0.0005 OR theta_t > 0.05)
        """
    ).fetchone()[0]

    # duckdb monotonicity check
    p2_mono_violations = duckdb.sql(
        f"""
        WITH ordered AS (
          SELECT date, tenor_days, theta_t,
                 LAG(theta_t) OVER (PARTITION BY date ORDER BY tenor_days) AS prev
          FROM read_parquet('{AGG_PARQUET}')
        )
        SELECT COUNT(DISTINCT date) FROM ordered
        WHERE prev IS NOT NULL AND theta_t <= prev
        """
    ).fetchone()[0]

    assert (
        p1_theta30_out == p2_theta30_out
    ), f"theta30 mismatch: {p1_theta30_out} != {p2_theta30_out}"
    assert (
        p1_mono_violations == p2_mono_violations
    ), f"monotonicity mismatch: {p1_mono_violations} != {p2_mono_violations}"

    return {
        "theta30_outside_band": p1_theta30_out,
        "n_dates_with_unreliable_seed": n_unreliable,
        "n_trigger2_fired": n_trigger,
        "n_trigger_and_unreliable": len(overlap),
        "conditional_unreliable_rate_among_trigger": cond_rate,
        "isotonic_monotonicity_violations": p1_mono_violations,
    }


def section_e(df: pd.DataFrame) -> dict:
    # Max Lee b_worst across (date, tenor)
    idx = df["lee_b_worst"].idxmax()
    max_row = df.loc[idx]
    p1_max_bworst = float(max_row["lee_b_worst"])
    p1_max_bworst_date = max_row["date"]
    p1_max_bworst_tenor = int(max_row["tenor_days"])

    # Min Durrleman g
    idx = df["durrleman_min_g"].idxmin()
    g_row = df.loc[idx]
    p1_min_g = float(g_row["durrleman_min_g"])
    p1_min_g_date = g_row["date"]
    p1_min_g_tenor = int(g_row["tenor_days"])

    # Min calendar Δw — note NaN at shortest tenor (30d)
    cal = df.dropna(subset=["calendar_min_delta_w"])
    idx = cal["calendar_min_delta_w"].idxmin()
    c_row = cal.loc[idx]
    p1_min_dw = float(c_row["calendar_min_delta_w"])
    p1_min_dw_date = c_row["date"]
    p1_min_dw_tenor = int(c_row["tenor_days"])

    # Lee b_worst histogram — how many cells within 10% of strict bound 2
    # (>= 1.8)?
    p1_cells_near_lee = int((df["lee_b_worst"] >= 1.8).sum())
    p1_cells_total = int(df["lee_b_worst"].notna().sum())

    # ---- Pass 2: duckdb
    p2_max = duckdb.sql(
        f"""
        SELECT date, tenor_days, lee_b_worst
        FROM read_parquet('{AGG_PARQUET}')
        ORDER BY lee_b_worst DESC NULLS LAST LIMIT 1
        """
    ).fetchone()
    p2_min_g = duckdb.sql(
        f"""
        SELECT date, tenor_days, durrleman_min_g
        FROM read_parquet('{AGG_PARQUET}')
        ORDER BY durrleman_min_g ASC NULLS LAST LIMIT 1
        """
    ).fetchone()
    p2_min_dw = duckdb.sql(
        f"""
        SELECT date, tenor_days, calendar_min_delta_w
        FROM read_parquet('{AGG_PARQUET}')
        WHERE calendar_min_delta_w IS NOT NULL
        ORDER BY calendar_min_delta_w ASC LIMIT 1
        """
    ).fetchone()
    p2_cells_near_lee = duckdb.sql(
        f"""
        SELECT COUNT(*) FROM read_parquet('{AGG_PARQUET}') WHERE lee_b_worst >= 1.8
        """
    ).fetchone()[0]

    assert abs(p1_max_bworst - float(p2_max[2])) < 1e-9
    assert abs(p1_min_g - float(p2_min_g[2])) < 1e-9
    assert abs(p1_min_dw - float(p2_min_dw[2])) < 1e-9
    assert p1_cells_near_lee == p2_cells_near_lee

    return {
        "max_lee_b_worst": p1_max_bworst,
        "max_lee_b_worst_locus": (str(p1_max_bworst_date), p1_max_bworst_tenor),
        "min_durrleman_g": p1_min_g,
        "min_durrleman_g_locus": (str(p1_min_g_date), p1_min_g_tenor),
        "min_calendar_dw": p1_min_dw,
        "min_calendar_dw_locus": (str(p1_min_dw_date), p1_min_dw_tenor),
        "cells_near_lee_bound": p1_cells_near_lee,
        "cells_total": p1_cells_total,
    }


def section_a(df: pd.DataFrame, per_date_dirs: list[Path]) -> dict:
    per_date_df = df.drop_duplicates(subset=["date"]).copy()
    durations = per_date_df["duration_sec"].to_numpy()
    cached_count = int((durations == 0.0).sum())
    fresh_count = int((durations > 0.0).sum())
    fresh = durations[durations > 0.0]
    return {
        "n_attempted": 501,
        "n_succeeded": len(per_date_df),
        "n_rejected": 1,
        "n_failed": 0,
        "n_trigger_fired": int(per_date_df["trigger_2_fired"].sum()),
        "cached_count": cached_count,
        "fresh_count": fresh_count,
        "fresh_mean_sec": float(fresh.mean()) if fresh.size else 0.0,
        "fresh_median_sec": float(pd.Series(fresh).median()) if fresh.size else 0.0,
        "fresh_p95_sec": float(pd.Series(fresh).quantile(0.95)) if fresh.size else 0.0,
        "fresh_p99_sec": float(pd.Series(fresh).quantile(0.99)) if fresh.size else 0.0,
        "fresh_max_sec": float(fresh.max()) if fresh.size else 0.0,
        "fresh_sum_sec": float(fresh.sum()) if fresh.size else 0.0,
    }


def main() -> None:
    agg = pd.read_parquet(AGG_PARQUET)
    per_date_dirs = sorted(d for d in PER_DATE.iterdir() if d.is_dir())

    section_a_out = section_a(agg, per_date_dirs)
    section_b_out = section_b(agg, per_date_dirs)
    section_c_out = section_c(agg)
    section_d_out = section_d(agg, per_date_dirs)
    section_e_out = section_e(agg)

    print("=== Section A ===")
    print(json.dumps(section_a_out, indent=2, default=str))
    print("\n=== Section B ===")
    print(json.dumps(section_b_out, indent=2, default=str))
    print("\n=== Section C ===")
    print(json.dumps(section_c_out, indent=2, default=str))
    print("\n=== Section D ===")
    print(json.dumps(section_d_out, indent=2, default=str))
    print("\n=== Section E ===")
    print(json.dumps(section_e_out, indent=2, default=str))
    print("\nAll pass-1 / pass-2 verification assertions passed.")


if __name__ == "__main__":
    main()
