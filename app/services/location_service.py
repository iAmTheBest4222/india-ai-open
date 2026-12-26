import json
from datetime import datetime, timezone
from uuid import UUID

from redis.asyncio import Redis

from app.core.config import get_settings


class LocationService:
    def __init__(self, redis: Redis):
        self.redis = redis

    @staticmethod
    def key(rider_id: UUID) -> str:
        return f"rider:{rider_id}:location"

    async def update(self, rider_id: UUID, lat: float, lng: float, accuracy: float, observed_at: datetime) -> None:
        stamp = datetime.now(timezone.utc).timestamp()
        payload = {"lat": lat, "lng": lng, "accuracy": accuracy, "timestamp": observed_at.isoformat(), "seen": stamp}
        pipe = self.redis.pipeline()
        pipe.geoadd("riders:geo", [lng, lat, str(rider_id)])
        pipe.set(self.key(rider_id), json.dumps(payload), ex=get_settings().rider_stale_seconds * 2)
        pipe.set(f"rider:{rider_id}:heartbeat", str(stamp), ex=get_settings().rider_stale_seconds)
        await pipe.execute()

    async def get(self, rider_id: UUID) -> dict | None:
        value = await self.redis.get(self.key(rider_id))
        return json.loads(value) if value else None

    async def nearby(self, lat: float, lng: float, radius_km: float) -> list[tuple[str, float]]:
        results = await self.redis.geosearch(
            "riders:geo", longitude=lng, latitude=lat, radius=radius_km, unit="km",
            sort="ASC", withdist=True,
        )
        return [(str(row[0]), float(row[1])) for row in results]


async def get_redis() -> Redis:
    from app.core.config import get_settings
    return Redis.from_url(get_settings().redis_url, decode_responses=True)
