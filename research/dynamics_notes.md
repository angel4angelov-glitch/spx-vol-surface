# R03 — Surface Dynamics & PCA: Working Notes

> Source task: [tasks/R03.md](../tasks/R03.md). Companion to [research/svi_notes.md](svi_notes.md) (R01) and [research/no_arb_notes.md](no_arb_notes.md) (R02). These notes feed ADRs on PCA methodology (R07).

**Reading frame.** Most of the "PCA on the vol surface" literature reports three clean factors — level, skew, curvature — explaining ≥95% of variance. The result is real but the *path to it* contains four decisions that, taken wrong, produce a number that looks identical and means nothing: (i) what is differenced, (ii) what grid the surface lives on, (iii) what window the covariance is estimated over, (iv) what "factor" is supposed to mean physically. The point of these notes is to internalize those decisions, not to memorize the answer.

---

## 1. What Cont & da Fonseca (2002) Actually Do

The paper is *Dynamics of implied volatility surfaces* (Quantitative Finance 2, 45–60). The pipeline, stripped:

1. **Object.** A daily time series of fitted implied-vol surfaces `σ_t(m, τ)`, where `m` is moneyness (they use log-moneyness `log(K/F_t(τ))`) and `τ` is time-to-maturity. Surfaces are observed/fitted on a *fixed* grid in `(m, τ)` each day so they can be stacked across `t`. They use FTSE 100 and S&P 500 index options.

2. **Transformation.** They work with **log-implied-volatility**, `X_t(m, τ) = log σ_t(m, τ)`. Two reasons (only one is stated in the paper, both matter):
   - Log keeps the modelled object on the positive real line under any reconstruction (you can add a Gaussian shock to `log σ` and still get a positive `σ`).
   - Log changes are roughly homoscedastic — `Δ log σ` has a more stable variance across vol regimes than `Δ σ`, which scales with `σ` itself.

3. **Differencing.** PCA is done on **daily log-differences** `Δ X_t = X_t − X_{t−1}`, *not* on levels. This is the single most important choice in the paper and the one most often skipped in practice (see §2).

4. **Eigendecomposition.** Vectorize the surface (flatten the grid to length `N = |grid_m| × |grid_τ|`), build the sample covariance `Σ̂` of `Δ X_t ∈ ℝ^N` over the chosen window, eigendecompose `Σ̂ = V Λ V^⊤`. Each column of `V` is a "loading surface" once reshaped back to `(m, τ)`.

5. **Reporting.** They look at the top eigenvectors' shape on the grid, compute fraction of variance explained, and (importantly) test how stable the loadings are over sub-periods. They also fit a multi-factor diffusion to the PC scores for simulation — that's the "dynamics" half of the paper, less central to our PCA-replication purpose.

**Grid concretely:** they use a finite mesh — order of a dozen moneyness levels and a half-dozen maturities. Sparse enough that the eigendecomposition is trivial; dense enough that loading shapes are visible.

**What they do *not* do.** They do *not*:
- Run PCA on levels of `σ` (would give a spurious dominant factor, see §2).
- Use absolute strike `K` as a grid axis (would conflate spot drift with surface dynamics).
- Use total variance `w = σ² τ` as the modelled object — that's a different design choice (Gatheral's SSVI surface, R01), useful for static fitting but not what C–dF use for dynamics.

---

## 2. Why Differencing Matters — From First Principles

The "spurious level factor" claim deserves derivation, not assertion.

**Setup.** Let `X_t ∈ ℝ^N` be a vectorized log-IV surface, `N` grid points. Suppose, for the sake of argument, that the surface evolves as a multivariate random walk:

```
X_t = X_{t-1} + ε_t,    ε_t ~ N(0, Σ_ε)
```

The *innovation* covariance `Σ_ε` is the object that has physical meaning — it tells us how the surface moves day-to-day. Its top eigenvector is the "real" PC1.

**What PCA on levels computes instead.** Sample covariance of the *level* series `X_t` over a window of length `T`:

