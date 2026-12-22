"""Team home (staff, technicians), work log, and the owner's work report."""

from datetime import timedelta

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, RedirectResponse
from sqlmodel import Session, select

from app.auth import Forbidden, can, require_team
from app.db import get_session
from app.models import Hostel, MaintenanceTicket, Role, Room, TicketStatus, User, Worker, WorkLog
from app.scoping import allowed_hostel_ids, pick_hostels
from app.services import repairs, work
from app.services.fees import today_pkt
from app.services.flash import flash
from app.services.storage import storage
from app.templating import render

router = APIRouter()

# Screens a staff member may open, by permission: (permission, href, icon, title).
TILES = [
    ("fees", "/fees", "wallet", "Monthly fees"),
    ("students", "/hostels/{h}/students", "users", "Rooms and students"),
    ("expenses", "/expenses", "receipt", "Expenses"),
    ("repairs", "/repairs", "wrench", "Repairs"),
    ("cash", "/cash", "cash", "Cash handover"),
    ("mess", "/mess", "food", "Mess menu"),
    ("notices", "/notices", "bell", "Notices & rules"),
    ("reports", "/report/daily", "chart", "Daily report"),
]


def tiles_for(user: User) -> list[dict]:
    return [{"href": href.format(h=user.hostel_id), "icon": icon, "title": title}
            for perm, href, icon, title in TILES if can(user, perm)]


def my_jobs(session: Session, user: User) -> list[MaintenanceTicket]:
    """Open repair jobs given to this technician."""
    w = session.exec(select(Worker).where(Worker.user_id == user.id)).first()
    if w is None:
        return []
    return list(session.exec(select(MaintenanceTicket).where(
        MaintenanceTicket.worker_id == w.id, MaintenanceTicket.hostel_id.in_(allowed_hostel_ids(session, user)),
        MaintenanceTicket.status.in_([TicketStatus.assigned, TicketStatus.in_progress]))
        .order_by(MaintenanceTicket.created_at)))


@router.get("/team")
def team_home(request: Request, user: User = Depends(require_team), session: Session = Depends(get_session)):
    if user.role in (Role.owner, Role.manager):
        return RedirectResponse("/owner/team" if user.role == Role.owner else "/manager", status_code=303)
    today = today_pkt()
    jobs = my_jobs(session, user)
    return render(request, "team/home.html", {
        "hostel": session.get(Hostel, user.hostel_id) if user.hostel_id else None, "jobs": jobs,
        "rooms": {r.id: r for r in session.exec(
            select(Room).where(Room.id.in_([j.room_id for j in jobs if j.room_id])))},
        "trades": repairs.TRADE_LABELS, "tiles": tiles_for(user),
        "today": work.entries(session, [user.hostel_id], today, today, user_id=user.id) if user.hostel_id else []})


@router.get("/work/new")
def work_new_form(request: Request, user: User = Depends(require_team)):
    if user.role not in work.WRITERS:
        raise Forbidden()
    return render(request, "team/work_new.html", {"areas": work.AREAS, "max_photos": work.MAX_PHOTOS})


@router.post("/work/new")
def work_new(request: Request, area: str = Form(""), description: str = Form(""),
             photos: list[UploadFile] = File(default=[]), user: User = Depends(require_team),
             session: Session = Depends(get_session)):
    try:
        work.log_work(session, actor=user, area=area, description=description, photos=photos)
    except PermissionError as e:
        raise Forbidden() from e
    except ValueError as e:
        session.rollback()
        return render(request, "team/work_new.html", {"areas": work.AREAS, "max_photos": work.MAX_PHOTOS,
                                                      "error": str(e), "area": area, "description": description},
                      status_code=400)
    session.commit()
    flash(request, "Sent. The owner can see it now.")
    return RedirectResponse("/team" if user.role in (Role.staff, Role.technician) else "/work", status_code=303)


@router.get("/work")
def work_report(request: Request, period: str = "today", h: str | None = None, person: int | None = None,
                user: User = Depends(require_team), session: Session = Depends(get_session)):
    """Owner: every hostel. Manager: his hostel. Staff / technician: only his own entries."""
    ids, selected = pick_hostels(request, session, user, h)
    today = today_pkt()
    start, end = (today, today) if period == "today" else (today - timedelta(days=6), today) \
        if period == "week" else (today.replace(day=1), today)
    mine_only = user.role in (Role.staff, Role.technician)
    if mine_only:
        person = user.id
    people = {u.id: u for u in session.exec(select(User).where(User.organization_id == user.organization_id,
                                                               User.role.in_(work.WRITERS)))}
    if person and (person not in people or people[person].hostel_id not in ids):
        raise Forbidden()
    rows = work.entries(session, ids, start, end, user_id=person)
    perf = [] if mine_only else work.performance(session, ids, start, end)
    return render(request, "team/work.html", {
        "rows": rows, "perf": perf, "people": people, "period": period, "person": person, "mine_only": mine_only,
        "start": start, "end": end, "selected": selected,
        "hostels": {x.id: x for x in session.exec(
            select(Hostel).where(Hostel.organization_id == user.organization_id))},
        "chip_hostels": [] if mine_only else session.exec(select(Hostel).where(Hostel.id.in_(
            allowed_hostel_ids(session, user))).order_by(Hostel.id)).all(),
        "can_log": user.role in work.WRITERS})


@router.get("/files/work/{wid}/{i}")
def work_photo(wid: int, i: int, user: User = Depends(require_team), session: Session = Depends(get_session)):
    w = session.get(WorkLog, wid)
    if w is None or w.organization_id != user.organization_id:
        raise Forbidden()
    mine = w.user_id == user.id
    boss = user.role in (Role.owner, Role.manager) and w.hostel_id in allowed_hostel_ids(session, user)
    if not (mine or boss):
        raise Forbidden()
    if not 0 <= i < len(w.photos or []):
        raise Forbidden()
    path = storage.path(w.photos[i])
    if not path.exists():
        raise Forbidden()
    return FileResponse(path, headers={"Cache-Control": "private, max-age=300"})


