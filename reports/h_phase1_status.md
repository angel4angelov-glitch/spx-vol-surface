# H Phase 1 Status — WRDS Bulk Pull (500 dates)

**Run window**: 2023-09-01 → 2025-08-29 (500 NYSE trading days per
[ADR 0009](../docs/adr/0009_h_production_run.md) and the explicit list
in [`config/h_run_dates.txt`](../config/h_run_dates.txt)).
**Pipeline command**:
`WRDS_USERNAME=<user> caffeinate -i python scripts/fetch_wrds.py --dates "$(cat /tmp/h_dates.csv)"`
**Log**: `logs/h_wrds_pull.log` (local-only, gitignored alongside `data/raw/`).
**Generated**: 2026-05-13 (Slice H phase 1).

This report covers phase 1 only (WRDS bulk pull of chain + underlying
parquets). Phase 2 (orchestrator end-to-end fit + post-run validation)
is a separate slice queued for the next evening window.

---

## Section A — Counts

| metric | value | target | status |
|---|---:|---:|:---:|
| Dates attempted | 500 | 500 | OK |
| Chain parquets present (H dates) | 500 | 500 | OK |
| Underlying parquets present (H dates) | 500 | 500 | OK |
| Per-date failures (`[fail]` in log) | 0 | 0 | OK |
| Cache hits (carried from WRDS-smoke slice) | 7 | — | — |
| Net-new WRDS pulls | 493 | — | — |

Cache hits correspond to the seven dates already on disk from the
WRDS-validation slice (c272e87): 2024-06-28, 2024-09-30, 2024-12-31,
2025-03-31, 2025-06-30, 2025-07-31, 2025-08-29.

---

## Section B — Wall-clock

| event | timestamp |
|---|---|
| Pull start (log header) | 2026-05-13 02:08:41 |
| Pull end (log mtime) | 2026-05-13 02:11:44 |
| **Elapsed** | **3 min 3 sec** |

Effective rate: 493 net-new pulls / 183 s ≈ **0.37 s per date** (SQL +
parquet write only; no calibration). The ADR 0009 ~10.5 h projection
is for phase 2 (orchestrator + SSVI fitting), not this phase. No Duo
re-prompt occurred mid-run; `~/.pgpass` covered the password, the
`WRDS_USERNAME` env var covered the username, and the single Duo push
at session start was the only interactive step.

---

## Section C — Spot-check (3 random dates)

Seeded shuffle (`awk srand(42)`) of the 500 H dates produced
2025-08-14, 2025-02-13, 2024-10-29. Each chain parquet was read back
and column-set checked against
[`CANONICAL_CHAIN_COLUMNS`](../src/volsurface/ingest/optionmetrics.py)
(13 columns); each underlying parquet was checked against the 3-column
canonical schema.

| date | chain shape | chain schema | unique expiries | C/P split | underlying shape | spot |
|---|---|:---:|---:|---|---|---:|
| 2025-08-14 | (15511, 13) | OK | 41 | 7871 / 7640 | (1, 3) | 6468.54 |
| 2025-02-13 | (14973, 13) | OK | 41 | 7517 / 7456 | (1, 3) | 6115.07 |
| 2024-10-29 | (15861, 13) | OK | 43 | 7998 / 7863 | (1, 3) | 5832.92 |

All three: ≥ 14,500 rows (well above the ≥ 1000 spot-check floor),
13-column canonical schema, balanced C/P, 41–43 unique expiries (the
SPX listed-expiry density), and a sensible SPX spot.

Aggregate row-count stats across all 500 dates (from log):
n=500, mean=15,010, min=12,174, max=18,755. No date is anomalously
thin.

---

## Section D — Verification-loop (two independent paths agree)

**Path 1 — disk glob** (`ls data/raw/spx_chain_*.parquet`,
filtered to `YYYY-MM-DD` form, sorted, `comm -12` against the H date
list):
- H dates with chain parquet: **500 / 500**
- H dates with underlying parquet: **500 / 500**
- H dates MISSING chain: **0**
- H dates MISSING underlying: **0**
- Non-H date-form parquets carried alongside: 1 (2026-05-08, from the
  earlier R06 sample; outside H scope, untouched).

**Path 2 — log grep** (`grep '^\[ok \]'`, `'^\[fail\]'`, `(cache)$`,
`(wrds)$` against `logs/h_wrds_pull.log`):
- `[ok ]` lines: **500**
- `[fail]` lines: **0**
- `(cache)` hits: **7**
- `(wrds)` pulls: **493**
- `cache + wrds = ok`: **500 = 500** ✓
- CLI summary line: `[summary] attempted=500 cache=7 pulled=493 failed=0`

**Cross-check**: disk chain count (500) == log ok count (500) ✓. The
two independent paths agree exactly on every comparable count. No
re-pull is required.

---

## Section E — Verdict

**READY for phase 2.**

- All 500 H dates have both chain and underlying parquets on disk.
- Schema parity confirmed on three random dates spanning the run window.
- Zero per-date failures; zero missing dates.
- Wall-clock for phase 1 is well inside the overnight budget reserved
  for phase 2.

## Section F — Next slice (phase 2)

Phase 2 (orchestrator overnight + post-run validation) is queued for
the next evening window. Indicative command from
[ADR 0009](../docs/adr/0009_h_production_run.md) §2:

```
caffeinate -i python scripts/run_pipeline.py --auto-discover \
  2>&1 | tee logs/h_orchestrator.log
```

Expected wall-clock per ADR 0009: ~10.5 h serial. Idempotency carries
over the seven WRDS-smoke per-date directories already on disk; the
remaining 493 dates re-fit from scratch. Aggregate output:
`data/processed/aggregate_2023-09-01_2025-08-29.parquet`.