```
Σ̂_X = (1/T) Σ_t (X_t − X̄)(X_t − X̄)^⊤
```

For a random walk over horizon `T`, `Var(X_t) ≈ t · Σ_ε`, so the sample covariance of levels behaves like `O(T) · Σ_ε` (dominated by the cumulative drift) *plus* a much larger common-mode component because every grid point inherits the same cumulated noise.

Concretely: if `ε_t = a · u + ξ_t`, with `a` a scalar Gaussian and `u = (1,1,…,1)^⊤ / √N` a flat unit vector (a "common level shock"), then `X_t − X_0 = (Σ_{s≤t} a_s) u + (Σ_{s≤t} ξ_s)`. The variance of the common-mode coefficient grows like `T`, while the idiosyncratic component's variance also grows like `T` but is spread across `N` directions. Sample covariance is rank-dominated by the common direction `u` with eigenvalue `O(T)`, against `N−1` smaller eigenvalues each `O(T/N)`. **Conclusion: PC1 of levels is approximately the flat vector `u`, with variance share ≈ `O(N/(N+const))` → 1 as `T` grows.**

That is the "spurious 95%+ level factor": it is not a statement about the surface — it is a statement about the integrated common-mode drift of any non-stationary multivariate series with positively correlated innovations. The level factor exists in any non-stationary positively-correlated series; the number "95%" is essentially a function of how long your sample is and how non-stationary the series is.

**Why differencing fixes it.** Take `ΔX_t = X_t − X_{t−1} = ε_t`. Now you are computing the sample covariance of the innovations directly. The eigenstructure of `Σ̂_{ΔX}` converges to `Σ_ε` as `T → ∞`. The level factor disappears unless it is actually present in the innovations — which, empirically on log-IV, it is, but it now sits at ~80% not 99%, and PC2 and PC3 are visible above the noise.

**Empirical confirmation (from the literature).** PCA on `σ` levels typically reports PC1 ≥ 95% (and the result is treated as suspicious by anyone who has seen this before); PCA on `Δ log σ` reports PC1 ≈ 80–90%, PC2 ≈ 5–10%, PC3 ≈ 2–5% — the textbook Cont–da Fonseca pattern.

**Tests for non-stationarity.** Before doing PCA, run an Augmented Dickey-Fuller test on each grid point's `σ` (or `log σ`) time series. On daily SPX IV, you will fail to reject the unit root at most grid points over a 5-year sample. That is the empirical fingerprint that mandates differencing.

**Practical caveat.** Log-differences vs differences of `σ`: both work, log-differences are preferred because of homoscedasticity (above). Some papers use total-variance differences `Δw = Δ(σ² τ)`, fine but less common; the choice should be documented in the ADR.

---

## 3. The Three Factors — Loading Shapes, Not Labels

The literature names PC1 = *level*, PC2 = *skew*, PC3 = *curvature/term-structure*. **These are interpretations of the loading shapes after the fact, not assumptions before it.** The anti-pattern in the task spec exists because students cite the labels as if they are guaranteed. They aren't. Verify by plotting.

What "verify" means: take the loading vector `v_k ∈ ℝ^N`, reshape to the `(m, τ)` grid, plot as a heatmap or surface. Check the shape.

**Typical observations on SPX log-IV differences (Cont–da Fonseca-style decomposition):**

| PC | Typical loading shape on (log-moneyness `m`, maturity `τ`) | Interpretation | Sanity check |
|---|---|---|---|
| PC1 | Approximately *flat* across both `m` and `τ`, all loadings positive (or all negative — sign is arbitrary). Mild attenuation in long maturities. | "Level": a parallel shift in log-IV across the whole surface. | Score time series should be highly correlated with `Δ log VIX` (see §6). |
| PC2 | *Monotonic* — either monotone in `m` (the "skew" factor: positive on OTM puts, negative on OTM calls, roughly antisymmetric around `m=0`) or monotone in `τ` (a "term structure" factor: positive at short maturity, negative at long maturity, or vice versa). Which one comes out at PC2 depends on the sample. | "Skew" or "term slope" | The score time series should react sharply to risk-off events. |
| PC3 | *U-shape or hump* in one of the dimensions. Often a curvature in `m` (the "smile twist": large positive in OTM wings, negative ATM, i.e., a change in smile convexity). | "Curvature" / "convexity" | Lowest signal-to-noise; least stable across sub-periods. |

