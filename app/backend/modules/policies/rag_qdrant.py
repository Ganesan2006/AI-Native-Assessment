"""Qdrant multi-tenant vector store with FastEmbed embeddings and PostgreSQL truth verification."""

from __future__ import annotations

import hashlib
import os
import re
import threading
import uuid
from dataclasses import dataclass
from typing import Any

from fastembed import TextEmbedding
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    HnswConfigDiff,
    KeywordIndexParams,
    MatchValue,
    PointStruct,
    VectorParams,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.backend.core.config import Settings
from app.backend.core.observability import trace_info, trace_span
from app.backend.modules.policies.models import PolicyDocument

_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class PolicyChunkHit:
    tenant_id: str
    document_id: str
    version: int
    status: str
    authority: str
    title: str
    text: str
    score: float

    def to_evidence_dict(self) -> dict[str, Any]:
        return {
            "tenant_id": self.tenant_id,
            "document_id": self.document_id,
            "version": self.version,
            "status": self.status,
            "authority": self.authority,
            "title": self.title,
            "text": self.text,
        }


def _tokenize(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def _lexical_overlap(query: str, title: str, text: str) -> float:
    q_tokens = _tokenize(query)
    if not q_tokens:
        return 0.0
    d_tokens = _tokenize(f"{title} {text}")
    if not d_tokens:
        return 0.0
    return len(q_tokens & d_tokens) / len(q_tokens)


def chunk_policy_text(content: str, max_chars: int = 1200) -> list[str]:
    text = content.strip()
    if len(text) <= max_chars:
        return [text]
    chunks: list[str] = []
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    current = ""
    for para in paragraphs:
        if len(para) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            start = 0
            while start < len(para):
                end = min(len(para), start + max_chars)
                if end < len(para):
                    split_at = para.rfind(" ", start, end)
                    if split_at > start + max_chars // 2:
                        end = split_at
                piece = para[start:end].strip()
                if piece:
                    chunks.append(piece)
                start = end
                while start < len(para) and para[start].isspace():
                    start += 1
        elif not current:
            current = para
        elif len(current) + 2 + len(para) <= max_chars:
            current = f"{current}\n\n{para}"
        else:
            chunks.append(current)
            current = para
    if current:
        chunks.append(current)
    return chunks or [text]


def point_uuid(tenant_id: str, document_id: str, version: int, chunk_number: int) -> str:
    key = f"{tenant_id}:{document_id}:v{version}:c{chunk_number}"
    return str(uuid.uuid5(uuid.NAMESPACE_URL, key))


def document_content_hash(doc: dict[str, Any]) -> str:
    text_val = doc.get("content", doc.get("text", ""))
    canonical = (
        f"{doc['tenant_id']}|{doc['document_id']}|{int(doc['version'])}|"
        f"{doc['status']}|{doc['authority']}|{doc['title']}|{text_val}"
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class QdrantMultiTenantRAG:
    """Qdrant vector store enforcing tenant_id payload isolation (is_tenant=True)."""

    def __init__(self, settings: Settings, collection_name: str | None = None) -> None:
        self._settings = settings
        self._collection = collection_name or settings.qdrant_collection
        self._lock = threading.RLock()
        self._client: QdrantClient | None = None
        self._embedder: TextEmbedding | None = None
        self._dim: int | None = None

    def _get_embedder(self) -> TextEmbedding:
        if self._embedder is None:
            cache_dir = os.environ.get("FASTEMBED_CACHE_PATH", "/opt/fastembed-cache")
            self._embedder = TextEmbedding(
                model_name=self._settings.embedding_model,
                cache_dir=cache_dir if os.path.isdir(cache_dir) else None,
            )
        return self._embedder

    def _embed(self, texts: list[str]) -> list[list[float]]:
        embedder = self._get_embedder()
        vecs = [vec.tolist() for vec in embedder.embed(texts)]
        if vecs and self._dim is None:
            self._dim = len(vecs[0])
        return vecs

    def _get_client(self) -> QdrantClient:
        if self._client is None:
            self._client = QdrantClient(url=self._settings.qdrant_url, timeout=10.0)
        return self._client

    def ensure_collection(self) -> None:
        with self._lock:
            client = self._get_client()
            if not client.collection_exists(self._collection):
                if self._dim is None:
                    self._embed(["warmup"])
                assert self._dim is not None
                client.create_collection(
                    collection_name=self._collection,
                    vectors_config=VectorParams(size=self._dim, distance=Distance.COSINE),
                    hnsw_config=HnswConfigDiff(payload_m=16, m=0),
                )
                # Multi-tenant Qdrant payload indexes
                client.create_payload_index(
                    collection_name=self._collection,
                    field_name="tenant_id",
                    field_schema=KeywordIndexParams(type="keyword", is_tenant=True),
                )
                client.create_payload_index(
                    collection_name=self._collection,
                    field_name="status",
                    field_schema="keyword",
                )
                client.create_payload_index(
                    collection_name=self._collection,
                    field_name="authority",
                    field_schema="keyword",
                )

    def sync_all_chunks(self, chunk_rows: list[dict[str, Any]]) -> dict[str, int]:
        """Idempotently replace/upsert all chunks in Qdrant multi-tenant collection."""
        with self._lock:
            client = self._get_client()
            self.ensure_collection()

            desired_ids = {
                point_uuid(
                    str(c["tenant_id"]),
                    str(c["document_id"]),
                    int(c["document_version"]),
                    int(c["chunk_number"]),
                )
                for c in chunk_rows
            }

            # Remove any stale points not present in PostgreSQL policy_chunks
            existing_ids: list[str] = []
            next_offset = None
            while True:
                points, next_offset = client.scroll(
                    collection_name=self._collection,
                    limit=256,
                    offset=next_offset,
                    with_payload=False,
                    with_vectors=False,
                )
                existing_ids.extend(str(p.id) for p in points)
                if next_offset is None:
                    break
            stale_ids = [pid for pid in existing_ids if pid not in desired_ids]
            if stale_ids:
                client.delete(collection_name=self._collection, points_selector=stale_ids)

            counts: dict[str, int] = {}
            if not chunk_rows:
                return counts

            texts_to_embed = [f"{c['title']}\n{c['chunk_text']}" for c in chunk_rows]
            vectors = self._embed(texts_to_embed)

            points: list[PointStruct] = []
            for c, vec in zip(chunk_rows, vectors):
                tid = str(c["tenant_id"])
                counts[tid] = counts.get(tid, 0) + 1
                pid = point_uuid(
                    tid, str(c["document_id"]), int(c["document_version"]), int(c["chunk_number"])
                )
                points.append(
                    PointStruct(
                        id=pid,
                        vector=vec,
                        payload={
                            "tenant_id": tid,
                            "document_id": str(c["document_id"]),
                            "version": int(c["document_version"]),
                            "status": str(c["status"]),
                            "authority": str(c["authority"]),
                            "title": str(c["title"]),
                            "chunk_number": int(c["chunk_number"]),
                            "chunk_text": str(c["chunk_text"]),
                        },
                    )
                )
            client.upsert(collection_name=self._collection, points=points)
            return counts

    def get_tenant_point_ids(self, tenant_id: str) -> set[str]:
        """Return Qdrant point UUIDs currently indexed for the given tenant."""
        with self._lock:
            client = self._get_client()
            if not client.collection_exists(self._collection):
                return set()
            ids: set[str] = set()
            next_offset = None
            tenant_filter = Filter(
                must=[FieldCondition(key="tenant_id", match=MatchValue(value=tenant_id))]
            )
            while True:
                points, next_offset = client.scroll(
                    collection_name=self._collection,
                    scroll_filter=tenant_filter,
                    limit=256,
                    offset=next_offset,
                    with_payload=False,
                    with_vectors=False,
                )
                ids.update(str(p.id) for p in points)
                if next_offset is None:
                    break
            return ids

    def search_active_policies(
        self,
        db: Session,
        *,
        tenant_id: str,
        query: str,
        top_k: int = 3,
    ) -> list[PolicyChunkHit]:
        """Retrieve only active policy documents belonging to authenticated tenant from Qdrant."""
        with trace_span(
            "agent.rag.qdrant_search",
            settings=self._settings,
            tenant_id=tenant_id,
            query=query[:200],
            top_k=top_k,
        ):
            bounded_k = max(1, min(int(top_k), 5))
            query_vec = self._embed([query])[0]

            with self._lock:
                client = self._get_client()
                if not client.collection_exists(self._collection):
                    return []

                tenant_filter = Filter(
                    must=[
                        FieldCondition(key="tenant_id", match=MatchValue(value=tenant_id)),
                        FieldCondition(key="status", match=MatchValue(value="active")),
                        FieldCondition(key="authority", match=MatchValue(value="policy")),
                    ]
                )
                res = client.query_points(
                    collection_name=self._collection,
                    query=query_vec,
                    query_filter=tenant_filter,
                    limit=max(bounded_k * 2, 8),
                    with_payload=True,
                )

            # Defense-in-depth: validate against PostgreSQL active policies for tenant_id
            pg_docs = {
                (d.tenant_id, d.document_id, int(d.version)): d
                for d in db.execute(
                    select(PolicyDocument).where(
                        PolicyDocument.tenant_id == tenant_id,
                        PolicyDocument.status == "active",
                        PolicyDocument.authority == "policy",
                    )
                ).scalars()
            }

            ranked: list[PolicyChunkHit] = []
            seen_docs: set[tuple[str, int]] = set()
            for pt in res.points:
                payload = pt.payload or {}
                if (
                    payload.get("tenant_id") != tenant_id
                    or payload.get("status") != "active"
                    or payload.get("authority") != "policy"
                ):
                    continue
                doc_id = str(payload.get("document_id", ""))
                version = int(payload.get("version", 0))
                if (doc_id, version) in seen_docs:
                    continue
                pg_doc = pg_docs.get((tenant_id, doc_id, version))
                if pg_doc is None:
                    continue
                seen_docs.add((doc_id, version))
                vec_sim = max(0.0, float(pt.score or 0.0))
                lex_sim = _lexical_overlap(query, pg_doc.title, pg_doc.content)
                hybrid_score = round(0.75 * vec_sim + 0.25 * lex_sim, 4)
                ranked.append(
                    PolicyChunkHit(
                        tenant_id=pg_doc.tenant_id,
                        document_id=pg_doc.document_id,
                        version=int(pg_doc.version),
                        status=pg_doc.status,
                        authority=pg_doc.authority,
                        title=pg_doc.title,
                        text=pg_doc.content,
                        score=hybrid_score,
                    )
                )

            ranked.sort(key=lambda h: h.score, reverse=True)
            final_hits = ranked[:bounded_k]
            trace_info(
                "agent.rag.hits",
                settings=self._settings,
                tenant_id=tenant_id,
                hit_count=len(final_hits),
                documents=[
                    {"document_id": h.document_id, "version": h.version, "score": h.score}
                    for h in final_hits
                ],
            )
            return final_hits
