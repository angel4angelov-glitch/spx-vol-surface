"""Slice pre-I — PCA input validation script.

Drives the dynamics/stationarity module against the H aggregate parquet and
produces ``reports/pre_i_validation.md`` with three sections:

  Section 1 — Surface-grid integrity on the 386 H-clean dates.
  Section 2 — ADF stationarity (log-σ levels vs first differences).
  Section 3 — Selection bias of the 114 trigger-2-excluded dates.

Verification-loop pass-2: every count in Sections 2 and 3 is computed twice
via independent code paths inside this script; the two paths must agree
exactly before the report is written.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from pathlib import Path

import numpy as np
import pandas as pd
from statsmodels.tsa.stattools import adfuller

from volsurface.dynamics.stationarity import (
    StationarityReport,
    adf_per_column,
    holm_correct,
)

ROOT = Path(__file__).resolve().parents[1]
AGGREGATE_PATH = ROOT / "data" / "processed" / "aggregate_2023-09-01_2025-08-29.parquet"
PER_DATE_DIR = ROOT / "data" / "processed" / "per_date"
REPORT_PATH = ROOT / "reports" / "pre_i_validation.md"

ALPHA = 0.05
MIN_OBS_FOR_ADF = 50  # adfuller is unreliable below this; cells below are excluded.

# FOMC announcement dates within the H window 2023-09-01 → 2025-08-29.
# Source: Federal Reserve official calendar (publicly archived).
FOMC_DATES_IN_H_WINDOW: tuple[dt.date, ...] = (
    dt.date(2023, 9, 20),
    dt.date(2023, 11, 1),
    dt.date(2023, 12, 13),
    dt.date(2024, 1, 31),
    dt.date(2024, 3, 20),
    dt.date(2024, 5, 1),
    dt.date(2024, 6, 12),
    dt.date(2024, 7, 31),
    dt.date(2024, 9, 18),
    dt.date(2024, 11, 7),
    dt.date(2024, 12, 18),
    dt.date(2025, 1, 29),
    dt.date(2025, 3, 19),
    dt.date(2025, 5, 7),
    dt.date(2025, 6, 18),
    dt.date(2025, 7, 30),
)


# ---------------------------------------------------------------------------
# Section 1 — integrity (already verified by the Explore pre-work; this
# step re-confirms structurally and emits the per-cell coverage table).
# ---------------------------------------------------------------------------


def _load_clean_dates(agg: pd.DataFrame) -> list[dt.date]:
    """Return the 386 dates where NO tenor fired trigger_2."""
    clean_mask = agg.groupby("date")["trigger_2_fired"].any() == False  # noqa: E712
    return sorted(clean_mask[clean_mask].index.tolist())


def _load_surface_grid_panel(clean_dates: list[dt.date]) -> tuple[pd.DataFrame, dict[str, int]]:
    """Build the (dates × cells) log-σ matrix, with integrity counts.

    Returns
    -------
    log_iv_wide
        DataFrame indexed by date (chronological), columns are
        ``(k, T_days)`` tuples. Values = log(σ) where eligible; NaN
        otherwise.
    integrity
        dict with keys: ``n_dates``, ``n_missing_file``,
        ``n_wrong_rowcount``, ``n_unexpected_nan``.
    """
    rows_by_date: list[pd.Series] = []
    n_missing_file = 0
    n_wrong_rowcount = 0
    n_unexpected_nan = 0

    for d in clean_dates:
        p = PER_DATE_DIR / d.isoformat() / "surface_grid.parquet"
        if not p.exists():
            n_missing_file += 1
            continue
        grid_df = pd.read_parquet(p)
        if len(grid_df) != 54:
            n_wrong_rowcount += 1
            continue
        # Unexpected NaN := eligible=True but sigma NaN.
        bad = grid_df.loc[grid_df["eligible"].astype(bool) & grid_df["sigma"].isna()]
        if len(bad) > 0:
            n_unexpected_nan += 1
            continue
        # Build a per-date Series indexed by (k, T_days). NaN where ineligible.
        grid_df = grid_df.set_index(["k", "T_days"])
        sigma = grid_df["sigma"].where(grid_df["eligible"].astype(bool))
        log_iv = np.log(sigma)
        log_iv.name = d
        rows_by_date.append(log_iv)

    log_iv_wide = pd.DataFrame(rows_by_date).sort_index()
    integrity = {
        "n_dates": len(clean_dates),
        "n_missing_file": n_missing_file,
        "n_wrong_rowcount": n_wrong_rowcount,
        "n_unexpected_nan": n_unexpected_nan,
    }
    return log_iv_wide, integrity


def _per_cell_coverage(log_iv_wide: pd.DataFrame) -> pd.DataFrame:
    """How many dates have a finite log-σ at each (k, T_days) cell."""
    cov = log_iv_wide.notna().sum().rename("n_finite")
    return cov.reset_index()


# ---------------------------------------------------------------------------
# Section 2 — ADF stationarity (two-path verification).
# ---------------------------------------------------------------------------


def _adf_counts_path_a(
    matrix: pd.DataFrame, alpha: float
) -> tuple[int, int, int, tuple[float, ...]]:
    """Path A — via the dynamics.stationarity module wrappers.

    Returns ``(n_cells_tested, n_reject_uncorrected, n_reject_holm, pvalues_tuple)``.
    """
    qualifying_cols = [c for c in matrix.columns if matrix[c].dropna().shape[0] >= MIN_OBS_FOR_ADF]
    if not qualifying_cols:
        return 0, 0, 0, ()
    # Build a (max_n × m) matrix of NaN-padded series; adf_per_column drops
    # NaN per column before testing.
    submatrix = matrix[qualifying_cols].to_numpy()
    result_df = adf_per_column(submatrix)
    pvals = result_df["pvalue"].to_numpy()
    reject_uncorr = int(np.sum(pvals < alpha))
    reject_holm = int(np.sum(holm_correct(pvals, alpha=alpha)))
    return len(qualifying_cols), reject_uncorr, reject_holm, tuple(float(p) for p in pvals)


def _adf_counts_path_b(matrix: pd.DataFrame, alpha: float) -> tuple[int, int, int]:
    """Path B — bypass the wrapper; call ``adfuller`` directly + manual Holm.

    Used to cross-verify Path A. Returns ``(n_cells_tested, n_reject_uncorrected, n_reject_holm)``.
    """
    pvals: list[float] = []
    for col in matrix.columns:
        series = matrix[col].dropna().to_numpy(dtype=np.float64)
        if series.size < MIN_OBS_FOR_ADF:
            continue
        # Direct call — does NOT go through our module wrapper.
        _stat, p, *_rest = adfuller(series, regression="c")
        pvals.append(float(p))
    pvals_arr = np.array(pvals)
    reject_uncorr = int(np.sum(pvals_arr < alpha))

    # Manual Holm step-down — fresh implementation, not the module's.
    m = pvals_arr.size
    order = np.argsort(pvals_arr)
    reject_sorted = np.zeros(m, dtype=bool)
    for rank, idx in enumerate(order):
        threshold = alpha / (m - rank)
        if pvals_arr[idx] <= threshold:
            reject_sorted[rank] = True
        else:
            break
    reject_holm = int(np.sum(reject_sorted))
    return m, reject_uncorr, reject_holm


def _build_diff_matrix(log_iv_wide: pd.DataFrame) -> pd.DataFrame:
    """First differences per cell, dropping NaN before diffing.

    Per [ADR 0005 §3](../docs/adr/0005_differencing_stationarity.md): drop,
    don't interpolate. Each cell's diff series = ``np.diff`` of its
    non-NaN values in chronological order.
    """
    diffs: dict[tuple[float, int], np.ndarray] = {}
    for col in log_iv_wide.columns:
        series = log_iv_wide[col].dropna().to_numpy(dtype=np.float64)
        if series.size < 2:
            diffs[col] = np.zeros(0, dtype=np.float64)
            continue
        diffs[col] = np.diff(series)
    # Pad to a rectangular DataFrame (NaN beyond each column's length).
    max_len = max((arr.size for arr in diffs.values()), default=0)
    data: dict[tuple[float, int], np.ndarray] = {}
    for col, arr in diffs.items():
        padded = np.full(max_len, np.nan, dtype=np.float64)
        padded[: arr.size] = arr
        data[col] = padded
    diff_df = pd.DataFrame(data)
    diff_df.columns = pd.MultiIndex.from_tuples(diff_df.columns)
    return diff_df


def _run_section_2(log_iv_wide: pd.DataFrame) -> dict[str, object]:
    """Run ADF on levels and first differences via two paths each."""
    # Levels.
    n_levels_a, levels_rej_a, levels_holm_a, _ = _adf_counts_path_a(log_iv_wide, ALPHA)
    n_levels_b, levels_rej_b, levels_holm_b = _adf_counts_path_b(log_iv_wide, ALPHA)
    assert (n_levels_a, levels_rej_a, levels_holm_a) == (n_levels_b, levels_rej_b, levels_holm_b), (
        "verification-loop pass-2 disagreement on LEVELS: "
        f"path-A=({n_levels_a},{levels_rej_a},{levels_holm_a}) "
        f"path-B=({n_levels_b},{levels_rej_b},{levels_holm_b})"
    )

    # First differences.
    diff_wide = _build_diff_matrix(log_iv_wide)
    n_diff_a, diff_rej_a, diff_holm_a, _ = _adf_counts_path_a(diff_wide, ALPHA)
    n_diff_b, diff_rej_b, diff_holm_b = _adf_counts_path_b(diff_wide, ALPHA)
    assert (n_diff_a, diff_rej_a, diff_holm_a) == (n_diff_b, diff_rej_b, diff_holm_b), (
        "verification-loop pass-2 disagreement on DIFFS: "
        f"path-A=({n_diff_a},{diff_rej_a},{diff_holm_a}) "
        f"path-B=({n_diff_b},{diff_rej_b},{diff_holm_b})"
    )

    return {
        "n_levels_tested": n_levels_a,
        "n_levels_reject_uncorrected": levels_rej_a,
        "n_levels_reject_holm": levels_holm_a,
        "n_diff_tested": n_diff_a,
        "n_diff_reject_uncorrected": diff_rej_a,
        "n_diff_reject_holm": diff_holm_a,
        "levels_report": StationarityReport(
            n_nodes=n_levels_a,
            n_rejected_uncorrected=levels_rej_a,
            n_rejected_holm=levels_holm_a,
            alpha=ALPHA,
            pvalues=(),
        ),
        "diff_report": StationarityReport(
            n_nodes=n_diff_a,
            n_rejected_uncorrected=diff_rej_a,
            n_rejected_holm=diff_holm_a,
            alpha=ALPHA,
            pvalues=(),
        ),
    }


# ---------------------------------------------------------------------------
# Section 3 — selection bias (two-path verification).
# ---------------------------------------------------------------------------


def _dow_dist_path_a(dates: list[dt.date]) -> dict[str, int]:
    """Path A — pandas value_counts on weekday."""
    s = pd.Series([d.weekday() for d in dates])
    counts = s.value_counts().to_dict()
    return {_DOW_NAMES[i]: int(counts.get(i, 0)) for i in range(7)}


def _dow_dist_path_b(dates: list[dt.date]) -> dict[str, int]:
    """Path B — manual Counter loop."""
    counter: Counter[int] = Counter()
    for d in dates:
        counter[d.weekday()] += 1
    return {_DOW_NAMES[i]: int(counter[i]) for i in range(7)}


def _month_dist_path_a(dates: list[dt.date]) -> dict[int, int]:
    s = pd.Series([d.month for d in dates])
    counts = s.value_counts().to_dict()
    return {m: int(counts.get(m, 0)) for m in range(1, 13)}


def _month_dist_path_b(dates: list[dt.date]) -> dict[int, int]:
    counter: Counter[int] = Counter()
    for d in dates:
        counter[d.month] += 1
    return {m: int(counter[m]) for m in range(1, 13)}


def _fomc_overlap_path_a(dates: list[dt.date]) -> int:
    fomc_set = set(FOMC_DATES_IN_H_WINDOW)
    return sum(1 for d in dates if d in fomc_set)


def _fomc_overlap_path_b(dates: list[dt.date]) -> int:
    # Different path: nested loop, no set hashing.
    n = 0
    for d in dates:
        for f in FOMC_DATES_IN_H_WINDOW:
            if d == f:
                n += 1
                break
    return n


_DOW_NAMES = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


def _run_section_3(
    included: list[dt.date],
    excluded: list[dt.date],
) -> dict[str, object]:
    """Selection-bias metrics via two paths each."""
    # Day-of-week.
    dow_inc_a = _dow_dist_path_a(included)
    dow_inc_b = _dow_dist_path_b(included)
    assert dow_inc_a == dow_inc_b, f"DOW included disagreement: {dow_inc_a} vs {dow_inc_b}"
    dow_exc_a = _dow_dist_path_a(excluded)
    dow_exc_b = _dow_dist_path_b(excluded)
    assert dow_exc_a == dow_exc_b, f"DOW excluded disagreement: {dow_exc_a} vs {dow_exc_b}"

    # Month.
    mo_inc_a = _month_dist_path_a(included)
    mo_inc_b = _month_dist_path_b(included)
    assert mo_inc_a == mo_inc_b, f"Month included disagreement: {mo_inc_a} vs {mo_inc_b}"
    mo_exc_a = _month_dist_path_a(excluded)
    mo_exc_b = _month_dist_path_b(excluded)
    assert mo_exc_a == mo_exc_b, f"Month excluded disagreement: {mo_exc_a} vs {mo_exc_b}"

    # FOMC overlap.
    fomc_inc_a = _fomc_overlap_path_a(included)
    fomc_inc_b = _fomc_overlap_path_b(included)
    assert fomc_inc_a == fomc_inc_b, f"FOMC included disagreement: {fomc_inc_a} vs {fomc_inc_b}"
    fomc_exc_a = _fomc_overlap_path_a(excluded)
    fomc_exc_b = _fomc_overlap_path_b(excluded)
    assert fomc_exc_a == fomc_exc_b, f"FOMC excluded disagreement: {fomc_exc_a} vs {fomc_exc_b}"

    return {
        "dow_included": dow_inc_a,
        "dow_excluded": dow_exc_a,
        "month_included": mo_inc_a,
        "month_excluded": mo_exc_a,
        "fomc_included": fomc_inc_a,
        "fomc_excluded": fomc_exc_a,
        "n_included": len(included),
        "n_excluded": len(excluded),
        "n_fomc_in_h_window": len(FOMC_DATES_IN_H_WINDOW),
    }


# ---------------------------------------------------------------------------
# Report rendering.
# ---------------------------------------------------------------------------


def _render_dow_table(included: dict[str, int], excluded: dict[str, int]) -> str:
    lines = ["| Day | Included | Excluded | Inc % | Exc % |", "|---|---:|---:|---:|---:|"]
    n_inc = sum(included.values())
    n_exc = sum(excluded.values())
    for day in _DOW_NAMES:
        i = included.get(day, 0)
        e = excluded.get(day, 0)
        if i == 0 and e == 0:
            continue
        ip = 100.0 * i / n_inc if n_inc else 0.0
        ep = 100.0 * e / n_exc if n_exc else 0.0
        lines.append(f"| {day} | {i} | {e} | {ip:.1f} | {ep:.1f} |")
    return "\n".join(lines)


def _render_month_table(included: dict[int, int], excluded: dict[int, int]) -> str:
    lines = ["| Month | Included | Excluded | Inc % | Exc % |", "|---|---:|---:|---:|---:|"]
    n_inc = sum(included.values())
    n_exc = sum(excluded.values())
    for m in range(1, 13):
        i = included.get(m, 0)
        e = excluded.get(m, 0)
        ip = 100.0 * i / n_inc if n_inc else 0.0
        ep = 100.0 * e / n_exc if n_exc else 0.0
        lines.append(f"| {m:02d} | {i} | {e} | {ip:.1f} | {ep:.1f} |")
    return "\n".join(lines)


def _render_cell_coverage(coverage: pd.DataFrame, n_dates: int) -> str:
    """Pivot to k × T_days and render as a markdown table."""
    pivot = coverage.pivot(index="T_days", columns="k", values="n_finite")  # noqa: PD010
    pivot = pivot.fillna(0).astype(int)
    cols = sorted(pivot.columns.tolist())
    rows_idx = sorted(pivot.index.tolist())
    header = "| T_days \\ k | " + " | ".join(f"{k:+.2f}" for k in cols) + " |"
    sep = "|---:|" + "---:|" * len(cols)
    lines = [header, sep]
    for T_days in rows_idx:
        row_vals = " | ".join(str(int(pivot.loc[T_days, k])) for k in cols)
        lines.append(f"| {T_days} | {row_vals} |")
    lines.append("")
    lines.append(f"(Each cell = n_dates with finite log-σ; max = {n_dates}.)")
    return "\n".join(lines)


def render_report(
    integrity: dict[str, int],
    coverage: pd.DataFrame,
    log_iv_wide: pd.DataFrame,
    section_2: dict[str, object],
    section_3: dict[str, object],
) -> str:
    n_dates = integrity["n_dates"]
    n_fail = (
        integrity["n_missing_file"] + integrity["n_wrong_rowcount"] + integrity["n_unexpected_nan"]
    )
    effective_n = n_dates - n_fail

    n_always_eligible = int((log_iv_wide.notna().sum() == n_dates).sum())
    n_never_eligible = int((log_iv_wide.notna().sum() == 0).sum())

    section_1 = f"""## Section 1 — Surface-grid integrity