**Three traps in interpreting PCs:**

1. **Eigenvalue degeneracy.** If `λ_2 ≈ λ_3`, the individual PC2/PC3 directions are not well-identified — only the 2D subspace spanned by them is. Their "shapes" can rotate arbitrarily within that subspace. Sub-period stability tests must use subspace angles, not raw cosines, when eigenvalues are close.

2. **Sign flip ambiguity.** Eigenvectors are defined up to sign. Two sub-windows can produce "the same" loading with opposite signs. Always compare `|cos(v_w1, v_w2)|`, not `cos(v_w1, v_w2)`.

3. **Ordering swap.** PC2 and PC3 can swap rank between sub-periods if their eigenvalues are close. Track loadings by *shape similarity*, not by index — match a candidate loading to the closest historical loading by cosine, then check the variance share.

**Anti-pattern reminder (from task).** Reporting "PC1 = level, PC2 = skew, PC3 = curvature" without showing the actual loading surfaces is a junior tell. Always show the plot, label what you see, and note when it deviates from the canonical labels.

**A note on dimensionality.** The decomposition gives `N` PCs total. The "three factors" claim is that the top three account for ~90–95% of variance, not that there are only three. The tail (PC4+) typically captures grid-discretization noise and short-dated wing instability — diagnostic value, not modelling value.

---

## 4. Variance Explained — Numbers and Comparison

**Cont–da Fonseca (2002), FTSE 100 and S&P 500, daily 1998–2000, log-IV differences:**

- PC1 ≈ 80–90% (level)
- PC2 ≈ 5–10% (skew or term slope, depending on dataset)
- PC3 ≈ 2–5% (curvature)
- Top three combined: ≥ 95%

**Skiadopoulos, Hodges & Clewlow (1999) — *The Dynamics of the S&P 500 Implied Volatility Surface***, Review of Derivatives Research, S&P 500 futures options 1992–1995. Important: their methodology is *not* identical to Cont–da Fonseca.

- They apply PCA *separately for each maturity bucket* on the smile (cross-sectional in moneyness), rather than jointly on the full surface.
- Per-maturity smile decomposition: PC1 (parallel shift in smile) ≈ 60–80% depending on maturity bucket, PC2 (slope/skew change) ≈ 10–20%, PC3 (curvature change) ≈ 5–10%. PC1's share rises with maturity (long-dated smiles move more uniformly).
- They also report results on first differences, not levels, which is the methodological link to C–dF — but they got there first chronologically.

**Why the numbers differ between the two papers:**

1. **Dimensionality.** Joint surface (C–dF) has `N = |grid_m| × |grid_τ|` ≈ 50–100 grid points. Per-maturity smile (SHC) has `N = |grid_m|` ≈ 5–10. The joint decomposition has more directions of variation, so non-level factors get smaller variance shares in *absolute* terms but the level factor's dominance is similar in *relative* terms.

2. **Sample period.** SHC's 1992–1995 was a low-vol, post-LTCM-style-stress-free environment. C–dF's 1998–2000 included LTCM, Russia, dot-com volatility. Crisis periods steepen the skew and inflate PC2's share.

3. **Quote filtering and surface fitting.** Different parametric/non-parametric fits produce different smoothness — smoother fits squeeze noise into the top PCs, raising their explained share.

**Reference point for our project.** Targets for our own decomposition on SPX EOD 2019–2024 (per [PROJECT.md](../PROJECT.md) §5):

- PC1 ≈ 75–90% — anything ≥ 95% on `Δ log σ` would suggest grid pathologies or non-stationarity not fully removed
- PC1+PC2+PC3 ≈ 90–97%
- If PC1 < 70%, suspect that the surface fitter is injecting day-to-day fit noise that competes with the level signal — look at parameter stability of the underlying SVI fit before debugging PCA.

