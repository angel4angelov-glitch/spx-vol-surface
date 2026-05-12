"""Parity-implied forward ``F(T)`` and discount ``D(T)`` per (date, expiry).

Slice C of PROJECT.md Week 1 / Phase 1. Per [ADR 0002](../../../docs/adr/0002_forward_discount.md):
for each (date, expiry T), regress ``(C_mid - P_mid)`` on ``K``. The put-call
parity identity ``C - P = D(T) · (F(T) - K)`` gives slope = -D and
intercept = D·F, so ``D̂ = -slope`` and ``F̂ = -intercept / slope``.

This slice is the parity-primary path: unweighted OLS, minimum ``MIN_PAIRS``
paired strikes per expiry, sanity-band ``D̂ ∈ (0, 1]``. The richer ADR-0002
specification (weighted least squares with spread-based weights, 3σ outlier
pass, SOFR / dividend external fallback) lands in later slices if reversal
triggers fire.
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Final

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# Per the Slice C brief (PROJECT.md Week 2 deliverable):
#   - ≥ 5 paired strikes per expiry
#   - D̂ ∈ (0, 1]
# These are intentionally looser than ADR 0002's production specification
# (N ≥ 6, bracketed about spot, D̂ ∈ (exp(-0.10·T), 1.005)). Slice C lands the
# core regression; the tighter band moves with the external-fallback work.
MIN_PAIRS: Final[int] = 5
D_LO: Final[float] = 0.0
D_HI: Final[float] = 1.0

_FORWARDS_COLUMNS: Final[tuple[str, ...]] = ("expiration", "F", "D", "n_pairs", "r2")


def _pair_calls_puts(chain: pd.DataFrame) -> pd.DataFrame:
    """Inner-join calls and puts on (expiration, strike), return mid differences.

    The sane-quote filter mirrors ``compute_iv_column`` in
    ``volsurface.pricing.black_scholes``: ``bid > 0``, ``ask > 0``,
    ``ask >= bid``, ``strike > 0``. Pairs are unweighted at this slice;
    spread-weighting per ADR 0002 §1 lands later.
    """
    sane = (
        (chain["bid"] > 0)
        & (chain["ask"] > 0)
        & (chain["ask"] >= chain["bid"])
        & (chain["strike"] > 0)
    )
    valid = chain.loc[sane, ["expiration", "strike", "option_type", "bid", "ask"]].copy()
    valid["mid"] = 0.5 * (valid["bid"] + valid["ask"])

    calls = valid.loc[valid["option_type"] == "C", ["expiration", "strike", "mid"]]
    puts = valid.loc[valid["option_type"] == "P", ["expiration", "strike", "mid"]]
    paired = calls.merge(puts, on=["expiration", "strike"], suffixes=("_c", "_p"))
    paired["c_minus_p"] = paired["mid_c"] - paired["mid_p"]
    return paired[["expiration", "strike", "c_minus_p"]]


def _regress_expiry(K: np.ndarray, y: np.ndarray) -> tuple[float, float, float]:
    """Unweighted OLS of ``y = α + β·K``. Return ``(F̂, D̂, R²)``.

    Returns ``(nan, nan, nan)`` when the regression is degenerate (zero slope
    or zero variance in K); the caller drops the expiry and logs.
    """
    n = K.size
    sum_K = float(K.sum())
    sum_y = float(y.sum())
    sum_KK = float((K * K).sum())
    sum_Ky = float((K * y).sum())
    denom = n * sum_KK - sum_K * sum_K
    if denom <= 0.0:
        return float("nan"), float("nan"), float("nan")
    slope = (n * sum_Ky - sum_K * sum_y) / denom
    intercept = (sum_y - slope * sum_K) / n
    if slope == 0.0:
        return float("nan"), float("nan"), float("nan")
    D_hat = -slope
    F_hat = -intercept / slope
    y_hat = slope * K + intercept
    ss_res = float(np.sum((y - y_hat) ** 2))
    y_mean = sum_y / n
    ss_tot = float(np.sum((y - y_mean) ** 2))
    r2 = 1.0 - ss_res / ss_tot if ss_tot > 0.0 else 1.0
    return F_hat, D_hat, r2


def extract_forward_discount(chain: pd.DataFrame) -> pd.DataFrame:
    """Per-expiry parity-implied ``F̂(T)``, ``D̂(T)`` from a canonical chain.

    For each expiry with ≥ ``MIN_PAIRS`` paired (call, put) strikes, regress
    ``(C_mid - P_mid)`` on ``K``. Drop expiries that fail the pair-count floor
    or whose ``D̂`` falls outside ``(0, 1]`` — both are logged as warnings.

    Returns a DataFrame with columns ``(expiration, F, D, n_pairs, r2)``,
    sorted by ``expiration``. Empty when no expiry passes.
    """
    paired = _pair_calls_puts(chain)
    rows: list[dict[str, object]] = []
    for exp, group in paired.groupby("expiration", sort=True):
        n = len(group)
        if n < MIN_PAIRS:
            logger.warning(
                "expiry %s: %d paired strikes < MIN_PAIRS=%d — excluded",
                _fmt_expiry(exp),
                n,
                MIN_PAIRS,
            )
            continue
        K = group["strike"].to_numpy(dtype="float64")
        y = group["c_minus_p"].to_numpy(dtype="float64")
        F_hat, D_hat, r2 = _regress_expiry(K, y)
        if not np.isfinite(D_hat) or not (D_LO < D_hat <= D_HI):
            logger.warning(
                "expiry %s: D̂=%.6f outside sanity band (%.2f, %.2f] — excluded",
                _fmt_expiry(exp),
                D_hat,
                D_LO,
                D_HI,
            )
            continue
        rows.append(
            {
                "expiration": exp,
                "F": F_hat,
                "D": D_hat,
                "n_pairs": int(n),
                "r2": r2,
            }
        )
    out = pd.DataFrame(rows, columns=list(_FORWARDS_COLUMNS))
    if not out.empty:
        out["expiration"] = pd.to_datetime(out["expiration"])
        out["n_pairs"] = out["n_pairs"].astype("int64")
    return out


def _fmt_expiry(exp: object) -> str:
    """Render an expiry value for logs without leaking pandas repr noise."""
    ts = pd.Timestamp(exp)  # type: ignore[arg-type]
    return ts.date().isoformat()


def _default_out_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "interim"


def _format_summary(forwards: pd.DataFrame) -> str:
    """Pretty-print (expiration, F, D, n_pairs, r2) for the CLI."""
    if forwards.empty:
        return "(no expiries passed Slice C filters)"
    summary = forwards.copy()
    summary["expiration"] = summary["expiration"].dt.strftime("%Y-%m-%d")
    summary["F"] = summary["F"].map("{:.4f}".format)
    summary["D"] = summary["D"].map("{:.6f}".format)
    summary["r2"] = summary["r2"].map("{:.6f}".format)
    return summary.to_string(index=False)


def main(argv: list[str] | None = None) -> int:
    """CLI: ``python -m volsurface.preprocess.forward_discount --in <parquet>``.

    Reads a canonical chain parquet, fits per-expiry parity regressions, and
    writes ``data/interim/forwards_<YYYY-MM-DD>.parquet``. Prints the resulting
    (expiration, F, D, n_pairs, r2) table.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Slice C: extract parity-implied F(T) and D(T) per expiry from a "
            "canonical chain parquet → data/interim/forwards_<date>.parquet."
        )
    )
    parser.add_argument(
        "--in", dest="in_path", type=Path, required=True, help="Input chain parquet."
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output directory. Default: <repo>/data/interim.",
    )
    parser.add_argument(
        "--date",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        default=None,
        help="Override quote date (YYYY-MM-DD). Defaults to chain's quote_date column.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")

    chain = pd.read_parquet(args.in_path)
    quote_date: date = (
        args.date if args.date is not None else pd.Timestamp(chain["quote_date"].iloc[0]).date()
    )

    forwards = extract_forward_discount(chain)

    out_dir = args.out if args.out is not None else _default_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"forwards_{quote_date.isoformat()}.parquet"
    forwards.to_parquet(out_path, index=False)

    size_kb = out_path.stat().st_size / 1024.0
    print(
        f"[forward_discount] wrote {len(forwards)} expiries ({size_kb:.1f} KB) → {out_path}",
        file=sys.stderr,
    )
    print(_format_summary(forwards))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
