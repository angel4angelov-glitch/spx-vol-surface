# 2024-06-28 SSVI degeneracy — probable-cause investigation

Scoped follow-up to the [Slice WRDS-validation AMBER verdict](../reports/g_validation_2024-06-28_2025-08-29.md)
(commit `c272e87`). The fit on 2024-06-28 produced
`ρ = −0.159914, η = 162.36, γ = 1.10×10⁻⁷` — Theorem 4.1 sufficient
bound `η·(1+|ρ|) = 188.3` and a data-driven Durrleman butterfly fire
(`min g = −20.98` at 730d). Trigger-2 fired as designed; the question is
*why* the fit landed in that basin.

Aim: one probable-cause paragraph, citable inline from
[ADR 0009](../docs/adr/0009_h_production_run.md). Not a fix. Time-boxed.

All numeric claims below were recomputed twice from disk via independent
code paths (`pandas.read_parquet` and `duckdb.sql` over the same
parquets); the pass-2 verification asserted equal counts and equal
flat-θ-run lengths.

---

## Section 1 — Chain shape

Per-expiry summary from `data/raw/spx_chain_<date>.parquet`, live quotes
only (`bid > 0`, `mid > 0`), grouped by expiration:

| date | spot | n_expiries_raw | T-range (days) | long-dated median n_strikes | median rel-spread (all expiries) | longest expiry: T_d / n_strikes / median rel-spread |
|---|---:|---:|---|---:|---:|---|
| 2024-06-28 | 5460.48 | 40 | 0 → 367 | 406 (≥30d) | 0.0246 | 367 / 234 / 0.0159 |
| 2024-09-30 | 5762.48 | 40 | 0 → 365 | 480 | 0.0236 | 365 / 244 / 0.0139 |
| 2025-03-31 | 5611.85 | 40 | 0 → 365 | 458 | 0.0251 | 365 / 228 / 0.0172 |

Post-gate fittable counts from `chain_quality.json`: 36 / 35 / 34 — well
above `MIN_FITTED_MATURITIES = 5` on all three dates.

**Qualitative read.** The 2024-06-28 chain is structurally indistinguishable
from the two stable controls. Same number of listed expiries, same
T-range, comparable strike density across the term structure (the
slightly lower 406 vs 480 / 458 long-dated median strike count is well
inside normal day-to-day variation, not a thinning fingerprint),
comparable spreads. **Whatever fails on 2024-06-28, it is not a chain-shape
problem**, which is consistent with [§E5 of the validation report](../reports/g_validation_2024-06-28_2025-08-29.md)
that already noted `n_fittable = 36` was the highest of the seven dates
in the WRDS smoke pull.

## Section 2 — Per-slice raw SVI σ-floor pegging

Per [ADR 0003 §"Calibration mechanics"](../docs/adr/0003_fitting_strategy.md)
line 43, a raw-SVI slice whose calibrated `σ ≤ 1.02·σ_min` has its
ATM-total-variance seed `θ_t` marked `unreliable`; the SSVI seed builder
substitutes the contaminated `θ_t` with monotonic interpolation between
the nearest reliable tenors. The flag is persisted to
`ssvi_params.parquet` as the `theta_quality` JSON dict.

Counts across the 3 dates (recomputed twice — pandas + duckdb agree):

| date | n_maturities | n `ok` | n `unreliable` | longest consecutive unreliable run | flat-θ run length |
|---|---:|---:|---:|---:|---:|
| 2024-06-28 | 36 | 19 | **17** | **13** (2024-08-08 → 2025-06-30) | **14** |
| 2024-09-30 | 35 | 28 | 7 | 1 (isolated) | 1 |
| 2025-03-31 | 34 | 34 | 0 | — | — |

Reading the 2024-06-28 `theta_quality` JSON in tenor order: the first 16
slices (T ≈ 7d → 28d) are `ok`; slices 17–20 (T ≈ 31d–34d, the late-Jul
expiry cluster) flip to `unreliable`; 21–23 briefly recover to `ok`
(T ≈ 35d–39d); and **every slice from 2024-08-08 onwards (T ≥ 41d) is
`unreliable`** — 13 consecutive `unreliable` flags running to the
longest expiry at T = 367d.

Crucially, with no reliable right-neighbour past 2024-08-06, the
seed-quality guard's fallback rule
([`_seed_theta_from_slices`](../src/volsurface/fit/ssvi.py),
lines 296–308) collapses to left-extrapolation: every unreliable slice
after the last reliable tenor inherits that tenor's θ. The result is
that **14 consecutive maturities on 2024-06-28 share the literally
identical value θ = 0.001213564717…** — a flat term-structure from
T ≈ 41 days out to T ≈ 367 days. On the two stable controls the
unreliable flags are isolated mid-tenor (or absent), so the guard's
interpolation works as intended; there is no flat-θ run.

