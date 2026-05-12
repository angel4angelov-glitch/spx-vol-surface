"""Tests for Slice B: Black-Scholes (Black-76) pricing + IV inversion.

Hits the three acceptance bars in the task brief:
  1. Round-trip: price(σ) → invert → σ̂ within 1e-8 across a (F, K, T, σ) grid.
  2. Monotonicity: BS price is strictly increasing in σ (healthy-vega region).
  3. Intrinsic boundary: BS call price → max(F - K, 0) as σ → 0.

Plus parity, NaN-out-of-band, ValueError guards, and a synthetic-chain test for
`compute_iv_column` covering the OTM-only / sanity filters.
"""

from __future__ import annotations

import math
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from volsurface.pricing.black_scholes import (
    _format_histogram,
    bs_call_price,
    bs_implied_vol,
    bs_put_price,
    compute_iv_column,
    main,
)

# ---------------------------------------------------------------------------
# Test grid — restricted to (σ, k) where vega is healthy enough that brentq
# converges crisply. Deep-OTM short-dated wings have vega → 0 and are
# excluded from the round-trip grid by design (cf. tests/test_acceptance.py).
# ---------------------------------------------------------------------------

F_GRID = [100.0, 1000.0, 5881.63]
K_FACTORS = [0.7, 0.9, 0.95, 1.0, 1.05, 1.10, 1.30]
T_GRID = [7 / 365, 30 / 365, 0.5, 1.0, 2.0]
SIGMA_GRID = [0.05, 0.10, 0.20, 0.40, 0.80, 1.5]


def _vega(F: float, K: float, T: float, sigma: float) -> float:
    """BS vega (D = 1). Used to filter ill-conditioned grid points."""
    sqrt_t = math.sqrt(T)
    d1 = (math.log(F / K) + 0.5 * sigma * sigma * T) / (sigma * sqrt_t)
    return F * sqrt_t * math.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi)


# ---------------------------------------------------------------------------
# 1. Round-trip — the headline acceptance bar.
#    Skips points with vega < 1e-6: at deep ITM/OTM × short T × low σ the BS
#    price loses time value below float64 precision and σ becomes
#    unrecoverable (the inverter correctly returns NaN there). Slice B's
#    OTM-only chain filter avoids this regime in production.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("flag", ["C", "P"])
@pytest.mark.parametrize("sigma", SIGMA_GRID)
@pytest.mark.parametrize("T", T_GRID)
@pytest.mark.parametrize("k_factor", K_FACTORS)
@pytest.mark.parametrize("F", F_GRID)
def test_round_trip_recovers_sigma_to_1e8(
    F: float, k_factor: float, T: float, sigma: float, flag: str
) -> None:
    K = F * k_factor
    # Normalised vega (vega / F): round-trip error ≈ F · eps_64 / vega, so a
    # relative threshold is correct across F scales (100, 1000, 5881).
    if _vega(F, K, T, sigma) / F < 1e-6:
        pytest.skip("vega/F < 1e-6 — inversion ill-conditioned by float64 precision")
    pricer = bs_call_price if flag == "C" else bs_put_price
    price = pricer(F, K, T, sigma)
    sigma_hat = bs_implied_vol(price, F, K, T, flag)
    assert math.isclose(sigma_hat, sigma, abs_tol=1e-8)


# ---------------------------------------------------------------------------
# 2. Monotonicity — BS price strictly increases in σ.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "F,K,T",
    [(100.0, 100.0, 1.0), (100.0, 95.0, 0.5), (5881.63, 6000.0, 0.5)],
)
@pytest.mark.parametrize("flag", ["C", "P"])
def test_price_strictly_monotone_in_sigma(F: float, K: float, T: float, flag: str) -> None:
    pricer = bs_call_price if flag == "C" else bs_put_price
    sigmas = np.linspace(0.01, 2.0, 400)
    prices = np.array([pricer(F, K, T, s) for s in sigmas])
    assert np.all(np.diff(prices) > 0), "BS price must be strictly increasing in σ"


# ---------------------------------------------------------------------------
# 3. Intrinsic boundary — σ → 0 limit.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "F,K",
    [(100.0, 80.0), (100.0, 100.0), (100.0, 120.0), (5881.63, 5000.0), (5881.63, 7000.0)],
)
def test_call_price_approaches_intrinsic_as_sigma_to_zero(F: float, K: float) -> None:
    intrinsic = max(F - K, 0.0)
    for s in (1e-6, 1e-8, 1e-10):
        assert abs(bs_call_price(F, K, 1.0, s) - intrinsic) < 1e-4
    # exact zero short-circuits to intrinsic (vega has removable singularity at 0)
    assert bs_call_price(F, K, 1.0, 0.0) == intrinsic


