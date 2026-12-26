# Tomato Live

An API-only, modular FastAPI backend for authenticated food ordering, signed payment confirmation, asynchronous rider dispatch, Redis-backed rider location, SSE tracking, ETA, and order-grounded support. PostgreSQL is the system of record; Redis provides rider GEO/heartbeat state, event distribution, and the Celery broker.

## Architecture

```mermaid
flowchart LR
  Client --> API[FastAPI /api]
  API --> PG[(PostgreSQL)]
  API --> Redis[(Redis: GEO, heartbeat, Pub/Sub)]
  API -->|READY task| Broker[Celery / Redis]
  Broker --> Worker[Dispatch worker]
  Worker --> PG
  Worker --> Redis
  Client -->|SSE| API
  API -->|verified order and location events| Redis
  Redis --> API
```

The API owns validation, authorization, order and payment transactions, and SSE subscriptions. A separate Celery worker owns rider discovery and dispatch offer creation. The Redis heartbeat is authoritative for dispatch freshness; PostgreSQL remains authoritative for assignment and rider capacity.

The Celery worker uses the prefork pool and maintains one asyncio event loop per worker process. Its SQLAlchemy async engine pool is reset in each child after fork and disposed on normal shutdown, so asyncpg connections are never reused across event loops. Each task creates and closes its own `AsyncSession`; task completion does not close the worker's event loop.

## Technology and layout

- Python 3.12 container; FastAPI, Pydantic v2, SQLAlchemy 2 async, PostgreSQL, Alembic.
- Redis 7 GEO + TTL + Pub/Sub and Celery worker + beat.
- JWT HS256 access tokens; Argon2 password hashing.
- Tests: pytest, pytest-asyncio, httpx; SQLite for local request-flow tests and opt-in PostgreSQL/Redis coverage.

```text
app/
  api/v1/       auth, orders, riders, restaurants, payments, support, evaluation, admin
  core/         settings, auth, error envelopes, rate limiter
  db/           async session and declarative metadata
  models/       users, restaurants, riders, orders, offers, payments, events, keys
  realtime/     Redis event bus and SSE stream
  schemas/      request and response validation
  repositories/ order, rider, dispatch, payment persistence queries
  services/     order, location, ETA, payment verification, support
  workers/      Celery app, dispatch and expiration/recovery
alembic/        initial schema migration
scripts/        admin seed and end-to-end simulator
tests/          unit, API integration, opt-in concurrency environment check
```

## Data model

UUID primary keys are used for exposed entities. `users` hold role and password hashes; `restaurants` and `riders` reference their owning user. `orders` reference customer, restaurant, and optionally one assigned rider; JSON items and amounts are persisted with state/payment status and lifecycle timestamps. `dispatch_offers` have a unique `(order_id, rider_id)` pair and expiry/status indexes. `payments` and `webhook_events` have unique provider event IDs; `idempotency_keys` have a unique customer/key pair. `order_events` are append-only business event records. Foreign keys, amount/capacity checks, and query indexes protect core invariants.

## API

All routes are under `/api`. Interactive docs: `/docs`; schema: `/openapi.json`.

| Method | Path | Access / behavior |
|---|---|---|
| GET | `/api/health` | Database + Redis dependency check (200/503) |
| POST | `/api/auth/register` | Public customer/restaurant/rider registration |
| POST | `/api/auth/login` | Public credentials → bearer JWT |
| GET | `/api/auth/me` | Authenticated account |
| GET | `/api/restaurants` | List active restaurants |
| POST | `/api/orders` | Customer; requires `Idempotency-Key` |
| POST | `/api/orders/{id}/status` | Restaurant/rider/customer state transitions |
| GET | `/api/orders/{id}/track` | Owning customer/admin; SSE snapshot and updates |
| POST | `/api/riders/{id}/location` | Owning rider; timestamped location heartbeat |
| GET | `/api/riders/me` | Owning rider; discover rider profile ID after registration |
| GET | `/api/riders/{id}/offers` | Owning rider; exact `{offers:[{offer_id,order_id}]}` contract |
| POST | `/api/riders/{id}/offers/{offerId}/accept` | Atomic offer acceptance and capacity reservation |
| POST | `/api/payments/webhook` | HMAC-signed, replay-resistant payment event |
| POST | `/api/support/ask` | Owning customer; grounded response with deterministic fallback |
| POST | `/api/eval/actors` | Admin only and requires `ENABLE_EVAL_ENDPOINTS=true`; exact actor contract |
| GET | `/api/admin/metrics` | Admin operational order metrics |
| GET | `/api/admin/dispatch/metrics` | Admin offer metrics |
| GET | `/api/admin/riders/online` | Admin online rider list |

