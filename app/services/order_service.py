import hashlib
import json
from uuid import UUID

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppError
from app.models import IdempotencyKey, Order, OrderEvent
from app.repositories.order_repository import OrderRepository
from app.schemas.orders import CreateOrderRequest


def request_digest(body: CreateOrderRequest) -> str:
    canonical = json.dumps(body.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


async def create_order(
    session: AsyncSession, customer_id: UUID, idempotency_key: str, body: CreateOrderRequest
) -> tuple[Order, bool]:
    if not idempotency_key or len(idempotency_key) > 200:
        raise AppError(422, "INVALID_IDEMPOTENCY_KEY", "A valid Idempotency-Key header is required.")
    digest = request_digest(body)
    repository = OrderRepository(session)
    prior = await repository.idempotency_record(customer_id, idempotency_key, lock=True)
    if prior is not None:
        if prior.request_hash != digest:
            raise AppError(409, "IDEMPOTENCY_CONFLICT", "This key was already used with a different request.")
        order = await repository.order(prior.order_id)
        if order is None:
            raise AppError(409, "IDEMPOTENCY_CONFLICT", "The original order is no longer available.")
        return order, False
    restaurant = await repository.restaurant(body.restaurant_id)
    if restaurant is None or not restaurant.is_active:
        raise AppError(404, "RESTAURANT_NOT_FOUND", "The restaurant is not available.")
    subtotal = round(sum(item.quantity * item.unit_price for item in body.items), 2)
    order = Order(
        customer_id=customer_id, restaurant_id=restaurant.id, status="PLACED", payment_status="PENDING",
        subtotal=subtotal, total=subtotal, items=[item.model_dump() for item in body.items],
        delivery_latitude=body.delivery_latitude, delivery_longitude=body.delivery_longitude,
    )
    session.add(order)
    await session.flush()
    session.add(IdempotencyKey(key=idempotency_key, customer_id=customer_id, request_hash=digest, order_id=order.id))
    session.add(OrderEvent(order_id=order.id, event_type="ORDER_PLACED", payload={"total": subtotal}))
    try:
        await session.commit()
    except IntegrityError:
        # A concurrent request may have won the idempotency unique constraint.
        await session.rollback()
        winner = await repository.idempotency_record(customer_id, idempotency_key)
        if winner is None:
            raise AppError(409, "ORDER_CONFLICT", "The order could not be created due to a concurrent update.")
        if winner.request_hash != digest:
            raise AppError(409, "IDEMPOTENCY_CONFLICT", "This key was already used with a different request.")
        original = await repository.order(winner.order_id)
        if original is None:
            raise AppError(409, "ORDER_CONFLICT", "The original order is no longer available.")
        return original, False
    await session.refresh(order)
    return order, True
