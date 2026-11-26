.PHONY: dev run lint format test eval build clean

dev:
	npm run dev

run:
	npm run start

lint:
	ruff check backend scripts evals
	ruff format --check backend scripts evals
	mypy backend
	npm run lint
	npx tsc --noEmit

format:
	ruff format backend scripts evals

test:
	.venv/bin/python -m pytest backend/tests/ -v
	npm run test:frontend

eval:
	PYTHONPATH=backend .venv/bin/python evals/ingestion_eval.py

build:
	npm run build

clean:
	find backend/uploads -mindepth 1 ! -name '.gitkeep' -delete
	find backend/data -mindepth 1 ! -name '.gitkeep' -delete
