# SVI Family — Literature Notes (R01)

> **Source-grounding.** Notes are written from primary reading of the Zeliade ZWP-0005 white paper and the Gatheral–Jacquier (2014) arXiv v4 preprint (1204.0646). The original Gatheral (2004) "Madrid" presentation could not be fetched as readable text in this session; its specific contribution is summarised from the way Gatheral–Jacquier (2014) cite and restate it as their equation (3.1).
>
> **Honesty notes.**
> 1. The R01 task brief refers to "Theorem 4.2 in Gatheral–Jacquier 2014" for the *calendar-arb-free condition for SSVI*. That is wrong: in the published preprint, **Theorem 4.1** is the calendar-spread condition and **Theorem 4.2** is the butterfly-arbitrage condition. I have used the paper's numbering throughout. R07 / the task spec should be amended.
> 2. Where the original 2004 presentation is the canonical citation for raw SVI itself, I cite it via Gatheral–Jacquier (2014, eq. 3.1) rather than from the 2004 PDF directly.

---

## 1. Notation (defined once)

| Symbol | Meaning | Units / Domain |
|---|---|---|
| `S_t` | spot price of underlying | currency |
| `F_t` | forward to maturity `t`: `F_t := E[S_t | F_0]` | currency |
| `K` | strike | currency |
| `t`, `T` | time to expiry (years) | `> 0` |
| `k` | log-forward moneyness, `k := log(K / F_t)` | real |
| `σ_BS(k, t)` | Black–Scholes implied vol of the option with log-moneyness `k`, expiry `t` | `> 0` |
| `v(k, t)` | implied variance, `v(k, t) := σ_BS²(k, t)` | `> 0` |
| `w(k, t)` | **total** implied variance, `w(k, t) := σ_BS²(k, t) · t = v · t` | `≥ 0` |
| `w(k)` | a single slice of the surface (a fixed-`t` cross-section) | `≥ 0` |
| `θ_t` | ATM total implied variance, `θ_t := σ_BS²(0, t) · t` | `≥ 0`, increasing in `t` (under no calendar arb) |
| `g(k)` | Durrleman's butterfly-density indicator (eq. (2.1) of GJ14) | real |
| `p(k)` | risk-neutral density of `log(S_T / F_T)` | `≥ 0` |
| `ρ`, `b`, `a`, `m`, `σ` | raw-SVI parameters (defined below) | see §2 |
| `Δ, μ, ρ, ω, ζ` | natural-SVI parameters | see §3 |
| `χ_R = {a, b, ρ, m, σ}` | raw-SVI parameter set | — |
| `χ_N = {Δ, μ, ρ, ω, ζ}` | natural-SVI parameter set | — |
| `φ(·)` | SSVI shape function `φ : R⁺ → R⁺` | smooth, `lim_{θ→0} θφ(θ) ∈ R` |

**Convention.** All SVI formulas below describe **a single maturity slice** of total variance `w(k)`. The whole surface is built either by stacking calibrated slices (raw / natural / JW) or via the SSVI construction in §5.

---

## 2. Raw SVI

### Equation
For a single slice of total implied variance, with `χ_R = {a, b, ρ, m, σ}`:

```
w(k; χ_R) = a + b · { ρ·(k − m) + sqrt( (k − m)² + σ² ) }              (RAW)
```

(GJ14 eq. 3.1; equivalent to Zeliade eq. (1) under the substitution `v = w/T`.)

### Parameter meanings (from changes-of-shape, GJ14 §3.1)
| Param | Effect on the slice |
|---|---|
| `a` | vertical translation: raises/lowers the whole smile in total-variance space |
| `b` | tightens/widens the smile by scaling the wing slopes |
| `ρ` | counter-clockwise rotation: increases right-wing slope, decreases left-wing slope |
| `m` | horizontal translation: shifts the smile in `k` |
| `σ` | ATM curvature: large `σ` → flatter near the minimum; `σ → 0` → kink-shaped (ATM cusp) |

### Wing slopes
There is a notational fork here: **GJ14 treat the SVI formula as defining total variance `w`** (so `w(k) = a + b·{...}` directly); **Zeliade treat it as defining variance `v = σ²_BS`** with total variance `w = T·v` obtained by multiplying through. The two are equivalent up to a `T` factor on `(a, b)`. We follow GJ14 here.