@pytest.mark.parametrize(
    "F,K",
    [(100.0, 80.0), (100.0, 100.0), (100.0, 120.0), (5881.63, 5000.0), (5881.63, 7000.0)],
)
def test_put_price_approaches_intrinsic_as_sigma_to_zero(F: float, K: float) -> None:
    intrinsic = max(K - F, 0.0)
    for s in (1e-6, 1e-8, 1e-10):
        assert abs(bs_put_price(F, K, 1.0, s) - intrinsic) < 1e-4
    assert bs_put_price(F, K, 1.0, 0.0) == intrinsic


# ---------------------------------------------------------------------------
# Sanity invariants.
# ---------------------------------------------------------------------------


def test_put_call_parity_with_unit_discount() -> None:
    F, K, T, sigma = 100.0, 95.0, 0.5, 0.3
    c = bs_call_price(F, K, T, sigma)
    p = bs_put_price(F, K, T, sigma)
    # C - P = D · (F - K), D = 1 by Slice B convention.
    assert math.isclose(c - p, F - K, abs_tol=1e-10)


def test_iv_returns_nan_below_call_intrinsic() -> None:
    # Call intrinsic at F=100, K=80 is 20; a 19 mid violates no-arbitrage.
    assert math.isnan(bs_implied_vol(19.0, 100.0, 80.0, 1.0, "C"))


def test_iv_returns_nan_above_call_upper_bound() -> None:
    # Call upper bound is D·F = 100; a 100.1 mid violates no-arbitrage.
    assert math.isnan(bs_implied_vol(100.1, 100.0, 80.0, 1.0, "C"))


def test_iv_returns_nan_when_price_implies_sigma_beyond_bracket() -> None:
    """A price arbitrage-free but only reachable at σ > 5 (the brentq bracket
    upper bound) must return NaN, not raise. ATM, T = 1d, σ = 6 → reachable
    only by σ > _SIGMA_HI."""
    F, K, T = 100.0, 100.0, 1 / 365
    price = bs_call_price(F, K, T, 6.0)
    # Sanity: this price is arbitrage-free (intrinsic < price < D·F).
    assert 0.0 < price < F
    assert math.isnan(bs_implied_vol(price, F, K, T, "C"))


def test_iv_returns_nan_above_put_upper_bound() -> None:
    # Put upper bound is D·K = 120; a 120.1 mid violates no-arbitrage.
    assert math.isnan(bs_implied_vol(120.1, 100.0, 120.0, 1.0, "P"))


def test_iv_raises_on_invalid_option_type() -> None:
    with pytest.raises(ValueError):
        bs_implied_vol(10.0, 100.0, 100.0, 1.0, "X")


def test_iv_raises_on_non_positive_T() -> None:
    with pytest.raises(ValueError):
        bs_implied_vol(5.0, 100.0, 100.0, 0.0, "C")


# ---------------------------------------------------------------------------
# compute_iv_column — filter + invert glue path.
# ---------------------------------------------------------------------------


def _make_row(
    *,
    strike: float,
    flag: str,
    bid: float,
    ask: float,
    quote: pd.Timestamp,
    expiration: pd.Timestamp,
) -> dict[str, object]:
    return {
        "symbol": f"X{int(strike)}{flag}",
        "underlying_symbol": "X",
        "quote_date": quote,
        "expiration": expiration,
        "strike": float(strike),
        "option_type": flag,
        "bid": bid,
        "ask": ask,
        "last": np.nan,
        "volume": 1,
        "open_interest": 1,
        "bid_size": pd.NA,
        "ask_size": pd.NA,
    }


