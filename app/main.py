import logging
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from app.config import ROOT, Settings
from app.errors import ToolError
from app.models import Envelope, ErrorDetail, Failure, Success
from app.registry import TOOLS
from app.service import Service
from app.store import Store

logger = logging.getLogger(__name__)


def create_app(log_path: Path | None = None) -> FastAPI:
    api = FastAPI(
        title="Alcovia tools", docs_url=None, redoc_url=None, openapi_url=None
    )
    configured = log_path or Settings().action_log
    store = Store(configured if configured.is_absolute() else ROOT / configured)
    service = Service(store)
    api.state.store = store

    @api.exception_handler(ToolError)
    async def tool_error(request: Request, exc: ToolError) -> JSONResponse:
        statuses = {
            "forbidden": 403,
            "not_found": 404,
            "invalid_request": 400,
            "needs_clarification": 409,
        }
        return JSONResponse(
            Failure(error=ErrorDetail(code=exc.code, message=exc.message)).model_dump(),
            status_code=statuses[exc.code],
        )

    @api.exception_handler(RequestValidationError)
    @api.exception_handler(ValidationError)
    async def validation_error(request: Request, exc: Exception) -> JSONResponse:
        return await tool_error(
            request,
            ToolError(
                "invalid_request",
                "Invalid request. Check required fields, types, dates and allowed arguments in GET /tools.",
            ),
        )

    @api.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException) -> JSONResponse:
        return await tool_error(
            request,
            ToolError(
                "not_found" if exc.status_code == 404 else "invalid_request",
                "Unknown route or unsupported HTTP method.",
            ),
        )

    @api.exception_handler(Exception)
    async def unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.error("Unexpected request failure: %s", type(exc).__name__)
        return JSONResponse(
            Failure(
                error=ErrorDetail(
                    code="invalid_request",
                    message="Request could not be completed. Retry later.",
                )
            ).model_dump(),
            status_code=500,
        )

    @api.get("/tools")
    async def tools() -> list[dict[str, Any]]:
        return [
            {
                "name": name,
                "description": description,
                "parameters": model.model_json_schema(by_alias=True),
            }
            for name, (model, description) in TOOLS.items()
        ]

    @api.post("/reset")
    async def reset() -> Success:
        await run_in_threadpool(store.reset)
        return Success(data={"reset": True})

    @api.post("/tools/{tool_name}")
    async def call(tool_name: str, envelope: Envelope) -> Success:
        return Success(
            data=await run_in_threadpool(service.execute, tool_name, envelope)
        )

    return api
