"""Industry-grade SSVI surface plots (Slice J1).

Produces three layouts of the calibrated SSVI surface for a single
quote-date, styled by :mod:`volsurface.viz.style`:

  * ``ssvi_surface_{date}.png`` — 3D surface with wireframe overlay.
  * ``ssvi_smile_{date}.png`` — 2D smile cross-sections, one line per
    ADR-0004 tenor (30 / 60 / 90 / 180 / 365 / 730 days).
  * ``ssvi_hero_{date}.png`` — side-by-side hero figure (3D | smile).

Inputs:
  - ``data/processed/per_date/{date}/ssvi_params.parquet`` (Slice F1).

Usage::

  python scripts/plot_ssvi_surface.py --date 2024-12-31
  python scripts/plot_ssvi_surface.py --date 2024-12-31 --layout 3d
  python scripts/plot_ssvi_surface.py --date 2024-12-31 --layout all \\
      --output-dir docs/figures
"""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Final

import matplotlib

matplotlib.use("Agg")  # non-interactive backend; safe for headless / CI.

import matplotlib.pyplot as plt
import numpy as np
from mpl_toolkits.mplot3d.axes3d import Axes3D

from volsurface.fit.ssvi import SsviParams, ssvi_w
from volsurface.fit.surface_grid import K_GRID, T_GRID_DAYS, _ssvi_params_from_parquet
from volsurface.viz.style import TENOR_PALETTE, apply_style

logger = logging.getLogger(__name__)

# Plot grid extents.
_K_MIN: Final[float] = -0.50
_K_MAX: Final[float] = 0.25
_K_DENSE_3D: Final[int] = 81
_T_DENSE_3D: Final[int] = 60
_K_DENSE_SMILE: Final[int] = 161

_T_MIN_YEARS: Final[float] = 7.0 / 365.0
_T_MAX_YEARS: Final[float] = 730.0 / 365.0

# Tenor cross-sections plotted in the smile panel (days).
_SMILE_TENORS_DAYS: Final[tuple[int, ...]] = T_GRID_DAYS  # (30, 60, 90, 180, 365, 730)

_SMILE_LEGEND_LABELS: Final[dict[int, str]] = {
    30: "30d",
    60: "60d",
    90: "90d",
    180: "180d",
    365: "1Y",
    730: "2Y",
}

_SOURCE_LINE: Final[str] = "Source: OptionMetrics IvyDB US via WRDS"

# Default 3D view-angle — picked after visual iteration on 2024-12-31:
# both the smile shape and the term-structure flattening are visible at
# this angle without occluding the z-axis labels.
_DEFAULT_ELEV: Final[float] = 25.0
_DEFAULT_AZIM: Final[float] = -55.0


# ---------------------------------------------------------------------------
# SSVI evaluation helpers.
# ---------------------------------------------------------------------------


def _eval_sigma_grid(params: SsviParams, k: np.ndarray, T: np.ndarray) -> np.ndarray:
    """Vectorised σ(k, T) on a regular mesh.

    ``k`` shape (n_k,), ``T`` shape (n_T,). Returns σ with shape
    ``(n_T, n_k)`` matching matplotlib's ``X, Y = meshgrid(k, T)`` order
    (Y varies down rows, X along columns).
    """
    KK, TT = np.meshgrid(k, T)  # (n_T, n_k)
    w = ssvi_w(KK, TT, params)
    return np.sqrt(np.maximum(w, 0.0) / TT)


def _eval_sigma_slice(params: SsviParams, k: np.ndarray, T_years: float) -> np.ndarray:
    """σ(k) on a 1D dense k-grid at a single tenor."""
    w = ssvi_w(k, T_years, params)
    return np.sqrt(np.maximum(w, 0.0) / T_years)


def _params_annotation(params: SsviParams) -> str:
    return (
        rf"$\rho = {params.rho:+.3f},\ \eta = {params.eta:.3f}," rf"\ \gamma = {params.gamma:.3f}$"
    )


# ---------------------------------------------------------------------------
# Panel renderers (operate on an existing Axes — composable for the hero).
# ---------------------------------------------------------------------------


