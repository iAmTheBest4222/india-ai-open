from celery import Celery

from app.core.config import get_settings

settings = get_settings()
celery_app = Celery(
    "tomato_live", broker=settings.redis_url, backend=settings.redis_url,
    include=["app.workers.dispatch_worker"],
)
celery_app.conf.update(
    worker_pool="prefork",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    beat_schedule={
        "expire-and-recover-dispatch": {
            "task": "app.workers.dispatch_worker.expire_and_recover",
            "schedule": 10.0,
        },
    },
)

# Import task module so worker, beat, and inspection all register the same tasks.
from app.workers import dispatch_worker as _dispatch_worker  # noqa: E402,F401
