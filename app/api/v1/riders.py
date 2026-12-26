from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import select, update, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.dependencies import current_user
from app.core.exceptions import AppError
from app.core.rate_limit import rate_limiter
from app.db.session import get_session
from app.models import DispatchOffer, Order, OrderEvent, Rider, User
from app.repositories.dispatch_repository import DispatchRepository
from app.repositories.rider_repository import RiderRepository
from app.realtime.event_bus import publish_order_event
from app.schemas.riders import LocationRequest, OffersResponse
from app.services.eta_service import calculate_eta_minutes
from app.services.location_service import get_redis, LocationService

router = APIRouter(prefix="/riders", tags=["riders"])


async def _owned_rider(session: AsyncSession, rider_id: UUID, user: User) -> Rider:
    rider = await RiderRepository(session).by_id(rider_id)
    if rider is None:
        raise AppError(404, "RIDER_NOT_FOUND", "Rider not found.")
    if user.role != "admin" and (user.role != "rider" or rider.user_id != user.id):
        raise AppError(403, "FORBIDDEN", "You can only access your rider account.")
    return rider


@router.get("/me")
async def rider_me(
    user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    if user.role != "rider":
        raise AppError(403, "FORBIDDEN", "This endpoint is available to rider accounts.")
    rider = await RiderRepository(session).by_user_id(user.id)
    if rider is None:
        raise AppError(404, "RIDER_NOT_FOUND", "Rider profile not found.")
    return {"id": str(rider.id), "capacity": rider.capacity, "current_load": rider.current_load,
            "is_online": rider.is_online}


@router.post("/{rider_id}/location")
async def ingest_location(
    rider_id: UUID, body: LocationRequest, request: Request,
    user: Annotated[User, Depends(current_user)], session: Annotated[AsyncSession, Depends(get_session)],
):
    rider = await _owned_rider(session, rider_id, user)
    rate_limiter.check(f"location:{rider_id}", get_settings().location_rate_per_minute)
    if body.timestamp.tzinfo is None:
        raise AppError(422, "INVALID_TIMESTAMP", "timestamp must include a timezone.")
    now = datetime.now(timezone.utc)
    observed_at = body.timestamp.astimezone(timezone.utc)
    if (observed_at - now).total_seconds() > 30 or (now - observed_at).total_seconds() > 120:
        raise AppError(422, "STALE_LOCATION", "Location timestamp must be current and within the accepted clock window.")
    redis = await get_redis()
    try:
        service = LocationService(redis)
        await service.update(rider.id, body.lat, body.lng, body.accuracy, observed_at)
        # Persist availability and a sampled position at most every 30 seconds.
        sampled = await redis.set(f"rider:{rider_id}:db_sample", "1", nx=True, ex=30)
        if sampled:
            rider.is_online = True
            rider.last_seen_at = datetime.now(timezone.utc)
            rider.latitude = body.lat
            rider.longitude = body.lng
            await session.commit()
        order_ids = await redis.smembers(f"rider:{rider_id}:active_orders")
        for raw_order_id in order_ids:
            try:
                order = await session.get(Order, UUID(raw_order_id))
                if order and order.status in {"READY", "PICKED_UP"}:
                    eta = calculate_eta_minutes(body.lat, body.lng, float(order.delivery_latitude),
                                                float(order.delivery_longitude), order.status)
                    await publish_order_event(redis, order.id, "rider_location", {
                        "order_id": str(order.id), "lat": body.lat, "lng": body.lng, "eta_minutes": eta,
                    })
            except ValueError:
                continue
        return {"accepted": True, "last_seen_at": datetime.now(timezone.utc)}
    finally:
        await redis.aclose()


@router.get("/{rider_id}/offers", response_model=OffersResponse)
async def list_offers(
    rider_id: UUID, user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    rider = await _owned_rider(session, rider_id, user)
    offers = await DispatchRepository(session).pending_for_rider(rider.id)
    return {"offers": [{"offer_id": offer.id, "order_id": offer.order_id} for offer in offers]}


@router.post("/{rider_id}/offers/{offer_id}/accept")
async def accept_offer(
    rider_id: UUID, offer_id: UUID, user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    rider = await _owned_rider(session, rider_id, user)
    offer = await session.scalar(select(DispatchOffer).where(DispatchOffer.id == offer_id).with_for_update())
    if offer is None or offer.rider_id != rider.id:
        raise AppError(404, "OFFER_NOT_FOUND", "Dispatch offer not found.")
    order = await session.scalar(select(Order).where(Order.id == offer.order_id).with_for_update())
    if offer.status != "PENDING" or order is None:
        raise AppError(409, "OFFER_UNAVAILABLE", "This offer is no longer available.")
    # The DB clock, not the API host clock, decides expiry. Conditional updates
    # below are the final guard even if multiple workers/riders race.
    eligible = await session.scalar(select(DispatchOffer.id).where(
        DispatchOffer.id == offer.id, DispatchOffer.status == "PENDING",
        DispatchOffer.expires_at > func.now(),
    ))
    if eligible is None or order.status != "READY" or order.rider_id is not None:
        await session.rollback()
        raise AppError(409, "OFFER_UNAVAILABLE", "Offer expired or order has already been assigned.")
    redis = await get_redis()
    try:
        if not await redis.exists(f"rider:{rider.id}:heartbeat"):
            await session.rollback()
            raise AppError(409, "RIDER_OFFLINE", "Rider is offline or location is stale.")
        updated_rider = await session.execute(
            update(Rider).where(Rider.id == rider.id, Rider.current_load < Rider.capacity, Rider.is_online.is_(True))
            .values(current_load=Rider.current_load + 1)
        )
        if updated_rider.rowcount != 1:
            await session.rollback()
            raise AppError(409, "CAPACITY_REACHED", "Rider has no remaining delivery capacity.")
        assigned = await session.execute(
            update(Order).where(Order.id == order.id, Order.status == "READY", Order.rider_id.is_(None))
            .values(rider_id=rider.id)
        )
        accepted = await session.execute(
            update(DispatchOffer).where(
                DispatchOffer.id == offer.id, DispatchOffer.status == "PENDING",
                DispatchOffer.expires_at > func.now(),
            ).values(status="ACCEPTED", accepted_at=func.now())
        )
        if assigned.rowcount != 1 or accepted.rowcount != 1:
            await session.rollback()
            raise AppError(409, "OFFER_UNAVAILABLE", "Offer expired or was accepted concurrently.")
        session.add(OrderEvent(order_id=order.id, event_type="RIDER_ASSIGNED", payload={"rider_id": str(rider.id)}))
        await session.commit()
        await redis.sadd(f"rider:{rider.id}:active_orders", str(order.id))
        await publish_order_event(redis, order.id, "rider_assigned", {
            "order_id": str(order.id), "rider_id": str(rider.id),
        })
        return {"offer_id": str(offer.id), "order_id": str(order.id), "status": "ACCEPTED"}
    finally:
        await redis.aclose()
