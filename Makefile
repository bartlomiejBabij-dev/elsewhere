PYTHON ?= python3
PREFIX ?= $(HOME)/.local

.PHONY: help test lint format demo pyz install uninstall image clean

help: ## Show this list
	@awk -F ':.*## ' '/^[a-z]+:.*## / { printf "  make %-10s %s\n", $$1, $$2 }' $(MAKEFILE_LIST)

test: ## Run all tests (no packages needed)
	$(PYTHON) -m unittest

lint: ## Check style and types (needs uv)
	uvx ruff check .
	uvx ruff format --check .
	uvx mypy

format: ## Fix the style (needs uv)
	uvx ruff check --fix .
	uvx ruff format .

demo: ## Watch elsewhere take a small project apart
	@PYTHONPATH=src $(PYTHON) -m elsewhere --demo || true

pyz: ## Build the single-file version in dist/
	$(PYTHON) scripts/build_pyz.py

install: pyz ## Install it to ~/.local/bin (or PREFIX/bin)
	install -d "$(PREFIX)/bin"
	install -m 755 dist/elsewhere.pyz "$(PREFIX)/bin/elsewhere"
	@echo "Installed $(PREFIX)/bin/elsewhere"

uninstall: ## Remove it again
	rm -f "$(PREFIX)/bin/elsewhere"

image: ## Redraw docs/demo.svg from a real run
	$(PYTHON) scripts/render_demo.py

clean: ## Delete everything that was built
	rm -rf build dist .mypy_cache .ruff_cache
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
