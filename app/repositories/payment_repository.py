from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import WebhookEvent


class PaymentRepository:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def webhook_event(self, provider_event_id: str) -> WebhookEvent | None:
        return await self.session.scalar(select(WebhookEvent).where(
            WebhookEvent.provider_event_id == provider_event_id
        ))
