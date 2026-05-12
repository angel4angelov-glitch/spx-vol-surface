"""OptionMetrics IvyDB US ingest via WRDS — production source per ADR 0007.

Slice A of PROJECT.md Week 1: one SPX trading day → one canonical parquet
file in ``data/raw/``. Date and secid are hardcoded; no caching, no
calendar handling, no symbol resolution — those land in later slices.

The module is split into a pure transform layer (testable without a live
WRDS connection) and a thin fetch helper that issues one parameterised
``raw_sql`` query. The CLI entrypoint glues them together.
"""

from __future__ import annotations

import argparse
import os
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Final, Protocol

import numpy as np
import pandas as pd
import wrds

# Mirrors volsurface.ingest.yfinance_sample.CANONICAL_CHAIN_COLUMNS.
# Duplicated deliberately: the production module must not depend on the
# dev-only yfinance_sample (which would force a yfinance import on every
# production code path). The shared schema is declared in data/README.md
# and pinned by the column-set test in each ingest module's test file.
CANONICAL_CHAIN_COLUMNS: Final[tuple[str, ...]] = (
    "symbol",
    "underlying_symbol",
    "quote_date",
    "expiration",
    "strike",
    "option_type",
    "bid",
    "ask",
    "last",
    "volume",
    "open_interest",
    "bid_size",
    "ask_size",
)

UNDERLYING_SYMBOL: Final[str] = "SPX"
# Verified 2026-05-11 against optionm.secnmd: ticker='SPX', issuer='CBOE S&P 500 INDEX'.
SPX_SECID: Final[int] = 108105
HARDCODED_QUOTE_DATE: Final[date] = date(2024, 12, 31)
WRDS_USERNAME_ENV: Final[str] = "WRDS_USERNAME"


@dataclass(frozen=True)
class IngestPaths:
    chain: Path


class _WRDSConnection(Protocol):
    """Minimal slice of wrds.Connection consumed here — enables clean test injection."""

    def raw_sql(self, sql: str, params: dict[str, object] | None = ...) -> pd.DataFrame: ...

    def close(self) -> None: ...


def transform_opprcd(
    raw: pd.DataFrame,
    *,
    quote_date: date,
    underlying_symbol: str = UNDERLYING_SYMBOL,
) -> pd.DataFrame:
    """Map an OptionMetrics ``opprcd<YYYY>`` projection to the canonical schema.

    ``strike_price`` in the source is stored as strike × 1000 (per the table
    comment in ``optionm.opprcd2024``); divided here. ``opprcd`` has no
    last-trade price and no bid/ask sizes, so ``last`` is emitted as NaN and
    the size columns as nullable Int64 ``pd.NA``.
    """
    n = len(raw)
    return pd.DataFrame(
        {
            "symbol": raw["symbol"].astype(object).to_numpy(),
            "underlying_symbol": pd.Series([underlying_symbol] * n, dtype=object),
            "quote_date": pd.Series([pd.Timestamp(quote_date)] * n, dtype="datetime64[ns]"),
            "expiration": pd.to_datetime(raw["exdate"]).astype("datetime64[ns]"),
            "strike": (raw["strike_price"].astype("float64") / 1000.0).to_numpy(),
            "option_type": raw["cp_flag"].astype(object).to_numpy(),
            "bid": raw["best_bid"].astype("float64").to_numpy(),
            "ask": raw["best_offer"].astype("float64").to_numpy(),
            "last": np.full(n, np.nan, dtype="float64"),
            "volume": raw["volume"].fillna(0).astype("int64").to_numpy(),
            "open_interest": raw["open_interest"].fillna(0).astype("int64").to_numpy(),
            "bid_size": pd.array([pd.NA] * n, dtype="Int64"),
            "ask_size": pd.array([pd.NA] * n, dtype="Int64"),
        }
    )[list(CANONICAL_CHAIN_COLUMNS)]


def _opprcd_table(quote_date: date) -> str:
    """OptionMetrics partitions ``opprcd`` per calendar year of the quote date."""
    return f"optionm.opprcd{quote_date.year}"


def _build_chain_sql(quote_date: date) -> str:
    table = _opprcd_table(quote_date)
    return f"""
        SELECT symbol, date, exdate, cp_flag, strike_price,
               best_bid, best_offer, volume, open_interest
        FROM {table}
        WHERE secid = {SPX_SECID}
          AND date = %(quote_date)s
    """


def _open_connection() -> wrds.Connection:
    """Open a WRDS session. Reads ``WRDS_USERNAME`` from env for headless use.

    The university account requires Duo 2FA on the first session per window;
    ``~/.pgpass`` caches the password but not the username. Setting
    ``WRDS_USERNAME`` lets the CLI run without interactive prompts.
    """
    username = os.environ.get(WRDS_USERNAME_ENV)
    if username:
        return wrds.Connection(wrds_username=username)
    return wrds.Connection()


def fetch_spx_chain(
    quote_date: date,
    *,
    db: _WRDSConnection | None = None,
) -> pd.DataFrame:
    """Pull one trading day of the SPX chain (secid=108105) from OptionMetrics.

    When ``db`` is supplied the caller owns its lifecycle; otherwise this
    function opens and closes its own ``wrds.Connection``.
    """
    sql = _build_chain_sql(quote_date)
    if db is None:
        conn: _WRDSConnection = _open_connection()
        owns_conn = True
    else:
        conn = db
        owns_conn = False
    try:
        raw = conn.raw_sql(sql, params={"quote_date": quote_date})
    finally:
        if owns_conn:
            conn.close()
    return transform_opprcd(raw, quote_date=quote_date)


def write_chain(chain: pd.DataFrame, *, out_dir: Path, quote_date: date) -> IngestPaths:
    """Write the canonical chain to ``out_dir/spx_chain_<YYYY-MM-DD>.parquet``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    chain_path = out_dir / f"spx_chain_{quote_date.isoformat()}.parquet"
    chain.to_parquet(chain_path, index=False)
    return IngestPaths(chain=chain_path)


def _default_out_dir() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "raw"


def main(argv: list[str] | None = None) -> int:
    """CLI: ``python -m volsurface.ingest.optionmetrics [--date YYYY-MM-DD] [--out PATH]``.

    Defaults to the hardcoded Slice A date (2024-12-31). Re-pulls every time;
    caching lands in a later slice.
    """
    parser = argparse.ArgumentParser(
        description=(
            "Slice A: pull SPX option chain for one trading day from "
            "OptionMetrics IvyDB US via WRDS, write canonical parquet."
        )
    )
    parser.add_argument(
        "--date",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        default=HARDCODED_QUOTE_DATE,
        help=f"Trading date (YYYY-MM-DD). Default: {HARDCODED_QUOTE_DATE.isoformat()}.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output directory. Defaults to <repo_root>/data/raw.",
    )
    args = parser.parse_args(argv)

    out_dir = args.out if args.out is not None else _default_out_dir()
    chain = fetch_spx_chain(args.date)
    paths = write_chain(chain, out_dir=out_dir, quote_date=args.date)

    size_mb = paths.chain.stat().st_size / (1024 * 1024)
    print(
        f"[optionmetrics] wrote {len(chain):,} chain rows " f"({size_mb:.2f} MB) → {paths.chain}",
        file=sys.stderr,
    )
    print(chain.head())
    print(f"shape: {chain.shape}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
