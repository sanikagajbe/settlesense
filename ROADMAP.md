# SettleSense Roadmap

Exactly five phases are planned. Work stops after the current phase until the user explicitly says **NEXT PHASE**.

## Phase 1 — Foundation, research, and system architecture

**Goal:** establish the project boundaries, verified domain context, monorepo layout, development conventions, and architecture.

**Deliverables:** `README.md`, `ARCHITECTURE.md`, `DEVELOPMENT.md`, this roadmap, `.gitignore`, `.env.example`, Python/VS Code configuration, project directories, and local Git initialization.

**Status:** completed.

## Phase 2 — Trade simulation and event-driven backend

Build reproducible synthetic trades/events, Kafka-compatible producer/consumer/worker flow, PostgreSQL schema and Alembic migrations, FastAPI APIs, idempotent event handling, retries and dead-letter handling, and backend tests.

**Status:** completed. Implementation, local checks, and live PostgreSQL/Redpanda verification passed. A 25-trade simulation reached `completed` with all 110 expected events persisted.

## Phase 3 — Intelligence engine: ML, graph analytics, and fine-tuning

Build timestamp-safe prediction features and temporal evaluation, compare logistic regression/random forest/boosted trees, add measured explainability and NetworkX features, and evaluate structured exception interpretation. Fine-tune a small open model only if hardware, license, and measured value justify it.

**Status:** completed for the core project. The risk pipeline and trade-stage API integration are implemented and tested. The 15,600-trade synthetic temporal run and SHAP report are recorded in `ml/README.md`. The structured exception dataset, schema, and LoRA training/evaluation runner are implemented; SmolLM2-135M-Instruct CPU fine-tuning did not complete an optimizer update, so no adapter or LLM evaluation metrics exist. The user chose to defer this optional experiment.

## Phase 4 — Complete frontend and application integration

Build the React/TypeScript analyst interface, connect it to persisted backend data, implement analyst workflows and responsive states, and add an appropriate protected access mechanism.

**Status:** completed. The responsive React/TypeScript analyst workspace connects to simulation, trade, exception, risk, health, summary, monitoring, and counterparty APIs. It supports database-wide dashboard metrics, server-side trade search/filter/sort/pagination, trade details and event history, saved risk estimates and SHAP factors, persistent exception investigations, rule-based guidance, counterparty profiles, system monitoring, selectable simulation scenarios, and optional bearer-token protection through `APP_ACCESS_TOKEN`. Start it using `frontend/README.md` or `DEVELOPMENT.md`.

## Phase 5 — Testing, production deployment, GitHub, and final polish

Run the requested test/evaluation suite, measure actual performance, guide GitHub publishing, verify current hosting costs and services, deploy only after explaining the concrete deployment and obtaining the user's approval, then verify the public system and complete handover documentation.

**Status:** final local checks in progress. A GitHub Actions workflow, ER diagram, API reference, interview prep, release notes, and repository walkthrough are in place. The user selected GitHub-only (no hosting); the initial repository commit has been pushed to `origin/main`. Fine-tuning and production hosting remain intentionally deferred. The full test suite needs a final run in the user's normal Windows terminal because this execution environment previously blocked in Starlette's `TestClient` socket setup.

## Phase gates

- Do not begin the next phase until the user says **NEXT PHASE**.
- Do not claim a test, metric, integration, or deployment that was not actually verified.
- Financial records, labels, model explanations, and exceptions remain synthetic and clearly marked.
- Any substantial change to the core requested stack requires an explanation and user approval.