---

## 5. Grid Choice — Log-Moneyness vs Delta-Space

The grid is the coordinate system in which the surface lives. **PCA results are not invariant to the choice of grid.** This is undersold in most write-ups.

**Why this matters.** A grid point `(m₀, τ₀)` must point at the *same option* (in terms of risk content) across all days for the cross-day comparison to be meaningful. If on day `t` the point `m = 0` is ATM but on day `t'` it is well OTM (because spot moved relative to strike), then `σ_t(0, τ)` and `σ_{t'}(0, τ)` are not measuring the same thing.

**Three candidate grids:**

| Grid | What `m` means | Stationarity across vol regimes | Problem |
|---|---|---|---|
| **Absolute strike `K`** | A fixed strike. | Worst. Spot drifts → `K` of given moneyness changes. | Don't use. The level you'd track at "K = 4000" was deep ITM in 2020, ATM in 2024. PC1 just captures spot drift. |
| **Log-moneyness `m = log(K/F(τ))`** | Distance of strike from forward in log space. | Better. `m = 0` is always ATMF. But the *width* of the smile in `m`-space narrows with `√τ` and widens with `σ`. | In a high-vol regime, options at fixed `m` are at much smaller delta. The "wing" of the surface at `m = ±0.3` is at delta 5 in low vol but delta 20 in high vol — a fundamentally different liquidity bucket. |
| **Delta-space `m = Δ_BS(K, σ, τ)`** | Strike indexed by Black-Scholes delta (call delta, put delta, or "absolute delta"). | Best. `Δ = 0.25 put` is "about one vol-sigma OTM" regardless of `σ` and `τ`. | Self-referential: `Δ` depends on `σ`, so the grid coordinate co-moves with the surface. Need to use either (a) the surface's own ATM vol to convert, or (b) a fixed reference vol per date. |

**Why delta-space is more stationary across regimes (the substantive answer):**

The Black-Scholes delta of a call is `N(d_1)` with `d_1 = (m + σ²τ/2)/(σ√τ)`. For fixed delta `Δ₀`, the corresponding log-moneyness is `m = σ√τ · N⁻¹(Δ₀) − σ²τ/2`. So as `σ` rises, the strike at fixed delta moves *outward* in `m`-space. **The delta grid automatically tracks the natural width of the smile.**

Consequence: in delta space, the surface's *shape* (skew steepness in delta units, smile curvature in delta units) is much more comparable across regimes. PCA loadings computed in delta space are more stable across rolling windows because they aren't fighting a coordinate-system change between low-vol and high-vol periods.

**Cost of delta-space:** the conversion from `(m, τ, σ)` → `Δ` introduces a nonlinearity. The differencing step `Δ_t X = X_t − X_{t−1}` becomes ambiguous: at fixed `Δ`, the underlying `m` is different on `t` and `t−1`. You're now differencing two different *fitted* quantities on the surface. This is acceptable if the underlying fit is good (i.e., the surface is smooth enough that interpolation to a fixed delta is meaningful), but it amplifies fit noise.

**Recommendation for the project (to be ratified in R07 ADR).** Default grid: log-moneyness × time-to-maturity, because it's straightforward and the literature is dominated by it. Run delta-space as a **robustness check** in week 9. If PC loadings in delta space are materially more stable across the 2008/2020/2022 regimes than log-moneyness loadings, switch the primary grid and document why.

---

## 6. Robustness — Rolling Windows, Sub-Period Stability, Regime Sensitivity

This is where most PCA papers under-deliver and where a senior reader looks first.

### 6.1 Rolling-window stability — concrete procedure

