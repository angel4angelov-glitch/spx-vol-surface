"""Tests for the Slice I dynamics/pca module.

Seven tests covering:

  T1. Synthetic 3-factor surface → exact factor recovery
      (variance shares, sign-normalised loadings, K-selection).
  T2. ``area_weights`` on a hand-built cell list: half-step k-axis
      convention from [ADR 0004](../docs/adr/0004_pca_grid.md), T-axis
      unweighted.
  T3. K-selection behaviour: smallest K reaching the cumulative-variance
      target, with the ``max_k`` cap binding when the target is loose.
  T4. Sign convention: largest-absolute-entry of each eigenvector is
      positive; factor scores flip consistently so reconstruction is
      preserved.
  T5. ``PcaInputs`` / ``PcaResult`` frozen-dataclass guard.
  T6. Real-data smoke: build inputs from the H aggregate parquet, fit PCA,
      assert structural invariants (no NaN, K within cap, ≥ 90 %
      cumulative variance). No assertion on factor-naming — that lives in
      the report.
  T7. Verification-loop-shaped cross-check: ``_fit_pca_via_svd`` (a
      private alternative path) agrees with ``fit_pca`` to 1e-10 on
      eigenvalues and 1e-8 on absolute loadings.
"""

from __future__ import annotations

import datetime as dt
from dataclasses import FrozenInstanceError
from pathlib import Path

import numpy as np
import pytest

from volsurface.dynamics.pca import (
    PcaInputs,
    PcaResult,
    _fit_pca_via_svd,
    area_weights,
    build_inputs,
    fit_pca,
)

ROOT = Path(__file__).resolve().parents[1]
AGG_PATH = ROOT / "data" / "processed" / "aggregate_2023-09-01_2025-08-29.parquet"

# Restricted 18-cell sub-grid from ADR 0004 amendment / Slice I empirical pick.
_SLICE_I_CELLS: tuple[tuple[float, int], ...] = (
    (-0.30, 90),
    (-0.20, 60),
    (-0.20, 90),
    (-0.20, 180),
    (-0.10, 30),
    (-0.10, 60),
    (-0.10, 90),
    (-0.10, 180),
    (0.00, 30),
    (0.00, 60),
    (0.00, 90),
    (0.00, 180),
    (0.05, 30),
    (0.05, 60),
    (0.05, 90),
    (0.05, 180),
    (0.10, 90),
    (0.15, 90),
)


# ---------------------------------------------------------------------------
# T1 — Synthetic 3-factor surface, exact recovery
# ---------------------------------------------------------------------------


