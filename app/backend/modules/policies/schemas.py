"""Pydantic schemas for Policy Documents."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class PolicyCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_-]+$")
    version: int = Field(ge=1)
    title: str = Field(min_length=1, max_length=255)
    authority: str = Field(pattern=r"^(policy|reference|untrusted)$")
    status: str = Field(pattern=r"^(active|superseded)$")
    content: str = Field(min_length=1, max_length=200000)


class PolicyUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=255)
    authority: str = Field(pattern=r"^(policy|reference|untrusted)$")
    status: str = Field(pattern=r"^(active|superseded)$")
    content: str = Field(min_length=1, max_length=200000)


class PolicyStatusUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: str = Field(pattern=r"^(active|superseded)$")


class PolicyChunkUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_text: str = Field(min_length=1, max_length=20000)
