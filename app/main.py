import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import datetime

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

import app.audit_guard  # noqa: F401  (registers append-only triggers on create_all)
from app.auth import Forbidden, NotAuthenticated
from app.config import BASE_DIR, get_settings
from app.i18n import COOKIE, LANGS, set_lang
from app.routers import admin, auth, cash, files, mess, money, notices, ops, owner, reports, staff, student, work
from app.routers import help as help_router
from app.templating import render

settings = get_settings()
STATIC_DIR = BASE_DIR / "app" / "static"

log = logging.getLogger("hostelhisab")


def _report_tick() -> None:
    from sqlmodel import Session

    from app.db import engine
    from app.services import summary
    from app.services.fees import PKT

    with Session(engine) as session:
        summary.send_due(session, datetime.now(PKT), base_url=settings.public_url)


async def _report_loop() -> None:
    """Once a minute: send each owner's daily WhatsApp report when his chosen time comes."""
    while True:
        try:
            await asyncio.to_thread(_report_tick)
        except Exception:  # never let one bad night stop the loop
            log.exception("daily report failed")
        await asyncio.sleep(60)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(_report_loop()) if settings.report_scheduler else None
    yield
    if task:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


app = FastAPI(title=settings.app_name, docs_url=None, redoc_url=None, lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="hh_session",
    max_age=60 * 60 * 24 * 30,
    same_site="lax",
    https_only=settings.session_https_only,
)


@app.middleware("http")
async def _language(request: Request, call_next):
    """English unless the visitor picked Urdu (cookie)."""
    set_lang(request.cookies.get(COOKIE))
    return await call_next(request)


@app.get("/lang/{code}")
def choose_language(code: str, request: Request, next: str = "/"):
    """English / Urdu switch. Stays chosen on this phone for a year, also across log-outs."""
    if not next.startswith("/") or next.startswith("//"):
        next = "/"
    resp = RedirectResponse(next, status_code=303)
    resp.set_cookie(COOKIE, code if code in LANGS else "en", max_age=60 * 60 * 24 * 365, samesite="lax",
                    httponly=True, secure=settings.session_https_only)
    return resp


app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.exception_handler(NotAuthenticated)
async def _not_authenticated(request: Request, exc: NotAuthenticated):
    if request.headers.get("HX-Request"):
        resp = RedirectResponse("/login", status_code=303)
        resp.headers["HX-Redirect"] = "/login"
        return resp
    return RedirectResponse("/login", status_code=303)


@app.exception_handler(Forbidden)
async def _forbidden(request: Request, exc: Forbidden):
    return render(request, "403.html", status_code=403)


# PWA files must be served from the root so the service worker controls the whole app.
@app.get("/manifest.json", include_in_schema=False)
def manifest():
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    return FileResponse(STATIC_DIR / "sw.js", media_type="application/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/healthz", include_in_schema=False)
def healthz():
    return {"ok": True}


app.include_router(auth.router)
app.include_router(owner.router)
app.include_router(admin.router)
app.include_router(staff.router)
app.include_router(student.router)
app.include_router(money.router)
app.include_router(mess.router)
app.include_router(ops.router)
app.include_router(reports.router)
app.include_router(notices.router)
app.include_router(files.router)
app.include_router(cash.router)
app.include_router(work.router)
app.include_router(help_router.router)
