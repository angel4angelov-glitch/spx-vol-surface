"""OptionMetrics IvyDB US ingest via WRDS — production source per ADR 0007.

Public API:

- :func:`fetch_chain` — pull one trading day of the SPX option chain, cache-first.
- :func:`fetch_underlying` — pull SPX spot for one trading day, cache-first.
- :func:`transform_opprcd` — pure transform from WRDS opprcd projection to
  the canonical 13-column chain schema.
- :func:`_build_connection` — internal helper that opens a WRDS session,
  honouring ``WRDS_USERNAME`` from env for headless use.

Auth model: ``~/.pgpass`` caches the WRDS password after the first
successful interactive session; the username is **not** cached (set
``WRDS_USERNAME`` in env to skip the prompt). The first session of a 7-day
window triggers Duo 2FA on the user's device.

Table choice: ADR 0007 names ``optionm.stdopd<YYYY>`` as the source. That
table is empirically the **standardised** options dataset
(``strike_price`` always equals ``forward_price``, no ``best_bid`` /
``best_offer`` / ``volume`` / ``am_settlement`` columns — it is an
interpolated grid, not the market chain). The real per-contract market
chain lives in ``optionm.opprcd<YYYY>`` (~381M rows for 2024). This module
uses ``opprcd<YYYY>``; ADR 0007's table list will be corrected in a
follow-up. Verified empirically 2026-05-13.

Cache: per-date parquet at ``data/raw/spx_chain_<YYYY-MM-DD>.parquet`` and
``data/raw/spx_underlying_<YYYY-MM-DD>.parquet``. Existing file is treated
as a cache hit unless ``overwrite=True``.

Schema: matches :data:`CANONICAL_CHAIN_COLUMNS` (see ``data/README.md``)
exactly. ``impl_volatility`` from OptionMetrics is **not** carried in the
canonical chain — when F3 acceptance needs it as a cross-check it will be
fetched via a separate side-channel, keeping the canonical schema stable
for all downstream consumers.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Final, Protocol

import numpy as np
import pandas as pd
import wrds

# Mirrors volsurface.ingest.yfinance_sample.CANONICAL_CHAIN_COLUMNS.
# Duplicated deliberately: the production module must not depend on the
# dev-only yfinance_sample (which would force a yfinance import on every
# production code path). The shared schema is declared in data/README.md
# and pinned by the column-set tests in each ingest module's test file.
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
# Verified 2026-05-13 via optionm.secnmd; see ADR 0007.
SPX_SECID: Final[int] = 108105
# Documented for .pgpass tooling; actual connection routes via the wrds client.
WRDS_HOST: Final[str] = "wrds-pgdata.wharton.upenn.edu"
WRDS_USERNAME_ENV: Final[str] = "WRDS_USERNAME"


@dataclass(frozen=True)
class IngestPaths:
    """Paths written by :func:`fetch_chain` and :func:`fetch_underlying`."""

    chain: Path
    underlying: Path | None = None


class _WRDSConnection(Protocol):
    """Minimal slice of ``wrds.Connection`` consumed here — enables test injection."""

    def raw_sql(self, sql: str, params: dict[str, object] | None = ...) -> pd.DataFrame: ...

    def close(self) -> None: ...


def _default_data_dir() -> Path:
    """Resolve ``<repo_root>/data/raw`` relative to this file."""
    return Path(__file__).resolve().parents[3] / "data" / "raw"


def _opprcd_table(quote_date: date) -> str:
    """OptionMetrics partitions option prices per calendar year of the quote date."""
    return f"optionm.opprcd{quote_date.year}"


def _secprd_table(quote_date: date) -> str:
    """OptionMetrics partitions security prices per calendar year of the quote date."""
    return f"optionm.secprd{quote_date.year}"


def _build_chain_sql(quote_date: date) -> str:
    """Return the parameterised SQL for one SPX trading day from ``opprcd<YYYY>``.

    Filters applied server-side to minimise transfer:

    - ``secid = SPX_SECID`` — single underlying.
    - ``date = %(quote_date)s`` — single trading day (parameterised).
    - ``am_settlement = 0`` — PM-settled SPX only (excludes AM-settled
      quarterlies / weeklies that share the secid but settle on the open).
    - ``cp_flag IN ('C', 'P')`` — defensive; opprcd should not contain
      other values, but the constraint is cheap.
    - ``best_bid > 0 AND best_offer > best_bid`` — discards stale-quote
      rows where the bid is zero or the spread inverted; these would fail
      preprocess anyway and pulling them wastes bandwidth.
    """
    table = _opprcd_table(quote_date)
    return f"""
        SELECT symbol,
               exdate,
               cp_flag,
               strike_price,
               best_bid,
               best_offer,
               volume,
               open_interest,
               impl_volatility
        FROM {table}
        WHERE secid = {SPX_SECID}
          AND date = %(quote_date)s
          AND am_settlement = 0
          AND cp_flag IN ('C', 'P')
          AND best_bid > 0
          AND best_offer > best_bid
    """


def _build_underlying_sql(quote_date: date) -> str:
    """Return the parameterised SQL for one SPX spot row from ``secprd<YYYY>``."""
    table = _secprd_table(quote_date)
    return f"""
        SELECT date AS quote_date, close AS spot
        FROM {table}
        WHERE secid = {SPX_SECID}
          AND date = %(quote_date)s
    """


def transform_opprcd(
    raw: pd.DataFrame,
    *,
    quote_date: date,
    underlying_symbol: str = UNDERLYING_SYMBOL,
) -> pd.DataFrame:
    """Map an OptionMetrics ``opprcd<YYYY>`` projection to the canonical schema.

    ``strike_price`` in opprcd is stored as strike × 1000 (per the table
    comment); divided here. ``impl_volatility`` is read but **dropped**
    from the canonical frame — schema parity with the yfinance dev source
    requires exactly 13 columns. ``last`` is emitted as NaN (opprcd has
    no last-trade price) and ``bid_size`` / ``ask_size`` as nullable
    ``Int64`` ``pd.NA`` (no exchange-level depth in IvyDB).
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


