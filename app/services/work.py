"""Work log: what managers, staff and technicians say they did, with photos as proof.

A sweeper sends "Cleaned 2nd floor washrooms" + photos; a technician adds extra work he did outside a
repair job. Entries are never edited (audited on create). The owner reads the full report any time, and
the daily WhatsApp report carries the same numbers.
"""

from collections import defaultdict
from datetime import date, datetime, timedelta

from fastapi import UploadFile
from sqlmodel import Session, select

from app.models import MaintenanceTicket, Role, TicketStatus, User, Worker, WorkLog
from app.services import audit
from app.services.fees import pkt_day_bounds_utc
from app.services.storage import storage

MAX_PHOTOS = 4
AREAS = ("Rooms", "Washrooms", "Kitchen", "Mess hall", "Corridors", "Outside", "Water tank", "Other")
WRITERS = (Role.manager, Role.staff, Role.technician)


def log_work(session: Session, *, actor: User, area: str, description: str,
             photos: list[UploadFile] | None = None) -> WorkLog:
    if actor.role not in WRITERS or not actor.hostel_id:
        raise PermissionError("Only hostel team members log work")
    description = " ".join((description or "").split())[:500]
    if not description:
        raise ValueError("Please write what you did")
    files = [p for p in (photos or []) if p is not None and p.filename][:MAX_PHOTOS]
    keys = [storage.save(p, "work") for p in files]
    w = WorkLog(organization_id=actor.organization_id, hostel_id=actor.hostel_id, user_id=actor.id,
                area=" ".join((area or "").split())[:60], description=description, photos=keys)
    session.add(w)
    session.flush()
    audit.record(session, actor=actor, action="create", entity=w)
    return w


def _bounds(start: date, end: date) -> tuple[datetime, datetime]:
    return pkt_day_bounds_utc(start)[0], pkt_day_bounds_utc(end)[1]


def entries(session: Session, hostel_ids: list[int], start: date, end: date,
            user_id: int | None = None) -> list[WorkLog]:
    t0, t1 = _bounds(start, end)
    q = select(WorkLog).where(WorkLog.hostel_id.in_(hostel_ids), WorkLog.created_at >= t0, WorkLog.created_at < t1)
    if user_id:
        q = q.where(WorkLog.user_id == user_id)
    return list(session.exec(q.order_by(WorkLog.created_at.desc())))


def performance(session: Session, hostel_ids: list[int], start: date, end: date) -> list[dict]:
    """Per team member, for the period: work entries, photos sent, repair jobs finished, hours on jobs,
    and repair jobs still open with him. Everyone on the team is listed, also those who logged nothing."""
    t0, t1 = _bounds(start, end)
    people = session.exec(select(User).where(User.hostel_id.in_(hostel_ids), User.role.in_(WRITERS),
                                             User.is_active).order_by(User.hostel_id, User.name)).all()
    rows = {u.id: {"user": u, "entries": 0, "photos": 0, "jobs_done": 0, "job_hours": 0.0, "open_jobs": 0,
                   "last": None} for u in people}
    for w in entries(session, hostel_ids, start, end):
        r = rows.get(w.user_id)
        if r:
            r["entries"] += 1
            r["photos"] += len(w.photos or [])
            r["last"] = max(r["last"] or w.created_at, w.created_at)
    worker_user = {w.id: w.user_id for w in session.exec(select(Worker).where(Worker.user_id.is_not(None)))}
    for t in session.exec(select(MaintenanceTicket).where(MaintenanceTicket.hostel_id.in_(hostel_ids),
                                                          MaintenanceTicket.worker_id.is_not(None))):
        r = rows.get(worker_user.get(t.worker_id))
        if not r:
            continue
        if t.time_out and t0 <= _aware(t.time_out) < t1:
            r["jobs_done"] += 1
            if t.time_in:
                r["job_hours"] += max((_aware(t.time_out) - _aware(t.time_in)).total_seconds(), 0) / 3600
        if t.status in (TicketStatus.assigned, TicketStatus.in_progress):
            r["open_jobs"] += 1
    for r in rows.values():
        r["job_hours"] = round(r["job_hours"], 1)
    return list(rows.values())


def _aware(dt: datetime) -> datetime:
    from datetime import UTC

    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def by_hostel(session: Session, hostel_ids: list[int], day: date) -> dict[int, dict]:
    """For the daily report: per hostel, how many entries and who sent nothing today."""
    perf = performance(session, hostel_ids, day, day)
    out: dict[int, dict] = defaultdict(lambda: {"entries": 0, "jobs_done": 0, "silent": []})
    for r in perf:
        o = out[r["user"].hostel_id]
        o["entries"] += r["entries"]
        o["jobs_done"] += r["jobs_done"]
        if not r["entries"] and not r["jobs_done"] and r["user"].role != Role.manager:
            o["silent"].append(r["user"].name)
    return dict(out)


def week_range(today: date) -> tuple[date, date]:
    return today - timedelta(days=6), today
