"""Policies PostgreSQL repository."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.backend.modules.policies.models import PolicyChunk, PolicyDocument


class PolicyRepository:
    def list_for_tenant(self, db: Session, tenant_id: str) -> list[PolicyDocument]:
        return list(
            db.execute(
                select(PolicyDocument)
                .where(PolicyDocument.tenant_id == tenant_id)
                .order_by(PolicyDocument.document_id.asc(), PolicyDocument.version.desc())
            ).scalars()
        )

    def get_active_policy_map(
        self, db: Session, tenant_id: str
    ) -> dict[tuple[str, int], dict[str, Any]]:
        rows = db.execute(
            select(PolicyDocument).where(
                PolicyDocument.tenant_id == tenant_id,
                PolicyDocument.status == "active",
                PolicyDocument.authority == "policy",
            )
        ).scalars()
        return {
            (row.document_id, int(row.version)): {
                "tenant_id": row.tenant_id,
                "document_id": row.document_id,
                "version": int(row.version),
                "title": row.title,
                "text": row.content,
            }
            for row in rows
        }

    def get_document(
        self, db: Session, tenant_id: str, document_id: str, version: int
    ) -> PolicyDocument | None:
        return db.get(PolicyDocument, (tenant_id, document_id, version))

    def list_chunks_for_document(
        self, db: Session, tenant_id: str, document_id: str, version: int
    ) -> list[PolicyChunk]:
        return list(
            db.execute(
                select(PolicyChunk)
                .where(
                    PolicyChunk.tenant_id == tenant_id,
                    PolicyChunk.document_id == document_id,
                    PolicyChunk.document_version == version,
                )
                .order_by(PolicyChunk.chunk_number.asc())
            ).scalars()
        )

    def list_chunks_for_tenant(self, db: Session, tenant_id: str) -> list[tuple[PolicyChunk, PolicyDocument]]:
        stmt = (
            select(PolicyChunk, PolicyDocument)
            .join(
                PolicyDocument,
                (PolicyChunk.tenant_id == PolicyDocument.tenant_id)
                & (PolicyChunk.document_id == PolicyDocument.document_id)
                & (PolicyChunk.document_version == PolicyDocument.version),
            )
            .where(PolicyChunk.tenant_id == tenant_id)
            .order_by(
                PolicyChunk.document_id.asc(),
                PolicyChunk.document_version.desc(),
                PolicyChunk.chunk_number.asc(),
            )
        )
        return list(db.execute(stmt).all())

    def get_chunk(
        self,
        db: Session,
        tenant_id: str,
        document_id: str,
        version: int,
        chunk_number: int,
    ) -> PolicyChunk | None:
        return db.execute(
            select(PolicyChunk).where(
                PolicyChunk.tenant_id == tenant_id,
                PolicyChunk.document_id == document_id,
                PolicyChunk.document_version == version,
                PolicyChunk.chunk_number == chunk_number,
            )
        ).scalar_one_or_none()

    def delete_document(
        self, db: Session, tenant_id: str, document_id: str, version: int
    ) -> bool:
        doc = self.get_document(db, tenant_id, document_id, version)
        if doc is None:
            return False
        db.delete(doc)
        db.flush()
        return True

    def replace_chunks_for_document(
        self,
        db: Session,
        *,
        tenant_id: str,
        document_id: str,
        version: int,
        title: str,
        status: str,
        authority: str,
        chunks: list[str],
    ) -> None:
        db.execute(
            delete(PolicyChunk).where(
                PolicyChunk.tenant_id == tenant_id,
                PolicyChunk.document_id == document_id,
                PolicyChunk.document_version == version,
            )
        )
        for idx, text in enumerate(chunks, start=1):
            db.add(
                PolicyChunk(
                    chunk_id=f"{tenant_id}:{document_id}:v{version}:c{idx}",
                    tenant_id=tenant_id,
                    document_id=document_id,
                    document_version=version,
                    chunk_number=idx,
                    chunk_text=text,
                    chunk_metadata={
                        "tenant_id": tenant_id,
                        "document_id": document_id,
                        "version": version,
                        "status": status,
                        "authority": authority,
                        "title": title,
                    },
                )
            )

    def list_all_chunks_with_docs(self, db: Session) -> list[dict[str, Any]]:
        stmt = (
            select(PolicyChunk, PolicyDocument)
            .join(
                PolicyDocument,
                (PolicyChunk.tenant_id == PolicyDocument.tenant_id)
                & (PolicyChunk.document_id == PolicyDocument.document_id)
                & (PolicyChunk.document_version == PolicyDocument.version),
            )
        )
        rows = db.execute(stmt).all()
        return [
            {
                "tenant_id": doc.tenant_id,
                "document_id": doc.document_id,
                "document_version": int(doc.version),
                "status": doc.status,
                "authority": doc.authority,
                "title": doc.title,
                "chunk_number": int(chunk.chunk_number),
                "chunk_text": chunk.chunk_text,
            }
            for chunk, doc in rows
        ]
