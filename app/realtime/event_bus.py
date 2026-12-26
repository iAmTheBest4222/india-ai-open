import json
from uuid import UUID

from redis.asyncio import Redis


async def publish_order_event(redis: Redis, order_id: UUID, event: str, payload: dict) -> None:
    await redis.publish(f"order:{order_id}:events", json.dumps({"event": event, "data": payload}, default=str))
