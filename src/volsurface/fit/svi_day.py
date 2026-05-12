"""Per-day multi-expiry raw SVI diagnostic.

Slice E2 wraps the ADR-0006-spec calibrator from
[svi_raw.py](svi_raw.py) across every eligible expiry in a chain-IV
parquet, attaches the diagnostic columns the R08 acceptance bars score
against, and emits a per-quote frame used for **pooled vega-weighted**
aggregation across the calibration grid range (ADR 0004:
T ∈ [30/365, 730/365]).

Three public entry points:

  fit_day(chain_iv_df, ...) → diagnostics DataFrame (one row per expiry).
  fit_day_with_quotes(chain_iv_df, ...) → (diagnostics, per-quote frame).
  pooled_metrics(quotes_df) → R08 pooled vega-weighted aggregates.

The CLI ``python -m volsurface.fit.svi_day --in <parquet>`` writes
``data/processed/svi_day_<quote_date>.parquet`` plus
``plots/svi_day_<quote_date>.png`` and prints the diagnostics DataFrame
together with the four R08 pooled metrics and a PASS/FAIL line each.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from datetime import datetime
from pathlib import Path
from typing import Final

import numpy as np
import pandas as pd

from volsurface.fit.svi_raw import (
    _SIGMA_MIN,
    SviParams,
    _adr0006_filter,
    calibrate_svi_qe,
    svi_w,
    vega_w,
)
from volsurface.pricing.black_scholes import bs_call_price, bs_implied_vol, bs_put_price

logger = logging.getLogger(__name__)

# Body-vs-wing partition in log-moneyness. Inclusive at |k| = 0.10
# (matches the R08 spec and Slice E2 test 4).
BODY_K_THRESHOLD: Final[float] = 0.10

# ADR 0004 PCA-grid tenor range — the acceptance test only pools across
# slices whose tenor lies in this band.
PCA_T_MIN_YEARS: Final[float] = 30.0 / 365.0
PCA_T_MAX_YEARS: Final[float] = 730.0 / 365.0


# ---------------------------------------------------------------------------
# Helpers — per-quote BS bid/ask IV inversion and SVI in-spread price check.
# ---------------------------------------------------------------------------


def _invert_bid_ask_iv(slice_df: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Invert BS IV on bid and ask separately, row by row.

    NaN is returned for quotes whose bid or ask falls outside the BS
    no-arb band; downstream the calibrator's fallback chain treats those
    as "spread missing" → vega-only weights.
    """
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


def in_spread_mask(svi_price: np.ndarray, bid: np.ndarray, ask: np.ndarray) -> np.ndarray:
    """Inclusive ``bid ≤ svi_price ≤ ask`` per quote.

    The inclusivity at the bracket boundary is load-bearing: when
    ``bid == ask == svi_price`` (a zero-spread, exactly-on-mid quote), this
    must still return True. R08 acceptance tests pivot on this.
    """
    return (svi_price >= bid) & (svi_price <= ask)


def _svi_price_per_row(
    slice_df: pd.DataFrame, T: float, params: SviParams, k: np.ndarray
) -> np.ndarray:
    """BS call/put price evaluated at the SVI-implied IV per row."""
    w_model = svi_w(k, params)
    sig_model = np.sqrt(np.maximum(w_model, 0.0) / T)
    F_arr = slice_df["forward"].to_numpy()
    K_arr = slice_df["strike"].to_numpy()
    D_arr = slice_df["discount"].to_numpy()
    opt_arr = slice_df["option_type"].to_numpy()
    n = len(slice_df)
    out = np.empty(n, dtype=np.float64)
    for i in range(n):
        flag = str(opt_arr[i])[:1].upper()
        pricer = bs_call_price if flag == "C" else bs_put_price
        out[i] = pricer(
            float(F_arr[i]), float(K_arr[i]), float(T), float(sig_model[i]), float(D_arr[i])
        )
    return out


# ---------------------------------------------------------------------------
# Single-slice calibration + diagnostic packaging.
# ---------------------------------------------------------------------------


