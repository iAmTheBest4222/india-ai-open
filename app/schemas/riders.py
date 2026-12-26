from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class LocationRequest(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    accuracy: float = Field(ge=0, le=10000)
    timestamp: datetime


class OfferSummary(BaseModel):
    offer_id: UUID
    order_id: UUID


class OffersResponse(BaseModel):
    offers: list[OfferSummary]


class EvalActorsRequest(BaseModel):
    riders: int = Field(ge=0, le=500)
    restaurants: int = Field(ge=0, le=100)
    customers: int = Field(ge=0, le=500)
    near: dict[str, float]
    rider_capacity: int = Field(default=2, ge=1, le=20)
