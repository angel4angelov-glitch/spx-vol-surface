"""Smoke tests — keep one trivially-passing test so `pytest` always exits 0
until acceptance tests come online. Delete this file once real tests exist."""

from volsurface import __version__


def test_package_imports() -> None:
    assert __version__ == "0.1.0"
