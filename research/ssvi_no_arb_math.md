# SSVI Power-Law — No-Arbitrage Math Reference

> Companion to [`research/no_arb_notes.md`](no_arb_notes.md) (general framework).
> This file specialises every formula to the power-law SSVI surface
> implemented in [`src/volsurface/fit/ssvi.py`](../src/volsurface/fit/ssvi.py).
> Every formula here has a derivation, not just a citation. Cited results
> are restated and checked against the closed form already in code.
>
> **Audience**: anyone writing or auditing the no-arb diagnostics
> (Slice F3 onwards). Read once, reference forever.
>
> Sources: Gatheral (2006) *The Volatility Surface* §3-4; Gatheral–Jacquier
> (2014) *Arbitrage-free SVI volatility surfaces*; Roper (2010); Lee (2004);
> Durrleman (2010).

---

## 0. Notation (consistent with ssvi.py)

| Symbol | Meaning |
|---|---|
| `T > 0` | Time to expiry, years. |
| `k = log(K/F(T))` | Log-moneyness. |
| `w(k, T) = σ²(k, T)·T` | Total implied variance. The natural variable for SSVI. |
| `θ_T` | ATM total variance at maturity `T`. `θ_T = w(0, T)`. |
| `θ_T_dot` | Loose-notation shorthand for `∂θ_T/∂T`. |
| `ρ ∈ (-1, 1)` | Single global SSVI correlation. |
| `η > 0`, `γ ∈ (0, 1)` | Power-law shape parameters. |
| `φ(θ) = η / (θ^γ · (1+θ)^(1-γ))` | Power-law shape function. |
| `u := φ(θ_T)·k + ρ` | Shorthand inside the SSVI radical. |
| `D := √(u² + 1 − ρ²)` | The radical. `D > 0` for ρ ∈ (-1, 1). |
| `w_k`, `w_kk` | `∂w/∂k`, `∂²w/∂k²` at fixed `T`. |
| `g(k)` | Durrleman's butterfly function at fixed `T`. |

**SSVI closed form** (ssvi.py:169-171, Gatheral–Jacquier 2014 eq. 4.1):

```
w(k, T) = (θ_T / 2) · [ 1 + ρ·φ(θ_T)·k + √( (φ(θ_T)·k + ρ)² + (1 − ρ²) ) ]
        = (θ_T / 2) · [ 1 + ρ·φ·k + D ]
```

Within a slice (fixed T), write `θ = θ_T`, `φ = φ(θ)`. All k-derivatives
below are at fixed T.

---

## 1. First and Second k-Derivatives (analytical)

### 1.1 `w_k`

```
w_k = (θ/2) · d/dk [ 1 + ρ·φ·k + D ]
    = (θ/2) · [ ρ·φ + dD/dk ]
```

For `dD/dk`: since `D² = u² + (1−ρ²)` and `du/dk = φ`,
```
2D · dD/dk = 2u · φ      ⇒      dD/dk = u·φ / D.
```

Therefore:
```
┌─────────────────────────────────────────┐
│  w_k  =  (θ·φ / 2) · [ ρ  +  u / D ]    │
└─────────────────────────────────────────┘
```

**Sanity at k = 0**: `u(0) = ρ`, `D(0) = √(ρ² + 1 − ρ²) = 1`, so
```
w_k(0) = (θ·φ/2) · (ρ + ρ) = θ·φ·ρ.
```
For SPX ρ < 0 this is negative — ATM skew slopes down-left (puts richer
than calls per unit moneyness). Correct.

### 1.2 `w_kk`

```
w_kk = (θ·φ/2) · d/dk [ u / D ]
```

Using `du/dk = φ` and `dD/dk = uφ/D`:
```
d/dk [u/D] = (φ·D − u·(uφ/D)) / D²
           = φ·(D² − u²) / D³
           = φ·(1 − ρ²) / D³            (since D² − u² = 1 − ρ²)
```

