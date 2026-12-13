"""Explicitly enabled fixtures for real PostgreSQL and Redpanda integration tests."""

from __future__ import annotations

import os
from dataclasses import dataclass

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker

from settlesense import models  # noqa: F401 - register metadata
from settlesense.database import Base
from settlesense.worker import ensure_topics


@dataclass
class IntegrationServices:
    engine: object
    sessions: sessionmaker


@pytest.fixture(scope="session")
def integration_services() -> IntegrationServices:
    if os.getenv("SETTLESENSE_INTEGRATION") != "1":
        pytest.skip("Set SETTLESENSE_INTEGRATION=1 to use real PostgreSQL and Redpanda")

    database_url = os.getenv("SETTLESENSE_TEST_DATABASE_URL")
    if not database_url:
        pytest.fail("SETTLESENSE_TEST_DATABASE_URL must point to a dedicated test database")
    database_name = make_url(database_url).database or ""
    if not any(token in database_name.lower() for token in ("test", "integration")):
        pytest.fail("Refusing to reset a database without 'test' or 'integration' in its name")

    engine = create_engine(database_url, pool_pre_ping=True)
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    ensure_topics(enabled=True)
    yield IntegrationServices(engine=engine, sessions=sessions)
    Base.metadata.drop_all(engine)
    engine.dispose()
