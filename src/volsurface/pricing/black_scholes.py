"""Black-Scholes (Black-76 forward form) pricing + Brent IV inversion.

Slice B of PROJECT.md Week 1 / Phase 1 Week 3. Forward-based Black-Scholes
prices, vega-aware Brent-root IV inversion, and a CLI that emits
``data/interim/chain_iv_<date>.parquet`` from the canonical chain in
``data/raw/``.

This module is deliberately flat-forward: ``F = spot`` and ``D = 1`` per the
Slice B brief. The parity-implied per-expiry ``F(T)``, ``D(T)`` from ADR 0002
([docs/adr/0002_forward_discount.md](../../docs/adr/0002_forward_discount.md))
land in Slice C. Shipping the inverter now unblocks weeks 4–5 SVI work
against a real IV column on day one.
"""

from __future__ import annotations

import argparse
import math
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Final

import numpy as np
import pandas as pd
from scipy.optimize import brentq
from scipy.special import ndtr

# SPX EOD close on 2024-12-31 (Bloomberg/Yahoo cross-check). Hardcoded for
# Slice B; replaced by parity-implied F(T) per ADR 0002 in Slice C.
SPX_SPOT_2024_12_31: Final[float] = 5881.63

_DISCOUNT: Final[float] = 1.0

# Brent bracket. _SIGMA_LO strictly > 0 so BS(σ) > intrinsic at the lower
# bound; _SIGMA_HI at 5.0 covers any plausible real-world option
# (500 vol points). _BRENT_XTOL drives the round-trip 1e-8 bar in
# tests/test_acceptance.py — brentq's xtol is on σ itself, not on the
# residual, so 1e-12 puts σ̂ within a few ULP of the true root.
_SIGMA_LO: Final[float] = 1e-9
_SIGMA_HI: Final[float] = 5.0
_BRENT_XTOL: Final[float] = 1e-12

_DAYS_PER_YEAR: Final[float] = 365.0


def _d1_d2(F: float, K: float, T: float, sigma: float) -> tuple[float, float]:
    sqrt_t = math.sqrt(T)
    sig_sqrt_t = sigma * sqrt_t
    d1 = (math.log(F / K) + 0.5 * sigma * sigma * T) / sig_sqrt_t
    d2 = d1 - sig_sqrt_t
    return d1, d2


def bs_call_price(F: float, K: float, T: float, sigma: float, D: float = _DISCOUNT) -> float:
    """Black-76 call price ``D · (F·N(d1) - K·N(d2))``."""
    if sigma <= 0.0 or T <= 0.0:
        return D * max(F - K, 0.0)
    d1, d2 = _d1_d2(F, K, T, sigma)
    return float(D * (F * ndtr(d1) - K * ndtr(d2)))


def bs_put_price(F: float, K: float, T: float, sigma: float, D: float = _DISCOUNT) -> float:
    """Black-76 put price ``D · (K·N(-d2) - F·N(-d1))``."""
    if sigma <= 0.0 or T <= 0.0:
        return D * max(K - F, 0.0)
    d1, d2 = _d1_d2(F, K, T, sigma)
    return float(D * (K * ndtr(-d2) - F * ndtr(-d1)))


def bs_implied_vol(
    price: float,
    F: float,
    K: float,
    T: float,
    option_type: str,
    D: float = _DISCOUNT,
) -> float:
    """Recover σ from a Black-76 price via Brent's method.

    Returns NaN when ``price`` is outside the no-arbitrage band
    ``(intrinsic, D·F]`` (call) or ``(intrinsic, D·K]`` (put).
    Raises ``ValueError`` on malformed inputs.
    """
    if T <= 0.0 or F <= 0.0 or K <= 0.0 or D <= 0.0:
        raise ValueError(f"BS IV requires T,F,K,D > 0; got T={T}, F={F}, K={K}, D={D}")

    flag = option_type[:1].upper()
    if flag == "C":
        pricer = bs_call_price
        intrinsic = D * max(F - K, 0.0)
        upper = D * F
    elif flag == "P":
        pricer = bs_put_price
        intrinsic = D * max(K - F, 0.0)
        upper = D * K
    else:
        raise ValueError(f"option_type must start with C or P; got {option_type!r}")

    if price <= intrinsic or price >= upper:
        return float("nan")

    def residual(sigma: float) -> float:
        return pricer(F, K, T, sigma, D) - price

    # BS price approaches `upper` only asymptotically as σ → ∞; for prices in
    # (BS(σ_hi), upper) the σ root exceeds _SIGMA_HI and the bracket has no
    # sign change. Treat as "unreachable" → NaN rather than letting brentq
    # raise. In practice this only triggers on pathological quotes (implied
    # σ > 500%).
    if residual(_SIGMA_HI) <= 0.0:
        return float("nan")

    return float(brentq(residual, _SIGMA_LO, _SIGMA_HI, xtol=_BRENT_XTOL))


