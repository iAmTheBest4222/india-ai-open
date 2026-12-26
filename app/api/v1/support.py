from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.dependencies import current_user
from app.core.exceptions import AppError
from app.core.rate_limit import rate_limiter
from app.db.session import get_session
from app.models import User
from app.schemas.support import SupportRequest
from app.services.support_service import answer_support

router = APIRouter(prefix="/support", tags=["support"])


@router.post("/ask")
async def ask(
    body: SupportRequest, request: Request,
    user: Annotated[User, Depends(current_user)], session: Annotated[AsyncSession, Depends(get_session)],
):
    if user.role not in {"customer", "admin"}:
        raise AppError(403, "FORBIDDEN", "Only customers can request order support.")
    from sqlalchemy import select
    from app.models import Order
    order = await session.scalar(select(Order).where(Order.id == body.order_id))
    if order is None:
        raise AppError(404, "ORDER_NOT_FOUND", "Order not found.")
    if user.role != "admin" and order.customer_id != user.id:
        raise AppError(403, "FORBIDDEN", "You cannot request support for another customer's order.")
    rate_limiter.check(f"support:{user.id}", get_settings().support_rate_per_minute)
    return await answer_support(session, order.id, body.question)
