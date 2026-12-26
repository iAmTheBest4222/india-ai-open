"""Race tests requiring dedicated PostgreSQL and Redis services.

Set TEST_DATABASE_URL and TEST_REDIS_URL to isolated test instances before running.
"""
import hashlib
import hmac
import json
import os
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.core.security import create_access_token
from app.models import DispatchOffer, Order, Restaurant, Rider, User
from app.services.location_service import LocationService
from app.workers.dispatch_worker import _dispatch

pytestmark = pytest.mark.skipif(
    not os.getenv("TEST_DATABASE_URL") or not os.getenv("TEST_REDIS_URL"),
    reason="Set TEST_DATABASE_URL and TEST_REDIS_URL for PostgreSQL/Redis race tests",
)


async def actors(sessions, rider_count=1, capacity=1):
    async with sessions() as session:
        customer = User(email=f"{uuid4()}@race.example.com", password_hash="unused", role="customer")
        restaurant_user = User(email=f"{uuid4()}@race.example.com", password_hash="unused", role="restaurant")
        session.add_all([customer, restaurant_user])
        await session.flush()
        restaurant = Restaurant(user_id=restaurant_user.id, name="Race Kitchen",
                                latitude=28.6139, longitude=77.2090)
        session.add(restaurant)
        riders = []
        for _ in range(rider_count):
            user = User(email=f"{uuid4()}@race.example.com", password_hash="unused", role="rider")
            session.add(user)
            await session.flush()
            rider = Rider(user_id=user.id, capacity=capacity, current_load=0, is_online=True,
                          latitude=28.6139, longitude=77.2090, last_seen_at=datetime.now(timezone.utc))
            session.add(rider)
            riders.append((rider, user))
        await session.flush()
        await session.commit()
        return customer, restaurant, riders


async def make_order(session, customer, restaurant, status="READY", amount=25):
    order = Order(customer_id=customer.id, restaurant_id=restaurant.id, status=status,
                  payment_status="PENDING" if status == "PLACED" else "PAID",
                  subtotal=amount, total=amount, items=[],
                  delivery_latitude=28.62, delivery_longitude=77.21)
    session.add(order)
    await session.flush()
    return order


async def make_offer(session, order, rider, expires=None):
    offer = DispatchOffer(order_id=order.id, rider_id=rider.id, status="PENDING",
                          expires_at=expires or datetime.now(timezone.utc) + timedelta(seconds=30))
    session.add(offer)
    await session.commit()
    return offer


async def offer_accept(client, rider, user, offer):
    return await client.post(
        f"/api/riders/{rider.id}/offers/{offer.id}/accept",
        headers={"Authorization": f"Bearer {create_access_token(user.id, 'rider')}"},
    )


@pytest.mark.asyncio
async def test_two_workers_do_not_create_duplicate_offers(pg_redis_client):
    _, sessions, redis = pg_redis_client
    customer, restaurant, riders = await actors(sessions, rider_count=2)
    async with sessions() as session:
        order = await make_order(session, customer, restaurant)
        order_id = order.id
        await session.commit()
    for rider, _ in riders:
        await LocationService(redis).update(rider.id, 28.6139, 77.2090, 5, datetime.now(timezone.utc))
    await __import__("asyncio").gather(_dispatch(order_id), _dispatch(order_id))
    async with sessions() as session:
        count = await session.scalar(select(func.count()).select_from(DispatchOffer).where(
            DispatchOffer.order_id == order_id, DispatchOffer.status == "PENDING"))
        assert count == 1


@pytest.mark.asyncio
async def test_two_riders_racing_one_offer_cannot_double_assign(pg_redis_client):
    client, sessions, redis = pg_redis_client
    customer, restaurant, riders = await actors(sessions, rider_count=2)
    async with sessions() as session:
        order = await make_order(session, customer, restaurant)
        offer = await make_offer(session, order, riders[0][0])
    await redis.set(f"rider:{riders[0][0].id}:heartbeat", "1", ex=60)
    first, second = await __import__("asyncio").gather(
        offer_accept(client, *riders[0], offer),
        offer_accept(client, *riders[1], offer),
    )
    assert sorted([first.status_code, second.status_code]) == [200, 404]
    async with sessions() as session:
        stored = await session.get(Order, order.id)
        assert stored.rider_id == riders[0][0].id


