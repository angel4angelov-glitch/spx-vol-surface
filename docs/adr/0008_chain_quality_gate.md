# ADR 0008 — Pre-flight Chain-Quality Gate

## Status
Accepted 2026-05-12.

## Context

[Slice G's real-data run](../../PROJECT.md) on
[`data/raw/spx_chain_2026-05-08.parquet`](../../data/raw/spx_chain_2026-05-08.parquet)
(commit `32d81d1`) surfaced a silent-failure mode that the existing
[ADR 0003](0003_fitting_strategy.md) reversal triggers do not catch.

The chain has 55 listed expiries. Slice C's parity regression
([`src/volsurface/preprocess/forward_discount.py`](../../src/volsurface/preprocess/forward_discount.py),
`MIN_PAIRS = 5`) drops 53 of them for too few paired strikes — a clean
fingerprint of stale / zero-bid coverage on a recent EOD chain that
hasn't been hand-cleaned. The downstream
[`fit_day_with_quotes`](../../src/volsurface/fit/svi_day.py) filter
(ADR-0006 spread / intrinsic / dead-quote gate plus
`n_strikes_min = 20`) keeps exactly one expiry.

The SSVI calibrator
([`src/volsurface/fit/ssvi.py`](../../src/volsurface/fit/ssvi.py))
converges on this single slice. With only one reliable θ-tenor the
term-structure interpolation collapses to a constant across the entire
[ADR-0004](0004_pca_grid.md) grid (θ ≈ 0.0185 at every node), ρ pegs
near −1, and `θ·φ²·(1+|ρ|) = 7.49 > 4.00` — formally a Theorem 4.2 (ii)
sufficient-bound violation. Yet
[ADR 0003 Reversal Trigger 2](0003_fitting_strategy.md#reversal-triggers)
does **not** fire on this date because the data-driven Durrleman g(k)
sweep returns `min g = 0.11 > 0` (the sufficient bound is sufficient,
not necessary).

The artefact is auditable but meaningless: a low-information surface
that passes the existing arb checks while violating the parametric
guarantees the fitting strategy depends on. A multi-date run that
includes it silently poisons downstream PCA inputs ([Slice I,
PROJECT.md §5 weeks 6–9](../../PROJECT.md)). The right intervention is
upstream of the fit: refuse to fit dates that cannot plausibly produce
a meaningful SSVI surface.

## Decision

**Reject dates with fewer than `MIN_FITTED_MATURITIES = 5` fittable
expiries before any fit is attempted.** A "fittable" expiry is one that
survives both:

1. Slice C's parity regression (`forward_discount.extract_forward_discount`,
   `MIN_PAIRS = 5`, `D̂ ∈ (0, 1]`).
2. The downstream ADR-0006 strike-count gate (`svi_day` default
   `n_strikes_min = 20` after `_adr0006_filter`).

The gate is implemented as a pure function `assess_chain_quality` in
[`src/volsurface/preprocess/chain_quality_gate.py`](../../src/volsurface/preprocess/chain_quality_gate.py),
called from `pipeline.orchestrator.run_one_date` after raw-chain load
and before forward extraction.

Rejection is **fail-soft**: the date emits a frozen `ChainQualityResult`
persisted under `data/processed/per_date/{date}/chain_quality.json`
together with a `result.json` carrying `chain_quality_rejected=True`. No
`ssvi_params.parquet`, `surface_grid.parquet`, or `no_arb.parquet` is
written. The date is excluded from the run-level aggregate parquet. The
CLI summary surfaces rejected dates under a distinct *Rejected (thin
data, ADR 0008)* heading separate from F1/F2/F3 failures, and the run
exits 0 — rejection is an audited skip, not an error.

### Rationale for the threshold (5)

SSVI carries three globals (ρ, η, γ) plus one θ per tenor. The
ADR-0004 PCA grid has six nodes (30, 60, 90, 180, 365, 730 days). Five
fittable maturities is the minimum that:

- Supplies enough θ-anchors that the isotonic monotonisation
  ([`fit/ssvi.py`](../../src/volsurface/fit/ssvi.py)) has at least three
  reliable points after the 2025-03-31-class σ-pegged seed-quality
  filter (ADR 0003 §"SSVI seed-quality guard"), and
- Spans the grid range densely enough that no single grid tenor is
  reached by extrapolation from a single neighbour — the precise
  pathology that produced θ ≈ const on 2026-05-08.

Three or four points reproduce the 2026-05-08 failure mode. Six or
seven would be safer but starts excluding plausibly-thin dates near
holidays. Five trades audited dropping rate for surface quality.

`MIN_FITTED_MATURITIES` is a module-level constant in
[`chain_quality_gate.py`](../../src/volsurface/preprocess/chain_quality_gate.py)
and is also stamped into every `ChainQualityResult`'s `threshold`
field, so a future change to the constant does not silently rewrite
the meaning of historical pass / fail decisions.

## Consequences

**We get**:
- Multi-date runs that exclude structurally thin dates before they
  waste compute and pollute the aggregate.
- An auditable record per rejected date (`chain_quality.json` survives
  re-runs), so the H-slice provenance review can quantify drop rate
  without re-deriving it.
- Slice I's PCA input is restricted to dates whose surfaces are
  parametrically meaningful, not just numerically convergent.

**We forgo**:
- A handful of legitimately-thin-but-fittable dates near holidays or
  early-rollover sessions. Expected single-digit % loss against H's
  ~500-date run; the reversal trigger below catches the case where
  this loss is material.

**We must handle**:
- The gate's count is an *upper bound* on what SSVI will see — the
  per-slice SVI fit can still drop slices below the threshold during
  fitting. That's intentional: the gate is a pre-flight check, not a
  fit predictor. A date that passes the gate but fails inside F1
  continues to surface as an ordinary F1 failure with the existing
  fail-soft path.
- The chain-quality JSON is read by run-level inspection only, not by
  any downstream PCA / dynamics code. If that ever changes the schema
  needs to graduate into a parquet.

## Reversal triggers

1. **Gate rejection rate > 10% across the H run.** Re-investigate
   Slice C's `MIN_PAIRS` (currently 5) — a too-strict parity gate
   would manifest as widespread thin-data rejections rather than per-date
   anomalies. Loosening `MIN_PAIRS` to 4 or 3 is the obvious first move;
   the parity-regression noise budget will tell us whether that's safe.
2. **Gate rejections cluster on specific underlying-data anomalies**
   (e.g. half-day sessions, expiration weeks, holiday rollovers).
   Indicates the gate needs date-context awareness — currently it
   treats every date as equivalent. A targeted reversal would add a
   trading-calendar lookup and lower the threshold on known-thin
   sessions rather than reject them.
3. **A date passes the gate but produces an arb-violating SSVI fit
   on > 5% of H** (e.g. θ ≈ const surfaces, Lee `b_worst` ≫ 2, or
   Theorem 4.2 (ii) violations without Durrleman flags). The gate's
   threshold-of-5 was tuned against the 2026-05-08 failure mode; if a
   distinct failure mode emerges at 5–7 fittable maturities, raise the
   threshold and re-document here.

## Cross-references

- [ADR 0003 §"Reversal triggers"](0003_fitting_strategy.md#reversal-triggers)
  — the gate complements these. Trigger 2 (math-note §10) operates on
  post-fit diagnostics and is necessary-but-not-sufficient for
  identifying degenerate dates; the gate addresses the
  sufficient-but-not-necessary tail by refusing to fit.
- [ADR 0002 §1](0002_forward_discount.md) — parity-regression
  `MIN_PAIRS` policy. The gate observes this filter's output without
  modifying it.
- [ADR 0006 §"Spread / quote filters"](0006_weighting_scheme.md) —
  defines the per-quote filter the gate counts strikes against.
- Implementation:
  [`src/volsurface/preprocess/chain_quality_gate.py`](../../src/volsurface/preprocess/chain_quality_gate.py)
  and the gate-check wiring in
  [`src/volsurface/pipeline/orchestrator.py`](../../src/volsurface/pipeline/orchestrator.py)
  `run_one_date`.
- Tests:
  [`tests/test_preprocess_chain_quality_gate.py`](../../tests/test_preprocess_chain_quality_gate.py)
  (T1–T6, gate unit tests),
  [`tests/test_pipeline_orchestrator.py`](../../tests/test_pipeline_orchestrator.py)
  T11 / T12 (orchestrator wire-up).