Therefore:
```
┌────────────────────────────────────────────────┐
│  w_kk  =  (θ·φ² / 2) · (1 − ρ²) / D³           │
└────────────────────────────────────────────────┘
```

**Key sign result**: `w_kk > 0` for every `(k, T)` whenever `ρ ∈ (−1, 1)`.
**SSVI total variance is strictly convex in k everywhere.** This is why
SSVI cannot exhibit the "concave-wing" butterfly failure mode of raw SVI
— butterfly violations on SSVI must come from term 2 of Durrleman's `g(k)`
(the steep-skew penalty), not from `w_kk`.

### 1.3 ATM sanity values (for unit-test fixtures)

At `k = 0`:
```
w(0, T)  =  (θ/2)·(1 + 0 + 1)        =  θ                          ✓ (matches θ_T = w(0,T))
w_k(0)   =  (θ·φ/2)·(ρ + ρ/1)        =  θ·φ·ρ
w_kk(0)  =  (θ·φ²/2)·(1−ρ²)/1        =  θ·φ²·(1−ρ²)/2
```

For F1 (ρ=-0.6528, η=0.8715, γ=0.5724): at θ=0.05,
```
φ      = 0.8715 / (0.05^0.5724 · 1.05^0.4276) ≈ 0.8715/(0.18001·1.02108) ≈ 4.74154
w(0)   = 0.05
w_k(0) = 0.05·4.74154·(-0.6528)              ≈ -0.15476
w_kk(0)= 0.05·4.74154²·(1-0.42615)/2         ≈ 0.05·22.4822·0.57385/2   ≈ 0.32253
```
Use these as a 1e-6 fixture in `tests/test_fit_no_arbitrage.py` test 1.
All numerics here verified by independent recompute (see `audit_log`).

---

## 2. Wing Asymptotes (derivation, both wings)

For Lee bounds we need `lim w(k,T)/|k|` as `k → ±∞`.

### 2.1 Right wing (k → +∞)

`u = φk + ρ → +∞`. Expand `D`:
```
D = √(u² + 1 − ρ²)
  = |u|·√(1 + (1−ρ²)/u²)
  = u·(1 + (1−ρ²)/(2u²) + O(u^-4))           [u > 0]
  = u + (1−ρ²)/(2u) + O(u^-3).
```
Substitute into `w`:
```
w = (θ/2)·[ 1 + ρ·φk + u + (1−ρ²)/(2u) + O(u^-3) ]
  = (θ/2)·[ 1 + ρ·φk + φk + ρ + (1−ρ²)/(2u) + O(u^-3) ]
  = (θ/2)·[ (1+ρ) + (1+ρ)·φk + O(1/k) ]
  = (θ·(1+ρ)/2) · [ φk + 1 + O(1/k²) ].
```

Therefore:
```
┌────────────────────────────────────────────────────────────────┐
│  β_R(T) := lim_{k→+∞} w(k, T)/k  =  θ_T · φ(θ_T) · (1+ρ) / 2  │
└────────────────────────────────────────────────────────────────┘
```

### 2.2 Left wing (k → −∞)

`u = φk + ρ → −∞`. For `u < 0`, `D = |u|·√(...) ≈ −u + (1−ρ²)/(2|u|)`:
```
w = (θ/2)·[ 1 + ρ·φk + (−u) + O(1/|u|) ]
  = (θ/2)·[ 1 + ρ·φk − φk − ρ + O(1/|k|) ]
  = (θ/2)·[ (1−ρ) − (1−ρ)·φk + O(1/|k|) ]
  = (θ·(1−ρ)/2) · [ 1 − φk + O(1/k²) ].
```

For `k → −∞`, `−φk → +∞` (since `φ > 0`), so:
```
w ~ (θ·(1−ρ)/2) · (−φk) = (θ·φ·(1−ρ)/2) · |k|.
```

Therefore:
```
┌─────────────────────────────────────────────────────────────────┐
│  β_L(T) := lim_{k→−∞} w(k, T)/|k|  =  θ_T · φ(θ_T) · (1−ρ) / 2  │
└─────────────────────────────────────────────────────────────────┘
```

