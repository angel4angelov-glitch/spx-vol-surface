# ADR 0006 — Default Weighting Scheme for SVI Calibration

## Status
Accepted on 2026-05-11.

## Context

[PROJECT.md §5 week 7](../../PROJECT.md) and [PROJECT.md §7 deliverable #2](../../PROJECT.md) make the **quantitative comparison of weighting schemes** the headline deliverable. That comparison cannot begin until weeks 4–6 have a baseline fit on every slice — and the baseline needs *a* default. This ADR fixes that default; **it does not pre-decide the week-7 comparison.**

[research/oss_survey.md §"Synthesis #1"](../../research/oss_survey.md): **loss space matters more than optimiser choice.** Public implementations make at least one of:
- Uniform on **prices** ([`thedatabeat/SVI`](../../research/oss_survey.md)) — ATM-dollar dominates, wings get effectively zero weight. Wings are where Lee (2004) bounds bite and where SPX skew lives. Rejected outright.
- Uniform on **total variance** ([`yifandill`](../../research/oss_survey.md)) — no spread or liquidity gating; wide-spread quotes pull the fit.
- Ad-hoc Gaussian on log-moneyness ([yifandill DE](../../research/oss_survey.md)) — not principled, not auditable.
- **Vega + spread + volume with measurement-quality gating** ([`Open-Lemma/OIPD`](../../research/oss_survey.md)) — the gold-standard pattern.

## Options Considered

| Scheme | `w_i` | Failure mode |
|---|---|---|
| (a) Uniform | `1` | Wings drowned; ATM dominates when spreads vary |
| (b) Vega | `S·φ(d_1)·√T` | Wide-spread quotes still weighted high |
| (c) Spread-only | `1 / max(half_spread_i, ε)` | Deep-OTM with tight spread can swamp |
| (d) Vega × spread (auditable fallback) | vega/spread → vega → uniform | OIPD pattern; implementation complexity |
| (e) (d) + Huber on residual | as (d), Huber loss | Threshold `δ` must adapt to data scale |

## Decision

**Option (e). Vega-spread-weighted Huber loss on total-variance residuals, with an auditable fallback chain.** Fitting in `w`-space matches the [Gatheral–Jacquier (2014)](../../research/svi_notes.md) calibration convention and is consistent with [ADR 0005](0005_differencing_stationarity.md)'s `w`-native PCA.

### Unit convention (critical — declared once, applied everywhere)

All residuals, spreads, and thresholds in this ADR are in **total-variance (`w`) units**. The half-spread used below is **not** the raw IV half-spread in vol-points; it is the IV half-spread converted to `w`-space via the chain-rule mapping:

```
half_spread_i^{(w)} := 2 · σ̂_market_i · T · half_spread_i^{(IV)}
```

(from `w = σ²·T ⇒ Δw ≈ 2σ·T·Δσ`). The conversion is computed once in the BS-inverter pass, alongside `σ̂_market_i` and `vega_i`, and stored as a column in the per-slice quote dataframe. Without this conversion, the Huber threshold and the weight denominator would silently differ by ~8× between 30d and 2y. This is the unit ambiguity the OIPD code resolves implicitly; we resolve it explicitly.

### Formal specification

Per slice `(date, expiry T)`:

- **Residual.** `r_i := w_model(k_i; χ) − w_market(k_i)`, where `w_market(k_i) := σ̂_market(k_i)² · T`.
- **Weight, computed once per quote, frozen for the fit**:
  ```
  w_i := vega_i^{(w)} / max(half_spread_i^{(w)}, ε_spread)     [primary]
  w_i := vega_i^{(w)}                                          [fallback A — spread missing or > 50% of mid in price-space]
  w_i := 1                                                     [fallback B — vega_i^{(w)} below vega_floor]
  ```
  with `vega_i^{(w)} := ∂w/∂σ² · ∂σ²/∂σ · vega_i^{(IV)} = T · vega_i^{(IV)}` (i.e., total-variance vega = `T × IV-vega`). `ε_spread = 1e−6` in `w`-units. `vega_floor = 1e−6`. Every fallback is logged: `weighting_source ∈ {vega_spread, vega, uniform}`, `fallback_reason ∈ {ok, spread_missing, spread_wide, vega_below_floor}`.
- **Normalisation.** Weights normalised so `mean(w_i) = 1` over surviving quotes, then clipped to `[1e−3, 25]`. **Log `clip_active_frac` per slice** (fraction of quotes hitting either bound) — protects against the silent failure mode where the clip is binding for most quotes in a uniform-spread regime.
- **Loss — weighted Huber:**
  ```
  L(χ) := Σ_i  w_i · ρ_δ(r_i)
  ρ_δ(r) =  (1/2)·r²              if |r| ≤ δ
            δ·(|r| − δ/2)         if |r| > δ
  ```
- **Huber threshold `δ`, adaptive per slice, in `w`-units:**
  ```
  δ := max( 0.01 · median(w_market_i),
            0.5  · median(half_spread_i^{(w)})  )
  ```
  Both arguments are in `w`-units (per the unit convention above), so the comparison is dimensionally consistent. The 1% floor catches low-vol back-month slices where *modelling* noise dominates spread noise; the 0.5×spread floor catches stressed front-week slices where spread noise dominates modelling noise. `δ` is logged per fit.

### Spread / quote filters (applied before weights)
- `bid ≤ 0` (zero-bid noise, [PROJECT.md §2](../../PROJECT.md));
- `(ask − bid) / mid > 0.5` (spread > 50% of mid — informational only, not transactable);
- `volume = 0` **and** `open_interest = 0` (dead contract);
- `mid < intrinsic + 1 tick` **or** `mid > S + 1 tick` (out-of-domain — BS inversion will reject; remove pre-emptively).

These filters live in the calibration layer, not ingest; the [ADR 0001](0001_data_source.md) raw store is preserved untouched.

### Vega convention
`vega_i^{(IV)} := S · φ(d_1,i) · √T` evaluated at `(K_i, T, F̂(T), D̂(T), σ̂_market_i)` using forward/discount from [ADR 0002](0002_forward_discount.md). Computed **once** with the inverted `σ̂_market_i`, not re-evaluated per optimiser step. Iterative re-weighting (vega at `σ_model`) introduces a fit-weight feedback loop — deferred future experiment; document if the default changes.

### What this ADR does *not* fix
- Whether (e) beats uniform / vega-only / spread-only on SPX. That is the [PROJECT.md §5 week 7](../../PROJECT.md) deliverable: same solver, same multi-start, table of `(scheme × {RMSE-vol, in-spread hit, butterfly violations, parameter volatility, fit time})`.
- Penalty weights for the soft no-arb constraints (butterfly, call-spread, envelope, smile-floor) — un-commented in OIPD defaults ([research/oss_survey.md §3 anti-pattern](../../research/oss_survey.md)); needs its own calibration note before any production run.

## Consequences

### We get
- An auditable, OIPD-grade default with **unambiguous units** (the explicit `w`-space declaration), so the week-7 comparison can swap losses without re-deriving conversion factors.
- A Huber robustness layer: a single crossed quote doesn't ruin a slice. The flag `|r_i| > δ` surfaces bad prints for review, not for silent rejection.
- An explicit fallback chain logged per quote — and `clip_active_frac` per slice — so the week-7 comparison includes a "fraction-on-primary-weight" *and* a "clip-binding-rate" diagnostic.
- Weighting that respects Lee's wing-slope structure ([research/no_arb_notes.md §4](../../research/no_arb_notes.md)): vega weights up ATM where price-PnL lives, but does not drown the wings where the no-arb constraints bite.

### We forgo
- Simplicity. Uniform-on-`w` is a one-liner. (e) requires the unit conversion, a fallback decision tree, a per-slice adaptive `δ`, and per-quote diagnostic columns.
- Direct comparability with the literature's simplest baseline. The week-7 table includes uniform as comparator.
- Iteratively re-weighted vega (deferred experiment).

### We must handle
- Vega depends on `σ̂_market_i` from the BS inverter ([PROJECT.md §5 week 3](../../PROJECT.md)) and the chain-rule conversion. Both live downstream of inversion; never before.
- Spread-quality gating depends on separate bid/ask ingestion. [ADR 0001](0001_data_source.md) provides this; this ADR cannot be adopted without it.
- Per-slice `δ` is data-dependent. Log `δ` per fit so reproductions are forensically traceable.

## Reversal triggers
1. **Week-7 comparison table shows uniform or vega-only Huber beats (e)** on (RMSE-vol AND in-spread hit AND parameter volatility) across SPX 2019–2024. Replace default with winner.
2. **Fallback rate > 25% of quotes on > 5% of slices.** Vega-spread primary is structurally unreachable — investigate ingestion before changing scheme.
3. **`clip_active_frac > 25%` on > 10% of slices** in any sub-period. Recalibrate the clip bounds `[1e-3, 25]` for SPX-specific weight distribution; the OIPD numbers were calibrated on a different dataset.
4. **Huber `δ` hits the `0.01·median(w_market)` floor on > 50% of slices** in extended low-vol regimes. The modelling-noise floor is mis-set; recalibrate (e.g., 0.5% or per-maturity floor).
5. **Downstream needs un-weighted RMSE** for direct hedging-PnL attribution. Add an un-weighted column to diagnostics; **do not change the fit loss.**
