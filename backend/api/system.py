"""
Health check and system status endpoints for Veridocs.
"""

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text

from core import database
from core.config import get_model_registry, get_settings
from core.queue_service import get_redis_client
from core.rate_limiter import _limiter
from models.schemas import HealthResponse

router = APIRouter(tags=["system"])


@router.get("/api/health", response_model=HealthResponse)
async def health_check():
    """Health check returning real status of DB, Redis, rate limiter, embedding model, and LLM config."""
    settings = get_settings()
    reg = get_model_registry()

    database_connected = False
    active_sessions = 0
    try:
        with database.get_db() as db:
            db.execute(text("SELECT 1"))
        active_sessions = len(database.list_sessions())
        database_connected = True
    except Exception:
        database_connected = False

    redis_connected = False
    try:
        redis_client = get_redis_client()
        if redis_client is not None:
            redis_connected = bool(redis_client.ping())
    except Exception:
        redis_connected = False

    rate_limiter_backend = "redis" if (settings.REDIS_RATE_LIMIT_ENABLED and redis_connected) else "memory"
    if type(_limiter).__name__ == "SlidingWindowLimiter":
        rate_limiter_backend = "memory"

    payload = HealthResponse(
        status="healthy" if database_connected else "degraded",
        version="0.2.0",
        llm_configured=settings.is_llm_configured(),
        active_sessions=active_sessions,
        embedding_model_loaded=reg._embedding_model is not None,
        database_backend="postgresql" if settings.is_postgres else "sqlite",
        database_connected=database_connected,
        redis_connected=redis_connected,
        rate_limiter_backend=rate_limiter_backend,
    )
    if not database_connected:
        return JSONResponse(status_code=503, content=payload.model_dump())
    return payload


@router.get("/api/llm/status")
async def llm_status():
    """Return LLM endpoint and model status."""
    settings = get_settings()
    return {
        "configured": settings.is_llm_configured(),
        "base_url": settings.LLM_BASE_URL or "Not set",
        "model": settings.LLM_MODEL or "Not set",
    }
