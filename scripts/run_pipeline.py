"""End-to-end multi-date pipeline entrypoint (Slice G CLI).

Loops the F1 (SSVI calibration) → F2 (surface grid) → F3 (no-arb
diagnostics) cascade across N quote dates. Writes per-date artefacts
under ``data/processed/per_date/{date}/`` and an aggregate parquet +
six-panel plot at the run level.

Usage:

  python scripts/run_pipeline.py                          # auto-discover
  python scripts/run_pipeline.py --dates 2024-12-31,2026-05-08
  python scripts/run_pipeline.py --overwrite              # force re-run
  python scripts/run_pipeline.py --no-aggregate           # skip aggregate
"""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime
from pathlib import Path

from volsurface.pipeline.orchestrator import (
    PipelineResult,
    run_dates,
)

# Bold-stdout helper for the trigger-2 fire-rate gate.
_BOLD = "\033[1m"
_RESET = "\033[0m"

# ADR-0003 reversal trigger fire-rate threshold.
_TRIGGER_RATE_THRESHOLD = 0.05


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _parse_date_csv(value: str) -> list[date]:
    parts = [s.strip() for s in value.split(",") if s.strip()]
    return [datetime.strptime(s, "%Y-%m-%d").date() for s in parts]


def _auto_discover(raw_dir: Path) -> list[date]:
    """Find every ``spx_chain_{date}.parquet`` on disk; sort ascending."""
    out: list[date] = []
    for p in sorted(raw_dir.glob("spx_chain_*.parquet")):
        stem = p.stem.removeprefix("spx_chain_")
        try:
            out.append(date.fromisoformat(stem))
        except ValueError:
            continue
    return out


def _print_summary(pipeline: PipelineResult) -> None:
    n_attempted = len(pipeline.dates_attempted)
    n_succeeded = sum(1 for r in pipeline.date_results if r.success)
    n_rejected = sum(1 for r in pipeline.date_results if r.chain_quality_rejected)
    n_failed = n_attempted - n_succeeded - n_rejected
    n_triggered = sum(1 for r in pipeline.date_results if r.trigger_2_fired)

    print("=" * 80)
    print(f"Slice G summary  —  {n_attempted} attempted")
    print("-" * 80)
    print(f"  succeeded : {n_succeeded}")
    print(f"  rejected  : {n_rejected}  (ADR-0008 thin-data gate)")
    print(f"  failed    : {n_failed}")
    print(f"  triggered : {n_triggered}  (ADR-0003 Reversal Trigger 2)")
    if pipeline.aggregate_path is not None:
        print(f"\n  aggregate : {pipeline.aggregate_path}")
    if pipeline.aggregate_plot_path is not None:
        print(f"  plot      : {pipeline.aggregate_plot_path}")
    print()

    if n_rejected > 0:
        print("Rejected (thin data, ADR 0008):")
        for r in pipeline.date_results:
            if r.chain_quality_rejected:
                print(f"  - {r.date.isoformat()}: {r.error}")
        print()

    if n_failed > 0:
        print("Failures:")
        for r in pipeline.date_results:
            if not r.success and not r.chain_quality_rejected:
                print(f"  - {r.date.isoformat()}: {r.error}")
        print()

    if n_triggered > 0:
        print("Trigger-2 firings:")
        for r in pipeline.date_results:
            if r.trigger_2_fired:
                print(f"  - {r.date.isoformat()}  (parquet + plot retained)")
        print()

    if n_attempted > 0:
        trigger_rate = n_triggered / n_attempted
        if trigger_rate > _TRIGGER_RATE_THRESHOLD:
            print(
                f"{_BOLD}WARNING  ADR-0003 Reversal Trigger 2 fired on "
                f"{n_triggered}/{n_attempted} ({trigger_rate:.1%}) of attempted "
                f"dates — above the {_TRIGGER_RATE_THRESHOLD:.0%} threshold. "
                f"eSSVI escalation may be required.{_RESET}"
            )
            print()


def main(argv: list[str] | None = None) -> int:
    """CLI for the Slice G multi-date orchestrator."""
    parser = argparse.ArgumentParser(
        description=(
            "Multi-date pipeline orchestrator (Slice G). Loops F1 → F2 → F3 "
            "across N dates, writes per-date artefacts and an aggregate."
        )
    )
    parser.add_argument(
        "--dates",
        type=_parse_date_csv,
        default=None,
        help="Comma-separated ISO dates (YYYY-MM-DD,...). Overrides --auto-discover.",
    )
    parser.add_argument(
        "--auto-discover",
        action="store_true",
        help="Discover every spx_chain_{date}.parquet under data/raw/. Default behaviour.",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Force re-run on cached per-date artefacts.",
    )
    parser.add_argument(
        "--no-aggregate",
        action="store_true",
        help="Skip the aggregate parquet + plot at the end of the run.",
    )
    parser.add_argument(
        "--fail-hard",
        action="store_true",
        help="Re-raise on the first per-date failure (default: fail-soft).",
    )
    parser.add_argument(
        "--raw-dir",
        type=Path,
        default=None,
        help="Override raw-chain directory. Default: <repo>/data/raw.",
    )
    parser.add_argument(
        "--processed-dir",
        type=Path,
        default=None,
        help="Override processed directory. Default: <repo>/data/processed.",
    )
    parser.add_argument(
        "--plots-dir",
        type=Path,
        default=None,
        help="Override plots directory. Default: <repo>/plots.",
    )
    args = parser.parse_args(argv)

    raw_dir = args.raw_dir or (_repo_root() / "data" / "raw")
    processed_dir = args.processed_dir or (_repo_root() / "data" / "processed")
    plots_dir = args.plots_dir or (_repo_root() / "plots")

    if args.dates is not None:
        dates = args.dates
    else:
        # Auto-discover is the default.
        dates = _auto_discover(raw_dir)
        if not dates:
            print(
                f"[run_pipeline] no spx_chain_*.parquet found under {raw_dir}; " f"nothing to do.",
                file=sys.stderr,
            )
            return 0

    print(
        f"[run_pipeline] attempting {len(dates)} date(s): " f"{[d.isoformat() for d in dates]}",
        file=sys.stderr,
    )

    pipeline = run_dates(
        dates,
        fail_soft=not args.fail_hard,
        overwrite=args.overwrite,
        write_aggregate=not args.no_aggregate,
        raw_dir=raw_dir,
        processed_dir=processed_dir,
        plots_dir=plots_dir,
    )

    _print_summary(pipeline)

    # Exit 0 on full success and on ADR-0008 audited rejections; 1 only
    # on genuine F1/F2/F3 failures. Aggregate is still written across the
    # surviving successes when ``write_aggregate=True``.
    n_failed = sum(
        1 for r in pipeline.date_results if not r.success and not r.chain_quality_rejected
    )
    return 1 if n_failed > 0 else 0


if __name__ == "__main__":
    raise SystemExit(main())
