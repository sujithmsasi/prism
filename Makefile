.PHONY: setup test test-web web-setup web-build serve demo scrub db-up db-down

setup:
	python -m pip install -e ".[dev]"

test:
	python -m pytest -q
	@if [ -d web/node_modules ]; then cd web && npm test; else echo "web/node_modules missing: run make web-setup to include the UI tests"; fi

test-web:
	cd web && npm test

web-setup:
	cd web && npm ci

web-build:
	cd web && npm run build

serve:
	python -m prism serve

demo:
	python -m prism demo

scrub:
	bash scripts/scrub_check.sh

db-up:
	docker compose up -d postgres

db-down:
	docker compose down