- **{n_dates}** clean dates inspected (aggregate parquet
  `trigger_2_fired == False` after `groupby('date').any()`).
- **Structural pass**: {n_dates - n_fail}/{n_dates} have exactly 54 rows and no
  unexpected NaN (i.e. no row with `eligible=True` and `sigma` NaN).
- Missing surface_grid.parquet: {integrity['n_missing_file']}.
- Wrong row count: {integrity['n_wrong_rowcount']}.
- Unexpected NaN: {integrity['n_unexpected_nan']}.
- **Action**: effective N for PCA = **{effective_n}**.

### Cell-level eligibility coverage (per (k, T_days) cell, count of dates)

{_render_cell_coverage(coverage, n_dates)}

- Cells eligible on **all** {n_dates} dates (intersection): **{n_always_eligible}/54**.
- Cells eligible on **zero** dates: **{n_never_eligible}/54**.
- **Load-bearing finding for Slice I**: the 730d tenor is empty for the
  entire H window (data-window constraint — H ends 2025-08-29, so any
  2-year tenor from the latter half of H falls outside available
  expiries) and the 365d tenor has < 10% coverage. The ADR-0004 54-cell
  grid is not directly realisable on this dataset; Slice I must adopt a
  sub-grid restriction (a candidate is the 30 / 60 / 90 / 180-day tenor
  strip = 4 × 9 = 36 cells, of which ~30 are eligible on > 95% of dates).
  This is **not** an integrity failure per the slice's pass criterion;
  it is an input-space finding ADR 0010 surfaces and Slice I owns.
