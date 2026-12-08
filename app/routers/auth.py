from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import get_optional_user, home_path, login_user, logout_user, verify_password
from app.db import get_session
from app.models import User
from app.services import audit
from app.services.notifications import normalize_pk_phone
from app.templating import render

router = APIRouter()


@router.get("/")
def root(user: User | None = Depends(get_optional_user)):
    return RedirectResponse(home_path(user) if user else "/login", status_code=303)


@router.get("/login")
def login_form(request: Request, user: User | None = Depends(get_optional_user)):
    if user:
        return RedirectResponse(home_path(user), status_code=303)
    return render(request, "login.html")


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
            {"error": "Phone number ya password ghalat hai.", "phone": phone},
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
