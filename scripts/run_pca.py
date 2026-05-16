"""Slice I — PCA decomposition CLI.

Loads the H aggregate, builds the [ADR-0004 amended](../docs/adr/0004_pca_grid.md)
18-cell sub-grid input, fits the area-weighted log-σ first-difference PCA from
:mod:`volsurface.dynamics.pca`, and persists:

  - ``data/processed/pca_result.parquet`` — long-form loadings + weights +
    eigenvalues + EVR per (component, cell).
  - ``data/processed/pca_factor_scores.parquet`` — wide ``date × f1..fK``.
  - ``plots/pca_summary.png`` — 4-panel: scree, top-3 loadings as heatmaps,
    factor-score time series, reconstruction-quality check.

Usage::

  python scripts/run_pca.py
  python scripts/run_pca.py --variance-target 0.95
  python scripts/run_pca.py --aggregate /path/to/agg.parquet --max-k 4
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

from volsurface.dynamics.pca import (
    PcaInputs,
    PcaResult,
    build_inputs,
    centred_weighted_diffs,
    fit_pca,
)

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_AGG = ROOT / "data" / "processed" / "aggregate_2023-09-01_2025-08-29.parquet"
DEFAULT_OUT_DIR = ROOT / "data" / "processed"
DEFAULT_PLOT_PATH = ROOT / "plots" / "pca_summary.png"

# ADR-0004 amended (2026-05-16) — Slice I 18-cell sub-grid.
SLICE_I_CELLS: tuple[tuple[float, int], ...] = (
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
# Persistence
# ---------------------------------------------------------------------------


def _write_pca_result_parquet(result: PcaResult, inputs: PcaInputs, out_path: Path) -> None:
    """Long-form: one row per (component, cell), with all 18 cells per
    component. Per-component eigenvalue / EVR / cumulative-EVR are repeated
    on every row (denormalised for self-contained reading).
    """
    eigvecs = np.asarray(result.eigenvectors)
    n_components, n_cells = eigvecs.shape
    records: list[dict[str, float | int]] = []
    for comp in range(n_components):
        for ci, (k_val, T_days) in enumerate(inputs.cells):
            records.append(
                {
                    "component": comp + 1,
                    "cell_index": ci,
                    "k": float(k_val),
                    "T_days": int(T_days),
                    "loading": float(eigvecs[comp, ci]),
                    "weight": float(result.weights[ci]),
                    "eigenvalue": float(result.eigenvalues[comp]),
                    "explained_variance_ratio": float(result.explained_variance_ratio[comp]),
                    "cumulative_variance_ratio": float(result.cumulative_variance_ratio[comp]),
                    "in_top_k": bool(comp < result.k_selected),
                }
            )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame.from_records(records).to_parquet(out_path, index=False)


def _write_factor_scores_parquet(result: PcaResult, out_path: Path) -> None:
    """Wide: rows = dates_diff, columns = f1, f2, ..., fK."""
    scores = np.asarray(result.factor_scores)
    cols = [f"f{i + 1}" for i in range(scores.shape[1])]
    scores_df = pd.DataFrame(scores, columns=cols)
    scores_df.insert(0, "date", [d.isoformat() for d in result.dates_diff])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    scores_df.to_parquet(out_path, index=False)


# ---------------------------------------------------------------------------
# Plot
# ---------------------------------------------------------------------------


def _heatmap_panel(
    ax, loading_vec: np.ndarray, cells: tuple[tuple[float, int], ...], title: str
) -> None:
    """Plot one component's loading on the (k, T_days) grid as a heatmap.

    Cells outside the realised sub-grid are rendered as NaN (white).
    """
    ks = sorted({c[0] for c in cells})
    ts = sorted({c[1] for c in cells})
    k_index = {v: i for i, v in enumerate(ks)}
    t_index = {v: i for i, v in enumerate(ts)}
    grid = np.full((len(ts), len(ks)), np.nan)
    for (k_val, T_days), load in zip(cells, loading_vec, strict=True):
        grid[t_index[T_days], k_index[k_val]] = load
    vmax = float(np.nanmax(np.abs(loading_vec)))
    im = ax.imshow(
        grid,
        aspect="auto",
        cmap="RdBu_r",
        vmin=-vmax,
        vmax=vmax,
        origin="lower",
    )
    ax.set_xticks(range(len(ks)))
    ax.set_xticklabels([f"{k:+.2f}" for k in ks], rotation=45)
    ax.set_yticks(range(len(ts)))
    ax.set_yticklabels([f"{t}d" for t in ts])
    ax.set_xlabel("k")
    ax.set_ylabel("T")
    ax.set_title(title, fontsize=10)
    plt.colorbar(im, ax=ax, fraction=0.046, pad=0.04)


def _make_summary_plot(
    result: PcaResult,
    inputs: PcaInputs,
    plot_path: Path,
    *,
    reconstruction_date_idx: int,
) -> None:
    """4-panel summary plot."""
    from volsurface.viz.style import apply_style

    apply_style()

    fig = plt.figure(figsize=(14, 11))

    # Panel 1 (top-left): scree
    ax1 = fig.add_subplot(3, 3, 1)
    eig = np.asarray(result.eigenvalues)
    cum = np.asarray(result.cumulative_variance_ratio)
    K = result.k_selected
    n_show = min(eig.size, 10)
    xs = np.arange(1, n_show + 1)
    ax1.bar(xs, eig[:n_show], color="steelblue", alpha=0.7, label="eigenvalue")
    ax1.set_xlabel("component")
    ax1.set_ylabel("eigenvalue", color="steelblue")
    ax1.tick_params(axis="y", labelcolor="steelblue")
    ax2_twin = ax1.twinx()
    ax2_twin.plot(xs, cum[:n_show], "ro-", label="cumulative EVR")
    ax2_twin.axhline(0.90, color="grey", ls="--", lw=0.8)
    ax2_twin.set_ylim(0, 1.05)
    ax2_twin.set_ylabel("cumulative EVR", color="red")
    ax2_twin.tick_params(axis="y", labelcolor="red")
    ax1.axvline(K + 0.5, color="green", ls="--", lw=1.2, alpha=0.6)
    ax1.set_title(f"Scree — K selected = {K}", fontsize=11)

    # Panels 2-4 (top-middle, top-right, middle-left): top-3 loadings
    cells = inputs.cells
    eigvecs = np.asarray(result.eigenvectors)
    n_top = min(3, K, eigvecs.shape[0])
    panel_positions = [(3, 3, 2), (3, 3, 3), (3, 3, 4)]
    for ci in range(n_top):
        ax = fig.add_subplot(*panel_positions[ci])
        evr_pct = 100.0 * float(result.explained_variance_ratio[ci])
        _heatmap_panel(
            ax,
            eigvecs[ci],
            cells,
            title=f"Loading PC{ci + 1} ({evr_pct:.1f}% var)",
        )

    # Panel 5 (middle-middle, middle-right, bottom-left → joined): factor score TS
    ax_ts = fig.add_subplot(3, 1, 2)
    scores = np.asarray(result.factor_scores)  # (n_diff, K)
    dates = list(result.dates_diff)
    colours = ["C0", "C1", "C2", "C3", "C4"]
    for ci in range(min(K, 3)):
        ax_ts.plot(
            dates,
            scores[:, ci],
            color=colours[ci],
            lw=0.9,
            label=f"f{ci + 1} ({100 * result.explained_variance_ratio[ci]:.1f}%)",
        )
    ax_ts.axhline(0, color="black", lw=0.5, alpha=0.4)
    ax_ts.set_title("Factor scores (top-3 components)", fontsize=11)
    ax_ts.set_ylabel("score")
    ax_ts.legend(loc="upper left", fontsize=9)
    ax_ts.grid(alpha=0.25)
    # Sparse x-tick labels for date axis.
    n_dates = len(dates)
    if n_dates > 0:
        step = max(1, n_dates // 8)
        tick_idx = list(range(0, n_dates, step))
        ax_ts.set_xticks([dates[i] for i in tick_idx])
        ax_ts.set_xticklabels(
            [dates[i].isoformat() for i in tick_idx], rotation=30, ha="right", fontsize=8
        )

    # Panel 6 (bottom row, full width): reconstruction quality
    ax_rq = fig.add_subplot(3, 1, 3)
    weighted = centred_weighted_diffs(inputs, np.asarray(result.weights))
    reco_K = scores @ eigvecs[:K]  # (n_diff, n_cells), in weighted space
    actual = weighted[reconstruction_date_idx]
    reco = reco_K[reconstruction_date_idx]
    sample_date = result.dates_diff[reconstruction_date_idx]
    xs_rec = np.arange(len(cells))
    width = 0.4
    ax_rq.bar(xs_rec - width / 2, actual, width=width, color="C0", label="actual weighted Δlogσ")
    ax_rq.bar(xs_rec + width / 2, reco, width=width, color="C3", label=f"K={K} reconstruction")
    ax_rq.set_xticks(xs_rec)
    ax_rq.set_xticklabels(
        [f"({k:+.2f},{T}d)" for k, T in cells], rotation=70, ha="right", fontsize=7
    )
    ax_rq.set_title(f"Reconstruction quality on {sample_date.isoformat()}", fontsize=11)
    ax_rq.set_ylabel("Δlogσ (weighted)")
    ax_rq.legend(loc="upper right", fontsize=9)
    ax_rq.grid(alpha=0.25, axis="y")
    ax_rq.axhline(0, color="black", lw=0.5)

    fig.suptitle(
        f"Slice I — PCA summary (N={len(inputs.dates)} dates, {len(cells)} cells)",
        fontsize=13,
    )
    fig.tight_layout(rect=[0, 0, 1, 0.97])
    plot_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(plot_path, dpi=130)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Factor-naming heuristic
# ---------------------------------------------------------------------------


def _propose_factor_name(loading: np.ndarray, cells: tuple[tuple[float, int], ...]) -> str:
    """Cheap heuristic: Level / Skew / Term based on loading sign pattern.

    - Level: same sign across the bulk of the loading (|mean| / mean|·| > 0.5).
    - Skew: loading correlates with k.
    - Term: loading correlates with T.

    Returns one of "Level", "Skew", "Term", or "Mixed". The report writes
    the final names; this is a hint printed to the operator.
    """
    ks = np.array([c[0] for c in cells])
    Ts = np.array([c[1] for c in cells], dtype=float)
    abs_mean = float(np.mean(np.abs(loading)))
    sign_ratio = float(np.abs(np.mean(loading))) / abs_mean if abs_mean > 0 else 0.0
    corr_k = float(np.corrcoef(loading, ks)[0, 1])
    corr_T = float(np.corrcoef(loading, Ts)[0, 1])
    if sign_ratio > 0.5:
        return "Level"
    if abs(corr_k) > abs(corr_T) and abs(corr_k) > 0.3:
        return "Skew"
    if abs(corr_T) > 0.3:
        return "Term"
    return "Mixed"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Slice I PCA decomposition CLI",
    )
    parser.add_argument("--aggregate", type=Path, default=DEFAULT_AGG)
    parser.add_argument("--max-k", type=int, default=5)
    parser.add_argument("--variance-target", type=float, default=0.90)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--plot-path", type=Path, default=DEFAULT_PLOT_PATH)
    parser.add_argument(
        "--reconstruction-date-idx",
        type=int,
        default=None,
        help="Index into dates_diff for the reconstruction-quality panel. "
        "Defaults to the date with the largest |f1| score.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    print(f"[pca] loading aggregate {args.aggregate}")
    inputs = build_inputs(args.aggregate, included_cells=SLICE_I_CELLS)
    print(
        f"[pca] inputs: {len(inputs.dates)} dates × {len(inputs.cells)} cells "
        f"(balanced panel; first={inputs.dates[0]} last={inputs.dates[-1]})"
    )

    result = fit_pca(
        inputs,
        max_k=args.max_k,
        variance_target=args.variance_target,
    )
    K = result.k_selected
    cum = np.asarray(result.cumulative_variance_ratio)
    print(
        f"[pca] K_selected={K}  cumulative_variance@K={cum[K - 1]:.4f}  "
        f"(target={args.variance_target}, max_k={args.max_k})"
    )
    for ci in range(K):
        evr = result.explained_variance_ratio[ci]
        name = _propose_factor_name(np.asarray(result.eigenvectors[ci]), inputs.cells)
        print(f"[pca]   PC{ci + 1}: EVR={100 * evr:5.2f}%  proposed_name={name}")

    result_path = args.output_dir / "pca_result.parquet"
    scores_path = args.output_dir / "pca_factor_scores.parquet"
    _write_pca_result_parquet(result, inputs, result_path)
    _write_factor_scores_parquet(result, scores_path)
    print(f"[pca] wrote {result_path}")
    print(f"[pca] wrote {scores_path}")

    # Reconstruction-date pick.
    if args.reconstruction_date_idx is None:
        scores_arr = np.asarray(result.factor_scores)
        rec_idx = int(np.argmax(np.abs(scores_arr[:, 0]))) if scores_arr.size > 0 else 0
    else:
        rec_idx = int(args.reconstruction_date_idx)

    _make_summary_plot(result, inputs, args.plot_path, reconstruction_date_idx=rec_idx)
    print(f"[pca] wrote {args.plot_path}  (reconstruction date idx={rec_idx})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