def _fit_one_slice(
    raw_slice: pd.DataFrame,
    *,
    n_strikes_min: int,
) -> tuple[dict[str, object] | None, pd.DataFrame | None]:
    """Run the ADR-0006-spec calibrator on a single expiry's filtered quotes.

    Returns ``(diagnostic_row, per_quote_frame)`` or ``(None, None)`` if
    the slice was skipped (thin / degenerate).
    """
    expiry_ts = pd.Timestamp(raw_slice["expiration"].iloc[0])
    quote_date_ts = pd.Timestamp(raw_slice["quote_date"].iloc[0])

    slice_df = _adr0006_filter(raw_slice)
    n_kept = len(slice_df)
    if n_kept < n_strikes_min:
        logger.warning(
            "slice expiry=%s skipped: %d surviving strikes < n_strikes_min=%d",
            expiry_ts.date(),
            n_kept,
            n_strikes_min,
        )
        return None, None
    if slice_df["T"].iloc[0] <= 0.0:
        logger.warning("slice expiry=%s skipped: non-positive T", expiry_ts.date())
        return None, None

    T = float(slice_df["T"].iloc[0])
    F = float(slice_df["forward"].iloc[0])
    D = float(slice_df["discount"].iloc[0])
    sig_market = slice_df["iv"].to_numpy()
    K = slice_df["strike"].to_numpy()
    k = np.log(K / F)
    w_market = sig_market * sig_market * T

    vega_w_arr = vega_w(F, K, T, sig_market, D)

    bid_iv, ask_iv = _invert_bid_ask_iv(slice_df)
    half_spread_iv = np.where(
        np.isfinite(bid_iv) & np.isfinite(ask_iv) & (ask_iv > bid_iv),
        0.5 * (ask_iv - bid_iv),
        np.nan,
    )

    fit, aux = calibrate_svi_qe(
        k,
        w_market,
        vega_w_arr,
        half_spread_IV=half_spread_iv,
        T=T,
    )

    sig_model = np.sqrt(np.maximum(svi_w(k, fit), 0.0) / T)
    residual_sigma = sig_model - sig_market
    body_mask = np.abs(k) <= BODY_K_THRESHOLD
    wing_mask = ~body_mask

    def _rmse(mask: np.ndarray) -> float:
        if not mask.any():
            return float("nan")
        return float(np.sqrt(np.mean(residual_sigma[mask] ** 2)))

    body_rmse_vol = _rmse(body_mask)
    wing_rmse_vol = _rmse(wing_mask)
    overall_rmse_vol = _rmse(np.ones_like(body_mask, dtype=bool))

    svi_price = _svi_price_per_row(slice_df, T, fit, k)
    bid_arr = slice_df["bid"].to_numpy()
    ask_arr = slice_df["ask"].to_numpy()
    in_spread = in_spread_mask(svi_price, bid_arr, ask_arr)
    in_spread_hit_rate = float(np.mean(in_spread))

    lee_4_ok = bool(fit.b * (1.0 + abs(fit.rho)) <= 4.0 + 1e-9)
    lee_2_ok = bool(fit.b * (1.0 + abs(fit.rho)) <= 2.0 + 1e-9)
    sigma_pegged = bool(fit.sigma <= 1.02 * _SIGMA_MIN)
    a_floor_slack = float(fit.a + fit.b * fit.sigma * math.sqrt(max(0.0, 1.0 - fit.rho * fit.rho)))

    sources = aux["weighting_source"]
    source_counts = {s: int(np.sum(sources == s)) for s in ("vega_spread", "vega", "uniform")}

    row: dict[str, object] = {
        "a": float(fit.a),
        "b": float(fit.b),
        "rho": float(fit.rho),
        "m": float(fit.m),
        "sigma": float(fit.sigma),
        "T": T,
        "expiry": expiry_ts.date(),
        "quote_date": quote_date_ts.date(),
        "n_strikes": int(n_kept),
        "body_rmse_vol": body_rmse_vol,
        "wing_rmse_vol": wing_rmse_vol,
        "overall_rmse_vol": overall_rmse_vol,
        "in_spread_hit_rate": in_spread_hit_rate,
        "lee_4_ok": lee_4_ok,
        "lee_2_ok": lee_2_ok,
        "sigma_pegged": sigma_pegged,
        "a_floor_slack": a_floor_slack,
        "clip_active_frac": float(aux["clip_active_frac"]),
        "delta_used": float(aux["delta_used"]),
        "weighting_source_counts": json.dumps(source_counts),
    }

    quotes = pd.DataFrame(
        {
            "expiry": expiry_ts.date(),
            "T": T,
            "k": k,
            "strike": K,
            "vega_w": vega_w_arr,
            "sigma_market": sig_market,
            "sigma_svi": sig_model,
            "residual_sigma": residual_sigma,
            "svi_price": svi_price,
            "bid": bid_arr,
            "ask": ask_arr,
            "in_spread": in_spread,
            "weighting_source": np.asarray(sources, dtype=object),
        }
    )
    return row, quotes


