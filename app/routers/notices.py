"""Notices and rules (P9). Owner: all hostels or one. Manager: own hostel only. Students read them on their home."""

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import or_
from sqlmodel import Session, select

from app.auth import Forbidden, require_perm
from app.db import get_session
from app.models import Hostel, Notice, Role, Rule, User
from app.scoping import allowed_hostel_ids, get_hostel_or_403, pick_hostels
from app.services import audit
from app.services.flash import flash
from app.templating import render

router = APIRouter()


def _target_hostel(session: Session, user: User, hostel_id: str) -> int | None:
    """'' / 'all' = every hostel (owner only); otherwise a hostel the user may manage."""
    if hostel_id in ("", "all"):
        if user.role != Role.owner:
            raise Forbidden()
        return None
    return get_hostel_or_403(session, user, int(hostel_id)).id


def _hostels(session: Session, user: User) -> list[Hostel]:
    return list(session.exec(select(Hostel).where(Hostel.id.in_(allowed_hostel_ids(session, user)))
                             .order_by(Hostel.id)))


def _visible(model, session: Session, user: User, ids: list[int]):
    q = select(model).where(model.organization_id == user.organization_id,
                            or_(model.hostel_id.is_(None), model.hostel_id.in_(ids)))
    return q


@router.get("/notices")
def notices(request: Request, h: str | None = None, user: User = Depends(require_perm("notices")),
            session: Session = Depends(get_session)):
    ids, selected = pick_hostels(request, session, user, h)
    rows = session.exec(_visible(Notice, session, user, ids).order_by(Notice.created_at.desc()).limit(50)).all()
    rules = session.exec(_visible(Rule, session, user, ids).order_by(Rule.hostel_id.is_not(None), Rule.order,
                                                                      Rule.id)).all()
    hostels = _hostels(session, user)
    return render(request, "ops/notices.html", {
        "rows": rows, "rules": rules, "hostels": {x.id: x for x in hostels}, "hostel_list": hostels,
        "chip_hostels": hostels, "selected": selected})


@router.post("/notices")
def notice_create(request: Request, title: str = Form(""), body: str = Form(""), hostel_id: str = Form("all"),
                  user: User = Depends(require_perm("notices")), session: Session = Depends(get_session)):
    hid = _target_hostel(session, user, hostel_id)
    if not title.strip():
        flash(request, "Please write a title", "error")
        return RedirectResponse("/notices", status_code=303)
    n = Notice(organization_id=user.organization_id, hostel_id=hid, title=title.strip()[:120], body=body.strip())
    session.add(n)
    session.flush()
    audit.record(session, actor=user, action="create", entity=n)
    session.commit()
    flash(request, "Notice posted. Students can see it now.")
    return RedirectResponse("/notices", status_code=303)


@router.post("/rules")
def rule_save(request: Request, rule_id: int | None = Form(None), title: str = Form(""), body: str = Form(""),
              hostel_id: str = Form("all"), user: User = Depends(require_perm("notices")),
              session: Session = Depends(get_session)):
    if not title.strip():
        flash(request, "Please write a title", "error")
        return RedirectResponse("/notices#rules", status_code=303)
    if rule_id:
        r = session.get(Rule, rule_id)
        if r is None or r.organization_id != user.organization_id:
            raise Forbidden()
        if r.hostel_id is None and user.role != Role.owner:
            raise Forbidden()  # org-wide rules: owner only
        if r.hostel_id is not None:
            get_hostel_or_403(session, user, r.hostel_id)
        before = audit.snapshot(r)
        r.title, r.body = title.strip()[:120], body.strip()
        action = "update"
    else:
        hid = _target_hostel(session, user, hostel_id)
        n = len(session.exec(select(Rule.id).where(Rule.organization_id == user.organization_id)).all())
        r = Rule(organization_id=user.organization_id, hostel_id=hid, title=title.strip()[:120], body=body.strip(),
                 order=n + 1)
        before, action = None, "create"
    session.add(r)
    session.flush()
    audit.record(session, actor=user, action=action, entity=r, before=before)
    session.commit()
    flash(request, "Rule saved.")
    return RedirectResponse("/notices#rules", status_code=303)
