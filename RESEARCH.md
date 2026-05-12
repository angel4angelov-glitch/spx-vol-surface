# Phase 0 — Research & Planning

> Read before any week-1 coding. This is the literature, OSS-survey, data-source, and architecture-decision phase. Coding starts after this is done.

---

## Why Phase 0 Exists

A 30-year practitioner does not start coding SVI on day 1. They:

1. **Read the canonical literature** until they can derive raw SVI on a napkin.
2. **Read 3–5 existing OSS implementations critically** to learn what design choices matter.
3. **Pick a data source** based on what's actually accessible, not what's prestigious.
4. **Write down the architectural decisions** before the code locks them in.
5. **Then** start week 1 of PROJECT.md.

Skipping this phase guarantees you'll rewrite weeks 4–6 when you discover something you should have known on day 1. Treat Phase 0 as a 1.5–2 week investment that *saves* 3 weeks downstream.

---

## The Task DAG

```
Week of YYYY-MM-DD:

[R01 SVI lit] ──┐
[R02 No-arb lit] ──┼──> [R07 ADRs: forward, grid, weighting] ──┐
[R03 PCA lit] ──┘                                              │
                                                               │
[R04 OSS survey] ─────> [R08 Calibrate acceptance metrics] ──┐ │
                                                             │ │
[R05 Data source] ──> [R06 Sample data end-to-end]           │ │
                                                             │ │
                                                             ▼ ▼
                                                   [Phase 0 DONE]
                                                             │
                                                             ▼
                                                   [PROJECT.md Week 1]

[R09 Supervisor outreach] — runs in parallel, ideally early so it can reshape decisions
```

**Parallel-safe** (open in separate Claude Code sessions on the same day):
R01, R02, R03, R04, R05, R09

**Sequential** (must wait for upstream):
- R06 needs R05 (data source decided)
- R07 needs R01 + R02 + R03 + R04 (informed by literature + OSS)
- R08 needs R01 + R04 (informed by literature + what others achieve)

---

## Master Task Table

| ID | Title | Time | Depends on | Output |
|---|---|---|---|---|
| [R01](tasks/R01.md) | Literature: SVI family | ~4h | — | `research/svi_notes.md` |
| [R02](tasks/R02.md) | Literature: Static no-arb conditions | ~4h | — | `research/no_arb_notes.md` |
| [R03](tasks/R03.md) | Literature: Surface dynamics & PCA | ~3h | — | `research/dynamics_notes.md` |
| [R04](tasks/R04.md) | OSS implementation survey | ~4h | — | `research/oss_survey.md` |
| [R05](tasks/R05.md) | Data source decision | ~3h | — | `docs/adr/0001_data_source.md` |
| [R06](tasks/R06.md) | Sample data end-to-end | ~4h | R05 | sample parquet in `data/raw/`, sketch ingest module |
| [R07](tasks/R07.md) | Architecture Decision Records | ~5h | R01, R02, R03, R04 | `docs/adr/0002_*.md` … `0006_*.md` |
| [R08](tasks/R08.md) | Calibrate acceptance metrics | ~2h | R01, R04 | updated `tests/test_acceptance.py` thresholds |
| [R09](tasks/R09.md) | Supervisor outreach prep | ~2h | — | `docs/supervisor_email.md` + agenda |

**Total**: ~31 hours of focused work. ≈ 1.5 weeks at 4 productive hours/day.

---

## Where to Start NOW

This is a **portfolio project** (project scope is public; you're building it independently). Cold outreach to Emcore (R09) happens *after* you have substantial work to show — not before.

**Day 1 (today)** — fan out across 5 parallel Claude Code sessions:
1. Session A: `tasks/R01.md` (SVI literature)
2. Session B: `tasks/R02.md` (no-arb literature)
3. Session C: `tasks/R03.md` (PCA / dynamics literature)
4. Session D: `tasks/R04.md` (OSS survey)
5. Session E: `tasks/R05.md` (data source decision)

**Day 2** — R06 (sample data end-to-end), single session, depends on R05.

**Day 3** — R07 (ADRs) and R08 (acceptance metrics calibration), depends on R01–R04.

**Skip R09 for now.** Run it after PROJECT.md week 5 or later, when you have a working fitter and clean diagnostic output to share.

---

## Fan-Out Workflow

Each task spec in `tasks/RXX.md` is self-contained. To run one:

```
# Open a fresh Claude Code session at the repo root
# Paste this prompt:

Read tasks/R01.md and execute it end-to-end. Follow the acceptance criteria
strictly. When done, update the Status section in tasks/R01.md to mark it complete
and summarize what you produced.
```

Then in *another* session:

```
Read tasks/R02.md and execute it end-to-end. ...
```

Each session is independent. They write to different output files. **Do not run two sessions that touch the same file.**

When all Phase 0 tasks are marked complete in their respective `tasks/RXX.md`, you are ready for Week 1 of PROJECT.md.

---

## How to Get the Papers (Appendix)

| Paper | Source |
|---|---|
| Gatheral (2004) | SSRN / Gatheral's NYU page; "A parsimonious arbitrage-free…" |
| Gatheral & Jacquier (2014) | arXiv:1204.0646 |
| Zeliade Systems (2009) ZWP-0005 | Google: "zeliade quasi-explicit svi" — their site, free |
| Carr & Madan (2005) | Available via Carr's NYU page |
| Roper (2010) | arXiv:1004.3870 |
| Lee (2004) | "The moment formula for implied volatility at extreme strikes" — Math Finance |
| Durrleman (2010) | arXiv or Math Finance |
| Cont & da Fonseca (2002) | Cont's CMAP / Imperial page |
| Cont & Vuletić (2023) | arXiv:2208.07924 |
| Skiadopoulos, Hodges & Clewlow (1999) | Review of Derivatives Research |
| Gatheral (2006) book | Buy or library |
| Fengler (2009) | SSRN |

If your institution has access, **WRDS / OptionMetrics gives you both the data *and* benchmark IVs to validate against**. Use it if you can.

---

## Definition of Done for Phase 0

Phase 0 is complete when ALL of the following are true:

- [ ] All 9 task files have Status = Complete
- [ ] `research/` contains `svi_notes.md`, `no_arb_notes.md`, `dynamics_notes.md`, `oss_survey.md`
- [ ] `docs/adr/` contains ADRs 0001 through (at least) 0005
- [ ] A sample parquet file exists in `data/raw/` with one trading day of SPX option chain
- [ ] `tests/test_acceptance.py` thresholds are no longer marked TBD-R08
- [ ] You can explain to a non-quant: (a) why per-slice SVI alone causes calendar arb, (b) why PCA on differences not levels, (c) what the parity-implied forward is and why you need it

If any of these are not true, do NOT start Week 1. Finish Phase 0 first.
