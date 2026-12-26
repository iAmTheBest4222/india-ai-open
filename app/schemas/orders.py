from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field


class OrderItem(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    quantity: int = Field(ge=1, le=100)
    unit_price: float = Field(ge=0, le=100000)


class CreateOrderRequest(BaseModel):
    restaurant_id: UUID
    items: list[OrderItem] = Field(min_length=1, max_length=50)
    delivery_latitude: float = Field(ge=-90, le=90)
    delivery_longitude: float = Field(ge=-180, le=180)


class StatusRequest(BaseModel):
    status: Literal["ACCEPTED", "READY", "PICKED_UP", "DELIVERED", "CANCELLED"]


class OrderResponse(BaseModel):
    id: UUID
    status: str
    payment_status: str
    subtotal: float
    total: float
    rider_id: UUID | None = None
