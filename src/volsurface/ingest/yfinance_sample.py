"""yfinance sample ingest — R06.

Dev-only ingest of SPX option chain from yfinance for smoke-testing the
pipeline shape. The production source is Databento (see ADR 0001). The
`_sample` suffix in the module name signals "not production"; downstream
code must not depend on this module.

The module is split into a pure transform layer (testable without network)
and network-bound fetch helpers. The CLI entrypoint glues them together
and writes canonical parquet files to ``data/raw/``.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Final

import pandas as pd
import yfinance as yf
from tqdm import tqdm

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
YFINANCE_TICKER: Final[str] = "^SPX"


@dataclass(frozen=True)
class IngestPaths:
    """Paths produced by :func:`write_outputs`."""

    chain: Path
    underlying: Path


def _side_to_canonical(
    side_df: pd.DataFrame,
    *,
    option_type: str,
    underlying_symbol: str,
    quote_date: date,
    expiration: date,
) -> pd.DataFrame:
    """Map one side (calls or puts) of a yfinance chain to canonical columns.

    Pure function: no network, no I/O. Caller passes the yfinance-shaped
    DataFrame as-is; this returns a DataFrame with the canonical columns
    *for one side only*. :func:`transform_chain` concatenates both sides.
    """
    n_rows = len(side_df)
    # Volume / OI: schema is int64 (non-nullable). NaN from yfinance on
    # illiquid strikes means "no trades" / "OI not reported"; the project
    # treats both as 0 to honour the int64 contract. Documented in
    # data/README.md.
    volume = side_df["volume"].fillna(0).astype("int64")
    open_interest = side_df["openInterest"].fillna(0).astype("int64")

    return pd.DataFrame(
        {
            "symbol": side_df["contractSymbol"].astype(object).to_numpy(),
            "underlying_symbol": pd.Series([underlying_symbol] * n_rows, dtype=object),
            "quote_date": pd.Series([pd.Timestamp(quote_date)] * n_rows),
            "expiration": pd.Series([pd.Timestamp(expiration)] * n_rows),
            "strike": side_df["strike"].astype("float64").to_numpy(),
            "option_type": pd.Series([option_type] * n_rows, dtype=object),
            "bid": side_df["bid"].astype("float64").to_numpy(),
            "ask": side_df["ask"].astype("float64").to_numpy(),
            "last": side_df["lastPrice"].astype("float64").to_numpy(),
            "volume": volume.to_numpy(),
            "open_interest": open_interest.to_numpy(),
            # yfinance does not expose bid/ask sizes; canonical schema marks them
            # nullable. Pandas nullable Float64 preserves NaN through parquet.
            "bid_size": pd.array([pd.NA] * n_rows, dtype="Int64"),
            "ask_size": pd.array([pd.NA] * n_rows, dtype="Int64"),
        }
    )


def transform_chain(
    calls: pd.DataFrame,
    puts: pd.DataFrame,
    *,
    underlying_symbol: str,
    quote_date: date,
    expiration: date,
) -> pd.DataFrame:
    """Transform a yfinance ``(calls, puts)`` pair to the canonical schema.

    Parameters
    ----------
    calls, puts
        DataFrames as returned by ``Ticker.option_chain(expiry).calls`` and
        ``.puts``. The yfinance column names (``contractSymbol``, ``bid``,
        ``ask``, ``lastPrice``, ``volume``, ``openInterest``, ...) are
        expected.
    underlying_symbol
        Canonical underlying symbol (``"SPX"``; the yfinance ticker
        ``"^SPX"`` is normalized here).
    quote_date
        Trading date the snapshot represents (the yfinance endpoint returns
        a *current* snapshot; passing the date explicitly avoids ambiguity).
    expiration
        Option expiration for this slice.

    Returns
    -------
    pd.DataFrame
        Canonical-schema DataFrame, columns in the order of
        :data:`CANONICAL_CHAIN_COLUMNS`. ``impliedVolatility`` is discarded.
    """
    calls_c = _side_to_canonical(
        calls,
        option_type="C",
        underlying_symbol=underlying_symbol,
        quote_date=quote_date,
        expiration=expiration,
    )
    puts_c = _side_to_canonical(
        puts,
        option_type="P",
        underlying_symbol=underlying_symbol,
        quote_date=quote_date,
        expiration=expiration,
    )
    chain = pd.concat([calls_c, puts_c], ignore_index=True)
    return chain[list(CANONICAL_CHAIN_COLUMNS)]


def fetch_chain(ticker: str = YFINANCE_TICKER) -> tuple[pd.DataFrame, date]:
    """Fetch all expirations for ``ticker``, return canonical chain + snapshot date.

    Network call. The snapshot date is yfinance's clock: this is the most
    recent trading day at the time of the call, not a user-chosen historical
    date (yfinance has no historical chain endpoint).
    """
    t = yf.Ticker(ticker)
    expirations: tuple[str, ...] = tuple(t.options)
    if not expirations:
        raise RuntimeError(
            f"yfinance returned no expirations for {ticker!r}. "
            "Try '^SPXW' or check yfinance version."
        )

    snapshot_date = _resolve_snapshot_date(t)
    canonical_underlying = ticker.lstrip("^").rstrip("W") or UNDERLYING_SYMBOL

    slices: list[pd.DataFrame] = []
    for expiry_str in tqdm(expirations, desc=f"{ticker} chain"):
        chain_obj = t.option_chain(expiry_str)
        expiration = datetime.strptime(expiry_str, "%Y-%m-%d").date()
        slices.append(
            transform_chain(
                calls=chain_obj.calls,
                puts=chain_obj.puts,
                underlying_symbol=canonical_underlying,
                quote_date=snapshot_date,
                expiration=expiration,
            )
        )
    return pd.concat(slices, ignore_index=True), snapshot_date


def _resolve_snapshot_date(ticker_obj: yf.Ticker) -> date:
    """Best-effort snapshot date: most recent trading day from 5d history."""
    hist = ticker_obj.history(period="5d")
    if hist.empty:
        return date.today()
    return hist.index[-1].date()


def fetch_underlying(ticker: str = YFINANCE_TICKER, quote_date: date | None = None) -> pd.DataFrame:
    """Fetch the underlying spot close for ``quote_date`` (or latest if None).

    Network call. Returns a one-row DataFrame: ``underlying_symbol``,
    ``quote_date``, ``spot``.
    """
    t = yf.Ticker(ticker)
    hist = t.history(period="5d")
    if hist.empty:
        raise RuntimeError(f"yfinance returned empty history for {ticker!r}")
    if quote_date is None:
        row = hist.iloc[-1]
        snapshot_date = hist.index[-1].date()
    else:
        target = pd.Timestamp(quote_date)
        idx_dates = pd.DatetimeIndex(hist.index).tz_localize(None).normalize()
        match = idx_dates == target.normalize()
        if not match.any():
            raise RuntimeError(
                f"{ticker} history does not contain {quote_date.isoformat()}; "
                f"available dates: {idx_dates.date.tolist()}"
            )
        row = hist[match].iloc[-1]
        snapshot_date = quote_date
    canonical_underlying = ticker.lstrip("^").rstrip("W") or UNDERLYING_SYMBOL
    return pd.DataFrame(
        {
            "underlying_symbol": [canonical_underlying],
            "quote_date": [pd.Timestamp(snapshot_date)],
            "spot": [float(row["Close"])],
        }
    )


def write_outputs(
    chain: pd.DataFrame,
    underlying: pd.DataFrame,
    *,
    out_dir: Path,
    quote_date: date,
) -> IngestPaths:
    """Write the canonical chain and underlying parquets to ``out_dir``.

    Filenames follow the convention from data/README.md:
    ``spx_chain_<YYYY-MM-DD>.parquet`` and ``spx_underlying_<YYYY-MM-DD>.parquet``.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    date_iso = quote_date.isoformat()
    chain_path = out_dir / f"spx_chain_{date_iso}.parquet"
    underlying_path = out_dir / f"spx_underlying_{date_iso}.parquet"
    chain.to_parquet(chain_path, index=False)
    underlying.to_parquet(underlying_path, index=False)
    return IngestPaths(chain=chain_path, underlying=underlying_path)


