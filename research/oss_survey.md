# R04 — OSS Implementation Survey

> **Method**: five Python repositories cloned read-only to `/tmp` and read at the **fitting-code level** — not just READMEs. The point of this document is *judgement*: what to steal, what to ignore, where reasonable people disagree.
>
> All repos verified live on GitHub on 2026-05-10. Star counts and last-push dates fetched from the GitHub API on the same date.
>
> *No code is copied or vendored*. Patterns marked "stealable" mean "the idea is worth adopting"; we will reimplement them from first principles, with attribution in `docs/adr/` and source-file comments.

---

## 1. `vollib/py_vollib`

| Field | Value |
|---|---|
| URL | https://github.com/vollib/py_vollib |
| Stars (2026-05-10) | 402 |
| Last commit | 2026-04-30 |
| License | MIT |
| Lines of fitting code | ~100 (the part we care about: Brent inversion + LetsBeRational wrapper) |

### Summary
A thin Python wrapper around Peter Jäckel's *LetsBeRational* — the gold-standard rational-Chebyshev IV inverter for Black / Black-Scholes / Black-Scholes-Merton (European exercise). It does **not** do American exercise, **no** SVI, **no** surface, **no** weighting. Its job is the bottom of the pipeline: turn one price into one σ very fast and very accurately. A separate `vollib.ref_python` module ships a Brent-based pure-Python implementation explicitly labelled "not for industrial use", purely as a numerical sanity oracle. That two-track design is itself a pattern worth copying.

### Calibration approach
N/A — this is an *inverter*, not a calibrator. The C extension calls Jäckel's published algorithm; the reference fallback is `scipy.optimize.brentq` on `BS(σ) − price = 0` with `a=1e-12, b=100, xtol=1e-15, rtol=1e-15, maxiter=1000`. Brent works because the BS function is monotone in σ.

### Arbitrage handling
None. Out-of-domain prices are signalled by two distinguished return sentinels (`FLOAT_MAX`, `MINUS_FLOAT_MAX`) which the wrapper translates into `PriceIsAboveMaximum` / `PriceIsBelowIntrinsic` exceptions. There is no surface-level check because there is no surface.

### Weighting scheme
N/A.

### Tests
`tests/` is small but unusually principled: parametrized round-trip tests across `(flag, S, K, t, r, σ)`, dedicated boundary tests for `K = 0` (raises `ZeroDivisionError`) and `K < 0` (raises `ValueError`), and a regression test for a historical bug (`test_issue_28_small_spot_price.py`). Coverage is shallow but the **boundary tests are the kind that catch real-world ingestion bugs first**.

### Stealable patterns
- **Two-track implementation**: a fast production path (C/native) and a slow pure-Python reference path that is byte-for-byte exposed (`vollib.ref_python`) and used in regression tests. This lets you cross-check the fast path against a transparent implementation without having to read someone else's C. We should adopt the same structure for our BS inverter even though we only need pure Python — keep the simplest possible `brentq` reference and a vectorised production version, and assert they agree to `1e-10` in tests.
- **Domain errors as named exceptions, not magic returns**: `PriceIsAboveMaximum` and `PriceIsBelowIntrinsic` are subclasses of `Exception`, not `ValueError`/`RuntimeError`. The caller can catch the *cause*, not just the failure. Cheap, robust, no overhead.
- **Bug-numbered regression tests**: `tests/test_issue_28_small_spot_price.py` is named after the GitHub issue. Every time you fix a bug, write a test whose filename references the issue. Cheap institutional memory.

