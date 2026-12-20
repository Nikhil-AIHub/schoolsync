# SchoolSync. Works on Windows (Git Bash or PowerShell, with GNU make), macOS and Linux.
#   make setup migrate seed run     start the service on http://localhost:8000
#   make test                       unit + database tests, then the public tests against the service
# Settings come from the environment or a .env file (copy .env.example to .env).

-include .env
export

ifeq ($(OS),Windows_NT)
  PYTHON ?= python
  VENV_PY := .venv/Scripts/python.exe
else
  PYTHON ?= python3
  VENV_PY := .venv/bin/python
endif

PORT ?= 8000

.PHONY: setup migrate seed seed-term2 run test test-unit test-db test-public

setup:    ## create a virtual environment and install dependencies
	$(PYTHON) -m venv .venv
	$(VENV_PY) -m pip install --upgrade pip
	$(VENV_PY) -m pip install -r requirements.txt

migrate:  ## create every table the service needs (safe to run again)
	$(VENV_PY) -m alembic upgrade head

seed:     ## load the term 1 raw rows
	$(VENV_PY) seed/load_seed.py

seed-term2:  ## load the term 2 raw rows
	$(VENV_PY) seed/load_seed.py --term 2

run:      ## start the API on http://localhost:8000
	$(VENV_PY) -m uvicorn app.main:app --host 127.0.0.1 --port $(PORT)

test:     ## unit and database tests, then tests/public against the service (started if not running)
	$(VENV_PY) scripts/run_tests.py

test-unit:
	$(VENV_PY) -m pytest tests/unit -q

test-db:
	$(VENV_PY) -m pytest tests/db -q

test-public:
	$(VENV_PY) scripts/run_tests.py --public-only
