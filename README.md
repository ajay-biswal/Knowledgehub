# KnowledgeHub

KnowledgeHub is a Python backend foundation for a future knowledge application. The API provides authentication, tenant and workspace authorization, liveness checks, and local infrastructure clients. Document processing and RAG are not implemented.

## Prerequisites

- Python 3.12 or newer
- [uv](https://docs.astral.sh/uv/)
- Docker Engine or Docker Desktop with Docker Compose v2

## Python and dependencies

The project pins its interpreter family in `.python-version` and its supported range in `pyproject.toml`. Install a compatible interpreter if needed, then create or synchronize the project environment:

```bash
uv python install 3.12
uv sync --group dev
```

`uv.lock` records the resolved dependency versions. `uv sync` creates `.venv`; do not point `UV_PROJECT_ENVIRONMENT` at an existing environment you need to preserve.

## Environment configuration

Create a local environment file from the safe template:

```bash
cp -n .env.example .env
```

The example credentials are for local development only. `.env` is excluded from Git. The API also has local defaults for database, Redis, and Qdrant URLs; Compose requires the PostgreSQL variables shown in the template.

## Start infrastructure

```bash
docker compose up -d
docker compose ps
```

PostgreSQL is available on `127.0.0.1:5436`, Redis on `127.0.0.1:6379`, and Qdrant HTTP on `127.0.0.1:6333`. Data is kept in the named volumes `postgres_data`, `redis_data`, and `qdrant_data`. Do not use `docker compose down -v` unless you intend to delete that data.

### Kafka event backbone

The Compose stack includes one Apache Kafka broker in combined KRaft broker/controller mode. It is intended for local development events; it does not use ZooKeeper. The broker uses a dedicated persistent `kafka_data` volume.

- Host applications: `127.0.0.1:9092`
- Containers on this Compose network: `kafka:29092`
- The controller listener is internal and is not published to the host.

The host port is bound to loopback, so Kafka is not published on public host interfaces. Both client listeners use development-only plaintext with no authentication or encryption. Production requires authenticated and encrypted listeners (for example SASL/TLS), ACLs, suitable replication, and a multi-node controller/broker design.

The FastAPI process uses one `aiokafka` producer, started and closed with the application lifespan. Configure it with `KAFKA_BOOTSTRAP_SERVERS` (host default `127.0.0.1:9092`; use `kafka:29092` from an application container), `KAFKA_CLIENT_ID`, `KAFKA_PRODUCER_ACKS` (`all` or `1`), `KAFKA_REQUEST_TIMEOUT_MS`, and `KAFKA_DELIVERY_TIMEOUT_MS`. These values are shown in `.env.example`. `POST /ready/kafka` checks cluster metadata without publishing. Producer sends wait for Kafka acknowledgement; a timeout can leave the delivery outcome uncertain. The outbox publisher provides at-least-once delivery, not exactly-once application processing.

### Event contracts and topics

`knowledgehub.events` defines immutable Pydantic envelopes and typed v1 payloads for `document.uploaded`, `document.processing.requested`, `document.extraction.completed`, `document.chunking.completed`, `document.embedding.requested`, and `document.processing.failed`. The envelope carries event and correlation IDs, UTC-aware occurrence time, tenant/workspace IDs, aggregate ID, and positive contract version. Deserialization rejects unknown event types and unsupported versions. `KafkaProducer.send_event()` serializes a contract and applies the central topic and partition-key mapping.

Document uploads write the document, its version, and a `document.uploaded` event to PostgreSQL in the same transaction. The lifespan-managed outbox publisher claims due rows with `FOR UPDATE SKIP LOCKED`, commits the lease, and only then waits for Kafka acknowledgement. Delivery attempts use bounded exponential backoff with jitter; abandoned processing leases are eligible for recovery. Configure the publisher with the `OUTBOX_*` variables in `.env.example`. Kafka acknowledgement followed by a failed PostgreSQL status update can cause duplicate delivery after lease expiry, so consumers must be idempotent. This is at-least-once delivery, not exactly-once.

### Kafka consumer worker

The consumer runs as its own process; FastAPI does not start a consumer in each API worker. Start it separately after applying migrations:

```bash
.venv312/bin/python -m alembic upgrade head
.venv312/bin/python -m uvicorn knowledgehub.api.main:app --reload --app-dir src
.venv312/bin/python -m knowledgehub.worker
```

The worker uses `KAFKA_CONSUMER_GROUP_ID`, `KAFKA_CONSUMER_TOPICS`, `KAFKA_CONSUMER_POLL_TIMEOUT_MS`, and `KAFKA_CONSUMER_BATCH_SIZE`. Its initial registered handler is an explicit observer: it validates each known event and writes a processed-event inbox marker, but performs no document processing. The inbox uniqueness key is `(consumer_name, event_id)`, so a redelivery is idempotent for that group and another group can process the same event independently.

Offsets are manually committed one record at a time, after the handler effects and inbox marker commit in one PostgreSQL transaction. A transaction failure leaves the offset uncommitted and terminates the worker for supervisor or operator restart. Malformed JSON, invalid contracts, unsupported versions, and permanent handler failures are sent to the reserved `kh.document.processing.dlq.v1` topic before the source offset is committed. Provision that topic and define appropriate access and retention before enabling the worker in a shared environment. If DLQ publication or offset commit fails, the source offset remains eligible for redelivery; a DLQ record can therefore be duplicated if its acknowledgement succeeds but the source commit fails.

The rebalance listener records assignment and revocation. It does not commit work that has not completed its database transaction; a commit rejected after partition revocation is allowed to replay, where the inbox constraint suppresses duplicate handler effects. Cancellation closes the consumer without advancing an in-flight offset. Keep handlers limited to transactional database work; external side effects need their own durable integration boundary.

### Document text extraction

`DocumentExtractionService` is a callable service boundary for a future processing handler; the observer worker does not invoke it. It reads `DocumentVersion.storage_key` through `DocumentStorage.iter_bytes()`, which returns bounded chunks without exposing filesystem paths. The service checks the stored size, verifies content signatures and UTF-8, and returns an in-memory typed result with document/version IDs, detected format, extracted text, metadata, and PDF page boundaries. It does not update document status, persist extracted content, or emit completion events.

PDF uses `pypdf` for page-level extraction; DOCX uses `python-docx` to retain paragraph and table order. TXT and Markdown use Python's incremental UTF-8 decoder. Input is copied to a spooled temporary file, rolling to disk above 1 MiB. `DOCUMENT_MAX_EXTRACTION_SIZE_BYTES` limits input size and `DOCUMENT_MAX_DOCX_UNCOMPRESSED_BYTES` limits DOCX expansion. Scanned PDFs have no OCR support, and pypdf may still need substantial parser memory for complex PDF streams. Empty, encrypted, malformed, oversized, missing, mismatched, and unsupported documents raise distinct extraction failures; their text is never logged.

`document.uploaded` routes to `kh.document.uploaded.v1`. Processing requests, stage-completion events, embedding requests, and processing failures share `kh.document.processing.v1`; event type and version distinguish records. Retry and DLQ names (`kh.document.processing.retry.v1` and `kh.document.processing.dlq.v1`) are reserved definitions only and are not created or used by this milestone. All current topics use the document UUID as the partition key, keeping events for one document ordered within each topic and partition. This does not impose ordering between the separate upload and processing topics.

Payloads carry document/version identifiers and existing upload metadata where available, never file contents. Extraction output references/checksums, chunk counts or manifests, and embedding model/index details are possible future metadata; the present domain models do not persist them, so they are not included in these contracts.

Start or inspect Kafka without restarting the other infrastructure services:

```bash
docker compose up -d kafka
docker compose ps kafka
docker compose logs -f kafka
```

Create, list, and delete a development topic:

```bash
docker compose exec kafka /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server kafka:29092 --create \
  --topic knowledgehub-dev-test --partitions 1 --replication-factor 1

docker compose exec kafka /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server kafka:29092 --list

docker compose exec kafka /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server kafka:29092 --delete --topic knowledgehub-dev-test
```

Stop only Kafka while preserving its container and data volume:

```bash
docker compose stop kafka
```

The producer and consumer broker round-trip tests are marked `kafka_integration`, so they are separate from the broker-independent unit suite:

```bash
KNOWLEDGEHUB_KAFKA_TEST_BOOTSTRAP_SERVERS=127.0.0.1:9092 \
  .venv312/bin/python -m pytest tests/integration -m kafka_integration -v
```

## Start the backend

```bash
uv run uvicorn knowledgehub.api.main:app --reload --app-dir src
```

The liveness endpoint is <http://127.0.0.1:8000/health>. Interactive API documentation is at <http://127.0.0.1:8000/docs>; the OpenAPI schema is at <http://127.0.0.1:8000/openapi.json>.

## PostgreSQL persistence

`knowledgehub.infrastructure.database.create_database()` builds one async SQLAlchemy engine and an `async_sessionmaker` during FastAPI startup. The engine uses `pool_pre_ping`, configurable pool size/overflow/timeout/recycle settings, and SQL logging disabled by default (`DATABASE_ECHO=false`). Creating the engine does not open a PostgreSQL connection. Shutdown disposes the engine and its pool.

The FastAPI dependency `knowledgehub.api.dependencies.database.get_db_session` provides one `AsyncSession` per request and closes it on success or failure. The dependency never commits automatically. Application/use-case code owns the transaction boundary so a complete operation can commit atomically and errors can roll it back:

```python
async with session.begin():
    session.add(record)
    await session.flush()
```

`session.begin()` commits when its block exits normally and rolls back if an exception escapes. A session is the unit-of-work and connection holder; a transaction is the atomic database operation. `flush()` sends pending SQL inside the current transaction without committing. `refresh()` reloads a row from the database after a flush or commit when server-generated values are needed. `expire_on_commit=False` keeps already-loaded attributes accessible after an explicit commit.

`/health` is a liveness check and never connects to PostgreSQL. `/ready` performs `SELECT 1` only when `DATABASE_READINESS_CHECK=true`; otherwise it reports that the API process is ready. Readiness failures return a generic status and do not expose credentials or SQL exceptions.

### Multi-tenant domain model

The initial domain layer is in `knowledgehub.models`:

- `User` is a global identity and can join several organizations.
- `Organization` is the tenant boundary and owns workspaces.
- `OrganizationMember` grants an `owner`, `admin`, or `member` role in one organization.
- `WorkspaceMember` grants an `admin`, `editor`, or `viewer` role in one workspace.

Every workspace membership stores an `organization_id` discriminator in addition to its workspace and user IDs. Composite foreign keys require `(workspace_id, organization_id)` to identify a workspace and `(organization_id, user_id)` to identify an organization membership. PostgreSQL therefore rejects cross-organization workspace membership even if application validation is bypassed. Unique constraints enforce organization/user and workspace/user membership cardinality; role check constraints restrict accepted role values. User email and organization slug are globally unique; workspace slug is unique within its organization. The unique email constraint creates the required database index in PostgreSQL, and membership lookup columns have explicit indexes.

Foreign keys use `RESTRICT`; ORM relationships do not cascade deletes. Organizations, users, and workspaces with memberships must be explicitly handled before deletion, preventing accidental removal of business records.

```mermaid
erDiagram
    USERS ||--o{ ORGANIZATION_MEMBERS : joins
    ORGANIZATIONS ||--o{ ORGANIZATION_MEMBERS : contains
    ORGANIZATIONS ||--o{ WORKSPACES : owns
    USERS ||--o{ WORKSPACE_MEMBERS : joins
    WORKSPACES ||--o{ WORKSPACE_MEMBERS : contains
    ORGANIZATION_MEMBERS ||--o{ WORKSPACE_MEMBERS : authorizes
```

`WORKSPACE_MEMBERS` stores `organization_id` so its composite foreign keys enforce that a user's organization membership matches the workspace's organization.

`Document` is a logical workspace-scoped record. `DocumentVersion` stores immutable upload metadata and processing state as append-only version rows; it does not implement file storage or processing. Composite foreign keys require the document's workspace and creator membership to share its organization, and require each version's document and uploader membership to share that organization. Version number, storage key, file size, checksum format, and processing status have database constraints; unit tests also validate checksums before persistence.

### Document upload API

The API accepts multipart uploads at `POST /api/v1/workspaces/{workspace_id}/documents` (required `file` and `title`, optional `description`) and `POST /api/v1/documents/{document_id}/versions` (required `file`). Workspace admins and editors can upload; viewers can read but cannot upload. The endpoints require a valid access token and an active organization/workspace membership. Nonmembers receive a not-found response when attempting to upload a version to another tenant's document.

Uploads are stored below `DOCUMENT_STORAGE_ROOT` (default `var/knowledgehub/documents`, relative to the backend working directory). `DOCUMENT_MAX_UPLOAD_SIZE_BYTES` defaults to 26214400 (25 MiB). Supported extensions are PDF, DOCX, TXT, and Markdown. The API streams content in 64 KiB chunks, calculates SHA-256 incrementally, and never uses the submitted filename as a storage path. Responses include metadata and checksums, not storage keys or local paths.

Validation checks filename extension and content: PDFs must have a `%PDF-` header and an EOF marker in the final 1024 bytes; DOCX files must be ZIP containers with the expected Office members and bounded relevant XML entries; text files must be valid UTF-8 and contain no NUL bytes. These checks reject common mismatches and malformed uploads, but they are not complete format parsers or malware scans. Operators should also set request body limits at the reverse proxy. A file is first written to a temporary file and atomically renamed; database failures trigger cleanup of only that new storage object. PostgreSQL and filesystem storage cannot commit together, so a process or host crash between the file rename and database commit can leave an orphan file. A later maintenance task can add reconciliation; no file processing or RAG behavior is part of this milestone.

### Alembic workflow

`alembic.ini` points to `migrations/`; `migrations/env.py` reads the same Pydantic Settings database URL and supports offline SQL rendering and online asyncpg connections. Online migrations use a short-lived `NullPool` engine, separate from the API process engine. `knowledgehub.infrastructure.database.Base.metadata` is Alembic's target metadata. `migrations/env.py` imports `knowledgehub.models`, registering domain and session tables without circular imports.

The initial revision `4fb5a98d1796` creates the user, organization, and workspace tables. Revision `9a37c22bf041` adds passwords and refresh sessions; revision `a18799e2e7af` adds `documents` and `document_versions` with workspace/organization and membership composite foreign keys. Use these commands for local schema changes:

```bash
uv run alembic revision --autogenerate -m "describe schema change"
uv run alembic upgrade head
uv run alembic history
```

Only apply migrations to a database confirmed to be disposable development data. To inspect generated SQL without connecting, use `uv run alembic upgrade head --sql`; it renders revisions but does not apply them.

## Checks

```bash
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run alembic upgrade head --sql
docker compose config --quiet
```

Unit tests use an in-memory SQLite database for generic relational constraint and rollback checks and do not require Docker. HTTP integration and PostgreSQL concurrency tests use PostgreSQL directly, run Alembic to the current head in a temporary schema, and remove only that schema after the test session. The fixture rejects remote hosts and requires a database name ending in `_test`; it does not target a development database or reset volumes.

Tests are separated by purpose. Unit tests are safe to run without services. HTTP and row-lock tests require `KNOWLEDGEHUB_TEST_DATABASE_URL` to point to a dedicated loopback PostgreSQL test database whose name ends in `_test`; they create and remove only a newly generated schema in that database. The fixture validates the driver, host, and database name before connecting.

```bash
.venv312/bin/python -m pytest tests/unit -q
KNOWLEDGEHUB_TEST_DATABASE_URL='postgresql+asyncpg://user:password@127.0.0.1:5437/knowledgehub_test' .venv312/bin/python -m pytest tests/integration -m http_integration -q
KNOWLEDGEHUB_TEST_DATABASE_URL='postgresql+asyncpg://user:password@127.0.0.1:5437/knowledgehub_test' .venv312/bin/python -m pytest tests/postgres -m postgres -q
```

## Authentication and authorization

Set `JWT_SIGNING_KEY` to a randomly generated secret of at least 32 bytes before using registration, login, or token-protected routes. Keep it in `.env` or a secret manager; do not commit it. Development cookie security can be configured with `AUTH_COOKIE_SECURE=false` for local HTTP only. Production must use HTTPS and the secure cookie setting.

Registration validates the email and password, stores only a pwdlib Argon2id hash, creates an initial refresh session, and returns a 15-minute access JWT. Login performs password verification and rejects inactive accounts using the same generic invalid-credentials response. Passwords are never returned or logged.

Send access JWTs in `Authorization: Bearer <token>`. JWTs are signed with HS256 and validated for signature, expiration, issuer, audience, token use, and UUID subject. They contain identity claims only; current account state, organization roles, and workspace roles are read from PostgreSQL on authorized requests. Deactivating a user therefore blocks requests even while an access JWT remains unexpired.

The 30-day refresh token is a random opaque bearer value in an HttpOnly, SameSite=Strict cookie scoped to `/api/v1/auth`; only its SHA-256 digest is persisted. `POST /api/v1/auth/refresh` locks and revokes the presented row, then creates a replacement in the same transaction. Reuse revokes active sessions in that token family. Concurrent refresh calls serialize on PostgreSQL row locks: one can rotate successfully; a subsequent use of the old token is treated as replay and revokes the family. `POST /api/v1/auth/logout` revokes the presented refresh session and clears the cookie. Existing access JWTs remain valid until their 15-minute expiration.

Authentication endpoints are `POST /api/v1/auth/register`, `POST /api/v1/auth/login`, `POST /api/v1/auth/refresh`, `POST /api/v1/auth/logout`, and `GET /api/v1/auth/me`. OpenAPI documentation is available at `/docs`.

| Scope | Role | Permissions |
| --- | --- | --- |
| Organization | owner | All organization actions; can assign and manage owners |
| Organization | admin | Read, manage non-owner memberships, create/list workspaces, manage workspace members |
| Organization | member | Read organization and list workspaces |
| Workspace | admin | Read workspace and manage workspace members |
| Workspace | editor | Read workspace and upload document versions |
| Workspace | viewer | Read workspace |

Only an organization owner can grant or modify owner roles, and the last owner cannot be demoted or removed. Workspace admins cannot grant another admin role. Workspace membership creation requires the target user to be active and already belong to the workspace's organization. Membership dependencies return not-found responses for nonmembers to avoid revealing tenant existence. Cross-tenant workspace membership is also prevented by composite database foreign keys.

```mermaid
sequenceDiagram
    actor Client
    participant API
    participant DB as PostgreSQL
    Client->>API: POST /auth/register or /auth/login
    API->>API: Argon2id password verification/hash
    API->>DB: Store user and refresh-token digest
    API-->>Client: Access JWT + HttpOnly refresh cookie
    Client->>API: Request with Bearer access JWT
    API->>DB: Validate active user and current tenant role
    API-->>Client: Authorized response
```

```mermaid
sequenceDiagram
    actor Client
    participant API
    participant DB as PostgreSQL
    Client->>API: POST /auth/refresh with cookie
    API->>DB: Lock refresh row by digest
    alt Active and unexpired
        API->>DB: Revoke old row and store replacement digest
        API-->>Client: New access JWT + replacement cookie
    else Previously revoked (replay)
        API->>DB: Revoke remaining tokens in family
        API-->>Client: 401 and clear cookie
    end
```

Cookie refresh and logout endpoints rely on `SameSite=Strict`; deployments with cross-site frontends must revisit the cookie and CSRF strategy before changing that setting. Add rate limiting and operational credential recovery before public production rollout. Refresh-token locking, replay handling, transaction rollback, and last-owner concurrency are covered by PostgreSQL integration tests using the isolated test schema.
