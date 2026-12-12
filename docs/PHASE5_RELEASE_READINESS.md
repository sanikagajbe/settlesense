# Phase 5: Release Readiness

**Checked:** December 12, 2026
**Project scope:** synthetic portfolio demonstration; not a production financial service.

**Release route selected:** GitHub only; no hosting or cloud deployment.

## Checks completed

- Ruff lint: passed.
- Ruff format check: passed (40 files already formatted).
- Frontend production build: passed after the final UI changes. Vite generated a 276.93 kB JavaScript entry chunk (84.08 kB gzip) and a 463.07 kB charts chunk (133.04 kB gzip).
- Ruff lint and formatting checks: passed after the final backend changes (46 Python files checked).
- Synthetic generation benchmark: 1,000 trades and 4,290 events in 0.113 seconds (about 8,812 trades/second) on the current Windows host. This measures in-memory generation only; it does not measure database writes, Kafka throughput, or hosted latency.
- Secret hygiene: the local `.env` exists and is ignored by Git; a scan of project source files found no common cloud/API private-key patterns.
- Prior user-run integration verification: Docker PostgreSQL and Redpanda reported healthy; one 25-trade run persisted all 110 expected events and completed.

## Test-run limitation

The user's prior local run reported 23 passing tests. This checkout adds tests for release summary and full-dataset trade paging endpoints. This execution environment previously could not complete the `TestClient`-based API tests: Starlette blocked while creating an asyncio socket pair on Windows, before the affected test started. Re-run `python -m pytest` in the project's activated `.venv` on the user's normal Windows terminal before publishing.

## Hosting choices and indicative costs

Prices below are USD, excluding applicable taxes. They are current as checked on December 11, 2026; provider pricing and limits can change.

| Component | Suggested option | Current public price / limit | Notes |
| --- | --- | --- | --- |
| Frontend | Vercel Hobby or Render static site | Vercel Hobby $0/month; Render static sites can be free | Vercel's Hobby terms restrict use to personal, non-commercial use. Render free web/database instances have limitations and are explicitly not for production. |
| API | Render small paid web service | $7/month for 0.5 CPU / 512 MB | A sleeping free web service is suitable for preview only. |
| Worker | Render small paid background worker | $7/month for 0.5 CPU / 512 MB | Must remain online to drain the outbox and process events. |
| PostgreSQL | Render managed PostgreSQL or Neon | Render starts at $6/month plus storage; Neon Free currently includes 1 GB and 100 CU-hours per project/month | Neon can reduce a low-usage demo bill but is a free-tier service with usage limits. |
| Kafka-compatible broker | Redpanda Cloud Serverless | Usage-based; no reliable single monthly total without region and workload | Billed by uptime, data ingress/egress, storage, and partitions; region affects rates. |

**Indicative always-on paid Render baseline:** $20/month for API ($7), worker ($7), and the smallest listed PostgreSQL plan ($6), plus database storage, outbound bandwidth beyond included workspace amounts, and Redpanda Cloud usage. A free static frontend is available. Choosing Neon Free instead of Render Postgres can lower that baseline to $14/month while within Neon limits. This is a cost estimate, not a bill quote.

References: [Render pricing](https://render.com/pricing), [Render free service limitations](https://render.com/docs/free), [Neon Free plan limits](https://neon.com/blog/neon-free-plan-1-gb-per-project), [Redpanda Cloud billing](https://docs.redpanda.com/cloud-data-platform/billing/billing/), [Vercel pricing](https://vercel.com/pricing), and [Vercel terms](https://vercel.com/legal/terms).

## Current deployment blockers

- There is no backend Dockerfile, deployment blueprint, or static-host configuration yet.
- The existing Compose file is local development infrastructure: it uses the placeholder PostgreSQL password `change-me`, exposes local ports, and runs a single-node Redpanda dev container.
- Kafka producer, admin client, and consumer currently use unauthenticated PLAINTEXT connections. Managed Redpanda requires configuring secure broker authentication before connecting the hosted services.
- Hosted setup needs a strong `APP_ACCESS_TOKEN`, the deployed frontend origin in `FRONTEND_ORIGIN`, and the managed PostgreSQL and Kafka connection settings in each backend service's secret environment.
- The initial repository commit (`b75e01a`) is pushed to `origin/main`. `.env` is ignored by Git; the local secret scan found no common cloud/API private-key patterns in source files.

The user selected GitHub-only release. The project remains local-only as a running application; pushing source to GitHub does not host the frontend or backend.

## Recommended route for a portfolio demo

Use a free static frontend, a small paid API and worker, a managed PostgreSQL instance, and Redpanda Cloud Serverless. The current Render small-service baseline is about $20/month plus broker usage and variable storage/bandwidth. Neon Free can reduce the database part for a low-volume demo. Avoid Render's free API/database for a shareable deployment because the service sleeps and its free database expires after 30 days.

Before any public release: add and verify Docker/deploy configuration; add managed Kafka TLS/SASL settings; rerun the full test suite on the user's Windows setup; generate a strong access token; make the GitHub repository private or public by explicit choice; and review the precise provider account, region, spending limits, and resulting public URL. Publishing and deployment require the user's final approval.