### 2.3 Worst wing

```
β_worst(T) := max(β_R, β_L) = θ_T · φ(θ_T) · (1 + |ρ|) / 2.
```

For SPX ρ < 0: `1 − ρ > 1 + ρ` ⇒ **left (put) wing is binding**. Real-world
SPX skew has steeper-left structure; SSVI's left-wing slope is the one that
gets pushed toward Lee.

---

## 3. Lee Bounds Applied to SSVI

Lee (2004) moment formula:
```
β_R(T) ≤ 2,   β_L(T) ≤ 2     ⇔     necessary for any arb-free surface.
```

For SSVI, mapping the bounds of §2:
```
┌────────────────────────────────────────────────────────────────┐
│  θ_T · φ(θ_T) · (1+ρ) ≤ 4        (right wing, k → +∞)         │
│  θ_T · φ(θ_T) · (1−ρ) ≤ 4        (left wing,  k → −∞)         │
│  θ_T · φ(θ_T) · (1+|ρ|) ≤ 4      (binding / worst wing)        │
└────────────────────────────────────────────────────────────────┘
```

### 3.1 Uniform-in-θ form (power-law)

For power-law φ:
```
θ · φ(θ) = η · θ^(1−γ) / (1+θ)^(1−γ)  =  η · (θ/(1+θ))^(1−γ).
```
The function `θ ↦ (θ/(1+θ))^(1−γ)` is increasing on `(0, ∞)` from 0 to 1
for any `γ ∈ (0, 1)`. Therefore:
```
sup_{θ > 0} θ·φ(θ) = η          (limit as θ → ∞).
```
So Lee uniformly in θ:
```
η · (1 + |ρ|) ≤ 4   ⇔   uniform Lee on every slice of the power-law SSVI.
```
This is **identical to Theorem 4.2 (i)** of Gatheral–Jacquier 2014 (see §5).

### 3.2 F1 numbers (sanity log)

```
ρ = −0.6528,   η = 0.8715,   γ = 0.5724.
η·(1+|ρ|) = 0.8715 · 1.6528 = 1.4404.   ≤ 4 ✓ (huge margin to Lee).
                                          ≤ 2 ✓ (matches Thm 4.1, §4).
```

### 3.3 Per-T form (the F3 diagnostic)

The F3 check reports `β_R(T), β_L(T), β_worst(T)` per
`T ∈ T_GRID_DAYS` (with `θ_T` interpolated from the calibrated grid). Each
is compared directly to `2`. **Do not multiply `β_worst` by `(1+|ρ|)`
again** — the factor `(1+|ρ|)/2` is already inside the definition
`β_worst = θ_T·φ(θ_T)·(1+|ρ|)/2`. Multiplying again would double-count and
over-state the Lee margin by a factor of `1+|ρ|` (≈ 1.65 at F1).

### 3.4 Distinction from the raw-SVI Lee diagnostic

Raw SVI per slice has its own `b` parameter (slope of the SVI radical's
linear term). The diagnostic `b·(1+|ρ|) ≤ 2` from ADR 0003 is a constraint
on **that** per-slice `b`. SSVI has no per-slice `b`; the analogue is
`β_wing` derived from `θ_T·φ(θ_T)·(1±ρ)/2`. Different objects, same units,
same `≤ 2` threshold by coincidence (both inherit it from Lee 2004 §4).
Reuse of the variable name `b` between contexts would be a bug.

---

## 4. Calendar Arbitrage (Theorem 4.1)

### 4.1 Necessary condition

For any SSVI surface to be calendar-arb-free, `T ↦ θ_T` must be
non-decreasing. Implemented in [ssvi.py](../src/volsurface/fit/ssvi.py) via
PAV isotonic regression on the seeded `θ_T` vector (line 318).

### 4.2 Sufficient condition (power-law)

