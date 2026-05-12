# ADR 0001 — Data Source for SPX Option Chain History

## Status
Accepted on 2026-05-11.

## Context
We need:

- SPX option chain history with **separate bid/ask quotes** (not just mid), **volume** and **open interest** per contract per day.
- **≥ 5 years of EOD daily snapshots** (target ≥ 1,260 trading days for stable PCA loadings — see [PROJECT.md §3.3](../../PROJECT.md)).
- The **SPX underlying spot** time series.
- A **usable risk-free / discount curve** (SOFR OIS preferred, treasury fallback).
- A **publishable** result: this is a portfolio project ([PROJECT.md §0](../../PROJECT.md)). The fitted surfaces, PCA loadings, and write-up will be in a public repository. A data source that contractually forbids open distribution of *derived works* is a blocker, not a footnote.
- A workflow a **third party can reproduce** end-to-end. Reproducibility is one of the five listed deliverables ([PROJECT.md §7](../../PROJECT.md)).

The brief is silent on the data source. This ADR makes the choice explicit.

---

## Options Considered

Eight candidates evaluated against five criteria: **coverage**, **quality**, **cost** (verified), **access mechanism**, **licensing for open distribution of derived results**. All facts below were verified against vendor pages on 2026-05-11; unverifiable items are flagged explicitly.

### 1. OptionMetrics IvyDB US (via WRDS) — gold-standard reference, *inaccessible*

