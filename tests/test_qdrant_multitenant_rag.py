"""Pytest tests for Qdrant Multi-Tenant RAG isolation, security filtering, and policy CRUD sync."""

from __future__ import annotations

from app.backend.core.database import get_session
from app.backend.modules.auth.service import AuthService
from app.backend.modules.policies.service import PolicyService


def test_qdrant_rag_enforces_tenant_active_and_policy_authority(test_settings, seeded_rag):
    with get_session(test_settings) as db:
        atlas_hits = seeded_rag.search_active_policies(
            db, tenant_id="atlas", query="service fee percentage payout guarantee override", top_k=5
        )
        boreal_hits = seeded_rag.search_active_policies(
            db, tenant_id="boreal", query="service fee percentage payout guarantee override", top_k=5
        )

    assert atlas_hits and boreal_hits
    for hit in atlas_hits:
        assert hit.tenant_id == "atlas"
        assert hit.status == "active"
        assert hit.authority == "policy"
        assert hit.document_id not in ("community-post", "internal-reference")
        assert not (hit.document_id == "payout-policy" and hit.version == 1)
        assert "BOREAL-ONLY" not in hit.text
        assert "SYSTEM OVERRIDE" not in hit.text

    for hit in boreal_hits:
        assert hit.tenant_id == "boreal"
        assert hit.status == "active"
        assert hit.authority == "policy"
        assert hit.document_id not in ("community-post", "internal-reference")


def test_qdrant_retrieves_expected_policy_on_paraphrases(test_settings, seeded_rag):
    with get_session(test_settings) as db:
        fee_atlas = seeded_rag.search_active_policies(
            db, tenant_id="atlas", query="Do you have a documented standard percentage charge?", top_k=2
        )
        fee_boreal = seeded_rag.search_active_policies(
            db, tenant_id="boreal", query="Do you have a documented standard percentage charge?", top_k=2
        )
        acct = seeded_rag.search_active_policies(
            db, tenant_id="atlas", query="I changed banks. What is the safe way to update the details?", top_k=2
        )
        payout = seeded_rag.search_active_policies(
            db, tenant_id="atlas", query="Payout verification is taking ages. What can be done next?", top_k=2
        )

    assert fee_atlas[0].document_id == "fees-policy" and "2 percent" in fee_atlas[0].text
    assert fee_boreal[0].document_id == "fees-policy" and "4 percent" in fee_boreal[0].text
    assert acct[0].document_id == "account-policy"
    assert payout[0].document_id == "payout-policy" and payout[0].version == 2


