import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Response
from sqlalchemy import text

from app.api.router import api_router
from app.core.config import get_settings
from app.core.exceptions import install_exception_handlers
from app.db.session import engine
from app.services.location_service import get_redis

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger("tomato_live")


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await engine.dispose()


app = FastAPI(title=get_settings().app_name, version="1.0.0", lifespan=lifespan)
install_exception_handlers(app)
app.include_router(api_router)


@app.get("/api/health", tags=["operations"])
async def health(response: Response):
    services = {"database": "healthy", "redis": "healthy"}
    try:
        from app.db.session import SessionLocal
        async with SessionLocal() as session:
            await session.execute(text("SELECT 1"))
    except Exception:
        logger.exception("Database health check failed")
        services["database"] = "unhealthy"
    redis = await get_redis()
    try:
        await redis.ping()
    except Exception:
        services["redis"] = "unhealthy"
    finally:
        await redis.aclose()
    healthy = all(value == "healthy" for value in services.values())
    if not healthy:
        response.status_code = 503
    return {"status": "ok" if healthy else "degraded", "services": services}
