"""CLI for pulling SPX option chains from OptionMetrics IvyDB US via WRDS.

Usage::

    # Specific dates (comma-separated):
    python scripts/fetch_wrds.py --dates 2025-09-30,2025-12-31

    # A date range with a step (daily | weekly | monthly):
    python scripts/fetch_wrds.py --date-range 2024-01-01:2024-12-31 --step monthly

    # Show the SQL that would run, do not connect:
    python scripts/fetch_wrds.py --dates 2024-09-30 --dry-run

Auth: ``WRDS_USERNAME`` env var + ``~/.pgpass`` for password caching.

Exit codes: ``0`` on full success (or dry-run); ``1`` if one or more
per-date fetches fail. Per-date failures do **not** abort the loop.
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from volsurface.ingest.optionmetrics import (
    _build_chain_sql,
    _build_connection,
    _build_underlying_sql,
    _chain_cache_path,
    _default_data_dir,
    _underlying_cache_path,
    fetch_chain,
    fetch_underlying,
)


def _parse_date(s: str) -> date:
    return datetime.strptime(s, "%Y-%m-%d").date()


def _parse_dates_arg(s: str) -> list[date]:
    return [_parse_date(piece.strip()) for piece in s.split(",") if piece.strip()]


def _parse_range_arg(s: str) -> tuple[date, date]:
    try:
        start_s, end_s = s.split(":")
    except ValueError as e:
        raise argparse.ArgumentTypeError(
            f"--date-range expects 'YYYY-MM-DD:YYYY-MM-DD', got {s!r}"
        ) from e
    return _parse_date(start_s), _parse_date(end_s)


def _expand_range(start: date, end: date, step: str) -> list[date]:
    if end < start:
        raise ValueError(f"--date-range end {end} precedes start {start}")
    if step == "daily":
        delta = timedelta(days=1)
        out: list[date] = []
        cur = start
        while cur <= end:
            out.append(cur)
            cur += delta
        return out
    if step == "weekly":
        delta = timedelta(days=7)
        out = []
        cur = start
        while cur <= end:
            out.append(cur)
            cur += delta
        return out
    if step == "monthly":
        out = []
        cur = start
        while cur <= end:
            out.append(cur)
            year = cur.year + (cur.month // 12)
            month = (cur.month % 12) + 1
            day = min(cur.day, 28)
            cur = date(year, month, day)
        return out
    raise ValueError(f"unknown --step {step!r}")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Pull SPX option chains from OptionMetrics IvyDB US via WRDS "
            "and write canonical parquets to data/raw/."
        ),
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--dates",
        type=_parse_dates_arg,
        help="Comma-separated trading dates (YYYY-MM-DD).",
    )
    group.add_argument(
        "--date-range",
        type=_parse_range_arg,
        dest="date_range",
        help="Inclusive date range 'YYYY-MM-DD:YYYY-MM-DD'. Use --step to control density.",
    )
    parser.add_argument(
        "--step",
        choices=("daily", "weekly", "monthly"),
        default="daily",
        help="Step size when expanding --date-range (default: daily).",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Re-pull even if the per-date parquet already exists on disk.",
    )
    parser.add_argument(
        "--no-underlying",
        action="store_true",
        help="Skip pulling the underlying spot (chain only).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the SQL that would be issued; do not connect to WRDS.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Log the SQL of every executed query.",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Output directory. Defaults to <repo_root>/data/raw.",
    )
    return parser


def _emit_dry_run_sql(dates: list[date], with_underlying: bool) -> None:
    for d in dates:
        print(f"-- chain SQL for {d.isoformat()} (target: spx_chain_{d.isoformat()}.parquet)")
        print(_build_chain_sql(d).strip())
        if with_underlying:
            print(
                f"-- underlying SQL for {d.isoformat()} "
                f"(target: spx_underlying_{d.isoformat()}.parquet)"
            )
            print(_build_underlying_sql(d).strip())


def _run_fetches(
    dates: list[date],
    *,
    overwrite: bool,
    with_underlying: bool,
    verbose: bool,
    out_dir: Path,
) -> tuple[int, int, int, list[tuple[date, str]]]:
    attempted = 0
    cache_hits = 0
    pulled = 0
    failures: list[tuple[date, str]] = []

    conn = _build_connection()
    try:
        for d in dates:
            attempted += 1
            chain_path = _chain_cache_path(d, out_dir)
            chain_cached = chain_path.exists() and not overwrite
            try:
                if verbose:
                    if chain_cached:
                        print(f"[cache] chain {d.isoformat()} → {chain_path}", file=sys.stderr)
                    else:
                        print(f"[sql ] {_build_chain_sql(d).strip()}", file=sys.stderr)
                chain = fetch_chain(d, conn=conn, overwrite=overwrite, out_dir=out_dir)
                if chain_cached:
                    cache_hits += 1
                else:
                    pulled += 1

                if with_underlying:
                    und_path = _underlying_cache_path(d, out_dir)
                    und_cached = und_path.exists() and not overwrite
                    if verbose:
                        if und_cached:
                            print(
                                f"[cache] underlying {d.isoformat()} → {und_path}",
                                file=sys.stderr,
                            )
                        else:
                            print(
                                f"[sql ] {_build_underlying_sql(d).strip()}",
                                file=sys.stderr,
                            )
                    fetch_underlying(d, conn=conn, overwrite=overwrite, out_dir=out_dir)

                print(
                    f"[ok ] {d.isoformat()} chain rows={len(chain):,}"
                    f" ({'cache' if chain_cached else 'wrds'})"
                )
            except Exception as e:
                failures.append((d, str(e)))
                print(f"[fail] {d.isoformat()}: {e}", file=sys.stderr)
    finally:
        conn.close()

    return attempted, cache_hits, pulled, failures


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.dates is not None:
        dates = args.dates
    else:
        start, end = args.date_range
        dates = _expand_range(start, end, args.step)

    out_dir = args.out if args.out is not None else _default_data_dir()

    if args.dry_run:
        _emit_dry_run_sql(dates, with_underlying=not args.no_underlying)
        print(
            f"[dry-run] {len(dates)} date(s); target dir: {out_dir}",
            file=sys.stderr,
        )
        return 0

    attempted, cache_hits, pulled, failures = _run_fetches(
        dates,
        overwrite=args.overwrite,
        with_underlying=not args.no_underlying,
        verbose=args.verbose,
        out_dir=out_dir,
    )

    print(
        f"[summary] attempted={attempted} cache={cache_hits} "
        f"pulled={pulled} failed={len(failures)}",
    )
    if failures:
        for d, msg in failures:
            print(f"  - {d.isoformat()}: {msg}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