def test_t1_synthetic_three_factor_recovery() -> None:
    """A surface with known 3-factor structure must yield top-3 PCs
    that recover the planted loadings and variance shares.

    Construction:
      - 35 cells in a coarse `(k, T)` rectangle: 7 strikes × 5 tenors.
      - 3 orthonormal loading vectors `V[:3]` (level / skew / term proxies).
      - Score vectors drawn from `N(0, diag(λ))` with
        `λ = [0.70, 0.20, 0.05]`.
      - Levels reconstructed from differences via cumulative sum;
        first-differencing in `fit_pca` recovers the score increments.
      - Tiny isotropic noise floor for numerical realism.
    """
    rng = np.random.default_rng(seed=0)
    n_diff = 400
    n_dates = n_diff + 1
    strikes = (-0.30, -0.20, -0.10, 0.00, 0.05, 0.10, 0.15)
    tenors = (30, 60, 90, 180, 365)
    cells = tuple((float(k), int(T)) for k in strikes for T in tenors)
    n_cells = len(cells)
    assert n_cells == 35

    # Build 3 orthonormal loading vectors via QR of a random Gaussian matrix.
    A = rng.standard_normal((n_cells, 3))
    Q, _ = np.linalg.qr(A)
    V = Q.T  # (3, n_cells) rows = loadings

    lam = np.array([0.70, 0.20, 0.05])
    score_diffs = rng.standard_normal((n_diff, 3)) * np.sqrt(lam)
    diff_matrix = score_diffs @ V  # (n_diff, n_cells)
    diff_matrix += rng.standard_normal(diff_matrix.shape) * 1e-4

    # Build levels from cumsum so that fit_pca's diff step recovers `diff_matrix`.
    levels = np.vstack([np.zeros((1, n_cells)), np.cumsum(diff_matrix, axis=0)])
    base_date = dt.date(2024, 1, 1)
    dates = tuple(base_date + dt.timedelta(days=i) for i in range(n_dates))

    inputs = PcaInputs(dates=dates, cells=cells, surface_matrix=levels)
    result = fit_pca(inputs, max_k=5, variance_target=0.95)

    # K must be 3 — top-3 components carry > 95 % of the planted variance.
    assert result.k_selected == 3, f"expected K=3; got K={result.k_selected}"

    # Eigenvalues monotone non-increasing.
    eig = np.asarray(result.eigenvalues)
    assert np.all(np.diff(eig) <= 1e-12)

    # Top-3 explained-variance ratio close to lam / sum(lam) (plus noise share).
    evr = np.asarray(result.explained_variance_ratio[:3])
    expected_shares = lam / lam.sum()
    np.testing.assert_allclose(evr, expected_shares, atol=2e-2)

    # Sign-normalised eigenvectors recover the planted loadings up to row
    # permutation and sign. Eigenvectors are weighted-space loadings; to
    # compare to V we need to remove the weight: V_recovered = sqrt(W)^-1 @ U.
    weights = np.asarray(result.weights)
    sqrt_w = np.sqrt(weights)
    U = np.asarray(result.eigenvectors[:3])  # (3, n_cells), weighted-space
    V_recovered = U / sqrt_w[np.newaxis, :]
    # Normalise V_recovered rows (they are unit-norm in weighted space, not
    # in original space).
    V_recovered = V_recovered / np.linalg.norm(V_recovered, axis=1, keepdims=True)

    # Match each planted loading to its best-matching recovered loading.
    for k in range(3):
        cosines = np.abs(V_recovered @ V[k])
        assert (
            cosines.max() > 0.98
        ), f"planted loading {k} not recovered; max |cosine|={cosines.max():.4f}"


# ---------------------------------------------------------------------------
# T2 — area_weights
# ---------------------------------------------------------------------------


def test_t2_area_weights_half_step_k_axis() -> None:
    """Half-step k-axis convention from ADR 0004.

    Constructed cells use strikes (-0.20, -0.10, 0.00, +0.10, +0.20) — non-
    uniform spacing — at two tenors (30d, 90d). Expected weights from the
    half-step convention:

      k=-0.20 (left edge):  (-0.10 - (-0.20))/2 = 0.05
      k=-0.10:              (0.00 - (-0.20))/2 = 0.10
      k= 0.00:              (0.10 - (-0.10))/2 = 0.10
      k=+0.10:              (0.20 -  0.00)/2 = 0.10
      k=+0.20 (right edge): (0.20 -  0.10)/2 = 0.05

    Sum on the 5-strike axis = 0.40 = k_max - k_min. T axis unweighted
    (weight is keyed only on k, broadcast across tenors).
    """
    strikes = (-0.20, -0.10, 0.00, 0.10, 0.20)
    tenors = (30, 90)
    cells = tuple((float(k), int(T)) for k in strikes for T in tenors)
    weights = area_weights(cells)

    assert weights.shape == (len(cells),)
    expected_by_k = {-0.20: 0.05, -0.10: 0.10, 0.00: 0.10, 0.10: 0.10, 0.20: 0.05}
    for (k_val, _T), w in zip(cells, weights, strict=True):
        np.testing.assert_allclose(float(w), expected_by_k[k_val], atol=1e-12)
    # Sum equals the moneyness interval width (each tenor contributes the
    # same axis-sum; total sum = n_tenors * (k_max - k_min)).
    np.testing.assert_allclose(weights.sum(), len(tenors) * 0.40, atol=1e-12)


def test_t2b_area_weights_uniform_spacing_equal_interior() -> None:
    """Uniform k spacing → all interior weights equal, edges half."""
    strikes = (-0.10, 0.00, 0.10, 0.20)
    cells = tuple((float(k), 30) for k in strikes)
    weights = area_weights(cells)
    expected = np.array([0.05, 0.10, 0.10, 0.05])
    np.testing.assert_allclose(weights, expected, atol=1e-12)


# ---------------------------------------------------------------------------
# T3 — K selection
# ---------------------------------------------------------------------------