def _render_surface_3d(
    ax: Axes3D,
    params: SsviParams,
    *,
    elev: float = _DEFAULT_ELEV,
    azim: float = _DEFAULT_AZIM,
    add_colorbar: bool = True,
) -> None:
    """Render the SSVI 3D surface onto a 3D Axes (mpl_toolkits.mplot3d)."""
    k = np.linspace(_K_MIN, _K_MAX, _K_DENSE_3D)
    T = np.linspace(_T_MIN_YEARS, _T_MAX_YEARS, _T_DENSE_3D)
    sigma = _eval_sigma_grid(params, k, T)
    KK, TT = np.meshgrid(k, T)

    surf = ax.plot_surface(
        KK,
        TT,
        sigma,
        cmap="viridis",
        edgecolor="none",
        alpha=0.85,
        antialiased=True,
        linewidth=0,
        rstride=1,
        cstride=1,
    )
    # Sparser wireframe overlay — reveals underlying structure without
    # over-painting the colour gradient.
    ax.plot_wireframe(
        KK[::6, ::10],
        TT[::6, ::10],
        sigma[::6, ::10],
        color="white",
        linewidth=0.3,
        alpha=0.4,
    )
    ax.view_init(elev=elev, azim=azim)

    ax.set_xlabel(r"$k$ (log-moneyness)", labelpad=8)
    ax.set_ylabel(r"$T$ (years)", labelpad=8)
    ax.set_zlabel(r"$\sigma_{\mathrm{BS}}$ (annualised)", labelpad=6)

    if add_colorbar:
        fig = ax.get_figure()
        assert fig is not None  # ax was just attached to a figure by the caller.
        cbar = fig.colorbar(surf, ax=ax, shrink=0.5, aspect=12, pad=0.10)
        cbar.set_label(r"$\sigma_{\mathrm{BS}}$")


def _render_smile_2d(ax: plt.Axes, params: SsviParams) -> None:
    """Render the per-tenor smile cross-sections onto a 2D Axes."""
    k_dense = np.linspace(_K_MIN, _K_MAX, _K_DENSE_SMILE)
    quote_date = params.quote_date
    palette = TENOR_PALETTE

    for i, T_days in enumerate(_SMILE_TENORS_DAYS):
        T_years = T_days / 365.0
        sigma = _eval_sigma_slice(params, k_dense, T_years)
        colour = palette[i]
        label = _SMILE_LEGEND_LABELS.get(T_days, f"{T_days}d")
        ax.plot(k_dense, sigma, lw=1.5, color=colour, label=label, zorder=3)

        # Markers at the ADR-0004 9-strike grid points (open circles).
        k_markers = np.array(K_GRID, dtype=np.float64)
        sigma_markers = _eval_sigma_slice(params, k_markers, T_years)
        ax.plot(
            k_markers,
            sigma_markers,
            marker="o",
            linestyle="",
            markersize=4,
            markerfacecolor="white",
            markeredgecolor=colour,
            markeredgewidth=1.0,
            zorder=4,
        )

    ax.axvline(0.0, color="grey", linestyle="--", alpha=0.5, linewidth=0.8, zorder=1)
    ax.set_xlabel(r"$k$ (log-moneyness)")
    ax.set_ylabel(r"$\sigma_{\mathrm{BS}}$ (annualised)")
    ax.legend(title=f"Quoted {quote_date.isoformat()}", title_fontsize=9, loc="upper right")


# ---------------------------------------------------------------------------
# Figure-level builders.
# ---------------------------------------------------------------------------


def _decorate_figure(
    fig: plt.Figure,
    params: SsviParams,
    *,
    title: str,
    annotation_y: float = 0.92,
) -> None:
    fig.suptitle(title, fontsize=14, y=0.97)
    fig.text(
        0.99,
        annotation_y,
        _params_annotation(params),
        fontsize=10,
        ha="right",
        va="top",
    )
    fig.text(
        0.99,
        0.01,
        _SOURCE_LINE,
        fontsize=8,
        ha="right",
        va="bottom",
        color="grey",
    )


def render_surface_3d_figure(params: SsviParams) -> plt.Figure:
    fig = plt.figure(figsize=(10, 7))
    ax = fig.add_subplot(111, projection="3d")
    _render_surface_3d(ax, params)
    date_iso = params.quote_date.isoformat()
    _decorate_figure(
        fig,
        params,
        title=f"SSVI-calibrated implied volatility surface — SPX, {date_iso}",
    )
    fig.tight_layout(rect=(0.0, 0.03, 1.0, 0.93))
    return fig


