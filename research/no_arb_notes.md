# Static No-Arbitrage Conditions on an IV Surface — Notes

> Output of **tasks/R02.md**. Source papers: Carr & Madan (2005), Roper (2010, arXiv:1004.3870), Durrleman (2010), Lee (2004).
> No code in this file — only definitions, conditions, and unit-test sketches.

---

## 0. Notation (fix once, use everywhere)

| Symbol | Meaning |
|---|---|
| `T` | Time to expiry (years). `T > 0`. |
| `K` | Strike. `K > 0`. |
| `F(T)` | Forward to expiry `T` (parity-implied — **not** spot · e^{rT} unless dividends are zero). |
| `D(T)` | Discount factor to `T`. |
| `C(K, T)`, `P(K, T)` | Market (or model) European call / put prices. |
| `k` | Log-moneyness, `k := log(K / F(T))`. Sign: `k > 0` = OTM call. |
| `σ(k, T)` | Implied volatility surface in log-moneyness coordinates. |
| `w(k, T)` | Total implied variance, `w(k, T) := σ(k, T)² · T`. The natural variable for no-arb. |
| `w'`, `w''` | `∂w/∂k`, `∂²w/∂k²` at fixed `T`. |
| `Φ` | Standard normal CDF. |
| `d_±` | Black-Scholes terms in log-moneyness, `d_± := -k/√w ± √w/2`. |
| `q(K, T)` | Risk-neutral density of `S_T` (per unit `K`). |
| `p(k, T)` | Risk-neutral density in log-moneyness (per unit `k`). |

**Why `w` not `σ`**: the no-arb conditions are linear or quadratic in `w` but ugly in `σ`. Anyone stating them in `σ` is making future-you's life harder.

---

## 1. The Three Arbitrages, Defined Precisely

### 1.1 Calendar arbitrage

**Price form.** Define the **forward-normalised call** `c(k, T) := C(K, T) / ( D(T) · F(T) )` evaluated at `K = F(T) · e^k`. Then for `0 < T₁ < T₂` and the *same* `k`:

```
   c(k, T₂)   ≥   c(k, T₁),

   i.e.   C(K₂, T₂) / ( D(T₂)·F(T₂) )   ≥   C(K₁, T₁) / ( D(T₁)·F(T₁) ),

   with   K_i = F(T_i) · e^k.
```

Forward-normalised call prices are non-decreasing in maturity at fixed log-moneyness. This is the *correct* statement. Naïvely demanding `C(K, T₂) ≥ C(K, T₁)` at fixed `K` is **wrong** when dividends, rates, or the forward change between the two expiries.

**Total-variance form.** Equivalently, for the surface to be calendar-arbitrage-free:

```
   ∂w(k, T) / ∂T   ≥   0     for every k, for every T > 0.
```

Total implied variance is non-decreasing in `T` at fixed log-moneyness. This is the form you actually test against.

**Why these are equivalent**: `c(k, T)` written in Black form depends on `T` only through `w(k, T)` (the volatility-dependent piece). `c` is monotone-increasing in `w` (Black vega > 0), so `c` is non-decreasing in `T` ⇔ `w` is non-decreasing in `T`.

**Sharp version**: per-slice fits with raw SVI on each `T_i` independently almost always violate this somewhere — usually in the wings where data is thin. SSVI is constructed to satisfy it.

### 1.2 Butterfly arbitrage

A long butterfly `(C(K-h) - 2·C(K) + C(K+h))/h²` must have non-negative price for every strike triple. In the continuous-strike limit:

```
   ∂² C(K, T) / ∂K²   ≥   0     for every K > 0, for every T > 0.
```

Equivalently, the risk-neutral density `q(K, T) = e^{rT} · ∂²C/∂K² ≥ 0`. Negative density = pure arbitrage (sell the butterfly, collect money, lay off the payoff which is ≥ 0).

**On the IV surface**: butterfly arb is **not** a condition on `σ` directly. It is a condition on `w(k, T)` plus its first two `k`-derivatives. The clean condition is Durrleman's `g(k) ≥ 0` — see §3.

### 1.3 Put-call parity violation

```
   C(K, T) - P(K, T)   =   D(T) · ( F(T) - K )     for every K, T.
```

