# ADR 0009 — Slice H Production-Run Parameters

## Status
Accepted 2026-05-13.

## Context

The [WRDS-validation slice](../../reports/g_validation_2024-06-28_2025-08-29.md)
(commit `c272e87`) ran the end-to-end pipeline over 7 real WRDS dates
spanning 2024-06-28 → 2025-08-29. The verdict was **AMBER** with three
named caveats:

1. **2024-06-28 SSVI degeneracy** — calibration converged to
   `ρ = −0.16, η = 162, γ ≈ 0` with `η·(1+|ρ|) = 188`, and the
   data-driven Durrleman sweep correctly fired
   [ADR 0003 Reversal Trigger 2](0003_fitting_strategy.md#reversal-triggers)
   (`min g = −20.98` at 730d). One out of seven fittable dates.
2. **IvyDB data-availability cutoff** between 2025-08-29 (available) and
   2025-09-29 (zero rows) — empirically ~8.5 months behind the run date,
   wider than [ADR 0007](0007_data_source_revisited.md)'s "typically a
   few weeks" wording.
3. **Trigger-2 fire rate 1/7 = 14.3%** > the 5% ADR-0003 escalation
   threshold, but n=7 is far too small to take the proportion at face
   value.

The fit pipeline was demonstrably healthy on 6/7 dates with strikingly
consistent parameters across a 14-month window (ρ ∈ [−0.70, −0.57],
η ∈ [1.09, 1.35], γ ∈ [0.47, 0.51]). The reversal-trigger machinery
caught the one degenerate date rather than silently poisoning the
aggregate. The right next step is to scale the run to the full
production window so PCA (Slice I) has enough dates for top-3 factor
identification, not to block on the 2024-06-28 follow-up.

H is the production cadence run: every SPX EOD trading date inside the
empirical IvyDB coverage window, fitted end-to-end, persisted to the
existing per-date layout, aggregated to a single window-named parquet.
The decisions below settle the five parameters that have to be fixed
before the run can be launched.

## Decision

### 1. Date window

**2023-09-01 → 2025-08-29**, **500 NYSE trading days**. The explicit
date list is committed at [`config/h_run_dates.txt`](../../config/h_run_dates.txt).

- **Lower bound** chosen to give Slice I's PCA ≥ 500-date sample for
  stable loadings (the [PROJECT.md §5 Week 9](../../PROJECT.md) target).
- **Upper bound** is the empirical IvyDB cutoff observed in the
  WRDS-validation slice; supersedes ADR 0007's "few weeks lag" wording
  with the run-time-observed value.
- Pre-2023 history was considered and rejected for this iteration: an
  extra year of pre-2023 data roughly doubles the WRDS transfer
  volume for ~250 marginal dates that overlap the same calm-to-moderate
  SPX regime already covered post-2023-09; the COVID-stress signal
  (2020) is a different ADR's worth of decisions (event handling,
  half-day sessions, sub-sample weighting) and is appropriately scoped
  out of this slice.

### 2. Execution mode

**Serial overnight**, single-process. Indicative wall-clock from the
validation run (mean ~75 s/date across the 7 dates; max 162 s on
2025-03-31 with the 730-day expiry) projects to ~10.5 hours for 500
dates. Single overnight window, complete by morning.

Parallel execution was considered and rejected for this iteration:
the orchestrator's per-date directory writes are not yet hardened
against concurrent writers, and a one-time batch run does not justify
the engineering and audit-trail cost. If H is re-run more than once
(e.g. after a guard-fallback fix per the 2024-06-28 investigation),
parallelisation becomes its own slice.

### 3. Output layout

Re-use the existing per-date directory layout:
`data/processed/per_date/{date}/{chain_quality.json, result.json,
ssvi_params.parquet, no_arb.parquet, surface_grid.parquet, plots/}`.
The orchestrator's idempotency cache (`--auto-discover` without
`--overwrite`) dedupes against any per-date directories left over from
the WRDS-validation smoke (2024-06-28, 2024-09-30, 2024-12-31,
2025-03-31, 2025-06-30, 2025-07-31, 2025-08-29).

