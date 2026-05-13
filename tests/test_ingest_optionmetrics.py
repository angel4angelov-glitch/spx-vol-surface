"""Tests for the OptionMetrics ingest (production source per ADR 0007).

The mocked tests (T1–T7, T9) run without network access; they verify the
SQL shape, cache semantics, transform output, and CLI dry-run. The
integration test (T8) is opt-in via ``WRDS_INTEGRATION=1`` and actually
hits WRDS.

``pytest.importorskip("wrds")`` at module top means the file is skipped
(not collected as an error) in environments where the wrds client is not
installed, e.g. lean CI.
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("wrds")

from volsurface.ingest.optionmetrics import (  # noqa: E402
    CANONICAL_CHAIN_COLUMNS,
    SPX_SECID,
    _build_chain_sql,
    _build_underlying_sql,
    fetch_chain,
    fetch_underlying,
    transform_opprcd,
)

QUOTE_DATE = date(2024, 12, 31)
REPO_ROOT = Path(__file__).resolve().parents[1]
FETCH_SCRIPT = REPO_ROOT / "scripts" / "fetch_wrds.py"


@pytest.fixture
def opprcd_response() -> pd.DataFrame:
    """Synthetic opprcd-shaped DataFrame mimicking ``wrds.Connection.raw_sql``.

    Mirrors the column projection in ``_build_chain_sql``. OptionMetrics
    stores ``strike_price`` in 1/1000 dollar units (per table comment),
    hence the ``× 1000`` literals.
    """
    return pd.DataFrame(
        {
            "symbol": [
                "SPXW241231C04500000",
                "SPXW241231P04500000",
                "SPX250117C05000000",
            ],
            "exdate": pd.to_datetime(["2024-12-31", "2024-12-31", "2025-01-17"]),
            "cp_flag": ["C", "P", "C"],
            "strike_price": [4_500_000.0, 4_500_000.0, 5_000_000.0],
            "best_bid": [350.5, 1.20, 925.0],
            "best_offer": [351.0, 1.30, 927.0],
            "volume": [1500.0, np.nan, 80.0],
            "open_interest": [3000.0, np.nan, 200.0],
            "impl_volatility": [0.12, 0.14, 0.18],
        }
    )


@pytest.fixture
def underlying_response() -> pd.DataFrame:
    return pd.DataFrame({"quote_date": pd.to_datetime(["2024-12-31"]), "spot": [5881.63]})


@pytest.fixture
def canonical_chain(opprcd_response: pd.DataFrame) -> pd.DataFrame:
    return transform_opprcd(opprcd_response, quote_date=QUOTE_DATE)


# ---------------------------------------------------------------------------
# Pure transform smoke tests — preserved from the slice-A scaffolding.
# ---------------------------------------------------------------------------


def test_transform_has_exact_canonical_columns_in_order(canonical_chain: pd.DataFrame) -> None:
    assert tuple(canonical_chain.columns) == CANONICAL_CHAIN_COLUMNS


def test_transform_divides_strike_by_thousand(canonical_chain: pd.DataFrame) -> None:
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


def test_transform_fills_nan_volume_and_oi_with_zero(canonical_chain: pd.DataFrame) -> None:
    assert not canonical_chain["volume"].isna().any()
    assert not canonical_chain["open_interest"].isna().any()


def test_transform_last_is_all_nan(canonical_chain: pd.DataFrame) -> None:
    assert canonical_chain["last"].isna().all()


def test_transform_bid_ask_sizes_are_null(canonical_chain: pd.DataFrame) -> None:
    assert canonical_chain["bid_size"].isna().all()
    assert canonical_chain["ask_size"].isna().all()


@pytest.mark.parametrize(
    "forbidden",
    ["impl_volatility", "implied_volatility", "iv", "iv_omx", "mid", "mid_price"],
)
def test_transform_excludes_forbidden_columns(
    canonical_chain: pd.DataFrame, forbidden: str
) -> None:
    """Canonical schema has no vendor IV, no mid, no iv_omx — keep parity strict."""
    assert forbidden not in canonical_chain.columns


# ---------------------------------------------------------------------------
# T1 — mocked-connection schema
# ---------------------------------------------------------------------------


def test_t1_fetch_chain_returns_canonical_schema(
    opprcd_response: pd.DataFrame, tmp_path: Path
) -> None:
    mock_db = MagicMock()
    mock_db.raw_sql.return_value = opprcd_response

    chain = fetch_chain(QUOTE_DATE, conn=mock_db, out_dir=tmp_path)

    assert tuple(chain.columns) == CANONICAL_CHAIN_COLUMNS
    assert len(chain) == 3
    assert mock_db.raw_sql.call_count == 1


# ---------------------------------------------------------------------------
# T2 — cache-first (second call reads disk, does not hit SQL)
# ---------------------------------------------------------------------------


def test_t2_fetch_chain_cache_first(opprcd_response: pd.DataFrame, tmp_path: Path) -> None:
    mock_db = MagicMock()
    mock_db.raw_sql.return_value = opprcd_response

    fetch_chain(QUOTE_DATE, conn=mock_db, out_dir=tmp_path)
    assert mock_db.raw_sql.call_count == 1

    # Second call: mock now raises if SQL is issued — proves the cache hit.
    mock_db.raw_sql.side_effect = AssertionError("cache miss")
    cached = fetch_chain(QUOTE_DATE, conn=mock_db, out_dir=tmp_path)

    assert tuple(cached.columns) == CANONICAL_CHAIN_COLUMNS
    assert mock_db.raw_sql.call_count == 1  # unchanged from before


# ---------------------------------------------------------------------------
# T3 — overwrite=True re-issues SQL even when the cache is present
# ---------------------------------------------------------------------------


def test_t3_fetch_chain_overwrite_re_runs_sql(
    opprcd_response: pd.DataFrame, tmp_path: Path
) -> None:
    mock_db = MagicMock()
    mock_db.raw_sql.return_value = opprcd_response

    fetch_chain(QUOTE_DATE, conn=mock_db, out_dir=tmp_path)
    assert mock_db.raw_sql.call_count == 1

    fetch_chain(QUOTE_DATE, conn=mock_db, overwrite=True, out_dir=tmp_path)
    assert mock_db.raw_sql.call_count == 2


# ---------------------------------------------------------------------------
# T4 — SQL filter check (secid, am_settlement=0, opprcd<YYYY>, parameterised date)
# ---------------------------------------------------------------------------


def test_t4_chain_sql_pins_filters_and_year_partition(
    opprcd_response: pd.DataFrame, tmp_path: Path
) -> None:
    mock_db = MagicMock()
    mock_db.raw_sql.return_value = opprcd_response

    fetch_chain(QUOTE_DATE, conn=mock_db, out_dir=tmp_path)

    call = mock_db.raw_sql.call_args
    sql_arg: str = call.args[0]
    assert "opprcd2024" in sql_arg  # year derived from quote_date
    assert f"secid = {SPX_SECID}" in sql_arg
    assert "am_settlement = 0" in sql_arg
    assert "cp_flag IN ('C', 'P')" in sql_arg
    assert "best_bid > 0" in sql_arg
    assert "best_offer > best_bid" in sql_arg
    assert "%(quote_date)s" in sql_arg  # parameterised, not interpolated
    assert call.kwargs.get("params", {}).get("quote_date") == QUOTE_DATE


# ---------------------------------------------------------------------------
# T5 — fetch_underlying shape
# ---------------------------------------------------------------------------


def test_t5_fetch_underlying_returns_one_row(
    underlying_response: pd.DataFrame, tmp_path: Path
) -> None:
    mock_db = MagicMock()
    mock_db.raw_sql.return_value = underlying_response

    underlying = fetch_underlying(QUOTE_DATE, conn=mock_db, out_dir=tmp_path)

    assert len(underlying) == 1
    assert set(underlying.columns) == {"underlying_symbol", "quote_date", "spot"}
    assert underlying.iloc[0]["underlying_symbol"] == "SPX"
    assert underlying.iloc[0]["spot"] == pytest.approx(5881.63)
    assert underlying.iloc[0]["quote_date"] == pd.Timestamp(QUOTE_DATE)

    call = mock_db.raw_sql.call_args
    assert "secprd2024" in call.args[0]
    assert f"secid = {SPX_SECID}" in call.args[0]


# ---------------------------------------------------------------------------
# T6 — schema parity against the R06 yfinance parquet on disk
# ---------------------------------------------------------------------------


def test_t6_round_trip_matches_canonical_parquet_schema(
    opprcd_response: pd.DataFrame, tmp_path: Path
) -> None:
    reference = REPO_ROOT / "data" / "raw" / "spx_chain_2024-12-31.parquet"
    if not reference.exists():
        pytest.skip("No data/raw/spx_chain_2024-12-31.parquet present")

    ref_df = pd.read_parquet(reference)

    mock_db = MagicMock()
    mock_db.raw_sql.return_value = opprcd_response
    fetch_chain(QUOTE_DATE, conn=mock_db, out_dir=tmp_path)

    written = pd.read_parquet(tmp_path / "spx_chain_2024-12-31.parquet")

    assert tuple(written.columns) == tuple(ref_df.columns)
    for col in ref_df.columns:
        assert str(written[col].dtype) == str(
            ref_df[col].dtype
        ), f"dtype mismatch on {col}: WRDS={written[col].dtype} R06={ref_df[col].dtype}"


# ---------------------------------------------------------------------------
# T7 — non-trading-day / empty result → ValueError
# ---------------------------------------------------------------------------


def test_t7_empty_result_raises_value_error(tmp_path: Path) -> None:
    mock_db = MagicMock()
    mock_db.raw_sql.return_value = pd.DataFrame(
        columns=[
            "symbol",
            "exdate",
            "cp_flag",
            "strike_price",
            "best_bid",
            "best_offer",
            "volume",
            "open_interest",
            "impl_volatility",
        ]
    )

    saturday = date(2025, 9, 27)
    with pytest.raises(ValueError, match="non-trading-day or unavailable"):
        fetch_chain(saturday, conn=mock_db, out_dir=tmp_path)


# ---------------------------------------------------------------------------
# T8 — integration test (opt-in via WRDS_INTEGRATION=1)
# ---------------------------------------------------------------------------


@pytest.mark.skipif(
    os.environ.get("WRDS_INTEGRATION") != "1",
    reason="Set WRDS_INTEGRATION=1 to run live WRDS integration tests",
)
def test_t8_integration_fetch_chain(tmp_path: Path) -> None:
    """Live end-to-end: pull SPX chain for 2024-09-30 and check shape + schema.

    Guarded by the ``WRDS_INTEGRATION`` env var to keep the default test
    run hermetic. Requires ``WRDS_USERNAME`` and a valid ``~/.pgpass``.
    """
    chain = fetch_chain(date(2024, 9, 30), out_dir=tmp_path)
    assert tuple(chain.columns) == CANONICAL_CHAIN_COLUMNS
    assert len(chain) > 100, f"unexpectedly thin chain: {len(chain)} rows"
    assert set(chain["option_type"].unique()) <= {"C", "P"}


# ---------------------------------------------------------------------------
# T9 — CLI dry-run prints SQL and writes no parquet
# ---------------------------------------------------------------------------


def test_t9_cli_dry_run_emits_sql_and_writes_nothing(tmp_path: Path) -> None:
    result = subprocess.run(
        [
            sys.executable,
            str(FETCH_SCRIPT),
            "--dates",
            "2024-09-30",
            "--dry-run",
            "--out",
            str(tmp_path),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    expected_chain_sql = _build_chain_sql(date(2024, 9, 30)).strip()
    expected_und_sql = _build_underlying_sql(date(2024, 9, 30)).strip()
    assert expected_chain_sql in result.stdout
    assert expected_und_sql in result.stdout
    # Dry-run must not touch disk.
    assert not list(tmp_path.glob("*.parquet"))


# ---------------------------------------------------------------------------
# Connection-lifecycle smoke tests
# ---------------------------------------------------------------------------


def test_injected_connection_is_not_closed(opprcd_response: pd.DataFrame, tmp_path: Path) -> None:
    mock_db = MagicMock()
    mock_db.raw_sql.return_value = opprcd_response

    fetch_chain(QUOTE_DATE, conn=mock_db, out_dir=tmp_path)

    mock_db.close.assert_not_called()


def test_owned_connection_is_opened_and_closed(
    opprcd_response: pd.DataFrame, tmp_path: Path
) -> None:
    with patch("volsurface.ingest.optionmetrics.wrds.Connection") as ctor:
        mock_db = MagicMock()
        mock_db.raw_sql.return_value = opprcd_response
        ctor.return_value = mock_db

        fetch_chain(QUOTE_DATE, out_dir=tmp_path)

        ctor.assert_called_once()
        mock_db.close.assert_called_once()
