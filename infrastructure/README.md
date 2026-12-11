# Infrastructure

`docker-compose.yml` provides local PostgreSQL and Redpanda services. Start them from the repository root with:

```powershell
docker compose -f infrastructure/docker-compose.yml up -d
```

The Compose credentials are local placeholders. The external Kafka listener is `localhost:19092`; PostgreSQL listens on `localhost:5432`. This single-node Redpanda setup is for local development, not production. Production provider selection remains deferred to Phase 5 after current pricing and availability checks.
