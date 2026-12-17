# Common tasks. Windows: run from Git Bash, or call the commands directly.
API := apps/api
WEB := apps/web
UV  := cd $(API) && uv

.PHONY: install dev-api dev-web check check-api check-web test eval contract docker

install:            ## Install both apps from their lockfiles
	$(UV) sync --extra sqlite
	cd $(WEB) && npm ci

dev-api:            ## API on :8000 with reload
	$(UV) run uvicorn --factory app.main:create_app --reload --port 8000

dev-web:            ## Web on :3000
	cd $(WEB) && npm run dev

check: check-api check-web eval   ## Everything CI runs

check-api:
	$(UV) run ruff format --check .
	$(UV) run ruff check .
	$(UV) run mypy
	$(UV) run pytest --cov

check-web:
	cd $(WEB) && npm run check && npm run build

eval:               ## Extraction accuracy gate
	$(UV) run python ../../evals/run_extraction_eval.py --threshold 0.95

contract:           ## Regenerate OpenAPI + TypeScript types after changing API models
	$(UV) run python scripts/export_openapi.py ../web/openapi.json
	cd $(WEB) && npm run gen:api

docker:
	docker compose up --build