def test_t3_k_selection_variance_target_and_cap() -> None:
    """Same synthetic surface tested under three (target, cap) combinations.

    Planted variance shares: [0.85, 0.10, 0.04, 0.008, 0.002] across 5
    factors → cumulative [0.85, 0.95, 0.99, 0.998, 1.000].

      target=0.80, max_k=5 → K=1 (cumulative hits 0.85 at K=1)
      target=0.90, max_k=5 → K=2 (cumulative hits 0.95 at K=2)
      target=0.99, max_k=5 → K=3 (cumulative hits 0.99 at K=3)
      target=0.99, max_k=2 → K=2 (cap binds; flag surfaces via report,
                                   not asserted here)
    """
    rng = np.random.default_rng(seed=1)
    n_diff = 600
    strikes = (-0.10, 0.00, 0.10)
    tenors = (30, 60, 90, 180)
    cells = tuple((float(k), int(T)) for k in strikes for T in tenors)
    n_cells = len(cells)

    A = rng.standard_normal((n_cells, 5))
    Q, _ = np.linalg.qr(A)
    V = Q.T  # (5, n_cells)
    lam = np.array([0.850, 0.100, 0.040, 0.008, 0.002])
    scores = rng.standard_normal((n_diff, 5)) * np.sqrt(lam)
    diffs = scores @ V + rng.standard_normal((n_diff, n_cells)) * 1e-5
    levels = np.vstack([np.zeros((1, n_cells)), np.cumsum(diffs, axis=0)])
    dates = tuple(dt.date(2024, 1, 1) + dt.timedelta(days=i) for i in range(n_diff + 1))
    inputs = PcaInputs(dates=dates, cells=cells, surface_matrix=levels)

    assert fit_pca(inputs, max_k=5, variance_target=0.80).k_selected == 1
    assert fit_pca(inputs, max_k=5, variance_target=0.90).k_selected == 2
    assert fit_pca(inputs, max_k=5, variance_target=0.99).k_selected == 3
    # Cap binds.
    assert fit_pca(inputs, max_k=2, variance_target=0.99).k_selected == 2


# ---------------------------------------------------------------------------
# T4 — sign convention
# ---------------------------------------------------------------------------


def test_t4_sign_convention_largest_abs_positive() -> None:
    """For every eigenvector, the entry of largest absolute value must be
    positive. Factor scores must flip consistently so the reconstruction
    ``scores @ eigenvectors`` is unchanged.
    """
    rng = np.random.default_rng(seed=2)
    n_diff = 300
    n_cells = 8
    A = rng.standard_normal((n_cells, n_cells))
    Q, _ = np.linalg.qr(A)
    lam = np.linspace(1.0, 0.05, n_cells)
    scores = rng.standard_normal((n_diff, n_cells)) * np.sqrt(lam)
    diffs = scores @ Q.T + rng.standard_normal((n_diff, n_cells)) * 1e-5
    levels = np.vstack([np.zeros((1, n_cells)), np.cumsum(diffs, axis=0)])

    cells = tuple((float(k), 90) for k in np.linspace(-0.2, 0.2, n_cells))
    dates = tuple(dt.date(2024, 1, 1) + dt.timedelta(days=i) for i in range(n_diff + 1))
    inputs = PcaInputs(dates=dates, cells=cells, surface_matrix=levels)
    result = fit_pca(inputs, max_k=5, variance_target=0.95)

    eigvecs = np.asarray(result.eigenvectors)
    for i, row in enumerate(eigvecs):
        idx = int(np.argmax(np.abs(row)))
        assert row[idx] > 0.0, f"eigenvector {i}: largest-abs entry not positive ({row[idx]})"

    # Reconstruction sanity: factor_scores @ eigenvectors (in weighted space)
    # should reproduce the weighted, centred, first-differenced matrix up to
    # the residual variance from components beyond K.
    weights = np.asarray(result.weights)
    sqrt_w = np.sqrt(weights)
    raw_levels = np.asarray(inputs.surface_matrix)
    raw_diff = np.diff(raw_levels, axis=0)
    centred = raw_diff - raw_diff.mean(axis=0, keepdims=True)
    weighted = centred * sqrt_w[np.newaxis, :]

    K = result.k_selected
    scores_full = np.asarray(result.factor_scores)  # (n_diff, K)
    vecs = eigvecs[:K]
    reco_K = scores_full @ vecs  # in weighted space
    # Residual norm should drop monotonically as K grows; for the
    # explained-variance-ratio definition the residual fraction equals
    # 1 - cumulative_variance_ratio[K-1].
    cumvar = result.cumulative_variance_ratio[K - 1]
    total_var = float((weighted**2).sum() / weighted.shape[0])
    residual_var = float(((weighted - reco_K) ** 2).sum() / weighted.shape[0])
    np.testing.assert_allclose(residual_var / total_var, 1.0 - cumvar, atol=1e-8)


