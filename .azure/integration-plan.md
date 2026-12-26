# Integration hand-off

- **Project**: API-only Tomato Live; no frontend/client scaffold.
- **Backend folder**: workspace root (`app/`).
- **API run**: `uvicorn app.main:app --host 0.0.0.0 --port 8000`; Docker entrypoint runs `alembic upgrade head` first.
- **Worker**: `celery -A app.workers.celery_app:celery_app worker --loglevel=INFO`; beat: same app with `beat`.
- **Build/install**: `python -m pip install -r requirements.txt`; Python 3.12+.
- **Health**: `GET /api/health`; OpenAPI docs: `/docs`.
- **API routes**: `GET /api/health`; `POST /api/auth/register`; `POST /api/auth/login`; `GET /api/auth/me`; `GET /api/restaurants`; `POST /api/orders`; `POST /api/orders/{id}/status`; `GET /api/orders/{id}/track`; `GET /api/riders/me`; `POST /api/riders/{id}/location`; `GET /api/riders/{id}/offers`; `POST /api/riders/{id}/offers/{offerId}/accept`; `POST /api/payments/webhook`; `POST /api/support/ask`; `POST /api/eval/actors`; `GET /api/admin/metrics`; `GET /api/admin/dispatch/metrics`; `GET /api/admin/riders/online`.
- **Database**: PostgreSQL; async SQLAlchemy 2; Alembic migrations in `alembic/versions`; `DATABASE_URL`. Apply via `alembic upgrade head`.
- **Redis**: GEO/heartbeat/PubSub/Celery broker via `REDIS_URL`.
- **Frontend**: none; no client package, dev/build command, mock API seam, mock data, or shared client types.
- **Seed data**: no application seed data; `python -m scripts.seed` creates only the configured admin user. No migration seed data.
- **Essential services**: PostgreSQL (primary persistence), Redis (location, availability, event bus, Celery broker).
- **Enhancement**: OpenAI support via optional `OPENAI_API_KEY`; deterministic grounded fallback works without it.
- **Verification**: `python -m pytest -q` → 8 passed, 7 skipped (seven PostgreSQL/Redis race tests are implemented under `tests/concurrency/` and require configured live test services); SQLite Alembic upgrade and healthy SQLite+Redis health check passed. Docker Compose syntax passed; Docker engine was unavailable in the scaffold environment.
- **Integration scope**: Backend APIs already implemented; no frontend exists. Re-run live PostgreSQL/Redis integration and end-to-end verification when services are available.
