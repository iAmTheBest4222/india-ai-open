from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Rider


class RiderRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def by_id(self, rider_id: UUID) -> Rider | None:
        return await self.session.scalar(select(Rider).where(Rider.id == rider_id))

    async def by_user_id(self, user_id: UUID) -> Rider | None:
        return await self.session.scalar(select(Rider).where(Rider.user_id == user_id))
