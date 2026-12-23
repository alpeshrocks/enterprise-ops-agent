.PHONY: setup lint typecheck test web check serve report

setup:  ## install Python and web dependencies
	uv sync --extra claude
	cd web && npm ci

lint:
	uv run ruff check .
	uv run ruff format --check .

typecheck:
	uv run mypy

test:
	uv run pytest

web:  ## type-check and build the web page
	cd web && npm run build

check: lint typecheck test web

serve: web  ## needs Ollama running with the model pulled
	uv run opsagent serve

report:  ## rebuild results/RESULTS.md from the stored trials
	uv run python scripts/report.py