def _default_out_dir() -> Path:
    """Resolve ``<repo_root>/data/raw`` relative to this file."""
    return Path(__file__).resolve().parents[3] / "data" / "raw"


def main(argv: list[str] | None = None) -> int:
    """CLI: ``python -m volsurface.ingest.yfinance_sample [--date YYYY-MM-DD] [--out PATH]``.

    yfinance returns a *current* snapshot only. ``--date`` is recorded as the
    quote_date column but does not control the data; if it disagrees with the
    snapshot yfinance actually returns, the snapshot date wins and a warning
    is printed.
    """
    parser = argparse.ArgumentParser(
        description="R06 yfinance sample ingest: pull SPX chain, write canonical parquet.",
    )
    parser.add_argument(
        "--date",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        default=None,
        help="Requested quote date (YYYY-MM-DD). yfinance returns the latest "
        "snapshot regardless; if they disagree, the snapshot date is used.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output directory. Defaults to <repo_root>/data/raw.",
    )
    parser.add_argument(
        "--ticker",
        default=YFINANCE_TICKER,
        help=f"yfinance ticker (default: {YFINANCE_TICKER}).",
    )
    args = parser.parse_args(argv)

    out_dir = args.out if args.out is not None else _default_out_dir()
    chain, snapshot_date = fetch_chain(ticker=args.ticker)
    if args.date is not None and args.date != snapshot_date:
        print(
            f"[yfinance_sample] requested {args.date.isoformat()}, "
            f"got snapshot {snapshot_date.isoformat()} (yfinance has no historical "
            f"chain endpoint). Using snapshot date.",
            file=sys.stderr,
        )

    underlying = fetch_underlying(ticker=args.ticker, quote_date=snapshot_date)
    paths = write_outputs(
        chain=chain,
        underlying=underlying,
        out_dir=out_dir,
        quote_date=snapshot_date,
    )
    size_mb = paths.chain.stat().st_size / (1024 * 1024)
    print(
        f"[yfinance_sample] wrote {len(chain):,} chain rows " f"({size_mb:.2f} MB) → {paths.chain}",
    )
    print(f"[yfinance_sample] wrote underlying → {paths.underlying}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
