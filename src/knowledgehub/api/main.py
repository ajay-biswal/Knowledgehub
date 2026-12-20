"""FastAPI application and process lifecycle."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from qdrant_client import AsyncQdrantClient
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from knowledgehub.api.v1.router import router as api_v1_router
from knowledgehub.core.config import Settings, get_settings
from knowledgehub.infrastructure.database import create_database
from knowledgehub.infrastructure.kafka import KafkaProducer
from knowledgehub.infrastructure.storage import LocalFilesystemStorage
from knowledgehub.services.outbox_publisher import OutboxPublisher

logger = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build the ASGI application; settings are loaded only during lifespan."""
    app_settings = settings

    @asynccontextmanager
    async def app_lifespan(application: FastAPI) -> AsyncIterator[None]:
        runtime_settings = app_settings or get_settings()
        application.title = runtime_settings.app_name
        application.version = runtime_settings.app_version
        engine, session_factory = create_database(runtime_settings)
        redis = Redis.from_url(str(runtime_settings.redis_url), decode_responses=True)
        qdrant = AsyncQdrantClient(
            url=str(runtime_settings.qdrant_url),
            check_compatibility=False,
        )
        kafka_producer = KafkaProducer(runtime_settings)
        outbox_stop = asyncio.Event()
        outbox_task: asyncio.Task[None] | None = None
        application.state.settings = runtime_settings
        application.state.db_engine = engine
        application.state.db_session_factory = session_factory
        application.state.redis = redis
        application.state.qdrant = qdrant
        application.state.document_storage = LocalFilesystemStorage(
            runtime_settings.document_storage_root
        )
        application.state.kafka_producer = kafka_producer
        application.state.outbox_publisher = None
        try:
            await kafka_producer.start()
            if runtime_settings.outbox_publisher_enabled:
                publisher = OutboxPublisher(session_factory, kafka_producer, runtime_settings)
                application.state.outbox_publisher = publisher
                outbox_task = asyncio.create_task(
                    publisher.run(outbox_stop), name="knowledgehub-outbox-publisher"
                )
            logger.info("knowledgehub.started", app_name=runtime_settings.app_name)
            yield
        finally:
            try:
                if outbox_task is not None:
                    outbox_stop.set()
                    await outbox_task
            finally:
                try:
                    await kafka_producer.close()
                finally:
                    try:
                        await qdrant.close()
                    finally:
                        try:
                            await redis.aclose()
                        finally:
                            await engine.dispose()
                            logger.info("knowledgehub.stopped", app_name=runtime_settings.app_name)

    application = FastAPI(
        title=app_settings.app_name if app_settings else "KnowledgeHub",
        version=app_settings.app_version if app_settings else "0.1.0",
        description="KnowledgeHub backend API",
        lifespan=app_lifespan,
    )

    runtime_settings = app_settings or get_settings()
    application.add_middleware(
        CORSMiddleware,
        allow_origins=runtime_settings.cors_allowed_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    if app_settings is not None:
        # Request dependencies must use the same explicit configuration as the
        # lifespan instead of falling back to the process-cached settings.
        application.dependency_overrides[get_settings] = lambda: app_settings

    @application.get("/health", tags=["health"])
    async def health_check() -> dict[str, str]:
        """Return application liveness without claiming dependency health."""
        return {"status": "healthy", "application": "KnowledgeHub"}

    @application.get("/ready", tags=["health"])
    async def readiness_check(request: Request) -> dict[str, str]:
        """Optionally verify database connectivity without exposing SQL errors."""
        runtime_settings = (
            app_settings or getattr(request.app.state, "settings", None) or get_settings()
        )
        if not runtime_settings.database_readiness_check:
            return {"status": "ready"}

        engine = getattr(request.app.state, "db_engine", None)
        if engine is None:
            raise HTTPException(status_code=503, detail="not_ready")
        try:
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        except SQLAlchemyError as exc:
            logger.warning("database.readiness.failed", error_type=type(exc).__name__)
            raise HTTPException(status_code=503, detail="not_ready") from None
        return {"status": "ready"}

    @application.get("/ready/kafka", tags=["health"])
    async def kafka_readiness_check(request: Request) -> dict[str, str]:
        """Check Kafka connectivity by fetching metadata, without publishing a message."""
        producer = getattr(request.app.state, "kafka_producer", None)
        if producer is None or not await producer.check_connection():
            raise HTTPException(status_code=503, detail="kafka_not_ready")
        return {"status": "ready"}

    prefix = app_settings.api_v1_prefix if app_settings else "/api/v1"
    application.include_router(api_v1_router, prefix=prefix)
    return application


app = create_app()
