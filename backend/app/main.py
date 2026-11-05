"""FastAPI application entry point for the H-1B Cyber Job Copilot."""
from __future__ import annotations

import os
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from .config import get_settings
from .database import init_db
from .routers import (
    applications,
    contacts,
    daily,
    dashboard,
    discover,
    followups,
    h1b,
    io_excel,
    jobs,
    outreach,
    profile,
    resume,
    sponsors,
)

settings = get_settings()


def _warm_sponsor_index() -> None:
    """Build the ~160k-company match index off the request path."""
    from .database import SessionLocal
    from .job_sources import sponsor_index

    db = SessionLocal()
    try:
        sponsor_index(db)
    finally:
        db.close()


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    threading.Thread(target=_warm_sponsor_index, daemon=True).start()
    yield


app = FastAPI(
    title="H-1B Cyber Job Copilot",
    version="0.1.0",
    description="Job-search copilot with human approval. Phase 1 MVP.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(dashboard.router)
app.include_router(applications.router)
app.include_router(jobs.router)
app.include_router(contacts.router)
app.include_router(followups.router)
app.include_router(io_excel.router)
app.include_router(h1b.router)
app.include_router(sponsors.router)
app.include_router(discover.router)
app.include_router(resume.router)
app.include_router(outreach.router)
app.include_router(daily.router)
app.include_router(profile.router)


@app.middleware("http")
async def no_stale_frontend(request: Request, call_next):
    """Make browsers revalidate app.js/styles.css so updates show on reload."""
    response = await call_next(request)
    if not request.url.path.startswith("/api"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/api/health", tags=["health"])
def health():
    return {"status": "ok"}


# Serve the bundled single-page frontend (zero-build, CDN React).
# Mounted last so it doesn't shadow the /api routes above.
_FRONTEND_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "frontend"
)
@app.get("/", include_in_schema=False)
def index() -> HTMLResponse:
    """index.html with ?v=<mtime> on app.js/styles.css.

    Babel fetches app.js itself and browsers happily reuse a stale cached
    copy, so a changing URL is the only reliable way to get edits picked up.
    """
    with open(os.path.join(_FRONTEND_DIR, "index.html"), encoding="utf-8") as fh:
        html = fh.read()
    for name in ("app.js", "styles.css"):
        mtime = int(os.path.getmtime(os.path.join(_FRONTEND_DIR, name)))
        html = html.replace(f'"/{name}"', f'"/{name}?v={mtime}"')
    return HTMLResponse(html)


if os.path.isdir(_FRONTEND_DIR):
    app.mount(
        "/", StaticFiles(directory=_FRONTEND_DIR, html=True), name="frontend"
    )
