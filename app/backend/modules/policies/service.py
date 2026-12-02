"""Policies service syncing PostgreSQL documents/chunks with Qdrant."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.backend.modules.policies.models import PolicyChunk, PolicyDocument
from app.backend.modules.policies.parser import parse_uploaded_policy_file
from app.backend.modules.policies.rag_qdrant import (
    QdrantMultiTenantRAG,
    chunk_policy_text,
    document_content_hash,
    point_uuid,
)
from app.backend.modules.policies.repository import PolicyRepository


class PolicyService:
    def __init__(
        self,
        repo: PolicyRepository | None = None,
    ) -> None:
        self.repo = repo or PolicyRepository()

    def seed_documents_from_file(
        self,
        db: Session,
        data_dir: Path,
        rag: QdrantMultiTenantRAG,
    ) -> dict[str, Any]:
        docs_file = data_dir / "documents.json"
        if not docs_file.exists():
            raise FileNotFoundError(f"Missing documents file: {docs_file}")
        raw_docs = json.loads(docs_file.read_text(encoding="utf-8"))
        if not isinstance(raw_docs, list):
            raise ValueError("documents.json must be a JSON array")

        desired_keys: set[tuple[str, str, int]] = set()
        now = datetime.now(timezone.utc)
        for item in raw_docs:
            tenant_id = str(item["tenant_id"])
            document_id = str(item["document_id"])
            version = int(item["version"])
            status = str(item["status"])
            authority = str(item["authority"])
            title = str(item["title"])
            content = str(item.get("text", item.get("content", "")))
            chash = document_content_hash({**item, "content": content})
            desired_keys.add((tenant_id, document_id, version))

            existing = db.get(PolicyDocument, (tenant_id, document_id, version))
            if existing is None:
                db.add(
                    PolicyDocument(
                        tenant_id=tenant_id,
                        document_id=document_id,
                        version=version,
                        title=title,
                        authority=authority,
                        status=status,
                        content=content,
                        content_hash=chash,
                        updated_at=now,
                    )
                )
            else:
                existing.title = title
                existing.authority = authority
                existing.status = status
                existing.content = content
                existing.content_hash = chash
                existing.updated_at = now
            db.flush()

            chunks = chunk_policy_text(content)
            self.repo.replace_chunks_for_document(
                db,
                tenant_id=tenant_id,
                document_id=document_id,
                version=version,
                title=title,
                status=status,
                authority=authority,
                chunks=chunks,
            )

        existing_keys = {
            (d.tenant_id, d.document_id, int(d.version))
            for d in db.execute(select(PolicyDocument)).scalars()
        }
        for tid, did, ver in existing_keys - desired_keys:
            db.execute(
                delete(PolicyDocument).where(
                    PolicyDocument.tenant_id == tid,
                    PolicyDocument.document_id == did,
                    PolicyDocument.version == ver,
                )
            )
        db.commit()

        all_chunks = self.repo.list_all_chunks_with_docs(db)
        qdrant_counts = rag.sync_all_chunks(all_chunks)
        return {"documents": len(raw_docs), "qdrant_chunks": qdrant_counts}

    def create_or_update_policy(
        self,
        db: Session,
        *,
        tenant_id: str,
        document_id: str,
        version: int,
        title: str,
        authority: str,
        status: str,
        content: str,
        rag: QdrantMultiTenantRAG,
    ) -> PolicyDocument:
        existing = self.repo.get_document(db, tenant_id, document_id, version)
        chash = document_content_hash(
            {
                "tenant_id": tenant_id,
                "document_id": document_id,
                "version": version,
                "status": status,
                "authority": authority,
                "title": title,
                "content": content,
            }
        )
        now = datetime.now(timezone.utc)
        if existing is None:
            existing = PolicyDocument(
                tenant_id=tenant_id,
                document_id=document_id,
                version=version,
                title=title,
                authority=authority,
                status=status,
                content=content,
                content_hash=chash,
                updated_at=now,
            )
            db.add(existing)
        else:
            existing.title = title
            existing.authority = authority
            existing.status = status
            existing.content = content
            existing.content_hash = chash
            existing.updated_at = now
        db.flush()

        self.repo.replace_chunks_for_document(
            db,
            tenant_id=tenant_id,
            document_id=document_id,
            version=version,
            title=title,
            status=status,
            authority=authority,
            chunks=chunk_policy_text(content),
        )
        db.commit()
        rag.sync_all_chunks(self.repo.list_all_chunks_with_docs(db))
        return existing

    def update_policy_status(
        self,
        db: Session,
        *,
        tenant_id: str,
        document_id: str,
        version: int,
        status: str,
        rag: QdrantMultiTenantRAG,
    ) -> PolicyDocument:
        doc = self.repo.get_document(db, tenant_id, document_id, version)
        if doc is None:
            raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Policy document not found."})
        doc.status = status
        doc.updated_at = datetime.now(timezone.utc)
        self.repo.replace_chunks_for_document(
            db,
            tenant_id=tenant_id,
            document_id=document_id,
            version=version,
            title=doc.title,
            status=doc.status,
            authority=doc.authority,
            chunks=chunk_policy_text(doc.content),
        )
        db.commit()
        rag.sync_all_chunks(self.repo.list_all_chunks_with_docs(db))
        return doc

    def update_policy_document(
        self,
        db: Session,
        *,
        tenant_id: str,
        document_id: str,
        version: int,
        title: str,
        authority: str,
        status: str,
        content: str,
        rag: QdrantMultiTenantRAG,
    ) -> PolicyDocument:
        doc = self.repo.get_document(db, tenant_id, document_id, version)
        if doc is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "not_found", "message": "Policy document not found."},
            )
        return self.create_or_update_policy(
            db,
            tenant_id=tenant_id,
            document_id=document_id,
            version=version,
            title=title,
            authority=authority,
            status=status,
            content=content,
            rag=rag,
        )

    def update_policy_chunk(
        self,
        db: Session,
        *,
        tenant_id: str,
        document_id: str,
        version: int,
        chunk_number: int,
        chunk_text: str,
        rag: QdrantMultiTenantRAG,
    ) -> tuple[PolicyChunk, PolicyDocument]:
        doc = self.repo.get_document(db, tenant_id, document_id, version)
        chunk = self.repo.get_chunk(db, tenant_id, document_id, version, chunk_number)
        if doc is None or chunk is None:
            raise HTTPException(
                status_code=404,
                detail={"code": "not_found", "message": "RAG chunk entry not found."},
            )
        clean_text = chunk_text.strip()
        if not clean_text:
            raise HTTPException(
                status_code=400,
                detail={"code": "invalid_chunk_text", "message": "Chunk text must be non-empty."},
            )
        chunk.chunk_text = clean_text
        db.flush()

        ordered_chunks = self.repo.list_chunks_for_document(db, tenant_id, document_id, version)
        doc.content = "\n\n".join(c.chunk_text for c in ordered_chunks)
        doc.content_hash = document_content_hash(
            {
                "tenant_id": tenant_id,
                "document_id": document_id,
                "version": version,
                "status": doc.status,
                "authority": doc.authority,
                "title": doc.title,
                "content": doc.content,
            }
        )
        doc.updated_at = datetime.now(timezone.utc)
        db.commit()
        rag.sync_all_chunks(self.repo.list_all_chunks_with_docs(db))
        return chunk, doc

    def import_uploaded_policy_file(
        self,
        db: Session,
        *,
        tenant_id: str,
        filename: str,
        raw_bytes: bytes,
        document_id: str | None = None,
        version: int = 1,
        title: str | None = None,
        authority: str = "policy",
        status: str = "active",
        rag: QdrantMultiTenantRAG,
    ) -> list[PolicyDocument]:
        parsed_entries = parse_uploaded_policy_file(
            filename=filename,
            raw_bytes=raw_bytes,
            default_document_id=document_id,
            default_version=version,
            default_title=title,
            default_authority=authority,
            default_status=status,
        )
        saved: list[PolicyDocument] = []
        for entry in parsed_entries:
            doc = self.create_or_update_policy(
                db,
                tenant_id=tenant_id,
                document_id=entry["document_id"],
                version=entry["version"],
                title=entry["title"],
                authority=entry["authority"],
                status=entry["status"],
                content=entry["content"],
                rag=rag,
            )
            saved.append(doc)
        return saved

    def delete_policy_document(
        self,
        db: Session,
        *,
        tenant_id: str,
        document_id: str,
        version: int,
        rag: QdrantMultiTenantRAG,
    ) -> None:
        deleted = self.repo.delete_document(db, tenant_id, document_id, version)
        if not deleted:
            raise HTTPException(
                status_code=404,
                detail={"code": "not_found", "message": "Policy document not found."},
            )
        db.commit()
        rag.sync_all_chunks(self.repo.list_all_chunks_with_docs(db))

    def list_rag_entries(
        self,
        db: Session,
        *,
        tenant_id: str,
        rag: QdrantMultiTenantRAG,
    ) -> dict[str, Any]:
        rows = self.repo.list_chunks_for_tenant(db, tenant_id)
        try:
            qdrant_ids = rag.get_tenant_point_ids(tenant_id)
        except Exception:
            qdrant_ids = set()
        entries: list[dict[str, Any]] = []
        for chunk, doc in rows:
            pid = point_uuid(
                doc.tenant_id, doc.document_id, int(doc.version), int(chunk.chunk_number)
            )
            entries.append(
                {
                    "chunk_id": chunk.chunk_id,
                    "qdrant_point_id": pid,
                    "indexed_in_qdrant": pid in qdrant_ids,
                    "tenant_id": doc.tenant_id,
                    "document_id": doc.document_id,
                    "version": int(doc.version),
                    "chunk_number": int(chunk.chunk_number),
                    "title": doc.title,
                    "authority": doc.authority,
                    "status": doc.status,
                    "chunk_text": chunk.chunk_text,
                }
            )
        return {"entries": entries, "qdrant_point_count": len(qdrant_ids)}
