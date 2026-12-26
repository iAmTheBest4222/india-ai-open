from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.dependencies import require_roles
from app.db.session import get_session
from app.models import DispatchOffer, Order, Rider, User

router = APIRouter(prefix="/admin", tags=["admin"])


@router.get("/metrics")
async def metrics(session: Annotated[AsyncSession, Depends(get_session)], _: Annotated[User, Depends(require_roles("admin"))]):
    total = await session.scalar(select(func.count()).select_from(Order)) or 0
    pending = await session.scalar(select(func.count()).select_from(Order).where(Order.status.in_(["PLACED", "ACCEPTED"]))) or 0
    dispatch = await session.scalar(select(func.count()).select_from(Order).where(Order.status == "READY", Order.rider_id.is_(None))) or 0
    active_riders = await session.scalar(select(func.count()).select_from(Rider).where(Rider.is_online.is_(True))) or 0
    dispatch_pairs = (await session.execute(select(Order.created_at, Order.ready_at).where(Order.ready_at.is_not(None)))).all()
    delivery_pairs = (await session.execute(select(Order.created_at, Order.delivered_at).where(Order.delivered_at.is_not(None)))).all()
    dispatch_values = [(ready - created).total_seconds() for created, ready in dispatch_pairs if ready and created]
    delivery_values = [(delivered - created).total_seconds() for created, delivered in delivery_pairs if delivered and created]
    avg_dispatch = sum(dispatch_values) / len(dispatch_values) if dispatch_values else None
    avg_delivery = sum(delivery_values) / len(delivery_values) if delivery_values else None
    return {"total_orders": total, "pending_orders": pending, "orders_awaiting_dispatch": dispatch,
            "active_riders": active_riders, "average_dispatch_seconds": avg_dispatch,
            "average_delivery_seconds": avg_delivery}


@router.get("/dispatch/metrics")
async def dispatch_metrics(session: Annotated[AsyncSession, Depends(get_session)], _: Annotated[User, Depends(require_roles("admin"))]):
    expired = await session.scalar(select(func.count()).select_from(DispatchOffer).where(DispatchOffer.status == "EXPIRED")) or 0
    pending = await session.scalar(select(func.count()).select_from(DispatchOffer).where(DispatchOffer.status == "PENDING")) or 0
    accepted = await session.scalar(select(func.count()).select_from(DispatchOffer).where(DispatchOffer.status == "ACCEPTED")) or 0
    return {"pending_offers": pending, "expired_offers": expired, "accepted_offers": accepted}


@router.get("/riders/online")
async def online_riders(session: Annotated[AsyncSession, Depends(get_session)], _: Annotated[User, Depends(require_roles("admin"))]):
    riders = (await session.scalars(select(Rider).where(Rider.is_online.is_(True)))).all()
    return {"riders": [{"id": str(r.id), "capacity": r.capacity, "current_load": r.current_load,
                        "last_seen_at": r.last_seen_at} for r in riders]}
