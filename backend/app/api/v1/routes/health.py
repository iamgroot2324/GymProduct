"""Liveness and readiness probes (no authentication; no sensitive details)."""

from __future__ import annotations

import asyncio
import logging
from typing import Literal

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/health", tags=["Health"])

_CHECK_TIMEOUT_SECONDS = 3.0

CheckStatus = Literal["ok", "error"]


class LivenessResponse(BaseModel):
    status: Literal["ok"] = "ok"


class ReadinessResponse(BaseModel):
    status: Literal["ok", "unavailable"]
    checks: dict[str, CheckStatus]


async def _check_database(engine: AsyncEngine) -> CheckStatus:
    try:
        async with asyncio.timeout(_CHECK_TIMEOUT_SECONDS), engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    except Exception:
        logger.warning("Readiness: database check failed", exc_info=True)
        return "error"
    return "ok"


async def _check_redis(redis: Redis) -> CheckStatus:
    try:
        async with asyncio.timeout(_CHECK_TIMEOUT_SECONDS):
            await redis.ping()
    except Exception:
        logger.warning("Readiness: redis check failed", exc_info=True)
        return "error"
    return "ok"


@router.get("", response_model=LivenessResponse, summary="Liveness probe")
async def liveness() -> LivenessResponse:
    return LivenessResponse()


@router.get(
    "/ready",
    response_model=ReadinessResponse,
    responses={503: {"model": ReadinessResponse}},
    summary="Readiness probe: database and Redis reachable",
)
async def readiness(request: Request) -> JSONResponse:
    database, redis = await asyncio.gather(
        _check_database(request.app.state.engine), _check_redis(request.app.state.redis)
    )
    checks: dict[str, CheckStatus] = {"database": database, "redis": redis}
    ready = all(value == "ok" for value in checks.values())
    body = ReadinessResponse(status="ok" if ready else "unavailable", checks=checks)
    return JSONResponse(status_code=200 if ready else 503, content=body.model_dump())
