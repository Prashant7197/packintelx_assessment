from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import EmailStr, Field, field_validator

from app.schemas.common import APIModel, StrictInputModel
from app.utils.text import normalize_email

PASSWORD_MIN_LENGTH = 10
PASSWORD_MAX_LENGTH = 128


class RegisterRequest(StrictInputModel):
    email: EmailStr
    password: str = Field(min_length=PASSWORD_MIN_LENGTH, max_length=PASSWORD_MAX_LENGTH)
    full_name: str = Field(min_length=1, max_length=200)
    company_name: str | None = Field(default=None, max_length=200)

    model_config = StrictInputModel.model_config | {
        "json_schema_extra": {
            "examples": [
                {
                    "email": "customer.a@example.com",
                    "password": "CorrectHorse42!",
                    "full_name": "Customer A",
                    "company_name": "Acme Analytics",
                }
            ]
        }
    }

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return normalize_email(value)

    @field_validator("password")
    @classmethod
    def _password_strength(cls, value: str) -> str:
        if value != value.strip():
            raise ValueError("password must not start or end with whitespace")
        if not any(c.isalpha() for c in value) or not any(c.isdigit() for c in value):
            raise ValueError("password must contain at least one letter and one digit")
        return value


class LoginRequest(StrictInputModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=PASSWORD_MAX_LENGTH)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return normalize_email(value)


class TokenResponse(APIModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Lifetime in seconds")
    expires_at: datetime


class CustomerResponse(APIModel):
    id: uuid.UUID
    email: EmailStr
    full_name: str
    company_name: str | None
    is_active: bool
    created_at: datetime