If broken at *any* strike, that strike pair is arbitrageable directly (long the cheap synthetic forward, short the dear one). In practice 95%+ of "parity violations" detected on raw quotes are **data errors**, not real arb: stale prints, wrong dividend assumption, mismatched timestamps, wide bid-asks. The parity test is therefore primarily a **data-quality filter**, not a market-inefficiency hunt.

**Testable form** for noisy quotes:

```
   | (C_mid(K, T) - P_mid(K, T)) - D(T) · (F̂(T) - K) |   ≤   τ(K, T)
```

where `F̂(T)` is the parity-implied forward (regressed from the same chain) and `τ(K, T)` is a tolerance derived from bid-ask half-spreads (see §6).

---

## 2. Roper's Necessary Conditions on the Surface

Roper (2010) gives a clean characterization. A function `w: ℝ × (0, ∞) → ℝ` is the total implied variance of some martingale `(S_t)` with `S_0 = F(0)` iff:

**(R1) Positivity.** `w(k, T) > 0` for all `k ∈ ℝ`, `T > 0`.

**(R2) Monotonicity in T (calendar).** For each `k`, `T ↦ w(k, T)` is non-decreasing. (= §1.1.)

**(R3) Butterfly via Durrleman.** For each `T > 0`, the function `k ↦ w(k, T)` is twice differentiable and Durrleman's `g(·, T) ≥ 0` everywhere. (= §1.2 / §3.)

**(R4) Boundary at T → 0+.** `lim_{T → 0+} w(k, T) = 0` for every `k ≠ 0` (so the limit is a Dirac at `k = 0`, i.e. `S_0`).

**(R5) Large-strike behaviour (Lee).** For each `T`, the wing slopes are bounded: `lim sup_{k → ±∞} w(k, T) / |k| ≤ 2`. (See §4.)

**(R6) Right-continuity / measurability.** Mild regularity; in practice satisfied by any smooth parametric form.

(R1)–(R5) are the *load-bearing* conditions. The literature sometimes spells them differently — Carr & Madan (2005) state slightly weaker *sufficient* conditions in price space; Roper sharpens them to necessary-and-sufficient in IV space.

**Necessary vs sufficient note**: (R1)–(R6) together are sufficient for the existence of a non-negative martingale measure consistent with the surface. Any single one failing is necessary-and-sufficient for an arbitrage of the corresponding type.

---

## 3. Durrleman's `g(k)` — The Butterfly Test

Fix one slice (fix `T`). Drop the `T` argument; write `w(k) := w(k, T)`.

**The formula** (single line, exactly as in Gatheral–Jacquier 2014 Lemma 2.2; equivalent to Durrleman 2010 eq. 2.4):

```
   g(k)  =  ( 1  -  k · w'(k) / ( 2 · w(k) ) )²
           -  ( w'(k) )² / 4 · ( 1 / w(k)  +  1 / 4 )
           +  w''(k) / 2.
```

Three additive terms, with signs as written: a non-negative square, a non-positive slope penalty, and a curvature term whose sign follows `w''`.

**Each term, what it does:**

