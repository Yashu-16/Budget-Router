PY ?= uv run --directory server
PORT ?= 8080

.PHONY: install dev migrate test check smoke verify bench bench-estimate bench-docker bench-report bench-test docker-build demo demo-seed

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

BENCH = uv run --python 3.12 --with typer --with httpx --with datasets --with huggingface_hub python -m bench.cli
SUITE ?= gsm8k
N ?= 100
MODES ?= ember_only,escalate_only,auto
MAX_SPEND ?= 2.50

bench-estimate:     ## projected cost from real prices (downloads the dataset, spends nothing)
	$(BENCH) estimate --suite $(SUITE) --n $(N) --modes $(MODES)

bench:              ## REAL billed benchmark run through the running router
	$(BENCH) run --suite $(SUITE) --n $(N) --modes $(MODES) --max-spend $(MAX_SPEND)

bench-docker:       ## HumanEval graded in a no-network Docker sandbox
	$(BENCH) run --suite humaneval --n $(N) --modes $(MODES) --max-spend $(MAX_SPEND) --sandbox docker

bench-report:
	$(BENCH) report --format markdown

bench-test:         ## offline tests for graders/sandbox/report
	uv run --python 3.12 --with typer --with httpx --with pytest python -m pytest -q bench/test_bench.py -p no:cacheprovider

docker-build:
	docker build -t budget-router .

demo-seed:          ## rebuild data/demo.db with ~a week of SYNTHETIC history (no API calls)
	cd server && DEMO_MODE=true uv run python -m app.demo seed --reset

demo:               ## run the demo instance (simulated upstream, demo.db) on :8090
	cd server && DEMO_MODE=true APP_ENV=production BUDGET_LIMIT_USD=10 uv run uvicorn app.main:create_app --factory --port 8090
