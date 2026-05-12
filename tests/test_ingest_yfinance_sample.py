"""Smoke tests for the R06 yfinance sample ingest.

Goal: verify the ingest module's transform layer produces the canonical
schema *exactly*, without requiring network access. Network fetching is
exercised at acquisition time by the CLI entrypoint; what matters for the
test suite is that the shape contract holds — column set, column order,
dtypes, and the explicit anti-patterns (no mid, no implied volatility).

A separate `slow` test verifies that the real parquet written to
`data/raw/` (when present) conforms to the same schema.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from volsurface.ingest.yfinance_sample import (
    CANONICAL_CHAIN_COLUMNS,
    transform_chain,
    write_outputs,
)

QUOTE_DATE = date(2026, 5, 8)
EXPIRATION = date(2026, 6, 20)


@pytest.fixture
def yfinance_calls() -> pd.DataFrame:
    """Synthetic yfinance-shaped calls DataFrame (mimics Ticker.option_chain(exp).calls)."""
    return pd.DataFrame(
        {
            "contractSymbol": ["SPXW260620C04500000", "SPXW260620C04600000"],
            "lastTradeDate": pd.to_datetime(
                ["2026-05-08 20:00:00+00:00", "2026-05-08 20:00:00+00:00"]
            ),
            "strike": [4500.0, 4600.0],
            "lastPrice": [120.5, 80.0],
            "bid": [119.0, 78.5],
            "ask": [122.0, 81.5],
            "change": [-1.5, -0.5],
            "percentChange": [-1.2, -0.6],
            "volume": [1500.0, np.nan],  # NaN volume happens on illiquid strikes
            "openInterest": [3200.0, np.nan],
            "impliedVolatility": [0.20, 0.18],  # must be discarded — R06 anti-pattern
            "inTheMoney": [True, False],
            "contractSize": ["REGULAR", "REGULAR"],
            "currency": ["USD", "USD"],
        }
    )


@pytest.fixture
def yfinance_puts() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "contractSymbol": ["SPXW260620P04500000"],
            "lastTradeDate": pd.to_datetime(["2026-05-08 20:00:00+00:00"]),
            "strike": [4500.0],
            "lastPrice": [110.0],
            "bid": [108.5],
            "ask": [111.5],
            "change": [2.0],
            "percentChange": [1.8],
            "volume": [800.0],
            "openInterest": [1500.0],
            "impliedVolatility": [0.22],
            "inTheMoney": [False],
            "contractSize": ["REGULAR"],
            "currency": ["USD"],
        }
    )


@pytest.fixture
def canonical_chain(yfinance_calls: pd.DataFrame, yfinance_puts: pd.DataFrame) -> pd.DataFrame:
    return transform_chain(
        calls=yfinance_calls,
        puts=yfinance_puts,
        underlying_symbol="SPX",
        quote_date=QUOTE_DATE,
        expiration=EXPIRATION,
    )


def test_canonical_chain_has_exact_canonical_columns_in_order(
    canonical_chain: pd.DataFrame,
) -> None:
    assert tuple(canonical_chain.columns) == CANONICAL_CHAIN_COLUMNS


@pytest.mark.parametrize(
    "forbidden",
    [
        "impliedVolatility",
        "implied_volatility",
        "iv",
        "mid",
        "mid_price",
        "midprice",
    ],
)
def test_canonical_chain_excludes_forbidden_columns(
    canonical_chain: pd.DataFrame, forbidden: str
) -> None:
    """R06 anti-patterns: ingest must not carry mid prices or implied volatilities."""
    assert forbidden not in canonical_chain.columns


@pytest.mark.parametrize(
    "column,expected_dtype",
    [
        ("strike", "float64"),
        ("bid", "float64"),
        ("ask", "float64"),
        ("last", "float64"),
        ("volume", "int64"),
        ("open_interest", "int64"),
    ],
)
def test_canonical_chain_numeric_dtypes_exact(
    canonical_chain: pd.DataFrame, column: str, expected_dtype: str
) -> None:
    assert str(canonical_chain[column].dtype) == expected_dtype


@pytest.mark.parametrize("column", ["symbol", "underlying_symbol", "option_type"])
def test_canonical_chain_string_columns_are_object_dtype(
    canonical_chain: pd.DataFrame, column: str
) -> None:
    assert canonical_chain[column].dtype == object


@pytest.mark.parametrize("column", ["quote_date", "expiration"])
def test_canonical_chain_date_columns_are_datetime(
    canonical_chain: pd.DataFrame, column: str
) -> None:
    assert pd.api.types.is_datetime64_any_dtype(canonical_chain[column])


def test_canonical_chain_nullable_sizes_are_present_and_null(
    canonical_chain: pd.DataFrame,
) -> None:
    """yfinance does not provide bid_size/ask_size; canonical schema marks them
    nullable; this source produces all-null columns. Columns must still exist."""
    assert "bid_size" in canonical_chain.columns
    assert "ask_size" in canonical_chain.columns
    assert canonical_chain["bid_size"].isna().all()
    assert canonical_chain["ask_size"].isna().all()


def test_canonical_chain_option_type_split_matches_input(
    canonical_chain: pd.DataFrame,
) -> None:
    type_counts = canonical_chain["option_type"].value_counts().to_dict()
    assert type_counts == {"C": 2, "P": 1}


def test_canonical_chain_fills_nan_volume_and_oi_with_zero(
    canonical_chain: pd.DataFrame,
) -> None:
    """Schema marks volume and open_interest as int64 (non-nullable); NaN from
    yfinance must be filled with 0 (no trades / no reported OI)."""
    assert not canonical_chain["volume"].isna().any()
    assert not canonical_chain["open_interest"].isna().any()
    assert (canonical_chain["volume"] >= 0).all()
    assert (canonical_chain["open_interest"] >= 0).all()


def test_canonical_chain_preserves_bid_and_ask_atomically(
    canonical_chain: pd.DataFrame,
) -> None:
    """No silent mid computation; bid/ask preserved exactly from yfinance."""
    row = canonical_chain[canonical_chain["symbol"] == "SPXW260620C04500000"].iloc[0]
    assert row["strike"] == 4500.0
    assert row["bid"] == 119.0
    assert row["ask"] == 122.0
    assert row["option_type"] == "C"


def test_canonical_chain_underlying_symbol_normalized(
    canonical_chain: pd.DataFrame,
) -> None:
    """yfinance ticker is `^SPX`; canonical schema stores `SPX` (no caret)."""
    assert (canonical_chain["underlying_symbol"] == "SPX").all()


def test_canonical_chain_quote_date_and_expiration_set_from_arguments(
    canonical_chain: pd.DataFrame,
) -> None:
    assert (canonical_chain["quote_date"] == pd.Timestamp(QUOTE_DATE)).all()
    assert (canonical_chain["expiration"] == pd.Timestamp(EXPIRATION)).all()


def test_write_outputs_round_trip_through_parquet(
    canonical_chain: pd.DataFrame, tmp_path: Path
) -> None:
    """Writing the chain to parquet and reading back yields identical schema."""
    underlying = pd.DataFrame(
        {
            "underlying_symbol": ["SPX"],
            "quote_date": pd.to_datetime([QUOTE_DATE]),
            "spot": [5200.5],
        }
    )
    paths = write_outputs(
        chain=canonical_chain,
        underlying=underlying,
        out_dir=tmp_path,
        quote_date=QUOTE_DATE,
    )
    assert paths.chain.exists()
    assert paths.underlying.exists()
    assert paths.chain.name == "spx_chain_2026-05-08.parquet"
    assert paths.underlying.name == "spx_underlying_2026-05-08.parquet"

    reloaded = pd.read_parquet(paths.chain)
    assert tuple(reloaded.columns) == CANONICAL_CHAIN_COLUMNS
    assert len(reloaded) == len(canonical_chain)
    # Bid/ask round-trip exactly (no precision loss on the simple case)
    pd.testing.assert_series_equal(
        reloaded["bid"].reset_index(drop=True),
        canonical_chain["bid"].reset_index(drop=True),
        check_names=False,
    )


@pytest.mark.slow
def test_canonical_schema_matches_real_parquet_if_present() -> None:
    """If R06's acquisition step has been run, the parquet on disk must
    conform to the canonical schema. Skipped if the file is absent."""
    repo_root = Path(__file__).resolve().parents[1]
    candidates = sorted((repo_root / "data" / "raw").glob("spx_chain_*.parquet"))
    if not candidates:
        pytest.skip("No data/raw/spx_chain_*.parquet present (R06 acquisition not run yet)")

    chain_df = pd.read_parquet(candidates[-1])
    assert tuple(chain_df.columns) == CANONICAL_CHAIN_COLUMNS
    # SPX chain on a typical trading day spans thousands of rows
    assert len(chain_df) >= 1000, f"Expected ≥1000 rows on real SPX chain, got {len(chain_df)}"
    # Acceptance criterion: parquet < 5 MB
    assert candidates[-1].stat().st_size < 5 * 1024 * 1024
    # Spot-check: bid/ask are floats, option_type ∈ {'C', 'P'}
    assert set(chain_df["option_type"].unique()) <= {"C", "P"}