Errors use `{"error":{"code":"...","message":"...","details":{}}}`. Validation failures also use this envelope.

### Authentication

Register a customer:

```sh
curl -X POST http://localhost:8000/api/auth/register \
  -H 'Content-Type: application/json' \
  -d '{"email":"customer@example.com","password":"change-this-password"}'
```

Login with `POST /api/auth/login`, then send `Authorization: Bearer <access_token>`. Roles are `customer`, `restaurant`, `rider`, and `admin`. Admin is provisioned by `python -m scripts.seed`; registration cannot create an admin.

### Payment signing

The webhook validates `X-Signature: t=<unix_seconds>,v1=<hex>` as HMAC-SHA256 over the exact bytes `<timestamp>.<raw_request_body>`. Timestamp tolerance is configurable. Event IDs are unique; duplicate deliveries return the stored status. A matching amount and `PLACED` order are required before recording payment and accepting the order.

Example (Python):

```python
import hashlib, hmac, json, time
body = json.dumps({"id":"event_123","type":"payment.succeeded",
                   "data":{"order_id":"ORDER_UUID","amount":500}},
                  separators=(",", ":")).encode()
t = int(time.time())
v1 = hmac.new(b"your-webhook-secret", str(t).encode()+b"."+body,
              hashlib.sha256).hexdigest()
# Send body unchanged with X-Signature: t=<t>,v1=<v1>
```

### Order lifecycle and dispatch

New orders are `PLACED`. A valid successful payment event marks the order `ACCEPTED`. The restaurant changes it to `READY`, which enqueues a Celery task; the HTTP handler does not search for riders. The worker queries Redis GEO by distance, rejects missing/expired heartbeats and riders without remaining capacity, and offers to the nearest unused candidate for 30 seconds. Celery beat expires offers and requeues READY orders; worker tasks are late-acked and retried.

**Double assignment:** worker transactions lock the order; acceptance locks offer/order and uses conditional SQL updates requiring READY/unassigned order, pending/unexpired offer, and available rider capacity. An order has a single rider foreign key; database constraints protect the capacity range and duplicate order/rider offers. PostgreSQL row locks and atomic updates are required for production race guarantees.

**Late acceptance:** the expiry check uses database `now()` both during validation and the conditional offer update. An expired offer cannot be accepted and returns 409; expiration marks it EXPIRED and redispatches to another candidate. **Capacity:** a conditional `current_load < capacity` update reserves one slot within the assignment transaction. Delivery or cancellation before pickup releases it.

Dispatch radius and offer duration are configurable. Location data is written to Redis for every ping; PostgreSQL location/last-seen is sampled at most every 30 seconds. Redis heartbeats expire after the configured 60-second default; dispatch rejects stale riders even before the periodic worker marks their DB presence offline. Location updates are published for active assigned orders to Redis Pub/Sub for SSE.

### SSE and ETA

Use `curl -N -H 'Authorization: Bearer <token>' http://localhost:8000/api/orders/<uuid>/track`. The stream sends an initial `snapshot`, then order/rider events and heartbeat comments. Clients can reconnect and receive a new current snapshot. ETA uses haversine straight-line distance, a configurable average speed, and a road-distance multiplier; it is an approximation, not road routing, traffic-aware prediction, or a guaranteed delivery time.

### Grounded support

Support retrieves the authenticated customer's real order, recent events, rider coordinates (Redis first, then sampled database position), ETA, and deterministic delay category. With `OPENAI_API_KEY`, the service requests tool calls whose outputs are produced by backend data retrieval; otherwise it returns a deterministic answer. The model receives no unrestricted SQL access. Support never retrieves a different customer's order.

## Local setup

### Docker (recommended)

