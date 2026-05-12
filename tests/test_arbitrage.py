"""Static no-arbitrage detector tests.

These are the unit tests for the arbitrage diagnostics layer (PROJECT.md §1, L3+).
They are intentionally `xfail` until the diagnostics module is implemented in week 5.
The test signatures are anchored from day 1 so the deliverable stays visible.
"""

import pytest


@pytest.mark.xfail(reason="Diagnostics module not implemented yet — due week 5", strict=True)
def test_synthetic_arbitrageable_butterfly_is_flagged() -> None:
    """A surface with a known butterfly arbitrage must be detected."""

    raise NotImplementedError("construct synthetic arbitrageable surface, assert detected")


@pytest.mark.xfail(reason="Diagnostics module not implemented yet — due week 5", strict=True)
def test_synthetic_arbitrageable_calendar_is_flagged() -> None:
    """A surface where total variance is non-monotone in T must be detected."""

    raise NotImplementedError("construct surface with decreasing total variance, assert detected")


@pytest.mark.xfail(reason="Diagnostics module not implemented yet — due week 5", strict=True)
def test_flat_surface_passes_arbitrage_checks() -> None:
    """A constant-vol surface must pass all static no-arb checks (no false positives)."""

    raise NotImplementedError("construct flat IV surface, assert all checks pass")
