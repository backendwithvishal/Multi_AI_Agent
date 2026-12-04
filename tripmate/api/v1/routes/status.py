"""
System Status & Operational Diagnostics API Router

Endpoint:
- GET /api/v1/status: Operational telemetry, agent registry availability, circuit breakers, cache backend
"""

import os
from fastapi import APIRouter, Request

from tripmate.agents.registry import agent_registry
from tripmate.cache.redis_cache import hybrid_cache
from tripmate.config.settings import settings
from tripmate.database import check_db_health
from tripmate.database.store import store
from tripmate.integrations.mcp import aviation_breaker, tavily_breaker, weather_breaker
from tripmate.schemas import APIResponse, SystemStatusResponse

router = APIRouter(tags=["System Status & Diagnostics"])


@router.get(
    "/status",
    summary="System Operational Status",
    description="Returns real-time operational status of backend services, agents, circuit breakers, and cache.",
    response_model=APIResponse[SystemStatusResponse],
)
async def get_system_status(request: Request):
    request_id = getattr(request.state, "request_id", "req_status")

    agent_names = [a.name for a in agent_registry.list_agents()] or [
        "flight_agent",
        "hotel_agent",
        "weather_agent",
        "budget_agent",
        "itinerary_agent",
    ]

    breakers = {
        tavily_breaker.name: tavily_breaker.state.value,
        aviation_breaker.name: aviation_breaker.state.value,
        weather_breaker.name: weather_breaker.state.value,
    }

    cache_stats = hybrid_cache.get_stats()
    raw_db_health = check_db_health()
    db_connected = bool(
        raw_db_health.get("connected")
        if "connected" in raw_db_health
        else raw_db_health.get("status") in ("healthy", "connected")
    )
    db_info = {
        "status": "connected" if db_connected else raw_db_health.get("status", "disabled"),
        "connected": db_connected,
    }
    if not db_connected:
        db_info["error"] = raw_db_health.get("error") or raw_db_health.get("message")

    status_data = SystemStatusResponse(
        service=settings.APP_NAME,
        version=settings.APP_VERSION,
        environment=settings.APP_ENV,
        uptime_seconds=store.get_system_uptime(),
        status="OPERATIONAL" if db_connected else "DEGRADED",
        circuit_breakers=breakers,
        agent_registry=agent_names,
        model_tiers={
            "gemini_configured": bool(settings.GEMINI_API_KEY or os.getenv("GEMINI_API_KEY")),
            "groq_configured": bool(settings.GROQ_API_KEY or os.getenv("GROQ_API_KEY")),
            "openrouter_configured": bool(settings.OPENROUTER_API_KEY or os.getenv("OPENROUTER_API_KEY")),
            "huggingface_configured": bool(settings.HUGGINGFACE_API_KEY or os.getenv("HUGGINGFACE_API_KEY")),
        },
        cache_backend=cache_stats.get("backend", "in_memory"),
        database=db_info,
    )

    return APIResponse(
        success=True,
        data=status_data,
        error=None,
        request_id=request_id,
    )
