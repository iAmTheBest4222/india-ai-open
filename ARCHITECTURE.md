# Tomato Live Architecture

Tomato Live is an API-only food-order backend. It uses FastAPI for HTTP and server-sent events, PostgreSQL for durable application state, Redis for rider location and transient messaging, and Celery for asynchronous dispatch work.

## High-Level Architecture

<!-- mermaid-checked: no \n, no em-dash/en-dash, no {} in labels, subgraphs are id["label"], arrows are -->|"label"|, all subgraphs closed by end, ids unique -->
```mermaid
flowchart TD
    subgraph HClients["Clients"]
        HClient["Customer, restaurant, rider, admin"]
    end
    subgraph HApplication["Application processes"]
        HApi["FastAPI API"]
        HWorker["Celery dispatch worker"]
        HBeat["Celery Beat"]
    end
    subgraph HData["Data and messaging"]
        HPostgres[("PostgreSQL")]
        HRedis[("Redis GEO, TTL, Pub/Sub, broker")]
    end
    subgraph HExternal["Optional external service"]
        HOpenAI["OpenAI API"]
    end

    HClient -->|"HTTP requests and SSE"| HApi
    HApi -->|"async SQLAlchemy"| HPostgres
    HApi -->|"location, availability, events"| HRedis
    HApi -->|"dispatch task enqueue"| HRedis
    HBeat -->|"scheduled task enqueue"| HRedis
    HRedis -->|"queued tasks"| HWorker
    HWorker -->|"transactional queries"| HPostgres
    HWorker -->|"GEO lookup and events"| HRedis
    HRedis -->|"Pub/Sub updates"| HApi
    HApi -->|"optional grounded support request"| HOpenAI
    HOpenAI -->|"optional generated answer"| HApi
```

## Component Relationships

The API routers call authentication dependencies and application services, and use async SQLAlchemy sessions and repositories for durable state. Both the API and worker publish events through Redis; the API consumes order channels for SSE.

<!-- mermaid-checked: no \n, no em-dash/en-dash, no {} in labels, subgraphs are id["label"], arrows are -->|"label"|, all subgraphs closed by end, ids unique -->
```mermaid
flowchart LR
    subgraph CHttp["HTTP layer"]
        CRoutes["FastAPI routers"]
        CAuth["JWT and role dependencies"]
        CRealtime["Event bus and SSE"]
    end
    subgraph CLogic["Application logic"]
        COrderService["Order handling"]
        CPaymentService["Payment verification"]
        CLocationService["Rider location"]
        CSupportService["Grounded support"]
        CDispatch["Celery dispatch tasks"]
        CBeat["Celery Beat schedule"]
    end
    subgraph CDataAccess["Data access"]
        CSession["Async SQLAlchemy sessions"]
        CRepositories["Repositories and ORM models"]
    end
    subgraph CInfrastructure["Infrastructure"]
        CPostgres[("PostgreSQL")]
        CRedis[("Redis")]
        COpenAI["Optional OpenAI API"]
    end

    CRoutes -->|"authentication"| CAuth
    CRoutes -->|"order operations"| COrderService
    CRoutes -->|"webhook validation"| CPaymentService
    CRoutes -->|"location updates"| CLocationService
    CRoutes -->|"support questions"| CSupportService
    CRoutes -->|"database access"| CSession
    CRoutes -->|"publish and stream events"| CRealtime
    COrderService -->|"idempotency and order queries"| CRepositories
    CPaymentService -->|"payment and event records"| CRepositories
    CLocationService -->|"GEO and heartbeat keys"| CRedis
    CSupportService -->|"verified order data"| CRepositories
    CSupportService -->|"rider snapshot and heartbeat"| CRedis
    CSupportService -->|"optional model request"| COpenAI
    CSession -->|"async transactions"| CPostgres
    CRepositories -->|"ORM queries"| CPostgres
    CBeat -->|"scheduled messages"| CRedis
    CRedis -->|"queued tasks"| CDispatch
    CDispatch -->|"locked state changes"| CRepositories
    CDispatch -->|"rider lookup and publish"| CRedis
    CDispatch -->|"order notifications"| CRealtime
    CRealtime -->|"Pub/Sub"| CRedis
```

