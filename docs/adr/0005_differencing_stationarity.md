# ADR 0005 — Differencing & Stationarity for PCA

## Status
Accepted on 2026-05-11.

## Context

PCA on a non-stationary multivariate series produces a **spurious dominant factor**: the top eigenvector → the flat vector, the variance share → 1 with sample length, the "result" is integrated common-mode drift, not surface dynamics ([research/dynamics_notes.md §2 derivation](../../research/dynamics_notes.md), [PROJECT.md §6 anti-pattern #8](../../PROJECT.md)). Remedy: PCA the **innovations**.

Two follow-on questions:
1. **What innovation?** `Δσ`, `Δ log σ`, or `Δw` where `w := σ²·T`?
2. **What about calendar gaps and listed-expiry churn?**

## Options Considered

| Object | Pro | Con |
|---|---|---|
| (a) `Δσ` | Direct, interpretable in vol points | Heteroscedastic in vol regime: `Var(Δσ) ∝ σ²` |
| (b) `Δ log σ` | Homoscedastic across vol regimes; the [Cont–da Fonseca (2002)](../../research/dynamics_notes.md) convention; `exp(·)` reconstruction is positivity-preserving | Not in the no-arb-native object space — stress reconstruction needs `Δ log σ → log σ → σ → w → checker`, three composed nonlinearities before any no-arb statement |
| (c) `Δw` | **`w` is the native object for no-arb** ([research/no_arb_notes.md §0 "Why w not σ"](../../research/no_arb_notes.md)). Calendar = `∂w/∂T ≥ 0`; Durrleman `g(k)` and Lee bounds live in `w`. Stress reconstruction feeds the arb checker directly. | Can go negative under shock (needs clipping). **Heteroscedastic across maturities**: `w(30d) ≈ 0.003`, `w(2y) ≈ 0.10` — ~30× ratio; raw `Var(Δw)` ratio ~200×, so long-dated points dominate any unstandardised covariance. |

R03 default is (b); the R07 brief recommends (c). The brutal-honest read: the choice is partly downstream-driven. Here the load-bearing use is **PC-shock reconstruction with a static no-arb re-check** ([PROJECT.md §5 week 10](../../PROJECT.md), [research/dynamics_notes.md §7](../../research/dynamics_notes.md)). That use is `w`-native.

## Decision

**Differenced object: `Δw_t(k, T) := w_t(k, T) − w_{t−1}(k, T)`** on the fixed [ADR 0004](0004_pca_grid.md) grid, evaluated by SSVI ([ADR 0003](0003_fitting_strategy.md)). **PCA performed on the correlation matrix (= covariance of per-grid-point standardised `Δw / sd_grid_point`), not the raw covariance.**

### Why the correlation matrix is primary (not secondary)
Because raw `Var(Δw)` differs by ~200× across maturities, PC1 of the raw covariance is structurally biased toward long-dated points — and a "PC1 shock" reconstructed for stress then over-stresses 2y and under-stresses 30d, which is not what "PC1 = parallel surface shift" is supposed to mean. The correlation matrix gives every grid point equal *a priori* voice; loadings are then directly comparable across `(k, T)`. Reconstruction multiplies the standardised loadings back by `sd_grid_point` per axis, recovering `w`-units for the arb checker with no extra nonlinearity.

A parallel run on the raw covariance is logged for "natural units" reporting and explicitly compared in week 9 (see §audit below); if PC1 shapes diverge by > 45° between the two, that is a finding for the write-up.

### Specification

1. **Object.** `w_t(k, T) := σ̂_t(k, T)² · T`. Vectorised to length `N = 54`.
2. **Differencing.** `Δw_t = w_t − w_{t−1}` over **adjacent NYSE trading days**. Non-trading days dropped. Friday → Monday is one diff.
3. **Holiday treatment.** Drop, not interpolate. Mon→Wed after a Tuesday holiday is one diff. **Do not annualise the gap-step.** Justification: a √3 rescale on 3-day gaps would amplify weekend noise into shocks during e.g. March 2020 weekends; the alternative (per-step time-scaling) silently mixes calendar mechanics into a "surface move." We accept the small heteroscedasticity in gap-length and instead log `gap_days_t` per diff so any week-10 anomaly can be conditioned on it.
4. **Listed-expiry churn.** PCA grid is in *fixed tenor*, not listed expiry — so monthly/weekly listing churn affects SSVI fit *inputs* but never PCA outputs. No regridding ever needed.
5. **Standardisation.** For each grid point, compute `sd_grid_point := sample SD of Δw_t(k, T)` over the full sample; standardise `Δw_t → Δw_t / sd_grid_point`. PCA = eigendecomposition of the resulting `N × N` correlation matrix.
6. **Stationarity verification.** ADF test on each grid point's `w_t` (expect: fail to reject unit root on most) and on `Δw_t` (expect: reject on essentially all 54). Recorded as one-shot diagnostic; see Reversal Trigger 1.
7. **Reconstruction guard for stress** ([PROJECT.md §5 week 10](../../PROJECT.md)). For `ŵ = w + Σ_k z_k · sd_grid_point · v^(k)`, **clip to `ŵ ≥ ε := 1e−6`** at every grid point before `σ̂ = √(ŵ/T)`. **Log the clip rate.** If > 5% of grid points clip on a routine ±1σ shock, annotate as "outside linear-PCA regime" per [research/dynamics_notes.md §7 + §8](../../research/dynamics_notes.md).
8. **Audit run vs literature.** A *one-time* parallel run on `Δ log σ` (Cont–da Fonseca object) is archived in week 9. **Self-governing thresholds**: if PC1 variance share differs by > 10pp OR PC2/PC3 loading rotation > 45° OR cosine of PC1 loadings < 0.85 between `Δw` (correlation) and `Δ log σ` (covariance), the audit fires Reversal Trigger 3 and the discrepancy is a section in the write-up.

### Why `w` (not `log σ`)
- **Arb-native.** Every condition in [research/no_arb_notes.md §2–§4](../../research/no_arb_notes.md) is in `w`. Stress → arb-check is one composition; under `Δ log σ` it is three plus a translation note — precisely where week-10 review questions hide.
- **Term-structure additivity.** `w` is approximately linear in `T` ([Gatheral–Jacquier 2014 calendar-arb statement](../../research/svi_notes.md)). PCA captures the empirically additive dynamics.
- **SSVI-native.** SSVI's parameter space *is* `w`-space; loadings can be projected onto `(∂w/∂ρ, ∂w/∂η, ∂w/∂γ)` for a future factor-to-parameter diagnostic with no conversion.

### What this ADR does *not* fix
- Window length, rolling step, stability metrics — operational ([research/dynamics_notes.md §6.1](../../research/dynamics_notes.md): 504-day window, 21-day step, cosine-matching).
- Number of PCs retained. Empirical (target top 3).

## Consequences

### We get
- Innovations in the no-arb-native object, with cross-maturity heteroscedasticity handled architecturally (correlation matrix), not by reporting.
- A one-step path from PC-factor shock to a Roper / Durrleman / Lee re-check. [PROJECT.md §7 deliverable #5](../../PROJECT.md) becomes a single composition.
- A built-in failure detector for "PCA can't represent this regime" (the clip rate).
- A self-governing honesty check via the `Δ log σ` audit (point 8), with concrete thresholds rather than vague "compare loadings."

### We forgo
- "Natural units" interpretation of PC eigenvalue variance shares — the correlation matrix's eigenvalues sum to `N = 54`, not to total surface variance. We report both (raw covariance and correlation) so a senior reader can see the consequence directly.
- Direct comparability with Cont & da Fonseca's PC1 share (80–90% on `Δ log σ`). The audit run (point 8) provides the bridge.

### We must handle
- NYSE calendar plumbing (`pandas_market_calendars`; already required by [PROJECT.md §4](../../PROJECT.md)).
- Negative-`w` clip on reconstruction. Implement, test, log.
- Two parallel PCA outputs per window (correlation primary, covariance secondary). Marginal cost is one extra `eigh` call.

## Reversal triggers

1. **ADF on `Δw_t` fails to reject unit root on > 2 of 54 grid points.** Five would be a systemic failure; two is the marginal-but-investigate threshold (per the brutal-review tightening). Suggests insufficient differencing (residual trend); try `Δ²w` or move to `Δ log σ`.
2. **Clip rate during PC-shock stress > 5% on routine ±1σ shocks.** Linear-PCA broken at our modelled tail. Switch to `Δ log σ` (positivity-preserving reconstruction) or escalate to a generative model ([Cont & Vuletić 2023](../../research/dynamics_notes.md)).
3. **`Δ log σ` audit fires** (any of: variance share gap > 10pp, PC1 loading cosine < 0.85, PC2/PC3 rotation > 45°). The discrepancy is itself a finding — section in the write-up, then re-evaluate the default.
4. **A downstream consumer requires positivity-preserving innovations** (e.g. a risk system ingesting `Δ log σ`). Move to `Δ log σ` and accept the arb-recheck conversion overhead.