Gatheral–Jacquier 2014 Thm 4.1: SSVI with power-law `φ` is calendar-
arb-free if (in addition to monotone `θ`):
```
η · (1 + |ρ|)  ≤  2.
```
Strictly stronger than the uniform Lee bound of §3.1.

F1: `η(1+|ρ|) = 1.44 < 2` ✓ — passes with 28% margin.

### 4.3 Empirical re-check on grid

Even with both conditions met, the F3 diagnostic samples
`Δw(k) := w(k, T_upper) − w(k, T_lower)` on a dense `k`-grid for each
consecutive `T` pair, and reports `min Δw`. Should be `≥ 0` everywhere by
construction — empirical pass is confirmation, not discovery.

---

## 5. Butterfly Arbitrage (Theorem 4.2)

Gatheral–Jacquier 2014 Theorem 4.2 — **sufficient conditions** for SSVI
to be butterfly-arb-free:

```
(i)   θ · φ(θ) · (1 + |ρ|)   <   4      for all θ in the calibrated range  (strict)
(ii)  θ · φ(θ)² · (1 + |ρ|)  ≤   4      for all θ in the calibrated range  (weak)
```

Strictness on (i) per Gatheral–Jacquier 2014 Thm 4.2 — academic here
because F1's margin is huge.

(i) is exactly the worst-wing Lee bound of §3.

**Power-law specialisation of (ii)**:
```
θ · φ(θ)² = η² · θ^(1−2γ) / (1+θ)^(2(1−γ)).
```

Behaviour at the boundaries:

| Regime | Limit | Implication |
|---|---|---|
| `θ → ∞` | `η²·θ^(1−2γ−2(1−γ))=η²·θ^(−1) → 0` | Always safe at long maturities. |
| `θ → 0+`, `γ < 0.5` | `θ^(1−2γ) → 0` | Safe at short maturities. |
| `θ → 0+`, `γ = 0.5` | `θ^0 = 1`, so → `η²` | Bounded; condition reduces to `η²(1+|ρ|) ≤ 4`. |
| `θ → 0+`, `γ > 0.5` | `θ^(1−2γ) → +∞` | **Condition (ii) FAILS at small θ. Always.** |

### 5.1 Implication for F1

F1 calibrated `γ = 0.5724 > 0.5`. Therefore Thm 4.2 (ii)'s power-law
expression `η²·θ^(1−2γ)/(1+θ)^(2(1−γ))·(1+|ρ|)` **diverges** as `θ → 0+`.
Whether it actually exceeds `4` at F1's *shortest* grid θ_T is a numerical
question, not a guarantee — depends on how small that θ is.

**Important**: Thm 4.2 is *sufficient*, not necessary. Even if (ii) failed,
Durrleman `g(k) ≥ 0` could still hold; the surface might be arb-free
regardless. Thm 4.2 fails to *guarantee* — it does not *predict* failure.

### 5.2 Quantitative form for the F1 fit

For F1's γ = 0.5724:
```
θ · φ²  =  η² · θ^(−0.1448) / (1+θ)^(0.8552).
```

Evaluate at F1's shortest grid tenor. ATM σ ≈ 0.1361 at 30d implies
`θ_30d = σ²·T = 0.1361²·(30/365) ≈ 0.001523`.

```
At θ = 0.001523:
  φ      ≈ 35.695
  θ·φ²·(1+|ρ|)  = 0.001523 · 1274.16 · 1.6528  ≈ 3.207.
  Margin to 4: 0.793.   F1 PASSES Thm 4.2 (ii) — but with ~20% headroom.
```

At the 365d tenor (θ ≈ 0.023, σ ≈ 0.152):
```
  θ·φ²·(1+|ρ|)  ≈ 2.12.  Margin: 1.88.  Comfortable pass.
```

**Conclusion**: F1 passes BOTH Thm 4.2 (i) and (ii) across the entire grid,
including its shortest tenor. F3's Durrleman `g(k)` check is expected to
**confirm** `g(k) ≥ 0` everywhere. If it does not, suspect either an
implementation bug or that we mis-estimated the shortest θ.

