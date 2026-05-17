# VolSurface

Daily SPX implied-vol surfaces, four no-arbitrage diagnostics, PCA factor decomposition. OptionMetrics IvyDB US via WRDS, 2023 to 2025.

![SSVI hero figure for SPX on 2024-12-31](docs/figures/ssvi_hero_2024-12-31.png)

*SSVI fit on SPX, 2024-12-31. ρ = -0.617, η = 1.285, γ = 0.489.*

## What it does

Fits an arbitrage-free σ(k, T) per [Gatheral and Jacquier (2014)](https://arxiv.org/abs/1204.0646). Runs four no-arb checks: Lee, Theorem 4.1, Theorem 4.2, Durrleman. Decomposes the dynamics into principal components on first-differenced log-IV per [Cont and da Fonseca (2002)](https://www.tandfonline.com/doi/abs/10.1088/1469-7688/2/1/304).

## Headline result

PCA on 354 trading days x 18 cells gives **K = 2, 94.0% cumulative variance** (PC1 = 84.6%, PC2 = 9.3%). PC2 came out Term, not Skew, inverting Cont and da Fonseca's canonical SPX order. [Case study §6](docs/case_study.md) names two drivers.

![PCA summary](docs/figures/pca_summary.png)

## Methodology

- **Ingest.** OptionMetrics IvyDB US via WRDS ([ADR 0007](docs/adr/0007_data_source_revisited.md)).
- **Preprocess.** Put-call parity for forward and discount ([ADR 0002](docs/adr/0002_forward_discount.md)). Newton-Bracketing IV inversion.
- **Calibrate.** Per-slice raw SVI via Zeliade QE as diagnostic, SSVI in production ([ADR 0003](docs/adr/0003_fitting_strategy.md)).
- **No-arb.** Lee, Thm 4.1 calendar, Thm 4.2 butterfly, Durrleman g(k).
- **PCA.** First-differenced log-IV ([ADR 0005](docs/adr/0005_differencing_stationarity.md)) on an area-weighted 18-cell sub-grid ([ADR 0004](docs/adr/0004_pca_grid.md)).

## Engineering callouts

- **Math note as audited artefact.** SSVI no-arb derivatives derived on paper, audited twice, cross-checked against the live calibration. Match to four significant figures. See [`research/ssvi_no_arb_math.md`](research/ssvi_no_arb_math.md).
- **Sufficient vs necessary truth table.** Theorem 4.2 is sufficient for butterfly arbitrage absence. Durrleman g(k) is necessary and sufficient. The pipeline encodes the asymmetric implication.
- **σ-floor pathology, diagnosed not silenced.** Trigger-2 fired on 22.8% of dates. 98.2% of fires co-occur with a σ-floor seed-quality flag. See [`research/2024-06-28_investigation.md`](research/2024-06-28_investigation.md).

## Repository

| Path | Contents |
|---|---|
| [`src/volsurface/`](src/volsurface/) | Pipeline modules |
| [`docs/adr/`](docs/adr/) | 10 ADRs |
| [`docs/case_study.md`](docs/case_study.md) | Full write-up |
| [`docs/fx_extension.md`](docs/fx_extension.md) | FX adaptation note |
| [`research/`](research/) | Math note, OSS survey, investigations |
| [`scripts/`](scripts/) | Pipeline, PCA, plot entry points |
| [`tests/`](tests/) | 1,289 passing |

## Reproducibility

1. `git clone <repo-url> volsurface && cd volsurface && python3 -m venv .venv && source .venv/bin/activate`
2. `pip install -e ".[dev]"`
3. Authenticate WRDS, then `python scripts/fetch_wrds.py --start 2023-09-01 --end 2025-08-29`.
4. `python scripts/run_pipeline.py --auto-discover && python scripts/run_pca.py`

**WRDS caveat.** Ingest needs a WRDS subscription. Downstream stages run from persisted parquets. A `yfinance` fallback exists for offline smoke-testing.

## Status

Pipeline complete (F1 through I), write-up complete (J). Stress scenarios and the FX adaptation are future work. See [`docs/case_study.md`](docs/case_study.md) for the full write-up.
