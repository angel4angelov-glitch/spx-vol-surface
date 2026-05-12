"""Tests for the pre-flight chain-quality gate (ADR 0008).

The gate runs before SSVI (F1) fit and rejects dates with too few
fittable maturities, where "fittable" mirrors the downstream pipeline:
parity-regression survival (Slice C's ``MIN_PAIRS``) and per-expiry
strike count after the ADR-0006 filter (``svi_day`` default
``n_strikes_min=20``).
"""

from __future__ import annotations

import dataclasses
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from volsurface.preprocess.chain_quality_gate import (
    MIN_FITTED_MATURITIES,
    ChainQualityResult,
    assess_chain_quality,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]
_RAW_DIR = _REPO_ROOT / "data" / "raw"

_GOOD_DATE = date(2024, 12, 31)
_THIN_DATE = date(2026, 5, 8)

_skip_no_good = pytest.mark.skipif(
    not (_RAW_DIR / f"spx_chain_{_GOOD_DATE.isoformat()}.parquet").exists(),
    reason="2024-12-31 raw chain not present.",
)
_skip_no_thin = pytest.mark.skipif(
    not (_RAW_DIR / f"spx_chain_{_THIN_DATE.isoformat()}.parquet").exists(),
    reason="2026-05-08 raw chain not present.",
)


# ---------------------------------------------------------------------------
# Synthetic chain builder — mirrors the canonical parquet schema closely
# enough to drive both forward_discount and the gate's downstream filters.
# ---------------------------------------------------------------------------


def _make_fittable_expiry(
    *,
    expiration: pd.Timestamp,
    quote: pd.Timestamp,
    F: float,
    D: float,
    n_strikes: int = 25,
    span: float = 0.40,
) -> list[dict[str, object]]:
    """Build (call, put) rows for one expiry that survives parity + filters.

    Strikes are spread symmetrically around ``F`` over ``±span·F`` so that
    OTM puts and OTM calls are both well-represented; quotes are priced
    via the parity identity ``C − P = D·(F − K)`` plus a base above
    intrinsic so the ADR-0006 ``mid ≥ intrinsic + tick`` gate passes.
    """
    rows: list[dict[str, object]] = []
    strikes = np.linspace(F * (1.0 - span), F * (1.0 + span), n_strikes)
    for K in strikes:
        diff = D * (F - K)
        # Base sized above max(intrinsic) + tick so both legs clear the
        # ADR-0006 ``mid > intrinsic + tick`` filter, and well under F so
        # they also clear ``mid <= F + tick``.
        base = max(2.0, abs(diff) + 2.0)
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


def _make_synthetic_chain(
    *,
    n_fittable: int,
    quote: pd.Timestamp,
    F: float = 100.0,
    D: float = 0.99,
) -> pd.DataFrame:
    """Build a synthetic chain with exactly ``n_fittable`` fittable expiries."""
    expiries = [quote + pd.Timedelta(days=30 * (i + 1)) for i in range(n_fittable)]
    rows: list[dict[str, object]] = []
    for exp in expiries:
        rows.extend(_make_fittable_expiry(expiration=exp, quote=quote, F=F, D=D))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# T1 — real-data smoke: known-good date passes the default threshold.
# ---------------------------------------------------------------------------


@_skip_no_good
def test_t1_good_date_passes() -> None:
    chain = pd.read_parquet(_RAW_DIR / f"spx_chain_{_GOOD_DATE.isoformat()}.parquet")
    result = assess_chain_quality(chain)
    assert isinstance(result, ChainQualityResult)
    assert result.date == _GOOD_DATE
    assert result.passes is True
    assert result.n_expiries_fittable >= MIN_FITTED_MATURITIES
    assert result.reason is None
    assert result.threshold == MIN_FITTED_MATURITIES


# ---------------------------------------------------------------------------
# T2 — real-data smoke: known-thin date is rejected with the expected count.
# ---------------------------------------------------------------------------


@_skip_no_thin
def test_t2_thin_date_rejected() -> None:
    chain = pd.read_parquet(_RAW_DIR / f"spx_chain_{_THIN_DATE.isoformat()}.parquet")
    result = assess_chain_quality(chain)
    assert result.date == _THIN_DATE
    assert result.passes is False
    # Slice G's run on 2026-05-08 yielded exactly 1 fittable maturity; any
    # change here is a structural shift that must be investigated.
    assert result.n_expiries_fittable == 1
    assert result.reason is not None
    assert "thin-data" in result.reason


# ---------------------------------------------------------------------------
# T3 — synthetic chain with N = MIN_FITTED_MATURITIES passes.
# ---------------------------------------------------------------------------


def test_t3_synthetic_at_threshold_passes() -> None:
    quote = pd.Timestamp("2024-12-31")
    chain = _make_synthetic_chain(n_fittable=MIN_FITTED_MATURITIES, quote=quote)
    result = assess_chain_quality(chain)
    assert result.passes is True
    assert result.n_expiries_fittable == MIN_FITTED_MATURITIES
    assert result.reason is None


# ---------------------------------------------------------------------------
# T4 — synthetic chain with N = MIN_FITTED_MATURITIES - 1 is rejected.
# ---------------------------------------------------------------------------


def test_t4_synthetic_below_threshold_rejected() -> None:
    quote = pd.Timestamp("2024-12-31")
    n = MIN_FITTED_MATURITIES - 1
    chain = _make_synthetic_chain(n_fittable=n, quote=quote)
    result = assess_chain_quality(chain)
    assert result.passes is False
    assert result.n_expiries_fittable == n
    assert result.reason is not None
    assert f"{n}" in result.reason and f"{MIN_FITTED_MATURITIES}" in result.reason


# ---------------------------------------------------------------------------
# T5 — custom threshold override is honoured.
# ---------------------------------------------------------------------------


@_skip_no_good
def test_t5_threshold_override() -> None:
    chain = pd.read_parquet(_RAW_DIR / f"spx_chain_{_GOOD_DATE.isoformat()}.parquet")
    baseline = assess_chain_quality(chain)
    n_fittable = baseline.n_expiries_fittable

    # Threshold above the actual count rejects; below or equal accepts.
    above = assess_chain_quality(chain, threshold=n_fittable + 1)
    assert above.passes is False
    assert above.threshold == n_fittable + 1

    at_count = assess_chain_quality(chain, threshold=n_fittable)
    assert at_count.passes is True
    assert at_count.threshold == n_fittable


# ---------------------------------------------------------------------------
# T6 — ChainQualityResult is frozen.
# ---------------------------------------------------------------------------


def test_t6_result_is_frozen() -> None:
    result = ChainQualityResult(
        date=date(2024, 12, 31),
        n_expiries_raw=10,
        n_expiries_fittable=7,
        threshold=5,
        passes=True,
        reason=None,
    )
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.passes = False  # type: ignore[misc]
