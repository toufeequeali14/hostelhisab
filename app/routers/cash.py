"""Cash handover screen: managers hand over the day's cash, the owner confirms it."""

from datetime import date

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import Forbidden, require_owner, require_perm
from app.db import get_session
from app.i18n import t
from app.models import CashHandover, Hostel, Role, User
from app.scoping import allowed_hostel_ids, pick_hostels
from app.services import cash
from app.services.flash import flash
from app.templating import pkr, render

router = APIRouter(prefix="/cash")


@router.get("")
def cash_page(request: Request, h: str | None = None, user: User = Depends(require_perm("cash")),
              session: Session = Depends(get_session)):
    ids, selected = pick_hostels(request, session, user, h)
    rows = cash.recent(session, ids)
    return render(request, "ops/cash.html", {
        "rows": rows, "selected": selected,
        "chip_hostels": session.exec(select(Hostel).where(Hostel.id.in_(allowed_hostel_ids(session, user)))
                                     .order_by(Hostel.id)).all(),
        "today_row": (next((r for r in rows if r["is_today"]), None)
                      if user.role in (Role.manager, Role.staff) else None),
        "names": {u.id: u.name for u in session.exec(select(User).where(
            User.organization_id == user.organization_id, User.role != Role.student))},
    })


@router.post("")
def cash_submit(request: Request, day: date = Form(...), amount: int = Form(...), note: str = Form(""),
                user: User = Depends(require_perm("cash")), session: Session = Depends(get_session)):
    if user.role not in (Role.manager, Role.staff):
        raise Forbidden()  # the owner receives cash; he doesn't hand it over
    try:
        h = cash.submit(session, user=user, hostel_id=user.hostel_id, day=day, amount=amount, note=note)
    except ValueError as e:
        flash(request, str(e), "error")
        return RedirectResponse("/cash", status_code=303)
    session.commit()
    flash(request, t("{amount} handed over. The owner will confirm it.", amount=pkr(h.handed_over)))
    return RedirectResponse("/cash", status_code=303)


@router.post("/{hid}/receive")
def cash_receive(hid: int, request: Request, amount: int | None = Form(None), note: str = Form(""),
                 user: User = Depends(require_owner), session: Session = Depends(get_session)):
    h = session.get(CashHandover, hid)
    if h is None or h.organization_id != user.organization_id:
        raise Forbidden()
    try:
        cash.receive(session, owner=user, handover=h, amount=amount, note=note)
    except ValueError as e:
        flash(request, str(e), "error")
        return RedirectResponse("/cash", status_code=303)
    session.commit()
    flash(request, t("Received {amount}.", amount=pkr(h.received_amount))
          + (" " + t("{amount} short.", amount=pkr(h.short)) if h.short > 0 else ""),
          "error" if h.short > 0 else "success")
    return RedirectResponse("/cash", status_code=303)
