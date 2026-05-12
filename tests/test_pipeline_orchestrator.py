"""Tests for Slice G — multi-date pipeline orchestration.

The orchestrator wires raw chain → forward extraction → BS inversion →
per-slice raw SVI (Slice E2) → SSVI (F1) → surface grid (F2) → no-arb
(F3), persists per-date artefacts, and aggregates across N dates.

T1–T10 mirror the slice brief. Real-data tests use the chains on disk;
the synthetic tests run against the mock plus monkeypatched no-arb output.
"""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import pandas as pd
import pytest

if TYPE_CHECKING:
    from collections.abc import Iterable

from volsurface.fit.no_arbitrage import ButterflyResult, CalendarPairResult, LeeResult
from volsurface.fit.surface_grid import K_GRID, T_GRID_DAYS
from volsurface.pipeline.orchestrator import (
    DateResult,
    PipelineResult,
    run_dates,
    run_one_date,
)

# ---------------------------------------------------------------------------
# Shared fixtures: dates currently on disk and the canonical raw-data path.
# ---------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parents[1]
_RAW_DIR = _REPO_ROOT / "data" / "raw"


def _dates_on_disk() -> list[date]:
    """Find every spx_chain_{date}.parquet currently on disk."""
    out: list[date] = []
    for p in sorted(_RAW_DIR.glob("spx_chain_*.parquet")):
        stem = p.stem.removeprefix("spx_chain_")
        try:
            out.append(date.fromisoformat(stem))
        except ValueError:
            continue
    return out


_ON_DISK = _dates_on_disk()
_CANONICAL = date(2024, 12, 31)
_HAS_CANONICAL = _CANONICAL in _ON_DISK
_THIN_DATE = date(2026, 5, 8)
_HAS_THIN = _THIN_DATE in _ON_DISK

_skip_no_data = pytest.mark.skipif(
    not _HAS_CANONICAL,
    reason="2024-12-31 raw chain not present; rerun Slice A first.",
)
_skip_no_thin = pytest.mark.skipif(
    not _HAS_THIN,
    reason="2026-05-08 raw chain not present.",
)


@pytest.fixture
def tmp_processed(tmp_path: Path) -> Path:
    """Per-test processed-dir fixture so tests don't clash with real data."""
    return tmp_path / "processed"


@pytest.fixture
def tmp_plots(tmp_path: Path) -> Path:
    return tmp_path / "plots"


# ---------------------------------------------------------------------------
# T1 — run_one_date(2024-12-31) wires F1+F2+F3 end-to-end.
# ---------------------------------------------------------------------------