- **Coverage**: US equity + index options, EOD since **Jan 1996** (~30 yrs). All US underlyings (10,000+). Includes IV, all Greeks, dividends, term-structure curves, **standardised constant-maturity surface** product.
- **Quality**: The reference dataset for academic options research. Bid/ask separate, OI, volume, cleaned, IV+Greeks computed under appropriate (European / American) model. Surface diagnostics already published.
- **Cost**: Institutional only; per-institution pricing private. Community estimates: WRDS base in the low five figures/yr + OptionMetrics premium add-on in the multi-thousand-to-five-figure range. **Exact pricing unverifiable from public sources.**
- **Access**: WRDS web app + Cloud SQL. Account types are *all* institution-bound (Faculty, PhD, Master's, Undergrad, RA, Staff, Visitor, Class). **No pathway exists for an unaffiliated independent researcher to obtain access at any price.** Confirmed against the WRDS Account Types page.
- **Licensing**: Use restricted to academic / non-commercial; mandatory citation; *no* republication of raw data; derived works are a documented gray area requiring written consent.
- **Reproducibility**: A third party without WRDS access cannot reproduce results. Period.

**Verdict: ineligible.** Honoring the R05 anti-pattern: *"do not pick OptionMetrics if you don't actually have WRDS access."*

### 2. Bloomberg / Refinitiv — institutional only

- **Coverage**: Full historical options coverage including SPX EOD chains across decades. Best-in-class breadth and cross-asset linkage (rates, dividends, corporate actions on the same terminal).
- **Quality**: Bid/ask, OHLC, volume, OI, IV and Greeks all present. Cleaned and integrated with the full security master.
- **Cost**: Bloomberg Terminal **~USD 27–30k per user per year** (single seat); LSEG/Refinitiv Eikon roughly similar. No individual / academic tier publicly available. **Exact options-data-bundle pricing not separable from Terminal seat — unverifiable for an individual.**
- **Access**: Bloomberg Terminal (BLPAPI, Excel add-in, Python `blpapi`); Refinitiv Data Platform / Eikon. All gated by paid Terminal / Platform contract.
- **Licensing**: Strictly internal-use; redistribution of raw data, derived works, *and* analytics is contractually prohibited without a separate enterprise data licence. Output of any Terminal-derived analysis in a *public* repo is typically a contract breach for the seat holder.
- **Reproducibility**: Zero, for any third party without an equivalent paid seat.
- **Verdict: ineligible** for a portfolio project. Same structural blocker as OptionMetrics: no individual access, no public republication.

### 3. CBOE DataShop — direct from exchange

- **Coverage**: *Option EOD Summary* available **Jan 2012 → present** (~13 yrs). *Legacy Index EOD Summary* (^SPX, ^OEX, ^VIX) covers **2005 → 9/30/2019** for pre-2012 SPX. 5-year window: trivially covered.
- **Quality**: Per-contract **bid/ask with sizes at two timestamps (15:45 and EOD)**, OHLC, volume, OI. Greeks are a paid add-on (*Calcs*). For SPX-*underlying* bid/ask (not option-level) the CGIF licence is required (fees start at **USD 1,000/month** per the Option Quotes product page); this project only needs the underlying close, so CGIF is not required.
- **Cost**: Public pricing is **opaque** — every product page resolves dollar amounts only after configuring symbols and date range in the cart, or via sales contact. Academic discount documented: **50% of standard price with a USD 500 minimum charge per dataset**. **Exact dollar cost for a 5-year SPX EOD pull is unverifiable from public pages.** One-time purchase (not subscription).
- **Access**: **SFTP bulk download in CSV**, one file per day. No dedicated SDK for historical bulk. Free **sample download** available on every product page.
- **Licensing — primary quotes from CBOE policy pages**:
  > *"may not redistribute Historical Data (including in charts, graphs and other presentations) unless the Historical Data is Cboe approved Derived Data but may use the Historical Data internally within its own organization, including Affiliates."*

  > *"only provided to data recipients for internal use only, and thus, no redistribution will be permitted"* (Historical Depth Report — illustrative of the standard CBOE stance).

  External redistribution requires a separate Data Agreement and approval. Academic users must sign a *Historical Market Data Subscriber Agreement for Academic Purposes*.

  **Practical implication**: raw chain data **cannot** be redistributed in an open-source repo. Fitted surfaces and PCA loadings *plausibly* qualify as "Cboe approved Derived Data" — but the full DataShop License Agreement PDF could not be retrieved during research, so the exact derived-data approval mechanism is **unverified from primary source**. Must email `datashop@cboe.com` to get the derived-data clause in writing before publishing if this source is used.
- **Reproducibility**: A third party can re-purchase the same dataset (one-time, ≥ USD 500 with academic discount). Reproducibility is *possible* but gated on the third party paying for the data and signing the same agreement.

**Verdict: viable backup.** Most direct/authoritative source, but pricing opacity and "internal use only" wording on raw data are friction.

### 4. Polygon.io — modern API; *but the licence is a dealbreaker*

- **Coverage**: 2 yrs (Starter $29/mo), **4 yrs (Developer $79/mo)**, full history (**Advanced $199/mo**). 5-year SPX EOD requires Advanced. SPX *index* options confirmed (queryable as `O:SPXW…`, underlying `I:SPX`).
- **Quality**: Sourced from OPRA (all 17 US options exchanges). Per contract per day exposes **bid, ask, last, volume, open interest, IV, delta, gamma, theta, vega**. Both snapshot and daily-aggregate endpoints.
- **Cost**: Verified — Advanced **USD 199/month** for ≥ 5 yrs of SPX EOD history.
- **Access**: REST API, official Python SDK (`polygon-api-client`), and — critically — **Flat Files via S3 included on all paid plans** (gzipped CSV; bulk pull, options trades/quotes/minute/day partitions). Engineering ergonomics are good.
- **Licensing — verbatim from Market Data Terms (rev. 9 Oct 2024)**:
  > §1: *"Polygon hereby grants you a nonexclusive, nontransferable, non-sublicensable, revocable, limited license to use Market Data exclusively for your personal, non-business, and non-commercial purposes."*

  > §2: *"any and all Market Data is strictly for display use only."*

  > §5(c) prohibits: *"Redistribute, display, disseminate, duplicate, license, sublicense, publish, broadcast, transmit, distribute, redistribute, perform, display, sell, resell, rebrand, or otherwise transfer the Market Data — or any data, charts, analytics, research, or other works based on, referring to, or derived from the Market Data ('Derived Works') — to any third party or use the Market Data for business or commercial purposes."*

  Academic / open-source publishing is **not** carved out. Under the standard non-professional tier, **fitted surfaces, PCA loadings, charts, and the write-up itself are "Derived Works" and may not be published** without a separately negotiated commercial agreement.

**Verdict: ineligible** for an open-source portfolio project under the standard licence. Engineering otherwise good; cost reasonable; coverage adequate; but the licence kills it. Only viable if a separate redistribution agreement is negotiated with Polygon (out of scope here).

### 5. Databento — chosen (see Decision)

- **Coverage**: `OPRA.PILLAR` dataset back to **2013-04-01** for trades, OHLCV, statistics, definitions, CBBO-1m. Microstructure schemas (CMBP-1, TCBBO, CBBO-1s) only back to 2023-03-28. **5-year SPX EOD window: trivially covered.**
- **Quality**: OPRA consolidated NBBO/last-sale across all US options exchanges. Includes SPX, SPXW, VIX, SPY. Relevant schemas:
  - `ohlcv-1d` — daily OHLCV per contract
  - `statistics` — daily settlement, **open interest**, indicative open/close
  - `cbbo-1m` — 1-minute NBBO (bid/ask + sizes), filterable to e.g. 15:59 to recover an EOD bid/ask snapshot per contract per day
  - `definition` — strike, expiry, type, underlying
  Combining `ohlcv-1d` + `statistics` + filtered `cbbo-1m` gives bid, ask, OHLC, volume, OI per contract per day — i.e., everything the project needs.
- **Cost (verified)**:
  - Historical pay-as-you-go: **USD 0.04 / GB** uncompressed (output format independent: CSV/JSON/Parquet/DBN).
  - Subscription tiers: **Standard USD 199/month**, Plus USD 1,399/month, Unlimited USD 3,500/month — not required for this project.
  - **USD 125 free credit at signup**, expires after 6 months.
  - Per-symbol filtering supported (`symbols="SPX.OPT"` + `stype_in="parent"`), so we pay only for SPX/SPXW slices. **Exact parent-symbol pattern to be validated in [R06](../../tasks/R06.md).**
  - Re-downloads within 30 days are free.
  - **Cost estimate, ranged**:
    - *If we can pull `ohlcv-1d` + `statistics` + a tight time-of-day window of `cbbo-1m` (e.g. 15:59–16:00 ET only)*: ~10–15k active contracts/day × 1,260 trading days × ~64 bytes/row ≈ **~1–2 GB uncompressed → ~USD 0.05–0.10**.
    - *If batch jobs cannot restrict by intraday time-window and we must download all-day `cbbo-1m`* (worst case, filter client-side): ~390 minutes × the above ≈ **~100–200 GB uncompressed → ~USD 4–8**.
    - Both scenarios fit comfortably inside the USD 125 free credit. The exact path is an **R06 validation item** — call `metadata.get_cost` for both schemas before launching the production batch job.
- **Access**: Python SDK (`databento` on PyPI), CLI, C++, Rust, REST HTTP, **Parquet bulk batch downloads via `Historical.batch.submit_job`**. Best engineering ergonomics of any candidate.
- **Licensing**:
  - Databento's published position (per the *Introduction to Market Data Licensing* post): they hold derived-data licences with venues, and *"end users are allowed to use and redistribute the feed without further licensing."*
  - Security Master redistribution is **forbidden**.
  - Full T&Cs at `legal.databento.com` are JS-rendered and could not be programmatically extracted during research. **This must be verified in-browser before public release of derived results.** See *Risks* below.
- **Reproducibility**: A third party can replicate the data pull within the same USD 125 free credit on a fresh signup, using one CLI command. **Highest reproducibility of any paid option.**

### 6. yfinance — live snapshot only; useful for an initial sample

- **Coverage**: **No historical option chain snapshots.** Yahoo's `/v7/finance/options` endpoint returns the *current* chain only; the `date=` parameter is an **expiry filter**, not an as-of date. Confirmed by reading `yfinance/ticker.py`.
- **Quality**: For the current chain: `contractSymbol`, bid, ask, lastPrice, volume, openInterest, impliedVolatility. SPY works; SPX index chain is intermittent / unreliable through yfinance.
- **Cost**: Free.
- **Access**: Python library (Apache-2.0). Subject to Yahoo rate-limit / 429 throttling, frequent endpoint breakage.
- **Licensing**: yfinance is Apache-2.0 but the *underlying Yahoo data* is governed by Yahoo's ToS, which prohibits redistribution. Library README disclaims affiliation; data use for research is a grey area.

**Verdict: ineligible as the primary source** (no history). **Eligible only for a first-day sanity-check snapshot in R06.**

### 7. Alpha Vantage — `HISTORICAL_OPTIONS` endpoint

- **Coverage**: Documented *"15+ years of history… Any date later than 2008-01-01 is accepted."* SPX index coverage **not documented** (parameter described as *"equity"*; SPY works, SPX returns nothing on the demo key). Treat as SPY-only without sales confirmation.
- **Quality**: Per-contract per day: bid, bid_size, ask, ask_size, volume, open_interest, IV, delta, gamma, theta, vega, rho. Good field coverage for SPY.
- **Cost**: Premium endpoint; tier pricing per Alpha Vantage Premium page: **USD 49.99 / 99.99 / 149.99 / 199.99 / 249.99 per month** (75 / 150 / 300 / 600 / 1200 calls per minute). 5-year SPX EOD = 1,260 calls/year/symbol; doable on the USD 49.99 tier in one overnight job.
- **Access**: REST, one call per symbol per date.
- **Licensing**: No explicit publication terms in documentation. Direct email to support required.

**Verdict: viable but suboptimal.** SPX coverage is not confirmed; if it works only on SPY we'd be on a different underlying than the project requires. Lower priority than Databento.

### 8. Tiingo

- **No options product in the Tiingo catalog.** Equities, ETFs, forex, crypto, fundamentals, news, corporate actions only.
- **Verdict: ineligible.**

### 9. Intrinio — `EOD Historical Options`

- **Coverage**: Verbatim *"2 years"* of EOD history on the standard product. Doesn't meet the 5-year requirement at the standard tier; deeper history requires sales-quoted custom builds.
- **Cost**: USD 2,800/year (EOD Historical Options) — expensive for shorter history than alternatives.
- **Verdict: ineligible** at standard tier (history too short, price high).

---

## Comparison Matrix

| Source | History meets 5y | Bid/ask separate | OI/Volume | Verified $ for our use | Open-source publishability | Reproducible by 3rd party |
|---|---|---|---|---|---|---|
| OptionMetrics (WRDS) | yes (1996+) | yes | yes | unverifiable; no individual access | restricted | no |
| Bloomberg/Refinitiv | yes | yes | yes | ~$25k+/yr; institutional | no | no |
| **Databento** | **yes (2013+)** | **yes (cbbo-1m)** | **yes (statistics)** | **$0.05–8 est., $125 free credit** | **apparently yes — verify** | **yes, low cost** |
| CBOE DataShop | yes (2012+; legacy 2005-2019) | yes | yes | opaque; $500 min academic | derived data only, needs CBOE approval | yes, but $500+ each |
| Polygon.io (Advanced) | yes (5y+) | yes | yes | $199/mo | **NO — ToS §5(c)** | yes (license blocks) |
| Alpha Vantage | yes (SPY only?) | yes | yes | $49.99/mo | unclear | partial |
| yfinance | **NO (live only)** | yes (live) | yes (live) | free | grey area | n/a |
| Tiingo | n/a (no options) | n/a | n/a | n/a | n/a | n/a |
| Intrinio | **NO (2y standard)** | yes | yes | $2,800/yr | unclear | partial |

---

## Decision

**We use Databento (`OPRA.PILLAR` dataset) as the primary SPX option chain source.**

Reasons, ranked:

1. **It is the only candidate that simultaneously satisfies all five hard constraints**: ≥ 5 years coverage, bid/ask + OI + volume per contract, verifiable cost a portfolio researcher can absorb (USD 0.05–8 estimated, well within the USD 125 free credit), open-source-publishable derived results (subject to one named verification step), and reproducibility by an unaffiliated third party at trivial cost.
2. **OPRA consolidated NBBO from 2013-04-01** trivially covers the 5-year window with margin for sub-period stability tests ([PROJECT.md §6.10](../../PROJECT.md)).
3. **Best engineering surface**: Python SDK + CLI + per-symbol filtering + Parquet bulk batch download. Drops cleanly into the `data/raw/ → data/interim/ → data/processed/` layout already defined in [PROJECT.md §9](../../PROJECT.md).
4. **Cost is pay-as-you-go and verifiable before commit** via `metadata.get_cost`. No subscription lock-in.
5. **License posture is research-friendly relative to alternatives**: Databento publicly states that end users may redistribute derived data without further licensing (Security Master excepted). Compare to Polygon (verbatim ToS §5(c) forbids redistribution of "Derived Works") and CBOE DataShop ("internal use only" on raw; derived-data clause unverified).

**Fallback**: CBOE DataShop with academic discount (≥ USD 500 / dataset) is the explicit backup if Databento's full T&Cs turn out to prohibit open publication of derived results.

**Initial sample (for [R06](../../tasks/R06.md))**: pull one trading day of SPX EOD via the Databento free credit. As a side-by-side sanity check, use yfinance for a current SPY chain snapshot (free, no signup, no contract). The yfinance pull is *not* part of the dataset — only a smoke-test that the option-chain shape is what we expect.

**Discount curve (SOFR OIS)** and **dividends**: out of scope for this ADR. The discount curve will come from FRED (free, public); dividends will be derived from the chain via put-call parity per [PROJECT.md §6.3](../../PROJECT.md). These will be documented in subsequent ADRs from [R07](../../tasks/R07.md).

---

## Consequences

### We get
- 5+ years of OPRA-consolidated SPX/SPXW EOD chains with bid, ask, OHLC, volume, OI per contract per day.
- Bulk Parquet output (native to the `pyarrow`-backed storage layer in [PROJECT.md §8](../../PROJECT.md)).
- A Python SDK and CLI that drop into the existing repo skeleton without bespoke ingestion code.
- A pay-per-GB cost model that scales with what we actually pull, and is reproducible by anyone with the USD 125 signup credit.

### We forgo
- **OptionMetrics' pre-computed IVs and Greeks** as an independent oracle. We must compute our own and validate them against the [PROJECT.md §6](../../PROJECT.md) diagnostics suite, not against a vendor-published surface. This is a *feature* of the project (we are building the diagnostics), not a bug — but it removes a "compare to OptionMetrics" sanity check ([PROJECT.md §5 Week 3](../../PROJECT.md)).
- **Pre-2013 history.** OPRA.PILLAR begins 2013-04-01. If a sub-period stability test wants 10+ years of pre-COVID + COVID + post-COVID data, we'd be limited to 2013→present. CBOE Legacy Index EOD reaches back to 2005 if needed.
- **Vendor-cleaned dividends.** Must extract via put-call parity (which we'd do anyway — see PROJECT.md §6.3).

### We must handle
- **Verify Databento T&Cs in-browser before any public release of derived results.** Specifically the Historical Data Licence clauses on derivative works and academic publication. Until verified, treat the licence claim as *provisional*. **Action item: open `legal.databento.com` and read the full Historical Data licence before week 11 of [PROJECT.md](../../PROJECT.md).**
- **Compute IV and Greeks ourselves**, with diagnostics, since we don't have a vendor reference IV to compare against. This is already in scope ([PROJECT.md §5 Weeks 3–5](../../PROJECT.md)).
- **Schema selection**: target `ohlcv-1d` + `statistics` + `cbbo-1m` filtered to a single end-of-day minute (e.g., 15:59 ET). **Validate in [R06](../../tasks/R06.md)** that (a) the parent-symbol pattern `SPX.OPT` (with `stype_in="parent"`) covers SPX + SPXW as expected, and (b) batch jobs accept an intraday time-window. If (b) is not supported at the batch layer, accept the higher GB cost (still under free credit) and filter client-side. Document the chosen snapshot time and schema combination in the ingestion module; surface them as config parameters, not magic constants.
- **Cost discipline**: always call `metadata.get_cost` before launching a batch job. Cap pulls with explicit byte-budget guards in the ingest module — cheap defensive design, not paranoia, because pay-per-GB plus per-symbol mistakes is exactly how vendor bills surprise people.
- **Re-download window**: 30-day free re-download — so if the pipeline is iterated, re-pulling is free as long as it's within 30 days. Bake the date into the ingest script's behaviour.

### Cost
- **Expected one-off**: USD 0.05 – 8 for the full 5-year SPX EOD pull, depending on whether batch jobs support intraday time-window filtering (see schema-selection note above). Both ends of the range fit inside the USD 125 free credit.
- **Ongoing**: zero, unless the project chooses to refresh history beyond the initial pull. If we later refresh weekly, the incremental cost is in cents.
- **Time**: Databento signup + first pull ≈ 1–2 hours including reading the T&Cs in-browser.

### Reproducibility
- A third party can recreate the dataset with: (1) a free Databento signup (gives USD 125 credit), (2) one `databento` CLI invocation pinned in the repo (with exact symbols, schemas, date range), (3) hash-pinned Parquet output verified against a checksum we publish in the repo.
- The README and pipeline script will document this as the canonical "data acquisition" step.
- **Honest caveat**: this *requires* a Databento account and credit-card on file (even though no charge is incurred within the credit). A fully anonymous reproduction without signing up to a third-party service is not achievable with any production-grade options data source — that constraint is structural to the market, not unique to our choice.

---

## Reversal triggers

We would reconsider this choice if **any one** of the following occurs:

1. **Databento T&C verification (open action item) reveals that derived-data redistribution is *not* permitted for non-professional / academic publication.** Fallback: CBOE DataShop with academic discount, accepting the higher one-off cost and the need to obtain a written derived-data clause from `datashop@cboe.com`.
2. **`metadata.get_cost` for the planned 5-year SPX pull returns a cost materially above the USD 125 free credit (e.g., > USD 200).** Re-scope the pull (fewer days, fewer contracts, or coarser snapshot) or switch to CBOE DataShop one-off.
3. **The OPRA-consolidated NBBO from Databento is shown to systematically differ from CBOE-direct quotes in a way that biases SVI fits** (verified against a free CBOE DataShop *sample* during R06). In that case, move to CBOE DataShop for the authoritative source and document the bias.
4. **OptionMetrics access becomes available** (e.g., institutional affiliation, a sponsoring lab). Then re-evaluate using OptionMetrics as the primary and Databento as a public-reproduction substitute. The portfolio narrative actually benefits from this two-track validation.
5. **The project scope expands to single-name options** ([PROJECT.md §3.1](../../PROJECT.md) stretch goal). Databento can serve single-names equally well, but we'd separately need to confirm SPX vs single-name pricing structure and the American-exercise pricing model — neither is a vendor-switch trigger.
6. **A change in Databento or CBOE licensing terms** that materially alters the open-publication posture. Re-read this ADR at the start of week 11 ([PROJECT.md §5](../../PROJECT.md)) as part of the write-up checklist.

---

## Appendix — Verified sources used in this evaluation

All accessed 2026-05-11.

| Vendor | Pages read |
|---|---|
| CBOE DataShop | `datashop.cboe.com/option-eod-summary`, `option-quote-intervals`, `end-of-day-options-summary`, `academic-discount`, `data-policies`, `faqs` |
| Polygon.io | `polygon.io/pricing`, `polygon.io/options`, `massive.com/terms/market_data_terms.pdf` (rev. 2024-10-09), `polygon.io/knowledge-base/article/does-polygon-support-options-data-for-index-contracts`, `polygon.io/docs/flat-files/options/overview` |
| Databento | `databento.com/pricing`, `databento.com/options`, `databento.com/blog/introduction-market-data-licensing`, `databento.com/docs/api-reference-historical/batch/batch-download`, `databento.com/blog/opra-improvements-coming-soon` |
| OptionMetrics / WRDS | `optionmetrics.com/`, `optionmetrics.com/united-states/`, `wrds-www.wharton.upenn.edu/pages/about/data-vendors/optionmetrics/`, `wrds-www.wharton.upenn.edu/users/tou/`, `wrds-www.wharton.upenn.edu/pages/about/wrds-account-types/` |
| yfinance | `github.com/ranaroussi/yfinance/blob/main/yfinance/ticker.py` |
| Alpha Vantage | `alphavantage.co/documentation/#historical-options`, `alphavantage.co/premium/` |
| Tiingo | `tiingo.com/` (catalog pages) |
| Intrinio | `intrinio.com/financial-market-data/options-data` |

**Unverified items, flagged**:

- Exact CBOE DataShop dollar cost for a 5-year SPX EOD pull — opaque cart pricing.
- Full text of the CBOE DataShop License Agreement derived-data clause — PDF not extractable; must email `datashop@cboe.com`.
- Full text of Databento Historical Data licence — `legal.databento.com` is JS-rendered; must be read in-browser before public release.
- OptionMetrics / WRDS pricing — institutional and private.
- Alpha Vantage SPX index option coverage — documentation lists "equity" symbols; SPX returns nothing on demo key.

---

## Amendment 2026-05-11 — Development Sample Source

For Phase 0 task R06 (smoke-test the pipeline shape), we use **yfinance** instead
of the production choice (Databento). Rationale: R06 validates schema and
ingest pattern, both source-neutral; spending paid-source budget on a smoke
test is wasteful.

Production ingest module (`src/volsurface/ingest/databento.py`) is built in
PROJECT.md Week 1 and remains the canonical source for the project's actual
historical surface time series.

This amendment does not change the production decision (Databento). It only
clarifies that R06's `yfinance_sample.py` module is dev-only and not used
downstream.