| Component | Layer | Type | Responsibility |
|---|---|---|---|
| FastAPI routers | HTTP | Route handlers | Validate requests and coordinate database, services, authorization, and SSE. |
| JWT and role dependencies | HTTP | Dependencies | Decode bearer tokens, load the user, and enforce role and ownership checks. |
| Order handling | Application | Service | Calculate request digest and create an idempotent order transaction with its event. |
| Payment verification | Application | Service | Verify webhook signature, timestamp, and payment amount before recording payment state. |
| Rider location | Application | Service | Write rider coordinates and freshness keys to Redis; the route samples location into PostgreSQL. |
| Grounded support | Application | Service | Assemble order facts, events, location, and ETA; optionally call OpenAI and otherwise use deterministic text. |
| Celery dispatch tasks | Background | Worker tasks | Create offers, expire offers, mark stale riders offline, and re-enqueue eligible orders. |
| Celery Beat schedule | Background | Scheduler | Enqueue periodic expiration and recovery work. |
| Async SQLAlchemy sessions | Data access | Session factory | Provide request/task-scoped async sessions and transaction boundaries. |
| Repositories and ORM models | Data access | Persistence | Query and represent the tables used by order, rider, dispatch, and payment flows. |
| Event bus and SSE | Realtime | Publisher and stream | Publish order events to Redis and stream current snapshots and Pub/Sub updates to clients. |

### Component Responsibilities

| Component | Responsibility |
|---|---|
| **FastAPI** | Exposes authentication, restaurant, order, rider, payment webhook, support, evaluation, admin, and health routes. It validates requests, enforces bearer-token and role/ownership checks, accesses PostgreSQL asynchronously, publishes Redis events, and streams order updates over SSE. |
| **PostgreSQL** | Durable source of truth for users, restaurants, riders, orders, offers, payments, idempotency records, webhook event records, and order events. Transactions, foreign keys, unique indexes, check constraints, and row locks protect state changes. |
| **Redis** | Stores rider GEO entries, location snapshots, and expiring heartbeats; transports Pub/Sub events; and serves as Celery broker and result backend. Pub/Sub and location keys are transient rather than durable history. |
| **Celery Worker** | Processes dispatch tasks outside the HTTP request. It finds nearby eligible riders, creates time-limited offers, and runs expiration/recovery work. It uses a prefork pool with a persistent asyncio loop per worker process. |
| **Celery Beat** | Enqueues the `expire-and-recover-dispatch` task every 10 seconds. The task name and cadence are defined in the Celery application configuration. |

### Data Storage and External Service

PostgreSQL stores business state; Redis provides fast location lookup, expiring rider availability, event distribution, and the Celery transport. The support service can call the OpenAI API when configured. Its prompts use backend-produced order facts and tool results; when the provider is not configured or a call fails, the code returns a deterministic answer.

### Technology Stack Summary

| Layer | Technology | Version | Purpose |
|---|---|---|---|
| Runtime | Python | 3.12 container | Runs the API, worker, Beat, and migrations. |
| HTTP API | FastAPI | 0.115.12 | Async HTTP routes and OpenAPI. |
| Validation | Pydantic | 2.10.6 | Request and response schemas. |
| ORM | SQLAlchemy | 2.0.38 | Async sessions, models, queries, and transactions. |
| PostgreSQL driver | asyncpg | 0.30.0 | Async PostgreSQL connections. |
| Migrations | Alembic | 1.15.1 | Applies schema revisions at API container startup. |
| Database | PostgreSQL | 16 in Compose | Durable application state. |
| Cache and broker client | Redis | 5.2.1 client; Redis 7.4 in Compose | GEO, TTL, Pub/Sub, Celery broker and result backend. |
| Task processing | Celery | 5.4.0 | Dispatch and recovery tasks. |
| Authentication | PyJWT and pwdlib | 2.10.1 and 0.2.1 | JWT creation/validation and password hashing. |
| Optional AI client | OpenAI Python SDK | 1.65.2 | Optional support-answer generation. |
| Tests | pytest and pytest-asyncio | 8.3.5 and 0.25.3 | Automated tests. |

### Technology Choices and Trade-offs