@pytest.mark.slow
@_skip_no_data
def test_t1_run_one_date_real(tmp_processed: Path, tmp_plots: Path) -> None:
    result = run_one_date(
        _CANONICAL,
        overwrite=True,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    assert isinstance(result, DateResult)
    assert result.success, f"expected success; got error={result.error!r}"
    assert result.error is None
    assert result.duration_sec > 0.0
    assert result.ssvi_params_path is not None and result.ssvi_params_path.exists()
    assert result.surface_grid_path is not None and result.surface_grid_path.exists()
    assert result.no_arb_path is not None and result.no_arb_path.exists()

    # Per-date layout enforced.
    per_date_dir = tmp_processed / "per_date" / _CANONICAL.isoformat()
    assert (per_date_dir / "ssvi_params.parquet").exists()
    assert (per_date_dir / "surface_grid.parquet").exists()
    assert (per_date_dir / "no_arb.parquet").exists()
    assert (per_date_dir / "result.json").exists()
    assert (per_date_dir / "plots" / "no_arb.png").exists()

    # F1 schema preserved.
    ssvi_df = pd.read_parquet(per_date_dir / "ssvi_params.parquet")
    assert len(ssvi_df) == 1
    assert {"rho", "eta", "gamma", "theta", "theta_quality"}.issubset(ssvi_df.columns)

    # F2 schema preserved (54 rows on the ADR-0004 grid).
    grid_df = pd.read_parquet(per_date_dir / "surface_grid.parquet")
    assert len(grid_df) == len(K_GRID) * len(T_GRID_DAYS)

    # F3 schema preserved (long-form per-check rows).
    no_arb_df = pd.read_parquet(per_date_dir / "no_arb.parquet")
    assert set(no_arb_df["check_name"].unique()) == {"butterfly", "calendar", "lee"}


# ---------------------------------------------------------------------------
# T2 — run_dates over the on-disk subset returns a populated PipelineResult.
# ---------------------------------------------------------------------------


@pytest.mark.slow
@_skip_no_data
def test_t2_run_dates_multi(tmp_processed: Path, tmp_plots: Path) -> None:
    dates = _ON_DISK
    assert len(dates) >= 1, "need at least one disk date for this test"
    pipeline = run_dates(
        dates,
        fail_soft=True,
        overwrite=True,
        write_aggregate=True,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    assert isinstance(pipeline, PipelineResult)
    assert pipeline.dates_attempted == tuple(dates)
    assert len(pipeline.date_results) == len(dates)
    # Aggregate parquet is written if any date succeeded.
    if any(r.success for r in pipeline.date_results):
        assert pipeline.aggregate_path is not None and pipeline.aggregate_path.exists()
    # Plot path is set + exists when there's an aggregate.
    if pipeline.aggregate_plot_path is not None:
        assert pipeline.aggregate_plot_path.exists()


# ---------------------------------------------------------------------------
# T3 — fake date with fail_soft=True records the failure, does not raise.
# ---------------------------------------------------------------------------


def test_t3_fake_date_fail_soft(tmp_processed: Path, tmp_plots: Path) -> None:
    fake = date(1999, 1, 1)
    pipeline = run_dates(
        [fake],
        fail_soft=True,
        overwrite=True,
        write_aggregate=False,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    assert len(pipeline.date_results) == 1
    r = pipeline.date_results[0]
    assert r.success is False
    assert r.error is not None and r.error != ""
    assert pipeline.aggregate_path is None


# ---------------------------------------------------------------------------
# T4 — fake date with fail_soft=False raises.
# ---------------------------------------------------------------------------


def test_t4_fake_date_fail_hard(tmp_processed: Path, tmp_plots: Path) -> None:
    fake = date(1999, 1, 1)
    with pytest.raises(Exception):  # noqa: B017,PT011 — orchestrator may raise any subclass
        run_dates(
            [fake],
            fail_soft=False,
            overwrite=True,
            write_aggregate=False,
            processed_dir=tmp_processed,
            plots_dir=tmp_plots,
        )


# ---------------------------------------------------------------------------
# T5 — aggregate parquet schema check (real data; reads back).
# ---------------------------------------------------------------------------


_EXPECTED_AGG_COLUMNS: tuple[str, ...] = (
    "date",
    "tenor_days",
    "theta_t",
    "theta_t_quality",
    "rho",
    "eta",
    "gamma",
    "lee_b_right",
    "lee_b_left",
    "lee_b_worst",
    "thm_4_2_i_metric",
    "thm_4_2_ii_metric",
    "durrleman_min_g",
    "durrleman_frac_negative",
    "calendar_min_delta_w",
    "trigger_2_fired",
    "duration_sec",
)


@pytest.mark.slow
@_skip_no_data
def test_t5_aggregate_schema(tmp_processed: Path, tmp_plots: Path) -> None:
    pipeline = run_dates(
        [_CANONICAL],
        fail_soft=True,
        overwrite=True,
        write_aggregate=True,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    assert pipeline.aggregate_path is not None
    agg_df = pd.read_parquet(pipeline.aggregate_path)
    for col in _EXPECTED_AGG_COLUMNS:
        assert col in agg_df.columns, f"missing aggregate column: {col}"
    n_succeeded = sum(1 for r in pipeline.date_results if r.success)
    assert len(agg_df) == n_succeeded * len(T_GRID_DAYS)
    # Calendar Δw is NaN at the shortest tenor only.
    shortest = min(T_GRID_DAYS)
    short_rows = agg_df.loc[agg_df["tenor_days"] == shortest]
    assert short_rows["calendar_min_delta_w"].isna().all()
    other_rows = agg_df.loc[agg_df["tenor_days"] != shortest]
    assert other_rows["calendar_min_delta_w"].notna().all()


# ---------------------------------------------------------------------------
# T6 — idempotency on overwrite=False (second call duration_sec == 0.0).
# ---------------------------------------------------------------------------


@pytest.mark.slow
@_skip_no_data
def test_t6_idempotency(tmp_processed: Path, tmp_plots: Path) -> None:
    first = run_one_date(
        _CANONICAL,
        overwrite=True,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    assert first.success
    assert first.duration_sec > 0.0

    second = run_one_date(
        _CANONICAL,
        overwrite=False,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    assert second.success
    assert second.duration_sec == 0.0
    assert second.error is None
    # The cached run should report the same artefact paths.
    assert second.ssvi_params_path == first.ssvi_params_path


# ---------------------------------------------------------------------------
# T7 — overwrite=True forces re-run, both calls report positive duration.
# ---------------------------------------------------------------------------


@pytest.mark.slow
@_skip_no_data
def test_t7_overwrite_forces_rerun(tmp_processed: Path, tmp_plots: Path) -> None:
    first = run_one_date(
        _CANONICAL,
        overwrite=True,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    second = run_one_date(
        _CANONICAL,
        overwrite=True,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    assert first.success and second.success
    assert first.duration_sec > 0.0
    assert second.duration_sec > 0.0


# ---------------------------------------------------------------------------
# T8 — empty dates list: 0 attempts, no aggregate, no exception.
# ---------------------------------------------------------------------------


def test_t8_empty_dates(tmp_processed: Path, tmp_plots: Path) -> None:
    pipeline = run_dates(
        [],
        fail_soft=True,
        overwrite=False,
        write_aggregate=True,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    assert pipeline.dates_attempted == ()
    assert pipeline.date_results == ()
    assert pipeline.aggregate_path is None


# ---------------------------------------------------------------------------
# T9 — trigger-2 fire-through: monkeypatch the no-arb check so trigger 2
#       fires on the canonical date; the orchestrator records success=True,
#       trigger_2_fired=True, and the aggregate retains the date.
# ---------------------------------------------------------------------------


def _butterfly_failing(_: object) -> list[ButterflyResult]:
    """Synthesise a butterfly result list whose first T fails."""
    out: list[ButterflyResult] = []
    for i, t in enumerate(T_GRID_DAYS):
        min_g = -0.01 if i == 0 else 0.10
        out.append(
            ButterflyResult(
                T_days=int(t),
                min_g=float(min_g),
                k_argmin=-0.30,
                frac_negative=0.05 if i == 0 else 0.0,
                pass_flag=bool(min_g >= -1e-8),
                curvature_metric_i=0.15,
                curvature_metric_ii=2.5,
                curvature_pass_i=True,
                curvature_pass_ii=True,
            )
        )
    return out


def _calendar_clean(_: object) -> tuple[list[CalendarPairResult], dict[str, float | bool]]:
    sorted_t = sorted(T_GRID_DAYS)
    pairs = list(zip(sorted_t[:-1], sorted_t[1:], strict=True))
    res = [
        CalendarPairResult(
            T_lower_days=int(lo),
            T_upper_days=int(hi),
            min_delta_w=1e-3,
            k_argmin=0.10,
            pass_flag=True,
        )
        for lo, hi in pairs
    ]
    meta: dict[str, float | bool] = {
        "theorem_4_1_metric": 1.4,
        "theorem_4_1_pass": True,
        "theta_monotone": True,
    }
    return res, meta


def _lee_clean(_: object) -> list[LeeResult]:
    return [
        LeeResult(
            T_days=int(t),
            b_right=0.05,
            b_left=0.10,
            b_worst=0.10,
            pass_right=True,
            pass_left=True,
            pass_worst=True,
        )
        for t in T_GRID_DAYS
    ]


@pytest.mark.slow
@_skip_no_data
def test_t9_trigger_2_fires_through(
    tmp_processed: Path, tmp_plots: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Patch the F3 entry points used by the orchestrator so the canonical
    # date's surface fails the Durrleman gate without invalidating F1/F2.
    import volsurface.pipeline.orchestrator as orch

    monkeypatch.setattr(orch, "check_butterfly", _butterfly_failing)
    monkeypatch.setattr(orch, "check_calendar", _calendar_clean)
    monkeypatch.setattr(orch, "check_lee_wings", _lee_clean)

    pipeline = run_dates(
        [_CANONICAL],
        fail_soft=True,
        overwrite=True,
        write_aggregate=True,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    assert len(pipeline.date_results) == 1
    r = pipeline.date_results[0]
    # Per ADR 0003 fallback: trigger-2 firing does NOT mark the date a
    # failure; it remains in the aggregate flagged for downstream filtering.
    assert r.success is True
    assert r.trigger_2_fired is True
    assert pipeline.aggregate_path is not None
    agg = pd.read_parquet(pipeline.aggregate_path)
    assert (agg["date"] == pd.Timestamp(_CANONICAL).date()).all()
    assert agg["trigger_2_fired"].all()


# ---------------------------------------------------------------------------
# T10 — aggregate parquet round-trips losslessly.
# ---------------------------------------------------------------------------


@pytest.mark.slow
@_skip_no_data
def test_t10_aggregate_roundtrip(tmp_processed: Path, tmp_plots: Path) -> None:
    pipeline = run_dates(
        [_CANONICAL],
        fail_soft=True,
        overwrite=True,
        write_aggregate=True,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    assert pipeline.aggregate_path is not None
    on_disk = pd.read_parquet(pipeline.aggregate_path)
    rewritten = tmp_processed / "agg_roundtrip.parquet"
    on_disk.to_parquet(rewritten, index=False)
    back = pd.read_parquet(rewritten)
    pd.testing.assert_frame_equal(on_disk, back)


# ---------------------------------------------------------------------------
# T11 — ADR-0008 pre-flight gate rejects the known-thin date before any fit
# work is attempted. Fast: never enters F1.
# ---------------------------------------------------------------------------


@_skip_no_thin
def test_t11_thin_date_rejected_by_gate(tmp_processed: Path, tmp_plots: Path) -> None:
    result = run_one_date(
        _THIN_DATE,
        overwrite=True,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    assert result.success is False
    assert result.chain_quality_rejected is True
    assert result.error is not None and result.error.startswith("thin-data")
    assert result.ssvi_params_path is None
    assert result.surface_grid_path is None
    assert result.no_arb_path is None
    assert result.trigger_2_fired is False

    per_date_dir = tmp_processed / "per_date" / _THIN_DATE.isoformat()
    # Audit trail: chain_quality.json AND result.json present; no fit artefacts.
    assert (per_date_dir / "chain_quality.json").exists()
    assert (per_date_dir / "result.json").exists()
    assert not (per_date_dir / "ssvi_params.parquet").exists()
    assert not (per_date_dir / "surface_grid.parquet").exists()
    assert not (per_date_dir / "no_arb.parquet").exists()

    payload = json.loads((per_date_dir / "chain_quality.json").read_text())
    assert payload["passes"] is False
    assert payload["n_expiries_fittable"] == 1
    assert payload["threshold"] == 5


# ---------------------------------------------------------------------------
# T12 — run_dates over [good, thin]: aggregate excludes thin, summary
# categorises it under "rejected (thin data)" distinct from F1-fit failures.
# Slow: full F1 cascade on the good date.
# ---------------------------------------------------------------------------


@pytest.mark.slow
@_skip_no_data
@_skip_no_thin
def test_t12_run_dates_with_gate_rejection(tmp_processed: Path, tmp_plots: Path) -> None:
    pipeline = run_dates(
        [_CANONICAL, _THIN_DATE],
        fail_soft=True,
        overwrite=True,
        write_aggregate=True,
        processed_dir=tmp_processed,
        plots_dir=tmp_plots,
    )
    assert len(pipeline.date_results) == 2
    by_date = {r.date: r for r in pipeline.date_results}

    good = by_date[_CANONICAL]
    assert good.success is True
    assert good.chain_quality_rejected is False

    thin = by_date[_THIN_DATE]
    assert thin.success is False
    assert thin.chain_quality_rejected is True
    assert thin.error is not None and thin.error.startswith("thin-data")
    # Distinct from F1-fit failures: an F1 failure would carry an error
    # like "ValueError: ..." or "RuntimeError: ..." from the except block.
    assert ":" not in thin.error.split("thin-data")[0]

    # Aggregate carries the good date only.
    assert pipeline.aggregate_path is not None and pipeline.aggregate_path.exists()
    agg = pd.read_parquet(pipeline.aggregate_path)
    assert (agg["date"] == pd.Timestamp(_CANONICAL).date()).all()
    assert (agg["date"] != pd.Timestamp(_THIN_DATE).date()).all()


# ---------------------------------------------------------------------------
# Auxiliary: result.json fields match the DateResult dataclass.
# ---------------------------------------------------------------------------


def _read_result_json(path: Path) -> dict[str, object]:
    return json.loads(path.read_text())


def _values_equal(values: Iterable[object], expected: object) -> bool:
    return all(v == expected for v in values)