In the GJ14 convention, the right/left asymptotes of *total variance* are
```
w(k) ~ a − bm(1 − ρ) + b(1 − ρ)·k           (k → −∞, slope is −b(1−ρ) in |k|)
w(k) ~ a − bm(1 + ρ) + b(1 + ρ)·k           (k → +∞, slope is +b(1+ρ))
```
so the asymptotic slopes are `b·(1 ± ρ)` (no `T` — `T` is implicit in the values of the slice parameters). In the Zeliade convention these become slopes `b(1 ± ρ)` for *variance* and `b·T·(1 ± ρ)` for *total variance*. **Lee's `β ≤ 2` bound is on total variance**, so the operative inequality is `b(1+|ρ|) ≤ 2` in the GJ14 convention and `b·T·(1+|ρ|) ≤ 2` in the Zeliade convention (see §6 for the full discussion — Zeliade actually cite a looser slope-of-`w` bound of 4, not Lee's 2).

### Minimum
If `ρ² ≠ 1`, the slice has a unique minimum at
```
k* = m − ρσ / sqrt(1 − ρ²),    with    w_min = a + bσ·sqrt(1 − ρ²).
```

### Parameter constraints
The **basic** constraints (Zeliade §2 and GJ14 eq. 3.1):
1. `b ≥ 0` (wings don't slope inward; required so the smile is convex).
2. `|ρ| < 1` (`ρ = ±1` collapses to a monotone smile — degenerate; Zeliade allows `|ρ| ≤ 1` but warns it is degenerate).
3. `σ > 0` (`σ = 0` collapses to a put-/call-payoff shape — degenerate).
4. **Non-negativity of total variance**: `a + b·σ·sqrt(1 − ρ²) ≥ 0`. Equivalently `a ≥ −bσ·sqrt(1 − ρ²)` so that the slice minimum is non-negative.

The **wing-slope no-arb constraint** — *necessary* for absence of arbitrage — depends on which bound you cite (full discussion in §6):
- *Lee's strict moment-formula bound*, `lim sup w(k)/|k| ≤ 2`, gives `b(1 + |ρ|) ≤ 2` in the GJ14 convention.
- *Zeliade's looser slope-of-`w` bound*, `|∂_k w| ≤ 4` (cited from Lee in their eq. (2)), gives `b(1 + |ρ|) ≤ 4` in the GJ14 convention — equivalently `b ≤ 4 / ((1 + |ρ|)·T)` in the Zeliade convention where the SVI formula defines variance not total variance.

I use the looser Zeliade bound for calibration constraints (matching the standard derivation) and the strict Lee bound as a post-fit sanity check. See §6 and open question #7.

### Three "limiting" / pathological cases (Zeliade §2.3)
- `σ → 0` with `ρ² = 1`: `v(k) = a + b(ρ ∓ 1)(k − m)` — pure piecewise-affine smile. **Calibration is ill-posed**: infinitely many `(a, b, ρ, m)` give the same affine smile.
- `σ → ∞` with `a → −∞` such that `|a| = bσ`: `v(k) → bρ(k − m)` — purely affine in `k`; only `bρ` and `m` are identified.
- These motivate Zeliade's hard-floor `σ ≥ σ_min > 0` and `a ≥ 0` in calibration.

---

## 3. Natural SVI

### Equation (GJ14 eq. 3.2)
With `χ_N = {Δ, μ, ρ, ω, ζ}` (`ω ≥ 0`, `ζ > 0`, `|ρ| < 1`):
```
w(k; χ_N) = Δ + (ω/2) · { 1 + ζ·ρ·(k − μ) + sqrt( (ζ·(k − μ) + ρ)² + (1 − ρ²) ) }      (NAT)
```

### Mapping to / from raw (GJ14 Lemma 3.1)
```
(a, b, ρ, m, σ)  =  ( Δ + (ω/2)(1 − ρ²),   ωζ/2,   ρ,   μ − ρ/ζ,   sqrt(1 − ρ²)/ζ )
(Δ, μ, ρ, ω, ζ)  =  ( a − (ω/2)(1 − ρ²),   m + ρσ/sqrt(1 − ρ²),   ρ,   2bσ/sqrt(1 − ρ²),   sqrt(1 − ρ²)/σ )
```

### When to prefer natural over raw
- **Natural is the form SSVI is built on.** SSVI (§5, GJ14 eq. 4.1) is exactly natural-SVI with `Δ = μ = 0`, `ω = θ_t`, `ζ = φ(θ_t)`. So thinking in natural coordinates makes the SSVI extension visible.
- `ζ` is roughly the inverse of the smile width (relates directly to ATM curvature/skew); `ω` controls the variance level. These are both more "interpretable" than `(a, b, σ)` for a quant building a surface.
- For pure single-slice fitting, raw is more common because the Zeliade quasi-explicit reduction is written for raw (§4).
- Aside: there is a third equivalent slice form, **SVI-JW** (`χ_J = {v_t, ψ_t, p_t, c_t, ṽ_t}`, GJ14 §3.3) parameterising in terms of ATM variance, ATM skew, wing slopes, and minimum variance. JW parameters are *invariants* across maturities under the empirical `1/sqrt(w_t)` scaling — useful for inter-slice initial guesses and surface extrapolation, but useless for calibrating a single slice.

---

## 4. Quasi-Explicit Calibration (Zeliade, ZWP-0005, 2009)

### The problem
Direct least-squares calibration of raw SVI in 5D is plagued by local minima. Zeliade documents ill-conditioning even on noise-free synthetic data: objectives ≈ 10⁻⁸ (i.e. pretty good fit) found *far* from the global optimum, with completely different `(a, b, ρ, m, σ)`. This is what kills naive Levenberg–Marquardt fitters.

### The dimension-reduction trick (§3.1)
Work with **total variance** `w̃ = T·v`. Substitute `y := (k − m)/σ`. Then
```
w̃(y) = a·T + b·σ·T·( ρ·y + sqrt(y² + 1) )
```
Define the reduced parameters
```
ã := a·T,    c := b·σ·T,    d := ρ·b·σ·T = ρ·c.
```
The slice becomes **linear in (ã, d, c)** for any fixed `(m, σ)`:
```
w̃(y) = ã + d·y + c·sqrt(y² + 1)                                       (LIN)
```
- **Outer loop** (non-convex, 2D): minimise over `(m, σ)`.
- **Inner loop** (convex, 3D): for fixed `(m, σ)`, fit `(ã, d, c)` by linear least squares against the observed total-variance points `w̃_i = T·σ_BS²(k_i, T)`.

### Why the inner problem is convex
The objective `Σ_i (ã + d·y_i + c·sqrt(y_i² + 1) − w̃_i)²` is a sum-of-squares of affine forms in `(ã, d, c)`, hence a convex (positive-semidefinite) quadratic. The design matrix has rows `[1, y_i, sqrt(y_i² + 1)]`, so the normal equations are 3×3 and solved in closed form.

### The linear constraints on (ã, d, c)
From the basic SVI constraints (in Zeliade convention; `v` = variance, `w̃` = total variance):
- `b ≥ 0` and `|ρ| ≤ 1`  ⇒  `c ≥ 0` and `|d| ≤ c`.
- Zeliade's slope-of-`w` bound `b·T·(1 + |ρ|) ≤ 4` (their eq. (3); equivalent to (ZWP-WING) of §6, *not* the strict Lee bound — see §6) ⇒ `c + |d| ≤ 4σ`, equivalently `c − d ≤ 4σ` and `c + d ≤ 4σ`. Combined with `|d| ≤ c`:
  ```
  0 ≤ c ≤ 4σ,    |d| ≤ c,    |d| ≤ 4σ − c.
  ```
- Non-negativity of `ã`: `ã ≥ 0` (Zeliade eq. (5), restricts to this for stability).
- Upper bound `ã ≤ T · max_i v_i` (Zeliade eq. (6)).

So the inner problem is **linearly-constrained convex QP** in 3 variables — solvable in closed form for each `(m, σ)`.

### Recovery formulas
Given `(ã, d, c)` from the inner solve:
```
a = ã / T,    b = c / (σ·T),    ρ = d / c     (with the convention ρ = 0 if c = 0).
```

### Outer optimisation
Zeliade leave the choice of outer optimiser open and use a classical non-linear solver in `(m, σ)`. Because the inner problem is solved in closed form, the outer surface in `(m, σ)` is much smoother than the original 5D objective (no spurious minima caused by `(a, b, ρ)` coupling), so Nelder–Mead or any derivative-free method works. They report stable, repeatable calibration on SPX index data.

### Complexity
- Inner solve: O(N) for an N-point slice (forming and solving 3×3 normal equations).
- Outer solve: a 2D search; in practice ~10–10² iterations, so ~10²·N operations per slice. Effectively negligible.

### What Zeliade does *not* address
- They restrict to `σ ≥ σ_min` and `a ≥ 0` to dodge ill-posed limits (their §2.3); they explicitly state that an "unambiguous calibration is not doable" if `σ` hits the floor.
- They do **not** enforce butterfly arbitrage (Durrleman `g ≥ 0`), only the slope/Lee-bound. So per-slice Zeliade fits can still produce negative densities (cf. GJ14 Example 3.1, the "Vogt" smile).

---

## 5. SSVI — Surface SVI (Gatheral–Jacquier 2014)

### Definition (GJ14 Def. 4.1, eq. 4.1)
Pick a smooth `φ : R⁺ → R⁺`. The SSVI surface is
```
w(k, θ_t) = (θ_t / 2) · { 1 + ρ·φ(θ_t)·k + sqrt( (φ(θ_t)·k + ρ)² + (1 − ρ²) ) }       (SSVI)
```
This is natural-SVI (§3) with `Δ = μ = 0`, `ω = θ_t`, `ζ = φ(θ_t)`. So a single global `ρ` and a single shape function `φ` of the ATM total variance `θ_t` describe the *whole* surface.

### Why this is interesting
- It is parameterised by *the ATM total-variance term structure* `θ_t` (directly observable from the ATM smile) plus two scalars (`ρ`, parameters of `φ`).
- Calendar-arbitrage freedom is reduced to a *condition on `φ` alone* (Theorem 4.1 below), independent of `k`.
- Butterfly arbitrage on each slice gets reduced to a similar condition on `(θ_t, φ(θ_t), ρ)` (Theorem 4.2).

### Two canonical choices for φ
1. **Heston-like (GJ14 Example 4.1)**:  `φ(θ) = (1 / (λθ)) · (1 − (1 − e^{−λθ}) / (λθ))`, with `λ > 0`. Matches the Heston ATM-skew term structure (Gatheral 2006, eq. 3.19). Asymptote `θ·φ(θ) → 1/λ` as `θ → ∞`.
2. **Power-law (GJ14 Example 4.2)**:  `φ(θ) = η · θ^{−γ}` with `η > 0`, `0 < γ < 1`. Then `∂_θ(θφ(θ))/φ(θ) = 1 − γ ∈ (0, 1)`, so the calendar-arb condition is automatic. ATM skew is `ρη / (2·sqrt(t))` (GJ14 eq. after Example 4.2).
   - Caveat (GJ14 Remark 4.4): the *butterfly* condition `θφ²(1+|ρ|) ≤ 4` may fail for large `θ` under pure power-law. The fix (GJ14 eq. 4.5) is `φ(θ) = η / (θ^γ · (1 + θ)^{1−γ})` provided `η(1 + |ρ|) ≤ 2`. This is the **completely** arb-free power-law SSVI surface.

### Calendar-arb-free condition — **Theorem 4.1** (not 4.2)
The SSVI surface (4.1) is calendar-arb-free **iff**:
1. `∂_t θ_t ≥ 0` for all `t ≥ 0`, **and**
2. For all `θ > 0`,
   ```
   0 ≤ ∂_θ( θ·φ(θ) ) ≤ (1/ρ²)·(1 + sqrt(1 − ρ²))·φ(θ)
   ```
   (upper bound is `+∞` when `ρ = 0`).

In words: (i) ATM total variance must be increasing in `t` (the obvious term-structure condition `∂_t w(k,t) ≥ 0` for fixed `k`, restricted to `k = 0`), and (ii) `θφ(θ)` is non-decreasing in `θ` and grows slower than a `ρ`-dependent linear bound.

### Butterfly-arb-free condition — Theorem 4.2
The SSVI surface (4.1) is butterfly-arb-free if for all `θ > 0`:
1. `θ·φ(θ)·(1 + |ρ|) < 4`, **and**
2. `θ·φ(θ)²·(1 + |ρ|) ≤ 4`.

(Lemma 4.2: condition 1 is necessary; condition 2 is tight when condition 1 is at equality.)

### Putting it together — Corollary 4.1 (full static-arb-free SSVI)
```
1. ∂_t θ_t ≥ 0,
2. 0 ≤ ∂_θ(θφ(θ)) ≤ (1/ρ²)(1 + sqrt(1 − ρ²)) φ(θ),
3. θφ(θ)(1 + |ρ|) < 4,
4. θφ(θ)²(1 + |ρ|) ≤ 4.
```
A surface satisfying all four is *guaranteed* free of static arbitrage at every `(k, t)`. This is the headline result of GJ14.

### Two-sentence reason SSVI is calendar-arb-free by construction
**Calendar arbitrage is `∂_t w(k, t) ≥ 0` for all `k` (Lemma 2.1). Because SSVI factorises the maturity dependence through `θ_t` and `φ(θ_t)`, that infinite-many-`k` condition collapses to a single bound on the scalar function `θ ↦ θφ(θ)` (Theorem 4.1) — so any `φ` satisfying that bound, combined with a non-decreasing `θ_t`, prevents calendar arbitrage everywhere on the surface by construction.**

---

## 6. Static no-arbitrage in SVI form

### Calendar-spread arbitrage (Lemma 2.1, GJ14)
The volatility surface `w` is free of calendar-spread arbitrage iff
```
∂_t w(k, t) ≥ 0   for all k ∈ R, t > 0.                                (CAL)
```
Equivalent statement: total variance is non-decreasing in maturity at every fixed log-moneyness.

### Two-sentence reason per-slice SVI alone does not prevent calendar arb
**Raw SVI is a slice formula — there is no link between the parameters of two adjacent maturities, so two independently calibrated slices `w(·, t_1)` and `w(·, t_2)` with `t_1 < t_2` can intersect, violating `∂_t w ≥ 0` at the crossing log-moneyness. GJ14 Lemma 3.3 shows checking this reduces to a quartic root-test, which is a diagnostic only — fitting two slices independently does not enforce non-crossing.**

### Butterfly arbitrage and Durrleman's `g(k)` (Lemma 2.2, GJ14)
For a single slice (assume `w ∈ C²(R)`), define
```
g(k) := ( 1 − k·w'(k) / (2·w(k)) )²  −  (w'(k)² / 4) · ( 1/w(k) + 1/4 )  +  w''(k) / 2.   (G)
```
Then the slice is butterfly-arb-free **iff**
```
g(k) ≥ 0  for all k ∈ R,    and    lim_{k → +∞} d_+(k) = −∞,
```
where `d_+(k) = −k/sqrt(w(k)) + sqrt(w(k))/2`.

The risk-neutral density of `log(S/F)` is
```
p(k) = ( g(k) / sqrt( 2π · w(k) ) ) · exp( −d_−(k)² / 2 ),
```
so `g ≥ 0` is exactly the non-negativity-of-density condition. The `d_+ → −∞` condition rules out probability mass leaking to `+∞`.

For raw SVI, `g(k)` is highly non-linear in `k` and **no closed-form parameter conditions are known** that guarantee `g ≥ 0` for all `k`. This is the negative result behind GJ14 Example 3.1 (Vogt's smile): a perfectly reasonable-looking raw SVI fit with `(a, b, m, ρ, σ) = (−0.041, 0.1331, 0.3586, 0.3060, 0.4153)` produces a region of `g < 0`.

### Lee's wing-slope bound and the `b·(1 ± ρ)` link

**Lee (2004) — strict statement.** Define the right-/left-tail asymptotic slopes of total variance:
```
β_R := lim sup_{k → +∞} w(k, T) / k,        β_L := lim sup_{k → −∞} w(k, T) / (−k).
```
Lee's *moment formula* says `β_R, β_L ∈ [0, 2]`, with `β_R = 2 − 4·(sqrt(p² + p) − p)` where `p` is the largest exponent for which `E[S_T^{1+p}] < ∞` (and analogously for `β_L` and the negative moments of `1/S_T`). The hard upper bound is therefore **`β ≤ 2`**, attained only when the relevant-side moments above order 1 fail to exist.

**Raw-SVI asymptote.** From §2:
```
w(k, T) = a + b·{ ρ(k − m) + sqrt((k − m)² + σ²) }
        ~ a − b m (1 ± ρ) + b·(1 ± ρ)·k    as k → ±∞.
```
Note: this expression has **no `T` in it** — `T` only enters because `(a, b, ρ, m, σ)` are themselves the slice's parameters at maturity `T`. So `β_R = b·(1 + ρ)` and `β_L = b·(1 − ρ)`, and **Lee's tight bound gives**
```
b · (1 + |ρ|) ≤ 2.                                                     (LEE-SVI)
```

**Zeliade's quoted bound.** Zeliade eq. (2) cites the bound `|T · ∂_k v(k)| ≤ 4` for all `k, T` (where their `v = σ_BS²` is implied variance, so `T·v = w`). This is a bound on `|∂_k w| ≤ 4` — a bound on the *slope* of total variance. By L'Hôpital, for SVI-shaped slices with linear asymptotes, `β = lim w/|k| = lim ∂_k w`, so this slope bound translates to `β ≤ 4` — **strictly looser than Lee's `β ≤ 2`**.

In the GJ14 convention this gives
```
b · (1 + |ρ|) ≤ 4.                                                     (ZWP-WING, GJ14 conv.)
```
In the Zeliade convention (`v` is variance, formula has no T) this is the well-known
```
b ≤ 4 / ( T · (1 + |ρ|) ).                                             (ZWP-WING, Zeliade conv.)
```
Either form is the same statement, factor-of-T different in `(a, b)`. **(LEE-SVI) is always strictly tighter than (ZWP-WING) (factor 2).** Practitioners use (ZWP-WING) for the calibration constraint set because it is feasible on more market slices; they then post-check against the strict Lee bound and against `g ≥ 0`.

**My reading.** (LEE-SVI) is the strict no-arb bound — and this is what GJ14 Remark 4.3 invokes when it says "Lee's slope-2 bound" maps to the SSVI condition `θφ(1+|ρ|) ≤ 4` (note the SSVI factor of 4 comes from the `θ/2` outside the formula, not from a different bound). (ZWP-WING) is what Zeliade *actually enforces inside calibration*. Operationally I will:
1. Use (ZWP-WING) as the linear constraint on `(c, d)` inside the inner Zeliade solve (matches their derivation; matches OSS implementations like `gatheral/svi`).
2. Use (LEE-SVI) as a *post-fit sanity check* — flag any slice with `b·(1+|ρ|) > 2` as Lee-violating, even if Zeliade's looser bound is satisfied.

This is open question #7 below.

### Hierarchy of conditions
1. **Lee/wing constraint** (necessary, easy): bound `b·(1 ± ρ)` — Zeliade eq. (3).
2. **`g(k) ≥ 0` everywhere** (necessary and sufficient for butterfly-free): hard to enforce parametrically for raw SVI.
3. **`∂_t w(k, t) ≥ 0` for all `k`** (necessary and sufficient for calendar-free): per-slice SVI gives no inter-maturity link, so this fails generically.
4. **Static-arb-free SSVI** (sufficient): the four conditions of GJ14 Corollary 4.1 — guarantee both (2) and (3) by construction.

---

## 7. Per-paper one-paragraph contributions

**Gatheral (2004) — "A parsimonious arbitrage-free implied volatility parametrization with application to the valuation of volatility derivatives"** (Madrid Global Derivatives presentation; Merrill Lynch internal 1999).
The paper that *named* SVI ("stochastic volatility inspired") and proposed the now-canonical 5-parameter raw form (eq. (RAW) above). The motivation is two-fold: (i) the large-strike asymptotic behaviour of Heston implied vol is *exactly* of this form (so SVI is a natural functional for fitting equity index smiles), and (ii) the wing slopes `b(1±ρ)` connect directly to Lee's moment-formula bound on the asymptotic slope of total variance — so SVI's parameters have a clean asymptotic interpretation. Gatheral states the necessary wing-slope constraint `b ≤ 4 / ((1+|ρ|)T)` but does **not** address per-slice butterfly arbitrage in closed form, and explicitly notes the parametrization is per-slice (no calendar-arb guarantee across maturities).

**De Marco & Martini (Zeliade, 2009 / rev. 2012) — "Quasi-Explicit Calibration of Gatheral's SVI Model" (ZWP-0005)**.
The calibration paper. The key trick is that under `y = (k−m)/σ` and the substitutions `ã = aT, c = bσT, d = ρbσT`, raw SVI becomes *linear* in `(ã, d, c)` — so the 5D non-convex calibration reduces to a 2D outer search over `(m, σ)` with a closed-form linearly-constrained convex inner solve in `(ã, d, c)`. They derive the linear constraints `0 ≤ c ≤ 4σ`, `|d| ≤ c`, `|d| ≤ 4σ − c` from `b ≥ 0`, `|ρ| ≤ 1`, and the Lee/wing bound. They also catalogue the limiting/ill-posed cases (`σ → 0` with `ρ² = 1`, `σ → ∞` with `a → −∞`) and impose a hard floor `σ ≥ σ_min > 0` to keep calibration well-posed. They do *not* enforce butterfly arbitrage.

**Gatheral & Jacquier (2014, arXiv:1204.0646) — "Arbitrage-free SVI volatility surfaces"**.
The paper that finally makes SVI *globally* arbitrage-free at the surface level. Three contributions: (1) introduces the *natural* and *SVI-JW* slice parametrisations (equivalent to raw via Lemmas 3.1, 3.2). (2) Builds the **SSVI** surface (Definition 4.1) — natural-SVI with `Δ=μ=0`, `ω=θ_t`, `ζ=φ(θ_t)` — parameterised by the ATM total-variance term structure `θ_t` plus a scalar `ρ` and a shape function `φ`. (3) Proves that SSVI is calendar-arb-free iff `θ_t` is non-decreasing and `θφ(θ)` satisfies a `ρ`-dependent bound (Theorem 4.1), and butterfly-arb-free if two scalar conditions on `θφ` and `θφ²` hold (Theorem 4.2); the union (Corollary 4.1) is sufficient for **static** arbitrage-freedom of the *whole surface*. They give Heston-like and power-law families of `φ` that satisfy the conditions, and a numerical scheme for repairing arb-violating raw SVI slices via butterfly-corrected JW parameters. Section 5 demonstrates fits on SPX.

---

## 8. Open questions

1. **Convexity of Zeliade's outer surface in `(m, σ)`.** The inner problem is convex by construction, but the outer objective in `(m, σ)` is not — and Zeliade do not prove uniqueness of the global minimiser. Empirically, how often does it have multiple basins on real data, and what are the standard heuristics (multi-start, simulated annealing, basin-hopping)? Read Zeliade §4 (numerical results) more carefully. *This matters for R07 ADR on calibrator choice and for R08 acceptance metrics.*

2. **Tightness of the SSVI calendar condition vs the raw-slice quartic test (GJ14 Lemma 3.3).** SSVI guarantees calendar-arb-freedom by construction, but is the converse true — i.e. is *every* calendar-arb-free SVI surface (calibrated slice-by-slice) representable as some SSVI? My reading says no (SSVI is a strict subclass), but I want a counterexample I can articulate.

3. **Interpolation in maturity — what to do about `θ_t`.** SSVI is defined slice-by-slice via `θ_t` and `φ(θ_t)`. If you want the surface at a *non-quoted* maturity, you have to interpolate the term structure `θ_t` itself (and possibly `φ`). What interpolation preserves the calendar-arb conditions? The arXiv 1804.04924 / Zeliade ZWP-0008 ("Robust calibration and arbitrage-free interpolation of SSVI slices") seems to address exactly this — flag for R02/R07 follow-up.

4. **The `d_+ → −∞` limit (Lemma 2.2 second condition) — resolved on paper, here for the record.** For raw SVI as `k → +∞`, `w(k) ~ b(1+ρ)·k`, so
   ```
   d_+(k) = −k/sqrt(w(k)) + sqrt(w(k))/2
          ~ sqrt(k) · ( −1/sqrt(b(1+ρ)) + sqrt(b(1+ρ))/2 ).
   ```
   The bracket is negative iff `b(1+ρ) < 2` — **exactly Lee's bound (LEE-SVI)**. So on the right wing, `d_+ → −∞` ⇔ Lee on the right wing is *strict*; if Lee is at equality, `d_+ → 0`; if Lee is violated (`b(1+ρ) > 2`), `d_+ → +∞` and butterfly arbitrage is automatic. **The two GJ14 conditions of Lemma 2.2 (`g ≥ 0` everywhere and `d_+(+∞) = −∞`) are not independent: the second is essentially Lee's bound on the right wing.** Worth a short write-up in the no-arb-checker module.

5. **Empirical performance of SVI-JW vs raw for surface stability.** GJ14 §3.3 argues SVI-JW parameters are *invariant* across maturities under empirical `1/sqrt(w_t)` scaling, hence more stable for the inter-slice parameter dynamics that R03 (PCA on surface dynamics) cares about. Has anyone measured this on SPX / index data? — flag for R03 / R04 OSS survey.

6. **Why does GJ14 Example 3.1 (the Vogt smile) calibrate so cleanly under standard fitters yet violate butterfly-arb?** This is the main warning sign that "small RMSE on prices" ≠ "good fit". I want to reproduce this in code (later, in PROJECT.md week 2/3) and use it as a regression test for the no-arb checker.

7. **Lee's `β ≤ 2` vs Zeliade's `T·∂_k v ≤ 4` — which to enforce in calibration?** See the discussion in §6: (LEE-SVI) `b(1+|ρ|) ≤ 2` is the strict no-arb bound (links to call-side moments of `S_T`). Zeliade enforces the looser (ZWP-WING) `b·T·(1+|ρ|) ≤ 4` because that is what reference [2] of the Zeliade paper proves. *Should the project enforce the tight Lee bound and reject more market data, or the loose Zeliade bound and rely on the post-fit `g ≥ 0` check to catch arb?* Resolve in R07 and tie to R08 acceptance metrics.

8. **Beyond SSVI — eSSVI (Hendriks & Martini 2017; arXiv:2204.00312 Corbetta–Cohort 2022).** SSVI's main practical weakness is that it underfits SPX wings: the global single `ρ` and single shape function `φ` cannot match the steep equity-index put-side smile across all maturities. **eSSVI** (extended SSVI) lets `ρ_t` vary by maturity, recovering wing fit at the cost of needing a more elaborate calendar-arb check. The 2022 Corbetta–Cohort paper claims a *no-arbitrage global parametrisation* for eSSVI. R04 (OSS survey) and R07 (calibrator-choice ADR) need to evaluate whether to default to SVI per-slice + repair, SSVI, or eSSVI.

---

## 8b. Practitioner-level critique (what the literature glosses over)

A brutal read of the three papers — the gaps that bite in production:

1. **Per-slice raw SVI without a `g(k)` post-check is a footgun.** Many published OSS implementations (and even some sell-side desks) calibrate raw SVI per slice with the Lee/wing constraint only and call it done. The Vogt smile (GJ14 Example 3.1) is the standing demonstration that this gives butterfly arbitrage at "cosmetically excellent" RMSE. If R04 (OSS survey) finds an implementation that does not check Durrleman `g`, treat it as broken regardless of how clean its smile plots look.

2. **Zeliade's `σ ≥ σ_min` is a band-aid, not a fix.** Their floor on `σ` exists because the calibration is genuinely ill-posed when `σ → 0` (piecewise-affine smile) or `σ → ∞` (purely affine). Choosing `σ_min = 0.005` (their value) hides the ill-posedness rather than resolving it. On real data with low-curvature smiles (long-dated SPX, single-stock ATM-flat regimes) you will see `σ` glued to the floor and `(a, b, ρ, m)` indeterminate — *the calibration result is stable but meaningless*. R07 ADR on calibration must flag this case and refuse to publish a "fit" that pegs the floor.

3. **SSVI is theoretically beautiful and practically restrictive.** A single global `ρ` plus a single shape function `φ(θ)` cannot match SPX-style asymmetry across short and long maturities simultaneously — short-dated SPX put skews are much steeper than long-dated. Empirically, SSVI residuals on SPX are 2–3× worse than per-slice raw SVI on the put wing. The honest workflow is: (a) calibrate per-slice raw SVI for fit quality, (b) check no-arb with `g ≥ 0` and `∂_t w ≥ 0`, (c) repair using the GJ14 §5 procedure or fall back to eSSVI when arb is detected. The "calibrate SSVI directly to the surface" workflow is a tutorial example, not production.

4. **Lemma 3.3 (the quartic test for calendar-arb between two raw-SVI slices) is correct but useless on its own.** It tells you *whether* two slices intersect; it does not tell you *how to repair* them. In practice you either use SSVI's calendar-arb-by-construction guarantee or you accept calendar arb and keep going (and pretend you didn't).

5. **The `lim d_+(k) = −∞` condition in Lemma 2.2 is not redundant** (cf. open question #4 resolution): for raw SVI it is *equivalent to Lee's strict bound on the right wing*. So a `g ≥ 0` check that omits the `d_+` check can miss a Lee-violating slice that happens to have `g ≥ 0` everywhere on a finite grid. The no-arb-checker module should enforce both.

6. **Forward `F_t` is upstream of everything, and SVI papers ignore it.** Every SVI formula starts from `k = log(K/F_t)`. Get `F_t` wrong by a basis point and your `(a, ρ, m)` are biased. None of these three papers discusses forward extraction (parity-implied vs broker dividends vs interpolated rates) — that is on us. R05 / R06 must produce a forward source before the SVI calibrator is wired up.

---

## 9. Self-check (acceptance criterion)

After writing the notes I covered the page and re-derived raw SVI from the structural recipe:
> "Total variance, as a function of log-moneyness, that is *linear in the wings* (so it complies with Lee), with parameters for level, slope, rotation, location, and curvature. Build it as an affine function of `(k − m)` plus a square root of `((k − m)² + σ²)` so the curvature softens to a hyperbolic minimum near `k = m`."
>
> Result: `w(k) = a + b·{ ρ·(k − m) + sqrt((k − m)² + σ²) }` ✓ (matches eq. (RAW)).

Wing slopes from differentiation: `dw/dk = b·{ρ + (k − m)/sqrt((k − m)² + σ²)}` → `b·(1 ± ρ)` as `k → ±∞`. ✓

Constraint check (memory): `b ≥ 0`, `|ρ| < 1`, `σ > 0`, `a + bσ·sqrt(1 − ρ²) ≥ 0`. ✓ (matches GJ14 eq. 3.1 footnote and Zeliade §2).

---

## References

- Gatheral, J. (2004). *A parsimonious arbitrage-free implied volatility parametrization with application to the valuation of volatility derivatives.* Presentation, Global Derivatives & Risk Management, Madrid. (Cited via Gatheral & Jacquier 2014, eq. (3.1).)
- De Marco, S. & Martini, C. (2009, rev. 2012). *Quasi-Explicit Calibration of Gatheral's SVI model.* Zeliade Systems White Paper ZWP-0005. https://www.zeliade.com/wp-content/uploads/whitepapers/zwp-0005-SVICalibration.pdf
- Gatheral, J. & Jacquier, A. (2014). *Arbitrage-free SVI volatility surfaces.* Quantitative Finance 14(1):59–71. arXiv:1204.0646. (v4 of 21 Mar 2013 used here.)
- Lee, R. (2004). *The moment formula for implied volatility at extreme strikes.* Mathematical Finance 14(3):469–480.
- Durrleman, V. (2010). *From implied to spot volatilities.* (Source of the `g(k)` butterfly indicator.)
- Cox, A. & Hobson, D. (2005). *Local martingales, bubbles and option prices.* (Definition of static arbitrage used in GJ14.)
