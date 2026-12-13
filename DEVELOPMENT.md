# Development Guide

These instructions target Windows PowerShell and VS Code. Run commands from the repository root unless a step says otherwise. Python 3.10+, Node.js LTS, Git, and Docker Desktop are the intended tools; current observed versions are Python 3.10.11, Node.js 24.16.0, npm 11.13.0, Git 2.51.0, Docker CLI 29.4.0, and VS Code 1.143.0. The Docker engine was not running during the Phase 1 check. The Python launcher (`py`) did not list a registered Python installation, although `python` works.

## 1. Repository and Git

The project directory was not a Git repository at the start of Phase 1. Initialize it from this folder:

```powershell
git init
git branch -M main
git status
```

`git init` creates local version-control metadata; it does not publish anything. `git status` should show the new project files as untracked. Review them before the first commit. Suggested commit format: `type(scope): short imperative summary`, for example `docs(architecture): add event lifecycle diagram`. Use small commits that explain one change. Create short-lived branches such as `feat/trade-simulator` for later work.

## 2. Python environment

Python 3.10.11 is installed as `python`; the Windows `py` launcher has no registered installs. From the root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
```

The virtual environment keeps Python packages for this project separate from other projects. If PowerShell blocks activation, use `Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass` in that terminal, then activate again; this setting lasts only for that PowerShell process. Install the configured local development tools from the repository root with:

```powershell
python -m pip install -e ".[dev]"
```

This installs the project in editable mode plus Ruff and Pytest from `pyproject.toml`; it needs access to the Python package index. Later phases will add application dependencies. Do not install packages globally.

Ruff is the planned formatter/linter and Pytest is the planned Python test runner. Configuration is in `pyproject.toml`. Once dependencies are installed, the intended commands are:

```powershell
python -m ruff check .
python -m ruff format --check .
python -m pytest
```

## 3. Node.js and frontend

Node.js 24.16.0 and npm 11.13.0 are present. The React/Vite frontend scaffold and its `package.json` will be introduced in Phase 4, so there are no frontend dependencies to install in Phase 1. When present, run `npm install` from `frontend/` and use the scripts documented in that package.

## 4. Docker

Docker CLI 29.4.0 is installed, but its Linux engine was not running when checked. Start Docker Desktop from Windows, wait until it reports that the engine is running, then verify from a fresh PowerShell terminal:

```powershell
docker version
docker info
```

Both client and server versions should appear. Docker Compose will be added in Phase 2 for local PostgreSQL and Kafka-compatible services. If the server section still errors, open Docker Desktop and check its engine status before running project containers.

## 5. Environment variables and secrets

`.env.example` documents names only. Copy it to `.env` when local services are introduced:

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

Replace placeholders locally and never commit `.env`, passwords, tokens, or production credentials. Do not paste private credentials into chat. Hosted secrets belong in each provider's environment-variable settings.

## 6. VS Code

Open this folder with `code .` or VS Code's **File → Open Folder**. Recommended extensions are listed in `.vscode/extensions.json`. Workspace settings in `.vscode/settings.json` point Python tooling at `.venv` and enable format-on-save when Ruff is installed. Select `.venv` as the Python interpreter after creating it.

## 7. Standards

- Python formatting/linting: Ruff; line length 100; Python 3.10 target.
- Tests: Pytest; test names use `test_*.py` and `test_*` functions.
- Types: type hints for public functions and API schemas; add a checker when the application warrants it.
- Configuration: environment variables, validated at application startup; safe defaults only for local development.
- Logging: structured fields for event ID, trade ID, correlation ID, component, and outcome; never log secrets.
- Errors: return clear API error responses; distinguish invalid input from transient infrastructure errors.
- Docs: update architecture/development/roadmap when behavior or setup changes.
- Git: small focused commits, no secrets, generated virtual environments, build output, or model weights.

## Phase 1 verification

- Confirmed the project folder was not a Git repository before setup.
- Confirmed Python, Node.js, npm, Git, Docker CLI, and VS Code are installed.
- Confirmed Docker Desktop's Linux engine is currently unavailable.
- Confirmed `python` works; `py -0p` reports no registered installations.
- Created `.venv` and installed this project plus Ruff and Pytest using `python -m pip install -e ".[dev]"`.
- Ruff lint passed (`python -m ruff check .`); formatter check passed (`python -m ruff format --check .`, 12 files).
- `python -m pip check` passed and the `settlesense` backend package import smoke check passed.
- The Phase 1 Pytest smoke test checks that the backend package resolves from project source; API, simulator, and ML behavior tests begin with their implementation phases.

## Phase 2: run the local backend

Docker Desktop must be running before starting PostgreSQL and Redpanda. Open **three PowerShell terminals** in VS Code, all at the repository root.

### Terminal 1 — start the local data services

```powershell
docker compose -f infrastructure/docker-compose.yml up -d
docker compose -f infrastructure/docker-compose.yml ps
```

Wait until both PostgreSQL and Redpanda report healthy. This starts local containers and stores their data in Docker volumes; it does not deploy anything publicly.

### Terminal 2 — apply the database migration and start the API

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
alembic -c backend\alembic.ini upgrade head
uvicorn settlesense.api:app --reload --env-file .env
```