def render_smile_figure(params: SsviParams) -> plt.Figure:
    fig, ax = plt.subplots(figsize=(10, 6))
    _render_smile_2d(ax, params)
    date_iso = params.quote_date.isoformat()
    _decorate_figure(
        fig,
        params,
        title=f"SSVI smile cross-sections — SPX, {date_iso}",
        annotation_y=0.91,
    )
    fig.tight_layout(rect=(0.0, 0.03, 1.0, 0.93))
    return fig


def render_hero_figure(params: SsviParams) -> plt.Figure:
    fig = plt.figure(figsize=(18, 8))
    gs = fig.add_gridspec(
        1,
        2,
        width_ratios=[1.2, 1.0],
        left=0.03,
        right=0.97,
        top=0.86,
        bottom=0.10,
        wspace=0.12,
    )
    ax_3d = fig.add_subplot(gs[0, 0], projection="3d")
    ax_smile = fig.add_subplot(gs[0, 1])
    _render_surface_3d(ax_3d, params, add_colorbar=False)
    _render_smile_2d(ax_smile, params)
    ax_3d.set_title("3D surface", fontsize=12, pad=14)
    ax_smile.set_title("Smile cross-sections", fontsize=12, pad=10)
    date_iso = params.quote_date.isoformat()
    _decorate_figure(
        fig,
        params,
        title=f"SSVI implied volatility surface — SPX, {date_iso}",
        annotation_y=0.93,
    )
    # No tight_layout — manual gridspec params (left/right/top/bottom/wspace)
    # above are tuned for the Axes3D + 2D side-by-side composition, and
    # tight_layout fights mpl_toolkits.mplot3d's auto-aspect handling.
    return fig


# ---------------------------------------------------------------------------
# Output driver.
# ---------------------------------------------------------------------------


def _save(fig: plt.Figure, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path)
    plt.close(fig)


def main(
    *,
    quote_date: date,
    output_dir: Path,
    layout: str = "combined",
    ssvi_params_path: Path | None = None,
) -> list[Path]:
    """Build and save the requested layout(s); return saved paths."""
    apply_style()

    if ssvi_params_path is None:
        ssvi_params_path = (
            Path(__file__).resolve().parents[1]
            / "data"
            / "processed"
            / "per_date"
            / quote_date.isoformat()
            / "ssvi_params.parquet"
        )
    if not ssvi_params_path.exists():
        raise FileNotFoundError(f"SSVI params parquet not found: {ssvi_params_path}")

    params = _ssvi_params_from_parquet(ssvi_params_path)
    date_iso = quote_date.isoformat()
    saved: list[Path] = []

    if layout in ("3d", "all"):
        out = output_dir / f"ssvi_surface_{date_iso}.png"
        _save(render_surface_3d_figure(params), out)
        saved.append(out)
        logger.info("wrote %s", out)
    if layout in ("smile", "all"):
        out = output_dir / f"ssvi_smile_{date_iso}.png"
        _save(render_smile_figure(params), out)
        saved.append(out)
        logger.info("wrote %s", out)
    if layout in ("combined", "all"):
        out = output_dir / f"ssvi_hero_{date_iso}.png"
        _save(render_hero_figure(params), out)
        saved.append(out)
        logger.info("wrote %s", out)

    return saved


def _cli(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Slice J1: industry-grade SSVI surface plots (3D / smile / hero).",
    )
    parser.add_argument(
        "--date",
        type=lambda s: datetime.strptime(s, "%Y-%m-%d").date(),
        required=True,
        help="Quote date in YYYY-MM-DD format.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "docs" / "figures",
        help="Output directory. Default: <repo>/docs/figures.",
    )
    parser.add_argument(
        "--layout",
        choices=("3d", "smile", "combined", "all"),
        default="combined",
        help="Which layout(s) to render. Default: combined.",
    )
    parser.add_argument(
        "--ssvi-params",
        type=Path,
        default=None,
        help="Override path to ssvi_params.parquet. "
        "Default: data/processed/per_date/{date}/ssvi_params.parquet.",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    saved = main(
        quote_date=args.date,
        output_dir=args.output_dir,
        layout=args.layout,
        ssvi_params_path=args.ssvi_params,
    )
    for path in saved:
        print(f"[plot_ssvi_surface] wrote {path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
