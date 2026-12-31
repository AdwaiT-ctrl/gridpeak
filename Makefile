.PHONY: up down logs refresh setup test lint check run serve
export PYTHONPATH := src
up:
	docker compose up --build -d --wait --wait-timeout 600
down:
	docker compose down
logs:
	docker compose logs --tail=80
refresh:
	docker compose exec -T worker python -m gridpeak run
setup:
	uv sync --locked
test:
	uv run --locked pytest -q
lint:
	uv run --locked ruff check .
	uv run --locked ruff format --check .
check: lint test
run:
	uv run --locked python -m gridpeak run
serve:
	uv run --locked uvicorn gridpeak.api:app --host 127.0.0.1 --port 8000