- **FastAPI, Pydantic, and async SQLAlchemy** keep request validation and I/O asynchronous. The API and worker share the same settings and SQLAlchemy session factory, while the worker owns its event loop and resets the inherited engine pool after fork.
- **PostgreSQL** is authoritative for assignments and capacity. This supports transactional concurrency guarantees, but race behavior depends on PostgreSQL semantics rather than only SQLite tests.
- **Redis GEO and TTL keys** make nearby-rider discovery and freshness checks inexpensive. Redis availability is required for dispatch eligibility and real-time updates; Redis Pub/Sub is ephemeral and is not an event-replay store.
- **Celery** separates dispatch from the request path and retries/recovery address lost or repeated work. The result is asynchronous behavior: a READY order is queued and assigned later rather than during the HTTP request.
- **SSE** provides server-to-client updates without a bidirectional connection. Reconnecting clients receive a current snapshot; Pub/Sub does not replay missed events.
- **Optional OpenAI support** can produce natural-language answers but adds an external network dependency. Deterministic backend-derived answers remain available as a fallback.

## Request Lifecycle: Order Creation and Dispatch

1. A customer registers or logs in and sends a bearer JWT with `POST /api/orders`, plus an `Idempotency-Key`.
2. The API verifies the authenticated database user has the customer role. The order service checks that the restaurant exists and is active, hashes a canonical form of the request, and checks the customer/key pair.
3. In one database transaction, it creates a `PLACED` order with pending payment, stores the idempotency record, and adds an `ORDER_PLACED` event. Reusing the same key and request returns the existing order; reusing the key with different content conflicts.
4. A payment provider calls `POST /api/payments/webhook`. A valid success event with the matching amount marks payment paid and advances the order to `ACCEPTED`.
5. The restaurant account advances the order to `READY`. The API records the state event and enqueues `dispatch_order`; it does not perform rider discovery in the request handler.
6. The worker locks and rechecks the order, skips ineligible or already-assigned orders, and queries Redis GEO for nearby riders. It filters stale heartbeats, riders already offered that order, and riders who are offline or at capacity.
7. The worker writes a pending offer with an expiry based on the database clock and records an order event in PostgreSQL. After commit, it publishes rider-offer and order-update messages through Redis.
8. The rider lists and accepts the offer using an authenticated rider account. The API verifies ownership and expiry, then conditionally updates rider capacity, order assignment, and offer status in a transaction.

## Rider Location Tracking and Redis Data Flow

An authenticated rider posts a timestamped location to `POST /api/riders/{rider_id}/location`. The API checks account ownership, timestamp freshness, and rate limits. `LocationService.update` writes:

- Longitude, latitude, and rider ID to the `riders:geo` GEO set.
- A JSON location snapshot under a rider-specific key, with a TTL twice the configured stale interval.
- A rider heartbeat key with the configured stale interval as its TTL.

The API samples rider online state and coordinates into PostgreSQL at most every 30 seconds; Redis holds the more frequent location updates. Dispatch searches the GEO set and separately requires a live heartbeat. For active orders, location updates are published to the order event channel. The tracking endpoint sends an initial snapshot and then Redis Pub/Sub events over SSE, with heartbeat comments while idle.

## Background Task Lifecycle, Expiration, and Recovery

Celery Beat publishes `app.workers.dispatch_worker.expire_and_recover` every 10 seconds through Redis. A Celery worker receives it and:

1. Finds pending offers whose database expiry time has passed, marks them expired, and records `OFFER_EXPIRED` events.
2. Marks database-online riders offline when their Redis heartbeat is missing and removes their GEO entry.
3. Commits those changes, finds all READY, unassigned orders, and enqueues dispatch tasks for them. This also recovers orders whose original broker publish was lost.

Tasks use late acknowledgements and reject work when a worker is lost; `dispatch_order` is configured with retries. Each worker process uses a prefork child and a persistent asyncio event loop. On child initialization, the SQLAlchemy async engine pool is reset without closing parent-process connections; on normal shutdown, the engine is disposed. Each task creates its own `AsyncSession` through the session factory, and its context manager closes the session.

## Authentication and Authorization

Registration accepts customer, restaurant, and rider roles; the request schema does not accept admin. Passwords are hashed using `pwdlib`'s recommended password hash. Login verifies the hash and issues a signed JWT containing the user subject, role, issue time, and expiry.

Protected routes use HTTP Bearer credentials. The authentication dependency decodes and validates the JWT, parses its subject, and loads the current user from PostgreSQL. Role checks and resource ownership checks then control access; authorization uses the loaded database user. Admin-only routes require the admin role. The evaluation actor route additionally checks `ENABLE_EVAL_ENDPOINTS`; its application default is disabled.