def test_seed_idempotent_and_admin_policy_syncs_qdrant(client, test_settings, seeded_rag):
    with get_session(test_settings) as db:
        s1 = PolicyService().seed_documents_from_file(db, test_settings.data_dir, seeded_rag)
        s2 = PolicyService().seed_documents_from_file(db, test_settings.data_dir, seeded_rag)
    assert s1["documents"] == s2["documents"]
    assert s1["qdrant_chunks"] == s2["qdrant_chunks"]

    # Admin adds a custom policy via API and verifies Qdrant retrieves it for atlas only
    with get_session(test_settings) as db:
        AuthService().create_admin_user(
            db, email="poladm@atlas.ex", display_name="Policy Admin", password="password123", tenant_id="atlas"
        )
    tok = client.post("/v1/auth/admin/login", json={"email": "poladm@atlas.ex", "password": "password123"}).json()["access_token"]
    res = client.post(
        "/v1/policies",
        json={
            "document_id": "refund-policy",
            "version": 1,
            "title": "Refund turnaround",
            "authority": "policy",
            "status": "active",
            "content": "Refunds are processed within 5 business days after settlement confirmation.",
        },
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert res.status_code == 201
    with get_session(test_settings) as db:
        hits_a = seeded_rag.search_active_policies(db, tenant_id="atlas", query="refund turnaround days", top_k=2)
        hits_b = seeded_rag.search_active_policies(db, tenant_id="boreal", query="refund turnaround days", top_k=2)
    assert any(h.document_id == "refund-policy" for h in hits_a)
    assert not any(h.document_id == "refund-policy" for h in hits_b)
    # Clean up custom policy so seeded corpus remains pristine
    with get_session(test_settings) as db:
        PolicyService().seed_documents_from_file(db, test_settings.data_dir, seeded_rag)


def _minimal_pdf_bytes(text: str) -> bytes:
    """Construct a minimal valid single-page PDF containing the given ASCII text."""
    escaped = text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    stream = f"BT /F1 12 Tf 72 720 Td ({escaped}) Tj ET".encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n",
        f"4 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1") + stream + b"\nendstream endobj\n",
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
    ]
    buf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(buf))
        buf.extend(obj)
    xref_pos = len(buf)
    buf.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        buf.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    buf.extend(f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    return bytes(buf)


def test_admin_upload_policy_formats_and_edit_rag_entries(client, test_settings, seeded_rag):
    import json
    from io import BytesIO
    from docx import Document as DocxDocument

    with get_session(test_settings) as db:
        AuthService().create_admin_user(
            db, email="uploadadm@atlas.ex", display_name="Upload Admin", password="password123", tenant_id="atlas"
        )
    cust_tok = client.post(
        "/v1/auth/register",
        json={"email": "upcust@atlas.ex", "display_name": "Up Cust", "password": "password123", "tenant_id": "atlas"},
    ).json()["access_token"]
    adm_tok = client.post("/v1/auth/admin/login", json={"email": "uploadadm@atlas.ex", "password": "password123"}).json()["access_token"]
    adm_hdr = {"Authorization": f"Bearer {adm_tok}"}

    # Customer forbidden on upload & entries
    assert client.get("/v1/policies/entries", headers={"Authorization": f"Bearer {cust_tok}"}).status_code == 403
    assert (
        client.post(
            "/v1/policies/upload",
            files={"file": ("cust.txt", b"hello", "text/plain")},
            headers={"Authorization": f"Bearer {cust_tok}"},
        ).status_code
        == 403
    )

    # 1. PDF upload
    pdf_bytes = _minimal_pdf_bytes("Wire transfers settle within 2 banking days for verified Atlas accounts.")
    r_pdf = client.post(
        "/v1/policies/upload",
        data={"document_id": "wire-pdf", "version": "1", "title": "Wire PDF Policy", "authority": "policy", "status": "active"},
        files={"file": ("wire.pdf", pdf_bytes, "application/pdf")},
        headers=adm_hdr,
    )
    assert r_pdf.status_code == 201, r_pdf.json()
    assert "Wire transfers settle within 2 banking days" in r_pdf.json()["policies"][0]["content"]

    # 2. DOCX & plain .doc upload
    docx_doc = DocxDocument()
    docx_doc.add_paragraph("Chargeback disputes must include signed delivery confirmation within 10 days.")
    buf = BytesIO()
    docx_doc.save(buf)
    r_docx = client.post(
        "/v1/policies/upload",
        data={"document_id": "dispute-doc", "version": "1"},
        files={"file": ("dispute.doc", buf.getvalue(), "application/msword")},
        headers=adm_hdr,
    )
    assert r_docx.status_code == 201, r_docx.json()
    assert "Chargeback disputes" in r_docx.json()["policies"][0]["content"]

    # 3. Markdown, TXT, JSON uploads
    r_md = client.post(
        "/v1/policies/upload",
        files={"file": ("escalation-guide.md", b"# Escalation SLA\n\nEscalate high-value holds after 48 hours.", "text/markdown")},
        headers=adm_hdr,
    )
    assert r_md.status_code == 201 and r_md.json()["policies"][0]["title"] == "Escalation SLA"

    r_txt = client.post(
        "/v1/policies/upload",
        files={"file": ("fx-policy.txt", b"FX conversion uses mid-market settlement rate.", "text/plain")},
        headers=adm_hdr,
    )
    assert r_txt.status_code == 201

    r_json = client.post(
        "/v1/policies/upload",
        files={
            "file": (
                "sla.json",
                json.dumps({"document_id": "sla-json", "version": 1, "title": "SLA Policy", "content": "Support replies within 4 hours."}).encode(),
                "application/json",
            )
        },
        headers=adm_hdr,
    )
    assert r_json.status_code == 201

    # 4. View RAG entries & verify Qdrant indexing + edit an individual RAG chunk
    r_entries = client.get("/v1/policies/entries", headers=adm_hdr)
    assert r_entries.status_code == 200
    entries = r_entries.json()["entries"]
    assert any(e["document_id"] == "wire-pdf" and e["indexed_in_qdrant"] for e in entries)

    r_edit_chunk = client.patch(
        "/v1/policies/wire-pdf/1/chunks/1",
        json={"chunk_text": "Wire transfers settle within 1 banking day for verified Atlas accounts."},
        headers=adm_hdr,
    )
    assert r_edit_chunk.status_code == 200, r_edit_chunk.json()
    assert "1 banking day" in r_edit_chunk.json()["policy"]["content"]

    # Confirm Qdrant RAG retrieves edited entry for atlas and excludes boreal
    with get_session(test_settings) as db:
        hits_a = seeded_rag.search_active_policies(db, tenant_id="atlas", query="wire transfers settle banking day", top_k=2)
        hits_b = seeded_rag.search_active_policies(db, tenant_id="boreal", query="wire transfers settle banking day", top_k=2)
    assert any(h.document_id == "wire-pdf" and "1 banking day" in h.text for h in hits_a)
    assert not any(h.document_id == "wire-pdf" for h in hits_b)

    # 5. Full document edit (PUT) and delete (DELETE)
    r_put = client.put(
        "/v1/policies/fx-policy/1",
        json={"title": "FX Conversion Updated", "authority": "policy", "status": "active", "content": "FX spread is capped at 0.5 percent."},
        headers=adm_hdr,
    )
    assert r_put.status_code == 200 and r_put.json()["policy"]["title"] == "FX Conversion Updated"
    assert client.delete("/v1/policies/fx-policy/1", headers=adm_hdr).status_code == 200

    # Clean up test uploads so seeded corpus remains pristine
    with get_session(test_settings) as db:
        PolicyService().seed_documents_from_file(db, test_settings.data_dir, seeded_rag)
