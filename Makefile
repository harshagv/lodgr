# Lodgr. Needs Python 3.12 (brew install python@3.12). Docker only for `make up`.
PYTHON ?= python3.12
VENV   := .venv
BIN    := $(VENV)/bin
BASE   ?=

.PHONY: help install env check-config dev up down test test-unit test-acceptance test-postgres acceptance-postgres \
        lint typecheck rules-check issues-lint gate lock site-data site site-dev clean

help:
	@echo "make dev             demo mode: API :8000, simulators :8100, worker (SQLite, no accounts)"
	@echo "make env             create .env from .env.example with generated secrets"
	@echo "make check-config    validate settings without starting anything"
	@echo "make up / down       full stack in Docker with PostgreSQL (demo data)"
	@echo "make test            unit + acceptance tests (offline)"
	@echo "make test-unit       developer unit tests (unit/)"
	@echo "make test-acceptance Team 1's suite (tests/), junit to results/acceptance.xml"
	@echo "make test-postgres   queue tests against LODGR_TEST_DATABASE_URL (PostgreSQL)"
	@echo "make gate [BASE=main] the deterministic merge gate"
	@echo "make issues-lint     check issue YAML files"
	@echo "make lock            write requirements*.txt from requirements*.in and what is installed"
	@echo "make site            marketing site: acceptance run -> site data -> static build in site/dist"
	@echo "make site-dev        Astro dev server for site/ (run make site-data first)"

$(BIN)/python: requirements.txt requirements-dev.txt
	$(PYTHON) -m venv $(VENV)
	$(BIN)/pip install -q -r requirements-dev.txt
	@touch $(BIN)/python

install: $(BIN)/python

env:
	@$(PYTHON) scripts/make_env.py

check-config: install
	$(BIN)/python -m app check-config

dev: install
	LODGR_MODE=demo $(BIN)/python -m app dev

up:
	@test -f .env || $(PYTHON) scripts/make_env.py
	docker compose up --build

down:
	docker compose down

test: test-unit test-acceptance

test-unit: install
	$(BIN)/python -m pytest unit -q

test-acceptance: install
	@mkdir -p results
	LODGR_MODE=test $(BIN)/python -m pytest tests -q --continue-on-collection-errors --junitxml=results/acceptance.xml; \
	  code=$$?; if [ $$code -eq 5 ]; then echo "no acceptance tests yet"; exit 0; fi; exit $$code

test-postgres: install
	@test -n "$$LODGR_TEST_DATABASE_URL" || (echo "set LODGR_TEST_DATABASE_URL=postgresql+psycopg://..." && exit 1)
	$(BIN)/python -m pytest unit -q -m postgres

# ISS-0037: tests/ on SQLite and on the scratch PostgreSQL LODGR_TEST_DATABASE_URL names; they must agree.
acceptance-postgres: install
	@test -n "$$LODGR_TEST_DATABASE_URL" || (echo "set LODGR_TEST_DATABASE_URL=postgresql+psycopg://... (a scratch database)" && exit 1)
	$(BIN)/python scripts/acceptance_postgres.py

lint: install
	$(BIN)/python -m ruff check .
	$(BIN)/python -m ruff format --check .

typecheck: install
	$(BIN)/python -m mypy

rules-check: install
	$(BIN)/python -m app.rules_engine.lint

issues-lint: install
	$(BIN)/python scripts/issues_lint.py

gate: install
	$(BIN)/python scripts/gate.py $(if $(BASE),--base $(BASE)) $(GATE_FLAGS)

# ISS-0125: every package in one version and with hashes. Installs nothing (scripts/lock_requirements.py).
lock: install
	$(BIN)/python scripts/lock_requirements.py

# Marketing site (M5). Its Status table comes from this acceptance run, so known failures must not
# stop the build; a run that writes no junit file still does.
site-data: install
	-@$(MAKE) --no-print-directory test-acceptance
	$(BIN)/python scripts/build_site_data.py

site: site-data
	cd site && npm ci && npm run build

site-dev:
	cd site && npm ci && npm run dev

clean:
	rm -rf var results/*.xml results/*.json .pytest_cache .ruff_cache .mypy_cache site/dist site/src/data/generated