The `γ > 0.5 → small-θ blow-up` result remains a **calibration risk** for:
- Different trading dates where ATM σ is lower (low-vol regimes squeeze θ).
- Future grids extending below `T = 30d`.
- Single-name underlyings with lower ATM variance than SPX.

Document the risk, do not bake it into Slice F3 acceptance.

---

## 6. Durrleman's `g(k)` — Direct Test

The fundamental butterfly test (no Thm 4.2 shortcuts). From
[no_arb_notes.md §3](no_arb_notes.md):

```
g(k)  =  ( 1 − k·w_k(k) / (2·w(k)) )²
        − ( w_k(k)² / 4 ) · ( 1/w(k) + 1/4 )
        + w_kk(k) / 2.
```

**Butterfly-arb-free at this T** ⇔ `g(k) ≥ 0` for all k.

Substitute the §1 closed forms:
```
w     = (θ/2)·(1 + ρ·φ·k + D)
w_k   = (θ·φ/2)·(ρ + u/D)
w_kk  = (θ·φ²/2)·(1−ρ²)/D³
```
into `g(k)`. The result is a closed-form rational expression in `k, θ, φ, ρ`
— no series expansion needed. Evaluate on dense `k_dense` (F3 samples 401
points on `[-0.60, +0.40]`) and check the sign.

### 6.1 Sufficient vs necessary — the cross-check logic

| Thm 4.2 (i)+(ii) | Durrleman g(k) | Verdict |
|---|---|---|
| PASS | PASS | Surface is butterfly-arb-free. Expected. |
| PASS | FAIL | **BUG in one of the derivations.** Test failure. |
| FAIL | PASS | Sufficient condition just doesn't bind here. Surface IS arb-free. |
| FAIL | FAIL | Surface has butterfly arb at the flagged k. |

This is the test #5 logic for F3. Asymmetric — only `(PASS, FAIL)` indicts
the code; `(FAIL, PASS)` indicts only the conservatism of Thm 4.2.

---

## 7. Counterexample Construction (for the F3 detector test)

The F3 detector must demonstrate it can detect a real butterfly violation,
not just confirm the F1 happy path. Two constructions:

### 7.1 SSVI with extreme γ (parametric counterexample)

Take F1 params, force `γ = 0.95`. Then `θφ²` blows up rapidly at small θ:
```
θ·φ²·(1+|ρ|)  at θ = 0.01 ≈ 0.8715² · 0.01^(−0.90) / 1.01^(0.10) · 1.6528
              ≈ 0.7595 · 79.43 · 0.9990 · 1.6528
              ≈ 99.6                      ≫ 4.
```
At smallest grid θ_T this guarantees Thm 4.2 (ii) fails massively, and
empirically Durrleman g(k) will also dip below zero in the put wing.

**Recipe for test #6**:
```
broken = replace(F1_params, gamma=0.95)
results = check_butterfly(broken)
assert any(not r.pass_flag for r in results)         # detector works
```

### 7.2 Vogt-class direct counterexample (raw SVI, repurposed)

ADR 0003 references the Vogt smile from
[research/svi_notes.md §6, §8b](svi_notes.md). That's a raw-SVI butterfly
violator. Not directly usable on SSVI (different parameterisation) but
useful as a **`g(k)` detector smoke test** on a raw-SVI surface — confirms
the `g(k)` implementation flags a known-bad surface independent of SSVI
specifics. Out of F3 scope; defer to Slice F3-stretch or later.

---

## 8. Sufficient vs Necessary — Reference Table

