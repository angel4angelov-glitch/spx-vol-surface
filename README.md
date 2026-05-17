# VolSurface

Implied volatility surface construction, no-arbitrage diagnostics, and PCA factor decomposition for SPX options (OptionMetrics IvyDB US via WRDS, 2023–2025).

![SSVI surface for SPX on 2024-12-31 — 3D fitted surface + smile cross-sections at six standard tenors](docs/figures/ssvi_hero_2024-12-31.png)

*SSVI calibration on SPX, 2024-12-31. Left: 3D fitted total-variance surface in (log-moneyness, tenor). Right: smile cross-sections at six standard tenors with market quotes overlaid. Three global parameters: ρ = −0.617, η = 1.285, γ = 0.489. Source: OptionMetrics IvyDB US via WRDS.*

## What it does

Takes daily SPX option chains, fits a smooth arbitrage-free surface σ(k, T) using SSVI per [Gatheral–Jacquier (2014)](https://arxiv.org/abs/1204.0646), runs four no-arbitrage diagnostics (Lee, Theorem 4.1, Theorem 4.2, Durrleman), and decomposes the dynamics into principal components on first-differenced log-IV per [Cont–da Fonseca (2002)](https://www.tandfonline.com/doi/abs/10.1088/1469-7688/2/1/304).

## Headline result

PCA over 354 trading days × 18 surface cells (post-trigger-2 filter, ADR-0004-amended sub-grid) reduces to **K = 2 components capturing 94.0 % of cumulative variance** (PC1 = 84.6 %, PC2 = 9.3 %). Factor structure: PC1 = Level, **PC2 = Term, PC3 = Skew** — the PC2/PC3 ordering inverts the Cont–da Fonseca canonical reference. Two plausible drivers (calm-vol H window 2023–2025, and sub-grid asymmetry from the 730d-sparse coverage) are documented in the [case study §6](docs/case_study.md).

![PCA summary — scree, top-3 loadings, factor scores, reconstruction sanity](docs/figures/pca_summary.png)

## Methodology summary

- **Ingest** — OptionMetrics IvyDB US via WRDS ([ADR 0007](docs/adr/0007_data_source_revisited.md)); SOFR-OIS discount curve; NYSE calendar.
- **Preprocess** — put-call parity regression for forward + discount ([ADR 0002](docs/adr/0002_forward_discount.md)); Newton-Bracketing IV inversion.
- **Calibrate** — Zeliade quasi-explicit per-slice raw SVI (diagnostic) + SSVI (production), per [ADR 0003](docs/adr/0003_fitting_strategy.md).
- **No-arb** — Lee wing asymptotic, Theorem 4.1 calendar (sufficient), Theorem 4.2 butterfly (sufficient), Durrleman *g(k)* (necessary + sufficient).
- **Orchestrate** — fail-soft per-date pipeline with idempotent cache and pre-flight chain-quality gate ([ADR 0008](docs/adr/0008_chain_quality_gate.md)).
- **PCA** — first-differenced log-IV ([ADR 0005](docs/adr/0005_differencing_stationarity.md)) on area-weighted 18-cell sub-grid ([ADR 0004](docs/adr/0004_pca_grid.md)).

## Engineering decisions worth noting

- **Math note as audited artefact.** SSVI no-arbitrage derivations were written, audited, and numerically cross-checked in [`research/ssvi_no_arb_math.md`](research/ssvi_no_arb_math.md) before any production code; predictions matched the live calibration to four significant figures.
- **Sufficient vs necessary truth table.** Theorem 4.2 is *sufficient* for butterfly arbitrage absence; Durrleman *g(k) ≥ 0* is *necessary and sufficient*. The pipeline encodes the asymmetric implication explicitly — a distinction commonly glossed in open-source SVI implementations.
- **σ-floor pathology investigation.** When the 22.8 % trigger-2 fire rate exceeded the 5–15 % band predicted in pre-H research, the mechanism was diagnosed end-to-end in [`research/2024-06-28_investigation.md`](research/2024-06-28_investigation.md) rather than silenced. 98.2 % of trigger-2 fires co-occur with the σ-floor seed-quality flag.

## Repository tour

| Path | Contents |
|---|---|
| [`src/volsurface/`](src/volsurface/) | Pipeline modules (ingest, preprocess, pricing, fit, diagnostics, dynamics, viz) |
| [`docs/adr/`](docs/adr/) | 10 architectural decision records, numbered chronologically |
| [`docs/case_study.md`](docs/case_study.md) | 4–6 page write-up of methodology, results, and limitations |
| [`docs/fx_extension.md`](docs/fx_extension.md) | FX-options adaptation note |
| [`docs/figures/`](docs/figures/) | Headline plots referenced from README and case study |
| [`research/`](research/) | Math derivations, OSS survey, literature notes, investigations |
| [`reports/`](reports/) | Per-slice validation and run reports |
| [`scripts/`](scripts/) | One-command entry points for fetch, pipeline, PCA, plotting |
| [`tests/`](tests/) | pytest suite (1,289 passing, 157 skipped on platform-conditional paths) |
| [`src/volsurface/viz/`](src/volsurface/viz/) | Project-wide matplotlib style ([`style.py`](src/volsurface/viz/style.py)) |

## Reproducibility

```bash
# 1. Clone and create a venv
git clone <repo-url> volsurface && cd volsurface
python3 -m venv .venv && source .venv/bin/activate

# 2. Install (package + dev tools)
pip install -e ".[dev]"

# 3. Authenticate WRDS (one-time Duo-2FA; ~/.pgpass for headless re-runs)
#    See research/oss_survey.md and scripts/fetch_wrds.py for setup.

# 4. Fetch raw chains for the H window
python scripts/fetch_wrds.py --start 2023-09-01 --end 2025-08-29

# 5. Run the end-to-end pipeline (calibration + no-arb + per-date persistence)
python scripts/run_pipeline.py --auto-discover

# 6. Run PCA on the aggregate
python scripts/run_pca.py

# 7. Generate the hero figure for a date
python scripts/plot_ssvi_surface.py --date 2024-12-31 --layout combined
```

**Reproducibility caveat:** the data layer requires a WRDS subscription (academic or institutional). Third parties without WRDS access cannot reproduce the ingest step, but every downstream stage operates on the persisted parquets and is reproducible from those. A `yfinance` fallback path exists for offline smoke-testing (see [`src/volsurface/ingest/yfinance_sample.py`](src/volsurface/ingest/yfinance_sample.py)); it does not give historical depth and is not a substitute for the production source.

## Status

Pipeline complete (slices F1 through I — calibration, diagnostics, multi-date orchestration, PCA). Write-up: slice J ([`docs/case_study.md`](docs/case_study.md)). Stress scenarios on factor shocks and the FX-extension implementation are future work.

## Further reading

- [`docs/case_study.md`](docs/case_study.md) — full methodology, results, and limitations write-up.
- [`docs/fx_extension.md`](docs/fx_extension.md) — what would change to adapt this to FX-options surfaces.
- [`PROJECT.md`](PROJECT.md) — internal project brief, methodology rationale, and slice-by-slice trajectory.
