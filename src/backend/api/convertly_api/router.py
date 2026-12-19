"""`api_router`: every domain's router under ``/api/v1``.

`api_router` is the one router `main.py` includes. Every route lives under ``/api/v1``;
nginx and the Vite dev proxy pass ``/api`` through unchanged, and the first segment after it
is the API's major version.
"""

from fastapi import APIRouter

from convertly_api.batches.router import router as batches
from convertly_api.common.errors import ApiError, BadRequestHttpError, error_responses
from convertly_api.common.urls import API_V1
from convertly_api.conversions.router import router as conversions
from convertly_api.converters.router import router as converters
from convertly_api.events.router import router as events
from convertly_api.files.router import router as files
from convertly_api.queue.router import router as queue
from convertly_api.sessions.router import router as sessions
from convertly_api.shares.router import router as shares
from convertly_api.system.router import router as system

api_router = APIRouter(prefix=API_V1, responses=error_responses(ApiError, BadRequestHttpError))
api_router.include_router(system)
api_router.include_router(converters)
api_router.include_router(queue)
api_router.include_router(sessions)
api_router.include_router(files)
api_router.include_router(conversions)
api_router.include_router(batches)
api_router.include_router(shares)
api_router.include_router(events)
