from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

import app.audit_guard  # noqa: F401  (registers append-only triggers on create_all)
from app.auth import Forbidden, NotAuthenticated
from app.config import BASE_DIR, get_settings
from app.routers import admin, auth, files, mess, money, notices, ops, owner, reports, staff, student
from app.templating import render

settings = get_settings()
STATIC_DIR = BASE_DIR / "app" / "static"

app = FastAPI(title=settings.app_name, docs_url=None, redoc_url=None)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings.secret_key,
    session_cookie="hh_session",
    max_age=60 * 60 * 24 * 30,
    same_site="lax",
    https_only=settings.session_https_only,
)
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
