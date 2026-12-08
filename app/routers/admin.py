"""Owner-only: managers (add / move / block / reset password) and organisation settings."""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import Forbidden, require_owner
from app.db import get_session
from app.models import Hostel, Organization, User
from app.services import admin, approvals, fees
from app.services.flash import flash
from app.templating import render

router = APIRouter(prefix="/owner")


def _hostels(session: Session, user: User) -> list[Hostel]:
    return list(session.exec(select(Hostel).where(Hostel.organization_id == user.organization_id)
                             .order_by(Hostel.id)))


def _managers_page(request: Request, session: Session, user: User, status_code: int = 200, **extra):
    return render(request, "owner/managers.html", {
        "managers": admin.managers(session, user.organization_id), "hostels": _hostels(session, user),
        "min_password": admin.MIN_PASSWORD, **extra}, status_code=status_code)


@router.get("/managers")
def managers_page(request: Request, user: User = Depends(require_owner), session: Session = Depends(get_session)):
    return _managers_page(request, session, user)


@router.post("/managers")
def manager_add(request: Request, name: str = Form(""), phone: str = Form(""), password: str = Form(""),
                hostel_id: int = Form(0), user: User = Depends(require_owner),
                session: Session = Depends(get_session)):
    try:
        m = admin.add_manager(session, actor=user, name=name, phone=phone, password=password, hostel_id=hostel_id)
    except ValueError as e:
        session.rollback()
        return _managers_page(request, session, user, 400, error=str(e),
                              form={"name": name, "phone": phone, "hostel_id": hostel_id})
    session.commit()
    flash(request, f"{m.name} is now a manager. Login: {phone} with the password you set.")
    return RedirectResponse("/owner/managers", status_code=303)


@router.post("/managers/{uid}")
def manager_update(uid: int, request: Request, name: str = Form(""), hostel_id: int = Form(0),
                   active: str = Form(""), new_password: str = Form(""),
                   user: User = Depends(require_owner), session: Session = Depends(get_session)):
    m = session.get(User, uid)
    if m is None or m.organization_id != user.organization_id:
        raise Forbidden()
    try:
        admin.update_manager(session, actor=user, manager=m, name=name, hostel_id=hostel_id,
                             active=active == "1", new_password=new_password)
    except PermissionError as e:
        raise Forbidden() from e
    except ValueError as e:
        session.rollback()
        flash(request, str(e), "error")
        return RedirectResponse("/owner/managers", status_code=303)
    session.commit()
    flash(request, "Saved" if m.is_active else f"{m.name} is blocked and can't log in any more")
    return RedirectResponse("/owner/managers", status_code=303)


# ---------- settings ----------


@router.get("/settings")
def settings_page(request: Request, user: User = Depends(require_owner), session: Session = Depends(get_session)):
    org = session.get(Organization, user.organization_id)
    accts = {a["method"]: a for a in (org.settings or {}).get("payment_accounts", [])}
    return render(request, "owner/settings.html", {
        "org": org, "accts": accts, "limit": approvals.approval_limit(session, org.id),
        "deposit": fees.default_deposit(session, org.id)})


@router.post("/settings")
async def settings_save(request: Request, user: User = Depends(require_owner),
                        session: Session = Depends(get_session)):
    form = await request.form()
    accounts = {m: {"title": form.get(f"{m}_title", ""), "number": form.get(f"{m}_number", "")}
                for m in admin.ACCOUNT_METHODS}
    try:
        admin.save_settings(session, actor=user, accounts=accounts,
                            approval_limit=int(form.get("approval_limit") or 0),
                            security_deposit=int(form.get("security_deposit") or 0))
    except ValueError as e:
        session.rollback()
        flash(request, str(e) if "negative" in str(e) else "Please enter whole numbers for amounts", "error")
        return RedirectResponse("/owner/settings", status_code=303)
    session.commit()
    flash(request, "Settings saved")
    return RedirectResponse("/owner/settings", status_code=303)