| Term | Sign | Reads as |
|---|---|---|
| `( 1 - k·w' / (2w) )²` | ≥ 0 always (it's a square) | A reparameterisation Jacobian from `K`-space to `k`-space. Equal to 1 at `k = 0` if `w'(0) = 0`. Encodes how much the density gets squeezed/stretched by the change of variables. |
| `- ( w' )² / 4 · ( 1/w + 1/4 )` | ≤ 0 always | The "penalty for steep skew". Note the `1/w` singularity: at short maturities `w → 0`, even a moderate `w'` is amplified — this is *why butterfly arb is most often detected at the front month*. |
| `+ w'' / 2` | sign of curvature | Convexity helps (`w'' > 0` → smile, density mass concentrated → fine). Concavity (`w'' < 0`, a frown) directly subtracts from `g`. SVI's "wings concave at the top" failure mode lives here. |

**Why `g ≥ 0` ⇔ butterfly-arb-free.** The risk-neutral density in log-moneyness factors:

```
   p(k)   =   g(k) · ( 2π · w(k) )^(-1/2) · exp( - d_-(k)² / 2 ),

   with  d_-(k) = -k / √w(k) - √w(k) / 2.
```

The Gaussian and `1/√(2π w)` factors are strictly positive. Hence `p(k) ≥ 0` iff `g(k) ≥ 0` — `g` is the only factor in the density that can change sign (Durrleman 2010).

**Edge cases / numerical traps**:
- Near `w = 0` (very short expiry or no skew at ATM with tiny `T`): the `1/w` blows up. Implementations that compute `g` naïvely will return NaN. Test on `T = 1 day` carefully.
- Far in the wings (`|k|` large): `w` grows roughly linearly (Lee), so `k·w'/(2w)` tends to a constant. Term-1 stays `O(1)`. The dangerous term is `w''/2` going through zero in a non-convex region.
- `g(k)` is **slice-local**. A surface can be butterfly-free on each slice and *still* be calendar-arb-laden across slices. Check both.

**Failure-mode mnemonic for raw SVI**:

```
   SVI:   w(k) = a + b · ( ρ · (k - m) + √( (k - m)² + s² ) ).
   Wing slope at right:  w'(k) → b · (1 + ρ).
   Wing slope at left:   w'(k) → b · (1 - ρ).
```

When `b · (1 + ρ)` gets close to `2` (Lee's bound, §4), `w'` is large in the wing, the `-w'²·(1/w + 1/4) / 4` term dominates, and `g(k)` dives negative. This is the textbook butterfly-arb-in-the-right-wing failure that motivates **SSVI** (where parameter constraints are baked in).

---

## 4. Lee's Wing-Slope Bounds

Lee's moment formula (2004) gives the **asymptotic** behaviour of `w(k, T)` as `|k| → ∞` for any arbitrage-free surface arising from a martingale with some finite positive moments.

Define the asymptotic wing slopes:

```
   β_R(T)  :=  lim sup_{ k → +∞ }  w(k, T) / k          (right wing,  k > 0 → OTM call)

   β_L(T)  :=  lim sup_{ k → -∞ }  w(k, T) / |k|        (left wing,   k < 0 → OTM put)
```

**Necessary condition** (Lee):

```
   0   ≤   β_R(T)   ≤   2,
   0   ≤   β_L(T)   ≤   2.
```

Tighter version: if the underlying has finite `p`-th moment with `p` = sup{ p ≥ 0 : E[S_T^{1+p}] < ∞ }, then

```
   β_R   =   ψ(p)         where   ψ(x)  :=  2  -  4 · ( √(x² + x)  -  x ).
```

`ψ` is decreasing in `x`, `ψ(0) = 2`, `ψ(∞) = 0`. Same formula on the left with the negative-moment exponent.

**Operational read**:
- `β_R = 2` ⇔ no finite moments above 1 (a fat right tail — log-normal-like).
- `β_R = 0` ⇔ all moments finite (Gaussian-like).
- `β_R > 2` ⇔ butterfly arb in the right wing (density not normalisable).

For **raw SVI** with parameters `(a, b, ρ, m, s)` on a single slice, written for *total variance* `w(k) = a + b · ( ρ·(k − m) + √( (k − m)² + s² ) )`:

```
   w(k) / k   →   b · ( 1 + ρ )   as k → +∞,         so   β_R = b · ( 1 + ρ ),

   w(k) / |k| →   b · ( 1 − ρ )   as k → −∞,         so   β_L = b · ( 1 − ρ ).
```

Lee's bound therefore reads `b · (1 ± ρ) ≤ 2` *as a per-slice constraint*. This is **the** standard SVI calibration constraint. Many published SVI implementations check it and silently clip; whether your calibrator clips or rejects is an ADR-level decision (see R07).

---

## 5. Implementation Translation — Unit Test Sketches

Each test is described in prose. No code. Each is meant to be runnable as a single `pytest` function operating on a generic `Surface` object with methods `.iv(k, T)`, `.w(k, T)`, `.w_k(k, T)`, `.w_kk(k, T)`, `.w_T(k, T)` (or finite-difference fallbacks).

### Test 1 — Calendar arbitrage detection (synthetic)

**Construct**: two flat IV slices, `σ(·, T₁) = 0.30` at `T₁ = 0.25` and `σ(·, T₂) = 0.15` at `T₂ = 0.50`. Then

```
   w(k, T₁) = 0.30² · 0.25 = 0.0225,
   w(k, T₂) = 0.15² · 0.50 = 0.01125,           so w(T₂) < w(T₁) for every k.
```

**Assert**: `is_calendar_arb_free(surface)` returns `False`, with the violating `(k, T)` set covering *every* `k` (since `w` is constant in `k` on each slice).

**Expected detection**: every `k`, at the interval `[T₁, T₂]`. Numerically, `∂w/∂T ≈ (0.01125 − 0.0225) / 0.25 ≈ −0.045`, well below any sane tolerance.

### Test 2 — Butterfly arbitrage detection via `g(k) < 0`

**Construct**: a single SVI slice with deliberately-bad parameters. Take `(a, b, ρ, m, s) = (0.04, 0.8, -0.9, 0.0, 0.05)` with `T = 0.10`.

This gives a steep right-side decline (left wing fat because `ρ < 0`) and tiny `s`, which produces a sharp ATM kink. Compute `g(k)` analytically using the SVI formula for `w'`, `w''`. Expect `g(k*) < 0` for some `k* ≈ m ± small`.

**Assert**: `is_butterfly_arb_free(slice)` returns `False`. The reported `k*` lies in `[-0.05, 0.05]`.

**Expected detection**: `g(k*) ≈ -0.001` (order of magnitude, not exact).

### Test 3 — Put-call parity violation (data-error simulation)

**Construct**: a synthetic chain at `T = 0.5`, `F = 100`, `D = 0.98`, strikes `K ∈ {80, 90, 100, 110, 120}`. Compute true `C, P` from a Black-Scholes call/put with `σ = 0.2`. Then **corrupt one quote**: replace `C(K = 100)` with `C(K = 100) · 1.02` (a 2% data error).

**Assert**: `parity_residuals(chain)` flags `K = 100` with residual > 3 × bid-ask half-spread (where the spread is, say, 0.5% of mid). The other four strikes pass.

**Expected detection**: exactly one strike, at `K = 100`.

### Test 4 — Lee wing-slope violation (the most common SVI failure)

**Construct**: a raw SVI slice with `(a, b, ρ, m, s) = (0.01, 1.5, 0.4, 0.0, 0.1)`, `T = 1.0`. Then `b·(1 + ρ) = 1.5·1.4 = 2.1 > 2`. The right wing slope of `w/k` tends to `2.1` — violating Lee.

**Assert**: `is_lee_compliant(slice)` returns `False`, with the offending wing reported as "right".

**Expected detection**: estimated `β_R ≈ 2.1` (within numerical error of evaluating `w(k)/k` at `k = 5` or so).

### Test 5 — Negative control: a clean surface passes all checks

**Construct**: an SSVI surface `w(k, θ) = (θ/2) · ( 1 + ρ·φ(θ)·k + √( (φ(θ)·k + ρ)² + 1 − ρ² ) )` (Gatheral–Jacquier 2014; exact form in R01 notes) with `θ(T)` monotone non-decreasing (e.g., from a Heston-fit curve), `ρ = −0.7`, and a Heston-like `φ`. SSVI is calendar-arb-free iff `θ` is non-decreasing in `T`, and butterfly-arb-free if for every `θ > 0`:

```
   θ · φ(θ) · ( 1 + |ρ| )   <   4         (Gatheral–Jacquier 2014, Lemma 4.1),
   θ · φ(θ)² · ( 1 + |ρ| )  ≤   4.
```

Choose `φ` so both hold across the calibration `θ`-range.

**Assert**: all of `is_calendar_arb_free`, `is_butterfly_arb_free` (slice by slice), `is_lee_compliant`, `parity_residuals < tol` return clean. **No false positives.**

This is the most important test — most arb-checker implementations are silently triggering on clean surfaces because of finite-difference noise (see §6).

### Test 6 — Boundary: arb at exactly zero `g(k) = 0`

**Construct**: a surface engineered so that `g(k*) = 0` at exactly one point (a tangency, density touches zero). This corresponds to a *weak* no-arb surface (see §7).

**Assert**: `is_strict_butterfly_arb_free` returns `False`, but `is_weak_butterfly_arb_free` returns `True`. Tolerance-sensitive: test must operate at `tol = 1e-10`, or it will flap.

---

## 6. Numerical-Precision Considerations & Recommended Tolerances

The tolerance question matters more than people admit. The wrong tolerance turns a useful checker into either (a) a paranoid alarm that fires on clean data, or (b) a rubber-stamp that misses real violations.

### 6.1 Sources of numerical error

1. **Finite-difference derivatives**: if `w'`, `w''` are computed via central differences with step `h`, the error in `w''` is `O(h²) + O(ε / h²)` where `ε ≈ 1e-16` is machine epsilon. Optimum step `h* ≈ ε^(1/4) ≈ 1e-4`, with residual error `≈ 1e-8`.
2. **Bid-ask spread noise**: IV uncertainty per quote is roughly `σ_spread ≈ (bid-ask)/(2·vega)`. For SPX this is typically `0.5–1.5 vol points = 5e-3 to 1.5e-2` on σ.
3. **Vega-weighted residual scale**: `w = σ²·T`. At `σ = 0.2`, `T = 0.5`: `w ≈ 0.02`. Relative noise of `1%` on `σ` → relative noise of `2%` on `w` → `4e-4` absolute. Derivatives `w''` are at a *different* scale — typically `O(0.1)` for SPX skew, so `1%` relative noise on `w''` is `1e-3` absolute.
4. **Order of magnitude of `g(k)`**: for typical SPX skew, `g(k)` is `O(0.5 – 2.0)` ATM and dives to `O(0.05 – 0.2)` in the wings *before* it goes negative on a bad fit. Numerical zero is therefore at `1e-8` for analytic derivatives, `1e-4 – 1e-3` for finite-difference / from-data.

### 6.2 Recommended tolerances (justified, not pulled from thin air)

| Test | Scale of quantity | Strict tol (analytic) | Practical tol (FD / from data) | Rationale |
|---|---|---|---|---|
| Calendar: `∂w/∂T` | `O(0.04)` | `−1e-10` | `−1e-6` | One-sided: flag only if `∂w/∂T < tol`. FD step `h = 1d / 1y` introduces `O(1e-6)` noise. |
| Butterfly: `g(k)` | `O(0.5)` to `O(0.1)` | `−1e-8` | `−1e-4` | Practical tol matches FD error in `w''`. Stricter than this flags fit noise, not arb. |
| Lee: `β_R, β_L` | `O(1)` (capped at 2) | `>= 2 + 1e-8` | `>= 2 + 1e-3` | Estimate at `k = 5` (far wing). Estimator variance is `O(1e-3)` from data. |
| Parity: `|C - P - D·(F − K)| / D` | `O(F - K)` scaled by half-spread | `1e-10` | `3 · (half_spread_C + half_spread_P)` | 3-σ on the joint quote noise. |

**One-line rule**: report violations only when they exceed the **larger** of (analytic-strict-tol) and (3 × the standard error of your numerical estimator).

### 6.3 Logging vs failing

In production fitting, do not *throw* on every `g(k) < 0`. Instead:
- **Severity 1 (info)**: `g(k) < 1e-4` (close to the noise floor). Log, don't reject.
- **Severity 2 (warn)**: `g(k) < -1e-4`. Slice fit is suspect; investigate but continue.
- **Severity 3 (fail)**: `g(k) < -1e-2`. Reject this calibration; SVI fit has blown up in a wing.

Same tiering for calendar and Lee. Parity at severity-3 is always a data-rejection trigger.

---

## 7. Strict vs Weak No-Arbitrage

**Strict no-arbitrage**: all inequalities hold *strictly*:
```
   g(k) > 0   for all k,        ∂w/∂T > 0   for all (k, T),        β_R, β_L < 2.
```

The risk-neutral density is *strictly positive everywhere*. The forward calendar is *strictly increasing*. The wing growth is *strictly sub-linear* at the Lee bound. The surface is well-conditioned for interpolation and supports a unique, smooth local-volatility surface (via Dupire).

**Weak no-arbitrage**: inequalities hold non-strictly:
```
   g(k) ≥ 0,                     ∂w/∂T ≥ 0,                          β_R, β_L ≤ 2.
```

The risk-neutral density may *touch zero* on a set (e.g., a discrete-jump model has atoms; the density distributionally vanishes between atoms). Calendar can be *flat* over an interval (e.g., a zero-vol period). Wing slope can *saturate* at 2 (the log-normal limit).

**Why both matter for this project**:

- **Calibration target**: aim for *strict* no-arb. A surface that is only weakly no-arb is acceptable in theory but pathological for downstream use — Dupire local vol diverges where the density touches zero; option-pricing PDE solvers misbehave; the SVI calibrator hits ill-conditioned Jacobians.
- **Test design**: write *two* tests per condition — `is_weak_arb_free(tol=−ε)` (= passes when `g ≥ −ε`) and `is_strict_arb_free(tol=+ε)` (= passes when `g ≥ +ε`). The first guards against real arbitrage; the second guards against numerical fragility.
- **Practical answer to the canonical question**: a butterfly with `g(k*) = 0` at one point is a *limiting* arb-free surface. You cannot trade it (the would-be arb payoff is identically zero), but you also cannot use it for stress-testing because perturbations push you over the edge. Treat it as **weakly** arb-free, but reject it from your production calibration set.

---

## 8. Carr–Madan (2005), in one paragraph

Carr & Madan derive *sufficient* conditions on the call-price function for no static arb, directly in price space (no IV inversion):
1. `C(K, T)` is non-negative, non-increasing, convex in `K` (= butterfly).
2. `C(K, T)` is non-decreasing in `T` after forward-rescaling (= calendar).
3. Boundary: `C(0, T) = F(T)·D(T)`, `C(K, T) → 0` as `K → ∞`.
Roper later showed these are *necessary and sufficient* and translated them to IV space, giving the `w`-formulation used everywhere in this note. **Use Carr–Madan when you want to test price quotes directly**; use Roper / Durrleman / Lee when you have a parametric surface.

---

## 9. Quick-Reference Cheat Sheet

| Want to detect | Test | Where | Tol (strict) | Tol (practical) |
|---|---|---|---|---|
| Calendar arb | `∂w/∂T < 0` | every `(k, T)` interval | `−1e-10` | `−1e-6` |
| Butterfly arb | `g(k) < 0` | every `k` on every slice | `−1e-8` | `−1e-4` |
| Lee violation | `w(k)/|k| > 2` as `|k| → ∞` | each slice | `2 + 1e-8` | `2 + 1e-3` |
| Parity break | `|C − P − D(F−K)| > τ` | per `(K, T)` quote pair | `1e-10` | `3·spread` |

---

## 10. Self-test (the §R02 acceptance question)

> *"What's the difference between strict and weak no-arb in this context?"*

Strict = all inequalities hold with `>`, density strictly positive, calendar strictly increasing, wings strictly sub-Lee. Required for a well-conditioned surface usable for Dupire local-vol, scenario stressing, and stable PCA. Weak = same inequalities with `≥`, density may touch zero, calendar may flatten — a mathematically valid martingale measure exists, but the surface is numerically fragile. **Calibrate to strict; accept weak surfaces only with explicit flag, never silently.**

---

## References (touched)

- Carr, P., Madan, D. (2005). *A note on sufficient conditions for no arbitrage.* Finance Research Letters 2(3), 125–130.
- Roper, M. (2010). *Arbitrage free implied volatility surfaces.* arXiv:1004.3870.
- Durrleman, V. (2010). *From implied to spot volatilities.* Finance and Stochastics 14, 157–177. (The `g(k)` derivation lives here; cleanly re-stated in Gatheral–Jacquier 2014, Lemma 2.2.)
- Lee, R. (2004). *The moment formula for implied volatility at extreme strikes.* Mathematical Finance 14(3), 469–480.
- Gatheral, J., Jacquier, A. (2014). *Arbitrage-free SVI volatility surfaces.* Quantitative Finance 14(1), 59–71. (For the SSVI sufficient conditions referenced in Tests 4–5.)