```
Inputs:
  ΔX_t = log σ_t − log σ_{t−1}, vectorized over the (m, τ) grid, length N
  Total days T (need T ≥ 5 years ≈ 1260 days for two non-overlapping windows)
  Window size W (default: 504 trading days ≈ 2 years)
  Step S (default: 21 trading days ≈ monthly roll)

Algorithm:
  for each window w starting at day s = 0, S, 2S, …, T − W:
    1. Stack {ΔX_t : t ∈ [s, s+W]} into matrix M_w (W × N)
    2. Center each column of M_w
    3. Compute sample covariance Σ̂_w = M_w^⊤ M_w / (W − 1)
    4. Eigendecompose: Σ̂_w = V_w Λ_w V_w^⊤
    5. Store the top-3 eigenvectors V_w[:, :3] and eigenvalues λ_w[:3]
    6. Match sign and ordering of V_w[:, k] to V_0[:, k] using cosine similarity
       (resolves the sign-flip and rank-swap ambiguities from §3)

Stability metrics (compute pairwise across all windows w, w'):
  cos_k(w, w') = |⟨v_w^{(k)}, v_{w'}^{(k)}⟩|       for k = 1, 2, 3
  variance_share_k(w) = λ_w[k] / sum(λ_w)
  subspace_angle_{1:3}(w, w') = principal angles between span(V_w[:, :3])
                                                  and span(V_{w'}[:, :3])

Acceptance:
  median over pairs of cos_1 ≥ 0.95
  median over pairs of cos_2 ≥ 0.90 (looser, less signal)
  median over pairs of cos_3 ≥ 0.85 (loosest)
  subspace_angle ≤ 15° between any two non-crisis windows
  variance_share_1 within [0.70, 0.90] in any window
```

This is exactly the eval-harness acceptance criterion called out in [WORKFLOW.md](../WORKFLOW.md) §3 (Pick 1). Implement as `tests/test_pca_stability.py` once the dynamics module exists.

### 6.2 Regimes where the factor structure looks different

Two (and a third for completeness) where the canonical "level/skew/curvature with ~95% in PC1+2+3" breaks or shifts materially:

1. **2008–2009 Global Financial Crisis (Sep 2008 – Mar 2009).** Skew steepened dramatically (OTM put IVs spiked far more than ATM); term structure inverted (short-dated vol > long-dated). Expected effects on the decomposition:
   - PC2 (skew) variance share rises — could double to 10–15%.
   - PC1 loading shape develops a tilt — no longer flat — because long-dated didn't move as much as short-dated.
   - The "level/skew/curvature" labels still apply but the loading shapes deform.

2. **March 2020 COVID shock.** Compressed-time replay of 2008. VIX from ~14 to ~85 in three weeks. Term structure inverted within days. The classical PC structure is essentially unidentifiable in a 504-day window centered on March 2020 — a single 5σ-plus realization dominates the covariance. Rolling-window stability tests must explicitly handle this: either down-weight (winsorize) or report two regimes (pre- and post-shock).

3. **2022 macro-vol regime (Feb 2022 – end 2022).** Fed hiking + war in Ukraine. Persistent elevated VIX (mid-20s to low-30s) with steeper short-end and a different *curvature* structure than 2009 (more ATM volatility-of-volatility, less wing repricing). PC3 (curvature) becomes more important in this regime than in 2014–2019 quiet vol.

**Implication.** A PCA basis fit on 2014–2019 will not project cleanly onto 2022 surface dynamics. The robustness check (PROJECT.md §5 Week 9) — fit on years 1–4, project years 5 onto the same basis, check explained variance is preserved — will likely fail if the held-out period spans a regime shift. Failure mode here is *informative*, not a bug.

### 6.3 PC1 ↔ VIX relationship — what to expect and why

**Claim.** The PC1 *score time series* (i.e., the daily projection of `Δ log σ` onto `v^{(1)}`) is highly correlated with `Δ log VIX`. Correlation typically ≥ 0.9 on SPX data.

**Why.** VIX is by construction a model-free 30-day implied variance index, ≈ a weighted average of near-ATM SPX option IVs at ~30-day maturity. If PC1's loading is approximately flat across `(m, τ)` and all-positive, then the PC1 score is approximately the cross-grid average of `Δ log σ`. The 30-day ATM region is the highest-liquidity, highest-weight area of any reasonable grid, so:

