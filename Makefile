.PHONY: up down migrate seed test create-admin logs

up:
	docker compose up -d --build --wait

down:
	docker compose down

migrate:
	docker compose exec -T api alembic upgrade head

seed:
	docker compose exec -T api python -m app.backend.cli seed

test:
	docker compose exec -T api pytest -v /app/tests

create-admin:
	docker compose exec -it api python -m app.backend.cli create-admin

logs:
	docker compose logs -f api worker
