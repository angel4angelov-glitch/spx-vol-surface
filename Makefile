.PHONY: help install test test-fast test-acceptance test-cov lint fmt typecheck clean

help:
	@echo "Common targets:"
	@echo "  install         Create venv and install package + dev tools"
	@echo "  test            Run full test suite with coverage"
	@echo "  test-fast       Fast tests only (excludes slow + acceptance)"
	@echo "  test-acceptance Run only acceptance evals (the deliverable bars)"
	@echo "  test-cov        Run tests with HTML coverage report"
	@echo "  lint            Run ruff check"
	@echo "  fmt             Run ruff format"
	@echo "  typecheck       Run mypy on src/"
	@echo "  clean           Remove caches and build artifacts"

install:
	python3 -m venv .venv
	.venv/bin/pip install --upgrade pip
	.venv/bin/pip install -e ".[dev]"
	.venv/bin/pre-commit install

test:
	.venv/bin/pytest

test-fast:
	.venv/bin/pytest -x -m "not slow and not acceptance" --no-cov

test-acceptance:
	.venv/bin/pytest -m acceptance -v

test-cov:
	.venv/bin/pytest --cov=volsurface --cov-report=html --cov-report=term-missing
	@echo "HTML coverage report at htmlcov/index.html"

lint:
	.venv/bin/ruff check src/ tests/ scripts/

fmt:
	.venv/bin/ruff format src/ tests/ scripts/

typecheck:
	.venv/bin/mypy src/

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
	find . -type d -name "*.egg-info" -exec rm -rf {} + 2>/dev/null || true
