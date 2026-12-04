from fastapi import APIRouter, Request, Response, status

from tripmate.cache.redis_cache import hybrid_cache
from tripmate.config.settings import settings
from tripmate.database import check_db_health
from tripmate.integrations.gds import gds_breaker
from tripmate.integrations.mcp import aviation_breaker, tavily_breaker, weather_breaker
from tripmate.tasks.queue import task_queue

router = APIRouter(tags=["System Health & Diagnostics"])


def _format_db_status(db_health: dict) -> dict:
    """Normalizes internal DB health dict into public status without leaking secrets."""
    is_connected = bool(
        db_health.get("connected")
        if "connected" in db_health
        else db_health.get("status") in ("healthy", "connected")
    )
    if is_connected:
        return {
            "status": "connected",
            "connected": True,
            "message": db_health.get("message", "PostgreSQL database connection active"),
        }
    return {
        "status": db_health.get("status", "unhealthy"),
        "connected": False,
        "error": db_health.get("error") or db_health.get("message") or "Database is not connected.",
    }


@router.get(
    "/health",
    summary="Detailed Health Telemetry",
    description="Returns detailed backend telemetry, feature list, and cache metrics.",
)
async def health_telemetry(request: Request):
    db_status = _format_db_status(check_db_health())
    return {
        "status": "ok",
        "service": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "environment": settings.APP_ENV,
        "request_id": getattr(request.state, "request_id", None),
        "features": [
            "supervisor_agent",
            "parallel_supervisor_agent",
            "pydantic_output_guardrail",
            "human_in_the_loop",
            "async_sse_streaming",
            "sliding_window_rate_limiter",
            "distributed_redis_rate_limiting",
            "request_correlation_tracing",
            "bounded_ttl_mcp_caching",
            "circuit_breaker_resilience",
            "redis_hybrid_caching",
            "async_task_worker_queue",
        ],
        "database": db_status,
        "cache_stats": hybrid_cache.get_stats(),
        "task_queue": task_queue.get_stats(),
        "circuit_breakers": {
            "tavily": tavily_breaker.get_status(),
            "aviationstack": aviation_breaker.get_status(),
            "openweather": weather_breaker.get_status(),
            "gds": gds_breaker.get_status(),
        },
    }


@router.get(
    "/liveness",
    summary="Process Liveness Probe",
    description="Liveness probe for Kubernetes and Docker container health monitors.",
)
async def liveness_probe():
    return {"status": "alive", "service": settings.APP_NAME}


@router.get(
    "/readiness",
    summary="Service Readiness Probe",
    description="Readiness probe verifying database and cache connectivity and configuration readiness.",
)
async def readiness_probe(response: Response):
    db_health = _format_db_status(check_db_health())
    cache_ping = await hybrid_cache.ping()
    is_ready = True
    reasons = []

    if not db_health.get("connected"):
        is_ready = False
        reasons.append(db_health.get("error") or "Database is not connected.")
    if not cache_ping:
        is_ready = False
        reasons.append("Redis cache is not connected.")

    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
        return {
            "status": "not_ready",
            "reasons": reasons,
            "database": db_health,
            "cache_connected": cache_ping,
        }

    return {
        "status": "ready",
        "service": settings.APP_NAME,
        "database": db_health,
        "cache_connected": cache_ping,
    }