# ---------------------------------------------------------------------------
# Top-level API.
# ---------------------------------------------------------------------------


def fit_day_with_quotes(
    chain_iv_df: pd.DataFrame,
    *,
    t_min_years: float = 7.0 / 365.0,
    t_max_years: float = 2.5,
    n_strikes_min: int = 20,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Calibrate every eligible expiry; return ``(per_slice_df, per_quote_df)``.

    Eligible = ``t_min_years ≤ T ≤ t_max_years`` AND
    ``≥ n_strikes_min`` strikes survive the ADR-0006 filter.
    """
    rows: list[dict[str, object]] = []
    quote_frames: list[pd.DataFrame] = []

    by_expiry = chain_iv_df.groupby("expiration", sort=True)
    for _expiry, group in by_expiry:
        T = float(group["T"].iloc[0])
        if not (t_min_years <= T <= t_max_years):
            continue
        row, quotes = _fit_one_slice(group, n_strikes_min=n_strikes_min)
        if row is None or quotes is None:
            continue
        rows.append(row)
        quote_frames.append(quotes)

    if not rows:
        per_slice = pd.DataFrame(
            columns=[
                "a",
                "b",
                "rho",
                "m",
                "sigma",
                "T",
                "expiry",
                "quote_date",
                "n_strikes",
                "body_rmse_vol",
                "wing_rmse_vol",
                "overall_rmse_vol",
                "in_spread_hit_rate",
                "lee_4_ok",
                "lee_2_ok",
                "sigma_pegged",
                "a_floor_slack",
                "clip_active_frac",
                "delta_used",
                "weighting_source_counts",
            ]
        )
        per_quote = pd.DataFrame(
            columns=[
                "expiry",
                "T",
                "k",
                "strike",
                "vega_w",
                "sigma_market",
                "sigma_svi",
                "residual_sigma",
                "svi_price",
                "bid",
                "ask",
                "in_spread",
                "weighting_source",
            ]
        )
        return per_slice, per_quote

    per_slice = pd.DataFrame(rows).sort_values("T").reset_index(drop=True)
    per_quote = pd.concat(quote_frames, ignore_index=True)
    return per_slice, per_quote


def fit_day(
    chain_iv_df: pd.DataFrame,
    *,
    t_min_years: float = 7.0 / 365.0,
    t_max_years: float = 2.5,
    n_strikes_min: int = 20,
) -> pd.DataFrame:
    """One-row-per-expiry diagnostic frame. Thin wrapper over fit_day_with_quotes."""
    per_slice, _ = fit_day_with_quotes(
        chain_iv_df,
        t_min_years=t_min_years,
        t_max_years=t_max_years,
        n_strikes_min=n_strikes_min,
    )
    return per_slice


# ---------------------------------------------------------------------------
# Pooled vega-weighted aggregation (R08).
# ---------------------------------------------------------------------------


def pooled_metrics(
    quotes: pd.DataFrame,
    *,
    body_threshold: float = BODY_K_THRESHOLD,
) -> dict[str, float]:
    """Pooled vega-weighted statistics over the per-quote frame.

    Body / wing split on ``|k| ≤ body_threshold`` (inclusive).
    Residuals are in σ-fraction (``sigma_svi − sigma_market``).

    Returns the four R08 pooled metrics; NaN if the relevant pool is empty.
    """
    if len(quotes) == 0:
        return {
            "pooled_in_spread": float("nan"),
            "pooled_body_rmse": float("nan"),
            "pooled_wing_rmse": float("nan"),
            "pooled_overall_rmse": float("nan"),
        }
    k = quotes["k"].to_numpy()
    v = quotes["vega_w"].to_numpy()
    r = quotes["residual_sigma"].to_numpy()
    in_spread = quotes["in_spread"].to_numpy().astype(bool)

    body = np.abs(k) <= body_threshold
    wing = ~body

    def _rmse(mask: np.ndarray) -> float:
        if not mask.any():
            return float("nan")
        w_sum = float(np.sum(v[mask]))
        if w_sum <= 0.0:
            return float("nan")
        return float(np.sqrt(np.sum(v[mask] * r[mask] ** 2) / w_sum))

    v_total = float(np.sum(v))
    pooled_in_spread = (
        float(np.sum(v * in_spread.astype(np.float64)) / v_total) if v_total > 0.0 else float("nan")
    )
    return {
        "pooled_in_spread": pooled_in_spread,
        "pooled_body_rmse": _rmse(body),
        "pooled_wing_rmse": _rmse(wing),
        "pooled_overall_rmse": _rmse(np.ones_like(body, dtype=bool)),
    }


# ---------------------------------------------------------------------------
# Plotting.
# ---------------------------------------------------------------------------


def plot_svi_day(
    diagnostics: pd.DataFrame,
    quotes: pd.DataFrame,
    out_path: Path,
    *,
    max_panels: int = 16,
) -> None:
    """Multi-panel SVI fits + bottom-strip body-RMSE vs T scatter."""
    import matplotlib.pyplot as plt

    if len(diagnostics) == 0:
        logger.warning("plot_svi_day: empty diagnostics, no plot written.")
        return

    n_panels = min(len(diagnostics), max_panels)
    n_cols = 4
    n_rows = int(np.ceil(n_panels / n_cols))

    fig = plt.figure(figsize=(4 * n_cols, 3 * n_rows + 3.5))
    grid = fig.add_gridspec(
        n_rows + 1, n_cols, height_ratios=[3] * n_rows + [2], hspace=0.55, wspace=0.30
    )

    diag_sorted = diagnostics.sort_values("T").reset_index(drop=True)
    pick_rows = np.linspace(0, len(diag_sorted) - 1, n_panels).round().astype(int)
    selected = diag_sorted.iloc[pick_rows].reset_index(drop=True)

    for idx in range(n_panels):
        row = selected.iloc[idx]
        ax = fig.add_subplot(grid[idx // n_cols, idx % n_cols])
        expiry = row["expiry"]
        T = float(row["T"])
        params = SviParams(
            a=float(row["a"]),
            b=float(row["b"]),
            rho=float(row["rho"]),
            m=float(row["m"]),
            sigma=float(row["sigma"]),
        )
        q = quotes.loc[quotes["expiry"] == expiry]
        if len(q) == 0:
            continue
        k_mkt = q["k"].to_numpy()
        sig_mkt = q["sigma_market"].to_numpy()
        ax.scatter(k_mkt, sig_mkt, s=8, alpha=0.6, color="steelblue", label="market")
        k_curve = np.linspace(k_mkt.min(), k_mkt.max(), 200)
        w_curve = svi_w(k_curve, params)
        sig_curve = np.sqrt(np.maximum(w_curve, 0.0) / T)
        ax.plot(k_curve, sig_curve, color="crimson", lw=1.5, label="SVI")
        days = int(round(T * 365))
        body_vp = float(row["body_rmse_vol"]) * 100.0
        rho_val = float(row["rho"])
        ax.set_title(f"T={days}d  body_rmse={body_vp:.2f} vp  rho={rho_val:+.2f}", fontsize=9)
        ax.set_xlabel("k = log(K/F)", fontsize=8)
        ax.set_ylabel("σ", fontsize=8)
        ax.tick_params(labelsize=7)
        ax.grid(True, alpha=0.3)

    # Bottom strip: body RMSE vs T across ALL fitted slices (not just panels).
    ax_strip = fig.add_subplot(grid[n_rows, :])
    Ts = diagnostics["T"].to_numpy()
    body_vp_all = diagnostics["body_rmse_vol"].to_numpy() * 100.0
    ax_strip.scatter(Ts, body_vp_all, color="darkgreen", s=20, alpha=0.7)
    ax_strip.set_xlabel("T (years)", fontsize=9)
    ax_strip.set_ylabel("body RMSE (vol points)", fontsize=9)
    ax_strip.set_title("Body RMSE vs T across all fitted expiries", fontsize=10)
    ax_strip.grid(True, alpha=0.3)

    quote_date = pd.Timestamp(diagnostics.iloc[0]["quote_date"]).date()
    fig.suptitle(f"SVI per-slice fits — quote_date={quote_date}", fontsize=12)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, dpi=120, bbox_inches="tight")
    plt.close(fig)


# ---------------------------------------------------------------------------
# CLI.
# ---------------------------------------------------------------------------


def _default_out_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "processed"


def _default_plot_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "plots"


# R08 thresholds — synced with tests/test_acceptance.py.
_R08_IN_SPREAD_MIN: Final[float] = 0.80
_R08_BODY_RMSE_MAX: Final[float] = 0.0030
_R08_WING_RMSE_MAX: Final[float] = 0.0120
_R08_OVERALL_RMSE_MAX: Final[float] = 0.0065


def _format_pass_fail(name: str, value: float, threshold: float, *, lower_is_better: bool) -> str:
    ok = (value <= threshold) if lower_is_better else (value >= threshold)
    verdict = "PASS" if ok else "FAIL"
    op = "≤" if lower_is_better else "≥"
    return f"  {name:<22} {value:.6f}  {op} {threshold:.6f}   {verdict}"


def main(argv: list[str] | None = None) -> int:
    """CLI: ``python -m volsurface.fit.svi_day --in <chain_iv_v2_parquet>``."""
    parser = argparse.ArgumentParser(
        description=("Slice E2: multi-expiry SVI diagnostic + plot + R08 pooled metrics.")
    )
    parser.add_argument("--in", dest="in_path", type=Path, required=True, help="Input parquet.")
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output dir for parquet. Default: data/processed.",
    )
    parser.add_argument(
        "--plots",
        type=Path,
        default=None,
        help="Output dir for plot. Default: plots/.",
    )
    parser.add_argument(
        "--t-min",
        type=float,
        default=7.0 / 365.0,
        help="Lower tenor bound (years).",
    )
    parser.add_argument(
        "--t-max",
        type=float,
        default=2.5,
        help="Upper tenor bound (years).",
    )
    parser.add_argument(
        "--n-strikes-min",
        type=int,
        default=20,
        help="Minimum surviving strikes per slice.",
    )
    parser.add_argument(
        "--date",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        default=None,
        help="Override the quote-date label used in output filenames.",
    )
    args = parser.parse_args(argv)

    chain = pd.read_parquet(args.in_path)
    diagnostics, quotes = fit_day_with_quotes(
        chain,
        t_min_years=args.t_min,
        t_max_years=args.t_max,
        n_strikes_min=args.n_strikes_min,
    )

    if len(diagnostics) == 0:
        print("[svi_day] no eligible expiries", file=sys.stderr)
        return 1

    quote_date = (
        args.date
        if args.date is not None
        else pd.Timestamp(diagnostics.iloc[0]["quote_date"]).date()
    )

    out_dir = args.out if args.out is not None else _default_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"svi_day_{quote_date.isoformat()}.parquet"
    diagnostics.to_parquet(out_path, index=False)

    plot_dir = args.plots if args.plots is not None else _default_plot_dir()
    plot_path = plot_dir / f"svi_day_{quote_date.isoformat()}.png"
    plot_svi_day(diagnostics, quotes, plot_path)

    # Stdout: diagnostics table.
    with pd.option_context(
        "display.max_rows",
        None,
        "display.max_columns",
        None,
        "display.width",
        220,
        "display.float_format",
        lambda v: f"{v:.4f}",
    ):
        print(diagnostics)

    # Pooled metrics over the ADR-0004 PCA grid range.
    pca_range = (quotes["T"] >= PCA_T_MIN_YEARS) & (quotes["T"] <= PCA_T_MAX_YEARS)
    pooled = pooled_metrics(quotes.loc[pca_range])
    print("---")
    print(
        f"[svi_day] wrote {out_path}\n"
        f"[svi_day] wrote {plot_path}\n"
        f"[svi_day] pooled metrics over T ∈ "
        f"[{PCA_T_MIN_YEARS:.4f}, {PCA_T_MAX_YEARS:.4f}] years "
        f"({int(pca_range.sum())} quotes across {diagnostics.loc[(diagnostics['T'] >= PCA_T_MIN_YEARS) & (diagnostics['T'] <= PCA_T_MAX_YEARS)].shape[0]} slices):"
    )
    print(
        _format_pass_fail(
            "pooled_in_spread",
            pooled["pooled_in_spread"],
            _R08_IN_SPREAD_MIN,
            lower_is_better=False,
        )
    )
    print(
        _format_pass_fail(
            "pooled_body_rmse",
            pooled["pooled_body_rmse"],
            _R08_BODY_RMSE_MAX,
            lower_is_better=True,
        )
    )
    print(
        _format_pass_fail(
            "pooled_wing_rmse",
            pooled["pooled_wing_rmse"],
            _R08_WING_RMSE_MAX,
            lower_is_better=True,
        )
    )
    print(
        _format_pass_fail(
            "pooled_overall_rmse",
            pooled["pooled_overall_rmse"],
            _R08_OVERALL_RMSE_MAX,
            lower_is_better=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
