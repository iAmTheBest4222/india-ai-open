# Project Plan

**Status**: Approved
**Created**: 2026-12-26
**Mode**: NEW

---

## 1. Project Overview

**Goal**: Build Tomato Live as a modular Python backend for food ordering, payment confirmation, rider dispatch and tracking, and grounded customer support, with a separate Celery dispatch worker. Every module is independently testable.

**App Type**: API only

**API Login**: Yes

**Mode**: NEW

**Deployment Plan**: No deployment plan found

---

## 2. Tomato Live API — backend

| Component | Technology |
|-----------|-----------|
| **Language** | Python |
| **Runtime** | CPython |
| **Framework** | FastAPI |
| **Package Manager** | pip |
| **Test Runner** | pytest |
| **Mocking Library** | unittest.mock |
| **Test Command** | `python -m pytest` |
| **Orchestration** | docker-compose |

The API is a modular monolith with versioned route modules, Pydantic v2 schemas, async SQLAlchemy persistence, Alembic migrations, and explicit service/repository boundaries. It owns the order lifecycle, payment webhook validation and idempotency, rider location ingestion, SSE tracking, ETA calculation, grounded support tools with deterministic fallback, and the exact evaluation contracts. Authentication login returns a signed JWT access token for subsequent bearer-authenticated requests. All API errors use the required envelope: `{"error":{"code":"ERROR_CODE","message":"Human readable message","details":{}}}`; internal exceptions and stack traces are never exposed. Critical order and payment transitions are transactional and protected against duplicate requests and concurrent state changes. Redis provides rider GEO/availability data and event distribution; frequent location pings avoid unnecessary PostgreSQL writes.

---

## 3. Tomato Live Dispatch Worker — worker

| Component | Technology |
|-----------|-----------|
| **Language** | Python |
| **Runtime** | CPython |
| **Framework** | Celery |
| **Package Manager** | pip |
| **Test Runner** | pytest |
| **Mocking Library** | unittest.mock |
| **Test Command** | `python -m pytest` |
| **Orchestration** | docker-compose |

The separate Celery worker uses Redis as its broker and dispatches READY orders asynchronously. It searches nearby eligible riders, issues 30-second offers, expires and retries offers, and recovers safely from duplicate tasks or worker restarts. PostgreSQL transactions, row locks, conditional updates, and constraints protect assignment and rider-capacity invariants; Redis is not the sole concurrency safeguard.

---

## 4. Services Required

| Azure Service | Role in App | Environment Variable | Default Value (Local) | Classification |
|---------------|------------|---------------------|----------------------|----------------|
| Azure Database for PostgreSQL Flexible Server | Primary relational store for users, restaurants, riders, orders, offers, payments, idempotency keys, webhook records, and order events | `DATABASE_URL` | `postgresql://${POSTGRES_USER}:${POSTGRES_PASSWORD}@localhost:5432/tomato_live` | Essential |
| Azure Managed Redis | Rider GEO/availability and expiry, SSE event distribution, and Celery broker | `REDIS_URL` | `redis://localhost:6379` | Essential |

The local development stack uses PostgreSQL and Redis containers. Optional OpenAI support is configured through `OPENAI_API_KEY`; it is an enhancement with a deterministic fallback, not a required Azure resource. No file or object storage is required.

---

## 5. Prerequisites

### Run

| Tool | Service(s) | Installed | Version |
|------|------------|-----------|---------|
| Python interpreter | Tomato Live API; Tomato Live Dispatch Worker | ❓ | 3.10.11 (requires 3.12+) |
| pip | Tomato Live API; Tomato Live Dispatch Worker | ✅ | 26.2.1 |

### Debug

| Tool | Service(s) | Installed | Version |
|------|------------|-----------|---------|
| Docker | Tomato Live API; Tomato Live Dispatch Worker; PostgreSQL; Redis | ✅ | 29.5.3 |
| Docker Compose | Tomato Live API; Tomato Live Dispatch Worker; PostgreSQL; Redis | ✅ | v5.1.4 |
| VS Code Python extension (`ms-python.python`) | Tomato Live API; Tomato Live Dispatch Worker | ✅ | 2026.15.2026121701 |

The detected interpreter is Python 3.10.11, below the required Python 3.12+; install or select a compatible interpreter before running the project. Double-check any ❓ prerequisites before proceeding.

---

## 6. Design System & UI

**Component Library**: Not applicable — this is an API-only backend with no frontend or user interface.

**UI Design**: No browser UI is in scope. API documentation is served through FastAPI's OpenAPI `/docs` interface.

---

## 7. Project Structure