| Condition | Type | Statement | Applies to |
|---|---|---|---|
| `θ_T` non-decreasing in T | **Necessary** for calendar arb-free | Monotone ATM term structure | Any SSVI |
| `η·(1+|ρ|) ≤ 2` | Sufficient for calendar arb-free | Thm 4.1 | Power-law SSVI |
| `θ·φ(θ)·(1+|ρ|) ≤ 4` for all θ | Sufficient for butterfly arb-free | Thm 4.2 (i) | Any SSVI (with proper φ) |
| `θ·φ(θ)²·(1+|ρ|) ≤ 4` for all θ | Sufficient for butterfly arb-free | Thm 4.2 (ii) | Any SSVI (with proper φ) |
| `β_R, β_L ≤ 2` | **Necessary** for arb-free (any source) | Lee 2004 | Any IV surface |
| `g(k) ≥ 0` everywhere on slice | **Necessary AND sufficient** for slice butterfly | Durrleman 2010 | Any IV surface |

**Reading the table for F3**:
- We **enforce** the monotone-θ necessary condition via PAV (always).
- We **measure** Thm 4.1 and report (F1 passes with margin).
- We **measure** Thm 4.2 (i)+(ii) per T and report.
- We **measure** g(k) per T on dense grid — this is the load-bearing test.
- We **measure** β_R, β_L per T (PCA-readiness).

