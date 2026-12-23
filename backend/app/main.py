import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import errors
from app.api.admin import router as admin_router
from app.api.public import router as public_router
from app.api.public.cors import PublicCORS
from app.config import get_settings
from app.db import get_engine
from app.logs import setup as setup_logging
from app.observability import install as install_observability
from app.observability import production_problems
from app.services.auth import ensure_super_admin

log = logging.getLogger("supportbot")


@asynccontextmanager
async def lifespan(_: FastAPI):
    s = get_settings()
    if s.app_env == "production" and (problems := production_problems(s)):
        raise RuntimeError("unsafe production settings: " + "; ".join(problems))
    if s.superadmin_email and s.superadmin_password:
        if await ensure_super_admin(s.superadmin_email, s.superadmin_password):
            log.warning("created platform super admin %s", s.superadmin_email)
    yield
    await get_engine().dispose()


def create_app() -> FastAPI:
    s = get_settings()
    if s.app_env != "test":
        setup_logging(s.log_format, s.log_level)
    app = FastAPI(
        title="SupportBot API", version="0.1.0", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json"
    )
    app.add_middleware(
        CORSMiddleware, allow_origins=s.cors_origins, allow_methods=["*"], allow_headers=["*"], allow_credentials=False
    )
    app.add_middleware(PublicCORS)  # answers /api/v1 preflights for widget sites
    install_observability(app)      # outermost: request id, access log, metrics, /health, /metrics
    errors.install(app)
    app.include_router(admin_router)
    app.include_router(public_router)

    return app


app = create_app()