### Anti-patterns
- **No vectorised path in the user-facing API**. All examples loop. If you fit IV for thousands of options per day, you will burn time. We must vectorise from day 1.
- **The reference Brent inverter swallows hard cases silently**: it returns `0` for puts that are deep in the money beyond the search interval (visible in the docstring's last doctest: `iv ≈ 0.0` for an arbitrage-violating put). Anti-pattern: the fast path raises, the slow path returns junk. Two implementations diverging on out-of-domain inputs is exactly the bug a "reference" implementation is supposed to prevent.

---

## 2. `yifandill/SVI_Calibration_Demo`

| Field | Value |
|---|---|
| URL | https://github.com/yifandill/SVI_Calibration_Demo |
| Stars (2026-05-10) | 1 (low; chosen on code merit per R04's "do NOT trust star count" anti-pattern) |
| Last commit | 2025-07-24 |
| License | none (read-only inspection only — *we will not vendor any line of this*) |
| Lines of fitting code | ~1,755 across `svi_calibrator_slsqp.py`, `svi_calibrator_de.py`, `svi_calibrator_qe.py`, `evaluation_metrics.py`, `stability_analysis.py` |

### Summary
A side-by-side comparison of **three** single-slice raw-SVI calibrators on the same AAPL data: SLSQP with hard butterfly+calendar constraints, differential evolution with soft-penalty constraints, and a Zeliade quasi-explicit (QE) splitter. The didactic value is high precisely because the *same problem* is solved three ways — you can see where each method breaks. The engineering quality is **mediocre**: no tests, mutable state (`self.calibration_results`), magic constants, copy-pasted "fallback" branches, and a naive post-hoc calendar-fix that bumps `a` upward without re-checking butterfly arbitrage.

### Calibration approach
- **SLSQP path**: hard `NonlinearConstraint` for `g(k) ≥ ε` on a 100-point grid and `w_T(k) − w_{T-Δ}(k) ≥ ε` on a 200-point common grid. Default initial guess is a hand-coded `(a, b, rho, m, σ) = (0.5·min_w, 0.1, −0.5, 0.1, 0.1)` — same vector regardless of data. Bounds: `b ∈ [10⁻³, 1]`, `ρ ∈ [−0.999, 0.999]`, `σ ∈ [10⁻², 1]`, `m ∈ [2·k_min, 2·k_max]`.
- **DE path**: `scipy.optimize.differential_evolution` with `best1bin`, `popsize=15`, butterfly constraint folded into the objective as `1000 × max(0, ε − g_min)`. ATM-overweighting via `exp(−0.5·|k|)` — *not* vega weighting, an ad-hoc Gaussian in log-moneyness.
- **QE path** (the most interesting): textbook Zeliade two-loop. Outer Nelder-Mead in `(m, σ)`; inner bounded-linear least squares in `(a, d, c)` after a 45° coordinate rotation that preserves the box constraints. Inner solver is `scipy.optimize.lsq_linear`. Initial `m` at `argmin(w)`, initial `σ` at `range(k)/4`. Loop until RMSE improvement `< 10⁻¹²` or 10 iterations.

### Arbitrage handling
Durrleman `g(k) = (1 − k·w'/(2w))² − (w'/2)² · (1/w + 1/4) + w''/2` checked on a padded grid (`±0.5` past observed `k_min, k_max`). Calendar by direct pointwise comparison of fitted `w(k, T)` on a common grid. **Both** are *enforced* in the SLSQP path (hard constraints), *penalised* in DE, and *post-hoc fixed* in QE (the "robust" multi-slice wrapper adds `|min_diff| + 2ε` to `a` if calendar is violated).

### Weighting scheme
- SLSQP: uniform in total variance.
- DE: `exp(−|k|/2)` Gaussian on log-moneyness. **Not vega, not spread.**
- QE: uniform in total variance.

No vega weighting, no bid-ask, no liquidity, no Huber. The evaluator module computes ATM-vs-wing RMSE split and wing asymmetry *after* the fact but does not feed them back into the objective.

### Tests
**None.** No `tests/` directory. Reference paper PDFs sit in `reference/` and a Jupyter notebook drives the workflow. This is research-grade code, not production. The lack of tests on the no-arbitrage detector itself is precisely the failure mode `PROJECT.md §6.14` calls out: "no tests on the no-arbitrage checks themselves".

### Stealable patterns
- **Zeliade QE inner-loop reduction** is the right structure for raw-SVI single-slice fits. After fixing `(m, σ)`, the problem in `(a, b, ρ)` is *linear* in `(a, d=bρσ, c=bσ)`. With the natural non-negativity constraint, bounded linear LSQ (`scipy.optimize.lsq_linear`) gives a global answer in milliseconds; the outer 2-D `(m, σ)` problem is small enough to brute-force on a coarse grid before polishing. **This is the only initialisation strategy that does not silently fail on bad starts.** Cite Zeliade (2009) ZWP-0005.
- **45° coordinate rotation in the inner LSQ**: parameterising the inner problem with `(a, (y+z)/√2, (−y+z)/√2)` instead of `(a, d, c)` removes the highly anisotropic curvature of the box-constrained LSQ and is a Zeliade-published trick. Worth a one-line comment.
- **`g(k)` evaluated on a padded grid**, not only on observed strikes. Most butterfly arbitrages live in the *wings*, often outside the quoted range. Without padding, the diagnostic is a lie.
- **Side-by-side calibrator harness** (one fit problem, three solvers, common diagnostics output) — this is how you produce defensible "we tried X and Y and X won" claims. Adopt the *structure*: every solver implements the same interface (`fit(k, w, **opts) → params + diagnostics`).
- **Region-split RMSE** (ATM vs left wing vs right wing, with wing-asymmetry index) — much more informative than a single global RMSE. Worth wiring into our `diagnostics/` module.

### Anti-patterns
- **Post-hoc calendar-fix by bumping `a`**: when the calibrator returns a slice that violates calendar arb against the previous slice, the code adds `|min_diff| + 2ε` to `a`. This *might* fix calendar (you've shifted the whole curve up) but it can *introduce* butterfly arb because `g(k)` depends nonlinearly on `a`. The "fix" is not re-verified against the butterfly check. **Never apply post-hoc parameter surgery without re-running the no-arb suite.**
- **Hardcoded last-resort `(a, b, ρ, m, σ) = (..., −0.5, ...)`**: when all calibration attempts fail, both SLSQP and DE paths return a "simple parameter estimate" with `ρ = −0.5`. A surface stitched together with surrender-fits is worse than a clearly-flagged failure. Fail loud.
- **`ε = 10⁻³` in SLSQP vs `ε = 10⁻⁶` in QE/DE**: the same `epsilon` argument means different things in different classes. If you must use a global tolerance, name it for what it controls (`arb_tolerance_in_total_variance`) and pick *one* value with a paper-trail justification.
- **`scipy.optimize.minimize(..., method='Nelder-Mead', bounds=...)`**: SciPy's NM has only weak bound handling. The QE path passes bounds anyway. Either reparametrise to make NM unconstrained or switch to a method that honours bounds (`L-BFGS-B`).
- **Mutable instance state for results** (`self.calibration_results`): every fit mutates the calibrator. Calling `calibrate_multi` twice silently appends. Return values instead of stashing.

---

## 3. `Open-Lemma/options-implied-probability` (OIPD)

| Field | Value |
|---|---|
| URL | https://github.com/Open-Lemma/options-implied-probability |
| Stars (2026-05-10) | 346 |
| Last commit | 2026-04-29 |
| License | Apache-2.0 |
| Lines of fitting code | ~3,120 across `vol_surface_fitting/` (and ~1,165 lines of SVI tests) |

### Summary
The most production-grade SVI/SSVI fitter we found in the open. Treats SVI calibration as a **constrained optimisation with analytical Jacobian + soft penalties + multi-start**. Implements raw SVI, JW parameterisation, SSVI surface fit, Huber loss with bid-ask-adaptive transition scale, vega+spread weighting with measurement-quality gating, butterfly + call-spread + bid/ask-envelope penalties, QE-style seeds for warm start, optional differential evolution global stage, L-BFGS-B local polish with Nelder-Mead fallback, and a rich `SVICalibrationDiagnostics` dataclass that records every trial. Frozen `SVIParameters` dataclass with constraint validation in `__post_init__`. **Read every file in `oipd/oipd/core/vol_surface_fitting/` before writing one line of our own fitter.**

### Calibration approach
- **Loss**: Huber on `(w_model − w_market)` *in total-variance space*, vega-weighted, with optional spread-inverse and volume scaling. Transition scale `δ` adapts to either 1% of median total variance or 0.5× the median bid-ask spread (whichever is larger).
- **Penalties (all soft, all with analytical gradient)**:
  - butterfly: `weight × Σ (−g(k))²` over a padded diagnostic grid where `g(k) < 0`;
  - call-spread: Black-76 prices on `(k−h, k, k+h)` and penalise `C(k−h) − C(k) < 0` and `C(k) − C(k+h) < 0`;
  - bid/ask envelope: hinge on `(IV_model − IV_ask)⁺ + (IV_bid − IV_model)⁺`;
  - L2 on `b` for wing-slope regularisation;
  - smile-floor penalty: `a + b·σ·√(1−ρ²) ≥ 0` (the minimum-variance positivity).
- **Optimiser**: optional `differential_evolution` global stage, then **multi-start L-BFGS-B with the analytical Jacobian**, Nelder-Mead fallback if the gradient method fails. Multi-start seeds = (heuristic guess from local slope estimation) ∪ (QE split seeds — try a grid of `(m_candidate, σ_candidate)` and solve the linear inner problem) ∪ (JW-perturbed directions: `flatter wings`, `steeper wings`, `higher level`, `lower level`, `heavier skew`).
- **Bounds**: adaptive — `b_upper = min(50, 5/√T)` (short-dated allowed steeper wings), `σ` bounds scale with strike span, `ρ_bound` configurable.
- **Caching**: objective and gradient share an `np.array_equal` cache so the optimiser doesn't double-compute.

### Arbitrage handling
- **`g(k)` (Durrleman butterfly)** with full analytical gradient w.r.t. `(a, b, ρ, m, σ)` — this is the only repo of the five where the no-arb penalty's gradient is differentiated by hand instead of left to numerical differencing. Performance and convergence both benefit.
- **Call-spread monotonicity** as an *additional* penalty layered on top of `g(k)` — defends against the case where `g(k)` is positive on the diagnostic grid but the *discrete* call-spread is still negative because of grid resolution. Belt-and-suspenders.
- **SSVI module** (in `algorithms/ssvi/surface.py`): unconstrained reparameterisation via `softplus` (positive `θ` increments → monotone `θ(T)`), `sigmoid` (`γ ∈ [γ_min, γ_max]`), `tanh` (`ρ ∈ (−ρ_bound, ρ_bound)`). The constraints are **baked into the parameter space**, so the optimiser is fully unconstrained — a classic and clean technique. Strict-no-arb mode raises `CalculationError` if margins are negative.
- **Diagnostic** records `min_g` and `envelope_violations_pct` post-fit; downgrades status from `success` to `warning` if `min_g < −10⁻⁶`.

### Weighting scheme
**Vega+spread by default**, with explicit fallback logic:
1. Compute vega weights from `√T · φ(d₁)` (forward-measure Black vega).
2. If bid/ask are available **and** ≥5 valid spreads exist **and** ≥50% slice coverage → multiply by `1/spread`.
3. Else if volume is available → multiply by `volume`.
4. Else → vega only.
5. Normalise so the mean weight = 1, then clip to `[10⁻⁶, weight_cap=25]`.
The fallback choice is *logged* in the diagnostic (`auxiliary_source` ∈ `{measurement, volume, none}`, `fallback_reason` string). This is **exactly the auditable weighting pipeline our `weights vs fit-quality` deliverable in PROJECT.md week 7 needs**.

### Tests
~1,165 lines of SVI tests under `tests/core/svi/`: synthetic-smile generators (you fit a known SVI surface and assert recovery within tolerance), diagnostic-only tests, surface-fitting tests, and SSVI-specific calibration tests. **Quality is high**: tests use parametric SVI ground truth, not real market data, so failures localise to the fitter. The pattern (generate synthetic smile → fit → assert `|θ̂ − θ| < ε` *and* `min_g ≥ 0`) is exactly the right level of verification.

### Stealable patterns
- **Frozen `@dataclass(frozen=True)` for `SVIParameters` with constraint validation in `__post_init__`** (`b ≥ 0`, `|ρ| < 1`, `σ > 0`). Invalid parameters cannot exist in memory. This is the immutability rule from `~/.claude/rules/coding-style.md` applied to numerical objects.
- **Analytical Jacobian shipped alongside the objective** as a returned tuple `(value, grad)` with an `np.array_equal`-keyed cache. L-BFGS-B with a real gradient converges in single-digit iterations on synthetic smiles. Numerical Jacobians are a tax we should not pay.
- **Soft constraints as differentiable penalties**, never `scipy`'s `NonlinearConstraint` (which forces SLSQP and is slow). Adopt `loss = data + λ_butterfly · penalty_b + λ_callspread · penalty_cs + λ_envelope · penalty_env + λ_smile_floor · penalty_sf + λ_reg · b²`. The penalty weights are configuration, not hard-coded.
- **Unconstrained reparametrisation for SSVI**: `softplus` for positive increments, `sigmoid` for bounded ranges, `tanh` for `ρ`. The optimiser doesn't know there are constraints, so any unconstrained method works. Adopt for SSVI in PROJECT.md week 6.
- **Multi-start seeding strategy**: heuristic (local slope) + QE split seeds (5–10 `(m, σ)` candidates, solve inner LSQ to get `(a, b, ρ)`) + JW-perturbed seeds (5 named directions: flatter wings, steeper wings, level up, level down, heavier skew). Five named directions in **JW space** is far better than `n` uniform random samples in raw space.
- **Auditable weighting fallback**: log which weighting source was used and *why* the preferred one was rejected (`reason ∈ {measurement_insufficient, volume_unavailable, ...}`). Without this, "weights vs fit quality" comparisons are not reproducible.
- **Diagnostic dataclass as a first-class output of every fit**, not a side-effect of logging. Calibrate returns `(params, diagnostics)`; diagnostics is a `@dataclass` with named fields (`min_g`, `rmse_weighted`, `rmse_unweighted`, `residual_mean`, `envelope_violations_pct`, `iterations`, `chosen_start_origin`, …). Diagnostics fall out of the fit *for free*; if they're not in the return value, nobody computes them later.
- **Synthetic-smile round-trip tests**: pick a known `SVIParameters`, generate `IV(k_i)` on a grid, fit, assert parameters recovered to `5σ` of analytical precision AND `min_g ≥ 0`. Trivial to write, catches 80% of regressions.

### Anti-patterns
- **Module size: 1,961 lines in `shared/svi.py`**. `~/.claude/rules/coding-style.md` says 800 max. The penalty functions, weight builders, seed generators, options dataclass, and the calibration entrypoint should each be in its own file. We will split from day 1.
- **Conditional global stage**: differential evolution is *optional* and configured by `options.global_solver = "de"`. If you flip it on, every fit takes seconds; if off, you can drop into local minima on noisy slices. There is no diagnostic to detect when DE *should* have been on. We need a heuristic (e.g., wide IV-RMSE confidence interval over multi-start) that triggers DE automatically, not a config toggle the user has to know to flip.
- **Magic penalty weights in defaults** (`butterfly_weight`, `callspread_weight`, `envelope_weight`, `regularisation`) live in `SVICalibrationOptions` defaults but their relative scale is uncommented. Anyone tuning will not know whether `butterfly=10` and `regularisation=1e-3` are commensurate. We must document the *scale relative to the median residual squared*.

---

## 4. `thedatabeat/SVI`

| Field | Value |
|---|---|
| URL | https://github.com/thedatabeat/SVI |
| Stars (2026-05-10) | 53 |
| Last commit | 2017-06-21 (stale — 9 years) |
| License | none declared |
| Lines of fitting code | ~260 (single script `SVI1.04.py`) |

### Summary
A single-file 260-line research script accompanying a self-published note (11 PDFs in the repo) that argues for a **hyperbola-asymptote parametrisation** `(m₁, m₂, q₁, q₂, c)` instead of raw `(a, b, ρ, m, σ)`. The claim is "numerically more stable" because each parameter has a direct geometric meaning (slope and intercept of each wing's asymptote, vertical width `c`). The arbitrage-handling story is an **iteratively-doubled penalty factor** (`bpen *= 2` on each pass until the residual butterfly violation falls under `1e-3`). Reads as a homework exercise extended to a small note — not a library — but the alternative parametrisation is interesting.

### Calibration approach
- IV inversion: `scipy.optimize.bisect` on `BS(σ) − price = 0` with bracket `[−1, 100]` (yes, negative lower bound) and `xtol=1e-3`. The negative bracket "works" only because the function is monotone in σ and `bisect` only needs a sign change; the loose tolerance loses ≥3 significant digits of IV.
- Initial guess: bin observed `k` into 5 equal-width intervals, take per-bin mean `(k̄, w̄)`, solve a quadratic-form linear system for the implicit conic; if it's already a hyperbola, use those parameters; otherwise project to the nearest hyperbola via `leastsq`. **This is a clean initialisation idea**: the asymptote-fit conic gives you an unbiased starting hyperbola with zero hand-tuning.
- Objective: sum-of-squared residuals on **mid prices** (`np.maximum` hinge) + double-penalty for butterfly and calendar. The hinge is `e + (√(sum(e)² + (cpen·calarbT + bpen·butarbT)² · n) − sum(e)) / n` — an unusual closed form, basically a smoothed L1 of total arbitrage violation.
- Penalty scheme: `bpen = cpen = 128` initial, doubled each outer pass until `max(butarb, calarb) ≤ 0.001`. **No upper bound on the doubling.** In pathological cases this loops forever.

### Arbitrage handling
- Butterfly via Durrleman `g(k)`, integrated over the strike grid (`sum max(0, −g)`).
- Calendar via pointwise `(w(k, T_next) − w(k, T_prev))⁺` summed across the grid.
- Both **enforced via outer-loop penalty doubling**, not constraints — a poor man's augmented Lagrangian.

### Weighting scheme
Uniform on price residuals. *Not* IV, *not* total variance, *not* vega. Fitting prices means short-dated wings have miniscule price scale and contribute nothing; long-dated ATM dominates. This is the **single biggest unforced error in the script**.

### Tests
None. Just generated PDFs (`SVI104-1.pdf` … `SVI104-11.pdf`).

### Stealable patterns
- **Conic-fit initialisation**: solve a 2D linear system on bin-averaged `(k̄, w̄)` pairs to get a candidate hyperbola, then project to the nearest valid hyperbola. This is a closed-form competitor to QE split seeds and worth A/B'ing against them. Cheap.
- **Hyperbola-asymptote parametrisation** as an *alternative* to raw and JW. Each parameter has an intuitive meaning (left/right wing slope, intercepts, vertical width). Useful if we ever need to *display* SVI fits to a non-quant: showing "left wing slope = 0.8" beats "ρ = 0.31, σ = 0.18". Probably not adopted for fitting but worth a column in the diagnostics dataframe.

### Anti-patterns
- **Fitting to prices, not IV or total variance**: in any slice with strike range covering ATM to deep-OOT, the price scale spans 4 orders of magnitude. The optimiser will minimise ATM error and ignore the wings. Lee (2004) wing slopes are precisely what gets thrown away. *Reject.*
- **`bisect(..., a=−1, b=100, xtol=1e-3)`**: the bracket is sloppy, the tolerance is awful. `1e-3` on σ = 0.20 is a 0.5% relative error, which dominates over any modelling skill. The IV grid is *the input* to SVI fitting; cheap IVs poison the fit. Adopt rational-Chebyshev (Jäckel) or `brentq` with `xtol=1e-12`.
- **Penalty-doubling loop with no termination guarantee**: `bpen` and `cpen` start at 128 and double on each failed outer pass. There is no `max_pen` or iteration cap. On a slice with a genuine arbitrage in the data (e.g., crossed bid/ask), the loop never converges.
- **Hardcoded constants at the top of the script** (`S0 = 179.83`, `r = 0.005`, `q = 0.026`). The repo is unrunnable on any other ticker without editing the source.
- **No license declared** — any pattern we *adopt* must be a re-implementation from a published paper (Gatheral & Jacquier, Zeliade), not copied from this code. The hyperbola parametrisation is published in Damghani & Kos (2014) and elsewhere, so we are safe to cite a paper, not this repo.

---

## 5. `ynouri/pysabr`

| Field | Value |
|---|---|
| URL | https://github.com/ynouri/pysabr |
| Stars (2026-05-10) | 602 |
| Last commit | 2022-04-21 (~4 years stale) |
| License | MIT |
| Lines of fitting code | ~330 in `models/`, ~430 in tests |

### Summary
Reference Python implementation of Hagan (2002) SABR lognormal & normal expansions, plus Hagan (2013) normal correction. It is **not** SVI but is included per R04's "useful comparison for calibration patterns" — pysabr is the *cleanest* small-model calibration codebase I have seen. The repository's signal-to-noise ratio is much higher than any SVI repo because the model is small enough that the engineering can be opinionated. The fitter uses **L-BFGS-B with simple non-negativity bounds** on `(α, ρ, volvol)`, an L2 objective on `(σ_model − σ_market)`, and a thoughtful test suite (separate per-paper directories, parametric round-trip tests, `limit_cases/test_flat_smile.py` covering the model degeneracies).

### Calibration approach
- Object-orientated model class (`BaseLognormalSABR`) with `fit(k, v_sln, initial_guess=[α₀, ρ₀, ν₀])` and `lognormal_vol(k)` methods.
- Optimiser: `scipy.optimize.minimize(method='L-BFGS-B', bounds=[(1e-4, None), (−0.9999, 0.9999), (1e-4, None)])`.
- Objective: `sum((σ_model · 100 − σ_market)²)` — units in vol points (×100), simple L2.
- `alpha` is solved as the real root of a cubic when ATM normal vol is provided, with `np.roots` and a tie-break to the nearest first-guess. **This is a neat trick we will repurpose for SVI's `a` (linear) and `c, d` (linear in QE inner loop) — closed-form sub-problems wherever they exist.**

### Arbitrage handling
SABR is *not* arbitrage-free by construction (Hagan's expansion can yield negative density at low strikes — the "Hagan PDF" problem). pysabr does **not** check for or enforce no-arb. This is **honest** in context: the model is what it is, and the user is expected to live with its limits.

### Weighting scheme
Uniform on vol points.

### Tests
**The best test layout of the five**: `tests/black/`, `tests/hagan_2002_lognormal_sabr/`, `tests/hagan_2002_normal_sabr/`, `tests/limit_cases/`. Per-paper organisation means new papers get new directories — clean. `tests/black/test_conversion_round_trip.py` and `tests/limit_cases/test_flat_smile.py` are exactly the *boundary tests* PROJECT.md week 5 calls for. `pysabr` has `pytest.ini`, `conftest.py` for shared fixtures, and clearly separated unit/integration concerns.

### Stealable patterns
- **`pytest` layout organised by paper/source, not by code module**: `tests/zeliade_2009_qe/`, `tests/gatheral_2014_ssvi/`, `tests/lee_2004_wings/`. When a paper is updated or a new paper supersedes it, you can find every test that depended on the old result.
- **`limit_cases/` directory**: `test_flat_smile.py` asserts that a flat-IV input recovers `b ≈ 0` (no wing slope). Cheap degeneracy tests catch numerical instability that a synthetic random smile does not.
- **L-BFGS-B + analytical bounds is enough for 3-parameter calibration**: do not over-engineer. We will use *exactly this* for SABR/SSVI sub-problems and reserve multi-start + DE only for raw SVI.
- **Honest absence of arbitrage check** when the model genuinely cannot guarantee it: `pysabr` doesn't pretend SABR is arb-free. Carry the same honesty into our SVI vs SSVI comparison — raw per-slice SVI *cannot* guarantee calendar arb avoidance; document it, don't paper over it.
- **`pytest.ini` + `conftest.py` for shared fixtures**: when several tests need the same calibrated model, build it in `conftest.py` once. Cuts test runtime in half on a small library.

### Anti-patterns
- **`if k <= 0 or f <= 0: return 0.`** in `lognormal_vol` (line 56). Silent zero for invalid inputs — anti-pattern. Either raise or return `nan`; never invent a number. Our IV inverter must raise on invalid inputs (vollib's style: named exceptions).
- **`alpha` cubic-root solver picks `np.argmin(|root − v_atm · f^{1−β}|)`** as a heuristic for the "physical" root. Works most of the time; fails silently in degenerate parameter regions. Better to enumerate, test each root for the cubic's discriminant region, and *raise* if more than one positive real root exists in the expected band.

---

## Synthesis

Five takeaways from reading the actual code:

1. **Loss space matters more than optimiser choice.** Of the five repos, the *least* arbitrary distinction is which solver you pick (L-BFGS-B vs SLSQP vs DE vs NM all converge given decent initialisation). The *most* arbitrary distinction is what you put inside the squared residual: prices (thedatabeat — bad), total variance (oipd, yifandill — good for the inner LSQ), implied vol points (pysabr — fine if `T` is fixed), or vega-weighted IV (oipd — best practice). PROJECT.md week 7 must compare *at least* {uniform-w, vega-w, spread-w, Huber-w} with the *same* solver — controlling for solver is the only way the comparison is honest.

2. **The optimiser is only as good as the seeds.** Every fitter that "just works" (oipd, yifandill QE) does multi-start with at least one structured seed (Zeliade QE split, JW directions, or both). Every fitter that "kind of works" (yifandill SLSQP, thedatabeat) does a single heuristic start. **Adopt structured multi-start from day 1; do not let an optimisation question become a debugging question.**

3. **Soft penalties with analytical gradients beat hard constraints.** OIPD's L-BFGS-B + Jacobian + soft butterfly/call-spread/envelope penalties is faster, more robust, and *more inspectable* than yifandill's SLSQP + `NonlinearConstraint`. Hard constraints either pull the solution to the boundary (giving a flat `g(k) ≈ 0` slice with garbage residuals) or fail to converge entirely. The only reason to prefer hard constraints is if the spec requires `g(k) ≥ 0` exactly — which it doesn't; PROJECT.md §3.5 explicitly asks for a *tolerance*.

4. **Diagnostics are not a deliverable, they are an input.** OIPD's `SVICalibrationDiagnostics` records `min_g`, weighted/unweighted RMSE, envelope violations, weighting source used, fallback reason, multi-start chosen-seed origin — all returned from the fit, not logged. Without this, you cannot answer week-11 questions like "what fraction of fits used vega-only weights vs spread-augmented" or "did we ever drop into multi-start fallback paths". **Diagnostics return value, not stdout.**

5. **Tests are the cheapest defence against the most expensive bug class.** OIPD and pysabr have synthetic round-trip tests; yifandill and thedatabeat have none. The latter pair both ship the Durrleman `g(k)` check, but in neither repo is the check itself tested — i.e., neither author can prove the detector flags a known-bad surface. PROJECT.md §6.14 calls this out explicitly: build the synthetic-arbitrageable surface fixture in `tests/test_arbitrage.py` *before* writing the production detector. R04's takeaway: **the detector and its tests ship together or not at all**.

---

## Decisions deferred to R07 ADRs

This survey surfaced architectural choices that cannot be resolved by reading other people's code; they need a written ADR and (where the survey doesn't dictate) a small experiment.

1. **Loss function for per-slice SVI**. Candidates: L2 on total variance (yifandill, oipd); L2 on IV (pysabr); vega-weighted L2 on IV (oipd default); Huber on total variance with spread-adaptive `δ` (oipd advanced); price-space L2 (thedatabeat — rejected). *Recommended default: vega-weighted L2 on IV, with Huber as a configurable mode for messy slices.*

2. **Optimiser stack**. Hard SLSQP+`NonlinearConstraint` (yifandill) vs soft-penalty + L-BFGS-B + analytical Jacobian (oipd) vs DE-only (yifandill DE). *Recommended: soft penalties + L-BFGS-B + Jacobian; DE as multi-start helper, not primary.* Need to write an analytical Jacobian module that returns `(w, dw, w', dw', w'', dw'')` exactly the way oipd does.

3. **Initialisation strategy**. Single heuristic (yifandill SLSQP, thedatabeat polish-only) vs QE split-seeds (yifandill QE, oipd) vs JW-perturbed directions (oipd) vs conic-fit (thedatabeat). *Recommended: structured multi-start = heuristic + QE split (~6 seeds) + JW-perturbed (~5 named directions). Conic-fit kept as a fallback to evaluate empirically.*

4. **Constraint enforcement**. Hard (`NonlinearConstraint`, augmented Lagrangian via penalty doubling) vs soft (differentiable penalty + tolerance). *Recommended: soft. Tolerance `ε_butterfly = 1e-6` on `min_g`, fits with `min_g ∈ [−ε, 0)` downgraded to status `"warning"` but returned (not raised); fits with `min_g < −ε` raise.* Mirrors oipd's status-downgrade pattern.

5. **Parametrisation**. Raw `(a, b, ρ, m, σ)` (all 5 repos), JW `(v, ψ, p, c, v_min)` (oipd seeds + display), hyperbola-asymptote `(m₁, m₂, q₁, q₂, c)` (thedatabeat). *Recommended: raw in storage and tests (canonical); JW for multi-start seeding and for the report's parameter-stability plots (more interpretable in the dynamics workstream).* Hyperbola: add as a diagnostic display column only.

6. **Weighting scheme contract**. Hardcoded vega (DE), vega+spread+volume with measurement-quality gating (oipd), uniform (yifandill SLSQP/QE, pysabr, thedatabeat). *Recommended: oipd-style auditable fallback chain. Diagnostic must record the source used and the fallback reason.* This is the deliverable for PROJECT.md week 7.

7. **Calendar-arb enforcement for raw SVI**. Hard pointwise constraint (yifandill SLSQP), penalty-doubling outer loop (thedatabeat), post-hoc `a`-bump (yifandill QE, anti-pattern), or *don't enforce raw SVI globally — switch to SSVI for calendar-arb-free guarantee* (PROJECT.md week 6). *Recommended: per-slice raw SVI for diagnostics and PROJECT.md week 4–5; SSVI for the production surface from week 6 onward, with raw-SVI per slice as a sanity baseline.*

---

## One specific design choice where reasonable people disagree

**Loss function: price-space L2 vs IV-space L2 vs total-variance-space L2.**

- **Price-space L2** (thedatabeat): defensible if you genuinely care about *replication cost* — your downstream is option-pricing-PnL, and you want the fit to minimise dollar replication error.
- **IV-space L2** (pysabr, oipd default): defensible if you care about *market-comparison* — your downstream is showing the fit alongside quoted IVs in a smile chart, and the natural unit is vol points.
- **Total-variance-space L2** (yifandill, oipd internals): defensible if you care about *parameter stability across maturities* — total variance scales linearly with `T`, so an L2 in `w` weights long-dated quotes more heavily and tends to give better-behaved term structure.

These are not equivalent. For a typical SPX slice spanning −0.20 ≤ k ≤ +0.10 and short-dated 30 days, the same fit can be the *winner* in price-space and the *loser* in IV-space, because price L2 over-weights the ATM body while IV L2 over-weights the wings. Roper (2010) prefers price-space (no-arb is a price condition). Gatheral & Jacquier (2014) work in total-variance (the SVI calibration is set up that way). Practitioners I have read variously prefer IV (because it is what quote screens display) and vega-weighted IV (a smooth interpolant between IV and price). **There is no clean theoretical winner.** The reasonable thing — and what PROJECT.md week 7 demands — is to evaluate {price, IV, total-variance, vega-IV, spread-IV, Huber-total-variance} on the *same* data and report the table.

R07's loss-function ADR will pick a default but must explicitly say: "this is our default; the comparison table in week 7 evaluates the alternatives; we will revisit if the table reveals a clear winner."
