PY ?= uv run --directory server
PORT ?= 8080

.PHONY: install dev migrate test check smoke verify web bench bench-docker

install:            ## install server (and web, once it exists) dependencies
	cd server && uv sync
	if [ -f web/package.json ]; then cd web && npm install; fi

dev:                ## run the router locally with auto-reload
	$(PY) uvicorn app.main:create_app --factory --reload --port $(PORT)

migrate:
	$(PY) alembic upgrade head

test:
	$(PY) pytest -q

check:              ## ruff + mypy + pytest (+ tsc/eslint once web/ exists)
	$(PY) ruff check .
	$(PY) mypy app tests
	$(PY) pytest -q
	if [ -f web/package.json ]; then cd web && npx tsc --noEmit && npx eslint .; fi

verify:             ## M0: list upstream models + one tiny real Ember call
	uv run --python 3.12 --with httpx --with pyyaml scripts/verify_upstream.py

smoke:              ## one REAL request through the running router (fraction of a cent)
	uv run --python 3.12 --with httpx scripts/smoke.py http://localhost:$(PORT)
