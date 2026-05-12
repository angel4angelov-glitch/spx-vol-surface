"""Tests for Slice C: parity-implied F(T), D(T) extraction.

Acceptance bars per the Slice C brief:
  1. Synthetic round-trip: given F, D, build (C, P) pairs at known strikes,
     recover F̂ and D̂ to high precision.
  2. Multiple expiries with different (F, D) recovered independently.
  3. Edge — expiry with < MIN_PAIRS pairs is dropped with a warning.
  4. Sanity-band — expiry where D̂ ∉ (0, 1] is dropped with a warning.
  5. Unmatched strikes / zero-bid pairs are excluded from the regression.
  6. CLI — synthetic chain in → forwards parquet out.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from volsurface.preprocess.forward_discount import (
    MIN_PAIRS,
    extract_forward_discount,
    main,
)

_LOGGER_NAME = "volsurface.preprocess.forward_discount"
_DEFAULT_QUOTE = pd.Timestamp("2024-12-31")


def _make_pair_rows(
    *,
    expiration: pd.Timestamp,
    strikes: list[float],
    F: float,
    D: float,
    quote: pd.Timestamp = _DEFAULT_QUOTE,
) -> list[dict[str, object]]:
    """Build (call, put) rows with exact mid so that C_mid - P_mid = D·(F − K).

    Pricing is intentionally synthetic — only the C − P identity matters for
    the regression. Both legs are kept strictly positive so the sane-quote
    filter cannot drop them.
    """
    rows: list[dict[str, object]] = []
    for K in strikes:
        diff = D * (F - K)
        base = max(0.5, abs(diff) + 0.5)
        p_mid = base
        c_mid = base + diff
        for flag, mid in (("C", c_mid), ("P", p_mid)):
            rows.append(
                {
                    "symbol": f"X{int(K)}{flag}",
                    "underlying_symbol": "X",
                    "quote_date": quote,
                    "expiration": expiration,
                    "strike": float(K),
                    "option_type": flag,
                    "bid": float(mid),
                    "ask": float(mid),
                    "last": np.nan,
                    "volume": 1,
                    "open_interest": 1,
                    "bid_size": pd.NA,
                    "ask_size": pd.NA,
                }
            )
    return rows


# ---------------------------------------------------------------------------
# 1. Synthetic round-trip — the headline acceptance bar.
# ---------------------------------------------------------------------------


def test_recovers_synthetic_forward_and_discount() -> None:
    F_true, D_true = 100.0, 0.99
    strikes = [80.0, 90.0, 95.0, 100.0, 105.0, 110.0, 120.0]
    exp = pd.Timestamp("2025-06-30")
    chain = pd.DataFrame(_make_pair_rows(expiration=exp, strikes=strikes, F=F_true, D=D_true))

    out = extract_forward_discount(chain)

    assert list(out.columns) == ["expiration", "F", "D", "n_pairs", "r2"]
    assert len(out) == 1
    np.testing.assert_allclose(out["F"].iloc[0], F_true, atol=1e-10)
    np.testing.assert_allclose(out["D"].iloc[0], D_true, atol=1e-10)
    assert int(out["n_pairs"].iloc[0]) == len(strikes)
    np.testing.assert_allclose(out["r2"].iloc[0], 1.0, atol=1e-10)


# ---------------------------------------------------------------------------
# 2. Multiple expiries — independent recovery.
# ---------------------------------------------------------------------------


def test_multiple_expiries_recovered_independently() -> None:
    strikes = [80.0, 90.0, 100.0, 110.0, 120.0]
    cases = [
        (pd.Timestamp("2025-03-31"), 100.0, 0.995),
        (pd.Timestamp("2025-12-31"), 101.5, 0.97),
        (pd.Timestamp("2026-12-31"), 103.0, 0.94),
    ]
    rows: list[dict[str, object]] = []
    for exp, F, D in cases:
        rows.extend(_make_pair_rows(expiration=exp, strikes=strikes, F=F, D=D))
    chain = pd.DataFrame(rows)

    out = extract_forward_discount(chain).sort_values("expiration").reset_index(drop=True)

    assert len(out) == 3
    for i, (exp, F, D) in enumerate(cases):
        assert out["expiration"].iloc[i] == exp
        np.testing.assert_allclose(out["F"].iloc[i], F, atol=1e-10)
        np.testing.assert_allclose(out["D"].iloc[i], D, atol=1e-10)


# ---------------------------------------------------------------------------
# 3. Edge — expiries with fewer than MIN_PAIRS pairs are dropped.
# ---------------------------------------------------------------------------


def test_expiry_with_too_few_pairs_is_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    assert MIN_PAIRS == 5  # protect the contract from accidental change
    strikes_thin = [95.0, 100.0, 105.0, 110.0]  # 4 < MIN_PAIRS
    strikes_ok = [80.0, 90.0, 100.0, 110.0, 120.0]
    rows = _make_pair_rows(
        expiration=pd.Timestamp("2025-01-31"),
        strikes=strikes_thin,
        F=100.0,
        D=0.99,
    ) + _make_pair_rows(
        expiration=pd.Timestamp("2025-06-30"),
        strikes=strikes_ok,
        F=100.0,
        D=0.99,
    )
    chain = pd.DataFrame(rows)

    with caplog.at_level(logging.WARNING, logger=_LOGGER_NAME):
        out = extract_forward_discount(chain)

    assert len(out) == 1
    assert out["expiration"].iloc[0] == pd.Timestamp("2025-06-30")
    assert any("2025-01-31" in record.message for record in caplog.records)


def test_exactly_min_pairs_is_kept() -> None:
    strikes = [80.0, 90.0, 100.0, 110.0, 120.0]  # exactly MIN_PAIRS
    chain = pd.DataFrame(
        _make_pair_rows(
            expiration=pd.Timestamp("2025-06-30"),
            strikes=strikes,
            F=100.0,
            D=0.99,
        )
    )
    out = extract_forward_discount(chain)
    assert len(out) == 1
    assert int(out["n_pairs"].iloc[0]) == MIN_PAIRS


# ---------------------------------------------------------------------------
# 4. Sanity-band on D̂.
# ---------------------------------------------------------------------------


def test_discount_outside_sanity_band_is_dropped(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """An expiry whose regression returns D̂ ∉ (0, 1] must be dropped."""
    strikes = [80.0, 90.0, 100.0, 110.0, 120.0]
    # D = 1.5 is outside (0, 1]; the regression will recover it but reject it.
    chain = pd.DataFrame(
        _make_pair_rows(
            expiration=pd.Timestamp("2025-06-30"),
            strikes=strikes,
            F=100.0,
            D=1.5,
        )
    )
    with caplog.at_level(logging.WARNING, logger=_LOGGER_NAME):
        out = extract_forward_discount(chain)

    assert out.empty
    assert any("outside" in record.message for record in caplog.records)


# ---------------------------------------------------------------------------
# 5. Filter correctness on the input chain.
# ---------------------------------------------------------------------------


def test_unmatched_strikes_do_not_form_pairs() -> None:
    """Orphan call (no matching put at the same strike) must not enter regression."""
    quote = pd.Timestamp("2024-12-31")
    exp = pd.Timestamp("2025-06-30")
    F, D = 100.0, 0.99
    strikes_paired = [80.0, 90.0, 100.0, 110.0, 120.0]
    rows = _make_pair_rows(expiration=exp, strikes=strikes_paired, F=F, D=D, quote=quote)
    rows.append(
        {
            "symbol": "X130C",
            "underlying_symbol": "X",
            "quote_date": quote,
            "expiration": exp,
            "strike": 130.0,
            "option_type": "C",
            "bid": 0.05,
            "ask": 0.07,
            "last": np.nan,
            "volume": 1,
            "open_interest": 1,
            "bid_size": pd.NA,
            "ask_size": pd.NA,
        }
    )
    chain = pd.DataFrame(rows)

    out = extract_forward_discount(chain)

    assert len(out) == 1
    assert int(out["n_pairs"].iloc[0]) == len(strikes_paired)
    np.testing.assert_allclose(out["F"].iloc[0], F, atol=1e-10)
    np.testing.assert_allclose(out["D"].iloc[0], D, atol=1e-10)


def test_zero_or_crossed_quote_pair_excluded() -> None:
    """A pair with bid <= 0 or ask < bid on either leg must be excluded."""
    quote = pd.Timestamp("2024-12-31")
    exp = pd.Timestamp("2025-06-30")
    strikes = [80.0, 90.0, 100.0, 110.0, 120.0, 130.0]
    rows = _make_pair_rows(expiration=exp, strikes=strikes, F=100.0, D=0.99, quote=quote)
    # Zero out the bid on the K=130 call: pair drops, 5 pairs remain.
    for r in rows:
        if r["strike"] == 130.0 and r["option_type"] == "C":
            r["bid"] = 0.0
    chain = pd.DataFrame(rows)

    out = extract_forward_discount(chain)

    assert len(out) == 1
    assert int(out["n_pairs"].iloc[0]) == 5


# ---------------------------------------------------------------------------
# 6. CLI — end-to-end.
# ---------------------------------------------------------------------------


def test_cli_writes_forwards_parquet(tmp_path: Path) -> None:
    quote = pd.Timestamp("2024-12-31")
    cases = [
        (pd.Timestamp("2025-03-31"), 100.0, 0.995),
        (pd.Timestamp("2025-12-31"), 101.5, 0.97),
    ]
    strikes = [80.0, 90.0, 100.0, 110.0, 120.0]
    rows: list[dict[str, object]] = []
    for exp, F, D in cases:
        rows.extend(_make_pair_rows(expiration=exp, strikes=strikes, F=F, D=D, quote=quote))
    in_path = tmp_path / "spx_chain_2024-12-31.parquet"
    pd.DataFrame(rows).to_parquet(in_path, index=False)

    out_dir = tmp_path / "interim"
    rc = main(["--in", str(in_path), "--out", str(out_dir)])
    assert rc == 0

    out_path = out_dir / "forwards_2024-12-31.parquet"
    assert out_path.exists()
    forwards = pd.read_parquet(out_path)
    assert set(forwards.columns) == {"expiration", "F", "D", "n_pairs", "r2"}
    assert len(forwards) == 2
    np.testing.assert_allclose(sorted(forwards["F"].tolist()), [100.0, 101.5], atol=1e-8)


def test_cli_honours_date_override(tmp_path: Path) -> None:
    quote = pd.Timestamp("2024-12-31")
    exp = pd.Timestamp("2025-06-30")
    strikes = [80.0, 90.0, 100.0, 110.0, 120.0]
    rows = _make_pair_rows(expiration=exp, strikes=strikes, F=100.0, D=0.99, quote=quote)
    in_path = tmp_path / "chain.parquet"
    pd.DataFrame(rows).to_parquet(in_path, index=False)

    out_dir = tmp_path / "interim"
    rc = main(["--in", str(in_path), "--out", str(out_dir), "--date", "2026-01-15"])
    assert rc == 0
    assert (out_dir / "forwards_2026-01-15.parquet").exists()
