# ADR 0002 — Forward & Discount Curve Strategy

## Status
Accepted on 2026-05-11.

## Context

Every implied vol in the project is the unique root of `BS(σ; K, T, F(T), D(T)) = mid_price`. **Get `F(T)` wrong by a basis point and your `(a, ρ, m)` are biased** ([research/svi_notes.md §8b critique #6](../../research/svi_notes.md)). None of the three primary SVI papers (Gatheral 2004, Zeliade 2009, Gatheral–Jacquier 2014) discuss forward extraction; it is upstream of everything they write about. We have to choose — and document — where `F(T)` and `D(T)` come from on every snapshot.

[ADR 0001](0001_data_source.md) deferred this decision to here. [PROJECT.md §2 "What's actually hard"](../../PROJECT.md) lists forward extraction first; [PROJECT.md §6 anti-patterns #2 and #3](../../PROJECT.md) name "Treasury rates as the discount curve" and "vendor dividend yield" as standing failure modes.

## Options Considered

| Option | `F(T)` source | `D(T)` source |
|---|---|---|
| (a) **Parity-implied per expiry** | Regress `(C − P)` on `K` within the chain | Same regression |
| (b) **External curves + dividends** | Spot · `e^((r−q)T)` with `q` from a vendor dividend forecast | SOFR OIS bootstrapped from FRED |
| (c) **Hybrid** | (a) when the chain supports it; (b) as flagged fallback | (b) for the cross-check; (a) primary |

### Evaluation
- **(a)** reads the *market's* forward and discount off its own quotes via put-call parity ([research/no_arb_notes.md §1.3](../../research/no_arb_notes.md)): `C − P = D(T)(F(T) − K)`. A weighted linear regression of `C − P` on `K` recovers `D = −slope`, `F = −intercept/slope`. Direct, closed-form, exact up to quote noise. **Cost**: requires a non-trivial set of (call, put) pairs at common strikes bracketing ATM. Long-dated, illiquid weeklies can run thin.
- **(b)** is "cleaner" in a theoretical sense (rates and dividends *separated* from option prices) but is the wrong default: SOFR is the right discount only if every participant agrees on it for *this* underlying *today*; a vendor's "dividend yield" for SPX is a backward-looking estimate from ex-div history and drifts from the market's actual forward every quarter. Using (b) makes parity tests of your own chain fail *systematically* rather than catch data errors — turning what should be a quote-quality diagnostic into baked-in bias.
- **(c)** is the honest compromise: parity primary, external fallback when the chain is too thin to support the regression, with the fallback explicitly flagged.

## Decision

**Parity-implied `F(T)` and `D(T)` per (date, expiry) — Option (c) in effect.**

Specification:

1. **Regression.** For each (date, expiry T) slice, take every strike K with both call and put quotes. Form pairs `y_i = C_mid(K_i) − P_mid(K_i)`. Fit `y_i = α + β · K_i` by **weighted least squares**, weights `w_i = 1 / (half_spread_{C,i} + half_spread_{P,i})²`. Recover `D̂(T) = −β̂`, `F̂(T) = −α̂ / β̂`.
2. **Outlier handling.** Drop pairs with normalised residual `|y_i − ŷ_i| / σ̂_i > 3` and re-fit once. Hard-fail the slice if a second pass still flags > 5% of pairs.
3. **Inclusion floor.** Minimum **N = 6 paired strikes**, at least 2 on each side of spot. Strikes with `min(bid_C, bid_P) ≤ 0` excluded.
4. **Fallback (when N < 6, regression hard-fails, or `D̂` is outside the sanity band).** The sanity band is `D̂(T) ∈ (exp(−0.10·T), 1.005)` per expiry — i.e., implied continuously-compounded rate in `[−50 bp, +10%]`. The 10% upper rate is two standard deviations above the highest annualised SOFR observed over 2013–2026 (peak ~5.4% in 2023); the small negative-rate floor accommodates the SOFR-near-zero / GC-special-cheapness regime of 2020–2021 without admitting a sign-flipped regression.
   - **Single-fallback case** (one isolated expiry fails, neighbours valid): `D̂(T)` linear in `log T` from the two nearest valid expiries on the same date; `F̂(T) = S · exp((r̂(T) − q̂(T)) · T)` with `r̂` from SOFR OIS bootstrap (FRED) and `q̂_n := r̂_n − log(F̂_n / S) / T_n` interpolated from valid neighbours' parity-implied dividend yields. Tag `forward_source = "fallback_single"`.
   - **Multi-fallback case** (two or more *adjacent* expiries fail simultaneously, breaking the `q̂` interpolant): use `r̂` from SOFR OIS for *all* affected expiries and `q̂` from an out-of-band SPX dividend-yield reference series (FRED `SP500DIV` / WSJ daily). Tag `forward_source = "fallback_external_multi"`. This explicitly avoids the bootstrap circularity where each fallback expiry's `q̂` would depend on a neighbouring fallback expiry's `F̂`.
   - **All fallback slices** are excluded from the PCA-eligible grid ([ADR 0004](0004_pca_grid.md)) until parity-recoverable.
5. **Cross-check (non-gating).** Every snapshot logs `(F̂_parity − F̂_external) / F̂_parity` per expiry. Investigate any deviation > 25 bp at T < 1y; warn-only at T ≥ 1y.

## Consequences

### We get
- Per-date, per-expiry `F̂(T)`, `D̂(T)` consistent with the market's own quotes. The downstream `k = log(K/F̂)` is the same coordinate the market is pricing in.
- A single primary source of truth so the SVI fits ([ADR 0003](0003_fitting_strategy.md)) and the PCA grid ([ADR 0004](0004_pca_grid.md)) operate on the same `k`-axis.
- A meaningful parity-residual diagnostic per quote: any `K` with `|C − P − D̂(F̂ − K)| > 3·(half_spread_C + half_spread_P)` after the regression is a flagged *data error*, not a market anomaly ([research/no_arb_notes.md Test 3](../../research/no_arb_notes.md)).

### We forgo
- Independence between curves and chain. If parity is wrong, it is *our* parity, and any downstream test of "is this chain self-consistent?" tautologically passes. Mitigation: cross-check (5).
- A clean theoretical separation between rates, dividends, and option prices. Practitioners care more about consistency than separation; this ADR follows that practitioner default.

### We must handle
- The regression is the **week 2 deliverable** in [PROJECT.md §5](../../PROJECT.md). Without it, weeks 3–10 are biased.
- SOFR OIS bootstrap from FRED for the fallback path. `pandas_datareader` plus a minimal cubic-spline bootstrap; plumbing, not modelling.
- Expect roughly 10–20% of expiries to land on the fallback in 2013–2015 (early dataset, thinner long-dated SPXW coverage); near-zero by 2020+.

## Reversal triggers

1. **Parity regression R² < 0.99 on > 5% of slices.** Either crossed quotes dominate or spreads are too wide to support the readoff. Promote (b) to primary; keep parity as a one-sided cross-check.
2. **Cross-check deviation > 25 bp at T < 1y on > 10% of dates.** Indicates the chain's forward decoupling from external curves — investigate (venue feed errors? exotic ex-div?) *before* switching defaults.
3. **`D̂(T)` outside the sanity band on > 1% of (date, expiry) slices.** Indicates either regression numerics break (crossed quotes, mis-mapped K) or a regime change in rates. Investigate before adjusting the band.
4. **SPX dividend regime change** (e.g., a move to monthly cycles, or a structural shift in ex-div timing) that breaks the linearity assumption. Re-derive the regression with a term structure of expected dividends.
5. **Project scope expands to single-name options** ([PROJECT.md §3.1](../../PROJECT.md) stretch). Discrete dividends + American exercise break the parity-regression assumption; this ADR must be re-done before any single-name fit.
