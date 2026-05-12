"""Pre-flight chain-quality gate for the multi-date pipeline (ADR 0008).

Slice G's 2026-05-08 run on
[data/raw/spx_chain_2026-05-08.parquet](../../../data/raw/spx_chain_2026-05-08.parquet)
exposed a thin-data SSVI degeneracy: only one expiry survived Slice C's
parity regression, the SSVI calibrator still converged, but the
θ-term-structure collapsed to a constant across the entire ADR-0004
grid and Theorem 4.2 (ii)'s sufficient bound was violated
(``θ·φ²·(1+|ρ|) = 7.49 > 4.0``). The data-driven Durrleman g(k) sweep
returned ``min g > 0`` so Reversal Trigger 2 did **not** fire, yet the
surface is meaningless. This module observes the chain *before* any fit
is attempted and rejects dates with fewer than ``MIN_FITTED_MATURITIES``
fittable expiries.

A "fittable" expiry is one that (a) survives Slice C's parity regression
in [forward_discount.extract_forward_discount](forward_discount.py) and
(b) carries ``≥ _N_STRIKES_MIN`` strikes after the ADR-0006 spread /
intrinsic / dead-quote filter (the same filter
[svi_day.fit_day_with_quotes](../fit/svi_day.py) gates on). The count
is intentionally an *upper bound* on what the SSVI calibrator will
ultimately see — the gate's purpose is to catch structural data
thinness, not to predict per-slice fit convergence.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Final

import pandas as pd

from volsurface.fit.svi_raw import _adr0006_filter
from volsurface.preprocess.forward_discount import extract_forward_discount

# ---------------------------------------------------------------------------
# Constants.
# ---------------------------------------------------------------------------

# Five fittable maturities: covers SSVI's three globals (ρ, η, γ) plus
# per-tenor θ headroom with one extra for θ-term-structure interpolation
# across the ADR-0004 grid's six nodes (30, 60, 90, 180, 365, 730d).
# Three or four risks the 2026-05-08 failure mode where θ collapses to a
# constant across tenors. ADR 0008 documents the rationale and reversal
# triggers.
MIN_FITTED_MATURITIES: Final[int] = 5

# Minimum surviving-strike count per expiry. Mirrors svi_day's
# ``n_strikes_min`` default (the downstream fit gate that the
# orchestrator's ``fit_day_with_quotes`` call uses).
_N_STRIKES_MIN: Final[int] = 20

# Tenor band — must mirror svi_day's defaults so the gate count tracks
# what the downstream pipeline actually accepts.
_T_MIN_YEARS: Final[float] = 7.0 / 365.0
_T_MAX_YEARS: Final[float] = 2.5

_DAYS_PER_YEAR: Final[float] = 365.0


# ---------------------------------------------------------------------------
# Result dataclass.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ChainQualityResult:
    """Outcome of a pre-flight chain-quality assessment.

    ``threshold`` is captured on the instance so historical audit records
    survive future changes to ``MIN_FITTED_MATURITIES`` without silently
    rewriting the meaning of past pass/fail decisions.
    """

    date: date
    n_expiries_raw: int
    n_expiries_fittable: int
    threshold: int
    passes: bool
    reason: str | None


# ---------------------------------------------------------------------------
# Public API.
# ---------------------------------------------------------------------------


def assess_chain_quality(
    chain_df: pd.DataFrame,
    *,
    threshold: int = MIN_FITTED_MATURITIES,
) -> ChainQualityResult:
    """Count fittable expiries and report pass / fail against ``threshold``.

    Pure function, no I/O. Eligibility logic mirrors the downstream
    pipeline exactly:

      1. Parity-regression survival via
         ``extract_forward_discount`` (Slice C, ADR 0002).
      2. Per-expiry strike count ``≥ _N_STRIKES_MIN`` after the
         ADR-0006 filter (the gate ``svi_day`` uses).

    The BS inversion step that the orchestrator's chain-IV builder
    performs is *not* replicated here: ``_adr0006_filter`` is itself
    IV-free, and inversion drops only a handful of pathological quotes
    on real chains — its effect on the slice-eligibility count is at
    most one or two strikes per expiry, well below the
    ``_N_STRIKES_MIN`` margin on healthy dates. This keeps the gate
    cheap (no per-quote BS root-find) without weakening the pre-flight
    rejection on genuinely thin dates.
    """
    quote_date = _extract_quote_date(chain_df)
    n_raw = int(chain_df["expiration"].nunique())

    forwards = extract_forward_discount(chain_df)
    if forwards.empty:
        return _build_result(quote_date, n_raw, 0, threshold)

    eligible_groups = _eligible_quote_groups(chain_df, forwards, quote_date)
    n_fittable = sum(
        1 for group in eligible_groups if len(_adr0006_filter(group)) >= _N_STRIKES_MIN
    )
    return _build_result(quote_date, n_raw, n_fittable, threshold)


# ---------------------------------------------------------------------------
# Internal helpers.
# ---------------------------------------------------------------------------


def _extract_quote_date(chain_df: pd.DataFrame) -> date:
    if "quote_date" not in chain_df.columns or len(chain_df) == 0:
        raise ValueError("chain_df must carry a non-empty 'quote_date' column")
    return pd.Timestamp(chain_df["quote_date"].iloc[0]).date()


def _eligible_quote_groups(
    chain_df: pd.DataFrame,
    forwards: pd.DataFrame,
    quote_date: date,
) -> list[pd.DataFrame]:
    """Return per-expiry groups after the parity + sane + OTM + T-band filters.

    Each group carries the columns ``_adr0006_filter`` needs: bid, ask,
    mid, strike, option_type, forward, volume, open_interest.
    """
    fd = forwards[["expiration", "F", "D"]].rename(columns={"F": "forward", "D": "discount"})
    merged = chain_df.merge(fd, on="expiration", how="inner")

    sane = (
        (merged["bid"] > 0)
        & (merged["ask"] > 0)
        & (merged["ask"] >= merged["bid"])
        & (merged["strike"] > 0)
    )
    otm_call = (merged["option_type"] == "C") & (merged["strike"] > merged["forward"])
    otm_put = (merged["option_type"] == "P") & (merged["strike"] < merged["forward"])
    kept = merged.loc[sane & (otm_call | otm_put)].copy()
    if kept.empty:
        return []

    kept["mid"] = 0.5 * (kept["bid"] + kept["ask"])
    quote_ts = pd.Timestamp(quote_date)
    kept["T"] = (kept["expiration"] - quote_ts).dt.days.astype("float64") / _DAYS_PER_YEAR
    kept = kept.loc[(kept["T"] >= _T_MIN_YEARS) & (kept["T"] <= _T_MAX_YEARS)]
    if kept.empty:
        return []

    return [group for _expiry, group in kept.groupby("expiration", sort=False)]


def _build_result(
    quote_date: date,
    n_raw: int,
    n_fittable: int,
    threshold: int,
) -> ChainQualityResult:
    passes = n_fittable >= threshold
    reason = (
        None if passes else f"thin-data: {n_fittable} fittable maturities (threshold {threshold})"
    )
    return ChainQualityResult(
        date=quote_date,
        n_expiries_raw=int(n_raw),
        n_expiries_fittable=int(n_fittable),
        threshold=int(threshold),
        passes=bool(passes),
        reason=reason,
    )
