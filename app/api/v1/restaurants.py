from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session
from app.models import Restaurant

router = APIRouter(prefix="/restaurants", tags=["restaurants"])


@router.get("")
async def list_restaurants(session: AsyncSession = Depends(get_session)):
    restaurants = (await session.scalars(select(Restaurant).where(Restaurant.is_active.is_(True)))).all()
    return {"restaurants": [{"id": str(r.id), "name": r.name, "latitude": float(r.latitude),
                             "longitude": float(r.longitude)} for r in restaurants]}
