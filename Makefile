# ─────────────────────────────────────────────────────
# MOSAIC DRISHTI — Makefile
# Run `make help` to see all available commands
# ─────────────────────────────────────────────────────

.PHONY: help install shell ingest migrate snapshot restore ask eval eval-baseline langfuse-up langfuse-down test test-integration lint clean logs run

# ── Help ─────────────────────────────────────────────
help:
	@echo ""
	@echo "Mosaic Drishti — Available Commands"
	@echo "─────────────────────────────────────"
	@echo "make install   → Install all dependencies"
	@echo "make shell     → Activate Poetry shell"
	@echo "make ingest    → Snapshot the database, then ingest (SYMBOLS=\"TCS.NS INFY.NS\" for a subset)"
	@echo "make migrate   → Snapshot the database, then apply Alembic migrations (upgrade head)"
	@echo "make snapshot  → Snapshot the database into backups/ (keeps the last 5)"
	@echo "make restore SNAPSHOT=backups/<file>.dump → Restore a snapshot"
	@echo "make ask Q=\"...\" → Ask Agent 1 a question (real OpenAI call)"
	@echo "make eval      → Run Agent 1's eval set, 3x per case (CASE=id for one case)"
	@echo "make eval-baseline → Run the eval set and save it as the baseline"
	@echo "make langfuse-up   → Start self-hosted Langfuse (http://localhost:3000)"
	@echo "make langfuse-down → Stop Langfuse (keeps its data)"
	@echo "make test      → Run unit tests (fast, no network, no database)"
	@echo "make test-integration → Run integration tests (local Postgres test DB)"
	@echo "make lint      → Check code quality"
	@echo "make clean     → Remove cache files"
	@echo "make logs      → Tail live log file"
	@echo "make run       → Start Streamlit dashboard"
	@echo ""

# ── Dependencies ─────────────────────────────────────
install:
	poetry install

# ── Development Shell ────────────────────────────────
shell:
	poetry shell

# ── Data ingestion ───────────────────────────────────
# Snapshots the database first (no snapshot, no ingest). Exits non-zero if any
# ticker failed (partial results still exit 0)
SYMBOLS ?=
ingest: snapshot
	poetry run python -m data.ingestion $(SYMBOLS)

# Same rule as ingest: no snapshot, no migration
migrate: snapshot
	poetry run alembic upgrade head

snapshot:
	scripts/db_snapshot.sh

SNAPSHOT ?=
restore:
	scripts/db_restore.sh "$(SNAPSHOT)"

# ── Agent 1 (manual check against the real model; not in CI) ──
Q ?=
ask:
	poetry run python -m scripts.ask "$(Q)"

# ── Agent 1 eval set (real OpenAI calls; scores go to Langfuse if it's running) ──
CASE ?=
eval:
	poetry run python -m evals.run $(if $(CASE),--case $(CASE),)

eval-baseline:
	poetry run python -m evals.run --save-baseline

# ── Tracing: self-hosted Langfuse, separate from the app's docker-compose.yml ──
# Its own directory, .env and project name, so it never reads the app's
# POSTGRES_* variables; first run creates its secrets (scripts/langfuse_setup.py)
LANGFUSE_COMPOSE = docker compose -p mosaic-langfuse \
	-f infra/langfuse/docker-compose.yml -f infra/langfuse/docker-compose.override.yml \
	--env-file infra/langfuse/.env

langfuse-up:
	poetry run python -m scripts.langfuse_setup
	$(LANGFUSE_COMPOSE) up -d
	@echo "Langfuse is starting (2-3 minutes on first run): http://localhost:3000"

langfuse-down:
	$(LANGFUSE_COMPOSE) down

# ── Testing ──────────────────────────────────────────
test:
	poetry run pytest --cov=data/ingestion --cov-report=term-missing

# Uses mosaic_drishti_test (rebuilt from migrations); sockets allowed to localhost only
test-integration:
	poetry run pytest -m integration --allow-hosts=127.0.0.1,localhost,::1 \
		--cov=data/ingestion --cov-report=term-missing

# ── Code Quality ─────────────────────────────────────
lint:
	poetry run ruff check .

# ── Cleanup ──────────────────────────────────────────
clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type f -name "*.pyc" -delete
	find . -type f -name "*.pyo" -delete

# ── Logs ─────────────────────────────────────────────
logs:
	tail -f logs/mosaic_drishti.log

# ── Application ──────────────────────────────────────
run:
	poetry run streamlit run frontend/streamlit_app.py