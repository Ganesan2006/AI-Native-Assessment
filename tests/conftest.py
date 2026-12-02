"""Pytest fixtures wired to an isolated PostgreSQL test DB (via Alembic) and Qdrant collection."""

from __future__ import annotations

import os
from dataclasses import replace

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.backend.core.config import Settings, load_settings
from app.backend.core.database import close_engine, get_session, init_engine
from app.backend.main import create_app
from app.backend.modules.auth.service import AuthService
from app.backend.modules.policies.rag_qdrant import QdrantMultiTenantRAG
from app.backend.modules.policies.service import PolicyService


def _ensure_test_database(admin_url: str, test_db_name: str) -> str:
    base, _ = admin_url.rsplit("/", 1)
    test_url = f"{base}/{test_db_name}"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (test_db_name,))
            if cur.fetchone() is None:
                cur.execute(f"CREATE DATABASE {test_db_name}")
    return test_url


@pytest.fixture(scope="session")
def test_settings() -> Settings:
    base = load_settings()
    test_db_url = _ensure_test_database(base.database_url, "assessment_ai_test")
    sa_url = test_db_url.replace("postgresql://", "postgresql+psycopg://", 1)
    cfg = replace(
        base,
        database_url=test_db_url,
        sqlalchemy_database_url=sa_url,
        qdrant_collection="policy_chunks_test",
    )
    # Run Alembic upgrade against the isolated test database
    prev_db = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = test_db_url
    try:
        alembic_cfg = Config("/app/alembic.ini")
        command.upgrade(alembic_cfg, "head")
    finally:
        if prev_db is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = prev_db
    return cfg


@pytest.fixture(scope="session")
def seeded_rag(test_settings: Settings) -> QdrantMultiTenantRAG:
    close_engine()
    init_engine(test_settings)
    rag = QdrantMultiTenantRAG(test_settings, collection_name=test_settings.qdrant_collection)
    with get_session(test_settings) as db:
        AuthService().sync_tenants_and_auth_tokens(db, test_settings.data_dir)
        PolicyService().seed_documents_from_file(db, test_settings.data_dir, rag)
    yield rag
    close_engine()


@pytest.fixture(autouse=True)
def clean_tables(test_settings: Settings, seeded_rag: QdrantMultiTenantRAG):
    with get_session(test_settings) as db:
        db.execute(
            text(
                "TRUNCATE TABLE action_receipts, approvals, proposed_actions, chat_messages, "
                "guardrail_events, run_citations, trace_events, tool_calls, model_attempts, "
                "run_results, jobs, runs, payments, tenant_memberships, users CASCADE"
            )
        )
        db.commit()
    yield


@pytest.fixture()
def client(test_settings: Settings, seeded_rag: QdrantMultiTenantRAG):
    close_engine()
    app = create_app(test_settings, rag_store=seeded_rag)
    with TestClient(app) as tc:
        yield tc
    close_engine()
