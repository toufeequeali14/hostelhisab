"""Mess menu: owner + managers view/edit (scoped), students read their own hostel's menu."""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import require_perm, require_student
from app.db import get_session
from app.models import Hostel, Role, User
from app.scoping import allowed_hostel_ids, get_hostel_or_403, pick_hostels, student_for_user
from app.services import mess
from app.services.fees import today_pkt
from app.services.flash import flash
from app.templating import render

router = APIRouter()


def _ctx() -> dict:
    return {"days": mess.DAYS, "meals": [m.value for m in mess.MEALS],
            "meal_labels": {m.value: v for m, v in mess.MEAL_LABELS.items()},
            "meal_times": {m.value: v for m, v in mess.MEAL_TIMES.items()}, "today_wd": today_pkt().weekday()}


@router.get("/mess")
def mess_view(request: Request, h: str | None = None, user: User = Depends(require_perm("mess")),
              session: Session = Depends(get_session)):
    ids, selected = pick_hostels(request, session, user, h)
    hostels = session.exec(select(Hostel).where(Hostel.id.in_(allowed_hostel_ids(session, user)))
                           .order_by(Hostel.id)).all()
    ctx = {"chip_hostels": hostels, "selected": selected, **_ctx()}
    if len(ids) == 1:
        hostel = session.get(Hostel, ids[0])
        ctx.update(hostel=hostel, menu=mess.week_menu(session, hostel.id))
    else:  # owner, all hostels: today's menu side by side
        ctx.update(hostel=None, today=[(hh, mess.today_menu(session, hh.id)) for hh in hostels])
    return render(request, "mess/view.html", ctx)


@router.get("/hostels/{hostel_id}/mess/edit")
def mess_edit_form(hostel_id: int, request: Request, user: User = Depends(require_perm("mess")),
                   session: Session = Depends(get_session)):
    hostel = get_hostel_or_403(session, user, hostel_id)
    many = user.role == Role.owner and len(allowed_hostel_ids(session, user)) > 1
    return render(request, "mess/edit.html", {"hostel": hostel, "menu": mess.week_menu(session, hostel.id),
                                              "can_copy": many, **_ctx()})


@router.post("/hostels/{hostel_id}/mess/edit")
async def mess_edit(hostel_id: int, request: Request, user: User = Depends(require_perm("mess")),
                    session: Session = Depends(get_session)):
    hostel = get_hostel_or_403(session, user, hostel_id)
    form = await request.form()
    items = {(d, m.value): str(form.get(f"m_{d}_{m.value}", "")) for d in range(7) for m in mess.MEALS}
    targets = [hostel]
    if form.get("all_hostels") and user.role == Role.owner:
        targets = [get_hostel_or_403(session, user, hid) for hid in allowed_hostel_ids(session, user)]
    changed = sum(mess.save_menu(session, actor=user, hostel=t, items=items) for t in targets)
    session.commit()
    flash(request, ("Menu saved" + (f" for {len(targets)} hostels" if len(targets) > 1 else "") + ".")
          if changed else "No changes.")
    return RedirectResponse(f"/mess?h={hostel.id}" if user.role == Role.owner else "/mess", status_code=303)


@router.get("/student/mess")
def student_mess(request: Request, user: User = Depends(require_student), session: Session = Depends(get_session)):
    st = student_for_user(session, user)
    hostel = session.get(Hostel, st.hostel_id)
    return render(request, "mess/student.html", {"hostel": hostel, "menu": mess.week_menu(session, hostel.id),
                                                 **_ctx()})
