# Tooling & Workflow — What to Lift From `everything-claude-code-main`

**Companion to [PROJECT.md](PROJECT.md). This file is about *how* we work, not *what* we build.**

> Brutal verdict up front: the toolkit is well-built but designed for **web/SaaS development**. None of its 182 skills know what a condition number is. Of ~180 skills and ~50 agents, **maybe four artefacts are worth lifting**, and even those need adaptation. Cherry-pick. Do not install wholesale.

---

## 1. The Trap I'm Steering You Away From

A 12-week solo project on a well-defined math problem can easily lose **two weeks** to meta-tooling: configuring agents, tweaking hooks, setting up MCP servers, writing skills about how to write skills. This is junior-engineer catnip. It feels productive. It is not.

**Hard rule for this project**: any tooling decision that doesn't either (a) catch a numerical bug you would otherwise ship, or (b) save more time than it cost to set up, gets cut.

The user already has a complete `~/.claude/rules/` and `~/.claude/agents/` setup loaded via global CLAUDE.md (coding-style, git-workflow, testing, performance, patterns, hooks, development-workflow, agents, security). **Importing the everything-claude-code equivalents would create silent conflicts** — two sets of "code-reviewer" rules, two TDD enforcers, two git workflows. Don't.

---

## 2. The Honest Takeaway

The repo's strengths (TDD discipline, code-review agents, planning agents, conventional commits) are **already present in your global setup**. The repo's weaknesses for a quant project: it has zero numerical-stability awareness, no scientific-Python opinions, no reproducibility patterns for random seeds, no understanding of floating-point-edge-case testing.

**Net new value to lift: ~4 things.** Listed below. Everything else is either a duplicate of what you already have, or noise.

---

## 3. What We Lift (Surgical Picks)

### Pick 1 — The eval-harness pattern
**Source**: `everything-claude-code-main/skills/eval-harness/SKILL.md`
**What it is**: a discipline of defining success metrics *before* writing code, then continuously measuring against them.
**Why it matters here**: numerical code is uniquely cursed — "it ran" ≠ "it worked." A surface fitter that converges to a butterfly arbitrage is *worse* than one that fails loudly. We need quantitative acceptance criteria from week 1.
**Adaptation for VolSurface**:

```
Acceptance evals (define week 1, run continuously):
  - Black-Scholes inverter: |IV(price(σ)) − σ| < 1e-8 for σ ∈ [0.01, 2.0], moneyness ∈ [-3, 3]
  - SVI fit: in-spread hit rate ≥ 90% on SPX EOD, RMSE-IV ≤ 0.5 vol points on liquid strikes
  - Arbitrage detector: 0 false negatives on synthetic arbitrageable surfaces (seeded test fixtures)
  - PCA stability: top-3 PC loadings cosine-similarity ≥ 0.95 between rolling 2-year windows
```

Make these `pytest` cases. Run them on every commit. If they regress, the build is red.

### Pick 2 — The verification-loop checklist
**Source**: `everything-claude-code-main/skills/verification-loop/SKILL.md`
**What it is**: a pre-merge checklist (build, types, lint, tests, security, diff review).
**Why it matters here**: same reason as pick 1 — protects against silent regressions in numerical code.
**Adaptation for VolSurface** — extend the checklist with quant-specific items:

```
Pre-commit checklist (extend the standard one):
  □ Standard: ruff, mypy, pytest, coverage ≥ 80%
  □ Quant additions:
    □ No new NaN/Inf in fitted IV grids (test with assert_no_nans helper)
    □ Random seeds set in any test that uses optimization with multistart
    □ Floating-point comparisons use np.testing.assert_allclose, not ==
    □ No hardcoded data paths, no committed data files (data/ is gitignored)
    □ Arbitrage tests pass on the latest fitted history sample
```

### Pick 3 — The python-testing skill (the *patterns*, not the file itself)
**Source**: `everything-claude-code-main/skills/python-testing/SKILL.md`
**What it is**: pytest fixture, parametrize, and mocking patterns.
**Why it matters here**: standardizes test structure so we're not inventing it ad-hoc per module.
**Adaptation**: read it once, internalize the patterns, then *don't import the file*. Your global Python testing rule already covers 80% of this. Use the everything-claude-code version as a reference for more aggressive parametrization on numerical edge cases (zero vega, deep ITM/OTM, T → 0, T → ∞).

### Pick 4 — The Context7 MCP server (only this one)
**Source**: `everything-claude-code-main/mcp-configs/mcp-servers.json` → `context7`
**What it is**: live docs lookup for libraries (scipy, numpy, pandas, matplotlib).
**Why it matters here**: scipy.optimize and numpy linalg APIs change quietly between versions. Context7 reduces "I think `least_squares` takes this kwarg" guess-coding.
**Adaptation**: install only this MCP server. Skip the others (GitHub, Jira, Vercel, Supabase, FAL AI — all irrelevant for a finance/research project).

---

## 4. What We Leave (And Why, Specifically)

