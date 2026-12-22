from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import get_optional_user, home_path, login_user, logout_user, verify_password
from app.config import get_settings
from app.db import get_session
from app.i18n import t
from app.models import Organization, User
from app.services import audit
from app.services.notifications import normalize_pk_phone
from app.templating import render

router = APIRouter()


@router.get("/")
def root(user: User | None = Depends(get_optional_user)):
    return RedirectResponse(home_path(user) if user else "/login", status_code=303)


@router.get("/login")
def login_form(request: Request, user: User | None = Depends(get_optional_user),
               session: Session = Depends(get_session)):
    if user:
        return RedirectResponse(home_path(user), status_code=303)
    return render(request, "login.html", {"demo": _demo_logins(session), "org_name": _org_name(session)})


def _org_name(session: Session) -> str | None:
    """Name on the sign-in photo. One organisation per deployment for now."""
    org = session.exec(select(Organization).order_by(Organization.id)).first()
    return org.name if org else None


def _demo_logins(session: Session) -> list[dict]:
    if not get_settings().demo_logins:
        return []
    org = session.exec(select(Organization).order_by(Organization.id)).first()
    return (org.settings or {}).get("demo_logins", []) if org else []


@router.post("/login")
def login(
    request: Request,
    phone: str = Form(...),
    password: str = Form(...),
    session: Session = Depends(get_session),
):
    # User.phone is always stored normalised (923001234567), so 0300-1234567 etc. all work.
    user = session.exec(
        select(User).where(User.phone == normalize_pk_phone(phone), User.is_active)
    ).first()

    if user is None or not verify_password(password, user.password_hash):
        return render(
            request,
            "login.html",
            {"error": t("Wrong phone number or password."), "phone": phone, "demo": _demo_logins(session),
             "org_name": _org_name(session)},
            status_code=400,
        )

    login_user(request, user)
    audit.record(session, actor=user, action="login", entity_type="user", entity_id=user.id,
                 hostel_id=user.hostel_id)
    session.commit()
    return RedirectResponse(home_path(user), status_code=303)


@router.post("/logout")
def logout(request: Request):
    logout_user(request)
    return RedirectResponse("/login", status_code=303)
