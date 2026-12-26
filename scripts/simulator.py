"""End-to-end load/lifecycle simulator; services must already be running."""
import argparse
import asyncio
import hashlib
import hmac
import json
import math
import os
import statistics
import time
from datetime import datetime, timezone

import httpx


async def main(args) -> None:
    base = args.base_url.rstrip("/")
    timeout = httpx.Timeout(45)
    async with httpx.AsyncClient(base_url=base, timeout=timeout) as client:
        admin_login = await client.post("/api/auth/login", json={
            "email": os.getenv("ADMIN_EMAIL", "admin@tomatolive.local"),
            "password": os.getenv("ADMIN_PASSWORD", ""),
        })
        admin_login.raise_for_status()
        admin_token = admin_login.json()["access_token"]
        headers = {"Authorization": f"Bearer {admin_token}"}
        actors_response = await client.post("/api/eval/actors", headers=headers, json={
            "riders": args.riders, "restaurants": args.restaurants, "customers": args.customers,
            "near": {"lat": args.lat, "lng": args.lng}, "rider_capacity": args.rider_capacity,
        })
        actors_response.raise_for_status()
        actors = actors_response.json()
        secret = os.getenv("WEBHOOK_SECRET", "whsec_aiopen_r2_test")
        stop_pings = asyncio.Event()
        ping_count = 0

        async def ping_riders():
            nonlocal ping_count
            while not stop_pings.is_set():
                observed = datetime.now(timezone.utc).isoformat()
                async def ping(actor):
                    token = actor["token"]
                    rider_offset = int(actor["id"].replace("-", "")[:4], 16) % 100 / 100000
                    latitude = args.lat + rider_offset + math.sin(ping_count / 10) * 0.0002
                    longitude = args.lng + rider_offset + math.cos(ping_count / 10) * 0.0002
                    await client.post(f"/api/riders/{actor['id']}/location",
                                      headers={"Authorization": f"Bearer {token}"},
                                      json={"lat": latitude, "lng": longitude, "accuracy": 5, "timestamp": observed})
                await asyncio.gather(*(ping(rider) for rider in actors["riders"]), return_exceptions=True)
                ping_count += 1
                try:
                    await asyncio.wait_for(stop_pings.wait(), timeout=args.ping_interval)
                except asyncio.TimeoutError:
                    pass

        pinger = asyncio.create_task(ping_riders())
        created_orders = []
        dispatch_seconds = []
        assignment_failures = 0
        assignment_ids = set()
        duplicate_assignment_violations = 0
        delivered = 0

        async def place_and_pay(index: int):
            customer = actors["customers"][index % len(actors["customers"])]
            restaurant = actors["restaurants"][index % len(actors["restaurants"])]
            auth = {"Authorization": f"Bearer {customer['token']}", "Idempotency-Key": f"sim-{time.time_ns()}-{index}"}
            response = await client.post("/api/orders", headers=auth, json={
                "restaurant_id": restaurant["id"],
                "items": [{"name": "Tomato bowl", "quantity": 1, "unit_price": 500}],
                "delivery_latitude": args.lat + 0.002, "delivery_longitude": args.lng + 0.002,
            })
            response.raise_for_status()
            order = response.json()
            raw = json.dumps({"id": f"sim-payment-{order['id']}", "type": "payment.succeeded",
                              "data": {"order_id": order["id"], "amount": 500}}, separators=(",", ":")).encode()
            timestamp = int(time.time())
            signature = hmac.new(secret.encode(), str(timestamp).encode() + b"." + raw, hashlib.sha256).hexdigest()
            payment = await client.post("/api/payments/webhook", content=raw, headers={
                "Content-Type": "application/json", "X-Signature": f"t={timestamp},v1={signature}",
            })
            payment.raise_for_status()
            ready = await client.post(f"/api/orders/{order['id']}/status",
                                      headers={"Authorization": f"Bearer {restaurant['token']}"},
                                      json={"status": "READY"})
            ready.raise_for_status()
            return order

        try:
            created_orders = await asyncio.gather(*(place_and_pay(i) for i in range(args.orders)))
            async def finish(order):
                nonlocal assignment_failures, delivered, duplicate_assignment_violations
                began = time.monotonic()
                for _ in range(args.offer_wait_seconds):
                    for rider in actors["riders"]:
                        offers = await client.get(f"/api/riders/{rider['id']}/offers",
                                                  headers={"Authorization": f"Bearer {rider['token']}"})
                        if offers.status_code != 200:
                            continue
                        selected = next((o for o in offers.json()["offers"] if o["order_id"] == order["id"]), None)
                        if selected:
                            accepted = await client.post(
                                f"/api/riders/{rider['id']}/offers/{selected['offer_id']}/accept",
                                headers={"Authorization": f"Bearer {rider['token']}"},
                            )
                            if accepted.status_code == 200:
                                if order["id"] in assignment_ids:
                                    duplicate_assignment_violations += 1
                                assignment_ids.add(order["id"])
                                dispatch_seconds.append(time.monotonic() - began)
                                for state in ("PICKED_UP", "DELIVERED"):
                                    transitioned = await client.post(
                                        f"/api/orders/{order['id']}/status",
                                        headers={"Authorization": f"Bearer {rider['token']}"},
                                        json={"status": state},
                                    )
                                    transitioned.raise_for_status()
                                delivered += 1
                                return
                    await asyncio.sleep(1)
                assignment_failures += 1

            await asyncio.gather(*(finish(order) for order in created_orders))
        finally:
            stop_pings.set()
            await pinger
        stats = await client.get("/api/admin/dispatch/metrics", headers=headers)
        stats.raise_for_status()
        online = await client.get("/api/admin/riders/online", headers=headers)
        online.raise_for_status()
        capacity_violations = sum(r["current_load"] > r["capacity"] for r in online.json()["riders"])
        print(json.dumps({
            "orders_created": len(created_orders), "orders_dispatched": len(assignment_ids),
            "orders_delivered": delivered, "assignment_failures": assignment_failures,
            "expired_offers": stats.json()["expired_offers"],
            "duplicate_assignment_violations": duplicate_assignment_violations,
            "rider_capacity_violations": capacity_violations,
            "average_dispatch_seconds": round(statistics.mean(dispatch_seconds), 3) if dispatch_seconds else None,
        }, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=os.getenv("API_BASE_URL", "http://localhost:8000"))
    parser.add_argument("--orders", type=int, default=200)
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--restaurants", type=int, default=10)
    parser.add_argument("--customers", type=int, default=50)
    parser.add_argument("--rider-capacity", type=int, default=2)
    parser.add_argument("--lat", type=float, default=28.6139)
    parser.add_argument("--lng", type=float, default=77.2090)
    parser.add_argument("--ping-interval", type=int, default=5)
    parser.add_argument("--offer-wait-seconds", type=int, default=45)
    asyncio.run(main(parser.parse_args()))
