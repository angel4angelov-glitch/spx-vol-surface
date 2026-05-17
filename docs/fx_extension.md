# FX-Options Extension Note

A companion to the [case study](case_study.md), sketching how this equity-index pipeline would adapt to FX-options surfaces. The audience is an FX-options structurer or desk quant: what transfers cleanly, what needs to change, and how much engineering work the adaptation actually is. Honest tone — the FX path is documented as a next step rather than already-adapted.

---

## What transfers cleanly

The vol-surface construction problem is largely asset-class-agnostic at the math layer; most of the SPX pipeline applies verbatim to FX once the input representation is normalised.

- **SVI / SSVI parametric form.** The parametric SSVI surface `w(k, T) = (θ_T / 2) · [1 + ρ·φ(θ_T)·k + √((φ(θ_T)·k + ρ)² + (1 − ρ²))]` is used on FX long-dated smiles in the same shape and with the same fitting machinery. The Zeliade quasi-explicit calibration for per-slice raw SVI, the L-BFGS-B fit of the three SSVI globals under tanh/softplus/sigmoid reparametrisations, the isotonic monotonisation of `θ_T`, and the seed-quality guard all carry over.
- **No-arbitrage diagnostics.** Lee asymptotic bound, Theorem 4.1 calendar (sufficient), Theorem 4.2 butterfly (sufficient), and Durrleman *g(k)* (necessary + sufficient) are identical at the math level. The sufficient-vs-necessary truth table is the same. The math note ([`research/ssvi_no_arb_math.md`](../research/ssvi_no_arb_math.md)) applies to FX SSVI surfaces without modification.
- **PCA factor decomposition.** First-differencing for stationarity, area-weighted covariance on a `(k, T)` grid, K-selection by cumulative-EVR threshold, and the eigh-vs-SVD numerical cross-check are asset-class-agnostic. The factor *interpretation* changes (FX surfaces decompose into level / butterfly-curvature / risk-reversal-skew with different EVR weights and different empirical orderings), but the decomposition machinery does not.
- **Engineering scaffold.** ADR discipline, fail-soft orchestrator, pre-flight chain-quality gate, audited math note, reversal triggers, idempotent per-date cache, per-date and aggregate parquet schemas, project-wide matplotlib style ([`src/volsurface/viz/style.py`](../src/volsurface/viz/style.py)) — all carry over verbatim. The 1,289-test regression net is the substrate the FX adaptation would be built on.

This is the bulk of the codebase — roughly 80 % of the modules touch nothing FX-specific.

---

## What FX does differently

The cleanly-transferable math layer sits on top of FX-specific representations and conventions, and *those* are where the adaptation work is.

