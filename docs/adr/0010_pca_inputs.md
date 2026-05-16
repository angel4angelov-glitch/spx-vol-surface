# ADR 0010 — PCA Input Decisions

## Status
Accepted 2026-05-16.

## Context

[Slice H phase 2](../../reports/h_run_2023-09-01_2025-08-29.md) (commit
`bb58740`) closed AMBER with 386 clean surfaces (`trigger_2_fired == False`)
and the aggregate parquet at
[`data/processed/aggregate_2023-09-01_2025-08-29.parquet`](../../data/processed/aggregate_2023-09-01_2025-08-29.parquet).
[Slice pre-I](../../reports/pre_i_validation.md) (this ADR's
companion) confirmed surface-grid integrity, ran ADF on the log-σ panel,
and characterised the 114 trigger-2-excluded dates against day-of-week,
month, and FOMC distributions.

[ADR 0004](0004_pca_grid.md) and [ADR 0005](0005_differencing_stationarity.md)
already pin the grid coordinates and the differencing object. Five input-
space decisions remain unsettled before [Slice I](../../PROJECT.md) can
fit; this ADR settles them and consolidates the citations from pre-I.

## Decision

### 1. Input object

**`w_t(k, T) := σ̂_t(k, T)² · T` on the [ADR-0004](0004_pca_grid.md)
grid, evaluated by SSVI [ADR 0003](0003_fitting_strategy.md).** Per
[ADR 0005 §"Decision"](0005_differencing_stationarity.md#decision); this
ADR does not re-open that choice. The pre-I report's per-cell ADF was
run on **log σ** rather than `w` because log σ is the canonical
literature object for stationarity testing
([Cont & da Fonseca (2002)](../../research/dynamics_notes.md)) and is
monotonic in `w` at fixed T, so the rejection pattern transfers; PCA
itself operates on `w` per ADR 0005.

### 2. Differencing order

**First-order differencing on adjacent NYSE trading days.** Per
[ADR 0005 §"Specification" items 2–3](0005_differencing_stationarity.md#specification);
calendar gaps are dropped, not annualised. Pre-I Section 2 confirmed
first differences are stationary on every cell tested
(35 / 35 Holm-rejected at α = 0.05).

**Unexpected finding empirically logged**: log-σ **levels** are also
stationary on the H window (35 / 35 Holm-rejected). The explanation is
horizon-dependent: the H window is 24 months of calm-to-moderate SPX
vol with no regime break, so per-tenor log σ mean-reverts within sample
and ADF rejects the unit-root null around the in-sample mean. ADR 0005's
differencing mandate rests on three pillars none of which this finding
overturns — (i) no-arb-native object space, (ii) stress reconstruction
without composed nonlinearities, (iii) avoidance of spurious common-mode
drift on longer horizons — so the decision stands. The finding is
recorded as a Reversal Trigger below (if the window is ever extended
across a regime break, Section 2 must be re-derived first).

### 3. Weighting in the covariance

**Area-weighting per [ADR 0004 §"Area-weighting in the covariance"](0004_pca_grid.md#decision)**
combined with the **correlation matrix as primary** per
[ADR 0005 §"Why the correlation matrix is primary"](0005_differencing_stationarity.md#why-the-correlation-matrix-is-primary-not-secondary).
The half-step edge convention is codified in
[`src/volsurface/fit/surface_grid.py:_area_weights`](../../src/volsurface/fit/surface_grid.py).
This ADR does not re-derive the weighting — it cites it explicitly so
Slice I has a single canonical reference.

### 4. Number of components

**Retain the smallest K such that cumulative explained variance
≥ 90 %, capped at K = 5.** The cap is a sanity ceiling — beyond K = 5
the canonical "level / skew / curvature" interpretability claim
([PROJECT.md §7 deliverable #4](../../PROJECT.md)) becomes a stretch
and the relevant Cont & da Fonseca / Skiadopoulos baselines are
typically reported on top-3. Slice I emits a scree plot as the visual
sanity check. If K = 5 still under 90 % cumulative variance the
parametric SSVI form may be inadequate for this dataset's complexity
(see Reversal Triggers).

### 5. Excluded-date policy

**Filter-only**: drop the 114 `trigger_2_fired == True` dates from
PCA input. Their per-date `surface_grid.parquet` artefacts remain on
disk for forensic re-use. Per
[ADR 0009 §5 item 4](0009_h_production_run.md#5-post-run-escalation-thresholds)
this is the named policy at trigger-2 rate 5 %–25 % (observed: 22.8 %).
[Pre-I Section 3](../../reports/pre_i_validation.md) sharpens what
"filter" means in practice: excluded dates concentrate in Apr / Jun / Jul
(2–3× the included rate) — the same calm-vol-stretch fingerprint
[H §C](../../reports/h_run_2023-09-01_2025-08-29.md#section-c-f1-parameter-stability-at-scale)
and the
[2024-06-28 investigation](../../research/2024-06-28_investigation.md)
already named. FOMC-day exclusion rate (3.5 % excluded vs 3.1 %
included) is essentially flat, so policy events are not driving the
exclusion. The filtered set is therefore not a random sample of the H
window — it is calm-vol-conditioned, with stress-regime variance
underrepresented.

This is treated as a **documented limitation carried into the Slice J
write-up**, not as a defect that requires retaining contaminated
surfaces. Flag-and-retain was rejected because the trigger-2 surfaces
are arb-contaminated by construction (Durrleman `min g < 0` per
[ADR 0003 RT-2](0003_fitting_strategy.md#reversal-triggers)) and would
poison loadings.

## Consequences

### We get

- A canonical PCA-input contract: log σ-equivalent stationarity is
  empirically validated, first-difference + correlation-matrix
  specification is locked, area-weighting cites ADR 0004 by reference,
  K is determined by a transparent variance criterion with a stated
  cap, and the excluded-date policy is named with the selection-bias
  characterisation it deserves.
- A defensible answer to a foreseeable senior critique ("what happens
  to the 114 excluded dates?"): the policy is explicit, the selection
  bias is quantified per
  [pre-I Section 3](../../reports/pre_i_validation.md#section-3--selection-bias-of-the-114-trigger-2-excluded-dates-verification-loop-pass-2-confirmed),
  and the limitation appears in the Slice J write-up rather than being
  silently absorbed.
- An empirical reading of ADR 0005's stationarity assumption on the
  specific H window, recorded for future re-runs.

### We forgo

- The full ADR-0004 54-cell grid as a directly-usable PCA input on this
  dataset — see "We must handle" below.
- 22.8 % of the H window (114 / 500 dates), with the chronological
  bias toward April / June / July calm-vol stretches. PCA factor
  loadings are conservative estimates of total surface-dynamics
  variance — stress-regime variance is underrepresented.
- A definitive K (3 / 4 / 5). The decision is variance-criterion-
  driven, not pre-committed; Slice I records the value as observed.

### We must handle

- **Sub-grid restriction for Slice I.** Per
  [pre-I Section 1](../../reports/pre_i_validation.md#section-1--surface-grid-integrity)
  the ADR-0004 54-cell grid is **not directly realisable** on the H
  dataset: the 730d tenor is empty on every clean date
  (data-window constraint — H ends 2025-08-29 from 2023-09-01, so
  every 2-year tenor in the latter half of H falls outside available
  IvyDB expiries) and the 365d tenor has < 10 % coverage (max 35 / 386).
  Only one cell — (k = 0.00, T = 30 days) — is eligible on all 386
  dates; the cell-level intersection across all clean dates is 1 / 54.
  Slice I owns the sub-grid restriction decision; the obvious candidate
  is the 30 / 60 / 90 / 180-day tenor strip (4 × 9 = 36 cells, of which
  ~30 are eligible on > 95 % of dates). This is not an ADR-0004
  reversal — the grid coordinates are unchanged — it is a per-dataset
  realisability constraint that Slice I documents in its setup and
  ADR 0010 acknowledges here so the gap between specified grid and
  fitted grid is not silent.
- **Missing-cell strategy for cells with partial coverage.** Even on
  the 36-cell tenor strip, several cells have 50–95 % coverage.
  Slice I's PCA cannot run on a ragged matrix without either dropping
  cells below a coverage threshold or dropping dates with any missing
  cell. Slice I picks the threshold; pre-I documents the per-cell
  coverage so the choice is informed.
- **Re-validation if the window is extended.** ADR 0005's
  "near-unit-root on levels" expectation did not hold on the H window
  empirically (see Decision 2). If a follow-up slice extends H to
  include a regime break (e.g. 2018-Q4 or 2020-Q1 or 2022 rate-shock),
  pre-I Section 2 must be re-derived first; the levels-stationary
  finding is window-specific and would invert.

## Reversal triggers

1. **ADF on first differences rejects on < 95 % of tested cells
   (Holm-corrected).** Currently 35 / 35 — saturated. A drop below
   95 % would suggest first-order differencing is insufficient for the
   transformed series Slice I consumes; investigate second-order
   differencing or revisit
   [ADR 0005 Reversal Trigger 1](0005_differencing_stationarity.md#reversal-triggers).
   Pre-I `scripts/check_pca_inputs.py` is the canonical re-run.
2. **Slice I PCA needs K = 5 and still under 90 % cumulative variance.**
   The SSVI parametric form may be inadequate for the dataset's
   complexity. Escalate to
   [ADR 0003 RT-1](0003_fitting_strategy.md#reversal-triggers) (eSSVI:
   per-maturity `ρ_t`) before re-running PCA on the surface; do not
   raise the K cap to mask a fitting limitation.
3. **A follow-up slice extends the H window across a regime break and
   pre-I Section 2 no longer Holm-rejects on levels for > 50 % of
   cells.** Anticipated — this would *confirm* the horizon-dependence
   explanation in Decision 2. Document the inversion as a finding for
   the Slice J write-up and re-affirm the differencing decision against
   the now-canonical levels-non-stationary result. No code change
   required; ADR 0005's mandate continues to hold on the merits.

## Cross-references

- [ADR 0003 §"Reversal triggers"](0003_fitting_strategy.md#reversal-triggers) — RT-1 (eSSVI escalation) is the load-bearing escape
  hatch for Decision 4's K cap; RT-2 (multi-start hardening) is
  unrelated but cited in ADR 0009.
- [ADR 0004 §"Decision"](0004_pca_grid.md#decision) — grid coordinates
  and area weighting, cited by Decision 3 and "We must handle".
- [ADR 0005 §"Decision"](0005_differencing_stationarity.md#decision) —
  the differencing + correlation-matrix specification this ADR
  empirically confirms (with the levels-stationary nuance from pre-I).
- [ADR 0008](0008_chain_quality_gate.md) — voice and structure of this
  ADR are deliberately modelled on it.
- [ADR 0009 §5 item 4](0009_h_production_run.md#5-post-run-escalation-thresholds) — the filter-only excluded-date policy named there is the
  policy this ADR adopts in Decision 5.
- [`reports/pre_i_validation.md`](../../reports/pre_i_validation.md) —
  the empirical validation Sections 2 and 3 cite throughout.
- [`scripts/check_pca_inputs.py`](../../scripts/check_pca_inputs.py) —
  the re-runnable driver behind pre-I; canonical re-run mechanism for
  Reversal Triggers 1 and 3.
- [`src/volsurface/dynamics/stationarity.py`](../../src/volsurface/dynamics/stationarity.py) — the ADF + Holm wrapper this slice introduces.
- [`tests/test_dynamics_stationarity.py`](../../tests/test_dynamics_stationarity.py) — T1–T5 covering the stationarity module.