```
PC1_score_t ≈ mean over (m, τ) of Δ log σ_t(m, τ)
            ≈ (with high weight on ATM ~30d) Δ log σ_t at the VIX region
            ≈ Δ log VIX_t
```

**Useful as a sanity check.** Compute `corr(PC1_score, Δ log VIX)` on the in-sample window. If this is below 0.85, suspect either (a) PC1 is not flat (loading deviates materially from constant), or (b) the grid puts too much weight on illiquid wings where IV moves are noise-dominated.

**Not the same as "PC1 = VIX".** PC1 is a *direction* in surface-change space; VIX is a number. The level of cumulative PC1 score is correlated with `log VIX`, but PC1 is a *rate of change* object. Stating "PC1 is VIX" elides this — common error.

### 6.4 Bootstrap CIs on loadings

For each window, resample days with replacement (`B = 500`), refit PCA, collect the empirical distribution of each loading. Report pointwise 5–95% bands on the loading surface plots. This catches the case where loadings are *on-average* canonical but *highly noisy*.

---

## 7. Simulation Angle — Cont & Vuletić (2023), Briefly

Reference: Cont & Vuletić (2023), *Simulation of arbitrage-free implied volatility surfaces*, arXiv:2208.07924.

**What they add over static PCA.** A generative model — neural SDE / signature-based — that produces *paths* of vol surfaces preserving:
- Static no-arb at every snapshot (butterfly + calendar, per Roper / Durrleman, see R02)
- Realistic distributional properties of `Δ log σ` (heavy tails, asymmetry, vol-of-vol clustering)
- Cross-grid correlation structure consistent with empirical data

**Why naïve PCA-driven Monte Carlo fails.** The natural simulator built on a 3-factor PCA decomposition is:
1. Sample PC scores `(z_1, z_2, z_3) ~ N(0, diag(λ_1, λ_2, λ_3))` (or a fitted multivariate-normal / AR(1)).
2. Reconstruct the surface change: `Δ X̂ = z_1 v^{(1)} + z_2 v^{(2)} + z_3 v^{(3)}`.
3. Add to previous surface: `X̂_{t+1} = X̂_t + Δ X̂`.
4. Exponentiate to get `σ̂`.

This generator violates no-arbitrage in three distinct ways:

1. **Calendar arbitrage.** PCA shocks need not preserve monotonicity of total variance in `τ`. A shock that lifts short-dated more than long-dated can drive `w(m, τ_1) > w(m, τ_2)` for `τ_1 < τ_2` — a calendar spread arbitrage. Roper (2010) and the Durrleman / Gatheral conditions are *nonlinear* constraints on the surface; PCA scores are linear combinations of fixed loadings and cannot enforce them.

2. **Butterfly arbitrage.** Same logic: convexity of call price in `K` requires `g(k) ≥ 0` (Durrleman, R02). A skew-amplifying shock (large `z_2` with negative sign convention) can locally violate this.

3. **Wing slope (Lee bounds).** Total variance must grow no faster than `|m|` at large `|m|` (Lee 2004). PCA reconstructions can push wings beyond the Lee bound, producing surfaces with characteristic-function explosion.

**Cont–Vuletić's response.** Enforce arb constraints as either (a) hard projection back onto the arb-free manifold after each step, (b) penalty in the training loss, or (c) a parameterization that is arb-free by construction (e.g., SSVI generator). They use neural networks trained on historical surface paths; the network *learns* the constraint by being penalized.

**Why this matters for this project.** Our PROJECT.md §5 Week 10 stress-test deliverable is exactly: shock PC1/PC2/PC3 by `±kσ`, reconstruct surface, re-check static arb. Per the above, **arb violations are expected** for moderate-to-large shocks. The deliverable is to (i) demonstrate the violation, (ii) measure how often / how badly it occurs, (iii) discuss mitigations. We do *not* need to build a neural-SDE generator; we need to honestly report PCA's limits.

---

## 8. The Big Limitation — Gaussian-Linear PCA vs Heavy-Tailed Asymmetric IV