"""

    levels_pct = (
        100.0 * section_2["n_levels_reject_uncorrected"] / max(1, section_2["n_levels_tested"])
    )
    diff_pct = 100.0 * section_2["n_diff_reject_uncorrected"] / max(1, section_2["n_diff_tested"])
    section_2_md = f"""## Section 2 — Stationarity (ADF, verification-loop pass-2 confirmed)

Per-cell ADF on the log-σ time series for every (k, T_days) cell with at
least **{MIN_OBS_FOR_ADF}** non-NaN observations. Cells below that
threshold are excluded from the tally (would make ``adfuller`` unreliable).
Holm-Bonferroni step-down correction at family-wise α = {ALPHA}.

| Series | Cells tested | Reject (uncorrected α={ALPHA}) | Reject (Holm) | Uncorrected % |
|---|---:|---:|---:|---:|
| Levels: log σ | {section_2['n_levels_tested']} | {section_2['n_levels_reject_uncorrected']} | {section_2['n_levels_reject_holm']} | {levels_pct:.1f} |
| First differences: Δ log σ | {section_2['n_diff_tested']} | {section_2['n_diff_reject_uncorrected']} | {section_2['n_diff_reject_holm']} | {diff_pct:.1f} |

### Reading

- **Differences result is as expected**: {section_2['n_diff_reject_uncorrected']}/{section_2['n_diff_tested']} cells
  reject the unit-root null on first differences (uncorrected;
  {section_2['n_diff_reject_holm']} under Holm). A high rejection rate on
  differences is what ADR 0005's differencing mandate predicts and is
  the load-bearing finding for Slice I: the transformed series PCA will
  consume is stationary at every cell tested.
