import json
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.models import Order, OrderEvent, Rider
from app.services.eta_service import calculate_eta_minutes
from app.services.location_service import LocationService, get_redis


async def get_order_details(session: AsyncSession, order: Order) -> dict:
    return {
        "order_id": str(order.id), "status": order.status, "payment_status": order.payment_status,
        "created_at": order.created_at.isoformat() if order.created_at else None,
        "ready_at": order.ready_at.isoformat() if order.ready_at else None,
        "rider_assigned": order.rider_id is not None,
    }


async def get_rider_location(session: AsyncSession, order: Order) -> dict | None:
    if order.rider_id is None:
        return None
    redis = await get_redis()
    try:
        location = await LocationService(redis).get(order.rider_id)
        if location and await redis.exists(f"rider:{order.rider_id}:heartbeat"):
            return {"lat": location["lat"], "lng": location["lng"], "timestamp": location["timestamp"]}
    finally:
        await redis.aclose()
    rider = await session.get(Rider, order.rider_id)
    if rider is None or rider.latitude is None or not rider.is_online or rider.last_seen_at is None:
        return None
    last_seen = rider.last_seen_at.replace(tzinfo=timezone.utc)
    if (datetime.now(timezone.utc) - last_seen).total_seconds() > get_settings().rider_stale_seconds:
        return None
    return {"lat": float(rider.latitude), "lng": float(rider.longitude), "timestamp": rider.last_seen_at.isoformat() if rider.last_seen_at else None}


async def get_order_events(session: AsyncSession, order_id: UUID) -> list[dict]:
    events = (await session.scalars(select(OrderEvent).where(OrderEvent.order_id == order_id).order_by(OrderEvent.created_at))).all()
    return [{"type": item.event_type, "payload": item.payload, "created_at": item.created_at.isoformat() if item.created_at else None} for item in events]


async def classify_delay_reason(session: AsyncSession, order: Order) -> str:
    now = datetime.now(timezone.utc)
    events = await get_order_events(session, order.id)
    event_names = {event["type"] for event in events}
    if order.payment_status != "PAID" and order.created_at and (now - order.created_at.replace(tzinfo=timezone.utc)).total_seconds() > 300:
        return "Payment confirmation delay"
    if order.status in {"PLACED", "ACCEPTED"}:
        return "Restaurant preparation delay"
    if order.status == "READY" and order.rider_id is None:
        return "Rider assignment delay"
    if order.status == "READY" and "RIDER_ASSIGNED" in event_names:
        return "Rider acceptance delay"
    if order.status == "PICKED_UP":
        return "Delivery transit delay"
    return "Unknown"


async def answer_support(session: AsyncSession, order_id: UUID, question: str) -> dict:
    order = await session.get(Order, order_id)
    if order is None:
        raise AppError(404, "ORDER_NOT_FOUND", "Order not found.")
    details = await get_order_details(session, order)
    location = await get_rider_location(session, order)
    eta = None
    if location:
        eta = calculate_eta_minutes(location["lat"], location["lng"], float(order.delivery_latitude),
                                    float(order.delivery_longitude), order.status)
    delay = await classify_delay_reason(session, order)
    events = await get_order_events(session, order.id)
    supporting = {"order": details, "rider_location": location, "recent_events": events[-10:]}
    deterministic = _grounded_answer(order.status, order.payment_status, eta, delay, location is not None)
    answer = deterministic
    settings = get_settings()
    if settings.openai_api_key:
        try:
            from openai import AsyncOpenAI
            client = AsyncOpenAI(api_key=settings.openai_api_key)
            tools = [
                {"type": "function", "function": {"name": "get_order_details", "description": "Return verified order state and payment status.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
                {"type": "function", "function": {"name": "get_rider_location", "description": "Return last verified rider coordinates, if available.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
                {"type": "function", "function": {"name": "get_order_events", "description": "Return recent order event records.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
                {"type": "function", "function": {"name": "calculate_current_eta", "description": "Return ETA derived from verified coordinates.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
                {"type": "function", "function": {"name": "classify_delay_reason", "description": "Classify delay only from recorded order data.", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
            ]
            messages = [
                {"role": "system", "content": "Answer only from tool results. Never invent status, rider identity, coordinates, or ETA. If facts are missing, say so."},
                {"role": "user", "content": question},
            ]
            first = await client.chat.completions.create(
                model=settings.openai_model, messages=messages, tools=tools, tool_choice="required",
            )
            assistant_message = first.choices[0].message
            messages.append(assistant_message.model_dump(exclude_none=True))
            tool_results = {
                "get_order_details": details,
                "get_rider_location": location,
                "get_order_events": events[-10:],
                "calculate_current_eta": {"eta_minutes": eta},
                "classify_delay_reason": {"delay_reason": delay},
            }
            for call in assistant_message.tool_calls or []:
                tool_name = call.function.name
                if tool_name not in tool_results:
                    continue
                messages.append({"role": "tool", "tool_call_id": call.id,
                                 "content": json.dumps(tool_results[tool_name], default=str)})
            if assistant_message.tool_calls:
                second = await client.chat.completions.create(
                    model=settings.openai_model, messages=messages,
                )
                candidate = second.choices[0].message.content
                if candidate:
                    answer = candidate
        except Exception:
            # Provider outage, configuration, or rate limit: deterministic grounded answer remains valid.
            answer = deterministic
    return {
        "answer": answer, "order_status": order.status, "eta_minutes": eta,
        "delay_reason": delay, "supporting_data": supporting,
    }


def _grounded_answer(status: str, payment_status: str, eta: int | None, delay: str, has_location: bool) -> str:
    text = f"Your order is currently {status.lower().replace('_', ' ')} and payment is {payment_status.lower()}."
    if eta is not None:
        text += f" The estimated delivery time is about {eta} minutes."
    elif status in {"READY", "PICKED_UP"} and not has_location:
        text += " I do not have a current rider location to provide an ETA."
    if delay != "Unknown":
        text += f" The current delay category is: {delay.lower()}."
    return text
