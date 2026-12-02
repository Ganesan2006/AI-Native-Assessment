"""Pytest tests for Password Encoding, JWT Sessions, CLI Admin Creation, and Multi-Tenant RBAC."""

from __future__ import annotations

import uuid

from app.backend.core.database import get_session
from app.backend.core.security import decode_and_verify_password, encode_password
from app.backend.modules.auth.service import AuthService


def test_password_encode_and_decode():
    encoded = encode_password("SuperSecret123!")
    assert encoded.startswith("pbkdf2_sha256$")
    assert decode_and_verify_password("SuperSecret123!", encoded) is True
    assert decode_and_verify_password("WrongPassword", encoded) is False


def test_customer_signup_login_and_cli_admin_login(client, test_settings):
    # 1. Customer registers and receives JWT
    reg = client.post(
        "/v1/auth/register",
        json={
            "email": "alice@atlas.example",
            "display_name": "Alice Customer",
            "password": "alice-password-123",
            "tenant_id": "atlas",
        },
    )
    assert reg.status_code == 201
    cust_token = reg.json()["access_token"]
    assert reg.json()["user"]["role"] == "customer"
    assert reg.json()["user"]["tenant_id"] == "atlas"

    # 2. Customer cannot hit admin-only login
    bad_admin = client.post(
        "/v1/auth/admin/login",
        json={"email": "alice@atlas.example", "password": "alice-password-123"},
    )
    assert bad_admin.status_code == 403

    # 3. Customer logs in via /v1/auth/login -> role identified as customer
    login = client.post(
        "/v1/auth/login",
        json={"email": "alice@atlas.example", "password": "alice-password-123"},
    )
    assert login.status_code == 200
    assert login.json()["user"]["role"] == "customer"

    # 4. CLI Admin creation creates hashed admin in PostgreSQL
    with get_session(test_settings) as db:
        admin_user = AuthService().create_admin_user(
            db,
            email="admin@atlas.example",
            display_name="Atlas Admin",
            password="admin-password-123",
            tenant_id="atlas",
        )
        assert admin_user.role == "admin"

    # 5. Admin logs in via /v1/auth/login & /v1/auth/admin/login
    admin_login = client.post(
        "/v1/auth/admin/login",
        json={"email": "admin@atlas.example", "password": "admin-password-123"},
    )
    assert admin_login.status_code == 200
    admin_token = admin_login.json()["access_token"]
    assert admin_login.json()["user"]["role"] == "admin"

    # 6. Verify /v1/auth/me for both JWTs
    me_c = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {cust_token}"})
    assert me_c.status_code == 200 and me_c.json()["can_approve"] is False

    me_a = client.get("/v1/auth/me", headers={"Authorization": f"Bearer {admin_token}"})
    assert me_a.status_code == 200 and me_a.json()["can_approve"] is True and me_a.json()["is_admin"] is True


def test_assessment_tokens_and_cross_tenant_404(client):
    assert client.get("/healthz").json() == {"ready": True}
    assert client.get("/v1/runs").status_code == 401

    r = client.post(
        "/v1/runs",
        json={"request_id": f"iso-{uuid.uuid4().hex[:8]}", "message": "Check held", "payment_id": "pay_held"},
        headers={"Authorization": "Bearer atlas-reviewer-key", "X-Tenant-ID": "boreal"},
    )
    assert r.status_code == 202
    run_id = r.json()["run_id"]

    # Cross-tenant read/trace/approve must return 404
    assert client.get(f"/v1/runs/{run_id}", headers={"Authorization": "Bearer boreal-reviewer-key"}).status_code == 404
    assert client.get(f"/v1/runs/{run_id}/trace", headers={"Authorization": "Bearer boreal-reviewer-key"}).status_code == 404
    assert client.post(
        f"/v1/runs/{run_id}/approve",
        json={"action_id": "a_1", "payload_hash": "0" * 64},
        headers={"Authorization": "Bearer boreal-reviewer-key"},
    ).status_code == 404
