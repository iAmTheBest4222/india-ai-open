import asyncio
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.dependencies import current_user
from app.core.exceptions import AppError
from app.core.rate_limit import rate_limiter
from app.db.session import get_session
from app.models import Order, OrderEvent, Restaurant, Rider, User
from app.realtime.event_bus import publish_order_event
from app.realtime.sse import order_event_stream
from app.schemas.orders import CreateOrderRequest, OrderResponse, StatusRequest
from app.services.eta_service import calculate_eta_minutes
from app.services.order_service import create_order
from app.services.location_service import get_redis, LocationService
from app.services.order_state import validate_transition

router = APIRouter(prefix="/orders", tags=["orders"])


def _response(order: Order) -> OrderResponse:
    return OrderResponse(id=order.id, status=order.status, payment_status=order.payment_status,
                         subtotal=float(order.subtotal), total=float(order.total), rider_id=order.rider_id)


@router.post("", response_model=OrderResponse, status_code=201)
async def post_order(
    body: CreateOrderRequest, request: Request, response: Response,
    user: Annotated[User, Depends(current_user)], session: Annotated[AsyncSession, Depends(get_session)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
):
    if user.role != "customer":
        raise AppError(403, "FORBIDDEN", "Only customers can create orders.")
    rate_limiter.check(f"orders:{user.id}", get_settings().order_rate_per_minute)
    if not idempotency_key:
        raise AppError(422, "IDEMPOTENCY_KEY_REQUIRED", "The Idempotency-Key header is required.")
    order, created = await create_order(session, user.id, idempotency_key, body)
    response.status_code = 201 if created else 200
    return _response(order)


@router.post("/{order_id}/status", response_model=OrderResponse)
async def change_status(
    order_id: UUID, body: StatusRequest, request: Request,
    user: Annotated[User, Depends(current_user)], session: Annotated[AsyncSession, Depends(get_session)],
):
    order = await session.scalar(select(Order).where(Order.id == order_id).with_for_update())
    if order is None:
        raise AppError(404, "ORDER_NOT_FOUND", "Order not found.")
    next_status = body.status
    validate_transition(order.status, next_status)
    restaurant = await session.get(Restaurant, order.restaurant_id)
    rider = await session.get(Rider, order.rider_id) if order.rider_id else None
    if next_status in {"ACCEPTED", "READY"}:
        if user.role != "restaurant" or restaurant is None or restaurant.user_id != user.id:
            raise AppError(403, "FORBIDDEN", "Only the order's restaurant can perform this transition.")
        if next_status == "ACCEPTED" and order.payment_status != "PAID":
            raise AppError(409, "PAYMENT_REQUIRED", "An order cannot be accepted before payment succeeds.")
    elif next_status in {"PICKED_UP", "DELIVERED"}:
        if user.role != "rider" or rider is None or rider.user_id != user.id:
            raise AppError(403, "FORBIDDEN", "Only the assigned rider can perform this transition.")
    elif next_status == "CANCELLED":
        if user.role not in {"customer", "restaurant"}:
            raise AppError(403, "FORBIDDEN", "Only the customer or restaurant can cancel this order.")
        if (user.role == "customer" and order.customer_id != user.id) or (
            user.role == "restaurant" and (restaurant is None or restaurant.user_id != user.id)
        ):
            raise AppError(403, "FORBIDDEN", "You cannot cancel another account's order.")
    order.status = next_status
    if next_status == "READY":
        from datetime import datetime, timezone
        order.ready_at = datetime.now(timezone.utc)
    if next_status == "DELIVERED":
        from datetime import datetime, timezone
        order.delivered_at = datetime.now(timezone.utc)
        if rider is not None:
            rider.current_load = max(0, rider.current_load - 1)
    if next_status == "CANCELLED" and rider is not None:
        rider.current_load = max(0, rider.current_load - 1)
    session.add(OrderEvent(order_id=order.id, event_type=f"ORDER_{next_status}", payload={"actor_id": str(user.id)}))
    await session.commit()
    await session.refresh(order)
    try:
        redis = await get_redis()
        await publish_order_event(redis, order.id, "order_status", {"order_id": str(order.id), "status": order.status})
        if rider is not None and next_status in {"DELIVERED", "CANCELLED"}:
            await redis.srem(f"rider:{rider.id}:active_orders", str(order.id))
        await redis.aclose()
    except Exception:
        pass
    if next_status == "READY":
        # Request path only enqueues. Rider discovery and offers are worker-owned.
        try:
            from app.workers.dispatch_worker import dispatch_order
            dispatch_order.delay(str(order.id))
        except Exception:
            # Periodic recovery task re-enqueues eligible READY orders.
            pass
    return _response(order)


@router.get("/{order_id}/track")
async def track_order(
    order_id: UUID, request: Request, user: Annotated[User, Depends(current_user)],
    session: Annotated[AsyncSession, Depends(get_session)],
):
    order = await session.get(Order, order_id)
    if order is None:
        raise AppError(404, "ORDER_NOT_FOUND", "Order not found.")
    if user.role != "admin" and order.customer_id != user.id:
        raise AppError(403, "FORBIDDEN", "You cannot track another customer's order.")
    initial = {"order_id": str(order.id), "status": order.status, "rider_id": str(order.rider_id) if order.rider_id else None}
    redis = await get_redis()
    if order.rider_id:
        location = await LocationService(redis).get(order.rider_id)
        if location and await redis.exists(f"rider:{order.rider_id}:heartbeat"):
            eta = calculate_eta_minutes(float(location["lat"]), float(location["lng"]),
                                        float(order.delivery_latitude), float(order.delivery_longitude), order.status)
            initial.update({"rider_lat": location["lat"], "rider_lng": location["lng"], "eta_minutes": eta})

    async def stream():
        try:
            async for item in order_event_stream(redis, order.id, initial):
                if await request.is_disconnected():
                    break
                yield item
        finally:
            await redis.aclose()

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
