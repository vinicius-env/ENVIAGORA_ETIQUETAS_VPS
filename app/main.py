from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from prometheus_fastapi_instrumentator import Instrumentator
from sqlalchemy.orm import Session

from . import models
from .bootstrap import ensure_default_admin, init_db
from .config import get_settings
from .database import SessionLocal, get_db
from .deps import get_current_user
from .logging_config import configure_logging
from .routes.admin import router as admin_router
from .routes.auth import router as auth_router
from .routes.jobs import api_router as public_jobs_router
from .routes.jobs import router as jobs_router
from .broker import redis_broker  # noqa: F401

settings = get_settings()
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    configure_logging()
    init_db()
    db = SessionLocal()
    ensure_default_admin(db)
    db.close()
    logger.info("Application started")
    yield
    logger.info("Application stopped")


app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins_list or ["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory="app/static"), name="static")
templates = Jinja2Templates(directory="app/templates")

app.include_router(auth_router)
app.include_router(admin_router)
app.include_router(jobs_router)
app.include_router(public_jobs_router)

Instrumentator().instrument(app).expose(app, include_in_schema=False, endpoint="/metrics")


@app.get("/health")
def health():
    return {"status": "ok", "service": settings.app_name}


@app.get("/login", response_class=HTMLResponse)
def login_page(request: Request, error: int | None = Query(default=None)):
    return templates.TemplateResponse(request, "login.html", {"error": bool(error)})


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/dashboard")


@app.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
def dashboard(request: Request, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    query = db.query(models.UploadJob)
    if current_user.role != models.UserRole.admin:
        query = query.filter(models.UploadJob.created_by_user_id == current_user.id)
    jobs = query.order_by(models.UploadJob.created_at.desc()).limit(20).all()
    return templates.TemplateResponse(request, "dashboard.html", {"user": current_user, "jobs": jobs})


@app.get("/admin/panel", response_class=HTMLResponse, include_in_schema=False)
def admin_users_page(request: Request, db: Session = Depends(get_db), current_user: models.User = Depends(get_current_user)):
    if current_user.role != models.UserRole.admin:
        return RedirectResponse(url="/dashboard")
    users = db.query(models.User).order_by(models.User.created_at.desc()).all()
    api_keys = db.query(models.ApiKey).order_by(models.ApiKey.created_at.desc()).all()
    return templates.TemplateResponse(request, "admin_users.html", {"user": current_user, "users": users, "api_keys": api_keys})