## Payment Webhook Signature Verification

The payment endpoint requires `X-Signature` in the form `t=<timestamp>,v1=<hex digest>`. It signs the exact raw request bytes with the timestamp prefix: `<timestamp>.<raw body>`. The server checks the timestamp against the configured tolerance, computes HMAC-SHA256 using the configured webhook secret, and compares digests with a constant-time comparison. It rejects missing configuration or invalid/expired signatures. Provider event IDs are persisted for duplicate detection; the order is locked before payment amount and state checks are applied.

## Database Entity Relationships

The diagram below reflects the SQLAlchemy foreign keys and unique user-profile constraints. Arrows point from the referenced table to the table containing the foreign key.

<!-- mermaid-checked: no \n, no em-dash/en-dash, no {} in labels, subgraphs are id["label"], arrows are -->|"label"|, all subgraphs closed by end, ids unique -->
```mermaid
flowchart LR
    subgraph EEntities["SQLAlchemy entities"]
        EUsers[("users")]
        ERestaurants[("restaurants")]
        ERiders[("riders")]
        EOrders[("orders")]
        EOffers[("dispatch_offers")]
        EPayments[("payments")]
        EIdempotency[("idempotency_keys")]
        EWebhookEvents[("webhook_events")]
        EOrderEvents[("order_events")]
    end

    EUsers -->|"one to zero or one profile"| ERestaurants
    EUsers -->|"one to zero or one profile"| ERiders
    EUsers -->|"one customer to many orders"| EOrders
    ERestaurants -->|"one restaurant to many orders"| EOrders
    ERiders -->|"nullable rider assignment on orders"| EOrders
    EOrders -->|"one order to many offers"| EOffers
    ERiders -->|"one rider to many offers"| EOffers
    EOrders -->|"one order to many payment records"| EPayments
    EUsers -->|"one customer to many keys"| EIdempotency
    EOrders -->|"one order to key records"| EIdempotency
    EOrders -->|"one order to many events"| EOrderEvents
```

`webhook_events` is intentionally shown without a relationship edge: its model has no foreign key to `orders` or `payments`. It stores a unique provider event ID, status, and processing time.

| Entity | Stored data and constraints |
|---|---|
| `users` | UUID, unique email, password hash, role, creation time. |
| `restaurants` | Unique user foreign key, name, coordinates, active flag. |
| `riders` | Unique user foreign key, capacity, current load, online state, last-seen time, and sampled coordinates. Capacity and current load are constrained. |
| `orders` | Customer, restaurant, optional assigned rider, status, payment status, JSON items, amounts, delivery coordinates, and lifecycle timestamps. Amounts are constrained; status/creation and rider/status indexes support queries. |
| `dispatch_offers` | Order and rider foreign keys, status, expiry and acceptance times. Order/rider pairs are unique; a partial unique index limits an order to one accepted offer. |
| `payments` | Order foreign key, unique provider event ID, amount, status, and creation time. |
| `idempotency_keys` | Customer and order foreign keys, key, request hash, and creation time. Key/customer pairs are unique. |
| `webhook_events` | Unique provider event ID, processing status, and optional processed time; no model foreign key to an order. |
| `order_events` | Order foreign key, event type, JSON payload, and creation time. |

## Local Development and Render Deployment

### Local Docker Compose

`docker-compose.yml` defines PostgreSQL 16 and Redis 7.4 containers with named data volumes and health checks. The API waits for both dependencies, publishes port 8000, and has an HTTP health check. Its Dockerfile command runs `alembic upgrade head` and then Uvicorn. The worker and Beat use the same image with Celery command overrides; the worker waits for healthy dependencies and the API, while Beat waits for Redis. These definitions describe the local Compose topology.

### Render

The public Render API at [india-ai-open-ypoy.onrender.com](https://india-ai-open-ypoy.onrender.com) was observed responding to `/api/health` with PostgreSQL and Redis healthy. This confirms the running API can reach those dependencies at the time checked.

The repository contains no Render service manifest. The API response does not establish that a Render background worker or Beat service is configured or running. Therefore this document makes no claim that either is deployed on Render; verify those separately in Render configuration and logs. Docker Compose configuration alone is not evidence of their Render deployment.