The migration creates the database tables. Uvicorn starts the API on `http://localhost:8000`; visit `http://localhost:8000/docs` to explore the interactive API page. The health endpoint is `http://localhost:8000/api/v1/health`.

### Terminal 3 — start the event worker

```powershell
.\.venv\Scripts\Activate.ps1
settlesense-worker
```

The worker publishes stored outbox events to Redpanda and consumes them. Its JSON logs include event and trade IDs. The health endpoint reports `worker: healthy` after the worker writes its heartbeat.

### Create and inspect a simulation

From another PowerShell terminal:

```powershell
$body = '{"count":25,"seed":42,"as_of_date":"2026-12-11"}'
$simulation = Invoke-RestMethod -Method Post -Uri 'http://localhost:8000/api/v1/simulations' -ContentType 'application/json' -Body $body
$simulation
Invoke-RestMethod -Uri "http://localhost:8000/api/v1/simulations/$($simulation.simulation_id)"
Invoke-RestMethod -Uri 'http://localhost:8000/api/v1/trades?limit=5'
```

The response should show 25 trades and queued events. After the worker processes them, simulation status becomes `completed`, `processing`, or `attention` depending on event delivery. The trade list shows lifecycle status; exception endpoints show synthetic issues. A seed plus a fixed `as_of_date` reproduces generated trade terms, while each API run receives unique persisted trade IDs.

### Reconcile events missing from a simulation

If a simulation remains in `processing` after the worker has no broker lag, compare the published outbox records with persisted event history using the recovery script. It defaults to a dry run:

```powershell
$simulationId = "paste-simulation-uuid-here"
python scripts\requeue_missing_simulation_events.py $simulationId
```

Review the missing count and topics. If they match the events missing from that simulation, add `--apply` to reset one outbox row per missing event ID to `pending`; the worker republishes the original event IDs, preserving idempotency. Verify the simulation reaches `completed` afterward.

```powershell
python scripts\requeue_missing_simulation_events.py $simulationId --apply
```

### Stop local services

Press **Ctrl+C** in the API and worker terminals, then run:

```powershell
docker compose -f infrastructure/docker-compose.yml down
```

This stops the containers and keeps their data volumes. Do not add `-v` unless you intend to delete the local database and broker data.

If `docker version` shows only the client section, Docker Desktop's engine is not running yet. Start Docker Desktop and wait for its engine before running the Compose command.

### Phase 2 verification record

- Pytest: 14 tests pass against an in-memory SQLite database, including API integration, simulator scenarios, event deduplication/order, replay auditing, outbox retry/dead-letter behavior, topic bootstrap, and scoped Kafka offset commits.
- Ruff lint and format checks pass; `pip check` reports no broken dependencies.
- Alembic upgrade, schema comparison, downgrade, and re-upgrade pass against a temporary SQLite database. The Compose YAML validates with `docker compose ... config`.
- Live PostgreSQL and Redpanda Compose containers report healthy. The cached PostgreSQL Alpine image had a zero-byte `/usr/local/bin/docker-entrypoint.sh`, so Compose now uses `postgres:16-bookworm`; Redpanda uses `docker.redpanda.com/redpandadata/redpanda:v26.2.7`. Alembic applied `0001_initial` against PostgreSQL. The API health response reported `status=ok`, `database=ok`, and `worker=healthy`.
- End-to-end verification created a synthetic simulation with 25 trades and 110 queued events. The worker initially stalled on a PostgreSQL foreign-key ordering failure because an exception row flushed before its referenced trade event; event processing now flushes the event row first within the same transaction. The worker entry point also configures JSON logs when launched with the documented console command.
- Reconciliation identified 22 published `trade.execution` outbox events missing from persisted event history while the broker group had no lag. The dry-run recovery script confirmed those IDs were absent from the database; the original outbox events were republished and processed. Final API status: `completed`, 25 trades, 110 events persisted of 110 expected. The recovery script is documented above for future operator use.
- The existing Phase 2 unit/integration suite has 14 passing SQLite tests; Ruff lint/format and `pip check` pass. Alembic upgrade, schema comparison, downgrade, and re-upgrade passed on temporary SQLite. These checks complement, and do not replace, the live PostgreSQL/Redpanda verification above.
- Pytest currently emits two dependency deprecation warnings from the installed FastAPI/Starlette/OpenTelemetry stack; application tests still pass.

