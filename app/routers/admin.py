"""Owner-only: the team (managers, staff, technicians: add / move / permissions / block) and settings."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import PERMISSIONS, Forbidden, require_owner
from app.db import get_session
from app.i18n import t
from app.models import Hostel, Organization, Role, User, Worker, WorkerTrade
from app.services import admin, approvals, fees, repairs, summary
from app.services.flash import flash
from app.templating import render

router = APIRouter(prefix="/owner")


def _hostels(session: Session, user: User) -> list[Hostel]:
    return list(session.exec(select(Hostel).where(Hostel.organization_id == user.organization_id)
                             .order_by(Hostel.id)))


ROLE_CHOICES = (Role.manager, Role.staff, Role.technician)


def _team_page(request: Request, session: Session, user: User, status_code: int = 200, **extra):
    members = admin.team(session, user.organization_id)
    trades = {w.user_id: w.trade.value for w in session.exec(
        select(Worker).where(Worker.organization_id == user.organization_id, Worker.user_id.is_not(None)))}
    return render(request, "owner/team.html", {
        "members": members, "hostels": _hostels(session, user), "trades": trades, "roles": ROLE_CHOICES,
        "permissions": PERMISSIONS, "trade_labels": repairs.TRADE_LABELS, "min_password": admin.MIN_PASSWORD,
        **extra}, status_code=status_code)


@router.get("/team")
def team_page(request: Request, user: User = Depends(require_owner), session: Session = Depends(get_session)):
    return _team_page(request, session, user)


@router.get("/managers")
def managers_page(_user: User = Depends(require_owner)):
    return RedirectResponse("/owner/team", status_code=303)


@router.post("/team")
@router.post("/managers")
async def member_add(request: Request, user: User = Depends(require_owner), session: Session = Depends(get_session)):
    form = await request.form()
    role = Role(form.get("role") or "manager")
    hostel_id = int(form.get("hostel_id") or 0)
    trade = WorkerTrade(form.get("trade")) if form.get("trade") in WorkerTrade.__members__ else None
    try:
        if role not in ROLE_CHOICES:
            raise ValueError("Choose a role")
        m = admin.add_member(session, actor=user, role=role, name=form.get("name", ""), phone=form.get("phone", ""),
                             password=form.get("password", ""), hostel_id=hostel_id,
                             permissions=form.getlist("perm"), trade=trade)
    except ValueError as e:
        session.rollback()
        return _team_page(request, session, user, 400, error=str(e), form={
            "name": form.get("name", ""), "phone": form.get("phone", ""), "hostel_id": hostel_id,
            "role": role.value, "perms": form.getlist("perm"), "trade": form.get("trade", "")})
    session.commit()
    flash(request, t("{name} added as {role}. Login: {phone} with the password you set.",
                     name=m.name, role=t(m.role.value), phone=form.get("phone", "")))
    return RedirectResponse("/owner/team", status_code=303)


@router.post("/team/{uid}")
@router.post("/managers/{uid}")
async def member_update(uid: int, request: Request, user: User = Depends(require_owner),
                        session: Session = Depends(get_session)):
    m = session.get(User, uid)
    if m is None or m.organization_id != user.organization_id:
        raise Forbidden()
    form = await request.form()
    role = Role(form["role"]) if form.get("role") in Role.__members__ else None
    trade = WorkerTrade(form.get("trade")) if form.get("trade") in WorkerTrade.__members__ else None
    try:
        if role is not None and role not in ROLE_CHOICES:
            raise ValueError("Choose a role")
        admin.update_member(session, actor=user, member=m, name=form.get("name", ""),
                            hostel_id=int(form.get("hostel_id") or 0), active=form.get("active") == "1",
                            new_password=form.get("new_password", ""), role=role,
                            permissions=form.getlist("perm") if form.get("has_perms") else None, trade=trade)
    except PermissionError as e:
        raise Forbidden() from e
    except ValueError as e:
        session.rollback()
        flash(request, str(e), "error")
        return RedirectResponse("/owner/team", status_code=303)
    session.commit()
    flash(request, "Saved" if m.is_active else t("{name} is blocked and can't log in any more", name=m.name))
    return RedirectResponse("/owner/team", status_code=303)


# ---------- settings ----------


@router.get("/settings")
def settings_page(request: Request, user: User = Depends(require_owner), session: Session = Depends(get_session)):
    org = session.get(Organization, user.organization_id)
    accts = {a["method"]: a for a in (org.settings or {}).get("payment_accounts", [])}
    return render(request, "owner/settings.html", {
        "org": org, "accts": accts, "limit": approvals.approval_limit(session, org.id),
        "deposit": fees.default_deposit(session, org.id), "report_time": summary.report_time(org)})


@router.post("/settings")
async def settings_save(request: Request, user: User = Depends(require_owner),
                        session: Session = Depends(get_session)):
    form = await request.form()
    accounts = {m: {"title": form.get(f"{m}_title", ""), "number": form.get(f"{m}_number", "")}
                for m in admin.ACCOUNT_METHODS}
    try:
        admin.save_settings(session, actor=user, accounts=accounts,
                            approval_limit=int(form.get("approval_limit") or 0),
                            security_deposit=int(form.get("security_deposit") or 0),
                            report_time=form.get("report_time") or None)
    except ValueError as e:
        session.rollback()
        msg = str(e)
        flash(request, msg if "negative" in msg or "report" in msg else "Please enter whole numbers for amounts",
              "error")
        return RedirectResponse("/owner/settings", status_code=303)
    session.commit()
    flash(request, "Settings saved")
    return RedirectResponse("/owner/settings", status_code=303)