- **Delta-strike quoting.** FX vanillas are typically quoted by delta — 10Δ risk-reversal, 25Δ butterfly, ATM — rather than by strike. The first preprocessing step on an FX chain is the delta-to-strike inversion via Garman–Kohlhagen Δ formulas, which depend on the spot, both foreign and domestic interest rates, time to expiry, and the volatility itself (implicit). This is a small nested solve per quoted point and replaces the strike-extraction step that on SPX is trivial.
- **ATM convention variants.** FX has several competing ATM conventions: delta-neutral straddle (DNS, most G10 long-dated), at-the-money forward (ATM-F), and premium-adjusted ATM (used in some emerging-market pairs where the premium is paid in the same currency as the unit notional). Choosing the wrong one introduces a systematic ATM-vol bias of a few tenths of a vol point. Detecting which convention a quote source uses (and adapting the parity regression accordingly) is a real workstream rather than a config-file choice.
- **Smile body models — Vanna–Volga and SABR.** On the body of the smile (between the 25Δ wings) FX desks often quote against a [Vanna–Volga](https://en.wikipedia.org/wiki/Vanna-Volga_pricing) repricing of the 10Δ/25Δ/ATM market, or against a SABR fit calibrated to those three points. SSVI is used on long-dated FX (`T > 1Y`) where the parametric form's smoothness is an asset; on short-dated FX (`T < 3M`) where the market quotes are sparse and the body is the load-bearing region, Vanna–Volga / SABR are more common. A complete FX pipeline runs SSVI as the production surface and overlays a Vanna–Volga reprice on the body for vanilla repricing back to broker-quoted three-point smiles.
- **Term-structure drivers.** SPX term-structure responds dominantly to event scheduling (FOMC, earnings, geopolitical) and to the equity risk premium. FX term-structure responds dominantly to rate-differential expectations (central-bank meeting calendars in both legs of the pair) and to currency-specific event risk. The PC2 / PC3 factor *interpretation* (which axis loads first after Level) is different; the *decomposition machinery* is not.

---

## Concrete adaptation steps

A four-step path to an FX-adapted pipeline, in build order:

1. **Delta-to-strike inversion (L2 preprocess).** Implement Garman–Kohlhagen `Δ_call`, `Δ_put`, and forward delta variants. Replace the strike-extraction step with a per-quote delta-solve. Add a config field for `delta_convention ∈ {spot, forward, premium-adjusted}`. **Estimated effort:** 2–3 days. Reuses every line of the existing IV-inversion infrastructure (Newton-Bracketing on the IV → price map).
2. **ATM convention detection (L2 preprocess).** Read the quote-source schema (e.g., Bloomberg `OVDV`, Refinitiv) for the per-pair convention; for new pairs, infer from the convention used at the ATM quote. Adapt the put-call parity regression to use the inferred convention (the regression now solves for the forward consistent with the *quoted ATM strike under that convention*, not the trade-time spot forward). **Estimated effort:** 3–4 days, mostly schema-matching and integration testing.
3. **SSVI fit + no-arb diagnostics (L3 + L4).** Unchanged from the SPX pipeline. The fit runs against (k, T) once the strike-recovery step is FX-aware. The four no-arb tests run against the fitted surface without modification.
4. **Optional Vanna–Volga overlay on the smile body (L4 secondary).** For short-dated repricing, overlay a Vanna–Volga 3-point reprice of the (10Δ-put, ATM, 10Δ-call) market on the SSVI smile body in the [−0.10, +0.10] log-moneyness range. The overlay is a per-tenor adjustment, not a refit; the SSVI surface remains the source of truth for the wings and the term structure. **Estimated effort:** 4–5 days; reuses the existing per-date persistence and aggregate-parquet schema.

Total adaptation, ground-up, is on the order of **two weeks of focused work** — substantially smaller than the original three-week build because the entire L3 / L4 / L5 / L6 / L7 stack carries over without modification.

---

## What would NOT change

Worth stating explicitly so the adaptation is bounded:

- **ADR discipline** — same template, same reversal-trigger structure. An FX-specific ADR would slot in as 0011 (delta convention) and 0012 (Vanna–Volga overlay) without disturbing the existing ten.
- **Fail-soft multi-date orchestrator** — unchanged. The per-date parquet schema gets two additional columns (delta convention, ATM convention); everything else is the same.
- **Pre-flight chain-quality gate** — same gate, same `MIN_FITTED_MATURITIES = 5` threshold; the FX-quoted-point count per expiry is typically 3 (10Δ-put, ATM, 10Δ-call) plus the inner 25Δ pair, so the threshold may shift to e.g. `MIN_QUOTED_POINTS = 3` per expiry, but the gate's role is identical.
- **Math note as audited artefact** — unchanged.
- **PCA decomposition machinery** — unchanged. Area weights and the K-selection rule transfer one-for-one.
- **Project-wide matplotlib style** — unchanged.

The whole point of the original engineering scaffold is that it sits orthogonal to asset class. The FX adaptation is a swap-out at the data-representation layer with everything above it left intact.

---

> **One-line pitch.** Equity-index pipeline built solo end-to-end; FX adaptation is a documented next step rather than a re-architecture. The math layer, the diagnostics, the orchestrator, the ADR discipline, and the audited no-arb derivations all carry over verbatim; the work is at the input-representation layer (delta-strike quoting, ATM conventions) and the optional Vanna–Volga overlay on the smile body.
