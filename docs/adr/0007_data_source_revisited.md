# ADR 0007 — Production Data Source Revisited

## Status
Accepted 2026-05-11. **Supersedes [ADR 0001](0001_data_source.md)** (Databento) for production. ADR 0001 stands as a record of the original decision and the candidate evaluation; this ADR replaces its Decision.

**Amended 2026-05-13** after the WRDS-ingest slice empirically inspected the OptionMetrics tables: the *raw market chain* lives in `optionm.opprcd<YYYY>` (with `best_bid`, `best_offer`, `am_settlement`, `cp_flag`, `impl_volatility`), not in `optionm.stdopd<YYYY>` as originally written. `stdopd*` is the *standardised interpolated* dataset (no raw bid/ask, no `am_settlement` flag) and is unsuitable as the production input. References below corrected; the original table name was inferred from naming convention rather than schema inspection.

## Context
ADR 0001 chose Databento as the production source on the (then-implicit) assumption of a £30–500 data budget. After Phase 0 a tighter constraint surfaced:

- Hard budget: ~£20 maximum on data for the entire project.
- WRDS institutional subscription confirmed (university account):
  - **OptionMetrics IvyDB US** (full subscription, 25 product items) — coverage 1996-present.
  - **Cboe Options** (full, 7 items) — independent cross-check source.
  - OptionMetrics Sample / Cboe Sample also available for cheap query development.
- Total cost of using these on WRDS: **£0**.

The Databento decision in ADR 0001 was sound for the assumed budget; with WRDS access confirmed it is no longer the right choice.

## Decision

**Primary production source**: OptionMetrics IvyDB US via WRDS.

- Tables used:
  - `optionm.opprcd<YYYY>` — Option Price File (raw market chain: `best_bid`, `best_offer`, `am_settlement`, `cp_flag`, `impl_volatility`; daily, per year). **Note**: an earlier draft of this ADR named `optionm.stdopd<YYYY>` here — that table is the *standardised interpolated* dataset and lacks raw bid/ask + `am_settlement`; it cannot serve as the production fit input.
  - `optionm.secprd<YYYY>` — Security Price File (underlying spot)
  - `optionm.zerocd<YYYY>` — Zero-coupon yield curve (discount curve fallback per ADR 0002)
  - `optionm.volsurfd<YYYY>` — pre-computed volatility surface (**validation only — never as input to fit**)
  - `optionm.dividend<YYYY>` — dividend forecasts (relevant only if single-name extension)
- SPX identifier: `secid` to be looked up on first connection (commonly ~108105 — verify).
- Access mechanism: Python `wrds` client; `.pgpass` credential cache after first authenticated session; Duo 2FA on first auth per session window.

**Validation source**: Cboe Options via WRDS for cross-check on a small sample of trading dates (5–10 days). Confirms IvyDB pricing matches exchange data within expected bid/ask noise.

## Consequences

**We get**:
- Zero data cost — entire £20 budget intact for any future incidental need.
- Coverage from 1996 — far longer than Databento's OPRA (~2020+) or any free alternative.
- Built-in IVs and Greeks for **independent cross-validation** of our own inverter (Week 3 acceptance test gains an extra check).
- Standardised academic schema — results reproducible by anyone with WRDS access.
- The WRDS `volsurfd*` table provides a pre-fit reference surface — valuable for the in-spread / RMSE acceptance metrics (R08).

**We forgo**:
- Tick-level intraday data (Databento's strength). The project does not need this.
- A clean modern REST API. WRDS uses Postgres-flavoured SAS conventions; ingest must rename columns to canonical schema.

**We must handle**:
- WRDS Duo 2FA on first session per window (uni-enforced; `.pgpass` minimises but does not eliminate).
- SAS column conventions in `opprcd*` (e.g., `am_settlement`, `cp_flag`, `best_bid`, `best_offer`, `impl_volatility`) — rename at ingest to canonical schema.
- WRDS bandwidth: filter `where secid = <SPX>` server-side to keep transfers small. Do **not** pull full chain across all underlyings.
- Reproducibility caveat: third parties without academic WRDS access cannot reproduce. Document in write-up.

**Cost**: £0 throughout the project lifetime, conditional on WRDS access remaining valid.

## Reversal triggers
- Loss of WRDS access (graduation, institutional change, subscription lapse) → fall back to Alpha Vantage free tier (`HISTORICAL_OPTIONS`) for current data going forward; archive what was already pulled.
- Need data more recent than IvyDB's update cadence (typically a few weeks lag) → supplement most-recent dates from another source, document the seam.
- Project extended to single-name American options → IvyDB covers them, but dividend treatment becomes critical; revisit ADR 0002.

## Implementation notes
- Production ingest module: `src/volsurface/ingest/optionmetrics.py` (built in PROJECT.md Week 1).
- The R06 `yfinance_sample.py` module is retained as a dev-time fallback (no WRDS dependency, useful for offline iteration). It is **not** used in any production path.
- First action in the new module: validate that `wrds.Connection()` succeeds headlessly after `.pgpass` setup. If it does not, re-authenticate manually and retry.
- All chains pulled from WRDS are normalised to the same canonical schema as R06 (`data/README.md`) and written to `data/raw/`.
- Cache is per-date parquet — never re-pull a date already on disk; check before query.

## Cross-references
- Supersedes: [ADR 0001](0001_data_source.md) Decision section. ADR 0001 Amendment (yfinance for dev sample) remains in force.
- Affects: [ADR 0002](0002_forward_discount.md) — the WRDS `zerocd` table is now the explicit named fallback for the discount curve when parity-implied extraction fails.
- No change to: ADRs 0003 (fitting), 0004 (PCA grid), 0005 (differencing), 0006 (weighting). All source-neutral.
