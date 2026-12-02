"""Pydantic schemas for Admin Payment CRUD."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class PaymentCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_user_id: str = Field(min_length=1, max_length=64)
    purpose: str = Field(min_length=1, max_length=128)
    for_who_user_id: str = Field(min_length=1, max_length=64)
    description: str = Field(default="", max_length=4000)
    status: str = Field(
        pattern=r"^(initialised|held|queued|running|succeeded|failed|result)$"
    )
    payment_id: str | None = Field(default=None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class PaymentUpdateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    customer_user_id: str | None = Field(default=None, min_length=1, max_length=64)
    purpose: str | None = Field(default=None, min_length=1, max_length=128)
    for_who_user_id: str | None = Field(default=None, min_length=1, max_length=64)
    description: str | None = Field(default=None, max_length=4000)
    status: str | None = Field(
        default=None,
        pattern=r"^(initialised|held|queued|running|succeeded|failed|result)$",
    )
