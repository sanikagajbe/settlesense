from dataclasses import replace
from datetime import date

from sqlalchemy import select

from settlesense import api as api_module
from settlesense.event_processing import process_event
from settlesense.models import OutboxEvent, Trade
from settlesense.schemas import EventEnvelope
from settlesense.simulation import generate_simulation


def _process_queued_events(test_session, simulation_id: str) -> None:
    with test_session() as session:
        queued = list(
            session.scalars(
                select(OutboxEvent)
                .join(Trade, OutboxEvent.message["trade_id"].as_string() == Trade.id)
                .where(Trade.simulation_id == simulation_id)
                .order_by(OutboxEvent.id)
            )
        )
        for row in queued:
            row.status = "published"
            envelope = EventEnvelope.model_validate(row.message)
            process_event(session, envelope)
        session.commit()


def test_simulation_is_reproducible_for_same_seed_and_as_of_date() -> None:
    first = generate_simulation(count=8, seed=123, as_of_date=date(2026, 12, 1))
    second = generate_simulation(count=8, seed=123, as_of_date=date(2026, 12, 1))

    first_summary = [
        (
            row["trade"]["id"],
            row["trade"]["scenario"],
            row["trade"]["trade_value"],
            row["outcome"],
        )
        for row in first
    ]
    second_summary = [
        (
            row["trade"]["id"],
            row["trade"]["scenario"],
            row["trade"]["trade_value"],
            row["outcome"],
        )
        for row in second
    ]
    assert first_summary == second_summary
    assert [event.event_id for event in first[0]["events"]] == [
        event.event_id for event in second[0]["events"]
    ]


def test_api_creates_and_lists_synthetic_trades(client) -> None:
    api_client, _ = client
    response = api_client.post(
        "/api/v1/simulations",
        json={"count": 3, "seed": 7, "as_of_date": "2026-12-01"},
    )

    assert response.status_code == 202
    body = response.json()
    assert body["trades_created"] == 3
    assert body["events_queued"] >= 9
    progress = api_client.get(f"/api/v1/simulations/{body['simulation_id']}")
    assert progress.status_code == 200
    assert progress.json()["trades_created"] == 3
    assert progress.json()["events"]["pending"] == body["events_queued"]
    trades = api_client.get("/api/v1/trades").json()
    assert len(trades) == 3
    assert all(trade["status"] == "created" for trade in trades)


def test_out_of_order_events_do_not_replace_newer_trade_status(client) -> None:
    api_client, test_session = client
    created = api_client.post(
        "/api/v1/simulations",
        json={
            "count": 1,
            "seed": 8,
            "scenarios": ["out_of_order"],
            "as_of_date": "2026-12-01",
        },
    ).json()

    _process_queued_events(test_session, created["simulation_id"])
    trade = api_client.get("/api/v1/trades").json()[0]
    expected = generate_simulation(
        count=1,
        seed=8,
        selected_scenarios=["out_of_order"],
        as_of_date=date(2026, 12, 1),
    )[0]["outcome"]
    assert trade["status"] == expected
    assert api_client.get(f"/api/v1/simulations/{created['simulation_id']}").json()["status"] in (
        "completed",
        "attention",
    )
    events = api_client.get(f"/api/v1/trades/{trade['id']}/events").json()
    sequences = [event["sequence_number"] for event in events]
    assert sequences == sorted(sequences)
    assert max(sequences) == len(events)


def test_duplicate_events_are_idempotent_and_exceptions_are_investigable(client) -> None:
    api_client, test_session = client
    created = api_client.post(
        "/api/v1/simulations",
        json={
            "count": 1,
            "seed": 9,
            "scenarios": ["insufficient_cash"],
            "as_of_date": "2026-12-01",
        },
    ).json()
    _process_queued_events(test_session, created["simulation_id"])

    trade = api_client.get("/api/v1/trades").json()[0]
    expected = generate_simulation(
        count=1,
        seed=9,
        selected_scenarios=["insufficient_cash"],
        as_of_date=date(2026, 12, 1),
    )[0]["outcome"]
    assert trade["status"] == expected
    events = api_client.get(f"/api/v1/trades/{trade['id']}/events").json()
    assert len(events) == len({event["event_id"] for event in events})

    exceptions = api_client.get("/api/v1/exceptions").json()
    assert exceptions
    exception_id = exceptions[0]["id"]
    review = api_client.post(
        f"/api/v1/exceptions/{exception_id}/investigations",
        json={"action": "resolved", "note": "Synthetic test resolution"},
    )
    assert review.status_code == 201
    assert review.json()["status"] == "resolved"
    assert api_client.get(f"/api/v1/exceptions/{exception_id}").json()["investigations"]


