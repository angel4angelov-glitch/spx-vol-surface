# FX-Options Extension Note

Companion to the [case study](case_study.md). Sketches how this equity-index pipeline would adapt to FX-options surfaces. Audience: FX-options structurer or desk quant. Honest framing: the FX path is a documented next step, not already-adapted.

---

## What transfers cleanly

Vol-surface construction is asset-class-agnostic at the math layer. Most of the SPX pipeline applies verbatim to FX once input representation is normalised.

- **SVI / SSVI parametric form.** The SSVI surface `w(k, T) = (θ_T / 2) · [1 + ρ·φ(θ_T)·k + √((φ(θ_T)·k + ρ)² + (1 − ρ²))]` is used on FX long-dated smiles with the same fitting machinery. Zeliade quasi-explicit calibration, L-BFGS-B fit of the three globals, isotonic monotonisation of `θ_T`, and the seed-quality guard all carry over.
- **No-arbitrage diagnostics.** Lee, Theorem 4.1, Theorem 4.2, Durrleman g(k) are identical at the math level. The sufficient-vs-necessary truth table is the same. The math note ([`research/ssvi_no_arb_math.md`](../research/ssvi_no_arb_math.md)) applies without modification.
- **PCA factor decomposition.** First-differencing, area-weighted covariance, K-selection by EVR threshold, eigh-vs-SVD cross-check are all asset-class-agnostic. Factor *interpretation* changes (FX decomposes into level / butterfly-curvature / risk-reversal-skew). The machinery does not.
- **Engineering scaffold.** ADR discipline, fail-soft orchestrator, chain-quality gate, audited math note, reversal triggers, idempotent cache, parquet schemas, matplotlib style: all carry over. The 1,289-test regression net is the substrate the FX adaptation would build on.

Roughly 80% of modules touch nothing FX-specific.

---

## What FX does differently

The transferable math layer sits on top of FX-specific representations. That is where the adaptation work is.

- **Delta-strike quoting.** FX vanillas are quoted by delta (10Δ risk-reversal, 25Δ butterfly, ATM), not strike. The first preprocessing step is delta-to-strike inversion via Garman-Kohlhagen. Δ depends on spot, both interest rates, time to expiry, and the volatility itself (implicit). A small nested solve per quoted point replaces SPX's trivial strike-extraction.
- **ATM convention variants.** FX has competing ATM conventions: delta-neutral straddle (DNS, most G10 long-dated), at-the-money forward (ATM-F), and premium-adjusted ATM (EM pairs where premium is paid in the unit-notional currency). Wrong convention introduces a systematic ATM-vol bias of a few tenths of a vol point. Detecting which convention a quote source uses is a real workstream, not a config-file choice.
- **Smile body models: Vanna-Volga and SABR.** On the smile body (between 25Δ wings), FX desks often quote against a [Vanna-Volga](https://en.wikipedia.org/wiki/Vanna-Volga_pricing) repricing of 10Δ/25Δ/ATM, or against a SABR fit. SSVI is used on long-dated FX (`T > 1Y`) where parametric smoothness is an asset. On short-dated FX (`T < 3M`) where quotes are sparse and the body is load-bearing, Vanna-Volga and SABR are more common. A complete FX pipeline runs SSVI as production surface and overlays a Vanna-Volga reprice on the body for vanilla repricing back to broker-quoted three-point smiles.
- **Term-structure drivers.** SPX term-structure responds to event scheduling (FOMC, earnings) and the equity risk premium. FX term-structure responds to rate-differential expectations (central-bank calendars in both legs) and currency-specific event risk. PC2/PC3 interpretation differs; the decomposition machinery does not.

---

## Concrete adaptation steps

Four-step path, in build order:

1. **Delta-to-strike inversion (L2 preprocess).** Implement Garman-Kohlhagen `Δ_call`, `Δ_put`, and forward delta variants. Replace strike-extraction with a per-quote delta-solve. Add `delta_convention ∈ {spot, forward, premium-adjusted}`. **Effort:** 2-3 days. Reuses the existing Newton-Bracketing IV-inversion infrastructure.
2. **ATM convention detection (L2 preprocess).** Read the quote-source schema (Bloomberg OVDV, Refinitiv) for per-pair convention; for new pairs, infer from the ATM quote. Adapt parity regression accordingly. **Effort:** 3-4 days, mostly schema-matching and integration testing.
3. **SSVI fit plus no-arb diagnostics (L3 + L4).** Unchanged from SPX. The fit runs against (k, T) once strike-recovery is FX-aware.
4. **Optional Vanna-Volga overlay on the smile body (L4 secondary).** For short-dated repricing, overlay a 3-point Vanna-Volga reprice of (10Δ-put, ATM, 10Δ-call) on the SSVI smile body in [-0.10, +0.10] log-moneyness. Per-tenor adjustment, not a refit; SSVI remains source of truth for wings and term structure. **Effort:** 4-5 days.

Total: ~**two weeks of focused work**. Smaller than the original three-week build because the L3 / L4 / L5 / L6 / L7 stack carries over unchanged.

---

## What would NOT change

Stating this explicitly bounds the adaptation:

- **ADR discipline.** Same template, same reversal-trigger structure. FX-specific ADRs slot in as 0011 (delta convention) and 0012 (Vanna-Volga overlay) without disturbing the existing ten.
- **Fail-soft multi-date orchestrator.** Unchanged. Per-date parquet schema gets two additional columns (delta convention, ATM convention).
- **Pre-flight chain-quality gate.** Same gate, same `MIN_FITTED_MATURITIES = 5` threshold. FX-quoted-point count per expiry is typically 3 (10Δ-put, ATM, 10Δ-call) plus inner 25Δ pair, so the threshold may shift (e.g., `MIN_QUOTED_POINTS = 3` per expiry), but the gate's role is identical.
- **Math note as audited artefact.** Unchanged.
- **PCA decomposition machinery.** Unchanged. Area weights and K-selection transfer one-for-one.
- **Project-wide matplotlib style.** Unchanged.

The whole point of the original scaffold is that it sits orthogonal to asset class. The FX adaptation is a swap-out at the data-representation layer with everything above it left intact.

---

> **One-line pitch.** Equity-index pipeline built solo end-to-end. FX adaptation is a documented next step, not a re-architecture. Math layer, diagnostics, orchestrator, ADR discipline, and audited no-arb derivations carry over verbatim. The work is at the input-representation layer (delta-strike quoting, ATM conventions) plus the optional Vanna-Volga overlay on the smile body.