## Phase 3: synthetic risk and exception intelligence

The optional ML dependencies are separate from the API's basic install. Stop the API and worker first if Windows reports that a Python executable is locked, then install from the project root:

```powershell
python -m pip install torch==2.10.0 --index-url https://download.pytorch.org/whl/cpu
python -m pip install -e ".[dev,ml,llm]"
```

The risk model run creates 15,600 synthetic trades by default and writes its test metrics, SHAP feature attribution, and model files to the ignored `ml/artifacts/risk/` folder:

```powershell
python -m ml.train_risk --trades 15600 --seed 42
```

For the SmolLM2 CPU LoRA pilot, direct the Hugging Face cache into the ignored artifact folder, then run:

```powershell
$env:HF_HOME = (Join-Path (Get-Location) 'ml\artifacts\hf-cache')
python -m ml.train_exception_lora --per-category 2 --epochs 1 --seed 42
```

The fine-tuning and generation step can take several minutes on CPU. In the current environment even one CPU optimizer update did not finish within several minutes; no LoRA adapter or LLM comparison report was generated. The command is provided to retry on faster hardware. See [the ML experiment guide](ml/README.md) for point-in-time feature rules, recorded synthetic risk scores, metric definitions, model limitations, and artifacts. Never use the language model as a risk-scoring model.

Phase 3 tests and style checks:

```powershell
python -m pytest ml/tests -q
python -m ruff check .
python -m ruff format --check .
```

## Phase 4: run the analyst interface

Keep Docker, the API, and the event worker running. In another PowerShell terminal:

```powershell
Set-Location frontend
npm install
npm run dev
```

Open `http://127.0.0.1:5173`. The page uses Vite's local proxy to call the API at `http://127.0.0.1:8000`; no extra browser configuration is needed.

For a private or shared backend, set a long random `APP_ACCESS_TOKEN` in the root `.env`, then restart the API. The interface will ask for that key and keep it in the current browser session. Health remains public so the UI can check whether the API is available. When the token is blank, the API is open for local-only development; do not expose that setup outside your machine.

The interface includes the overview, searchable trade book, exception review with persisted investigation actions, simulation creation/progress, trade lifecycle details, and optional risk prediction. Prediction buttons require the local artifacts described in `ml/README.md`. The exception LoRA pilot is deferred.

Build the production assets and run the TypeScript check with:

```powershell
npm run build
```

## Inspect or replay dead-letter events

Run these commands from the repository root with the project virtual environment active, `.env` configured, and Redpanda available. The API and worker do not need to be running. Inspection is read-only and starts from the beginning of the dead-letter topic. Replay targets one exact dead-letter partition and offset, validates the original envelope and event-type topic, then republishes the original JSON unchanged. It preserves the event ID, so repeating the same replay is idempotent. An event that still has an invalid payload must be repaired before replay; the tool will refuse it.

Unexpected processing errors are attempted up to `KAFKA_MAX_RETRIES` times (default `5`) with exponential backoff capped at 30 seconds. The affected Kafka partition is paused during backoff while other partitions remain eligible for processing. Database operational, disconnection, and pool-timeout errors keep retrying with the same capped backoff and are never dead-lettered by that retry limit. Invalid JSON and schema-invalid messages are sent to the DLQ before their offsets are committed; if the broker cannot confirm the DLQ write, the source offset remains uncommitted.

```powershell
python -m settlesense.dead_letters inspect --limit 20
python -m settlesense.dead_letters replay --partition 0 --offset 12
```

Use the `partition` and `offset` shown by the inspection output in the replay command. The dead-letter record remains available for investigation.
