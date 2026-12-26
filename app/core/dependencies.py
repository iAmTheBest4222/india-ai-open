from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.db.session import get_session
from app.models import User

bearer = HTTPBearer(auto_error=False)


async def current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> User:
    if credentials is None:
        raise AppError(401, "AUTH_REQUIRED", "Authentication is required.")
    try:
        from app.core.security import decode_access_token
        claims = decode_access_token(credentials.credentials)
        user_id = UUID(claims["sub"])
    except (jwt.PyJWTError, ValueError, KeyError):
        raise AppError(401, "INVALID_TOKEN", "The access token is invalid or expired.")
    user = await session.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise AppError(401, "INVALID_TOKEN", "The account for this access token no longer exists.")
    return user


def require_roles(*roles: str):
    async def dependency(user: Annotated[User, Depends(current_user)]) -> User:
        if user.role not in roles:
            raise AppError(403, "FORBIDDEN", "You do not have permission to perform this action.")
        return user
    return dependency
