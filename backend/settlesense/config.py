"""Environment-backed application settings."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv(
        "DATABASE_URL",
        "postgresql+psycopg://settlesense:change-me@localhost:5432/settlesense",
    )
    kafka_bootstrap_servers: str = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "localhost:19092")
    kafka_consumer_group: str = os.getenv("KAFKA_CONSUMER_GROUP", "settlesense-workers")
    kafka_max_retries: int = int(os.getenv("KAFKA_MAX_RETRIES", "5"))
    kafka_create_topics: bool = os.getenv("KAFKA_CREATE_TOPICS", "true").lower() == "true"
    app_env: str = os.getenv("APP_ENV", "local")
    log_level: str = os.getenv("LOG_LEVEL", "INFO")
    app_access_token: str = os.getenv("APP_ACCESS_TOKEN", "").strip()


settings = Settings()
