# Solvara task runner. Every target is a thin, named wrapper over
# the locked uv toolchain, so `make check` locally, the devcontainer
# and CI all run exactly the same commands. Run `make` for help.
#
#   make test TEST=tests/test_weather.py   one test file
#   make run ARGS="--db fleet.db status"   the CLI from the checkout
#   make compose-run ARGS="--actor ops.lead init"

UV ?= uv
TEST ?= tests
ARGS ?=
DB ?= fleet.db
ACTOR ?= ops.lead

.DEFAULT_GOAL := help
.PHONY: help setup sync test coverage lint format format-check \
	typecheck duplication audit audit-report sbom sbom-check check ci run init clean \
	docker-build docker-dev compose-run compose-dev compose-down

help: ## Show this help
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN {FS = ":.*## "}; {printf "  %-16s %s\n", $$1, $$2}'

setup: sync ## First checkout: install the locked dev toolchain
	@$(UV) run solvara --version
	@echo "ready: make test | make check | make run ARGS='--help'"

sync: ## Install/refresh dependencies from uv.lock (dev extra)
	$(UV) sync --locked --extra dev

test: ## Run tests (TEST=path narrows to one file or node)
	$(UV) run pytest $(TEST)

coverage: ## Run the full suite with the coverage gate
	$(UV) run pytest --cov --cov-report=term-missing

lint: ## Ruff lint over source, tests and tools
	$(UV) run ruff check src tests tools

format: ## Apply ruff formatting
	$(UV) run ruff format src tests tools

format-check: ## Verify formatting without rewriting files
	$(UV) run ruff format --check src tests tools

typecheck: ## Strict mypy over the package
	$(UV) run mypy src

duplication: ## Duplication ceilings gate
	$(UV) run python tools/duplication.py src tests

audit: ## Audit locked dependencies for known vulnerabilities
	# --skip-editable: solvara itself is installed editable and is
	# not on PyPI; without it --strict fails on the project instead
	# of auditing the locked toolchain it exists to check.
	$(UV) run pip-audit --strict --skip-editable

audit-report: ## pip-audit with a JSON report (pip-audit.json, CI artifact)
	$(UV) run pip-audit --strict --skip-editable --format json --output pip-audit.json

sbom: ## Generate the CycloneDX SBOM (dist/solvara.cdx.json)
	$(UV) run python tools/sbom.py --output dist/solvara.cdx.json

sbom-check: ## Verify the SBOM generates cleanly from uv.lock
	$(UV) run python tools/sbom.py --check

check: lint format-check typecheck duplication test ## Everything except coverage/audit

ci: check coverage audit sbom-check ## The full local mirror of CI

run: ## Run the CLI from the checkout (ARGS="...")
	$(UV) run solvara $(ARGS)

init: ## Create/migrate a scratch database (DB=fleet.db ACTOR=ops.lead)
	$(UV) run solvara --db $(DB) --actor $(ACTOR) init

clean: ## Remove caches, coverage and build output (never databases)
	rm -rf .pytest_cache .ruff_cache .mypy_cache htmlcov dist build
	rm -f .coverage
	find src tests tools -name __pycache__ -type d -prune -exec rm -rf {} +

docker-build: ## Build the runtime image (solvara:local)
	docker build --target runtime -t solvara:local .

docker-dev: ## Build the dev image (solvara:dev)
	docker build --target dev -t solvara:dev .

compose-run: ## Run one CLI command in the runtime service (ARGS="...")
	docker compose run --rm solvara $(ARGS)

compose-dev: ## Shell in the dev service with the checkout mounted
	docker compose --profile dev run --rm dev bash

compose-down: ## Stop compose services (the data volume is kept)
	docker compose --profile dev down
