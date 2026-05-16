"""Surface-dynamics PCA on log-σ first differences (Slice I).

Implements the canonical Cont & da Fonseca (2002) decomposition specialised
to the [ADR 0004](../../../docs/adr/0004_pca_grid.md) `(k, T_days)` grid:

  1. Build a `(n_dates × n_cells)` log-σ matrix from the H aggregate +
     per-date `surface_grid.parquet` artefacts ([ADR 0010 §1](
     ../../../docs/adr/0010_pca_inputs.md)).
  2. First-difference on adjacent NYSE trading days (calendar gaps dropped,
     not annualised — [ADR 0005 §3](
     ../../../docs/adr/0005_differencing_stationarity.md)).
  3. Centre the difference panel and scale columns by `sqrt(area_weight)`
     so that `eigh` on the resulting cell-cell covariance is the area-
     weighted PCA of [ADR 0004 §"Area-weighting in the covariance"](
     ../../../docs/adr/0004_pca_grid.md).
  4. Select K = smallest such that cumulative explained variance ≥ target,
     capped at `max_k` ([ADR 0010 §4](../../../docs/adr/0010_pca_inputs.md)).
  5. Sign-normalise eigenvectors: the entry of largest absolute value is
     positive (eliminates the ±1 ambiguity for reproducibility and plot
     comparability across runs).

The module is pure functions plus frozen dataclasses; the only I/O is the
loader in :func:`build_inputs`. ``np.linalg.eigh`` is preferred over SVD on
the `(n_diff × n_cells)` matrix because the weighted cell-cell covariance
is symmetric and ``eigh`` is both faster and numerically more stable for
that case; :func:`_fit_pca_via_svd` is retained as an independent path used
in the test suite for numerical cross-check.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PcaInputs:
    """Validated PCA input panel — log-σ on a balanced `(n_dates × n_cells)` grid.

    Attributes
    ----------
    dates
        Tuple of dates in chronological order.
    cells
        Tuple of ``(k, T_days)`` pairs in the order the columns of
        ``surface_matrix`` appear.
    surface_matrix
        ``(n_dates, n_cells)`` array of log-σ. Must be NaN-free; balancing
        is the caller's responsibility (handled by :func:`build_inputs`).
    """

    dates: tuple[dt.date, ...]
    cells: tuple[tuple[float, int], ...]
    surface_matrix: np.ndarray


@dataclass(frozen=True)
class PcaResult:
    """Frozen PCA output bundle (eigh path)."""

    eigenvalues: tuple[float, ...]
    eigenvectors: tuple[tuple[float, ...], ...]
    explained_variance_ratio: tuple[float, ...]
    cumulative_variance_ratio: tuple[float, ...]
    factor_scores: tuple[tuple[float, ...], ...]
    dates_diff: tuple[dt.date, ...]
    k_selected: int
    weights: tuple[float, ...]


# ---------------------------------------------------------------------------
# Area weights — ADR 0004 §"Area-weighting in the covariance"
# ---------------------------------------------------------------------------


def area_weights(cells: Sequence[tuple[float, int]]) -> np.ndarray:
    """Per-cell area weights, half-step convention on the realised k-axis.

    Each cell `(k, T_days)` gets the half-step width in `k` against its
    in-set k-neighbours (interior: ``(k_{i+1} - k_{i-1}) / 2``, edges:
    ``(k_{edge_neighbour} - k_{edge}) / 2``). The T-axis is unweighted —
    every tenor at the same `k` shares the same weight, per the
    [ADR 0004](../../../docs/adr/0004_pca_grid.md) k-axis-only specification.

    The weights sum (per tenor present) to ``k_max - k_min`` of the realised
    moneyness axis. The dimensional offset from the full
    ``K_GRID[-1] - K_GRID[0]`` is immaterial because PCA loadings are
    invariant to a uniform rescaling of the covariance — only relative
    cell-to-cell weighting matters for loading shape.

    Raises
    ------
    ValueError
        If fewer than two unique `k` values are present (half-step
        ill-defined).
    """
    if not cells:
        return np.zeros(0, dtype=np.float64)

    unique_k = sorted({float(c[0]) for c in cells})
    if len(unique_k) < 2:
        raise ValueError(f"area_weights requires at least 2 unique k values; got {unique_k}")

    k_arr = np.asarray(unique_k, dtype=np.float64)
    n_k = k_arr.size
    half_step = np.empty(n_k, dtype=np.float64)
    half_step[0] = 0.5 * (k_arr[1] - k_arr[0])
    half_step[-1] = 0.5 * (k_arr[-1] - k_arr[-2])
    if n_k > 2:
        half_step[1:-1] = 0.5 * (k_arr[2:] - k_arr[:-2])

    weight_by_k = dict(zip(unique_k, half_step.tolist(), strict=True))
    return np.asarray(
        [weight_by_k[float(c[0])] for c in cells],
        dtype=np.float64,
    )


# ---------------------------------------------------------------------------
# Input builder — H aggregate + per-date surface_grid.parquet
# ---------------------------------------------------------------------------


def build_inputs(
    aggregate_path: Path,
    *,
    included_cells: Sequence[tuple[float, int]],
) -> PcaInputs:
    """Load the H aggregate, restrict to clean dates and `included_cells`,
    apply log, drop dates with any NaN in the restricted set.

    The aggregate parquet is metadata only (per-tenor SSVI parameters); the
    actual surface values live in the per-date
    ``data/processed/per_date/<date>/surface_grid.parquet`` artefacts. This
    function loads the per-date artefacts under
    ``<aggregate_dir>/per_date``.

    Parameters
    ----------
    aggregate_path
        Path to ``aggregate_*.parquet``. The function infers the per-date
        directory as ``aggregate_path.parent / "per_date"``.
    included_cells
        Sequence of ``(k, T_days)`` pairs to retain. Order is preserved as
        the column order of ``surface_matrix``.

    Returns
    -------
    PcaInputs
        Balanced panel (no NaN) — dates where any of the `included_cells`
        has a non-finite log-σ are dropped.

    Raises
    ------
    FileNotFoundError
        If `aggregate_path` or the per-date directory is missing.
    ValueError
        If after restriction the balanced panel is empty.
    """
    aggregate_path = Path(aggregate_path)
    if not aggregate_path.exists():
        raise FileNotFoundError(f"aggregate parquet not found: {aggregate_path}")
    per_date_dir = aggregate_path.parent / "per_date"
    if not per_date_dir.exists():
        raise FileNotFoundError(f"per-date directory not found: {per_date_dir}")

    agg = pd.read_parquet(aggregate_path)
    clean_mask = agg.groupby("date")["trigger_2_fired"].any() == False  # noqa: E712
    clean_dates_raw = sorted(clean_mask[clean_mask].index.tolist())

    cell_tuples = [(float(k), int(T)) for k, T in included_cells]
    n_cells = len(cell_tuples)

    rows: list[tuple[dt.date, np.ndarray]] = []
    for d in clean_dates_raw:
        d_str = d if isinstance(d, str) else d.isoformat()
        grid_path = per_date_dir / d_str / "surface_grid.parquet"
        if not grid_path.exists():
            continue
        grid = pd.read_parquet(grid_path).set_index(["k", "T_days"])
        sigma = grid["sigma"].where(grid["eligible"].astype(bool))
        # reindex returns NaN for missing labels; no exception is raised.
        cell_sigmas = sigma.reindex(cell_tuples).to_numpy(dtype=np.float64)
        if np.isnan(cell_sigmas).any():
            continue
        log_iv = np.log(cell_sigmas)
        # Convert string dates to date objects for the result tuple.
        d_obj = (
            dt.date.fromisoformat(d)
            if isinstance(d, str)
            else (d.date() if hasattr(d, "date") else d)
        )
        rows.append((d_obj, log_iv))

    if not rows:
        raise ValueError(f"after restricting to {n_cells} cells the balanced panel is empty")

    rows.sort(key=lambda r: r[0])
    dates_tuple = tuple(r[0] for r in rows)
    matrix = np.vstack([r[1] for r in rows])
    cells_tuple = tuple(cell_tuples)
    return PcaInputs(dates=dates_tuple, cells=cells_tuple, surface_matrix=matrix)


# ---------------------------------------------------------------------------
# Shared helpers (single canonical implementation, used by fit_pca AND any
# downstream consumer like the plot helper in scripts/run_pca.py)
# ---------------------------------------------------------------------------


def centred_weighted_diffs(inputs: PcaInputs, weights: np.ndarray) -> np.ndarray:
    """Centre first differences of ``inputs.surface_matrix`` and apply the
    `sqrt(weight)` column scaling.

    Single canonical implementation of the pre-eigendecomposition transform
    so the plot reconstruction-quality panel and `fit_pca` cannot drift
    apart silently.

    Returns ``(n_diff, n_cells)`` array.
    """
    levels = np.asarray(inputs.surface_matrix, dtype=np.float64)
    diffs = np.diff(levels, axis=0)
    diffs_centred = diffs - diffs.mean(axis=0, keepdims=True)
    sqrt_w = np.sqrt(np.asarray(weights, dtype=np.float64))
    return diffs_centred * sqrt_w[np.newaxis, :]


# ---------------------------------------------------------------------------
# Core fit — eigh path (primary)
# ---------------------------------------------------------------------------


def _select_k(
    explained_variance_ratio: np.ndarray,
    *,
    max_k: int,
    variance_target: float,
) -> int:
    """K = smallest such that cumulative ≥ target, capped at ``max_k``.

    If no K within the cap reaches the target, returns ``max_k`` (the cap
    binds and the caller's report should surface the underflow).
    """
    cum = np.cumsum(explained_variance_ratio)
    for k in range(1, max_k + 1):
        if k - 1 < cum.size and cum[k - 1] >= variance_target:
            return k
    return min(max_k, explained_variance_ratio.size)


def _sign_normalise(eigenvectors: np.ndarray, scores: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Flip signs so each eigenvector's largest-abs entry is positive.

    Scores flip consistently so ``scores @ eigenvectors`` is preserved.
    Returns new arrays; inputs are not modified.
    """
    eig_out = eigenvectors.copy()
    sc_out = scores.copy()
    for i in range(eig_out.shape[0]):
        idx = int(np.argmax(np.abs(eig_out[i])))
        if eig_out[i, idx] < 0.0:
            eig_out[i] *= -1.0
            sc_out[:, i] *= -1.0
    return eig_out, sc_out


def fit_pca(
    inputs: PcaInputs,
    *,
    max_k: int = 5,
    variance_target: float = 0.90,
) -> PcaResult:
    """Run the Slice-I PCA on the log-σ surface matrix in ``inputs``.

    Pipeline:

      1. First-difference: ``Δ_t = X_t - X_{t-1}`` along the date axis.
      2. Centre: subtract per-cell mean of differences.
      3. Apply area-weight scaling: ``Z = Δ_centred * sqrt(W)`` so that
         ``Z.T @ Z / n_diff`` is the area-weighted covariance.
      4. ``eigh`` on the symmetric cell-cell covariance ``Z.T @ Z /
         n_diff``; sort eigenvalues descending.
      5. Project ``Z @ V`` for factor scores; sign-normalise.
      6. Select K by the ADR 0010 §4 rule.

    See also
    --------
    _fit_pca_via_svd
        Independent SVD path used in the test suite for numerical
        verification-loop cross-check.
    """
    return _fit_pca_core(inputs, max_k=max_k, variance_target=variance_target, path="eigh")


def _fit_pca_via_svd(
    inputs: PcaInputs,
    *,
    max_k: int = 5,
    variance_target: float = 0.90,
) -> PcaResult:
    """Independent SVD-based PCA path for numerical cross-check.

    Uses ``np.linalg.svd`` on the weighted, centred difference matrix
    instead of ``eigh`` on the cell-cell covariance. Returns a ``PcaResult``
    of identical shape; eigenvalues / abs-loadings agree with
    :func:`fit_pca` to ~machine precision on well-conditioned inputs.
    """
    return _fit_pca_core(inputs, max_k=max_k, variance_target=variance_target, path="svd")


def _fit_pca_core(
    inputs: PcaInputs,
    *,
    max_k: int,
    variance_target: float,
    path: str,
) -> PcaResult:
    levels = np.asarray(inputs.surface_matrix, dtype=np.float64)
    if levels.ndim != 2:
        raise ValueError(f"surface_matrix must be 2-D; got shape {levels.shape}")
    n_dates, n_cells = levels.shape
    if n_dates < 3:
        raise ValueError(f"need at least 3 dates for a non-trivial diff PCA; got {n_dates}")
    if len(inputs.cells) != n_cells:
        raise ValueError(
            f"cells/surface_matrix mismatch: {len(inputs.cells)} cells vs " f"{n_cells} columns"
        )
    if len(inputs.dates) != n_dates:
        raise ValueError(
            f"dates/surface_matrix mismatch: {len(inputs.dates)} dates vs " f"{n_dates} rows"
        )

    weights = area_weights(inputs.cells)
    weighted = centred_weighted_diffs(inputs, weights)
    n_diff = weighted.shape[0]

    if path == "eigh":
        cov = (weighted.T @ weighted) / n_diff  # (n_cells, n_cells)
        eigvals_asc, eigvecs_cols_asc = np.linalg.eigh(cov)
        # eigh returns ascending — flip to descending.
        order = np.arange(eigvals_asc.size - 1, -1, -1)
        eigvals = eigvals_asc[order]
        eigvecs_cols = eigvecs_cols_asc[:, order]
        # Drop tiny negative eigenvalues from numerical noise.
        eigvals = np.where(eigvals < 0, 0.0, eigvals)
        eigvecs_rows = eigvecs_cols.T  # (n_cells, n_cells) rows = loadings
        scores = weighted @ eigvecs_cols  # (n_diff, n_cells)
    elif path == "svd":
        # weighted = U @ diag(s) @ V_T; columns of V are right singular vectors
        # = eigenvectors of (weighted.T @ weighted). Eigenvalues of the
        # covariance are s**2 / n_diff.
        U, s, V_T = np.linalg.svd(weighted, full_matrices=False)
        eigvals = (s**2) / n_diff
        eigvecs_rows = V_T  # already (n_components, n_cells)
        scores = weighted @ V_T.T
    else:
        raise ValueError(f"unknown path '{path}'")

    total_var = eigvals.sum()
    if total_var <= 0:
        raise ValueError("total variance is non-positive; input may be degenerate")
    evr = eigvals / total_var
    cum = np.cumsum(evr)
    k_selected = _select_k(evr, max_k=max_k, variance_target=variance_target)

    eigvecs_norm, scores_norm = _sign_normalise(eigvecs_rows, scores)

    dates_diff = tuple(inputs.dates[1:])

    return PcaResult(
        eigenvalues=tuple(float(v) for v in eigvals),
        eigenvectors=tuple(tuple(float(x) for x in row) for row in eigvecs_norm),
        explained_variance_ratio=tuple(float(v) for v in evr),
        cumulative_variance_ratio=tuple(float(v) for v in cum),
        factor_scores=tuple(tuple(float(x) for x in row) for row in scores_norm[:, :k_selected]),
        dates_diff=dates_diff,
        k_selected=int(k_selected),
        weights=tuple(float(w) for w in weights),
    )
