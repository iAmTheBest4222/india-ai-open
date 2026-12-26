import json
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.db.session import get_session
from app.models import Order, OrderEvent, Payment, WebhookEvent
from app.repositories.payment_repository import PaymentRepository
from app.realtime.event_bus import publish_order_event
from app.services.location_service import get_redis
from app.services.payment_service import verify_signature

router = APIRouter(prefix="/payments", tags=["payments"])


@router.post("/webhook")
async def payment_webhook(
    request: Request, session: Annotated[AsyncSession, Depends(get_session)],
    signature: Annotated[str | None, Header(alias="X-Signature")] = None,
):
    raw = await request.body()
    if not signature:
        raise AppError(401, "SIGNATURE_REQUIRED", "X-Signature header is required.")
    settings = get_settings()
    if not settings.webhook_secret:
        raise AppError(503, "WEBHOOK_NOT_CONFIGURED", "Payment webhook signing secret is not configured.")
    verify_signature(raw, signature, settings.webhook_secret, settings.webhook_tolerance_seconds)
    try:
        payload = json.loads(raw)
        event_id = str(payload["id"])
        event_type = str(payload["type"])
        order_id = UUID(str(payload["data"]["order_id"]))
        amount = float(payload["data"]["amount"])
    except (ValueError, TypeError, KeyError, json.JSONDecodeError):
        raise AppError(400, "INVALID_WEBHOOK", "Payment event payload is invalid.")
    if len(event_id) > 160:
        raise AppError(400, "INVALID_WEBHOOK", "Payment event ID is too long.")
    repository = PaymentRepository(session)
    existing = await repository.webhook_event(event_id)
    if existing:
        return {"received": True, "event_id": event_id, "status": existing.status}
    event = WebhookEvent(provider_event_id=event_id, status="PROCESSING")
    session.add(event)
    try:
        await session.flush()
        order = await session.scalar(select(Order).where(Order.id == order_id).with_for_update())
        if order is None:
            raise AppError(404, "ORDER_NOT_FOUND", "Payment order not found.")
        if event_type != "payment.succeeded":
            event.status = "IGNORED"
        elif round(amount, 2) != round(float(order.total), 2):
            raise AppError(409, "PAYMENT_AMOUNT_MISMATCH", "Payment amount does not match the order total.")
        elif order.payment_status == "PAID":
            event.status = "DUPLICATE"
        elif order.status != "PLACED":
            raise AppError(409, "ORDER_NOT_PAYABLE", "Order is not eligible for payment confirmation.")
        else:
            session.add(Payment(order_id=order.id, provider_event_id=event_id, amount=amount, status="SUCCEEDED"))
            order.payment_status = "PAID"
            order.status = "ACCEPTED"
            session.add(OrderEvent(order_id=order.id, event_type="PAYMENT_SUCCEEDED", payload={"event_id": event_id}))
            session.add(OrderEvent(order_id=order.id, event_type="ORDER_ACCEPTED", payload={"source": "payment_webhook"}))
            event.status = "PROCESSED"
        event.processed_at = datetime.now(timezone.utc)
        await session.commit()
    except IntegrityError:
        await session.rollback()
        duplicate = await repository.webhook_event(event_id)
        if duplicate:
            return {"received": True, "event_id": event_id, "status": duplicate.status}
        raise AppError(409, "DUPLICATE_PAYMENT_EVENT", "Payment event is already being processed.")
    except Exception:
        await session.rollback()
        raise
    if event.status == "PROCESSED":
        try:
            redis = await get_redis()
            await publish_order_event(redis, order_id, "order_status", {
                "order_id": str(order_id), "status": "ACCEPTED", "payment_status": "PAID",
            })
            await redis.aclose()
        except Exception:
            pass
    return {"received": True, "event_id": event_id, "status": event.status}
