"""ADF stationarity tests with Holm-Bonferroni family-wise correction.

Pre-I dev-time analysis module: validates that the
[ADR 0005](../../../docs/adr/0005_differencing_stationarity.md) differencing
mandate holds empirically on the H-run surfaces before PCA consumes them.

Wraps ``statsmodels.tsa.stattools.adfuller`` (the standard library path —
[ADR 0009](../../../docs/adr/0009_h_production_run.md) precedent under
``[project.optional-dependencies] dev``). All public symbols are pure
functions or frozen dataclasses; no I/O, no global state.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from statsmodels.tsa.stattools import adfuller


@dataclass(frozen=True)
class AdfResult:
    """Single-series ADF outcome."""

    statistic: float
    pvalue: float
    nobs: int
    usedlag: int
    critical_values: dict[str, float]


@dataclass(frozen=True)
class StationarityReport:
    """Aggregate ADF outcome across a panel (e.g. PCA grid cells)."""

    n_nodes: int
    n_rejected_uncorrected: int
    n_rejected_holm: int
    alpha: float
    pvalues: tuple[float, ...]

    def summary(self) -> str:
        return (
            f"{self.n_rejected_uncorrected}/{self.n_nodes} reject H0 at "
            f"α={self.alpha:g} (uncorrected); "
            f"{self.n_rejected_holm}/{self.n_nodes} reject under Holm-Bonferroni."
        )


def adf(series: np.ndarray, *, regression: str = "c") -> AdfResult:
    """Run the Augmented Dickey-Fuller test on a single 1-D series.

    Parameters
    ----------
    series
        Observations in chronological order. NaN values must be dropped by
        the caller — ``adfuller`` does not handle them.
    regression
        Deterministic regressor — ``"c"`` (constant, default) follows
        [ADR 0005 §"Stationarity verification"](
        ../../../docs/adr/0005_differencing_stationarity.md).
    """
    stat, pvalue, usedlag, nobs, crit, _icbest = adfuller(
        np.asarray(series, dtype=np.float64),
        regression=regression,
    )
    return AdfResult(
        statistic=float(stat),
        pvalue=float(pvalue),
        nobs=int(nobs),
        usedlag=int(usedlag),
        critical_values={k: float(v) for k, v in crit.items()},
    )


def adf_per_column(
    matrix: np.ndarray,
    *,
    regression: str = "c",
) -> pd.DataFrame:
    """Vectorised single-series ADF over every column of an (n_obs × n_features) matrix.

    NaN cells are dropped per column before the test runs; the surviving
    series must have enough observations for ``adfuller`` to converge. A
    column with too few non-NaN observations raises (caller chooses how to
    handle).
    """
    arr = np.asarray(matrix, dtype=np.float64)
    if arr.ndim != 2:
        raise ValueError(f"matrix must be 2-D; got shape {arr.shape}")

    n_features = arr.shape[1]
    records: list[dict[str, float | int]] = []
    for j in range(n_features):
        col = arr[:, j]
        col = col[~np.isnan(col)]
        result = adf(col, regression=regression)
        records.append(
            {
                "statistic": result.statistic,
                "pvalue": result.pvalue,
                "nobs": result.nobs,
                "usedlag": result.usedlag,
            }
        )
    return pd.DataFrame.from_records(records)


def holm_correct(pvalues: np.ndarray, *, alpha: float = 0.05) -> np.ndarray:
    """Holm-Bonferroni step-down correction.

    Returns a boolean array (same length and order as ``pvalues``) of
    reject-H0 decisions at family-wise level ``alpha``. The first p-value
    in ascending order that fails ``p_(i) <= alpha / (m - i + 1)`` halts
    the descent — that index and everything after it is accepted.
    """
    p = np.asarray(pvalues, dtype=np.float64)
    if p.ndim != 1:
        raise ValueError(f"pvalues must be 1-D; got shape {p.shape}")
    m = p.size
    if m == 0:
        return np.zeros(0, dtype=bool)

    order = np.argsort(p)
    reject_sorted = np.zeros(m, dtype=bool)
    for rank, idx in enumerate(order):
        threshold = alpha / (m - rank)
        if p[idx] <= threshold:
            reject_sorted[rank] = True
        else:
            break
    out = np.zeros(m, dtype=bool)
    out[order] = reject_sorted
    return out
