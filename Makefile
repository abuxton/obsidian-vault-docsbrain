# Development front door for the docsbrain toolkit. Brains (vault repositories)
# have their own Makefile with sync/build/open; this one only tests the toolkit.
UV ?= uv

.DEFAULT_GOAL := help

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-8s %s\n", $$1, $$2}'

setup: ## Install Python and dependencies (uv sync)
	$(UV) sync

test: ## Run unit tests
	$(UV) run pytest -q

lint: ## Lint
	$(UV) run ruff check docsbrain tests

check: lint test ## Lint and test (what CI runs)

clean: ## Remove the virtualenv and caches
	rm -rf .venv .pytest_cache .ruff_cache

.PHONY: help setup test lint check clean