def test_duplicate_events_are_idempotent(client) -> None:
    api_client, test_session = client
    created = api_client.post(
        "/api/v1/simulations",
        json={
            "count": 1,
            "seed": 11,
            "scenarios": ["duplicate_event"],
            "as_of_date": "2026-12-01",
        },
    ).json()
    _process_queued_events(test_session, created["simulation_id"])

    trade = api_client.get("/api/v1/trades").json()[0]
    events = api_client.get(f"/api/v1/trades/{trade['id']}/events").json()
    expected = generate_simulation(
        count=1,
        seed=11,
        selected_scenarios=["duplicate_event"],
        as_of_date=date(2026, 12, 1),
    )[0]["outcome"]
    assert trade["status"] == expected
    assert len(events) == len({event["event_id"] for event in events})


def test_corrected_instruction_scenario_records_both_versions(client) -> None:
    api_client, test_session = client
    created = api_client.post(
        "/api/v1/simulations",
        json={
            "count": 1,
            "seed": 13,
            "scenarios": ["corrected_instruction"],
            "as_of_date": "2026-12-01",
        },
    ).json()
    _process_queued_events(test_session, created["simulation_id"])

    trade = api_client.get("/api/v1/trades").json()[0]
    generated = generate_simulation(
        count=1,
        seed=13,
        selected_scenarios=["corrected_instruction"],
        as_of_date=date(2026, 12, 1),
    )[0]
    assert trade["status"] == generated["outcome"]
    with test_session() as session:
        versions = session.scalars(
            select(OutboxEvent.message["payload"]["version"].as_integer())
            .where(OutboxEvent.message["trade_id"].as_string() == trade["id"])
            .order_by(OutboxEvent.id)
        ).all()
    assert 1 in versions
    assert (2 in versions) == (generated["outcome"] == "settled")


def test_replay_records_audit_event_without_repeating_business_side_effects(client) -> None:
    api_client, test_session = client
    created = api_client.post(
        "/api/v1/simulations",
        json={
            "count": 1,
            "seed": 17,
            "scenarios": ["insufficient_cash"],
            "as_of_date": "2026-12-01",
        },
    ).json()
    _process_queued_events(test_session, created["simulation_id"])
    trade = api_client.get("/api/v1/trades").json()[0]
    source_event = next(
        event
        for event in api_client.get(f"/api/v1/trades/{trade['id']}/events").json()
        if event["event_type"] == "settlement.exception"
    )
    replay = api_client.post(f"/api/v1/events/{source_event['event_id']}/replay").json()

    with test_session() as session:
        queued = session.scalar(
            select(OutboxEvent).where(OutboxEvent.event_id == replay["event_id"])
        )
        queued.status = "published"
        event = EventEnvelope.model_validate(queued.message)
        assert process_event(session, event)
        session.commit()

    exceptions = api_client.get("/api/v1/exceptions").json()
    assert len(exceptions) == 1
    persisted = api_client.get(f"/api/v1/trades/{trade['id']}/events").json()
    replay_event = next(row for row in persisted if row["event_id"] == replay["event_id"])
    assert replay_event["replay_of"] == source_event["event_id"]


def test_invalid_simulation_request_is_rejected(client) -> None:
    api_client, _ = client
    response = api_client.post("/api/v1/simulations", json={"count": 0})
    assert response.status_code == 422


def test_health_reports_database_and_unstarted_worker(client) -> None:
    api_client, _ = client
    health = api_client.get("/api/v1/health").json()
    assert health["database"] == "ok"
    assert health["worker"] == "not_started"
    assert health["simulation_only"] is True


def test_risk_prediction_history_requires_a_known_trade(client) -> None:
    api_client, _ = client

    response = api_client.get("/api/v1/trades/missing/risk-predictions")

    assert response.status_code == 404


def test_configured_access_token_protects_api_but_not_health(client, monkeypatch) -> None:
    api_client, _ = client
    monkeypatch.setattr(
        api_module, "settings", replace(api_module.settings, app_access_token="local-test-key")
    )

    assert api_client.get("/api/v1/health").status_code == 200
    assert api_client.get("/api/v1/trades").status_code == 401
    assert (
        api_client.get(
            "/api/v1/trades", headers={"Authorization": "Bearer local-test-key"}
        ).status_code
        == 200
    )
