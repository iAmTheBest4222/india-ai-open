from datetime import datetime, timezone
from math import cos, radians
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.dependencies import require_roles
from app.core.exceptions import AppError
from app.core.security import create_access_token, hash_password
from app.db.session import get_session
from app.models import Restaurant, Rider, User
from app.schemas.riders import EvalActorsRequest
from app.services.location_service import LocationService, get_redis

router = APIRouter(prefix="/eval", tags=["evaluation"])


@router.post("/actors", status_code=201)
async def create_actors(
    body: EvalActorsRequest, session: Annotated[AsyncSession, Depends(get_session)],
    _: Annotated[User, Depends(require_roles("admin"))],
):
    if not get_settings().enable_eval_endpoints:
        raise AppError(404, "NOT_FOUND", "Evaluation endpoints are disabled.")
    lat = body.near.get("lat")
    lng = body.near.get("lng")
    if lat is None or lng is None or not -90 <= lat <= 90 or not -180 <= lng <= 180:
        raise AppError(422, "VALIDATION_ERROR", "near must include valid lat and lng.")
    password = hash_password(str(uuid4()))
    riders, restaurants, customers = [], [], []
    redis = await get_redis()
    try:
        for index in range(body.riders):
            user = User(email=f"eval-rider-{uuid4()}@tomatolive.local", password_hash=password, role="rider")
            session.add(user)
            await session.flush()
            offset = (index % 20) * 0.0001
            rider_lat = max(-90, min(90, lat + offset))
            rider_lng = max(-180, min(180, lng + offset / max(0.2, cos(radians(lat)))))
            rider = Rider(user_id=user.id, capacity=body.rider_capacity, current_load=0,
                          is_online=True, last_seen_at=datetime.now(timezone.utc),
                          latitude=rider_lat, longitude=rider_lng)
            session.add(rider)
            await session.flush()
            await LocationService(redis).update(rider.id, rider_lat, rider_lng, 5, datetime.now(timezone.utc))
            riders.append({"id": str(rider.id), "token": create_access_token(user.id, "rider"), "capacity": body.rider_capacity})
        for index in range(body.restaurants):
            user = User(email=f"eval-restaurant-{uuid4()}@tomatolive.local", password_hash=password, role="restaurant")
            session.add(user)
            await session.flush()
            restaurant = Restaurant(user_id=user.id, name=f"Evaluation Restaurant {index + 1}",
                                    latitude=lat, longitude=lng, is_active=True)
            session.add(restaurant)
            await session.flush()
            restaurants.append({"id": str(restaurant.id), "token": create_access_token(user.id, "restaurant")})
        for _ in range(body.customers):
            user = User(email=f"eval-customer-{uuid4()}@tomatolive.local", password_hash=password, role="customer")
            session.add(user)
            await session.flush()
            customers.append({"id": str(user.id), "token": create_access_token(user.id, "customer")})
        await session.commit()
        return {"riders": riders, "restaurants": restaurants, "customers": customers}
    except Exception:
        await session.rollback()
        raise
    finally:
        await redis.aclose()