(Explicit acceptance-criterion section.)

PCA, as a statistical procedure, is justified under a multivariate Gaussian model: it produces the optimal linear orthogonal decomposition under L2 loss, and the score distributions are Gaussian if and only if `ΔX` is Gaussian. The IV surface does not obey this.

**Three distributional facts about `Δ log σ` on SPX:**

1. **Heavy tails.** Daily `Δ log σ` at short maturities exhibits kurtosis ≈ 10–30 (Gaussian = 3). The wings of the empirical distribution have weight that a Gaussian assigns probability ≈ `10⁻⁶` or less. Practical implication: PCA-driven Monte Carlo with Gaussian scores will underestimate large vol-shock probabilities by orders of magnitude.

2. **Asymmetry / leverage.** `Δ log σ` is negatively correlated with `Δ log S`. Vol *jumps up* faster than it mean-reverts down — the empirical distribution of `Δ log σ` has positive skew (asymmetric to the upside) of ~0.5 to 1.5 depending on maturity. Symmetric Gaussian scores assign equal weight to "vol up by 20%" and "vol down by 20%" overnight. Empirically only the former happens.

3. **Vol-of-vol clustering / GARCH effects.** `|Δ log σ|` is autocorrelated; periods of calm vol-dynamics alternate with bursts of high vol-of-vol. PCA assumes i.i.d. innovations and so produces realizations with no clustering.

**Consequences for inference and use:**

- *Inference.* The principal components themselves are still defined (eigendecomposition of a covariance matrix is well-defined for any second-moment matrix). The *loadings* are still meaningful as the directions of largest L2 variance. What breaks is the **distributional interpretation of scores** and any **statistical test on loading stability that assumes Gaussianity** — these need bootstrap CIs (§6.4), not parametric ones.

- *Risk use.* PCA-driven VaR is biased low. To use PCA for risk, either (a) fit a fat-tailed distribution (Student-`t`, NIG, hyperbolic) to the PC scores, (b) use historical empirical scores (parametric bootstrap), or (c) move to a generative model (Cont–Vuletić).

- *Reporting.* When presenting PCA results, **must** include the limitation statement: "PCA captures the linear-Gaussian subspace of surface dynamics. Heavy tails, asymmetry, and vol-of-vol clustering are not represented and must be addressed by a separate non-Gaussian layer." Omitting this is a senior-reader red flag.

---

## 9. Confusion Worth Flagging Up-Front

(Anti-pattern reminder from the task spec.)

Two PCA decompositions live in different worlds and must not be conflated:

| Object | Decomposition | What PC1 means | Typical PC1 share |
|---|---|---|---|
| **Returns** `r_t = Δ log S_t` of a basket of stocks | PCA on the cross-section of returns | "Market factor" — the basket's beta direction | 30–60% (depending on basket diversity) |
| **Vol surface changes** `Δ log σ_t(m, τ)` of one underlying | PCA on the cross-grid of vol changes | "Level shift in vol" — a parallel up/down of the whole surface | 80–90% (much higher; surface is much more co-moving than a stock basket) |

These have nothing to do with each other beyond sharing the name "PCA". A skew shock in the *vol surface* PCA is not a "value vs growth" factor. The risk decomposition consumers (e.g., a VaR engine) treat them as two separate input layers.

---

## 10. Open Questions for R07 ADRs

Items I cannot decide unilaterally inside R03; ratify in R07 (Architecture Decision Records):

1. **Modelled object.** `log σ`, `σ`, or total variance `w = σ²τ`? Default recommendation: `log σ` (Cont–da Fonseca convention).
2. **Grid.** Log-moneyness × maturity primary; delta-space secondary (robustness). Grid dimensions: probably 9 moneyness × 6 maturities = 54 grid points for SPX EOD.
3. **Differencing scheme.** Log-differences default; total-variance differences as alternative. ADF test on each grid point to confirm stationarity post-differencing.
4. **Estimation window.** 504-day rolling (2 years); 21-day step.
5. **Stability metric.** Pairwise `|cos|` for top-3 PCs, subspace angle for top-3 subspace, bootstrap CIs on loadings.
6. **Stress-test scenarios.** PC1, PC2, PC3 ± {1σ, 2σ, 3σ}, single-factor and joint. Re-check static arb (Roper) post-shock and report violation rate per shock magnitude.
7. **Reporting tolerance.** PC1 variance share target 75–90%; flag anything outside as a fit / non-stationarity issue, not a finding.

