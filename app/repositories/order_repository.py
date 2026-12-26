from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import IdempotencyKey, Order, Restaurant


class OrderRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def idempotency_record(self, customer_id: UUID, key: str, *, lock: bool = False) -> IdempotencyKey | None:
        statement = select(IdempotencyKey).where(
            IdempotencyKey.customer_id == customer_id, IdempotencyKey.key == key
        )
        if lock:
            statement = statement.with_for_update()
        return await self.session.scalar(statement)

    async def restaurant(self, restaurant_id: UUID) -> Restaurant | None:
        return await self.session.get(Restaurant, restaurant_id)

    async def order(self, order_id: UUID) -> Order | None:
        return await self.session.get(Order, order_id)