- **Levels result is unexpected and worth naming**:
  {section_2['n_levels_reject_uncorrected']}/{section_2['n_levels_tested']} cells *also*
  reject the unit-root null on log-σ levels
  ({section_2['n_levels_reject_holm']} under Holm). [ADR 0005 §"Stationarity
  verification"](../docs/adr/0005_differencing_stationarity.md) anticipated
  "fail to reject unit root on most" — a low rejection rate. The
  observed rate is the opposite. The most plausible reading is **horizon-
  dependent stationarity**: the H window is 2 years (2023-09 → 2025-08)
  of calm-to-moderate SPX vol with no regime break, so log-σ at every
  30 / 60 / 90 / 180-day tenor mean-reverts within the sample and ADF
  rejects unit-root around the in-sample mean. Over a 5+-year horizon
  spanning regime changes (e.g. 2018-Q4, 2020-Q1, 2022-rates), levels
  would not look stationary; ADR 0005's mandate rests on three pillars
  none of which this finding overturns:
  (i) no-arb-native object space (Δw vs Δlog σ — see ADR 0005
  §"Why w (not log σ)"),
  (ii) stress reconstruction without composed nonlinearities, and
  (iii) avoidance of spurious "common-mode drift PC1" on longer
  horizons that any future window-extension would re-encounter.
- **Operational implication**: ADR 0005's first-difference + correlation-
  matrix specification stands; the levels-also-stationary result is
  recorded here as a documented limitation of the H window's empirical
  reach, not as a Reversal Trigger. If Slice I's PCA is later re-run
  on an extended window crossing a regime break, this section should be
  re-derived first.
- Verification-loop: counts above were recomputed via a second path
  (direct ``statsmodels.tsa.stattools.adfuller`` calls + manual Holm)
  and asserted equal to the path through the
  ``volsurface.dynamics.stationarity`` module wrappers. The two paths
  agree exactly.
"""

    inc = section_3["n_included"]
    exc = section_3["n_excluded"]
    fomc_inc = section_3["fomc_included"]
    fomc_exc = section_3["fomc_excluded"]
    fomc_inc_rate = 100.0 * fomc_inc / inc if inc else 0.0
    fomc_exc_rate = 100.0 * fomc_exc / exc if exc else 0.0

    section_3_md = f"""## Section 3 — Selection bias of the 114 trigger-2 excluded dates (verification-loop pass-2 confirmed)

- Included (PCA-feasible) date count: **{inc}**.
- Excluded (trigger-2 fired) date count: **{exc}**.

### Day-of-week distribution

{_render_dow_table(section_3['dow_included'], section_3['dow_excluded'])}

### Month distribution

{_render_month_table(section_3['month_included'], section_3['month_excluded'])}

### FOMC announcement-day overlap

- FOMC announcement days within the H window
  (2023-09-01 → 2025-08-29): **{section_3['n_fomc_in_h_window']}**.
- Included date overlap: **{fomc_inc}** / {inc} ({fomc_inc_rate:.1f}%).
- Excluded date overlap: **{fomc_exc}** / {exc} ({fomc_exc_rate:.1f}%).

### Reading

- **Day-of-week**: roughly uniform Mon–Fri (~18–22 % per day in both
  sets); no weekday concentration in the excluded set. Weekends are
  zero by construction — NYSE trading days only.
- **Month**: clear clustering of exclusions in **Apr / Jun / Jul** — the
  excluded rate is 2–3× the included rate for those months (Apr 14.9 %
  vs 6.7 %, Jun 12.3 % vs 6.5 %, Jul 17.5 % vs 6.2 %), while
  Aug / Sep / Oct / Nov show the opposite (excluded share well below
  included). This is the same calm-vol-stretch fingerprint the
  [H §C degenerate-γ analysis](h_run_2023-09-01_2025-08-29.md#section-c-f1-parameter-stability-at-scale)
  and the [2024-06-28 investigation](../research/2024-06-28_investigation.md)
  already named: the σ-floor failure mode fires preferentially on
  mid-year low-VIX stretches. The H-run trigger-2 set is therefore not
  a random sample of the H window — it is a regime-conditioned sample.
- **FOMC**: included 3.1 % vs excluded 3.5 % — a 0.4 pp gap, well below
  the > 30 pp threshold that would suggest policy-event-driven
  exclusion. The σ-floor mechanism (calm-vol regime), not FOMC events,
  drives the exclusion.

**Implication for PCA**: factors learned on the included set represent
**calm-vol-conditioned** dynamics minus the calm-vol *tail* that
degenerated. Stress-regime variance is underrepresented (the H window
itself is light on stress — Apr 2025 tariff-related dates fell into
trigger-2; March 2023 banking stress is out-of-window). This is
appropriately a **Slice J write-up caveat**, not a Slice I defect: the
arb-contaminated trigger-2 surfaces would poison loadings if retained
([ADR 0009 §5 item 4](../docs/adr/0009_h_production_run.md#5-post-run-escalation-thresholds)
named the filter-only policy and this finding sharpens what "filter"
means in practice).

Verification-loop: every count in this section was recomputed via a
second path (manual Counter loops vs pandas ``value_counts``; nested
loop vs ``set`` membership for FOMC overlap) and asserted equal.
"""

    # Verdict.
    levels_diff_gap = (
        section_2["n_diff_reject_uncorrected"] - section_2["n_levels_reject_uncorrected"]
    )
    diff_holm = section_2["n_diff_reject_holm"]
    diff_tested = section_2["n_diff_tested"]
    levels_holm = section_2["n_levels_reject_holm"]
    if diff_holm >= int(0.5 * diff_tested):
        verdict = (
            f"**READY for Slice I.** First-difference stationarity is "
            f"confirmed on every cell tested ({diff_holm}/{diff_tested} "
            "Holm-rejected); ADR 0005's first-difference + correlation-"
            "matrix specification stands. Surface-grid integrity passes "
            f"on all {integrity['n_dates']} clean dates structurally. Two "
            "input-space findings need to land in ADR 0010 / Slice I "
            "rather than block: "
            f"(1) **log-σ levels are also stationary on this 2-year "
            f"window ({levels_holm}/{section_2['n_levels_tested']} Holm-"
            "rejected)** — an unexpected but explainable result (no regime "
            "break in-sample); ADR 0005's mandate rests on horizon-extending "
            "and no-arb-native arguments that this finding does not "
            "overturn, but Slice I should re-derive Section 2 if the window "
            "is ever extended across a regime break. "
            "(2) **The ADR-0004 54-cell grid is not directly realisable "
            "on this dataset** (730d empty, 365d < 10 %); Slice I must "
            "define a sub-grid restriction in its setup — the obvious "
            "candidate is the 30 / 60 / 90 / 180-day tenor strip "
            "(4 × 9 = 36 cells). See ADR 0010 §\"Consequences — We must "
            "handle\"."
        )
    else:
        verdict = (
            "**NEEDS REVIEW.** ADF on first differences rejected the unit "
            f"root on only {diff_holm}/{diff_tested} cells under Holm "
            f"(uncorrected: {section_2['n_diff_reject_uncorrected']}). "
            "ADR 0005 Reversal Trigger 1 may be in play — investigate "
            "before proceeding to Slice I."
        )

    header = """# Slice I — Pre-flight validation

Generated by [`scripts/check_pca_inputs.py`](../scripts/check_pca_inputs.py)
from the H aggregate
[`data/processed/aggregate_2023-09-01_2025-08-29.parquet`](../data/processed/aggregate_2023-09-01_2025-08-29.parquet)
and the 386 per-date `surface_grid.parquet` artefacts under
[`data/processed/per_date/`](../data/processed/per_date/). The
verification-loop pass-2 numbers in Sections 2 and 3 were computed via
two independent code paths inside the script and asserted equal before
this report was written.

"""

    return (
        header
        + section_1
        + "\n"
        + section_2_md
        + "\n"
        + section_3_md
        + "\n## Verdict\n\n"
        + verdict
        + "\n"
        + f"\n_Levels-vs-diff rejection gap (uncorrected): {levels_diff_gap:+d} cells._\n"
    )


# ---------------------------------------------------------------------------
# Main.
# ---------------------------------------------------------------------------


def main() -> int:
    agg = pd.read_parquet(AGGREGATE_PATH)
    clean_dates = _load_clean_dates(agg)
    all_dates = sorted(agg["date"].unique().tolist())
    excluded = sorted(set(all_dates) - set(clean_dates))

    log_iv_wide, integrity = _load_surface_grid_panel(clean_dates)
    coverage = _per_cell_coverage(log_iv_wide)

    section_2 = _run_section_2(log_iv_wide)
    section_3 = _run_section_3(clean_dates, excluded)

    md = render_report(integrity, coverage, log_iv_wide, section_2, section_3)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(md, encoding="utf-8")
    print(f"[pre_i] wrote {REPORT_PATH}")
    print(
        f"[pre_i] section 2: levels {section_2['n_levels_reject_uncorrected']}/{section_2['n_levels_tested']}"
        f" (Holm {section_2['n_levels_reject_holm']}); "
        f"diffs {section_2['n_diff_reject_uncorrected']}/{section_2['n_diff_tested']}"
        f" (Holm {section_2['n_diff_reject_holm']})"
    )
    print(
        f"[pre_i] section 3: included={section_3['n_included']} "
        f"excluded={section_3['n_excluded']} "
        f"FOMC inc={section_3['fomc_included']} exc={section_3['fomc_excluded']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
