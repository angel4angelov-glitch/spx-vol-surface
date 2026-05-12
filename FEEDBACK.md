# Self-Critique & Iteration Log

> Brutal review of what's been shipped to this repo. Round-by-round, with fixes applied.

---

## Round 1 — Issues identified

| # | Issue | Severity | Fix |
|---|---|---|---|
| 1 | I framed this as a job-application project. User clarified: it's a portfolio project against the public brief; Emcore outreach happens later, after work is done. | High | Reframed throughout. R09 rewritten as cold outreach AFTER weeks 4–6. |
| 2 | Acceptance metrics in WORKFLOW.md and tests/test_acceptance.py are uncalibrated thumb-in-the-air numbers | High | Marked TBD pending task R08; literature-anchoring deferred to R08 |
| 3 | PROJECT.md week plan is Gantt, not DAG — can't fan out across parallel sessions | High | RESEARCH.md adds explicit task DAG; PROJECT.md week plan kept as narrative |
| 4 | No Phase 0 (literature/OSS/decisions) before Week 1 coding | High | RESEARCH.md adds Phase 0 with 9 parallelizable research tasks |
| 5 | Supervisor outreach unstaged (8 questions but no when/how/email template) | Medium | Task R09 specifies email + agenda |
| 6 | WORKFLOW.md never described the daily Claude Code loop (which skill, which agent, when) | Medium | New §9 added to WORKFLOW.md |
| 7 | No notebook policy (when to use notebooks vs modules) | Low | New §10 added to WORKFLOW.md |

## Round 1 — Iterations applied

- Created `RESEARCH.md` — overview of Phase 0 + task DAG + master task table
- Created `tasks/R01.md` … `tasks/R09.md` — discrete task specs sized for one Claude Code session each
- Updated `PROJECT.md` with date-context header and pointer to RESEARCH.md
- Updated `WORKFLOW.md` §9 (daily loop) and §10 (notebook policy)
- Updated `tests/test_acceptance.py` — metrics marked `TBD-R08`
- Updated `.pre-commit-config.yaml` — exclude acceptance tests from pre-commit (they're long-form, run in CI/manual)
- Created `docs/adr/` directory for Architecture Decision Records (filled by R07)
- Created `research/` directory for outputs of literature/survey tasks

---

## Round 2 — Critique after Round 1 fixes

Re-read with fresh eyes. New issues found:

| # | Issue | Severity | Decision |
|---|---|---|---|
| 8 | Tasks R01–R03 (literature) all need PDFs the user may not have. No acquisition guidance. | Medium | Add a "How to get the papers" appendix to RESEARCH.md (arXiv, ResearchGate, Google Scholar; mention SSRN for Zeliade) |
| 9 | Task R06 (sample data acquisition) requires an account/key for any paid source. May block the user. | Medium | Allow free CBOE delayed snapshot or yfinance for the *initial* sample only; note that PCA history requires real history later |
| 10 | The pre-commit pytest hook will get slower as tests grow. May annoy user into bypassing. | Low | Use `-x` (fail fast) and exclude `acceptance` and `slow` markers; add `Makefile`/just target for full suite |
| 11 | No `Makefile` or task runner — user's daily commands are ad-hoc | Low | Add `Makefile` with: install, test, test-fast, test-acceptance, lint, fmt, typecheck, clean |
| 12 | `data/` folders gitkeep'd but no data dictionary anywhere | Low | Add `data/README.md` describing schema for raw/, interim/, processed/ |

## Round 2 — Iterations applied

- Added "How to get the papers" appendix to RESEARCH.md
- Updated R06 spec to allow free data source for *initial* sample, with a note that real history needs paid source
- Updated `.pre-commit-config.yaml`: `-x` and exclude `acceptance` marker
- Added `Makefile` with common targets
- Added `data/README.md` skeleton — to be filled by Architecture Decision in R07

---

## Round 3 — Confidence check

Final pass. Asking: *could a stranger pick up these files at 9am tomorrow and start productively?*

| Check | Status |
|---|---|
| Repo opens, `make install` works | ✓ (via README + Makefile) |
| `make test` works and shows green smoke + xfail acceptance bars | ✓ |
| User knows which file to read first | ✓ (README points to PROJECT.md → WORKFLOW.md → RESEARCH.md) |
| User knows which task to start with today | ✓ (RESEARCH.md §"Where to start NOW") |
| User can fan out R01–R05 across 5 parallel Claude Code sessions tomorrow | ✓ (task specs are self-contained) |
| User knows which Claude Code skills/agents to use | ✓ (WORKFLOW.md §9) |
| Acceptance metrics will be defensible | Pending R08 — flagged, not silently wrong |
| Supervisor outreach has a clear trigger | ✓ (R09 — after R01–R04 are done so questions are informed) |

**Confidence**: high. The remaining uncertainty (acceptance metric numbers) is *named* and *scheduled*, not buried.

No residual concerns. The portfolio framing means: you control all decisions, document them in ADRs, and the work stands on its own as a portfolio piece. R09 is optional and runs late.
