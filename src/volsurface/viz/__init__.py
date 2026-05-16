"""Project-wide visualisation utilities (Slice J1).

Re-exports the single source of truth for matplotlib styling. Every plot
script in the repo should call ``apply_style()`` before rendering.
"""

from volsurface.viz.style import TENOR_PALETTE, WONG_PALETTE, apply_style, reset_style

__all__ = [
    "TENOR_PALETTE",
    "WONG_PALETTE",
    "apply_style",
    "reset_style",
]
