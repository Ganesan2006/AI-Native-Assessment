"""Policies FastAPI router for Admin policy management."""

from __future__ import annotations

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse

from app.backend.core.config import Settings
from app.backend.core.database import get_session
from app.backend.core.security import authenticate_bearer_header
from app.backend.modules.policies.rag_qdrant import QdrantMultiTenantRAG, point_uuid
from app.backend.modules.policies.schemas import (
    PolicyChunkUpdateRequest,
    PolicyCreateRequest,
    PolicyStatusUpdateRequest,
    PolicyUpdateRequest,
)
from app.backend.modules.policies.service import PolicyService


def build_policies_router(settings: Settings, rag: QdrantMultiTenantRAG) -> APIRouter:
    router = APIRouter(prefix="/v1/policies", tags=["policies"])
    svc = PolicyService()

    def _serialize(doc, chunks=None, qdrant_ids: set[str] | None = None) -> dict:
        chunk_items = []
        if chunks is not None:
            for c in chunks:
                pid = point_uuid(doc.tenant_id, doc.document_id, int(doc.version), int(c.chunk_number))
                chunk_items.append(
                    {
                        "chunk_id": c.chunk_id,
                        "chunk_number": int(c.chunk_number),
                        "chunk_text": c.chunk_text,
                        "qdrant_point_id": pid,
                        "indexed_in_qdrant": (pid in qdrant_ids) if qdrant_ids is not None else True,
                    }
                )
        return {
            "tenant_id": doc.tenant_id,
            "document_id": doc.document_id,
            "version": int(doc.version),
            "title": doc.title,
            "authority": doc.authority,
            "status": doc.status,
            "content": doc.content,
            "chunk_count": len(chunk_items) if chunks is not None else None,
            "chunks": chunk_items,
        }

    def _http_err(exc: HTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, dict) else {"code": "error", "message": str(exc.detail)}
        return JSONResponse(status_code=exc.status_code, content={"error": detail})

    @router.get("")
    def list_policies(request: Request) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if not principal.can_approve:
                return JSONResponse(status_code=403, content={"error": {"code": "forbidden", "message": "Admin role required."}})
            docs = svc.repo.list_for_tenant(db, principal.tenant_id)
            chunk_rows = svc.repo.list_chunks_for_tenant(db, principal.tenant_id)
            chunks_by_doc: dict[tuple[str, int], list] = {}
            for ch, doc in chunk_rows:
                chunks_by_doc.setdefault((doc.document_id, int(doc.version)), []).append(ch)
            try:
                qdrant_ids = rag.get_tenant_point_ids(principal.tenant_id)
            except Exception:
                qdrant_ids = set()
            return JSONResponse(
                status_code=200,
                content={
                    "tenant_id": principal.tenant_id,
                    "qdrant_point_count": len(qdrant_ids),
                    "policies": [
                        _serialize(
                            d,
                            chunks=chunks_by_doc.get((d.document_id, int(d.version)), []),
                            qdrant_ids=qdrant_ids,
                        )
                        for d in docs
                    ],
                },
            )

    @router.get("/entries")
    def list_rag_entries(request: Request) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if not principal.can_approve:
                return JSONResponse(status_code=403, content={"error": {"code": "forbidden", "message": "Admin role required."}})
            data = svc.list_rag_entries(db, tenant_id=principal.tenant_id, rag=rag)
            return JSONResponse(status_code=200, content={"tenant_id": principal.tenant_id, **data})

    @router.post("/upload")
    async def upload_policy_file(
        request: Request,
        file: UploadFile = File(...),
        document_id: str | None = Form(default=None),
        version: int = Form(default=1),
        title: str | None = Form(default=None),
        authority: str = Form(default="policy"),
        status: str = Form(default="active"),
    ) -> JSONResponse:
        raw_bytes = await file.read()
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if not principal.can_approve:
                return JSONResponse(status_code=403, content={"error": {"code": "forbidden", "message": "Admin role required."}})
            try:
                saved = svc.import_uploaded_policy_file(
                    db,
                    tenant_id=principal.tenant_id,
                    filename=file.filename or "policy.txt",
                    raw_bytes=raw_bytes,
                    document_id=document_id,
                    version=version,
                    title=title,
                    authority=authority,
                    status=status,
                    rag=rag,
                )
            except HTTPException as exc:
                return _http_err(exc)
            return JSONResponse(
                status_code=201,
                content={
                    "uploaded_count": len(saved),
                    "policies": [
                        _serialize(
                            d,
                            chunks=svc.repo.list_chunks_for_document(
                                db, principal.tenant_id, d.document_id, int(d.version)
                            ),
                        )
                        for d in saved
                    ],
                },
            )

    @router.post("")
    def create_policy(payload: PolicyCreateRequest, request: Request) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if not principal.can_approve:
                return JSONResponse(status_code=403, content={"error": {"code": "forbidden", "message": "Admin role required."}})
            doc = svc.create_or_update_policy(
                db,
                tenant_id=principal.tenant_id,
                document_id=payload.document_id,
                version=payload.version,
                title=payload.title,
                authority=payload.authority,
                status=payload.status,
                content=payload.content,
                rag=rag,
            )
            chunks = svc.repo.list_chunks_for_document(
                db, principal.tenant_id, doc.document_id, int(doc.version)
            )
            return JSONResponse(status_code=201, content={"policy": _serialize(doc, chunks=chunks)})

    @router.put("/{document_id}/{version}")
    def edit_policy(
        document_id: str,
        version: int,
        payload: PolicyUpdateRequest,
        request: Request,
    ) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if not principal.can_approve:
                return JSONResponse(status_code=403, content={"error": {"code": "forbidden", "message": "Admin role required."}})
            try:
                doc = svc.update_policy_document(
                    db,
                    tenant_id=principal.tenant_id,
                    document_id=document_id,
                    version=version,
                    title=payload.title,
                    authority=payload.authority,
                    status=payload.status,
                    content=payload.content,
                    rag=rag,
                )
            except HTTPException as exc:
                return _http_err(exc)
            chunks = svc.repo.list_chunks_for_document(
                db, principal.tenant_id, doc.document_id, int(doc.version)
            )
            return JSONResponse(status_code=200, content={"policy": _serialize(doc, chunks=chunks)})

    @router.patch("/{document_id}/{version}")
    def update_policy_status(
        document_id: str,
        version: int,
        payload: PolicyStatusUpdateRequest,
        request: Request,
    ) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if not principal.can_approve:
                return JSONResponse(status_code=403, content={"error": {"code": "forbidden", "message": "Admin role required."}})
            try:
                doc = svc.update_policy_status(
                    db,
                    tenant_id=principal.tenant_id,
                    document_id=document_id,
                    version=version,
                    status=payload.status,
                    rag=rag,
                )
            except HTTPException as exc:
                return _http_err(exc)
            chunks = svc.repo.list_chunks_for_document(
                db, principal.tenant_id, doc.document_id, int(doc.version)
            )
            return JSONResponse(status_code=200, content={"policy": _serialize(doc, chunks=chunks)})

    @router.patch("/{document_id}/{version}/chunks/{chunk_number}")
    def edit_policy_chunk(
        document_id: str,
        version: int,
        chunk_number: int,
        payload: PolicyChunkUpdateRequest,
        request: Request,
    ) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if not principal.can_approve:
                return JSONResponse(status_code=403, content={"error": {"code": "forbidden", "message": "Admin role required."}})
            try:
                chunk, doc = svc.update_policy_chunk(
                    db,
                    tenant_id=principal.tenant_id,
                    document_id=document_id,
                    version=version,
                    chunk_number=chunk_number,
                    chunk_text=payload.chunk_text,
                    rag=rag,
                )
            except HTTPException as exc:
                return _http_err(exc)
            chunks = svc.repo.list_chunks_for_document(
                db, principal.tenant_id, doc.document_id, int(doc.version)
            )
            return JSONResponse(
                status_code=200,
                content={
                    "chunk": {
                        "chunk_id": chunk.chunk_id,
                        "chunk_number": int(chunk.chunk_number),
                        "chunk_text": chunk.chunk_text,
                        "qdrant_point_id": point_uuid(
                            doc.tenant_id, doc.document_id, int(doc.version), int(chunk.chunk_number)
                        ),
                    },
                    "policy": _serialize(doc, chunks=chunks),
                },
            )

    @router.delete("/{document_id}/{version}")
    def delete_policy(
        document_id: str,
        version: int,
        request: Request,
    ) -> JSONResponse:
        with get_session(settings) as db:
            principal = authenticate_bearer_header(
                db, request.headers.get("Authorization"), settings
            )
            if principal is None:
                return JSONResponse(status_code=401, content={"error": {"code": "unauthorized", "message": "Invalid token."}})
            if not principal.can_approve:
                return JSONResponse(status_code=403, content={"error": {"code": "forbidden", "message": "Admin role required."}})
            try:
                svc.delete_policy_document(
                    db,
                    tenant_id=principal.tenant_id,
                    document_id=document_id,
                    version=version,
                    rag=rag,
                )
            except HTTPException as exc:
                return _http_err(exc)
            return JSONResponse(status_code=200, content={"deleted": True, "document_id": document_id, "version": version})

    return router
