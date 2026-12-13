from datetime import datetime, timezone
from uuid import uuid4

import pytest

from settlesense import dead_letters
from settlesense.dead_letters import _validated_original
from settlesense.schemas import EventEnvelope
from settlesense.topics import LIFECYCLE_TOPIC


def _event(event_type: str = "trade.execution", payload: dict | None = None) -> dict:
    return EventEnvelope(
        event_id=uuid4(),
        trade_id=uuid4(),
        event_type=event_type,
        sequence_number=1,
        occurred_at=datetime.now(timezone.utc),
        correlation_id=uuid4(),
        payload=payload or {},
    ).model_dump(mode="json")


def test_dead_letter_replay_preserves_original_event_id_and_topic() -> None:
    original = _event("settlement.instructions", {"version": 2, "matched": True})

    envelope, topic = _validated_original(
        {"original": original, "source": {"topic": "settlement.instructions"}}
    )

    assert str(envelope.event_id) == original["event_id"]
    assert topic == "settlement.instructions"


def test_new_dead_letter_replay_routes_to_shared_lifecycle_topic() -> None:
    envelope, topic = _validated_original({"original": _event("trade.execution")})

    assert envelope.event_type == "trade.execution"
    assert topic == LIFECYCLE_TOPIC


def test_dead_letter_replay_rejects_malformed_version() -> None:
    original = _event("settlement.instructions")
    original["payload"]["version"] = None

    with pytest.raises(ValueError, match="still invalid"):
        _validated_original({"original": original, "source": {"topic": "settlement.instructions"}})


def test_dead_letter_replay_rejects_source_topic_mismatch() -> None:
    with pytest.raises(ValueError, match="does not match"):
        _validated_original(
            {"original": _event("trade.execution"), "source": {"topic": "risk.alerts"}}
        )


def test_replay_redrives_same_event_id_to_validated_topic(monkeypatch) -> None:
    original = _event("trade.execution")
    monkeypatch.setattr(
        dead_letters,
        "read_dead_letter_at",
        lambda partition, offset: {
            "original": original,
            "source": {"topic": "trade.execution"},
        },
    )
    sends = []

    class ProducerStub:
        def close(self):
            pass

    monkeypatch.setattr(dead_letters, "create_producer", ProducerStub)
    monkeypatch.setattr(
        dead_letters,
        "send",
        lambda producer, topic, key, value: sends.append((topic, key, value)),
    )

    result = dead_letters.replay_dead_letter(0, 12)
    assert result == {"event_id": original["event_id"], "topic": "trade.execution"}
    assert sends[0][0:2] == ("trade.execution", original["trade_id"])
    assert sends[0][2]["event_id"] == original["event_id"]