def _build_connection() -> wrds.Connection:
    """Open a WRDS session. Reads ``WRDS_USERNAME`` from env for headless use.

    The first session per Duo 2FA window prompts the user's device. The
    ``~/.pgpass`` cache covers the password but not the username, so the
    env var (or an interactive run that supplies the username) is required
    for fully headless execution.
    """
    username = os.environ.get(WRDS_USERNAME_ENV)
    if username:
        return wrds.Connection(wrds_username=username)
    return wrds.Connection()


def _chain_cache_path(quote_date: date, out_dir: Path) -> Path:
    return out_dir / f"spx_chain_{quote_date.isoformat()}.parquet"


def _underlying_cache_path(quote_date: date, out_dir: Path) -> Path:
    return out_dir / f"spx_underlying_{quote_date.isoformat()}.parquet"


def fetch_chain(
    quote_date: date,
    *,
    conn: _WRDSConnection | None = None,
    overwrite: bool = False,
    out_dir: Path | None = None,
) -> pd.DataFrame:
    """Pull one trading day of the SPX option chain from OptionMetrics.

    Cache-first: if ``data/raw/spx_chain_<date>.parquet`` exists and
    ``overwrite`` is ``False``, reads it from disk and returns. Otherwise
    issues the SQL query, transforms to the canonical schema, writes the
    parquet, and returns the in-memory frame.

    When ``conn`` is supplied the caller owns its lifecycle; otherwise a
    fresh ``wrds.Connection`` is opened and closed for this call.

    Raises ``ValueError`` if the query returns zero rows (non-trading day,
    a holiday, or a date the IvyDB partition has not loaded yet).
    """
    out = out_dir if out_dir is not None else _default_data_dir()
    cache_path = _chain_cache_path(quote_date, out)
    if cache_path.exists() and not overwrite:
        return pd.read_parquet(cache_path)

    sql = _build_chain_sql(quote_date)
    if conn is None:
        active: _WRDSConnection = _build_connection()
        owns_conn = True
    else:
        active = conn
        owns_conn = False
    try:
        raw = active.raw_sql(sql, params={"quote_date": quote_date})
    finally:
        if owns_conn:
            active.close()

    if raw is None or len(raw) == 0:
        raise ValueError(
            f"OptionMetrics returned 0 rows for SPX on {quote_date.isoformat()} "
            "(non-trading-day or unavailable date)"
        )

    chain = transform_opprcd(raw, quote_date=quote_date)
    out.mkdir(parents=True, exist_ok=True)
    chain.to_parquet(cache_path, index=False)
    return chain


def fetch_underlying(
    quote_date: date,
    *,
    conn: _WRDSConnection | None = None,
    overwrite: bool = False,
    out_dir: Path | None = None,
) -> pd.DataFrame:
    """Pull the SPX spot close for ``quote_date`` from ``secprd<YYYY>``.

    Returns a 1-row DataFrame with columns ``(underlying_symbol,
    quote_date, spot)``, matching the canonical underlying schema used by
    the yfinance dev source.

    Cache-first and connection-ownership semantics mirror
    :func:`fetch_chain`.
    """
    out = out_dir if out_dir is not None else _default_data_dir()
    cache_path = _underlying_cache_path(quote_date, out)
    if cache_path.exists() and not overwrite:
        return pd.read_parquet(cache_path)

    sql = _build_underlying_sql(quote_date)
    if conn is None:
        active: _WRDSConnection = _build_connection()
        owns_conn = True
    else:
        active = conn
        owns_conn = False
    try:
        raw = active.raw_sql(sql, params={"quote_date": quote_date})
    finally:
        if owns_conn:
            active.close()

    if raw is None or len(raw) == 0:
        raise ValueError(
            f"OptionMetrics returned 0 rows for SPX spot on {quote_date.isoformat()} "
            "(non-trading-day or unavailable date)"
        )

    spot = float(raw["spot"].iloc[0])
    underlying = pd.DataFrame(
        {
            "underlying_symbol": [UNDERLYING_SYMBOL],
            "quote_date": [pd.Timestamp(quote_date)],
            "spot": [spot],
        }
    )
    out.mkdir(parents=True, exist_ok=True)
    underlying.to_parquet(cache_path, index=False)
    return underlying
