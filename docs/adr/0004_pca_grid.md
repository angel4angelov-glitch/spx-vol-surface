# ADR 0004 — PCA Evaluation Grid

## Status
Accepted on 2026-05-11.

**Amended 2026-05-16** after [Slice I](../../PROJECT.md) computed the per-cell coverage of the
ADR-0004 54-cell grid against the 386 H-clean surfaces ([commit `a48b073`](../../reports/pre_i_validation.md#section-1--surface-grid-integrity)):
the 730d tenor is empty on every clean date (data-window constraint — H ends
2025-08-29 from a 2023-09-01 start, so every 2-year tenor in the latter half of
H falls outside available IvyDB expiries), the 365d tenor is sparse (max 35/386
≈ 9 %), and at every other tenor the wide-wing strikes (`k = ±0.30` / `±0.40`
on the 30d/60d rows; `k = +0.15` / `+0.20` on most rows) thin out below the
95 %-coverage threshold the slice adopted. **Effective Slice-I PCA sub-grid: 18
cells** — listed below — yielding a 354-date balanced panel after dropping the
32 dates where any of those 18 cells lacks a finite log-σ. The original 54-cell
specification is retained as the target for longer-window re-runs (see "Reversal
trigger 5" added below).

Restricted cell set (`(k, T_days)`, in canonical k-then-T order):

| Strike `k` \\ Tenor `T_days` | 30 | 60 | 90 | 180 |
|---:|:-:|:-:|:-:|:-:|
| −0.30 |   |   | ✓ |   |
| −0.20 |   | ✓ | ✓ | ✓ |
| −0.10 | ✓ | ✓ | ✓ | ✓ |
|  0.00 | ✓ | ✓ | ✓ | ✓ |
| +0.05 | ✓ | ✓ | ✓ | ✓ |
| +0.10 |   |   | ✓ |   |
| +0.15 |   |   | ✓ |   |

This is **not** an ADR-0004 reversal — the grid *coordinates* are unchanged.
It is a per-dataset realisability constraint Slice I documents in its setup
([`reports/pca_results.md` §A](../../reports/pca_results.md)) and ADR 0010
already acknowledged in
[§"We must handle"](0010_pca_inputs.md#we-must-handle). The area-weight
convention from the original Decision (k-axis half-step) is applied to the
**sorted unique k values present in the retained set**, not to the full
9-strike axis: each retained cell's weight is the half-step against its
in-set k-neighbours, T-axis unweighted. Dropped k's donate their moneyness
coverage to their nearest retained neighbours, and the sub-grid weights sum
to `k_max_retained − k_min_retained` (a clean Riemann partition of the
*retained* moneyness interval). PCA loadings are invariant to a uniform
rescaling of the covariance, so the dimensional offset from
`K_GRID[-1] − K_GRID[0]` is immaterial; the local relative weighting between
cells is what governs loading shape, and that is set by the actual k-spacing
the slice operates on. The original full-axis half-step convention codified
in [`src/volsurface/fit/surface_grid.py:_area_weights`](../../src/volsurface/fit/surface_grid.py)
remains the right choice for the surface-grid artefact (which is a frozen
per-date emit on the full grid) and is unchanged by this amendment.

## Context

PCA on the surface dynamics ([PROJECT.md §5 week 9](../../PROJECT.md)) requires the surface evaluated on a **fixed** grid every day, so that across days each grid point measures the same risk-content option. The grid choice is **not** invariant: PCA loadings, variance shares, and even the canonical "level / skew / curvature" interpretation depend on the coordinate system ([research/dynamics_notes.md §5](../../research/dynamics_notes.md), [PROJECT.md §6 anti-pattern #7](../../PROJECT.md)).

## Options Considered

| Grid | Stationary in spot? | Stationary in vol regime? | Self-referential? | Literature default? |
|---|---|---|---|---|
| (a) absolute strike × T | **No** — `K = 4000` was deep-ITM in 2020, ATM in 2024; spot drift swamps surface dynamics | n/a | No | Never |
| (b) log-moneyness × T | **Yes** — `k = 0` is always ATMF | Partial — smile *width* in `k`-space breathes with `σ√T` | No | Yes — Cont & da Fonseca (2002), and every follow-up |
| (c) delta × T | Yes | **Yes** — delta naturally tracks smile width | **Yes** — `Δ` depends on `σ`, so the grid co-moves with the surface | Sometimes (practitioner-side) |

## Decision

**Primary: log-moneyness × time-to-expiry.** Secondary (robustness cross-check only): delta × T.

### Primary grid

- **Log-moneyness axis**: 9 points, asymmetric to match SPX put-side skew dominance:
  ```
  k ∈ { −0.40, −0.30, −0.20, −0.10, 0.00, +0.05, +0.10, +0.15, +0.20 }
  ```
  Range chosen because SPX skew is meaningfully captured down to `k = −0.40` (≈ 10Δ-put at 1y, ≈ 25Δ-put at 1m); the right wing closes at `k = +0.20` because SPX OTM-call quotes thin out faster and the asymmetry doesn't reverse. Spacing is non-uniform — 0.10 on the put side, 0.05 near ATM. **Area-weighting in the covariance.** Because dense regions otherwise dominate PC1 variance share, each grid point's contribution to the sample covariance is weighted by its `k`-axis step width: `(k_{i+1} − k_{i−1})/2`. The two PCAs (area-weighted primary, unweighted comparator) are reported alongside in [PROJECT.md §5 week 9](../../PROJECT.md); divergence > 45° on PC1 loadings is a reversal trigger.
- **Maturity axis**: 6 fixed tenors in years:
  ```
  T ∈ { 30/365, 60/365, 90/365, 180/365, 365/365, 730/365 }
  ```
  Anchored on the calendar tenors that dominate SPX listed expiries (front month, quarterlies, LEAPS). Log-spacing on the long end, dense-spacing on the short end.
- **Total grid size**: `N = 9 × 6 = 54`. Matches [research/dynamics_notes.md §10 q#2](../../research/dynamics_notes.md). Small enough that `np.linalg.eigh` on the 54×54 covariance is instant; large enough to resolve smile shape. Every rolling-window stability test ([research/dynamics_notes.md §6.1](../../research/dynamics_notes.md), `W = 504` days, `S = 21` days) runs in a single notebook cell.
- **PCA eligibility gate.** A date is eligible only if every grid point is **interpolable** from that date's fitted SSVI surface ([ADR 0003](0003_fitting_strategy.md)) — i.e., the grid maturity lies within the calibrated maturity range, and at every requested maturity at least 6 fit-input strikes bracketed the requested `k`. Ineligible dates are recorded with `pca_eligibility = False` and excluded from PCA but retained for slice diagnostics. (Typical cause: holiday-shortened week with thin long-dated coverage in 2013–2015.)

### Why log-moneyness primary, not delta

1. **Literature dominance.** [Cont & da Fonseca (2002)](../../research/dynamics_notes.md), [Skiadopoulos–Hodges–Clewlow (1999)](../../research/dynamics_notes.md), every published PCA-on-SPX-surface paper since uses log-moneyness or a fixed-`K` equivalent. The replication ambition ([PROJECT.md §0](../../PROJECT.md)) is to land in that conversation, not to start a new one.
2. **Self-reference cost of delta-space.** `Δ = N(d_1)` requires `σ`, so a fixed-`Δ` grid evaluation against the surface needs a sub-iteration (or the surface's own ATM-σ as pivot). The differencing step `Δ_t X = X_t − X_{t−1}` then becomes two interpolations on two different surfaces — fit noise amplifies into the PCA innovation series ([research/dynamics_notes.md §5 "Cost of delta-space"](../../research/dynamics_notes.md)).
3. **Traceability.** Any anomaly in PC1 under log-moneyness unwinds directly into "the surface moved here at this `k`". Anomalies in delta-space mix surface moves with delta-iteration jitter.

### Why log-moneyness, not absolute strike

[Cont & da Fonseca (2002)](../../research/dynamics_notes.md) §2 and [PROJECT.md §6 anti-pattern #7](../../PROJECT.md) jointly settle this: with absolute strike, the underlying drifts up by ~50% over a 5-year sample and the option at fixed `K` migrates from ATM to deep-ITM. PC1 then captures spot drift, not surface dynamics. Rejected outright.

### Delta × T as cross-check
Identical procedure, separate output. Reported alongside log-moneyness PCA in [PROJECT.md §5 week 9](../../PROJECT.md). Acceptance threshold: median pairwise cosine of top-3 loadings between the two grids ≥ 0.85 (PC1), ≥ 0.75 (PC2/3) across non-crisis windows. **These thresholds are deliberately looser than R03's rolling-window stability thresholds** (0.95 / 0.90 — [research/dynamics_notes.md §6.1](../../research/dynamics_notes.md)) because the cross-grid comparison is across *coordinate systems* (different stationarity properties, different effective resolution), whereas the rolling-window stability is across *time windows on the same grid* — same coordinate system, so the only legitimate driver of disagreement is genuine non-stationarity. A bigger cross-grid gap is a finding, not a failure; the write-up must flag it.

## Consequences

### We get
- A fixed 54-point grid that survives spot drift and resolves SPX smile shape adequately for top-3 PC interpretation.
- A pre-agreed cross-check (delta × T) that catches the most plausible specification error (vol-regime non-stationarity in `k`-space) before it makes the write-up.
- A deliberately small grid: 54 grid points × ~1,260 trading days = ~68k surface evaluations total — fits in memory, computes in seconds.

### We forgo
- The most-stationary grid (delta × T). If the cross-check fails we re-open this ADR.
- Resolution past 9 moneyness points. Cont–da Fonseca used ~12 × 6; we are slightly coarser. Trade-off: small grids give cleaner loading plots; more grid points resolve finer factor shape.
- Coverage of `|k| > 0.4` (e.g. `k = −0.6` deep-deep OTM puts). These quotes exist for SPX but are illiquid; including them would force SSVI to extrapolate aggressively in regions the data doesn't constrain.

### We must handle
- **New listed expirations** every monthly and weekly cycle. The PCA grid is in fixed *tenor*, not fixed listed-expiry, so churn is absorbed by the SSVI fit, never by the grid. (Cf. [ADR 0005](0005_differencing_stationarity.md) for the parallel statement on the time axis.)
- **Long-dated coverage thinning** (2013–2015, holiday weeks): some grid points become SSVI extrapolations. The `pca_eligibility` gate is the protection.
- **Sign and rank ambiguity of PCs across rolling windows** ([research/dynamics_notes.md §3 traps, §6.1 step 6](../../research/dynamics_notes.md)). Resolved by cosine-matching to a reference window — independent of the grid choice, noted here so the next reader doesn't conflate the two.

## Reversal triggers

1. **Delta-space cross-check loadings diverge materially** (median cosine < 0.75 for PC1) across the 2020 and 2022 windows when the log-moneyness PCA shows the canonical level/skew/curvature pattern. Strong signal that log-moneyness mixes regimes. Promote delta × T to primary.
2. **PC1 variance share > 90% on the correlation-matrix PCA** ([ADR 0005](0005_differencing_stationarity.md) primary) across most windows. ([research/dynamics_notes.md §4 reports 75–90% on `Δ log σ`](../../research/dynamics_notes.md); the correlation-matrix on `Δw` should land in a similar range — see [ADR 0005 §8 audit](0005_differencing_stationarity.md).) Above 90% suggests grid is too coarse OR insufficient differencing (residual unit root — see [ADR 0005 Reversal Trigger 1](0005_differencing_stationarity.md)); diagnose the latter first before re-parameterising the grid.
3. **A grid point falls outside the SSVI calibration range on > 10% of dates** at any maturity. Either narrow the moneyness range (drop the failing extremes) or relax the eligibility gate explicitly — do not silently extrapolate.
4. **Scope expands to single-name options** ([PROJECT.md §3.1](../../PROJECT.md) stretch). Single-name smiles are wider, shifted, and event-driven; the SPX-calibrated `k`-range is unlikely to be the right grid. Re-derive per-underlying.
5. **Sub-grid restriction extended to drop ≥ 50 % of the original 54-cell specification.** Slice I already restricts to 18 cells on the H window — a 67 % drop driven by the 730d-empty / 365d-sparse data-window constraint. If a follow-up slice runs PCA on a longer window where the same restriction logic still drops below 27 cells, the grid is too aggressive *for the data this project ships against*. Either narrow the specification (drop the long-end tenors from the canonical grid) or re-source data with longer history. Re-running on a 2018–2025 window is the obvious test; until then the 18-cell sub-grid is the operational reality.
