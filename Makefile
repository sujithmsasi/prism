.PHONY: setup verify eval eval-live test test-web web-setup web-build serve demo scrub db-up db-down

# Override when your Python has another name, e.g. make verify PYTHON=python3
PYTHON ?= python

setup:
	$(PYTHON) -m pip install -e ".[dev]"

# The gate before a change is called done (D105). Without make (Windows): python scripts/verify.py
verify:
	$(PYTHON) scripts/verify.py

# AI evals (D166): the golden set in evals/golden, scored. `make eval` uses a stand-in AI (no key, no cost);
# `make eval-live` uses the provider in Settings > LLM connection. Without make: python -m prism eval [--live]
EVAL_ARGS ?=
eval:
	$(PYTHON) -m prism eval $(EVAL_ARGS)

eval-live:
	$(PYTHON) -m prism eval --live $(EVAL_ARGS)

test:
	$(PYTHON) -m pytest -q
	@if [ -d web/node_modules ]; then cd web && npm test; else echo "web/node_modules missing: run make web-setup to include the UI tests"; fi

test-web:
	cd web && npm test

web-setup:
	cd web && npm ci

web-build:
	cd web && npm run build

serve:
	$(PYTHON) -m prism serve

demo:
	$(PYTHON) -m prism demo

# Before copying code out of this repo: a missing .scrub-patterns fails here
scrub:
	$(PYTHON) scripts/scrub_check.py --strict

db-up:
	docker compose up -d postgres

db-down:
	docker compose down
