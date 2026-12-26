from datetime import datetime, timedelta, timezone
from uuid import UUID

import jwt
from pwdlib import PasswordHash

from app.core.config import get_settings
from app.core.exceptions import AppError

_password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return _password_hash.hash(password)


def verify_password(password: str, hashed: str) -> bool:
    try:
        return _password_hash.verify(password, hashed)
    except (ValueError, TypeError):
        return False


def create_access_token(subject: UUID | str, role: str) -> str:
    settings = get_settings()
    if len(settings.jwt_secret) < 32:
        raise AppError(503, "AUTH_NOT_CONFIGURED", "JWT signing secret must be configured with at least 32 characters.")
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": str(subject), "role": role, "iat": now, "exp": now + timedelta(minutes=settings.access_token_minutes)},
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


def decode_access_token(token: str) -> dict:
    settings = get_settings()
    if len(settings.jwt_secret) < 32:
        raise AppError(503, "AUTH_NOT_CONFIGURED", "JWT signing secret must be configured with at least 32 characters.")
    return jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
