.PHONY: setup test demo scrub db-up db-down

setup:
	python -m pip install -e ".[dev]"

test:
	python -m pytest -q

demo:
	python -m prism demo

scrub:
	bash scripts/scrub_check.sh

db-up:
	docker compose up -d postgres

db-down:
	docker compose down
