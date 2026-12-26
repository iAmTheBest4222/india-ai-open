from typing import Literal
from uuid import UUID

from pydantic import BaseModel, EmailStr, Field


Role = Literal["customer", "restaurant", "rider", "admin"]


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    role: Literal["customer", "restaurant", "rider"] = "customer"
    name: str | None = Field(default=None, min_length=1, max_length=160)
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    capacity: int = Field(default=2, ge=1, le=20)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class AccountResponse(BaseModel):
    id: UUID
    email: EmailStr
    role: Role


class LoginResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    account: AccountResponse