The run-level aggregate parquet is named after the full window:
**`data/processed/aggregate_2023-09-01_2025-08-29.parquet`**. The
existing WRDS-smoke aggregate
(`aggregate_2024-06-28_2025-08-29.parquet`) is retained alongside as an
audit artefact.

### 4. Failure handling

Fail-soft — the orchestrator's existing default. On lid-close,
network drop, or process crash, the run is resumable via
`python scripts/run_pipeline.py --auto-discover` (no `--overwrite`):
only dates without all three terminal per-date parquets
(`ssvi_params`, `surface_grid`, `no_arb`) re-attempt; everything else
is skipped. Chain-quality rejections ([ADR 0008](0008_chain_quality_gate.md))
remain audited skips, not errors.

### 5. Post-run escalation thresholds

Four named, observable conditions on the aggregate parquet — each maps
to an existing reversal trigger and dictates whether H's output flows
straight into Slice I or branches into a follow-up slice:

1. **Trigger-2 fire rate > 25%** → escalates [ADR 0003 Reversal
   Trigger 1](0003_fitting_strategy.md#reversal-triggers): switch
   primary surface to eSSVI (`ρ_t` per maturity) and re-derive calendar
   conditions. Surface findings; do not silently proceed to PCA.
2. **F1 convergence failure rate > 5%** → escalates
   [ADR 0003 Reversal Trigger 2](0003_fitting_strategy.md#reversal-triggers):
   harden the multi-start (basin-hopping or differential evolution on
   top of the current 5-seed L-BFGS-B). Operationally measured as
   `result.json` `success = False` *and* not `chain_quality_rejected`.
3. **Gate rejection rate > 10%** → escalates [ADR 0008 Reversal
   Trigger 1](0008_chain_quality_gate.md#reversal-triggers): revisit
   Slice C's `MIN_PAIRS` (parity-regression) parameter, with loosening
   to 4 or 3 as the obvious first move pending parity-residual review.
4. **Trigger-2 fire rate 5%–25%** → not an ADR escalation; treat as a
   documented limitation. The aggregate parquet's `trigger_2_fired`
   column is the canonical filter; PCA in Slice I excludes triggered
   dates rather than re-fitting them.

### Probable cause of the 2024-06-28 degeneracy

The scoped follow-up to caveat (1) above lives at
[`research/2024-06-28_investigation.md`](../../research/2024-06-28_investigation.md);
its conclusion in one paragraph:

The chain itself is not anomalous (40 listed expiries, 36 fittable —
the highest count in the WRDS-smoke run). The pathology is in fitting:
on a calm-vol day (mid-2024 SPX, VIX in the low 12s) the long-end
smile is flat enough that Zeliade's `σ ≥ σ_min` floor pegs on 17 of 36
slices, with 13 *consecutive* unreliable flags running from T ≈ 41d to
T ≈ 367d. The [ADR 0003 §43 seed-quality guard](0003_fitting_strategy.md)
correctly flags those slices, but its monotonic-interpolation fallback
degenerates to left-zero-order extrapolation when the unreliable block
dominates the right tail — replicating a single θ value (0.001214)
across 14 maturities. SSVI fitting on a flat θ term-structure has no
meaningful optimum, so L-BFGS-B descends into the degenerate basin
(`γ → 0` collapses the shape function, `η → 162` compensates by
scaling the wings, `ρ → −0.16` falls out of having no long-end
curvature to anchor against). Trigger-2 then fires correctly on the
resulting butterfly arbitrage. The load-bearing failure is the guard's
fallback policy on right-tail-pegged days, not the calibrator, the
multi-start, or the chain — and that policy fix is correctly scoped
out of Slice H (gated on the H-run fire rate via Reversal Trigger 1
above).

## Consequences

### We get
- A 500-date stationary log-IV surface dataset spanning a 24-month
  window — sufficient n for the
  [Slice I PCA](../../PROJECT.md) top-3 factor identification per
  [ADR 0005](0005_differencing_stationarity.md).
- Real measurement of the four reversal-trigger rates above on a
  production-cadence sample, replacing the n=7 preliminary readings
  from the WRDS-validation slice.
- A re-usable per-date artefact set on disk for any future
  re-analysis (e.g. the σ-floor guard-fallback fix that will need to
  re-fit only the trigger-2-fired dates).
- An auditable, name-stable aggregate parquet that Slice I's PCA
  pipeline can ingest with no further preprocessing beyond the
  `trigger_2_fired == False` filter.

### We forgo
- Pre-2023 history (richer COVID-stress signal, longer estimation
  window for PC2/PC3 stability). Recoverable as a follow-up window
  extension if Slice I's loadings are noisy on the 500-date sample.
- Real-time updates beyond the empirical IvyDB cutoff (2025-08-29).
  Documented limitation; an Alpha Vantage / Cboe top-up source is
  the [ADR 0007 reversal](0007_data_source_revisited.md) path if H's
  output ever needs to be brought current.
- Parallel execution speedup. Re-runs cost ~10.5 hours each on a single
  process. Acceptable given the expected re-run frequency (zero in the
  base case, one if the σ-floor guard-fallback is fixed and H is
  re-run on trigger-2-fired dates only).

### We must handle
- A single overnight wall-clock of ~10.5 hours and ~50 MB of
  incremental per-date artefacts on disk (validation run was ~7 MB
  for 7 dates).
- Manual post-H triage of any trigger-2 fires for inclusion-or-exclusion
  decisions before they reach PCA. Procedurally: PCA filters on
  `trigger_2_fired == False` by default, and any non-default treatment
  is its own slice with explicit ADR coverage.
- A potential WRDS Duo prompt on the first authenticated session within
  the H window if `.pgpass`'s cached credential has lapsed; the slice
  is single-overnight so a second Duo prompt mid-run is unlikely but
  possible.

## Reversal triggers

The four post-H escalation thresholds in §"5. Post-run escalation
thresholds" above are themselves the reversal triggers for this ADR.
Each is observable directly from the aggregate parquet without
re-deriving anything; each maps to a named decision (eSSVI escalation;
multi-start hardening; parity-regression revisit; documented
limitation). The thresholds and their mappings are the load-bearing
content of this ADR; if they are observed and the corresponding
escalation is not taken (or taken in the absence of the trigger), H
has been misused and the ADR should be revised.

## Cross-references

- [ADR 0003](0003_fitting_strategy.md) — Reversal Triggers 1 (eSSVI
  escalation) and 2 (multi-start hardening). The §43 seed-quality guard
  is the load-bearing component identified in the 2024-06-28
  investigation.
- [ADR 0004](0004_pca_grid.md) — the PCA evaluation grid that the
  per-date `surface_grid.parquet` is keyed to; unchanged by H.
- [ADR 0007](0007_data_source_revisited.md) — WRDS / IvyDB as the
  production source. H's upper-bound date is the empirical cutoff
  observed during the 2026-05-13 amendment.
- [ADR 0008](0008_chain_quality_gate.md) — the pre-flight gate whose
  rejection rate is one of H's four reversal triggers.
- [`research/2024-06-28_investigation.md`](../../research/2024-06-28_investigation.md)
  — probable-cause analysis embedded above in §"Probable cause".
- [`config/h_run_dates.txt`](../../config/h_run_dates.txt) — the 500
  explicit trading dates that constitute the H run.
- [`reports/g_validation_2024-06-28_2025-08-29.md`](../../reports/g_validation_2024-06-28_2025-08-29.md)
  — the AMBER-verdict pre-H validation this ADR closes.
