import hashlib
import hmac
import json
import time

import pytest


@pytest.mark.asyncio
async def test_register_login_order_and_signed_payment_flow(client, monkeypatch):
    from app.core.config import get_settings
    settings = get_settings()
    settings.jwt_secret = "integration-test-jwt-secret-32-characters"
    settings.webhook_secret = "test-webhook"
    settings.enable_eval_endpoints = True

    restaurant = await client.post("/api/auth/register", json={
        "email": "shop@example.com", "password": "restaurant-password", "role": "restaurant",
        "name": "Tomato Kitchen", "latitude": 28.61, "longitude": 77.20,
    })
    assert restaurant.status_code == 201, restaurant.text
    customer = await client.post("/api/auth/register", json={
        "email": "person@example.com", "password": "customer-password", "role": "customer",
    })
    assert customer.status_code == 201
    login = await client.post("/api/auth/login", json={
        "email": "person@example.com", "password": "customer-password",
    })
    assert login.status_code == 200
    token = login.json()["access_token"]
    restaurant_id = (await client.get("/api/restaurants")).json()["restaurants"][0]["id"]

    payload = {
        "restaurant_id": restaurant_id,
        "items": [{"name": "Noodles", "quantity": 2, "unit_price": 12.5}],
        "delivery_latitude": 28.62, "delivery_longitude": 77.21,
    }
    headers = {"Authorization": f"Bearer {token}", "Idempotency-Key": "order-test-key"}
    created = await client.post("/api/orders", json=payload, headers=headers)
    assert created.status_code == 201, created.text
    order = created.json()
    assert order["status"] == "PLACED"
    replay = await client.post("/api/orders", json=payload, headers=headers)
    assert replay.status_code == 200
    assert replay.json()["id"] == order["id"]
    conflict = await client.post("/api/orders", json={**payload, "delivery_latitude": 28.63}, headers=headers)
    assert conflict.status_code == 409

    webhook = {"id": "event-test-1", "type": "payment.succeeded",
               "data": {"order_id": order["id"], "amount": 25.0}}
    raw = json.dumps(webhook, separators=(",", ":")).encode()
    timestamp = int(time.time())
    digest = hmac.new(settings.webhook_secret.encode(), str(timestamp).encode() + b"." + raw, hashlib.sha256).hexdigest()
    result = await client.post("/api/payments/webhook", content=raw,
                               headers={"Content-Type": "application/json",
                                        "X-Signature": f"t={timestamp},v1={digest}"})
    assert result.status_code == 200, result.text
    assert result.json()["status"] == "PROCESSED"
    replay_event = await client.post("/api/payments/webhook", content=raw,
                                     headers={"Content-Type": "application/json",
                                              "X-Signature": f"t={timestamp},v1={digest}"})
    assert replay_event.status_code == 200
    assert replay_event.json()["event_id"] == "event-test-1"
    restaurant_login = await client.post("/api/auth/login", json={
        "email": "shop@example.com", "password": "restaurant-password",
    })
    ready = await client.post(f"/api/orders/{order['id']}/status", json={"status": "READY"},
                              headers={"Authorization": f"Bearer {restaurant_login.json()['access_token']}"})
    assert ready.status_code == 200, ready.text
    illegal = await client.post(f"/api/orders/{order['id']}/status", json={"status": "ACCEPTED"},
                                headers={"Authorization": f"Bearer {restaurant_login.json()['access_token']}"})
    assert illegal.status_code == 409
    me = await client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200


@pytest.mark.asyncio
async def test_error_envelope_and_admin_role_boundary(client):
    invalid = await client.get("/api/auth/me")
    assert invalid.status_code == 401
    assert set(invalid.json()) == {"error"}
    user = await client.post("/api/auth/register", json={
        "email": "customer2@example.com", "password": "long-enough-pass", "role": "customer",
    })
    login = await client.post("/api/auth/login", json={
        "email": "customer2@example.com", "password": "long-enough-pass",
    })
    token = login.json()["access_token"]
    protected = await client.get("/api/admin/metrics", headers={"Authorization": f"Bearer {token}"})
    assert protected.status_code == 403
