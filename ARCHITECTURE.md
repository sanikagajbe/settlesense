# SettleSense Architecture

## Scope and trust boundary

SettleSense is a local-first, synthetic securities settlement simulation and analyst decision-support demo. It has no integration with real financial institutions or payment networks, and no component can execute or settle a real trade. Outputs must be labeled as simulated. Model attribution is not proof of causation, and a prediction is not a real counterparty assessment.

## Domain model

- **Trade execution:** a buyer and seller agree an instrument, quantity, price, and trade date.
- **Post-trade processing:** trade data is allocated and confirmed, then transformed into instructions for settlement.
- **Counterparty:** a party on the other side of a transaction or in its processing chain.
- **Settlement instruction:** an instruction containing the accounts, asset, quantity, cash amount, date, and settlement location needed to deliver or receive the agreed value.
- **Settlement:** the exchange of securities and cash. Delivery-versus-payment (DvP) coordinates the two legs to reduce principal risk.
- **Exception:** an operational issue requiring review, such as missing information, a mismatch, or insufficient simulated resources.
- **Settlement failure:** settlement did not complete on the expected date. A delay/fail does not itself establish legal default.

The prototype will model a simplified lifecycle, not every market's clearing, netting, custody, corporate-action, or legal rules.

## High-level architecture

```mermaid
flowchart LR
  Analyst[Analyst browser] --> UI[React + TypeScript + Vite]
  UI -->|HTTPS JSON| API[FastAPI application]
  API -->|SQLAlchemy| DB[(PostgreSQL)]
  API -->|publish commands/events| Kafka[(Kafka-compatible broker)]
  Sim[Deterministic synthetic simulator] -->|lifecycle events| Kafka
  Kafka --> Worker[Python event worker]
  Worker -->|validated, idempotent writes| DB
  Worker --> Predict[Risk model + explanations]
  Predict --> Graph[NetworkX features]
  Predict --> Interpret[Exception interpretation interface]
  Predict --> DB
```

Kafka is the planned asynchronous event transport; PostgreSQL is the durable system of record. Redis is not included initially because no current requirement justifies another service.

## Component interactions

1. The simulator creates synthetic trades and events using a random seed and optional fixed `as_of_date`.
2. The API writes trade rows and an outbox record for each versioned event in the same PostgreSQL transaction.
3. The worker publishes outbox records to event-type topics. It retries temporary broker errors with exponential backoff and moves exhausted messages to the dead-letter topic.
4. A worker validates an event, checks its event ID for duplicate processing, records it, and updates the trade lifecycle in one database transaction.
5. Invalid events go to the dead-letter topic with a reason. Replaying is explicit and auditable.
6. The API reads persisted state and exposes it to the UI. It also provides health information and simulation controls.
7. Risk prediction consumes only features available at its prediction timestamp. Explanation and exception-assistance output are stored with model/version metadata.

The analyst interface uses the existing JSON API. If `APP_ACCESS_TOKEN` is set, all `/api/v1` routes except health require `Authorization: Bearer <token>`. Local development can leave it blank while the backend is bound to loopback; any shared or hosted backend should configure a strong secret. The frontend stores the token only in `sessionStorage`.

This is at-least-once message delivery with idempotent consumer behavior as the design target. It will not be described as exactly-once processing. Broker and database transactions do not automatically form one atomic transaction.

## Event lifecycle

```mermaid
stateDiagram-v2
  [*] --> Executed
  Executed --> Confirmed: trade.confirmed
  Confirmed --> InstructionsPrepared: instructions.created
  InstructionsPrepared --> Validated: resources and fields checked
  Validated --> Settled: settlement.completed
  Validated --> ExceptionOpen: mismatch / insufficient simulated resources / delay
  ExceptionOpen --> InstructionsPrepared: corrected instruction
  ExceptionOpen --> Settled: retry succeeds
  ExceptionOpen --> Failed: expected settlement date missed
  Failed --> Settled: later completion recorded
```

Events may arrive late, duplicated, or out of order. Processing will preserve event timestamps and use explicit lifecycle transition rules rather than assuming arrival order equals business order.

## Proposed normalized data model

