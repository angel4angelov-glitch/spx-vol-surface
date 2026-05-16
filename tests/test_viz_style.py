"""Tests for :mod:`volsurface.viz.style` (Slice J1)."""

from __future__ import annotations

import builtins

import matplotlib

matplotlib.use("Agg")

import matplotlib as mpl
import pytest

from volsurface.viz import style as style_mod
from volsurface.viz.style import (
    TENOR_PALETTE,
    WONG_PALETTE,
    apply_style,
    reset_style,
)


@pytest.fixture(autouse=True)
def _reset_style_after_each_test():
    """Guarantee no cross-test leak of rcParams or the _STYLE_APPLIED flag."""
    yield
    reset_style()


def test_T1_apply_style_is_idempotent() -> None:
    """A second call with default kwargs is a no-op."""
    apply_style()
    assert style_mod._STYLE_APPLIED is True
    assert float(mpl.rcParams["savefig.dpi"]) == 300.0

    apply_style()  # second call — should not change anything
    assert style_mod._STYLE_APPLIED is True
    assert float(mpl.rcParams["savefig.dpi"]) == 300.0


def test_T2_force_reapply_overwrites_mutations() -> None:
    """``force=True`` re-applies the rcParams even after mutation."""
    apply_style()
    mpl.rcParams["savefig.dpi"] = 50
    assert float(mpl.rcParams["savefig.dpi"]) == 50

    apply_style(force=True)
    assert float(mpl.rcParams["savefig.dpi"]) == 300.0


def test_T3_reset_style_restores_defaults() -> None:
    """``reset_style()`` reverts to mpl defaults and clears the flag."""
    default_dpi = mpl.rcParamsDefault["savefig.dpi"]
    apply_style()
    assert float(mpl.rcParams["savefig.dpi"]) == 300.0

    reset_style()
    assert style_mod._STYLE_APPLIED is False
    assert mpl.rcParams["savefig.dpi"] == default_dpi


def test_T4_graceful_fallback_when_scienceplots_missing(monkeypatch) -> None:
    """If SciencePlots isn't importable, apply_style still applies overrides."""
    real_import = builtins.__import__

    def fake_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name == "scienceplots":
            raise ImportError("simulated absence")
        return real_import(name, globals, locals, fromlist, level)

    monkeypatch.setattr(builtins, "__import__", fake_import)

    # Reset and reapply — the SciencePlots branch should be skipped without
    # raising and the always-applied overrides should still land.
    reset_style()
    apply_style(force=True)
    assert style_mod._STYLE_APPLIED is True
    assert float(mpl.rcParams["savefig.dpi"]) == 300.0
    assert mpl.rcParams["mathtext.fontset"] == "cm"


def test_T5_palette_invariants() -> None:
    """Both palettes contain valid 7-char hex strings and the right cardinality."""
    assert len(WONG_PALETTE) == 8
    assert len(TENOR_PALETTE) >= 6
    for entry in WONG_PALETTE + TENOR_PALETTE:
        assert isinstance(entry, str)
        assert entry.startswith("#")
        assert len(entry) == 7
        int(entry[1:], 16)  # parses cleanly as hex
