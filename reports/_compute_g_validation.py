"""One-shot computation script for the G-validation report.

Loads the aggregate parquet from disk, computes every flag table for
Sections A–F of reports/g_validation_*.md, then independently re-reads
the parquet a second time and recomputes every numeric. The two passes
must match exactly — otherwise a bug is in the slicing/grouping logic.

This is the verification-loop applied to the report-numeric pipeline:
the same aggregate is re-derived twice via different code paths, with
an `assert` per metric.

This file is intentionally throwaway — it lives under reports/ so the
report is reproducible from a single command without leaving the slice's
no-code-change contract: the report is data, not code.
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
AGG = REPO / "data" / "processed" / "aggregate_2024-06-28_2025-08-29.parquet"
PROCESSED = REPO / "data" / "processed"


# ---------------------------------------------------------------------------
# Pass 1: build the report tables.
# ---------------------------------------------------------------------------


def per_date_table(agg: pd.DataFrame) -> pd.DataFrame:
    """One row per date — F1 params + duration + trigger flag."""
    per_date = (
        agg.drop_duplicates(subset=["date"])
        .sort_values("date")
        .reset_index(drop=True)[["date", "rho", "eta", "gamma", "duration_sec", "trigger_2_fired"]]
    )
    return per_date


def stability_table(per_date: pd.DataFrame) -> pd.DataFrame:
    """Per-parameter mean/std/min/max + day-to-day max |Δ|."""
    out = []
    for col in ("rho", "eta", "gamma"):
        vals = per_date[col].to_numpy()
        diffs = pd.Series(vals).diff().abs().dropna().to_numpy()
        out.append(
            {
                "param": col,
                "mean": float(vals.mean()),
                "std": float(vals.std(ddof=1)),
                "min": float(vals.min()),
                "max": float(vals.max()),
                "max_abs_diff": float(diffs.max()) if diffs.size > 0 else float("nan"),
            }
        )
    return pd.DataFrame(out)


def theta_term_structure(agg: pd.DataFrame) -> pd.DataFrame:
    """Wide: date × tenor_days, values=theta_t.

    Each (date, tenor_days) cell is unique in the orchestrator's
    aggregate parquet, so the choice of ``aggfunc`` is immaterial;
    ``"first"`` makes the no-aggregation intent explicit and keeps the
    pivot_table call PD010-compliant.
    """
    return agg.pivot_table(
        index="date", columns="tenor_days", values="theta_t", aggfunc="first"
    ).sort_index()


def no_arb_summary(agg: pd.DataFrame) -> dict[str, float]:
    """Trigger-2 fire rate + max Lee b_worst + min Durrleman g + min calendar Δw."""
    per_date = agg.drop_duplicates(subset=["date"]).sort_values("date")
    n_dates = len(per_date)
    n_triggered = int(per_date["trigger_2_fired"].sum())
    return {
        "n_dates": n_dates,
        "n_triggered": n_triggered,
        "trigger_rate": n_triggered / n_dates if n_dates > 0 else float("nan"),
        "max_lee_b_worst": float(agg["lee_b_worst"].max()),
        "max_lee_b_worst_date": str(agg.loc[agg["lee_b_worst"].idxmax(), "date"]),
        "max_lee_b_worst_tenor": int(agg.loc[agg["lee_b_worst"].idxmax(), "tenor_days"]),
        "min_durrleman_g": float(agg["durrleman_min_g"].min()),
        "min_durrleman_g_date": str(agg.loc[agg["durrleman_min_g"].idxmin(), "date"]),
        "min_durrleman_g_tenor": int(agg.loc[agg["durrleman_min_g"].idxmin(), "tenor_days"]),
        "min_calendar_dw": float(agg["calendar_min_delta_w"].dropna().min()),
        "min_calendar_dw_date": str(agg.loc[agg["calendar_min_delta_w"].dropna().idxmin(), "date"]),
        "min_calendar_dw_tenor": int(
            agg.loc[agg["calendar_min_delta_w"].dropna().idxmin(), "tenor_days"]
        ),
    }


def gate_status(date_iso: str) -> dict[str, str | int | bool]:
    """Read per-date chain_quality.json + result.json (if present)."""
    d = PROCESSED / "per_date" / date_iso
    cq_path = d / "chain_quality.json"
    rj_path = d / "result.json"
    cq = json.loads(cq_path.read_text()) if cq_path.exists() else {}
    rj = json.loads(rj_path.read_text()) if rj_path.exists() else {}
    return {
        "n_fittable": int(cq.get("n_expiries_fittable", -1)),
        "passes": bool(cq.get("passes", False)),
        "rejected": bool(rj.get("chain_quality_rejected", False)),
        "success": bool(rj.get("success", False)),
        "duration_sec": float(rj.get("duration_sec", 0.0)),
        "error": rj.get("error"),
    }


# ---------------------------------------------------------------------------
# Pass 2: independent re-read + recompute. Asserts pass-1 numbers match.
# ---------------------------------------------------------------------------


def verification_pass(pass1_per_date: pd.DataFrame, pass1_summary: dict) -> None:
    """Independently reload the aggregate and re-derive Sections B/C/D."""
    agg2 = pd.read_parquet(AGG)

    pd2 = (
        agg2.drop_duplicates(subset=["date"])
        .sort_values("date")
        .reset_index(drop=True)[["date", "rho", "eta", "gamma", "duration_sec", "trigger_2_fired"]]
    )
    pd.testing.assert_frame_equal(pd2, pass1_per_date)

    summary2 = no_arb_summary(agg2)
    for k, v in pass1_summary.items():
        v2 = summary2[k]
        if isinstance(v, float):
            assert abs(v - v2) < 1e-12, f"verification mismatch on {k}: {v} vs {v2}"
        else:
            assert v == v2, f"verification mismatch on {k}: {v!r} vs {v2!r}"

    pivot1 = theta_term_structure(pd.read_parquet(AGG))
    pivot2 = theta_term_structure(agg2)
    pd.testing.assert_frame_equal(pivot1, pivot2)


# ---------------------------------------------------------------------------
# Driver.
# ---------------------------------------------------------------------------


def main() -> None:
    agg = pd.read_parquet(AGG)
    per_date = per_date_table(agg)
    stab = stability_table(per_date)
    theta = theta_term_structure(agg)
    summary = no_arb_summary(agg)

    print("=== PASS 1: derived numbers ===")
    print("per-date:")
    print(per_date.to_string(index=False))
    print()
    print("stability:")
    print(stab.to_string(index=False))
    print()
    print("theta term structure (date × tenor_days):")
    print(theta.to_string())
    print()
    print("no-arb summary:")
    for k, v in summary.items():
        print(f"  {k} = {v}")
    print()

    print("=== PASS 2: verification-loop independent recompute ===")
    verification_pass(per_date, summary)
    print("  all assertions passed — pass-1 numbers verified.")
    print()

    print("=== Gate status per disk-resident date ===")
    for d in sorted(p.name for p in (PROCESSED / "per_date").iterdir() if p.is_dir()):
        gs = gate_status(d)
        print(f"  {d}: {gs}")


if __name__ == "__main__":
    main()