The only true assertions in F3 tests:
- Closed-form derivatives match finite-difference to 1e-6 (test #1).
- Detector flags an obviously-broken surface (test #6).
- Thm 4.2 PASS ⇒ Durrleman PASS (test #5, asymmetric — one direction only).

Everything else is **measure-then-report**, not assert-then-skip.

---

## 9. Unit-Test Fixtures (closed-form values, 1e-12 precision)

Use these in `tests/test_fit_no_arbitrage.py` to fix the math.

All values below were generated by:
```python
import math
rho, eta, gamma = -0.6528, 0.8715, 0.5724
def phi(theta): return eta / (theta**gamma * (1+theta)**(1-gamma))
```
Independently recomputed and cross-checked against the audit log. Any
implementation that disagrees with these to worse than 1e-4 has a bug.

**Fixture A — F1-realistic, ATM, mid-tenor**:
```
ρ = -0.6528,  η = 0.8715,  γ = 0.5724
θ_T = 0.025

φ(θ_T) = 0.8715 / (0.025^0.5724 · 1.025^0.4276)
       = 0.8715 / (0.12105 · 1.01062)
       = 7.123599...

At k = 0:
  u   = ρ = -0.6528
  D   = sqrt(0.42615 + 0.57385) = 1.000000
  w   = θ·(1 + 0 + 1)/2 = θ = 0.025
  w_k = θ·φ·ρ           = 0.025 · 7.12360 · (-0.6528) = -0.116258
  w_kk= (θ·φ²/2)·(1-ρ²) = 0.025 · 50.7497 · 0.57385 / 2 = 0.364009
```

**Fixture B — Wing asymptote, large k**:
```
Same params, T such that θ_T = 0.10.

φ(0.10) = 0.8715 / (0.10^0.5724 · 1.10^0.4276)
        = 0.8715 / (0.26763 · 1.04160)
        = 3.125848

β_R = θ·φ·(1+ρ)/2 = 0.10 · 3.125848 · 0.3472 / 2 = 0.054265
β_L = θ·φ·(1-ρ)/2 = 0.10 · 3.125848 · 1.6528 / 2 = 0.258318

Asymptotic agreement (right wing):
  k = 5:    w(k,T)/k = 0.057928   (6.75% above β_R — series tail still O(1/k))
  k = 20:   w(k,T)/k = 0.055144   (1.62% above β_R)
  k = 50:   w(k,T)/k = 0.054614   (0.64% above β_R — well within 1%)
  k = 100:  w(k,T)/k = 0.054439   (0.32% above β_R)
```
Use k=50 for the unit test "w(k)/k → β_R within 1%". The slow convergence
is real, not a bug — the O(1/k) tail is unavoidable.

**Fixture C — Calendar bound metric**:
```
F1 params:  η·(1+|ρ|) = 0.8715 · 1.6528 = 1.44041520   (Thm 4.1, F1 PASS)
F3 must reproduce to 1e-12.
```

**Fixture D — Thm 4.2 (ii) at multiple θ**:
```
F1 params (ρ=-0.6528, η=0.8715, γ=0.5724):

θ = 0.05:
  φ                     = 4.74154
  θ·φ²·(1+|ρ|)          = 0.05 · 22.4822 · 1.6528  = 1.858  (margin 2.14)

θ = 0.025:
  φ                     = 7.12360
  θ·φ²·(1+|ρ|)          = 0.025 · 50.7497 · 1.6528 = 2.097  (margin 1.90)

θ = 0.005:
  φ                     = 18.0489
  θ·φ²·(1+|ρ|)          = 0.005 · 325.7647 · 1.6528 = 2.692 (margin 1.31)

θ = 0.001523  (F1 30d grid value, computed in §5.2):
  φ                     = 35.6950
  θ·φ²·(1+|ρ|)          = 0.001523 · 1274.16 · 1.6528 = 3.207 (margin 0.79)
```
All pass Thm 4.2 (ii). F1 is sufficient-condition arb-free across the
entire grid range. **F3 measures Durrleman to confirm.**

---

## 10. Quick-Reference — F3 Implementation Checklist

A fresh session implementing F3 should:

- [ ] Import `ssvi_w`, `ssvi_phi` from [ssvi.py](../src/volsurface/fit/ssvi.py).
- [ ] Implement `w_k`, `w_kk` from §1.1, §1.2 boxed formulas. **No FD in production code.**
- [ ] Unit-test derivatives vs central FD (`h=1e-5`) to 1e-6 relative (test #1).
- [ ] Compute `β_R, β_L, β_worst` per T from §2 boxed formulas; assert each ≤ 2.
- [ ] Compute Thm 4.2 (i) and (ii) values per T from §5; report pass/fail.
- [ ] Compute Durrleman `g(k)` per T on dense k-grid from §6; report `min_g`, `k_argmin`, `frac_negative`.
- [ ] Cross-check (§6.1): if Thm 4.2 PASS and Durrleman FAIL at same T → test FAILS.
- [ ] Detector smoke test (§7.1): force `γ = 0.95`, confirm Durrleman flags.
- [ ] Calendar: empirical `min Δw` per consecutive T-pair on dense k; report pass/fail.
- [ ] Re-assert Thm 4.1 `η(1+|ρ|) ≤ 2` and `θ_T` monotone (both must pass for F1).

**ADR 0003 Reversal Trigger 2 — F1 expected to pass everywhere**:

Per §5.2, F1 passes Thm 4.2 (i)+(ii) across the entire grid; Durrleman
`g(k) ≥ 0` is expected to confirm at every T. The full set of conditions
that should stop F3 from writing parquet/plots and require human review:

1. Calendar `Δw < 0` anywhere on grid (Thm 4.1 was supposed to guarantee).
2. Durrleman `g(k) < 0` at **any** T (F1 was predicted to pass everywhere
   per §5.2).
3. β_worst > 2 at any T (Lee violation; F1 margin is huge — failure
   indicates a code bug).
4. Closed-form Thm 4.2 PASS together with Durrleman FAIL at same T —
   indicts the code (§6.1 test #5).

If Durrleman fails at short tenors despite the §5.2 prediction: investigate
(a) Durrleman code, (b) whether ATM θ at that date is smaller than
estimated, before triggering Reversal. Do NOT silently absorb.

---

## References (re-touched here)

- Gatheral, J. (2006). *The Volatility Surface*. Wiley. §3 (Durrleman), §4.3 (no-arb).
- Gatheral, J., & Jacquier, A. (2014). Arbitrage-free SVI volatility surfaces.
  *Quantitative Finance* 14(1), 59-71. Thm 4.1, Thm 4.2, eq. 4.5 (power-law φ).
- Roper, M. (2010). Arbitrage free implied volatility surfaces.
  arXiv:1004.3870. R1-R5 conditions.
- Lee, R. (2004). The moment formula for implied volatility at extreme strikes.
  *Mathematical Finance* 14(3), 469-480.
- Durrleman, V. (2010). From implied to spot volatilities.
  *Finance and Stochastics* 14, 157-177.
