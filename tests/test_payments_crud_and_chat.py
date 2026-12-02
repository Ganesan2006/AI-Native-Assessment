"""Pytest tests for Admin Payment CRUD, Customer Chat, and Read-Only Admin Conversation Viewer."""

from __future__ import annotations

from app.backend.core.database import get_session
from app.backend.modules.auth.service import AuthService


def _setup_users(client, test_settings):
    with get_session(test_settings) as db:
        AuthService().create_admin_user(
            db, email="adm@atlas.ex", display_name="Atlas Admin", password="password123", tenant_id="atlas"
        )
        AuthService().create_admin_user(
            db, email="adm@boreal.ex", display_name="Boreal Admin", password="password123", tenant_id="boreal"
        )
    adm_atlas = client.post("/v1/auth/admin/login", json={"email": "adm@atlas.ex", "password": "password123"}).json()["access_token"]
    adm_boreal = client.post("/v1/auth/admin/login", json={"email": "adm@boreal.ex", "password": "password123"}).json()["access_token"]

    c1 = client.post(
        "/v1/auth/register",
        json={"email": "bob@atlas.ex", "display_name": "Bob Logistics", "password": "password123", "tenant_id": "atlas"},
    ).json()
    c2 = client.post(
        "/v1/auth/register",
        json={"email": "carol@atlas.ex", "display_name": "Carol Staffing", "password": "password123", "tenant_id": "atlas"},
    ).json()
    return adm_atlas, adm_boreal, c1, c2


def test_admin_payment_crud_and_tenant_isolation(client, test_settings):
    adm_atlas, adm_boreal, c1, c2 = _setup_users(client, test_settings)

    # Customer cannot create payment (403)
    forbidden = client.post(
        "/v1/payments",
        json={
            "customer_user_id": c1["user"]["user_id"],
            "purpose": "Logistic",
            "for_who_user_id": c2["user"]["user_id"],
            "description": "Unauthorized attempt",
            "status": "initialised",
        },
        headers={"Authorization": f"Bearer {c1['access_token']}"},
    )
    assert forbidden.status_code == 403

    # Admin creates payment with all required fields
    created = client.post(
        "/v1/payments",
        json={
            "payment_id": "pay_log_001",
            "customer_user_id": c1["user"]["user_id"],
            "purpose": "Logistic",
            "for_who_user_id": c2["user"]["user_id"],
            "description": "Freight verification pending customs check.",
            "status": "held",
        },
        headers={"Authorization": f"Bearer {adm_atlas}"},
    )
    assert created.status_code == 201
    p = created.json()["payment"]
    assert p["payment_id"] == "pay_log_001"
    assert p["purpose"] == "Logistic"
    assert p["status"] == "held"

    # Customer sees only their own payment
    cust_list = client.get("/v1/payments", headers={"Authorization": f"Bearer {c1['access_token']}"})
    assert cust_list.status_code == 200
    assert len(cust_list.json()["payments"]) == 1

    # Boreal admin sees 0 atlas payments and gets 404 on update/delete
    boreal_list = client.get("/v1/payments", headers={"Authorization": f"Bearer {adm_boreal}"})
    assert boreal_list.status_code == 200 and boreal_list.json()["payments"] == []
    assert client.put(
        "/v1/payments/pay_log_001",
        json={"status": "succeeded"},
        headers={"Authorization": f"Bearer {adm_boreal}"},
    ).status_code == 404

    # Atlas admin updates status across lifecycle (held -> queued -> running -> succeeded)
    for st in ("queued", "running", "succeeded", "result"):
        upd = client.put(
            "/v1/payments/pay_log_001",
            json={"status": st, "description": f"Moved to {st}"},
            headers={"Authorization": f"Bearer {adm_atlas}"},
        )
        assert upd.status_code == 200
        assert upd.json()["payment"]["status"] == st

    # Atlas admin deletes payment
    deleted = client.delete("/v1/payments/pay_log_001", headers={"Authorization": f"Bearer {adm_atlas}"})
    assert deleted.status_code == 200


def test_customer_chat_and_admin_readonly_viewer(client, test_settings):
    adm_atlas, adm_boreal, c1, c2 = _setup_users(client, test_settings)

    # Customer c1 starts chat
    chat_resp = client.post(
        "/v1/chat/messages",
        json={"message": "What service fee applies?"},
        headers={"Authorization": f"Bearer {c1['access_token']}"},
    )
    assert chat_resp.status_code == 202

    # Customer c2 cannot read c1's chat history (403)
    assert client.get(
        f"/v1/chat/history?user_id={c1['user']['user_id']}",
        headers={"Authorization": f"Bearer {c2['access_token']}"},
    ).status_code == 403

    # Atlas admin lists customers for dropdown and views c1's conversation read-only
    custs = client.get("/v1/chat/customers", headers={"Authorization": f"Bearer {adm_atlas}"})
    assert custs.status_code == 200
    assert any(u["user_id"] == c1["user"]["user_id"] for u in custs.json()["customers"])

    hist = client.get(
        f"/v1/chat/history?user_id={c1['user']['user_id']}",
        headers={"Authorization": f"Bearer {adm_atlas}"},
    )
    assert hist.status_code == 200
    assert hist.json()["read_only"] is True
    assert len(hist.json()["messages"]) == 1
    assert hist.json()["messages"][0]["sender_role"] == "customer"

    # Boreal admin gets 404 when trying to view Atlas customer's chat
    assert client.get(
        f"/v1/chat/history?user_id={c1['user']['user_id']}",
        headers={"Authorization": f"Bearer {adm_boreal}"},
    ).status_code == 404
