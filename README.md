# VolSurface

Implied volatility surface construction, diagnostics, and PCA decomposition.

See [PROJECT.md](PROJECT.md) for the full project brief and methodology.
See [WORKFLOW.md](WORKFLOW.md) for the development workflow and tooling rationale.

## Quickstart

```bash
# 1. Create and activate a virtual environment
python3 -m venv .venv
source .venv/bin/activate

# 2. Install the package + dev tools
pip install -e ".[dev]"

# 3. Install pre-commit hooks
pre-commit install

# 4. Run the test suite (acceptance tests are xfail until implemented)
pytest

# 5. Run the full pipeline (stub for now)
python scripts/run_pipeline.py
```

## Repository layout

```
src/volsurface/
  ingest/        # L1: data sources (CBOE, OptionMetrics, Polygon)
  preprocess/    # L2: parity-implied forward, filtering
  pricing/       # Black-Scholes inverter, vega, Greeks
  fit/           # L3+L4: SVI per-slice, SSVI, weighting schemes
  diagnostics/   # arbitrage checks (Carr-Madan, Durrleman, Lee bounds)
  dynamics/      # L5: PCA on differenced gridded surfaces
  stress/        # scenario generation + post-shock arbitrage re-check

tests/           # pytest suite (incl. acceptance evals)
scripts/         # one-command pipeline entrypoints
data/            # raw/, interim/, processed/ — all gitignored
reports/         # write-up, figures
```

## Acceptance evals

Defined in `tests/test_acceptance.py`. These are the bar the project must clear before delivery:

- BS inverter accuracy: `|IV(price(σ)) − σ| < 1e-8` over realistic range
- SVI fit quality: in-spread hit rate ≥ 90%, RMSE-IV ≤ 0.5 vol points
- Arbitrage detector: zero false negatives on synthetic arbitrageable surfaces
- PCA stability: top-3 PC loadings cosine-sim ≥ 0.95 across rolling 2-year windows

Run only acceptance tests: `pytest -m acceptance`
