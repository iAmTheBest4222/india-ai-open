import asyncio
import os
from datetime import datetime, timedelta, timezone
from typing import Awaitable, Callable, TypeVar
from uuid import UUID

from celery.signals import worker_process_init, worker_process_shutdown, worker_shutdown
from celery.utils.log import get_task_logger
from sqlalchemy import func, select, update

from app.core.config import get_settings
from app.db.session import SessionLocal, engine
from app.models import DispatchOffer, Order, OrderEvent, Restaurant, Rider
from app.realtime.event_bus import publish_order_event
from app.services.location_service import LocationService, get_redis
from app.workers.celery_app import celery_app

logger = get_task_logger(__name__)
_worker_loop: asyncio.AbstractEventLoop | None = None
_worker_pid: int | None = None
_Result = TypeVar("_Result")


def _get_worker_loop() -> asyncio.AbstractEventLoop:
    global _worker_loop, _worker_pid

    pid = os.getpid()
    if _worker_loop is not None and not _worker_loop.is_closed() and _worker_pid == pid:
        return _worker_loop

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        # A prefork worker must not reuse asyncpg connections inherited from its parent.
        loop.run_until_complete(engine.dispose(close=False))
    except BaseException:
        loop.close()
        asyncio.set_event_loop(None)
        raise

    _worker_loop = loop
    _worker_pid = pid
    return loop


def _initialize_worker_loop(**_: object) -> None:
    _get_worker_loop()


def _close_worker_loop(**_: object) -> None:
    global _worker_loop, _worker_pid

    loop = _worker_loop
    if loop is None or _worker_pid != os.getpid():
        return

    try:
        loop.run_until_complete(engine.dispose())
    finally:
        loop.close()
        asyncio.set_event_loop(None)
        _worker_loop = None
        _worker_pid = None


worker_process_init.connect(_initialize_worker_loop, weak=False)
worker_process_shutdown.connect(_close_worker_loop, weak=False)
worker_shutdown.connect(_close_worker_loop, weak=False)


def _run_worker_coroutine(factory: Callable[[], Awaitable[_Result]]) -> _Result:
    return _get_worker_loop().run_until_complete(factory())


async def _dispatch(order_id: UUID) -> str:
    settings = get_settings()
    redis = await get_redis()
    try:
        async with SessionLocal() as session:
            order = await session.scalar(select(Order).where(Order.id == order_id).with_for_update())
            if order is None or order.status != "READY" or order.rider_id is not None:
                return "not_eligible"
            pending = await session.scalar(select(DispatchOffer.id).where(
                DispatchOffer.order_id == order.id,
                DispatchOffer.status == "PENDING",
                DispatchOffer.expires_at > func.now(),
            ).limit(1))
            if pending:
                return "offer_already_pending"
            restaurant = await session.get(Restaurant, order.restaurant_id)
            if restaurant is None:
                return "restaurant_missing"
            candidates = await LocationService(redis).nearby(
                float(restaurant.latitude), float(restaurant.longitude), settings.dispatch_radius_km
            )
            previously_offered = set((await session.scalars(
                select(DispatchOffer.rider_id).where(DispatchOffer.order_id == order.id)
            )).all())
            for rider_id_text, distance in candidates:
                try:
                    rider_id = UUID(rider_id_text)
                except ValueError:
                    continue
                if rider_id in previously_offered or not await redis.exists(f"rider:{rider_id}:heartbeat"):
                    continue
                rider = await session.scalar(select(Rider).where(Rider.id == rider_id).with_for_update())
                if rider is None or not rider.is_online or rider.current_load >= rider.capacity:
                    continue
                offer = DispatchOffer(
                    order_id=order.id, rider_id=rider.id, status="PENDING",
                    expires_at=await _database_now(session) + timedelta(seconds=settings.offer_expiry_seconds),
                )
                session.add(offer)
                await session.flush()
                session.add(OrderEvent(order_id=order.id, event_type="OFFER_CREATED", payload={
                    "offer_id": str(offer.id), "rider_id": str(rider.id), "distance_km": distance,
                }))
                await session.commit()
                await redis.publish(f"rider:{rider.id}:offers", str(offer.id))
                await publish_order_event(redis, order.id, "dispatch_offer_created", {
                    "order_id": str(order.id), "rider_id": str(rider.id), "offer_id": str(offer.id),
                })
                return "offered"
            await session.commit()
            return "no_candidate"
    finally:
        await redis.aclose()


@celery_app.task(name="app.workers.dispatch_worker.dispatch_order", bind=True, max_retries=8)
def dispatch_order(self, order_id: str) -> str:
    try:
        return _run_worker_coroutine(lambda: _dispatch(UUID(order_id)))
    except Exception as exc:
        logger.exception("Dispatch failed for %s", order_id)
        raise self.retry(exc=exc, countdown=min(60, 2 ** self.request.retries))


async def _expire_and_recover() -> dict:
    redis = await get_redis()
    try:
        async with SessionLocal() as session:
            expired = (await session.scalars(
                select(DispatchOffer).where(DispatchOffer.status == "PENDING", DispatchOffer.expires_at <= func.now())
            )).all()
            affected = {offer.order_id for offer in expired}
            for offer in expired:
                offer.status = "EXPIRED"
                session.add(OrderEvent(order_id=offer.order_id, event_type="OFFER_EXPIRED",
                                       payload={"offer_id": str(offer.id), "rider_id": str(offer.rider_id)}))
            riders = (await session.scalars(select(Rider).where(Rider.is_online.is_(True)))).all()
            for rider in riders:
                if not await redis.exists(f"rider:{rider.id}:heartbeat"):
                    rider.is_online = False
                    await redis.zrem("riders:geo", str(rider.id))
            await session.commit()
            # Periodic recovery also picks up jobs lost between DB commit and broker publish.
            ready_ids = (await session.scalars(
                select(Order.id).where(Order.status == "READY", Order.rider_id.is_(None))
            )).all()
            affected.update(ready_ids)
            return {"orders": [str(value) for value in affected], "expired": len(expired)}
    finally:
        await redis.aclose()


async def _database_now(session) -> datetime:
    value = await session.scalar(select(func.now()))
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


@celery_app.task(name="app.workers.dispatch_worker.expire_and_recover")
def expire_and_recover() -> dict:
    result = _run_worker_coroutine(_expire_and_recover)
    for order_id in result["orders"]:
        dispatch_order.delay(order_id)
    return {"expired": result["expired"], "requeued": len(result["orders"])}