@pytest.mark.asyncio
async def test_rider_can_accept_multiple_offers_up_to_capacity(pg_redis_client):
    client, sessions, redis = pg_redis_client
    customer, restaurant, riders = await actors(sessions, capacity=2)
    rider, user = riders[0]
    offers = []
    async with sessions() as session:
        for _ in range(2):
            order = await make_order(session, customer, restaurant)
            offers.append(await make_offer(session, order, rider))
    await redis.set(f"rider:{rider.id}:heartbeat", "1", ex=60)
    results = await __import__("asyncio").gather(*(offer_accept(client, rider, user, item) for item in offers))
    assert [result.status_code for result in results] == [200, 200]
    async with sessions() as session:
        current = await session.get(Rider, rider.id)
        assert current.current_load == 2


@pytest.mark.asyncio
async def test_accept_after_offer_expiry_is_rejected(pg_redis_client):
    client, sessions, redis = pg_redis_client
    customer, restaurant, riders = await actors(sessions)
    rider, user = riders[0]
    async with sessions() as session:
        order = await make_order(session, customer, restaurant)
        offer = await make_offer(session, order, rider, datetime.now(timezone.utc) - timedelta(seconds=2))
    await redis.set(f"rider:{rider.id}:heartbeat", "1", ex=60)
    response = await offer_accept(client, rider, user, offer)
    assert response.status_code == 409


@pytest.mark.asyncio
async def test_duplicate_payment_webhooks_are_idempotent(pg_redis_client, monkeypatch):
    client, sessions, _ = pg_redis_client
    customer, restaurant, _ = await actors(sessions, rider_count=0)
    async with sessions() as session:
        order = await make_order(session, customer, restaurant, status="PLACED")
        order_id = order.id
        await session.commit()
    from app.core.config import get_settings
    settings = get_settings()
    old_secret = settings.webhook_secret
    settings.webhook_secret = "race-test-secret"
    body = json.dumps({"id": str(uuid4()), "type": "payment.succeeded",
                       "data": {"order_id": str(order_id), "amount": 25}}, separators=(",", ":")).encode()
    timestamp = int(time.time())
    signature = hmac.new(settings.webhook_secret.encode(), str(timestamp).encode() + b"." + body,
                         hashlib.sha256).hexdigest()
    headers = {"Content-Type": "application/json", "X-Signature": f"t={timestamp},v1={signature}"}
    try:
        first, second = await __import__("asyncio").gather(
            client.post("/api/payments/webhook", content=body, headers=headers),
            client.post("/api/payments/webhook", content=body, headers=headers),
        )
        assert first.status_code == second.status_code == 200
    finally:
        settings.webhook_secret = old_secret


@pytest.mark.asyncio
async def test_duplicate_order_creation_with_same_key_returns_one_order(pg_redis_client):
    client, sessions, _ = pg_redis_client
    customer, restaurant, _ = await actors(sessions, rider_count=0)
    body = {"restaurant_id": str(restaurant.id), "items": [{"name": "Rice", "quantity": 1, "unit_price": 25}],
            "delivery_latitude": 28.62, "delivery_longitude": 77.21}
    headers = {"Authorization": f"Bearer {create_access_token(customer.id, 'customer')}",
               "Idempotency-Key": str(uuid4())}
    first, second = await __import__("asyncio").gather(
        client.post("/api/orders", json=body, headers=headers),
        client.post("/api/orders", json=body, headers=headers),
    )
    assert sorted([first.status_code, second.status_code]) == [200, 201]
    assert first.json()["id"] == second.json()["id"]


@pytest.mark.asyncio
async def test_concurrent_acceptance_never_exceeds_rider_capacity(pg_redis_client):
    client, sessions, redis = pg_redis_client
    customer, restaurant, riders = await actors(sessions, capacity=1)
    rider, user = riders[0]
    offers = []
    async with sessions() as session:
        for _ in range(2):
            order = await make_order(session, customer, restaurant)
            offers.append(await make_offer(session, order, rider))
    await redis.set(f"rider:{rider.id}:heartbeat", "1", ex=60)
    results = await __import__("asyncio").gather(*(offer_accept(client, rider, user, item) for item in offers))
    assert sorted(result.status_code for result in results) == [200, 409]
    async with sessions() as session:
        stored_rider = await session.get(Rider, rider.id)
        assigned = await session.scalar(select(func.count()).select_from(Order).where(Order.rider_id == rider.id))
        assert stored_rider.current_load == 1
        assert assigned == 1