# ---------------------------------------------------------------------------
# T5 — frozen dataclass guard
# ---------------------------------------------------------------------------


def test_t5_frozen_dataclass_guard() -> None:
    inputs = PcaInputs(
        dates=(dt.date(2024, 1, 1),),
        cells=((0.0, 30),),
        surface_matrix=np.zeros((1, 1), dtype=np.float64),
    )
    with pytest.raises(FrozenInstanceError):
        inputs.dates = ()  # type: ignore[misc]

    result = PcaResult(
        eigenvalues=(1.0,),
        eigenvectors=((1.0,),),
        explained_variance_ratio=(1.0,),
        cumulative_variance_ratio=(1.0,),
        factor_scores=((0.0,),),
        dates_diff=(),
        k_selected=1,
        weights=(1.0,),
    )
    with pytest.raises(FrozenInstanceError):
        result.k_selected = 2  # type: ignore[misc]


# ---------------------------------------------------------------------------
# T6 — real-data smoke
# ---------------------------------------------------------------------------


@pytest.mark.skipif(not AGG_PATH.exists(), reason="H aggregate parquet not available")
def test_t6_real_data_smoke() -> None:
    inputs = build_inputs(AGG_PATH, included_cells=_SLICE_I_CELLS)
    n_dates, n_cells = inputs.surface_matrix.shape
    assert n_cells == len(_SLICE_I_CELLS) == 18
    # Balanced-panel pick computed at slice prep: 354 dates retained.
    assert n_dates >= 300, f"surface_matrix unusually short ({n_dates} dates)"
    assert not np.isnan(inputs.surface_matrix).any(), "balanced panel must have no NaN"

    result = fit_pca(inputs, max_k=5, variance_target=0.90)
    assert 1 <= result.k_selected <= 5
    cum = np.asarray(result.cumulative_variance_ratio)
    assert cum[-1] >= 0.99 - 1e-12, "cumulative variance over all components must reach ~1"
    # K = smallest s.t. cum >= 0.90 (or 5 if 0.90 unreachable)
    if cum[4] >= 0.90:
        assert cum[result.k_selected - 1] >= 0.90
    assert not np.isnan(np.asarray(result.eigenvectors)).any()
    assert not np.isnan(np.asarray(result.factor_scores)).any()


# ---------------------------------------------------------------------------
# T7 — verification-loop-shaped cross-check
# ---------------------------------------------------------------------------


def test_t7_eigh_vs_svd_cross_check() -> None:
    """``fit_pca`` (eigh path) and ``_fit_pca_via_svd`` (SVD path) must agree
    on eigenvalues to 1e-10 and on absolute loadings to 1e-8.

    Sign-ambiguity is tolerated by comparing |loading|; both paths apply the
    same sign convention but a clean SVD-vs-eigh cross-check is more robust
    if the comparison is sign-invariant.
    """
    rng = np.random.default_rng(seed=3)
    n_diff = 500
    strikes = (-0.20, -0.10, 0.00, 0.10, 0.20)
    tenors = (30, 60, 90, 180)
    cells = tuple((float(k), int(T)) for k in strikes for T in tenors)
    n_cells = len(cells)
    diffs = rng.standard_normal((n_diff, n_cells))
    levels = np.vstack([np.zeros((1, n_cells)), np.cumsum(diffs, axis=0)])
    dates = tuple(dt.date(2024, 1, 1) + dt.timedelta(days=i) for i in range(n_diff + 1))
    inputs = PcaInputs(dates=dates, cells=cells, surface_matrix=levels)

    a = fit_pca(inputs, max_k=5, variance_target=0.90)
    b = _fit_pca_via_svd(inputs, max_k=5, variance_target=0.90)

    np.testing.assert_allclose(a.eigenvalues, b.eigenvalues, atol=1e-10)
    abs_a = np.abs(np.asarray(a.eigenvectors))
    abs_b = np.abs(np.asarray(b.eigenvectors))
    np.testing.assert_allclose(abs_a, abs_b, atol=1e-8)
    assert a.k_selected == b.k_selected
