from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import current_user
from app.core.exceptions import AppError
from app.core.rate_limit import rate_limiter
from app.core.security import create_access_token, hash_password, verify_password
from app.db.session import get_session
from app.models import Restaurant, Rider, User
from app.schemas.auth import AccountResponse, LoginRequest, LoginResponse, RegisterRequest

router = APIRouter(prefix="/auth", tags=["authentication"])


def _account(user: User) -> AccountResponse:
    return AccountResponse(id=user.id, email=user.email, role=user.role)


@router.post("/register", response_model=AccountResponse, status_code=status.HTTP_201_CREATED)
async def register(
    body: RegisterRequest, request: Request, session: Annotated[AsyncSession, Depends(get_session)]
):
    rate_limiter.check(f"register:{request.client.host if request.client else 'unknown'}", 20)
    if body.role == "restaurant" and (not body.name or body.latitude is None or body.longitude is None):
        raise AppError(422, "VALIDATION_ERROR", "Restaurant registration requires name and coordinates.")
    if body.role == "rider" and (body.latitude is None or body.longitude is None):
        raise AppError(422, "VALIDATION_ERROR", "Rider registration requires initial coordinates.")
    user = User(email=body.email.lower(), password_hash=hash_password(body.password), role=body.role)
    session.add(user)
    try:
        await session.flush()
        if body.role == "restaurant":
            session.add(Restaurant(user_id=user.id, name=body.name, latitude=body.latitude, longitude=body.longitude))
        elif body.role == "rider":
            session.add(Rider(user_id=user.id, capacity=body.capacity, latitude=body.latitude, longitude=body.longitude))
        await session.commit()
        await session.refresh(user)
    except IntegrityError:
        await session.rollback()
        raise AppError(409, "EMAIL_EXISTS", "An account with this email already exists.")
    return _account(user)


@router.post("/login", response_model=LoginResponse)
async def login(body: LoginRequest, request: Request, session: Annotated[AsyncSession, Depends(get_session)]):
    rate_limiter.check(f"login:{request.client.host if request.client else 'unknown'}", 10)
    user = await session.scalar(select(User).where(User.email == body.email.lower()))
    if user is None or not verify_password(body.password, user.password_hash):
        raise AppError(401, "INVALID_CREDENTIALS", "Email or password is incorrect.")
    return LoginResponse(access_token=create_access_token(user.id, user.role), account=_account(user))


@router.get("/me", response_model=AccountResponse)
async def me(user: Annotated[User, Depends(current_user)]):
    return _account(user)