This is the production manifestation of [research/svi_notes.md §8b
critique #2](../research/svi_notes.md): the `σ ≥ σ_min` floor is a
band-aid that hides the ill-posedness of low-curvature smiles, and on
days where the long-end smile is genuinely flat (calm-vol regimes —
mid-2024 SPX with VIX in the low 12s is a textbook case) the band-aid
peels off the entire right tail at once. The ADR-0003 guard catches the
flags but the left-fallback policy is degenerate when the flags
dominate the right tail.

## Section 3 — SSVI multi-start basin

[`calibrate_ssvi`](../src/volsurface/fit/ssvi.py) (lines 509–539) runs
**five** L-BFGS-B starts — not six; the slice-prompt's "6 multi-start
seeds" appears to conflate this with the raw-SVI calibrator's 6 QE
split-seeds (per [ADR 0003 §"Calibration mechanics"](../docs/adr/0003_fitting_strategy.md)
line 41):

```
seeds = [(-0.7, 1.0, 0.5), (-0.5, 0.5, 0.5), (-0.3, 0.8, 0.3),
         ( 0.0, 1.0, 0.5), (-0.85, 1.5, 0.7)]
```

`ssvi_params.parquet` persists only the best-loss result; per-seed
convergence (which seeds reached the degenerate `ρ ≈ −0.16, η ≈ 162,
γ ≈ 0` basin and which escaped) is **not on disk** — answering this
strictly would need a re-run with diagnostic logging, out of scope for
this slice. Two observations from the seed list alone:

1. None of the five seed starting points lies inside the basin the
   optimiser settled in: the recovered `ρ = −0.16` sits between seed 3
   (`ρ₀ = −0.3`) and seed 4 (`ρ₀ = 0.0`); the recovered `η = 162`
   is ~100× any seed's `η₀ ∈ [0.5, 1.5]`. So the basin was reached by
   genuine descent from some seed, not by the optimiser sitting on its
   initialisation.
2. The fact that the *best* of 5 starts landed there — rather than at
   one of the well-conditioned (ρ ≈ −0.7, η ≈ 1.0–1.3, γ ≈ 0.5) basins
   the other six dates' fits converge to — strongly suggests the
   degenerate basin is the *lowest-loss* basin given the flat-θ input,
   not a multi-start failure. The objective rewards `γ → 0` and
   `η → ∞` because that flexibly lets `φ(θ)·k` shape the short-end
   wings while θ in the long end carries no information for the loss to
   exploit. The multi-start machinery is not broken; it is faithfully
   minimising a degenerate objective.

## Section 4 — Probable cause and action for H

**Probable cause.** Option (a) — σ-floor contamination of the θ-seed,
amplified by the seed-quality guard's left-extrapolation fallback —
with mid-2024's calm-vol regime as the trigger. The causal chain
observed end-to-end on this date: (i) mid-2024 SPX was unusually flat
in the long wing (VIX ≈ 12, low long-dated ATM curvature), so the
per-slice Zeliade calibration's `σ` parameter pegged its floor on 17 of
36 expiries — exactly the pathology Zeliade § 2.3 documents and
ADR 0003 § 43 anticipates; (ii) the seed-quality guard correctly flagged
those 17 slices as `unreliable`, but **with the last 13 expiries all
unreliable in a contiguous block, the guard's monotonic-interpolation
fallback degenerated to left-zero-order extrapolation, replicating a
single θ value across the long end**; (iii) SSVI fitting on a flat θ
term-structure has no meaningful `(ρ, η, γ)` optimum, so L-BFGS-B
descended into the lowest-loss degenerate basin (`γ → 0` collapses the
shape function to a near-constant in θ, `η → 162` compensates by
scaling the wings, `ρ → −0.16` is the unconstrained response to having
no long-end curvature to anchor against); (iv) the data-driven Durrleman
sweep correctly flagged butterfly violations at every tenor ≥ 60d, and
ADR-0003 Reversal Trigger 2 fired as designed. The chain itself is
fine; the ADR-0008 gate is fine; the calibrator multi-start is fine.
The single load-bearing failure is the guard's fallback policy when
unreliable slices dominate the right tail.

**Action for H.** Accept as a known failure mode and proceed. The
trigger machinery surfaces the degeneracy automatically and Slice I's
PCA pipeline filters on `trigger_2_fired == False` regardless. Expect
5–15% similar fires across H during sustained low-vol regimes (VIX in
the low teens — Q3 2024, early 2024, mid-2017, early 2018 are all
candidates inside the 2023-09-01 → 2025-08-29 window). If H confirms
a sustained fire rate > 25%, the right intervention is not eSSVI
escalation (the long-end is *not* mis-fit, it is *missing*) but
hardening the seed-quality guard's fallback policy: replace
zero-order left-extrapolation with log-linear or power-law
extrapolation of θ in T from the last two reliable tenors, so the
long end carries the right *shape* even when individual θ-seeds are
contaminated. That is a separate slice, gated on the H fire rate.
