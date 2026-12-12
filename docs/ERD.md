# Database Entity Relationship Diagram

The diagram shows the SQLAlchemy persistence model and its foreign-key relationships. Event and investigation records are retained as history; status fields on trades and exceptions are current summaries.

```mermaid
erDiagram
    SIMULATIONS ||--o{ TRADES : generates
    COUNTERPARTIES ||--o{ TRADES : participates_in
    TRADES ||--o{ SETTLEMENT_INSTRUCTIONS : has_versions
    TRADES ||--o{ TRADE_EVENTS : records
    TRADES ||--o{ SETTLEMENT_OUTCOMES : resolves_as
    TRADES ||--o{ RISK_PREDICTIONS : receives
    TRADES ||--o{ EXCEPTIONS : raises
    TRADE_EVENTS ||--o| EXCEPTIONS : source_event
    EXCEPTIONS ||--o{ INVESTIGATION_RECORDS : audited_by

    SIMULATIONS {
        string id PK
        int seed
        int requested_count
        date as_of_date
        string status
        datetime created_at
    }
    COUNTERPARTIES {
        string id PK
        string name
        string region
    }
    TRADES {
        string id PK
        string simulation_id FK
        string counterparty_id FK
        string instrument_type
        decimal trade_value
        string currency
        string side
        datetime executed_at
        date expected_settlement_date
        string status
        string scenario
    }
    SETTLEMENT_INSTRUCTIONS {
        int id PK
        string trade_id FK
        int version
        string securities_account
        string cash_account
        bool matched
    }
    TRADE_EVENTS {
        string event_id PK
        string trade_id FK
        string event_type
        int sequence_number
        datetime occurred_at
        datetime received_at
        json payload
        string replay_of
    }
    SETTLEMENT_OUTCOMES {
        int id PK
        string trade_id FK
        string outcome
        string reason_code
        datetime recorded_at
    }
    RISK_PREDICTIONS {
        string id PK
        string trade_id FK
        string prediction_stage
        decimal probability
        string model_version
        json explanation
        datetime predicted_at
    }
    EXCEPTIONS {
        string id PK
        string trade_id FK
        string source_event_id FK
        string category
        string status
        json evidence
        datetime created_at
    }
    INVESTIGATION_RECORDS {
        int id PK
        string exception_id FK
        string action
        string actor
        string note
        datetime created_at
    }
    OUTBOX_EVENTS {
        int id PK
        string event_id
        string topic
        string status
        int attempts
        datetime next_attempt_at
        datetime published_at
    }
    WORKER_HEALTH {
        string worker_name PK
        string status
        datetime last_heartbeat
        int processed_events
        string last_error
    }
```

`OUTBOX_EVENTS` and `WORKER_HEALTH` are infrastructure tables and are not connected to a business entity through a foreign key. The outbox stores a JSON event envelope until it is published; the worker-health row stores a heartbeat and processing summary.