| Table | Purpose and key relationships |
|---|---|
| `counterparties` | Synthetic party identity and descriptive attributes; one-to-many with trades. |
| `trades` | Trade terms, dates, instrument, currency, direction, and current derived status. |
| `settlement_instructions` | Versioned instruction details for a trade; one trade may have corrected instructions. |
| `trade_events` | Immutable event ledger with unique event ID, type, schema version, event/received times, payload, and correlation ID. |
| `outbox_events` | Transactional publish queue; tracks attempts, next retry, published/dead-letter state, and last error. |
| `settlement_outcomes` | Settlement attempts and final outcomes for a trade, including simulated reason codes. |
| `risk_predictions` | Prediction timestamp/stage, probability, category, model version, and explanation payload. |
| `exceptions` | Open/reviewed/resolved exception records tied to a trade and source event. |
| `investigation_records` | Analyst notes/status changes and audit timestamps linked to an exception. |
| `simulations` / `worker_health` | Simulation seed/progress plus worker heartbeat and processed-event count. |

IDs use UUIDs. Money uses fixed-precision decimal values and an explicit currency code. Events and analyst actions have timestamps. Expected indexes include trade/counterparty/date/status lookups, unique event IDs, and exception status/date. Exact columns and constraints will be refined with the Phase 2 migration.

## Initial API design

The API is JSON over HTTP under `/api/v1`; detailed request and response schemas belong in FastAPI/OpenAPI as endpoints are implemented.

| Method and path | Intended purpose |
|---|---|
| `GET /health` | Liveness/readiness summary (readiness will include dependencies when applicable). |
| `POST /simulations` | Request a bounded synthetic simulation with seed and scenario options. |
| `GET /trades` | Search/filter/paginate persisted trades. |
| `GET /trades/{trade_id}` | Read trade and latest lifecycle state. |
| `GET /trades/{trade_id}/events` | Read ordered event history. |
| `POST /trades/{trade_id}/risk-predictions?stage=...` | Generate and persist a point-in-time synthetic risk score and SHAP explanation. |
| `GET /trades/{trade_id}/risk-predictions` | Read saved risk assessments. |
| `GET /counterparties/{counterparty_id}` | Read synthetic counterparty summary and related trades. |
| `GET /exceptions` | List/filter exception queue. |
| `GET /exceptions/{exception_id}` | Read evidence, prediction, and investigation history. |
| `POST /exceptions/{exception_id}/investigations` | Persist analyst note/status action with audit metadata. |

The simulation API will validate limits and avoid destructive reset operations. Analyst write access needs an explicit authentication approach before deployment; local development can start without externally exposed access.

## ML and graph pipeline

```mermaid
flowchart LR
  Events[Timestamped synthetic events] --> Snapshot[Point-in-time feature snapshot]
  Snapshot --> Split[Time-aware train / validation / test]
  Split --> Baseline[Logistic regression baseline]
  Split --> Trees[Random forest and boosted trees]
  Baseline --> Eval[Metrics, calibration, error analysis]
  Trees --> Eval
  Eval --> Explain[SHAP attribution]
  Snapshot --> Graph[NetworkX relationship features]
  Graph --> Compare[Compare with non-graph baseline]
  Eval --> Version[Versioned risk prediction]
  Exceptions[Structured synthetic exceptions] --> LLM[Base model then optional LoRA study]
  LLM --> Validate[Schema and unsupported-claim evaluation]
```

The label is a simulated settlement outcome. Features must be available at prediction time; post-settlement fields are excluded. Evaluation will report class-sensitive metrics and temporal split details, not accuracy alone. SHAP explains model attribution, not causation. Fine-tuning is a later experiment that may be omitted or reduced if available hardware, model licensing, or evaluation quality does not support it. The LLM will not calculate the risk score.

## Local and eventual deployment architecture

**Phase 1/2 local target:** developer workstation running Vite and FastAPI, with PostgreSQL and Kafka-compatible broker under Docker Compose when Docker Desktop is running. For a lightweight local architecture discussion, services are isolated behind environment-configured URLs.

**Later hosted target:** Vercel frontend, a managed Python web/worker host, managed PostgreSQL, and a managed Kafka-compatible broker if affordable and available. The browser calls the public API; backend and workers reach the database and broker through private service configuration. Secrets stay in platform environment settings. Production selection is deferred until pricing/free-tier availability and project needs are verified in Phase 5.

```mermaid
flowchart LR
  Browser --> Vercel[Vercel frontend]
  Vercel --> API[Managed FastAPI service]
  API --> PG[(Managed PostgreSQL)]
  API --> Broker[(Managed Kafka-compatible service)]
  Worker[Managed worker] --> Broker
  Worker --> PG
```