| Asset | Why we skip |
|---|---|
| The 48 specialized agents | Duplicates of your `~/.claude/agents/` (planner, code-reviewer, security-reviewer, tdd-guide). Importing creates two conflicting versions. |
| `pytorch-patterns` skill | We don't use PyTorch. Numpy/scipy are sufficient and faster for fitting tens of thousands of slices. |
| `continuous-learning-v2` skill | High overhead, low value for a 12-week solo project. The "instinct capture" loop produces value over months and many repos, not one project in one quarter. |
| Most other skills (Django, Laravel, Kotlin, Flutter, frontend, deployment) | Wrong domain entirely. |
| The repo's git/commit hooks | Your global setup already has commitlint and conventional-commits via `~/.claude/rules/git-workflow.md`. |
| The 60+ slash commands | Cognitive overhead. You'll use 3, forget the rest, and they'll silently rot. |
| `the-longform-guide.md`, `the-shortform-guide.md` | Generic Claude Code productivity advice. Read once if curious, do not import. |

---

## 5. The Actual Workflow for VolSurface

Stripped of meta-tooling, this is the loop:

### Daily loop
1. Pull latest market data (cron'd or manual EOD).
2. Pick the next task from `PROJECT.md` week plan.
3. Write the test first (RED). For numerical code, write **two** tests: a known-correct case and an edge case (T → 0, K = F, σ = 0).
4. Implement until green.
5. Run the full eval suite (Pick 1 above). If any acceptance metric regresses, stop and fix before moving on.
6. Pre-commit checklist (Pick 2 above).
7. Commit with conventional-commits format. Small, focused commits — one logical change each.

### Weekly loop
1. Re-read `PROJECT.md` week 9 PCA section once you hit week 6 — this prevents week-9 surprises.
2. Re-fit the entire history (week 8 onward). Cache invalidation is the leading cause of "wait, why did the loadings change?"
3. Update `PROJECT.md` if scope or assumptions changed. The doc is a spec, not a souvenir.

### Project-end loop
1. Reproducibility test: clone the repo to a fresh directory, run one command, confirm full pipeline output matches the canonical run bit-for-bit (or within `1e-10` tolerance for floating-point).
2. Write-up.

---

## 6. Quant-Specific Reproducibility (Not in the Toolkit, We Add)

These are the things the everything-claude-code toolkit does *not* know about and we must enforce manually:

1. **Determinism**: every numerical routine that uses randomness (multistart optimizers, bootstrapped CIs, train/test splits) takes a `seed: int` argument and is tested for byte-identical output across runs.
2. **Pinned numerical libraries**: `numpy`, `scipy`, `pandas` versions are pinned in `uv.lock` / `pyproject.toml`. Floating-point results can change across versions (e.g., scipy LAPACK backend changes).
3. **No silent broadcasting**: explicit shape comments on any array operation that's non-obvious. `# (n_strikes, n_maturities)` next to the variable.
4. **NaN policy**: choose one — propagate or raise — and enforce. We'll default to *raise* in fitting code (a NaN means a bug), *propagate* in plotting code (missing data is fine to display as gaps).
5. **Data immutability**: `data/raw/` is read-only, never overwritten. All transforms write to `data/interim/` or `data/processed/`. The raw layer is the ground truth.
6. **Deterministic Black-Scholes inverter**: Brent's method with explicit bracket and tolerance. No fallbacks to "if it doesn't converge, return last guess" — raise.

None of these come from the toolkit. They come from having broken production once.

---

## 7. One-Time Setup Checklist (Do This in Week 1)

Spend half a day here. Not more.

- [ ] `uv init` (or `poetry new`) — modern Python project scaffold
- [ ] `pyproject.toml` with pinned `numpy`, `scipy`, `pandas`, `pyarrow`, `matplotlib`, `pytest`, `pytest-cov`, `ruff`, `mypy`
- [ ] `.gitignore` with `data/raw/`, `data/interim/`, `data/processed/`, `.venv/`, `__pycache__/`, `*.parquet`
- [ ] `pre-commit` hook running `ruff check`, `ruff format`, `mypy`, `pytest -q --no-cov` (no-cov for speed; coverage runs in CI)
- [ ] Optional: install Context7 MCP server (Pick 4) if you want live scipy/numpy docs
- [ ] Repo skeleton from PROJECT.md §9 — create the directory structure empty so future-you doesn't refactor in week 8
- [ ] First test: `tests/test_arbitrage.py::test_synthetic_arbitrageable_surface_is_flagged` — write the assertion, leave the implementation as `pytest.xfail` until week 5. This anchors the no-arb deliverable from day 1.
- [ ] Acceptance-eval suite stub from Pick 1 — same approach, write the test signatures with `xfail` so they're visible in the test report all project long.

That's the whole setup. If you're still configuring agents on day 3, you've fallen into the trap.

---

## 8. The One Sentence That Matters

**You are building a quantitative pipeline, not a Claude Code optimization showcase.** The toolkit is a useful reference. It is not the project. Spend ≤ 10% of total project time on tooling, ≥ 90% on the math, code, and write-up.

---

## 9. Daily Claude Code Workflow — Skills & Agents

You asked for production-quality Python. Here is exactly what to invoke when. This is biased toward your **existing global setup** (`~/.claude/rules/`, `~/.claude/agents/`, your installed skills) because importing duplicates from `everything-claude-code-main` would conflict.

### Skills you already have — use these primarily

| Skill | When |
|---|---|
| `/plan` | Start of any non-trivial workstream (e.g., "fit SVI", "build PCA"). Forces a written plan before code. |
| `/tdd` | Every new feature. Writes test first, then implementation. |
| `/python-guidelines` | When writing any Python file. Enforces idioms, type hints, docstring style. |
| `/python-testing` | When writing tests. Covers fixtures, parametrize, mocking patterns. |
| `/python-patterns` | Periodic — when you have ~3 similar pieces of code and wonder if there's a cleaner abstraction. |
| `/code-review` | After every coding session, before commit. |
| `/python-review` | Same, Python-specific. |
| `/simplify` | Periodic — once a week. Reviews changed code for reuse, quality, efficiency. |
| `/refactor-clean` | Bigger pass — once at the end of each PROJECT.md week-block (e.g., end of weeks 4–6 fitting block). |
| `/test-coverage` | End of each week. Confirms you're at ≥80%. |
| `/security-review` | Before any "release" point — when you tag a commit, when you push to public GitHub. |

### Agents — use for delegation when context preservation matters

| Agent | When |
|---|---|
| `planner` | Breaking down complex features into discrete steps. Use it on the SVI fitting workstream and the PCA workstream. |
| `architect` | Architectural decisions. Use it during R07 (ADRs). |
| `Plan` | Implementation strategy for a specific component (e.g., "design the forward extraction module"). |
| `python-reviewer` | Delegated Python code review. |
| `code-reviewer` | General code review. |
| `Explore` | Research tasks where you need to read multiple files / search broadly without polluting your main context. |
| `general-purpose` | Anything custom. |

### From `everything-claude-code-main` — limited, surgical picks

Mostly your global setup covers this domain. From the toolkit, **read once for ideas, do not import**:

| File | Why |
|---|---|
| `skills/python-testing/SKILL.md` | Comparison reference — your global `python-testing` covers most of this. |
| `skills/python-patterns/SKILL.md` | Same — comparison only. |
| `skills/architecture-decision-records/SKILL.md` | ADR template — useful for R07. |
| `skills/eval-harness/SKILL.md` | Already lifted into our acceptance-tests pattern. |
| `skills/verification-loop/SKILL.md` | Already lifted into our pre-commit + Makefile. |
| `skills/tdd-workflow/SKILL.md` | Read if your global `/tdd` skill feels light — has more detail on RED-GREEN-REFACTOR loop with git checkpoints. |

**Do NOT import the toolkit's agents**. Files like `everything-claude-code-main/agents/python-reviewer.md`, `code-reviewer.md`, `planner.md`, `architect.md` are direct duplicates of agents you already have globally. Importing them would create two conflicting versions.

### A typical day on this project

```
09:00  Open Claude Code at the repo root.
09:05  /plan — write the day's plan based on PROJECT.md week and prior day's
       progress. 5-10 lines.
09:15  /tdd — write the failing test for today's smallest deliverable.
09:30  Implement. Iterate test ↔ code until green.
12:00  Pre-commit hook fires automatically on `git commit`.
12:30  /python-review — review what was written this morning.
14:00  Continue implementing.
17:00  /simplify or /refactor-clean — clean up.
17:15  /test-coverage — check coverage didn't regress.
17:30  Commit, push, end of day.
```

### A typical week-end on this project

```
Friday 17:00:
  /security-review              # one-off
  pytest -m acceptance          # see the deliverable bars
  Update PROJECT.md if scope changed
  Update tasks/RXX.md if a research task spawned new questions
```

---

## 10. Notebook Policy

Quants explore in notebooks. Production code lives in modules. The two are distinct.

**Use notebooks for**:
- First look at a new dataset (column types, missing values, distributions)
- Prototyping a function before you know the right API
- Exploratory plots that won't go in the final report
- Sanity checks ("does my SVI fit look like the literature's?")
- Investigating a specific failure (one-off forensics)

**Do NOT use notebooks for**:
- Anything called more than once (promote to module immediately)
- Anything in a cron, pipeline, or downstream consumer
- The final fits or PCA decompositions used in the write-up (those go through `scripts/run_pipeline.py`)

**Naming**: `notebooks/YYYY-MM-DD_purpose.ipynb` — date-prefixed so they sort chronologically.

**Git**: notebooks are gitignored by default. If a specific notebook becomes part of the deliverable (e.g., a notebook used for the write-up), explicitly add it: `git add -f notebooks/2026-06-15_svi_fit_diagnostic.ipynb`.

**Promotion rule**: the moment you copy-paste a function from one notebook cell to another, stop. Move that function to `src/volsurface/<module>/`, write a test for it, import it back into the notebook. No exceptions.

**Cleanup rule**: at the end of each PROJECT.md week, archive or delete notebooks you won't use again. Notebooks rot fast.
