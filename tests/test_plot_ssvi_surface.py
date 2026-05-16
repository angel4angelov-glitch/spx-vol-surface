"""Smoke tests for ``scripts/plot_ssvi_surface.py`` (Slice J1).

Tests rely on the on-disk Slice F1 SSVI parquet for 2024-12-31. If that
artefact is missing (e.g. on a fresh clone before the H pipeline has
run), tests skip rather than fail.
"""

from __future__ import annotations

import importlib.util
import sys
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "plot_ssvi_surface.py"
SSVI_PARAMS_PATH = (
    REPO_ROOT / "data" / "processed" / "per_date" / "2024-12-31" / "ssvi_params.parquet"
)
QUOTE_DATE = date(2024, 12, 31)
_MIN_PNG_BYTES = 50_000  # Sanity threshold for a non-trivial plot.


@pytest.fixture(scope="module")
def plot_module():
    """Load the standalone script as a module (it lives under scripts/)."""
    if not SSVI_PARAMS_PATH.exists():
        pytest.skip(f"SSVI parquet not present: {SSVI_PARAMS_PATH}")
    spec = importlib.util.spec_from_file_location("plot_ssvi_surface", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules["plot_ssvi_surface"] = mod
    spec.loader.exec_module(mod)
    return mod


def _assert_png(path: Path) -> None:
    assert path.exists(), f"{path} not written"
    size = path.stat().st_size
    assert size > _MIN_PNG_BYTES, f"{path} is suspiciously small: {size} bytes"


def test_T1_smoke_3d_layout(plot_module, tmp_path: Path) -> None:
    saved = plot_module.main(
        quote_date=QUOTE_DATE,
        output_dir=tmp_path,
        layout="3d",
    )
    assert len(saved) == 1
    expected = tmp_path / "ssvi_surface_2024-12-31.png"
    assert saved[0] == expected
    _assert_png(expected)


def test_T2_smoke_smile_layout(plot_module, tmp_path: Path) -> None:
    saved = plot_module.main(
        quote_date=QUOTE_DATE,
        output_dir=tmp_path,
        layout="smile",
    )
    assert len(saved) == 1
    expected = tmp_path / "ssvi_smile_2024-12-31.png"
    assert saved[0] == expected
    _assert_png(expected)


def test_T3_smoke_combined_layout(plot_module, tmp_path: Path) -> None:
    saved = plot_module.main(
        quote_date=QUOTE_DATE,
        output_dir=tmp_path,
        layout="combined",
    )
    assert len(saved) == 1
    expected = tmp_path / "ssvi_hero_2024-12-31.png"
    assert saved[0] == expected
    _assert_png(expected)


def test_T4_smoke_all_layout(plot_module, tmp_path: Path) -> None:
    saved = plot_module.main(
        quote_date=QUOTE_DATE,
        output_dir=tmp_path,
        layout="all",
    )
    assert len(saved) == 3
    expected_names = {
        "ssvi_surface_2024-12-31.png",
        "ssvi_smile_2024-12-31.png",
        "ssvi_hero_2024-12-31.png",
    }
    assert {p.name for p in saved} == expected_names
    for p in saved:
        _assert_png(p)
