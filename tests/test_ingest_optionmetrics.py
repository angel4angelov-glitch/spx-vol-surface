"""Integration test for the OptionMetrics ingest — Slice A of PROJECT.md Week 1.

Goal: verify ``fetch_spx_chain`` returns a DataFrame conforming to the
canonical schema declared in data/README.md, given a mocked
``wrds.Connection``. No live network call required.

Schema parity with ``volsurface.ingest.yfinance_sample`` is verified by the
column-set test; the canonical column tuple is duplicated in each ingest
module by design (the production module must not import the dev-only
yfinance module — see comment in ``optionmetrics.py``).
"""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

from volsurface.ingest.optionmetrics import (
    CANONICAL_CHAIN_COLUMNS,
    SPX_SECID,
    fetch_spx_chain,
    transform_opprcd,
)

QUOTE_DATE = date(2024, 12, 31)


@pytest.fixture
def opprcd_response() -> pd.DataFrame:
    """Synthetic opprcd-shaped DataFrame mimicking ``wrds.Connection.raw_sql``.

    Mirrors the column projection issued by ``fetch_spx_chain``. OptionMetrics
    stores ``strike_price`` in 1/1000 dollar units (per the table comment),
    hence the ``× 1000`` literals.
    """
    return pd.DataFrame(
        {
            "symbol": [
                "SPXW241231C04500000",
                "SPXW241231P04500000",
                "SPX250117C05000000",
            ],
            "date": pd.to_datetime(["2024-12-31"] * 3),
            "exdate": pd.to_datetime(["2024-12-31", "2024-12-31", "2025-01-17"]),
            "cp_flag": ["C", "P", "C"],
            "strike_price": [4_500_000.0, 4_500_000.0, 5_000_000.0],
            "best_bid": [350.5, 1.20, 925.0],
            "best_offer": [351.0, 1.30, 927.0],
            "volume": [1500.0, np.nan, 80.0],  # NaN on no-trade strikes
            "open_interest": [3000.0, np.nan, 200.0],
        }
    )


@pytest.fixture
def canonical_chain(opprcd_response: pd.DataFrame) -> pd.DataFrame:
    return transform_opprcd(opprcd_response, quote_date=QUOTE_DATE)


def test_transform_has_exact_canonical_columns_in_order(canonical_chain: pd.DataFrame) -> None:
    assert tuple(canonical_chain.columns) == CANONICAL_CHAIN_COLUMNS


def test_transform_divides_strike_by_thousand(canonical_chain: pd.DataFrame) -> None:
    """OptionMetrics opprcd stores strike_price as strike × 1000."""
    np.testing.assert_array_equal(
        canonical_chain["strike"].to_numpy(),
        np.array([4500.0, 4500.0, 5000.0]),
    )


@pytest.mark.parametrize(
    ("column", "expected_dtype"),
    [
        ("strike", "float64"),
        ("bid", "float64"),
        ("ask", "float64"),
        ("last", "float64"),
        ("volume", "int64"),
        ("open_interest", "int64"),
    ],
)
def test_transform_numeric_dtypes_exact(
    canonical_chain: pd.DataFrame, column: str, expected_dtype: str
) -> None:
    assert str(canonical_chain[column].dtype) == expected_dtype


@pytest.mark.parametrize("column", ["symbol", "underlying_symbol", "option_type"])
def test_transform_string_columns_are_object_dtype(
    canonical_chain: pd.DataFrame, column: str
) -> None:
    assert canonical_chain[column].dtype == object


@pytest.mark.parametrize("column", ["quote_date", "expiration"])
def test_transform_date_columns_are_datetime(canonical_chain: pd.DataFrame, column: str) -> None:
    assert pd.api.types.is_datetime64_any_dtype(canonical_chain[column])


def test_transform_fills_nan_volume_and_oi_with_zero(canonical_chain: pd.DataFrame) -> None:
    assert not canonical_chain["volume"].isna().any()
    assert not canonical_chain["open_interest"].isna().any()
    assert (canonical_chain["volume"] >= 0).all()
    assert (canonical_chain["open_interest"] >= 0).all()


def test_transform_last_is_all_nan(canonical_chain: pd.DataFrame) -> None:
    """opprcd has no last-trade price; canonical ``last`` is NaN throughout."""
    assert canonical_chain["last"].isna().all()


def test_transform_bid_ask_sizes_are_null(canonical_chain: pd.DataFrame) -> None:
    assert canonical_chain["bid_size"].isna().all()
    assert canonical_chain["ask_size"].isna().all()


def test_transform_quote_date_and_underlying_set(canonical_chain: pd.DataFrame) -> None:
    assert (canonical_chain["quote_date"] == pd.Timestamp(QUOTE_DATE)).all()
    assert (canonical_chain["underlying_symbol"] == "SPX").all()


def test_transform_preserves_bid_ask_atomically(canonical_chain: pd.DataFrame) -> None:
    """No silent mid computation; bid/ask preserved exactly from source."""
    row = canonical_chain[canonical_chain["symbol"] == "SPXW241231C04500000"].iloc[0]
    assert row["bid"] == 350.5
    assert row["ask"] == 351.0
    assert row["option_type"] == "C"


@pytest.mark.parametrize(
    "forbidden",
    ["impl_volatility", "implied_volatility", "iv", "mid", "mid_price"],
)
def test_transform_excludes_forbidden_columns(
    canonical_chain: pd.DataFrame, forbidden: str
) -> None:
    """Anti-patterns: ingest must not carry vendor IVs or mid prices."""
    assert forbidden not in canonical_chain.columns


def test_fetch_spx_chain_queries_correct_secid_and_table(
    opprcd_response: pd.DataFrame,
) -> None:
    mock_db = MagicMock()
    mock_db.raw_sql.return_value = opprcd_response

    chain = fetch_spx_chain(QUOTE_DATE, db=mock_db)

    assert mock_db.raw_sql.call_count == 1
    call = mock_db.raw_sql.call_args
    sql_arg: str = call.args[0]
    assert "opprcd2024" in sql_arg  # year derived from quote_date
    assert f"secid = {SPX_SECID}" in sql_arg  # hardcoded SPX
    # quote_date must be parameterised, not interpolated
    assert "%(quote_date)s" in sql_arg
    assert call.kwargs.get("params", {}).get("quote_date") == QUOTE_DATE

    assert tuple(chain.columns) == CANONICAL_CHAIN_COLUMNS
    assert len(chain) == 3


def test_fetch_spx_chain_does_not_close_injected_connection(
    opprcd_response: pd.DataFrame,
) -> None:
    mock_db = MagicMock()
    mock_db.raw_sql.return_value = opprcd_response

    fetch_spx_chain(QUOTE_DATE, db=mock_db)

    mock_db.close.assert_not_called()


def test_fetch_spx_chain_opens_and_closes_own_connection(
    opprcd_response: pd.DataFrame,
) -> None:
    """Without an injected db, the function owns the wrds.Connection lifecycle."""
    with patch("volsurface.ingest.optionmetrics.wrds.Connection") as ctor:
        mock_db = MagicMock()
        mock_db.raw_sql.return_value = opprcd_response
        ctor.return_value = mock_db

        fetch_spx_chain(QUOTE_DATE)

        ctor.assert_called_once()
        mock_db.close.assert_called_once()
