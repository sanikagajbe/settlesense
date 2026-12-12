# SettleSense

**SettleSense** is a portfolio project for simulating post-trade securities settlement and helping operations analysts identify and investigate potential settlement exceptions.

> **Simulation only.** SettleSense uses synthetic data and is a decision-support demonstration. It does not connect to banks, brokers, clearing systems, or payment rails; it does not execute trades or move money; and its risk scores are not real-world financial assessments.

## Why this problem matters

After a securities trade is executed, the parties still need to agree the trade details, prepare matching instructions, and deliver the securities and cash. Missing or inconsistent instructions, unavailable cash or securities, and delayed confirmations can create exceptions that need timely investigation. Shorter settlement cycles leave less time to resolve them. SettleSense models this workflow with synthetic events and makes its assumptions visible.

## Project status

This repository is in **Phase 5: release readiness and deployment planning**. The risk-prediction pipeline is complete for synthetic data. The optional CPU-heavy LoRA fine-tuning pilot is deferred. The five-phase plan and release findings are in [ROADMAP.md](ROADMAP.md) and [docs/PHASE5_RELEASE_READINESS.md](docs/PHASE5_RELEASE_READINESS.md).

## Architecture at a glance

```mermaid
flowchart LR
  Analyst[Analyst] --> Web[React + TypeScript UI]
  Web --> API[FastAPI service]
  API --> DB[(PostgreSQL)]
  API --> Bus[Kafka-compatible event broker]
  Simulator[Synthetic trade simulator] --> Bus
  Bus --> Worker[Event processing worker]
  Worker --> DB
  Worker --> Intelligence[Risk and exception intelligence]
  Intelligence --> DB
  API --> DB
```

Details and lifecycle diagrams are in [ARCHITECTURE.md](ARCHITECTURE.md). Local setup and commands are in [DEVELOPMENT.md](DEVELOPMENT.md).

## Project references

- [Five-phase roadmap](ROADMAP.md)
- [API reference](docs/API_REFERENCE.md) and interactive local [Swagger page](http://127.0.0.1:8000/docs)
- [Data model diagram](docs/ERD.md)
- [Release readiness and known limitations](docs/PHASE5_RELEASE_READINESS.md)
- [Interview preparation notes](docs/INTERVIEW_PREP.md)
- [GitHub publishing guide](docs/GITHUB_PUBLISHING.md)

## Run the website locally

The browser app runs at `http://127.0.0.1:5173` after you start the local data services, API, worker, and frontend. Follow [DEVELOPMENT.md](DEVELOPMENT.md), including its Phase 4 section. The API is at `http://127.0.0.1:8000`; opening that address shows API documentation, not the analyst website.

## What the app includes

- An operations overview with database-wide trade, settlement, risk, and exception summaries.
- A searchable trade book with server-side filters, sorting, and pagination across saved trades.
- Trade detail with lifecycle events, point-in-time risk predictions, timestamps, and SHAP factors when local model artifacts are available.
- An exception queue with evidence, investigation history, and persistent review/resolution actions. Guidance is rule-based; the optional fine-tuned language model experiment was deferred.
- Counterparty profiles with settlement metrics and a synthetic relationship view based on shared instruments and currencies.
- System monitoring for the database, worker heartbeat, event outbox, and local risk model artifacts.
- A simulation lab with selectable synthetic scenarios and reproducible seeds.

The relationship view is a synthetic overlap visualization, not a real exposure network. Monitoring reports configuration and local service state; it does not probe a hosted broker. The UI is a local app today and is not deployed as a public website.

## Repository areas

- `frontend/` — React, TypeScript, Vite, Tailwind CSS, and Recharts.
- `backend/` — Python, FastAPI, Pydantic, SQLAlchemy, and Alembic.
- `simulator/` — reproducible synthetic trade and lifecycle event generation.
- `ml/` — feature engineering, evaluation, prediction, explainability, graph analysis, and exception-language experiments.
- `infrastructure/` — Docker Compose and later deployment configuration.
- `docs/` — research notes and project reference material.

## Financial workflow in brief

Post-trade processing begins after execution. Trade details are allocated and confirmed, settlement instructions are prepared and matched, and then cash and securities are exchanged on the applicable settlement date. A counterparty is another party to the trade, such as the buyer or seller. A settlement instruction carries the details needed to deliver or receive the agreed assets and cash. An exception is an issue requiring attention, such as a mismatch or missing instruction. A failed settlement is a trade that does not complete as expected on its settlement date; it is not automatically the same as a legal default.

T+1 means the next business day after trade date for applicable transactions. For example, the U.S. standard cycle for most covered broker-dealer transactions changed to T+1 on May 28, 2024, subject to exceptions. The project will make settlement calendars and cycle assumptions configurable instead of treating T+1 as universal.

## Source references

- [SEC Investor Bulletin: New T+1 Settlement Cycle](https://www.investor.gov/introduction-investing/general-resources/news-alerts/alerts-bulletins/investor-bulletins/new-t1-settlement-cycle-what-investors-need-know-investor-bulletin)
- [SEC Small Entity Compliance Guide: Shortening the Settlement Cycle](https://www.sec.gov/investment/settlement-cycle-small-entity-compliance-guide-15c6-1-15c6-2-204-2)
- [Swift: Securities post-trade and settlement instructions](https://www.swift.com/sites/default/files/files/uti-marketguidelines_and_implementationsummary_for_settlementofsecuritiestransactions-march2025.pdf)
- [Basel Framework: unsettled transactions and failed trades](https://www.bis.org/committees/bcbs/basel-framework/standard/cre/70/inforce/2019-12-15/published/2019-12-15)

These sources explain selected market practices and rules; they do not make this simulation a compliance tool.
