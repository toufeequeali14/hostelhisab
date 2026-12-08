"""Maintenance tickets: reported -> assigned -> in_progress -> done -> confirmed (rules 6 and 7)."""

from datetime import timedelta

from sqlalchemy import func
from sqlmodel import Session, select

from app.models import (
    ApprovalStatus,
    Hostel,
    MaintenanceTicket,
    Role,
    Room,
    TicketStatus,
    User,
    Worker,
    WorkerTrade,
    utcnow,
)
from app.services import audit
from app.services.approvals import approval_limit
from app.services.fees import pkt_month_bounds_utc, shift_month

STEPS = [TicketStatus.reported, TicketStatus.assigned, TicketStatus.in_progress, TicketStatus.done,
         TicketStatus.confirmed]
STATUS_LABELS = {
    TicketStatus.reported: "Reported", TicketStatus.assigned: "Worker assigned",
    TicketStatus.in_progress: "Work started", TicketStatus.done: "Work done", TicketStatus.confirmed: "Confirmed fixed",
}
TRADE_LABELS = {
    WorkerTrade.plumber: "Plumber", WorkerTrade.electrician: "Electrician", WorkerTrade.carpenter: "Carpenter",
    WorkerTrade.mechanic: "AC / motor", WorkerTrade.painter: "Painter / seepage", WorkerTrade.other: "Other",
}


def total_cost(t: MaintenanceTicket) -> int:
    return (t.parts_cost or 0) + (t.labour_cost or 0)


def _require(t: MaintenanceTicket, *allowed: TicketStatus) -> None:
    if t.status not in allowed:
        raise ValueError(f"This repair is already '{STATUS_LABELS[t.status]}'")


def _change(session: Session, actor: User, t: MaintenanceTicket, action: str, **fields) -> MaintenanceTicket:
    before = audit.snapshot(t)
    for k, v in fields.items():
        setattr(t, k, v)
    session.add(t)
    session.flush()
    audit.record(session, actor=actor, action=action, entity=t, before=before)
    return t


def report(session: Session, *, actor: User, hostel: Hostel, room: Room | None, category: WorkerTrade,
           description: str, issue_photo: str | None = None) -> MaintenanceTicket:
    if not description.strip():
        raise ValueError("Please describe the problem")
    if room is not None and room.hostel_id != hostel.id:
        raise ValueError("Room is not in this hostel")
    t = MaintenanceTicket(organization_id=hostel.organization_id, hostel_id=hostel.id,
                          room_id=room.id if room else None, reported_by_user_id=actor.id, category=category,
                          description=description.strip(), issue_photo=issue_photo)
    session.add(t)
    session.flush()
    audit.record(session, actor=actor, action="create", entity=t)
    return t


def assign(session: Session, *, actor: User, ticket: MaintenanceTicket, worker: Worker) -> MaintenanceTicket:
    _require(ticket, TicketStatus.reported, TicketStatus.assigned)
    if worker.organization_id != ticket.organization_id:
        raise ValueError("Unknown worker")
    return _change(session, actor, ticket, "assign", worker_id=worker.id, status=TicketStatus.assigned)


def start(session: Session, *, actor: User, ticket: MaintenanceTicket, before_photo: str | None) -> MaintenanceTicket:
    _require(ticket, TicketStatus.assigned)
    return _change(session, actor, ticket, "start", status=TicketStatus.in_progress, time_in=utcnow(),
                   before_photo=before_photo or ticket.before_photo)


def finish(session: Session, *, actor: User, ticket: MaintenanceTicket, work_done: str, parts_cost: int,
           labour_cost: int, after_photo: str | None, bill_image: str | None) -> MaintenanceTicket:
    _require(ticket, TicketStatus.in_progress)
    if parts_cost < 0 or labour_cost < 0:
        raise ValueError("Costs can't be negative")
    if not work_done.strip():
        raise ValueError("Please write what work was done")
    cost = parts_cost + labour_cost
    if actor.role == Role.owner:
        appr = ApprovalStatus.approved
    else:
        appr = (ApprovalStatus.auto_approved if cost <= approval_limit(session, ticket.organization_id)
                else ApprovalStatus.pending)
    return _change(session, actor, ticket, "finish", status=TicketStatus.done, time_out=utcnow(),
                   work_done=work_done.strip(), parts_cost=parts_cost, labour_cost=labour_cost,
                   after_photo=after_photo or ticket.after_photo, bill_image=bill_image or ticket.bill_image,
                   approval_status=appr, decided_by=actor.id if appr == ApprovalStatus.approved else None)