```text
tomato-live/
├── .azure/
│   └── project-plan.md
├── app/
│   ├── main.py
│   ├── api/
│   │   ├── router.py
│   │   └── v1/
│   │       ├── auth.py
│   │       ├── orders.py
│   │       ├── riders.py
│   │       ├── restaurants.py
│   │       ├── payments.py
│   │       ├── support.py
│   │       └── evaluation.py
│   ├── core/
│   │   ├── config.py
│   │   ├── security.py
│   │   ├── dependencies.py
│   │   └── exceptions.py
│   ├── db/
│   │   ├── base.py
│   │   └── session.py
│   ├── models/
│   ├── schemas/
│   ├── repositories/
│   ├── services/
│   ├── realtime/
│   ├── utils/
│   └── workers/
│       ├── celery_app.py
│       ├── dispatch_worker.py
│       └── maintenance_worker.py
├── alembic/
│   └── versions/
├── scripts/
│   ├── seed.py
│   └── simulator.py
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── concurrency/
│   └── evaluation/
├── .env.example
├── Dockerfile
├── docker-compose.yml
├── alembic.ini
├── requirements.txt
└── README.md
```

---

## 8. Route Definitions

| # | Method | Path | Description | Request Body | Response Body | Status Codes |
|---|--------|------|-------------|-------------|--------------|-------------|
| 1 | GET | `/api/health` | Health check for API and required dependencies | — | `{ status, services }` | 200, 503 |
| 2 | POST | `/api/auth/register` | Register an account | Account fields | `{ id, email, role }` | 201, 409, 422 |
| 3 | POST | `/api/auth/login` | Authenticate and issue a JWT access token | `{ email, password }` | `{ access_token, token_type: "bearer", account }` | 200, 401, 422 |
| 4 | GET | `/api/auth/me` | Return the current account | — | `{ id, email, role }` | 200, 401 |
| 5 | POST | `/api/orders` | Create an order using a mandatory idempotency key | Restaurant, items, delivery location | Order summary and status | 201, 409, 422 |
| 6 | POST | `/api/orders/{id}/status` | Apply a permitted order state transition and record an event | `{ status }` | Updated order and status | 200, 403, 404, 409, 422 |
| 7 | GET | `/api/orders/{id}/track` | Stream initial and subsequent order/rider updates over SSE | — | `text/event-stream` | 200, 401, 403, 404 |
| 8 | POST | `/api/riders/{id}/location` | Ingest a rider location ping and refresh availability | `{ lat, lng, accuracy, timestamp }` | `{ accepted, last_seen_at }` | 200, 403, 404, 422 |
| 9 | GET | `/api/riders/{id}/offers` | List pending dispatch offers for the rider | — | `{ offers: [{ offer_id, order_id }] }` | 200, 403, 404 |
| 10 | POST | `/api/riders/{id}/offers/{offerId}/accept` | Accept a current offer with transactional assignment and capacity checks | — | `{ offer_id, order_id, status }` | 200, 403, 404, 409 |
| 11 | POST | `/api/payments/webhook` | Verify, deduplicate, and transactionally process a payment event | Provider event JSON and signature header | `{ received, event_id, status }` | 200, 400, 401, 409, 422 |
| 12 | POST | `/api/support/ask` | Return an order-grounded support answer with available supporting data | `{ order_id, question }` | `{ answer, order_status, eta_minutes, delay_reason, supporting_data }` | 200, 401, 403, 404, 422 |
| 13 | POST | `/api/eval/actors` | Create database-backed evaluation actors and usable tokens | `{ riders, restaurants, customers, near, rider_capacity }` | `{ riders: [{ id, token, capacity }], restaurants: [{ id, token }], customers: [{ id, token }] }` | 201, 403, 422 |
| 14 | GET | `/api/admin/metrics` | Return operational order metrics | — | Metrics object | 200, 403 |
| 15 | GET | `/api/admin/dispatch/metrics` | Return dispatch, offer-expiry, and timing metrics | — | Dispatch metrics object | 200, 403 |
| 16 | GET | `/api/admin/riders/online` | List currently online riders | — | `{ riders: [...] }` | 200, 403 |

Evaluation endpoints are enabled by configuration and preserve the required evaluation response field names. Optional admin metrics are included as an operational enhancement.

---

## 9. Next Steps

1. Run **azure-project-scaffold** to execute this plan
2. Validate the scaffold by applying Alembic migrations, running unit/integration/concurrency tests, and exercising the documented API contracts
3. Start the local API, PostgreSQL, Redis, and Celery worker with Docker Compose; verify health and dispatch behavior
4. Run the **azure-deploy** workflow only when ready to provision and deploy Azure infrastructure
