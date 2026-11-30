.PHONY: test scrub db-up db-down

test:
	python -m pytest -q

scrub:
	bash scripts/scrub_check.sh

db-up:
	docker compose up -d postgres

db-down:
	docker compose down
