# SettleSense Interview Preparation

Use these prompts to explain the engineering decisions and their trade-offs. The recorded metrics are from synthetic data only; do not present them as real-market performance.

## Architecture and reliability

1. **Why use an event-driven worker?** It keeps API requests short and decouples accepting a simulation from processing its lifecycle events. The outbox transaction prevents a trade write from succeeding while silently losing its publish request.
2. **Why is the outbox needed?** A database commit and a Kafka publish cannot be made one atomic transaction here. Saving an outbox row in the same database transaction makes publishing retryable after a worker or broker interruption.
3. **Is event processing exactly once?** No. Delivery is at least once. The consumer uses a stable event ID and a database uniqueness constraint to make duplicate persistence idempotent.
4. **How are duplicate and out-of-order messages handled?** Duplicate event IDs are ignored after the first persist. Lifecycle sequence numbers prevent an older event from replacing newer trade status; timestamps and original payloads remain recorded.
5. **What is the dead-letter topic for?** It holds messages that exceed retry limits so operators can inspect and replay them instead of losing the failure context.
6. **Why PostgreSQL and Alembic?** PostgreSQL gives durable relational constraints and transactions. Alembic makes schema changes reviewable and repeatable across environments.
7. **What would you monitor in production?** API latency/error rate, database pool and query health, worker heartbeat, consumer lag, outbox backlog, dead letters, and model availability.

## ML and evaluation

8. **How did you avoid temporal leakage?** Features are built at explicit prediction snapshots. Training labels are limited to outcomes known before the cutoff, and evaluation uses chronological cohorts.
9. **Why report PR-AUC and recall?** Failures are the minority class. PR-AUC describes precision/recall trade-offs under imbalance, while recall measures how many simulated failures the selected threshold catches.
10. **What do SHAP values mean here?** They explain how features contributed to a particular model score. They do not establish cause, and the model is trained on simulator-generated labels.
11. **What were the limits of the graph features?** NetworkX connects synthetic trades through counterparties and shared attributes. In the recorded single-seed test, graph features changed validation PR-AUC only slightly or did not improve the selected later-stage models.
12. **Why is the LoRA assistant not in the running app?** CPU fine-tuning did not complete an optimizer update, so there is no adapter or measured comparison. The optional experiment was deferred rather than presented as working intelligence.

## Security and product scope

13. **What protects analyst routes?** An optional bearer token is checked with constant-time comparison; it is stored in browser session storage. A production version should use a proper identity provider, per-user roles, token rotation, and audit controls.
14. **Why are all records marked synthetic?** The project does not connect to banks, brokers, or settlement rails. The scores are a workflow and ML demonstration, not financial advice or real risk assessments.
15. **What would you change before production?** Add managed-service TLS/SASL support for Kafka, robust identity and authorization, secure secret management, database backups, migrations in deploy automation, observability, failure-mode tests, and artifact/version management.

## Short whiteboard prompts

- Draw the request → database transaction/outbox → broker → worker → idempotent persistence flow.
- Explain how a worker crash between publish and database status update can create a duplicate and why the consumer must be idempotent.
- Describe one way you would test a stale worker heartbeat and a broker outage without relying on a live cloud account.
- Explain the difference between a predicted settlement risk and an actual failed settlement.
