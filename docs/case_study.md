# Case Study: SPX Vol Surface, No-Arb Diagnostics, and PCA Factor Decomposition

Walk-through of the methodology, results, and limitations of a single-operator SPX vol-surface pipeline. Built over ~3 weeks of evenings on OptionMetrics IvyDB US (via WRDS), 2023 to 2025.

---

## 1. The problem

Equity-index option markets quote thousands of strikes x tenors per day at non-uniform nodes. Downstream uses (hedging, scenarios, factor modelling, local-vol extraction) need a smooth arbitrage-free σ(k, T) on a regular grid. Five trade-offs make construction non-trivial:

1. **Fit form.** Raw SVI per slice ([Gatheral 2004](https://web.math.ku.dk/~rolf/Svend/svi.pdf)) is flexible but does not guarantee calendar-arbitrage absence when stacked. SSVI ([Gatheral and Jacquier 2014](https://arxiv.org/abs/1204.0646)) is arbitrage-free by construction (subject to a non-decreasing ATM term structure and a parameter bound). It underfits the long-dated SPX put wing.
2. **No-arbitrage.** Four static conditions: Lee wing bound, Theorem 4.1 calendar (sufficient), Theorem 4.2 butterfly (sufficient), Durrleman g(k) (necessary and sufficient). Mixing them naively confuses "the test fired" with "there is arbitrage."
3. **Data quality.** Short-dated options have wide bid-ask. Some days have insufficient fittable maturities. Parity regression drops thinly-traded expiries.
4. **Stationarity.** PCA on raw IV levels is misleading: IV is near-unit-root. Honest factor decomposition needs first-differencing.
5. **Reproducibility.** A portfolio piece needs to re-run end-to-end with auditable decisions, not as a fragile notebook.

The contribution is **engineering discipline and diagnostic instrumentation**, not a new model. SVI/SSVI calibration and Cont and da Fonseca PCA have been done thousands of times. Rarer is a portfolio-scale implementation with a documented decision trail, audited no-arb derivations, and explicit limitation surfacing.

---

## 2. Pipeline architecture

Seven stages. One ADR per architectural decision. One slice = one commit = one test suite.

```
L1. Ingest         OptionMetrics IvyDB US (WRDS) → raw chains parquet      ADR 0001, 0007
                                ↓
L2. Preprocess     Parity regression → forward F(T), discount D(T)         ADR 0002
                   Newton-Bracketing IV inversion, chain-quality gate      ADR 0008
                                ↓
L3. Calibrate      Per-slice raw SVI (Zeliade QE, diagnostic)              ADR 0003
                   SSVI power-law surface (production)
                                ↓
L4. No-arb         Lee | Thm 4.1 | Thm 4.2 | Durrleman g(k)                research/ssvi_no_arb_math.md
                   Trigger-2 fires when Durrleman fails
                                ↓
L5. Orchestrate    Per-date fail-soft orchestrator (idempotent cache)      ADR 0009
                   Aggregate parquet across 500 dates
                                ↓
L6. PCA            First-differenced log-IV on 18-cell area-weighted grid  ADR 0004, 0005, 0010
                   Filtered to 386 trigger_2_fired=False dates
                                ↓
L7. Analyse        Diagnostic plots, slice reports, case study             Slice J
```

Every per-date step persists a parquet artefact. The idempotency cache makes re-runs free. Single-machine serial; the 500-date H run took ~7 hours at 50 s/date mean.

---

## 3. Calibration: SVI per slice + SSVI surface

The split is the load-bearing design decision, documented in [ADR 0003](adr/0003_fitting_strategy.md). **Per-slice raw SVI is diagnostic, SSVI is production.** Raw SVI gives the parametric-form upper bound on slice quality and supports no-arb test fixtures (Vogt-style butterfly counterexample). SSVI gives the calendar-arb-free production surface fed to PCA.

**Raw SVI** fits per slice via the [Zeliade quasi-explicit reduction (ZWP-0005)](https://www.zeliade.com/whitepapers/zwp-0005.pdf): 2-D outer search over `(m, σ)`, 3-D linearly-constrained convex QP inner loop over `(ã, d, c)` solved in closed form. Calibration enforces the loose Zeliade wing bound `b(1+|ρ|) ≤ 4`; the strict Lee bound `b(1+|ρ|) ≤ 2` is reported as a post-fit diagnostic. Multi-start is structured (heuristic plus Zeliade split-seeds plus JW perturbations), not brute differential evolution. A seed-quality guard (ADR 0003 §43) flags slices where calibrated `σ ≤ 1.02·σ_min` as `unreliable`. That is the σ-floor pathology surfaced in [§7](#7-what-went-right-and-what-is-known-to-be-limited).

**SSVI** uses the power-law shape `φ(θ) = η / (θ^γ · (1+θ)^(1−γ))` per Gatheral and Jacquier 2014 eq. 4.5. Three global parameters `(ρ, η, γ)` plus per-tenor ATM total variance `θ_T`. The `θ_T` term structure is seeded from per-slice raw SVI ATM values, then monotonised by isotonic regression (enforces Theorem 4.1's `∂_T θ_T ≥ 0`). The three globals fit by L-BFGS-B under unconstrained reparametrisation: tanh for ρ, softplus for η, sigmoid for γ.

The 2024-12-31 hero figure shows the SSVI fit at ρ = -0.617, η = 1.285, γ = 0.489. The body fits within bid-ask on all six tenors. The long-dated put wing is the known parametric-form limit.

![SSVI hero figure for 2024-12-31](figures/ssvi_hero_2024-12-31.png)

---

## 4. No-arbitrage diagnostics

Four conditions are checked at every snapshot:

| Test | Type | What it catches |
|---|---|---|
| **Lee 2004** asymptotic | Sufficient (necessary direction) | Wing slope `\|w_k(k)/k\| → 2β` as `\|k\| → ∞`, `β ∈ [0, 2]`. SSVI gives this in closed form. |
| **Theorem 4.1** (Gatheral and Jacquier) | Sufficient | Calendar arbitrage absence when `θ_T` non-decreasing and `η(1+\|ρ\|) ≤ 2`. |
| **Theorem 4.2** | Sufficient | Butterfly arbitrage absence under two parameter inequalities. |
| **Durrleman g(k) ≥ 0** | **Necessary and sufficient** | Butterfly arbitrage iff `g(k) := (1 − k·w_k/(2w))² − (w_k/2)²·(1/w + 1/4) + w_kk/2 ≥ 0` for all k. |

The asymmetric implication: **Theorem 4.2 PASS ⇒ Durrleman MUST PASS** (else implementation bug). **Theorem 4.2 FAIL is uninformative**: only Durrleman settles actual arb status. The pipeline encodes the asymmetry explicitly. Trigger-2 fires when Durrleman `min g(k) < 0`. Trigger-2 dates are flagged in the aggregate parquet and excluded from PCA per [ADR 0009 §5 item 4](adr/0009_h_production_run.md).

The no-arb math note ([`research/ssvi_no_arb_math.md`](../research/ssvi_no_arb_math.md)) is the rare-engineering callout. Every analytical derivative (`w_k`, `w_kk`, Lee asymptotes `β_R`, `β_L`, Theorem 4.2 quantities `(F, G, η_eff)`, Durrleman `g(k)`) was derived on paper from the SSVI closed form. Audited twice. Cross-checked against finite-differences at 1e-6 / 1e-4 tolerance. **Predicted values for the 2024-12-31 calibration matched the live numbers to four significant figures.** Paper-and-code parity is standard in production quant, rare for a portfolio project. Audit round one caught a γ-vs-θ arithmetic error that would have silently introduced 15-35% drift on calibration predictions.

![No-arb diagnostics for 2024-12-31](figures/no_arb_2024-12-31.png)

Per-date no-arb summary for 2024-12-31: w(k) and w_kk(k) per tenor, Durrleman g(k) bounded away from zero on every tenor, Lee bounds satisfied at every wing.

---

## 5. Multi-date orchestration plus chain-quality gate

Three properties matter at scale:

- **Fail-soft.** A per-date exception (calibration failure, no-arb assertion, missing data) is caught, recorded with reason and duration, and does not stop the batch. The aggregate parquet has a `success` row per attempted date.
- **Idempotent.** Per-date artefacts (`ssvi_params.parquet`, `surface_grid.parquet`, `result.json`) gate re-execution. Re-runs of completed dates are no-ops; resume after interruption is free.
- **Pre-flight gate.** [ADR 0008](adr/0008_chain_quality_gate.md) rejects days with fewer than 5 fittable expiries. Catches the failure mode where parity regression drops 53 of 54 expiries and the surviving slice fits cleanly but is meaningless. Rejected dates are retained as audit records.

The 500-date H run: ~7 hours wall-clock, 50 s/date mean (p95 = 177 s, p99 = 373 s). One date gate-rejected (WRDS-only-1-expiry day); 500 fits succeeded. The aggregate parquet keys on `(date, tenor_days)`.

![Aggregate diagnostics across the H window](figures/aggregate_2023-09-01_2025-08-29.png)

The plot above is the 6-panel time-series plus heatmap diagnostics across the 500-date H window: SSVI parameter trajectories `(ρ, η, γ)`, no-arb metric heatmaps over `(date, tenor)`, trigger-2 fire incidence, and the θ-term-structure heatmap. This diagnostic surface is the substrate Slice I PCA consumes.

---

## 6. PCA factor decomposition

PCA runs on first-differenced log-IV per [ADR 0005](adr/0005_differencing_stationarity.md) (raw levels are near-unit-root and confound the level component with smile dynamics). The grid is the 18-cell sub-grid per the [ADR 0004 amendment](adr/0004_pca_grid.md) of 2026-05-16. The original 54-cell grid is unrealisable on the H window: 730d is empty, 365d has ≤ 9% coverage. The 95%-per-cell-coverage threshold yields:

```
sub-grid = {(k, T) : k ∈ {-0.30, -0.20, -0.10, 0, +0.05, +0.10, +0.15},
                     T ∈ {30, 60, 90, 180} days}
         = 18 cells (asymmetric: not every (k, T) combination clears 95 %)
```

After filtering 114 trigger-2 dates from the 500-date H aggregate ([ADR 0010 §5](adr/0010_pca_inputs.md)), 386 dates remain. The balanced panel drops a further 32 dates, leaving **354 dates yielding 353 first-differences** as the PCA panel. Area weights are k-axis half-step on the realised 7-strike sub-axis (sum = 0.45 = `k_max - k_min`). T-axis is unweighted.

The eigenspectrum (verification-loop pass-2 confirmed: eigh vs SVD agreement to 6.57e-18 on eigenvalues, 2.07e-10 on absolute loadings):

| Component | Eigenvalue | EVR | Cumulative EVR | Interpretation |
|---:|---:|---:|---:|---|
| PC1 | 6.787e-02 | **84.64 %** | 84.64 % | **Level** (sign_ratio = 1.000, all cells loaded same sign) |
| PC2 | 7.495e-03 | **9.35 %**  | **93.99 %** | **Term** (`corr_T = -0.55`, front-month vs long-dated) |
| PC3 | 3.933e-03 | 4.91 % | 98.89 % | **Skew** (`corr_k = -0.948`, put-side vs call-side) |
| PC4 | 4.261e-04 | 0.53 % | 99.42 % | Term (secondary) |
| PC5 | 2.078e-04 | 0.26 % | 99.68 % | Mixed |

**K = 2 is selected** per [ADR 0010 §4](adr/0010_pca_inputs.md): smallest K such that cumulative EVR ≥ 90%, capped at 5. PC1+PC2 reach 94.0%, no cap pressure.

![PCA summary](figures/pca_summary.png)

### The PC2/PC3 inversion vs Cont and da Fonseca

The canonical [Cont and da Fonseca (2002)](https://www.tandfonline.com/doi/abs/10.1088/1469-7688/2/1/304) decomposition of SPX vol-surface increments orders the factors **Level / Skew / Term** (PC1 / PC2 / PC3). Our decomposition orders them **Level / Term / Skew**: PC2 carries the term-structure factor at 9.3% EVR, PC3 carries the skew factor at 4.9%. **This is the most interesting finding in the slice and is not buried.** Two plausible drivers fit, both empirically grounded:

1. **Calm-vol H window.** 2023-09 to 2025-08 is a structurally calm regime for SPX. The trigger-2 filter further removes the worst sub-stretches (22.8% fire rate, see §7). In calm regimes, skew variation is muted: long-skew covariance shrinks relative to term-spread covariance because the term structure responds visibly to Fed-cycle expectations whereas skew is anchored by structural put demand. Cont and da Fonseca's reference window (2000 to 2003) spanned the dot-com unwind and Iraq-war run-up, where skew variation was extreme.
2. **Sub-grid asymmetry.** The realised 18-cell sub-grid is 7 strikes x 4 tenors, but only the 90d row carries the full 7-strike width. Other tenors are 3 to 4 strikes wide. The effective term-structure cross-section is broader than the moneyness cross-section at most tenors, and the covariance structure naturally allocates more variance to term-direction motion. Dropping the 730d/365d anchor (which would normally load heaviest on the canonical Skew factor) reinforces this.

The inversion is a **documented limitation of the H window**, not a defect in the decomposition. A falsifiable hypothesis for follow-up: re-running on a window crossing a regime break (2018 to 2025, including the 2020-Q1 sell-off) should restore the canonical Level / Skew / Term ordering. [ADR 0010 RT-3](adr/0010_pca_inputs.md) names this as a reversal trigger.

---

## 7. What went right and what is known to be limited

### Right

- **Numerical cross-check at machine precision.** PCA was implemented twice (eigh on the cell-cell weighted covariance plus SVD on the centred difference matrix). Eigenvalues agree to 6.57e-18, absolute loadings to 2.07e-10. Both paths hit the floating-point floor.
- **Math-note prediction parity at four sig figs.** The no-arb math note's analytical predictions for the 2024-12-31 calibration matched live numerics to four significant figures across `w_k`, `w_kk`, Lee `β`, and Durrleman `g`. Paper-and-code agreement, distinct from "code is internally consistent."
- **ADR discipline plus reversal triggers.** Ten ADRs ([0001 to 0010](adr/)), each with consequences, get/forgo/must-handle, and named reversal triggers. ADR 0001 (Databento) is superseded by ADR 0007 (WRDS) with cross-references, not silent deletion. ADR 0004 was amended in-slice when the original 54-cell grid proved unrealisable on the H window.
- **1,289 passing tests under pre-commit.** Ruff plus mypy plus pytest on every commit, no SKIPped hooks. Acceptance evaluations sit behind the `acceptance` marker and run separately.
- **Project-wide visual style.** [`src/volsurface/viz/style.py`](../src/volsurface/viz/style.py) defines one matplotlib stylesheet (typography, palette, grid, axis treatment) consumed by every figure. Small thing, visible to anyone who has seen what mismatched fonts look like across 6 figures in the same write-up.

### Limited

- **Long-dated put wing residual.** SSVI underfits the SPX long-dated put wing by ~2-3x the per-slice raw SVI residual. Documented in [ADR 0003](adr/0003_fitting_strategy.md). Reversal-trigger path: eSSVI (ρ per maturity, Corbetta and Cohort 2022) if the long-window residual exceeds 5 vol points on > 25% of dates.
- **22.8% σ-floor exclusion in calm-vol regime.** Trigger-2 fired on 114 of 500 H-window dates. Mechanism per [`research/2024-06-28_investigation.md`](../research/2024-06-28_investigation.md): on calm-vol days, multiple short-tenor slices peg `σ → σ_min` in the Zeliade QE inner solve; the SSVI seed builder substitutes interpolated `θ_T`; on long contiguous unreliable blocks, interpolation gives flat-θ extrapolation with no SSVI optimum. **98.2% of trigger-2 fires co-occur with at least one σ-floor `unreliable` flag** (112/114 dates). The mechanism is correctly diagnosed; the rate is wider than the pre-H 5-15% prediction. ADR 0009 §5 names this a documented limitation, not an escalation.
- **Sub-grid restriction.** PCA runs on 18 cells, not 54, because 730d and 365d coverage is too thin on this window. The full 54-cell grid is reachable on a longer history (1996 to present available via IvyDB).
- **Single-asset scope.** SPX equity-index only. No single-name, no FX, no rates. The [FX-extension note](fx_extension.md) sketches what would change.

---

## 8. Where this could go next

- **Stress scenarios on factor shocks.** PC1/PC2/PC3 perturbations with post-shock no-arb re-check. SSVI-as-baseline means any post-shock arb violation attributes cleanly to the shock, not baseline pathology.
- **eSSVI escalation if a longer-window re-run pushes trigger-2 above 25%.** Named in [ADR 0003 RT-1](adr/0003_fitting_strategy.md). Corbetta and Cohort 2022 gives the per-maturity ρ_t variant.
- **Multi-start hardening to reduce σ-floor exclusion.** The 2024-06-28 investigation §4 sketches a log-linear/power-law θ extrapolation from the last two reliable tenors. Follow-up slice, not blocking.
- **FX extension.** Delta-strike quoting, premium-adjusted delta conventions, Vanna-Volga overlay on the SSVI smile body. Sketched in [`docs/fx_extension.md`](fx_extension.md). The engineering scaffold (ADRs, fail-soft, audited math) carries over verbatim.

---

## 9. References

### Academic

- Gatheral, J. (2004). *A parsimonious arbitrage-free implied volatility parameterization with application to the valuation of volatility derivatives.* Presentation, Global Derivatives and Risk Management.
- Gatheral, J., and Jacquier, A. (2014). *Arbitrage-free SVI volatility surfaces.* Quantitative Finance, 14(1), 59-71.
- Lee, R. W. (2004). *The moment formula for implied volatility at extreme strikes.* Mathematical Finance, 14(3), 469-480.
- Cont, R., and da Fonseca, J. (2002). *Dynamics of implied volatility surfaces.* Quantitative Finance, 2(1), 45-60.
- Zeliade Systems. (2009). *Quasi-explicit calibration of Gatheral's SVI model.* Zeliade White Paper ZWP-0005.
- Corbetta, J., and Cohort, P. (2022). *eSSVI: An extension of SSVI for arbitrage-free surface calibration.*
- Durrleman, V. (2010). *From implied to spot volatilities.* Finance and Stochastics, 14(2), 157-177.

### Project ADRs

| ADR | Decision |
|---|---|
| [0001](adr/0001_data_source.md) | Data source: Databento (original) |
| [0002](adr/0002_forward_discount.md) | Forward and discount via put-call parity regression |
| [0003](adr/0003_fitting_strategy.md) | Per-slice raw SVI (diagnostic) plus SSVI (production) |
| [0004](adr/0004_pca_grid.md) | PCA grid and area-weighting; amended in-slice for the H window |
| [0005](adr/0005_differencing_stationarity.md) | First-differencing for PCA stationarity |
| [0006](adr/0006_weighting_scheme.md) | Loss weighting: vega / spread / Huber comparison |
| [0007](adr/0007_data_source_revisited.md) | Data source revisited: WRDS supersedes Databento |
| [0008](adr/0008_chain_quality_gate.md) | Pre-flight chain-quality gate (MIN_FITTED_MATURITIES = 5) |
| [0009](adr/0009_h_production_run.md) | 500-date H production run plus escalation thresholds |
| [0010](adr/0010_pca_inputs.md) | PCA input matrix selection and excluded-date policy |