1. Copy `.env.example` to `.env`; replace `JWT_SECRET`, `WEBHOOK_SECRET`, and `ADMIN_PASSWORD` with unique values (`JWT_SECRET` at least 32 characters; admin password at least 12 characters). Never use sample values outside local development. Authentication and webhook processing fail closed if secrets are unset.
2. Start everything:

   ```sh
   docker compose up --build
   ```

   The API container waits for healthy PostgreSQL/Redis, runs `alembic upgrade head`, and starts Uvicorn. Compose starts PostgreSQL, Redis, API, Celery worker, and Celery beat. PostgreSQL and Redis data use named volumes.
3. In another terminal create the admin:

   ```sh
   docker compose exec api python -m scripts.seed
   ```

4. Check `http://localhost:8000/api/health` and `/docs`.

### Local Python

Python 3.12+ is required by the project. After PostgreSQL and Redis are available:

```sh
python -m venv .venv
# Activate .venv for your shell, then:
python -m pip install -r requirements.txt
alembic upgrade head
python -m scripts.seed
uvicorn app.main:app --reload
celery -A app.workers.celery_app:celery_app worker --loglevel=INFO
celery -A app.workers.celery_app:celery_app beat --loglevel=INFO
```

Run worker and beat in separate terminals. For commands not using Compose, set `DATABASE_URL`, `REDIS_URL`, and required secrets in the environment or `.env`.

### Configuration

See `.env.example`: `DATABASE_URL`, `REDIS_URL`, `JWT_SECRET`, `JWT_ALGORITHM`, `ACCESS_TOKEN_MINUTES`, `WEBHOOK_SECRET`, `WEBHOOK_TOLERANCE_SECONDS`, `ENABLE_EVAL_ENDPOINTS`, `DISPATCH_RADIUS_KM`, `RIDER_STALE_SECONDS`, `OFFER_EXPIRY_SECONDS`, `ETA_SPEED_KMH`, `OPENAI_API_KEY`, `OPENAI_MODEL`, rate-limit values, and admin seed credentials. Eval endpoints default disabled in application settings.

## Tests and simulator

```sh
python -m pytest
```

SQLite-backed unit/API tests cover security, validation, idempotent order handling, signed/replayed payment events, and RBAC. Seven executable PostgreSQL/Redis race tests cover duplicate worker dispatch, competing rider acceptance, rider capacity, expiration, payment replay, and duplicate order keys. They are skipped without dedicated live services; they still must be run against the production database/Redis versions before deployment.

Run simulator after setting up `.env`, creating admin, enabling eval endpoints, and starting both workers:

```sh
python -m scripts.simulator --orders 200 --riders 100 --restaurants 10 --customers 50
```

It creates eval actors, places and pays orders, marks them ready, posts rider pings at the configured interval, polls/accepts offers, and reports counts. Adjust `--orders`, `--ping-interval`, and `--offer-wait-seconds` for smaller local runs.

## Known limitations / production considerations

- This scaffold's local automated test suite uses SQLite; production correctness depends on PostgreSQL transaction semantics and needs the full PostgreSQL/Redis multi-worker race tests before deployment.
- Seven PostgreSQL/Redis concurrency scenarios are implemented under `tests/concurrency/`; they were skipped in this environment because dedicated `TEST_DATABASE_URL` and `TEST_REDIS_URL` services were not configured. Run them against isolated PostgreSQL and Redis instances before deployment.
- Rate limiting is per API process and in-memory, not a distributed Redis limiter. Put a shared gateway/Redis rate limiter in front of multi-replica deployments.
- DB location sampling and worker-based stale presence cleanup are deliberately coarse. Redis is required for dispatch eligibility; stale GEO members are ignored by heartbeat checks.
- Payment integration is a signed webhook contract, not a real payment-provider checkout/refund integration. Cancellation does not issue a refund.
- SSE reconnects resnapshot but do not persist event IDs / replay missed messages. Pub/Sub is ephemeral; durable `order_events` support audit, not replay delivery.
- OpenAI output remains model-generated prose even with verified tool results; review before production use and retain the deterministic fallback.
- ETA is a straight-line approximation and there is no road-routing provider, user email verification, refresh-token flow, password-reset flow, or production secrets manager.
- `LocalRateLimiter` is intentionally simple and should be replaced with a shared distributed limiter; no reverse proxy/TLS termination or CI workflow is included.
- Development Compose credentials are for local use only. Configure secrets, database backups, TLS, monitoring, migrations rollout, network policies, retention, and operational alerting before production.