def test_compute_iv_column_filters_and_inverts() -> None:
    """Round-trip a synthetic chain through the full filter + invert pipeline."""
    quote = pd.Timestamp("2024-12-31")
    exp = pd.Timestamp("2025-01-31")
    T = (exp - quote).days / 365.0
    F = 100.0

    rows: list[dict[str, object]] = []
    # Kept: OTM call, OTM put, OTM call — each priced exactly at σ
    for K, flag, sigma in [(110.0, "C", 0.20), (90.0, "P", 0.25), (105.0, "C", 0.18)]:
        pricer = bs_call_price if flag == "C" else bs_put_price
        mid = pricer(F, K, T, sigma)
        rows.append(
            _make_row(
                strike=K,
                flag=flag,
                bid=mid * 0.98,
                ask=mid * 1.02,
                quote=quote,
                expiration=exp,
            )
        )
    # Dropped: ITM call (K < F).
    rows.append(_make_row(strike=90.0, flag="C", bid=10.0, ask=10.2, quote=quote, expiration=exp))
    # Dropped: ITM put (K > F).
    rows.append(_make_row(strike=110.0, flag="P", bid=10.0, ask=10.2, quote=quote, expiration=exp))
    # Dropped: zero bid.
    rows.append(_make_row(strike=120.0, flag="C", bid=0.0, ask=0.10, quote=quote, expiration=exp))
    # Dropped: crossed quote (ask < bid).
    rows.append(_make_row(strike=115.0, flag="C", bid=2.0, ask=1.0, quote=quote, expiration=exp))

    chain = pd.DataFrame(rows)
    out = compute_iv_column(chain, spot=F, quote_date=date(2024, 12, 31))

    assert len(out) == 3, "filter must keep exactly the three OTM, sane rows"
    assert "iv" in out.columns
    assert "mid" in out.columns
    assert "T" in out.columns

    by_strike = out.set_index(["strike", "option_type"])["iv"].to_dict()
    np.testing.assert_allclose(by_strike[(110.0, "C")], 0.20, atol=1e-6)
    np.testing.assert_allclose(by_strike[(90.0, "P")], 0.25, atol=1e-6)
    np.testing.assert_allclose(by_strike[(105.0, "C")], 0.18, atol=1e-6)


def test_format_histogram_reports_counts_and_total() -> None:
    iv = pd.Series([0.15, 0.25, 0.55, np.nan, 0.95, 1.20])
    report = _format_histogram(iv)
    assert "valid: 5" in report
    assert "total: 6" in report
    assert "[0.10, 0.20)" in report
    assert "[0.80, 1.50)" in report


def test_main_cli_round_trip(tmp_path: Path) -> None:
    """End-to-end: synthetic chain in → IV parquet out, head + histogram printed."""
    quote = pd.Timestamp("2024-12-31")
    exp = pd.Timestamp("2025-01-31")
    T = (exp - quote).days / 365.0
    F = 100.0

    rows = []
    for K, flag, sigma in [(105.0, "C", 0.20), (95.0, "P", 0.22), (110.0, "C", 0.18)]:
        pricer = bs_call_price if flag == "C" else bs_put_price
        mid = pricer(F, K, T, sigma)
        rows.append(
            _make_row(
                strike=K,
                flag=flag,
                bid=mid * 0.98,
                ask=mid * 1.02,
                quote=quote,
                expiration=exp,
            )
        )
    in_path = tmp_path / "chain_2024-12-31.parquet"
    pd.DataFrame(rows).to_parquet(in_path, index=False)

    out_dir = tmp_path / "interim"
    rc = main(["--in", str(in_path), "--out", str(out_dir), "--spot", str(F)])
    assert rc == 0

    out_path = out_dir / "chain_iv_2024-12-31.parquet"
    assert out_path.exists()
    written = pd.read_parquet(out_path)
    assert {"iv", "mid", "T", "forward", "discount"}.issubset(written.columns)
    assert len(written) == 3
    np.testing.assert_allclose(sorted(written["iv"]), [0.18, 0.20, 0.22], atol=1e-6)


def test_main_cli_honours_date_override(tmp_path: Path) -> None:
    """--date overrides the chain's quote_date column for the output filename."""
    quote = pd.Timestamp("2024-12-31")
    exp = pd.Timestamp("2025-01-31")
    rows = [_make_row(strike=110.0, flag="C", bid=2.0, ask=2.2, quote=quote, expiration=exp)]
    in_path = tmp_path / "chain.parquet"
    pd.DataFrame(rows).to_parquet(in_path, index=False)

    out_dir = tmp_path / "interim"
    rc = main(
        ["--in", str(in_path), "--out", str(out_dir), "--spot", "100", "--date", "2025-06-15"]
    )
    assert rc == 0
    assert (out_dir / "chain_iv_2025-06-15.parquet").exists()


def test_compute_iv_column_drops_zero_T_expirations() -> None:
    """Same-day expirations (T = 0) are dropped — no IV defined."""
    quote = pd.Timestamp("2024-12-31")
    rows = [
        _make_row(strike=110.0, flag="C", bid=0.5, ask=0.7, quote=quote, expiration=quote),
        _make_row(
            strike=110.0,
            flag="C",
            bid=2.0,
            ask=2.2,
            quote=quote,
            expiration=pd.Timestamp("2025-01-31"),
        ),
    ]
    chain = pd.DataFrame(rows)
    out = compute_iv_column(chain, spot=100.0, quote_date=date(2024, 12, 31))
    assert len(out) == 1
    assert out["T"].iloc[0] > 0
