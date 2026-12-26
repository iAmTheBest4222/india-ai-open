import asyncio
import json
from collections.abc import AsyncIterator
from uuid import UUID

from redis.asyncio import Redis


async def order_event_stream(redis: Redis, order_id: UUID, initial: dict) -> AsyncIterator[str]:
    pubsub = redis.pubsub()
    channel = f"order:{order_id}:events"
    try:
        await pubsub.subscribe(channel)
        yield f"event: snapshot\ndata: {json.dumps(initial, default=str)}\n\n"
        while True:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=15)
            if message:
                item = json.loads(message["data"])
                yield f"event: {item['event']}\ndata: {json.dumps(item['data'], default=str)}\n\n"
            else:
                yield ": heartbeat\n\n"
            await asyncio.sleep(0)
    finally:
        await pubsub.unsubscribe(channel)
        await pubsub.aclose()
