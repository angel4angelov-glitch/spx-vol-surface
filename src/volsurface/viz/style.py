"""Project-wide matplotlib styling (Slice J1).

Single source of truth for plot rcParams across the repo. Every plot
script imports :func:`apply_style` and calls it before any figure is
created; styling is idempotent within a process.

Style stack, in order of preference:
  1. SciencePlots ``['science', 'no-latex']`` (preferred, no LaTeX needed).
  2. SciencePlots ``['science']`` (only if a LaTeX install is present).
  3. Manual rcParams (fallback when SciencePlots is not installed).

Always applied on top of whichever base style succeeds:
  - Wong colour-blind-safe categorical palette (Wong 2011) as the default
    cycle.
  - Computer Modern mathtext, serif font family with cross-platform
    fallback chain (DejaVu Serif → Bitstream Vera Serif → Computer
    Modern Roman → generic serif).
  - 300 dpi savefig (display 110 dpi), tight bounding box.
  - Light grey dashed gridlines, hidden top/right spines on 2D axes.
"""

from __future__ import annotations

from typing import Final

import matplotlib as mpl
import matplotlib.pyplot as plt
from cycler import cycler

# ---------------------------------------------------------------------------
# Palettes.
# ---------------------------------------------------------------------------

# Wong 2011, "Color blindness", Nature Methods 8:441 — the canonical
# eight-colour categorical palette that survives both deuteranopia and
# protanopia simulators. Used as the default mpl colour cycle.
WONG_PALETTE: Final[tuple[str, ...]] = (
    "#000000",  # black
    "#E69F00",  # orange
    "#56B4E9",  # sky blue
    "#009E73",  # bluish green
    "#F0E442",  # yellow
    "#0072B2",  # blue
    "#D55E00",  # vermillion
    "#CC79A7",  # reddish purple
)

# Sequential six-step viridis-derived palette for the smile-by-tenor
# cross-section (30d → 730d). Ordered dark-to-light along the term axis.
TENOR_PALETTE: Final[tuple[str, ...]] = (
    "#440154",  # 30d  (viridis start)
    "#3B528B",
    "#21908C",
    "#5DC863",
    "#FDE725",  # 365d
    "#A2D9CE",  # 730d
)


# ---------------------------------------------------------------------------
# rcParams application.
# ---------------------------------------------------------------------------

_STYLE_APPLIED: bool = False

_PROJECT_RCPARAMS: Final[dict[str, object]] = {
    "axes.prop_cycle": cycler(color=list(WONG_PALETTE)),
    "mathtext.fontset": "cm",
    "font.family": "serif",
    "font.serif": [
        "DejaVu Serif",
        "Bitstream Vera Serif",
        "Computer Modern Roman",
        "serif",
    ],
    "font.size": 11,
    "axes.titlesize": 13,
    "axes.labelsize": 11,
    "xtick.labelsize": 9,
    "ytick.labelsize": 9,
    "legend.fontsize": 9,
    "figure.titlesize": 14,
    "savefig.dpi": 300,
    "figure.dpi": 110,
    "savefig.bbox": "tight",
    "savefig.pad_inches": 0.1,
    "axes.grid": True,
    "grid.alpha": 0.3,
    "grid.linestyle": "--",
    "grid.linewidth": 0.5,
    "axes.spines.top": False,
    "axes.spines.right": False,
    "axes.linewidth": 0.8,
    "xtick.direction": "in",
    "ytick.direction": "in",
    # Minor ticks left to the SciencePlots base layer / plot scripts —
    # the orchestrator's aggregate plot uses ~500 discrete dates on a
    # numeric x-axis, and forcing minor ticks on at the style layer
    # triggers Locator MAXTICKS overflow.
    "xtick.minor.visible": False,
    "ytick.minor.visible": False,
}


def _apply_science_style() -> None:
    """Best-effort SciencePlots base layer.

    Falls through three tiers in order:
      1. ``['science', 'no-latex']`` — preferred, no LaTeX needed.
      2. ``['science']`` — requires LaTeX install; tried only if (1) fails
         with a SciencePlots-internal error.
      3. ``mpl.style.use('default')`` — last resort, project overrides
         still apply on top.
    """
    try:
        import scienceplots  # noqa: F401 — registers the 'science' style on import
    except ImportError:
        plt.style.use("default")
        return
    for candidate in (["science", "no-latex"], ["science"]):
        try:
            plt.style.use(candidate)
            return
        except Exception:  # noqa: BLE001 — SciencePlots variants raise heterogeneous errors
            continue
    plt.style.use("default")


def apply_style(*, force: bool = False) -> None:
    """Apply project-wide matplotlib rcParams.

    Idempotent: a second call within the same process is a no-op unless
    ``force=True``. Combines a SciencePlots base layer (or mpl default
    if SciencePlots is missing) with project-specific overrides — the
    Wong palette, Computer Modern mathtext, serif fonts, 300 dpi save,
    light grey gridlines, no top/right 2D spines.
    """
    global _STYLE_APPLIED
    if _STYLE_APPLIED and not force:
        return

    _apply_science_style()
    mpl.rcParams.update(_PROJECT_RCPARAMS)

    _STYLE_APPLIED = True


def reset_style() -> None:
    """Restore matplotlib defaults. Provided for test teardown."""
    global _STYLE_APPLIED
    mpl.rcParams.update(mpl.rcParamsDefault)
    _STYLE_APPLIED = False
