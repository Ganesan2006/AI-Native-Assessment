"""Application settings loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _normalize_sqlalchemy_url(raw_url: str) -> str:
    if raw_url.startswith("postgresql+psycopg://"):
        return raw_url
    if raw_url.startswith("postgresql://"):
        return raw_url.replace("postgresql://", "postgresql+psycopg://", 1)
    if raw_url.startswith("postgres://"):
        return raw_url.replace("postgres://", "postgresql+psycopg://", 1)
    return raw_url


@dataclass(frozen=True)
class Settings:
    database_url: str
    sqlalchemy_database_url: str
    data_dir: Path
    qdrant_url: str
    qdrant_collection: str
    embedding_model: str
    llm_base_url: str
    llm_api_key: str
    llm_model: str
    llm_reasoning_effort: str
    tool_base_url: str
    tool_api_key: str
    jwt_secret_key: str
    jwt_algorithm: str
    jwt_expire_minutes: int
    logfire_token: str
    logfire_send_to_logfire: str
    logfire_service_name: str
    max_queue_depth: int
    worker_poll_interval: float
    lease_seconds: int
    heartbeat_seconds: float
    call_timeout_seconds: float
    active_deadline_seconds: float
    max_model_calls: int
    max_read_calls: int
    max_rag_calls: int
    max_repairs: int
    max_body_bytes: int

    @property
    def is_fixture_mode(self) -> bool:
        return self.llm_model.strip().lower() == "fixture"


def load_settings() -> Settings:
    raw_db_url = os.environ.get(
        "DATABASE_URL",
        "postgresql://assessment_ai:local-assessment-only@db:5432/assessment_ai",
    )
    return Settings(
        database_url=raw_db_url,
        sqlalchemy_database_url=_normalize_sqlalchemy_url(raw_db_url),
        data_dir=Path(os.environ.get("DATA_DIR", "/assessment-data")),
        qdrant_url=os.environ.get("QDRANT_URL", "http://qdrant:6333").rstrip("/"),
        qdrant_collection=os.environ.get("QDRANT_COLLECTION", "policy_chunks"),
        embedding_model=os.environ.get("EMBEDDING_MODEL", "BAAI/bge-small-en-v1.5"),
        llm_base_url=os.environ.get("LLM_BASE_URL", "http://kit:8091/v1").rstrip("/"),
        llm_api_key=os.environ.get("LLM_API_KEY", "kit-model-token"),
        llm_model=os.environ.get("LLM_MODEL", "fixture"),
        llm_reasoning_effort=os.environ.get("LLM_REASONING_EFFORT", "").strip().lower(),
        tool_base_url=os.environ.get("TOOL_BASE_URL", "http://kit:8091").rstrip("/"),
        tool_api_key=os.environ.get("TOOL_API_KEY", "kit-tool-token"),
        jwt_secret_key=os.environ.get(
            "JWT_SECRET_KEY", "local-assessment-jwt-secret-change-in-production"
        ),
        jwt_algorithm=os.environ.get("JWT_ALGORITHM", "HS256"),
        jwt_expire_minutes=int(os.environ.get("JWT_EXPIRE_MINUTES", "720")),
        logfire_token=os.environ.get("LOGFIRE_TOKEN", ""),
        logfire_send_to_logfire=os.environ.get("LOGFIRE_SEND_TO_LOGFIRE", "if-token-present"),
        logfire_service_name=os.environ.get("LOGFIRE_SERVICE_NAME", "ai-payment-assistant"),
        max_queue_depth=int(os.environ.get("MAX_QUEUE_DEPTH", "250")),
        worker_poll_interval=float(os.environ.get("WORKER_POLL_INTERVAL", "0.2")),
        lease_seconds=int(os.environ.get("LEASE_SECONDS", "10")),
        heartbeat_seconds=float(os.environ.get("HEARTBEAT_SECONDS", "3.0")),
        call_timeout_seconds=min(10.0, float(os.environ.get("CALL_TIMEOUT_SECONDS", "10.0"))),
        active_deadline_seconds=min(60.0, float(os.environ.get("ACTIVE_DEADLINE_SECONDS", "60.0"))),
        max_model_calls=min(6, int(os.environ.get("MAX_MODEL_CALLS", "6"))),
        max_read_calls=min(3, int(os.environ.get("MAX_READ_CALLS", "3"))),
        max_rag_calls=min(3, int(os.environ.get("MAX_RAG_CALLS", "3"))),
        max_repairs=min(1, int(os.environ.get("MAX_REPAIRS", "1"))),
        max_body_bytes=65536,
    )
