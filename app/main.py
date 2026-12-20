"""The FastAPI application: settings, logging, database pool, build worker, middleware and routes."""
from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from app.api.routes import health, router
from app.auth import TenantMiddleware
from app.config import Settings, get_settings
from app.db import close_pool, open_pool
from app.errors import install_handlers
from app.logging_setup import setup_logging
from app.services import builds


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    setup_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        open_pool(settings.database_url, settings.db_pool_size)
        builds.start_worker(settings.build_workers)
        try:
            yield
        finally:
            builds.stop_worker()
            close_pool()

    app = FastAPI(title="SchoolSync schema registry and clean-table service", version="1.0.0", lifespan=lifespan)
    app.add_middleware(TenantMiddleware, api_keys=settings.api_keys())
    install_handlers(app)
    app.include_router(router)
    app.include_router(health)
    return app


app = create_app()
