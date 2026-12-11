# Backend

The Phase 2 service is implemented in `settlesense/`:

- `api.py` — FastAPI endpoints and OpenAPI documentation.
- `models.py` — SQLAlchemy tables for trades, events, instructions, outcomes, exceptions, investigations, simulations, predictions, outbox records, and worker health.
- `simulation.py` — deterministic synthetic trade and lifecycle generation.
- `event_processing.py` — idempotent event persistence and sequence-aware trade status updates.
- `worker.py` — transactional outbox publisher, Kafka consumer, retry/dead-letter handling, and worker heartbeat.
- `migrations/` — Alembic environment and initial schema revision.

The simulator creates the trade and outbox rows in one PostgreSQL transaction. The worker publishes the outbox messages to separate Kafka-compatible topics. Events are processed at least once: an event ID is the idempotency key, and a sequence number prevents a late event from overwriting newer trade state. Replays are recorded with `replay_of` metadata but do not repeat their business side effects. A broker/database transaction is not claimed to be exactly once.

All generated trades and exceptions are synthetic. The weekday settlement calendar omits market holidays; the default cycle is a configurable demonstration assumption, not market advice or a compliance rule.
