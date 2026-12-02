"""Multi-format payment policy file parser (.pdf, .doc, .docx, .md, .txt, .json)."""

from __future__ import annotations

import json
import re
import subprocess
from io import BytesIO
from pathlib import Path
from typing import Any

from docx import Document as DocxDocument
from fastapi import HTTPException
from pypdf import PdfReader

ALLOWED_POLICY_EXTENSIONS = {".pdf", ".doc", ".docx", ".md", ".txt", ".json"}
MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_POLICY_CHARS = 200_000


def slugify_document_id(raw: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9_-]+", "-", raw.strip()).strip("-_")
    return (cleaned or "uploaded-policy")[:128]


def _extract_pdf_text(raw_bytes: bytes) -> str:
    reader = PdfReader(BytesIO(raw_bytes))
    pages = [((page.extract_text() or "").strip()) for page in reader.pages]
    return "\n\n".join(p for p in pages if p).strip()


def _extract_docx_text(raw_bytes: bytes) -> str:
    doc = DocxDocument(BytesIO(raw_bytes))
    parts: list[str] = []
    for para in doc.paragraphs:
        txt = para.text.strip()
        if txt:
            parts.append(txt)
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                parts.append(" | ".join(cells))
    return "\n\n".join(parts).strip()


def _extract_legacy_ole_doc_text(raw_bytes: bytes) -> str:
    # Prefer antiword inside Docker container for Word 97-2003 binary .doc files.
    try:
        proc = subprocess.run(
            ["antiword", "-"],
            input=raw_bytes,
            capture_output=True,
            timeout=10,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.decode("utf-8", errors="replace").strip()
    except FileNotFoundError:
        pass
    except Exception:
        pass

    # Pure-Python fallback for UTF-16LE / ASCII runs inside binary .doc files.
    utf16_runs = re.findall(rb"(?:[\x20-\x7e\r\n\t]\x00){8,}", raw_bytes)
    if utf16_runs:
        text = "\n".join(r.decode("utf-16-le", errors="ignore").strip() for r in utf16_runs)
        if text.strip():
            return text.strip()
    ascii_runs = re.findall(rb"[\x20-\x7e\r\n\t]{12,}", raw_bytes)
    return "\n".join(r.decode("ascii", errors="ignore").strip() for r in ascii_runs).strip()


def _strip_rtf(raw_text: str) -> str:
    no_groups = re.sub(r"\\'[0-9a-fA-F]{2}", "", raw_text)
    no_ctrl = re.sub(r"\\[a-zA-Z]+-?\d* ?", " ", no_groups)
    no_braces = re.sub(r"[{}]", "", no_ctrl)
    return re.sub(r"\s+\n", "\n", no_braces).strip()


def _extract_doc_text(raw_bytes: bytes) -> str:
    if raw_bytes.startswith(b"PK\x03\x04"):
        return _extract_docx_text(raw_bytes)
    if raw_bytes.startswith(b"\xd0\xcf\x11\xe0"):
        return _extract_legacy_ole_doc_text(raw_bytes)
    text = raw_bytes.decode("utf-8", errors="replace").strip()
    if text.lstrip().startswith("{\\rtf"):
        return _strip_rtf(text)
    if "<html" in text.lower() or "<body" in text.lower():
        stripped = re.sub(r"<[^>]+>", " ", text)
        return re.sub(r"\s+", " ", stripped).strip()
    return text


def _decode_plain_text(raw_bytes: bytes) -> str:
    try:
        return raw_bytes.decode("utf-8").strip()
    except UnicodeDecodeError:
        return raw_bytes.decode("latin-1").strip()


def _infer_markdown_title(text: str, fallback: str) -> str:
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("#"):
            heading = s.lstrip("#").strip()
            if heading:
                return heading[:255]
    return fallback[:255]


def _bad_upload(code: str, message: str) -> HTTPException:
    return HTTPException(status_code=400, detail={"code": code, "message": message})


def parse_uploaded_policy_file(
    *,
    filename: str,
    raw_bytes: bytes,
    default_document_id: str | None = None,
    default_version: int = 1,
    default_title: str | None = None,
    default_authority: str = "policy",
    default_status: str = "active",
) -> list[dict[str, Any]]:
    """Extract normalized policy entry definitions from PDF, DOC/DOCX, MD, TXT, or JSON."""
    if not raw_bytes:
        raise _bad_upload("empty_file", "Uploaded file is empty.")
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise _bad_upload("file_too_large", "Uploaded file exceeds 5 MB limit.")

    ext = Path(filename or "").suffix.lower()
    if ext not in ALLOWED_POLICY_EXTENSIONS:
        raise _bad_upload(
            "unsupported_file_type",
            f"Unsupported extension '{ext}'. Allowed: .pdf, .doc, .docx, .md, .txt, .json",
        )
    if default_authority not in ("policy", "reference", "untrusted"):
        raise _bad_upload("invalid_authority", "authority must be policy, reference, or untrusted.")
    if default_status not in ("active", "superseded"):
        raise _bad_upload("invalid_status", "status must be active or superseded.")
    if default_version < 1:
        raise _bad_upload("invalid_version", "version must be >= 1.")

    stem = Path(filename).stem or "uploaded-policy"
    base_doc_id = slugify_document_id(default_document_id or stem)
    base_title = (default_title or stem.replace("-", " ").replace("_", " ").strip() or base_doc_id)[:255]

    if ext == ".json":
        try:
            parsed = json.loads(_decode_plain_text(raw_bytes))
        except Exception as exc:
            raise _bad_upload("invalid_json_file", f"Invalid JSON policy file: {exc}") from exc

        items: list[dict[str, Any]]
        if isinstance(parsed, list):
            items = [x for x in parsed if isinstance(x, dict)]
            if not items:
                raise _bad_upload("invalid_json_file", "JSON array must contain policy objects.")
        elif isinstance(parsed, dict) and any(k in parsed for k in ("content", "text")):
            items = [parsed]
        else:
            serialized = json.dumps(parsed, indent=2, ensure_ascii=False)
            if len(serialized) > MAX_POLICY_CHARS:
                raise _bad_upload("policy_too_long", "Extracted JSON policy exceeds maximum size.")
            return [
                {
                    "document_id": base_doc_id,
                    "version": default_version,
                    "title": base_title,
                    "authority": default_authority,
                    "status": default_status,
                    "content": serialized,
                }
            ]

        results: list[dict[str, Any]] = []
        for idx, item in enumerate(items, start=1):
            content_val = str(item.get("content", item.get("text", ""))).strip()
            if not content_val:
                raise _bad_upload("empty_policy_content", f"JSON entry #{idx} has empty content.")
            if len(content_val) > MAX_POLICY_CHARS:
                raise _bad_upload("policy_too_long", f"JSON entry #{idx} exceeds maximum size.")
            doc_id = slugify_document_id(str(item.get("document_id") or f"{base_doc_id}-{idx}"))
            ver = int(item.get("version") or default_version)
            title = str(item.get("title") or base_title)[:255]
            auth = str(item.get("authority") or default_authority)
            st = str(item.get("status") or default_status)
            if auth not in ("policy", "reference", "untrusted"):
                auth = default_authority
            if st not in ("active", "superseded"):
                st = default_status
            results.append(
                {
                    "document_id": doc_id,
                    "version": max(1, ver),
                    "title": title,
                    "authority": auth,
                    "status": st,
                    "content": content_val,
                }
            )
        return results

    try:
        if ext == ".pdf":
            extracted = _extract_pdf_text(raw_bytes)
        elif ext == ".docx":
            extracted = _extract_docx_text(raw_bytes)
        elif ext == ".doc":
            extracted = _extract_doc_text(raw_bytes)
        else:
            extracted = _decode_plain_text(raw_bytes)
    except HTTPException:
        raise
    except Exception as exc:
        raise _bad_upload("file_parse_error", f"Could not extract text from {ext} file: {exc}") from exc

    if not extracted or not extracted.strip():
        raise _bad_upload("empty_extracted_text", f"No readable text found in uploaded {ext} file.")
    if len(extracted) > MAX_POLICY_CHARS:
        raise _bad_upload("policy_too_long", "Extracted policy text exceeds 200,000 characters.")

    final_title = base_title
    if ext == ".md" and not (default_title and default_title.strip()):
        final_title = _infer_markdown_title(extracted, base_title)

    return [
        {
            "document_id": base_doc_id,
            "version": default_version,
            "title": final_title,
            "authority": default_authority,
            "status": default_status,
            "content": extracted.strip(),
        }
    ]
