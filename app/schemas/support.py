from uuid import UUID

from pydantic import BaseModel, Field


class SupportRequest(BaseModel):
    order_id: UUID
    question: str = Field(min_length=1, max_length=2000)
