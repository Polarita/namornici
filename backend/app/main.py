"""Logbook — Smart AI Maritime Logbook Platform
Main application entry point.
"""
import asyncio
from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings
from app.database import engine, Base, SessionLocal, ensure_schema_columns
from app.services.seed_modules import seed_default_modules
from app.services.audit_service import register_audit_listeners
from app.api.v1 import (
    auth, vessels, logbooks, entries, gps, ai, export, modules,
    dashboard, crew, weather, watches, galley, ais, geofences,
    cashbox, anchoring, documents, tracking, media, mcp, routes, portal, studio, iot,
)

# Register SQLAlchemy audit listeners once
register_audit_listeners()


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    ensure_schema_columns(engine)
    db = SessionLocal()
    try:
        seed_default_modules(db)
    finally:
        db.close()

    tg_task = None
    if settings.ENABLE_TELEGRAM:
        from app.services.telegram_bot import run_telegram_bot
        tg_task = asyncio.create_task(run_telegram_bot())

    garmin_task = None
    if settings.ENABLE_GARMIN_POLLER:
        from app.services.tracking_service import run_garmin_poller
        garmin_task = asyncio.create_task(run_garmin_poller())

    try:
        yield
    finally:
        for task in (tg_task, garmin_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass


app = FastAPI(
    title="Logbook API",
    description="Smart AI Maritime Logbook Platform",
    version=settings.APP_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# API routes
api_prefix = "/api/v1"
app.include_router(auth.router, prefix=f"{api_prefix}/auth", tags=["auth"])
app.include_router(vessels.router, prefix=f"{api_prefix}/vessels", tags=["vessels"])
app.include_router(logbooks.router, prefix=f"{api_prefix}/logbooks", tags=["logbooks"])
app.include_router(entries.router, prefix=f"{api_prefix}/entries", tags=["entries"])
app.include_router(gps.router, prefix=f"{api_prefix}/gps", tags=["gps"])
app.include_router(ai.router, prefix=f"{api_prefix}/ai", tags=["ai"])
app.include_router(export.router, prefix=f"{api_prefix}/export", tags=["export"])
app.include_router(modules.router, prefix=f"{api_prefix}/modules", tags=["modules"])
app.include_router(dashboard.router, prefix=f"{api_prefix}/dashboard", tags=["dashboard"])
if settings.ENABLE_SPARROW:
    from app.api.v1 import sparrow
    app.include_router(sparrow.router, prefix=f"{api_prefix}/sparrow", tags=["sparrow"])
app.include_router(crew.router, prefix=f"{api_prefix}/crew", tags=["crew"])
app.include_router(weather.router, prefix=f"{api_prefix}/weather", tags=["weather"])
app.include_router(watches.router, prefix=f"{api_prefix}/watches", tags=["watches"])
app.include_router(galley.router, prefix=f"{api_prefix}/galley", tags=["galley"])
app.include_router(ais.router, prefix=f"{api_prefix}/ais", tags=["ais"])
app.include_router(geofences.router, prefix=f"{api_prefix}/geofences", tags=["geofences"])
app.include_router(cashbox.router, prefix=f"{api_prefix}/cashbox", tags=["cashbox"])
app.include_router(anchoring.router, prefix=f"{api_prefix}/anchoring", tags=["anchoring"])
app.include_router(documents.router, prefix=f"{api_prefix}/documents", tags=["documents"])
app.include_router(tracking.router, prefix=f"{api_prefix}/tracking", tags=["tracking"])
app.include_router(media.router, prefix=f"{api_prefix}/media", tags=["media"])
app.include_router(mcp.router, prefix=f"{api_prefix}/mcp", tags=["mcp"])
app.include_router(routes.router, prefix=f"{api_prefix}/routes", tags=["routes"])
app.include_router(portal.router, prefix=f"{api_prefix}/portal", tags=["portal"])
app.include_router(studio.router, prefix=f"{api_prefix}/studio", tags=["studio"])
app.include_router(iot.router, prefix=f"{api_prefix}/iot", tags=["iot"])


@app.get("/healthz")
@app.get("/health")
async def health_check():
    return {"status": "healthy", "version": settings.APP_VERSION}
