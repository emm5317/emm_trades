.PHONY: sync lint fmt test spike-a spike-b services api

sync:
	uv sync

lint:
	uv run ruff check .
	uv run ruff format --check .

fmt:
	uv run ruff check --fix .
	uv run ruff format .

test:
	uv run pytest -q

spike-a:
	uv run python spikes/a_replay/spike_a.py

spike-b:
	uv run python spikes/b_options/spike_b.py

services:
	docker compose -f infra/docker-compose.yml up -d

api:
	uv run uvicorn emm_api.main:app --reload
