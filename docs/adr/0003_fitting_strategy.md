# ADR 0003 — Fitting Strategy: Raw SVI per Slice, then SSVI Surface

## Status
Accepted on 2026-05-11.

## Context

The surface needs a parametric form `σ(k, T)`. Two questions, often conflated:

1. **Per-slice fit**: given quoted IVs at one expiry, what functional form fits each smile?
2. **Cross-slice surface**: how do we glue slices so the surface is calendar-arb-free and downstream-usable?

The literature offers three slice forms (raw / natural / JW — algebraically equivalent, [research/svi_notes.md §3](../../research/svi_notes.md)) and one surface form (SSVI, with eSSVI as a variant). The genuine trade-off is **fit quality vs no-arb-by-construction**:

- **Raw SVI per slice** ([Gatheral 2004, restated as Gatheral–Jacquier 2014 eq. 3.1](../../research/svi_notes.md)): five parameters per maturity, tractable calibration via the [Zeliade quasi-explicit (ZWP-0005)](../../research/svi_notes.md) reduction (closed-form linear inner loop, 2D outer). Each slice fits on its own merits. **No calendar-arb guarantee**: per-slice fits generically cross ([research/no_arb_notes.md §1.1](../../research/no_arb_notes.md), [research/svi_notes.md §6](../../research/svi_notes.md)).
- **SSVI** ([Gatheral–Jacquier 2014 §4](../../research/svi_notes.md)): parameterised by the ATM total-variance term structure `θ_t`, one global `ρ`, and a shape function `φ(θ)`. Calendar arbitrage is forbidden by construction whenever `θ_t` is non-decreasing and `θφ(θ)` satisfies a `ρ`-dependent bound (Theorem 4.1); butterfly arbitrage by two further scalar conditions (Theorem 4.2). **Practical weakness on SPX**: a *single* global `ρ` cannot match SPX short-vs-long maturity skew asymmetry; SSVI residuals on the long-dated SPX put wing are typically 2–3× per-slice raw SVI ([research/svi_notes.md §8b critique #3](../../research/svi_notes.md)).

## Options Considered

- (a) **Per-slice raw SVI + post-hoc calendar repair** (e.g., bump `a` if a slice undercuts its predecessor). What [`yifandill/SVI_Calibration_Demo`](../../research/oss_survey.md) does. **Documented anti-pattern**: shifting `a` to fix calendar can *introduce* butterfly arbitrage because `g(k)` is non-linear in `a`, and the repo never re-checks.
- (b) **SSVI from the start.** Clean. Calendar-arb-free by construction. Underfits SPX wings.
- (c) **Raw SVI with calendar penalty during joint calibration** of all slices. Couples slices, kills the embarrassingly-parallel structure, kills the Zeliade closed-form inner loop. No working open implementation found in the OSS survey.
- (d) **Per-slice raw SVI (diagnostic) + SSVI (production), reported and used separately.**

## Decision

**Option (d). Per-slice raw SVI via Zeliade QE is the per-slice diagnostic. SSVI is the production surface.**

This matches the recommendation from [research/oss_survey.md §"Decisions deferred" #7](../../research/oss_survey.md).

### When raw SVI is used
- **Per-slice diagnostics** ([PROJECT.md §5 weeks 4–5](../../PROJECT.md)): RMSE per slice, in-spread hit rate, day-to-day parameter stability at fixed maturity, and identification of regions where the SVI functional form is fundamentally a poor fit. Raw is the **upper bound** on slice quality — if SSVI is materially worse, the gap quantifies the cost of calendar-arb-by-construction.
- **No-arb test fixtures** ([PROJECT.md §5 week 5](../../PROJECT.md)): we need a raw-SVI fitter to *construct* the Vogt-style butterfly counterexample ([research/svi_notes.md §6, §8b critique #1](../../research/svi_notes.md)) and confirm our `g(k)` detector flags it.

### When SSVI is used
- **The surface persisted to `data/processed/`** ([PROJECT.md §8](../../PROJECT.md)), evaluated on the [ADR 0004](0004_pca_grid.md) grid, fed to PCA ([ADR 0005](0005_differencing_stationarity.md)).
- **Stress scenarios** ([PROJECT.md §5 week 10](../../PROJECT.md)): factor shocks perturb `θ_t` and wing curvature. The re-check of static no-arb is meaningful only when the *baseline* is calendar-arb-free, so any post-shock violation attributes cleanly to the shock and not to baseline fit pathology.

### Calibration mechanics

- **Raw SVI**: Zeliade QE 2-loop ([research/svi_notes.md §4](../../research/svi_notes.md)). Outer 2D over `(m, σ)`; inner 3D linearly-constrained convex QP over `(ã, d, c)`, closed form. Linear constraints `0 ≤ c ≤ 4σ`, `|d| ≤ c`, `|d| ≤ 4σ − c`, `ã ≥ 0`. **We enforce the looser Zeliade slope bound `b(1+|ρ|) ≤ 4` (ZWP-WING) in calibration and the strict Lee bound `b(1+|ρ|) ≤ 2` (LEE-SVI) as a post-fit diagnostic** — this matches Zeliade's published derivation, leaves more market slices feasible, and surfaces Lee-violating fits through the diagnostic flag rather than through silent constraint clipping. Closes [research/svi_notes.md §8 open question #7](../../research/svi_notes.md). Soft butterfly penalty (OIPD-style, with analytical gradient — [research/oss_survey.md §3](../../research/oss_survey.md)); **never** post-hoc `a`-surgery. Structured multi-start: heuristic + QE split-seeds (6 candidates) + JW-perturbed directions (5 named).
- **SSVI**: power-law `φ(θ) = η / (θ^γ · (1+θ)^(1−γ))` ([Gatheral–Jacquier 2014 eq. 4.5](../../research/svi_notes.md); arb-free for `η(1+|ρ|) ≤ 2`) as default `φ`. The ATM term structure `θ_t` is seeded from the raw per-slice fits' ATM total variance, then monotonised by isotonic regression (enforces Theorem 4.1's `∂_t θ_t ≥ 0`). Three global parameters `(ρ, η, γ)` fit by L-BFGS-B under the unconstrained reparametrisation (`tanh` for `ρ`, `softplus` for `η`, `sigmoid` for `γ ∈ (0, 1)`) — [research/oss_survey.md §3 OIPD pattern](../../research/oss_survey.md).
- **SSVI seed-quality guard.** Raw SVI's `σ`-floor pathology ([research/svi_notes.md §8b critique #2](../../research/svi_notes.md)) means a per-slice fit that pegs `σ → σ_min` is **stable but meaningless**, and its ATM total variance `θ_t` is contaminated. Before isotonic monotonisation, every per-slice `θ_t` is gated: if the raw fit pegged `σ ≤ 1.02 · σ_min`, the slice's `θ_t` is marked `seed_quality = unreliable` and that maturity's `θ_t` is taken from **monotonic interpolation between the nearest reliable tenors** rather than from the contaminated value. The flag is logged in diagnostics; if > 10% of (date, tenor) pairs are unreliable, the SSVI calibration is itself flagged for the date (and reported in diagnostics) but not rejected — it remains better than no surface.

## Consequences

### We get
- A fast per-slice fit (closed-form inner loop) that exposes data pathologies a surface fit would average away.
- A production surface that *cannot* exhibit calendar arbitrage by construction; verified at every snapshot via the `∂_t w ≥ 0` test from [research/no_arb_notes.md §1.1](../../research/no_arb_notes.md).
- A defensible answer to "why doesn't your week-9 PCA spike on calendar arbitrage?": because the surface fed to PCA is SSVI, not stacked raw slices.

### We forgo
- **Per-slice fit quality on the SPX long-dated put wing**, where the empirical 2–3× residual gap to raw SVI is documented. We pay this in week-5 diagnostics: any slice where SSVI's wing-RMSE exceeds raw's by > 5 vol points is flagged as a fit-form limitation, not a calibration bug.
- The option of running PCA on raw-SVI stacked surfaces. Reasonable in principle for snapshot work; useless here because a calendar-arb-laden baseline corrupts the post-shock arb re-check ([PROJECT.md §5 week 10](../../PROJECT.md)).

### We must handle
- Two calibration pipelines (raw + SSVI) per date. Marginal cost is small: SSVI consumes raw outputs as its ATM-term-structure seed.
- The fallback if SSVI calibration fails on a date: per-slice raw SVI **with an explicit `calendar_arb_flag = True` for that date**. Flagged dates are excluded from PCA but retained for diagnostics. Never silently substitute.
- The eSSVI escalation path (open question #8 in [research/svi_notes.md §8](../../research/svi_notes.md)). If SSVI long-wing residuals are systematically unacceptable, escalate to eSSVI per Corbetta–Cohort (2022). Out of scope for the default build.

## Reversal triggers

1. **SSVI residuals > 5 vol points on the long-dated put wing on > 25% of dates.** Operationally: "long-dated put wing" = grid points with `k ≤ −0.20` AND `T ≥ 180/365` per [ADR 0004](0004_pca_grid.md) — i.e., this trigger uses the same nodes as the production grid, making it self-contained and observable directly from the per-date diagnostics dataframe. If this trigger fires, switch primary surface to eSSVI (`ρ_t` per maturity) and re-derive calendar conditions. The OSS survey found no clean implementation; this is a build-it escalation.
2. **Zeliade QE outer loop fails to converge on > 5% of slices** with default multi-start. Open question #1 in [research/svi_notes.md §8](../../research/svi_notes.md) becomes load-bearing; add basin-hopping or differential evolution to the inner stack, with auto-trigger on multi-start variance ([research/oss_survey.md §3 anti-pattern on DE-as-toggle](../../research/oss_survey.md)).
3. **Vogt-smile-class butterfly arbitrage detected in raw-SVI fits on > 5% of slices** after Zeliade QE. Indicates the post-fit `g(k)` check needs to become an in-fit hard penalty (OIPD soft-penalty-with-analytical-gradient pattern) rather than a diagnostic.
4. **Downstream consumer changes to Dupire local vol or PDE pricing.** Dupire requires `∂_T w` and `∂²_{kk} w` well-conditioned everywhere; even mild calendar arb in stacked raw slices is unusable. SSVI remains fine, but the test bar tightens (every slice's `g(k)` must hold strictly, not weakly — [research/no_arb_notes.md §7](../../research/no_arb_notes.md)).
