from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DispatchOffer


class DispatchRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def pending_for_rider(self, rider_id: UUID) -> list[DispatchOffer]:
        result = await self.session.scalars(select(DispatchOffer).where(
            DispatchOffer.rider_id == rider_id, DispatchOffer.status == "PENDING",
            DispatchOffer.expires_at > func.now(),
        ))
        return list(result.all())