---

## 11. Self-Quiz (per task spec)

Mandatory five before claiming acceptance:

1. **Why does PCA on levels give a spurious ~95% PC1?** Non-stationary positively-correlated multivariate series have covariance dominated by the cumulated common-mode drift. The top eigenvector of that covariance is approximately the flat vector; its variance share grows with sample length. The fact is about non-stationary integrated series, not about the surface.

2. **How do I test PC-loading stability across rolling 2-year windows?** §6.1 procedure: rolling-window PCA on `Δ log σ`, store top-3 eigenvectors per window with sign- and rank-matching to a reference window, compute pairwise `|cos|`, principal subspace angles, bootstrap CIs. Acceptance thresholds: 0.95 / 0.90 / 0.85 for PC1/2/3 cosine medians; ≤ 15° subspace angle between non-crisis windows.

3. **Two regimes where factor structure differs.** 2008–2009 GFC (skew steepens, PC2 share rises, PC1 loading tilts); March 2020 COVID (single shock dominates 504-day window, classical 3-factor structure unidentifiable without winsorizing). 2022 macro-vol regime is a strong third.

4. **PC1 ↔ VIX.** PC1 loading is approximately flat → PC1 score ≈ cross-grid average of `Δ log σ` ≈ `Δ log VIX_t` (with high weight on the ~30-day ATM region that VIX is built from). `corr(PC1_score, Δ log VIX) ≥ 0.85` is a sanity check on the decomposition.

5. **The PCA limitation.** PCA captures the linear-Gaussian subspace of dynamics in L2-optimal form. IV log-changes are heavy-tailed (kurtosis 10–30), asymmetric (vol-up much more frequent than vol-down jumps), and exhibit vol-of-vol clustering. Loadings remain meaningful; score distributions don't. Risk use requires a non-Gaussian layer (fat-tail fit on scores, empirical bootstrap, or a generative model á la Cont–Vuletić).

---

## 12. References (with quick notes)

- **Cont, R. & da Fonseca, J. (2002).** *Dynamics of implied volatility surfaces.* Quantitative Finance 2, 45–60. **The canonical paper.** Method template for everything in this file. Read sections 2 (data + grid), 3 (PCA on log-differences), 4 (factor interpretation), 6 (dynamic model for scores).

- **Skiadopoulos, G., Hodges, S. & Clewlow, L. (1999).** *The dynamics of the S&P 500 implied volatility surface.* Review of Derivatives Research 3, 263–282. Earlier, per-maturity smile PCA. Useful as a methodological comparison; do not adopt their per-maturity decomposition for the project (lower power than joint).

- **Cont, R. & Vuletić, M. (2023).** *Simulation of arbitrage-free implied volatility surfaces.* arXiv:2208.07924 / Mathematical Finance. Read abstract + intro + conclusion for the simulation angle; full paper if pushing into Week 10 stress generation.

- **Roper, M. (2010).** *Arbitrage free implied volatility surfaces.* arXiv:1004.3870. Static no-arb conditions; relevant here for §7 (PCA shocks violate them).

- **Lee, R. (2004).** *The moment formula for implied volatility at extreme strikes.* Math. Finance 14, 469–480. Wing-slope bounds; relevant in §7 for why PCA wing extrapolation can blow up.

(Cross-refs: R01 [svi_notes.md] for SSVI / fitting context, R02 [no_arb_notes.md] for the no-arb conditions PCA shocks can violate.)

---

*Status of these notes: working draft for R03. Update as ADRs in R07 nail down grid, differencing, and window choices. Numbers in §4 are textbook ranges; verify against our own SPX fit in Week 9.*
