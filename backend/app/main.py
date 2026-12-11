from contextlib import asynccontextmanager
from http import HTTPStatus
import json
import logging
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.exceptions import HTTPException

from app.api.analyses import router as analyses_router
from app.api.assistant import router as assistant_router
from app.api.review import router as review_router
from app.api.body_limits import BodyLimits
from app.api.duplicates import router as duplicate_router
from app.api.cases import router as cases_router
from app.api.fx import router as fx_router
from app.api.reports import router as reports_router
from app.api.runs import router as runs_router
from app.api.sources import router as sources_router
from app.api.uploads import router as uploads_router
from app.api.system import router as system_router
from app.api.setups import router as setup_router
from app.config import Settings
from app.db import connect
from app.security import passwords
from app.security.boundary import trusted_proxy
from app.security.routes import router as auth_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings.load()
    app.state.settings = settings
    app.state.dummy_hash = passwords.dummy_hash()
    app.state.engine = connect(settings.database)
    try:
        yield
    finally:
        app.state.engine.dispose()


app = FastAPI(
    title="Procurement Intelligence",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    openapi_url=None,
)
app.add_middleware(BodyLimits)
app.include_router(auth_router)
app.include_router(system_router)
app.include_router(setup_router)
app.include_router(cases_router)
app.include_router(duplicate_router)
app.include_router(runs_router)
app.include_router(fx_router)
app.include_router(sources_router)
app.include_router(uploads_router)
app.include_router(review_router)
app.include_router(assistant_router)
app.include_router(analyses_router)
app.include_router(reports_router)


def problem(request: Request, status: int, detail: str, *, headers=None, code: str | None = None, field_errors: list | None = None):
    return JSONResponse(
        {
            "type": "about:blank",
            "title": HTTPStatus(status).phrase,
            "status": status,
            "detail": detail,
            "code": code or HTTPStatus(status).name,
            "request_id": str(request.state.request_id),
            **({"field_errors": field_errors} if field_errors else {}),
        },
        status_code=status,
        media_type="application/problem+json",
        headers=headers,
    )


@app.middleware("http")
async def request_boundary(request: Request, call_next):
    request.state.request_id = uuid4()
    path = request.url.path
    if path.startswith("/v1/") and path != "/v1/auth/login" and not trusted_proxy(request):
        response = problem(request, 403, "Forbidden")
    else:
        try:
            response = await call_next(request)
        except Exception:
            logging.getLogger("uvicorn.error").error(json.dumps({
                "event": "unexpected_api_error", "request_id": str(request.state.request_id),
            }))
            response = problem(request, 500, "Unexpected application error")
    if path != "/health/live":
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Request-ID"] = str(request.state.request_id)
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.exception_handler(HTTPException)
async def http_error(request: Request, error: HTTPException):
    return problem(request, error.status_code, error.detail, headers=error.headers)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, error: RequestValidationError):
    fields = [
        {"path": ".".join(str(part)[:64] for part in item["loc"]), "message": item["msg"][:240]}
        for item in error.errors()[:20]
    ]
    return problem(request, 422, fields[0]["message"] if fields else "Invalid request", field_errors=fields)


@app.exception_handler(SQLAlchemyError)
async def database_error(request: Request, _: SQLAlchemyError):
    return problem(request, 503, "Database unavailable", code="DATABASE_UNAVAILABLE")


@app.get("/health/live")
def liveness():
    return {"status": "alive"}


@app.get("/health/ready")
def readiness(request: Request):
    if not trusted_proxy(request):
        return problem(request, 403, "Forbidden")
    with request.app.state.engine.connect() as connection:
        connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
        owner_configured = connection.execute(text("SELECT EXISTS (SELECT 1 FROM owners)")).scalar_one()
    if not owner_configured:
        return JSONResponse({"status": "owner_required", "owner_configured": False}, status_code=503)
    return {"status": "database_ready", "owner_configured": True}