def can_confirm(user: User, t: MaintenanceTicket) -> bool:
    """Rule 7: the student who reported it, or the owner, confirms the fix. Never the manager who did the job."""
    return t.status == TicketStatus.done and (
        user.role == Role.owner or (user.role == Role.student and user.id == t.reported_by_user_id))


def confirm(session: Session, *, actor: User, ticket: MaintenanceTicket) -> MaintenanceTicket:
    if not can_confirm(actor, ticket):
        raise PermissionError("Only the person who reported the problem (or the owner) can confirm it")
    return _change(session, actor, ticket, "confirm", status=TicketStatus.confirmed,
                   student_confirmed_at=utcnow())


def reopen(session: Session, *, actor: User, ticket: MaintenanceTicket) -> MaintenanceTicket:
    """Reporter says it's NOT fixed: back to the worker."""
    if not can_confirm(actor, ticket):
        raise PermissionError("Not allowed")
    return _change(session, actor, ticket, "reopen", status=TicketStatus.assigned)


# ---------- reports ----------


def recurring(session: Session, hostel_ids: list[int], days: int = 90) -> list[dict]:
    """Same room + same kind of problem reported 2+ times in `days` days."""
    since = utcnow() - timedelta(days=days)
    rows = session.exec(
        select(MaintenanceTicket.hostel_id, MaintenanceTicket.room_id, MaintenanceTicket.category,
               func.count(MaintenanceTicket.id),
               func.sum(MaintenanceTicket.parts_cost + MaintenanceTicket.labour_cost))
        .where(MaintenanceTicket.hostel_id.in_(hostel_ids), MaintenanceTicket.room_id.is_not(None),
               MaintenanceTicket.created_at >= since)
        .group_by(MaintenanceTicket.hostel_id, MaintenanceTicket.room_id, MaintenanceTicket.category)
        .having(func.count(MaintenanceTicket.id) >= 2)).all()
    return sorted(({"hostel_id": h, "room_id": r, "category": WorkerTrade(c), "count": n, "cost": int(cost or 0)}
                   for h, r, c, n, cost in rows), key=lambda x: (-x["count"], -x["cost"]))


def cost_per_worker(session: Session, hostel_ids: list[int], days: int = 90) -> list[dict]:
    since = utcnow() - timedelta(days=days)
    rows = session.exec(
        select(MaintenanceTicket.worker_id, func.count(MaintenanceTicket.id),
               func.sum(MaintenanceTicket.parts_cost + MaintenanceTicket.labour_cost))
        .where(MaintenanceTicket.hostel_id.in_(hostel_ids), MaintenanceTicket.worker_id.is_not(None),
               MaintenanceTicket.created_at >= since)
        .group_by(MaintenanceTicket.worker_id)).all()
    return sorted(({"worker_id": w, "jobs": n, "cost": int(c or 0)} for w, n, c in rows), key=lambda x: -x["cost"])


def cost_by_hostel_month(session: Session, hostel_ids: list[int], month: str, months: int = 3) -> dict:
    """{month: {hostel_id: cost}} for the last `months` months (repair tickets only)."""
    out = {}
    for i in range(months - 1, -1, -1):
        m = shift_month(month, -i)
        m0, m1 = pkt_month_bounds_utc(m)
        out[m] = {h: int(v or 0) for h, v in session.exec(
            select(MaintenanceTicket.hostel_id, func.sum(MaintenanceTicket.parts_cost + MaintenanceTicket.labour_cost))
            .where(MaintenanceTicket.hostel_id.in_(hostel_ids), MaintenanceTicket.created_at >= m0,
                   MaintenanceTicket.created_at < m1)
            .group_by(MaintenanceTicket.hostel_id)).all()}
    return out