def compute_iv_column(
    chain: pd.DataFrame,
    *,
    spot: float,
    quote_date: date,
    discount: float = _DISCOUNT,
) -> pd.DataFrame:
    """Apply Slice B filters and return chain rows with an ``iv`` column.

    Filters (in order):
      1. ``bid > 0`` and ``ask > 0``.
      2. ``ask >= bid`` (drop crossed quotes).
      3. OTM-only: keep calls with ``K > F``, puts with ``K < F``.
      4. ``T > 0`` (drop same-day expirations).
    Surviving rows get ``mid = (bid+ask)/2``, ``T`` in calendar-year
    fractions, the hardcoded ``forward`` and ``discount``, and ``iv``.
    """
    F = float(spot)
    D = float(discount)
    qd = pd.Timestamp(quote_date)

    sane = (
        (chain["bid"] > 0)
        & (chain["ask"] > 0)
        & (chain["ask"] >= chain["bid"])
        & (chain["strike"] > 0)
    )
    otm_call = (chain["option_type"] == "C") & (chain["strike"] > F)
    otm_put = (chain["option_type"] == "P") & (chain["strike"] < F)
    kept = chain.loc[sane & (otm_call | otm_put)].copy()

    kept["mid"] = 0.5 * (kept["bid"] + kept["ask"])
    kept["T"] = (kept["expiration"] - qd).dt.days.astype("float64") / _DAYS_PER_YEAR
    kept["forward"] = F
    kept["discount"] = D
    kept = kept.loc[kept["T"] > 0].copy()

    # Per-row Brent inversion. scipy.optimize.brentq is scalar; vectorising
    # would require a Jäckel-style rational approximation (later slice).
    strikes = kept["strike"].to_numpy()
    tenors = kept["T"].to_numpy()
    flags = kept["option_type"].to_numpy()
    prices = kept["mid"].to_numpy()
    iv = np.empty(len(kept), dtype="float64")
    for i in range(len(kept)):
        iv[i] = bs_implied_vol(prices[i], F, strikes[i], tenors[i], flags[i], D)
    kept["iv"] = iv
    return kept.reset_index(drop=True)


def _default_out_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "interim"


def _format_histogram(iv: pd.Series) -> str:
    """Render a fixed-bin histogram of IV values for the CLI report."""
    valid = iv.dropna()
    bins = np.array([0.0, 0.05, 0.10, 0.20, 0.40, 0.80, 1.50, np.inf])
    counts, _ = np.histogram(valid, bins=bins)
    lines = [f"IV histogram (valid: {len(valid):,} / total: {len(iv):,})"]
    for lo, hi, c in zip(bins[:-1], bins[1:], counts, strict=True):
        hi_label = "inf" if math.isinf(hi) else f"{hi:.2f}"
        lines.append(f"  [{lo:.2f}, {hi_label}): {c:,}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """CLI: ``python -m volsurface.pricing.black_scholes --in <parquet>``.

    Reads a canonical chain from ``--in``, filters + inverts per Slice B,
    writes ``data/interim/chain_iv_<YYYY-MM-DD>.parquet``, prints the head
    and an IV histogram.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Slice B: invert Black-Scholes IV on a canonical chain parquet "
            "and write data/interim/chain_iv_<date>.parquet."
        )
    )
    parser.add_argument("--in", dest="in_path", type=Path, required=True, help="Input parquet.")
    parser.add_argument(
        "--out", type=Path, default=None, help="Output directory. Default: <repo>/data/interim."
    )
    parser.add_argument(
        "--spot",
        type=float,
        default=SPX_SPOT_2024_12_31,
        help=(
            "Hardcoded F = spot used for every (K, T). Default: "
            f"{SPX_SPOT_2024_12_31} (SPX close on 2024-12-31)."
        ),
    )
    parser.add_argument(
        "--date",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        default=None,
        help="Override quote date (YYYY-MM-DD). Defaults to the chain's quote_date column.",
    )
    args = parser.parse_args(argv)

    chain = pd.read_parquet(args.in_path)
    quote_date = (
        args.date if args.date is not None else pd.Timestamp(chain["quote_date"].iloc[0]).date()
    )

    iv_df = compute_iv_column(chain, spot=args.spot, quote_date=quote_date)

    out_dir = args.out if args.out is not None else _default_out_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"chain_iv_{quote_date.isoformat()}.parquet"
    iv_df.to_parquet(out_path, index=False)

    size_mb = out_path.stat().st_size / (1024 * 1024)
    print(
        f"[black_scholes] wrote {len(iv_df):,} rows ({size_mb:.2f} MB) → {out_path}",
        file=sys.stderr,
    )
    print(iv_df.head())
    print("---")
    print(_format_histogram(iv_df["iv"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
