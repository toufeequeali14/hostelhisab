"""Daily cash handover: the manager hands the day's cash to the owner, the owner confirms what he got.

expected = cash received that day (fees + deposits paid in cash) minus that day's approved expenses,
taken from the records. A gap between expected and what the owner counts is shown to the owner in red.
"""

from datetime import date, timedelta

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app.auth import can
from app.models import CashHandover, HandoverStatus, Hostel, Role, User, utcnow
from app.services import audit
from app.services.fees import today_pkt

WINDOW_DAYS = 7  # how far back the screen and the owner's alert look


def expected_by_hostel(session: Session, hostel_ids: list[int], day: date) -> dict[int, int]:
    from app.routers.reports import day_figures  # the daily report already does this sum

    return {hid: max(f["net_cash"], 0) for hid, f in day_figures(session, hostel_ids, day).items()}


def recent(session: Session, hostel_ids: list[int], days: int = WINDOW_DAYS) -> list[dict]:
    """One row per hostel per day, newest first: expected cash, the handover (if any), and whether it's missing."""
    today = today_pkt()
    start = today - timedelta(days=days - 1)
    rows = session.exec(select(CashHandover).where(CashHandover.hostel_id.in_(hostel_ids),
                                                   CashHandover.day >= start)).all()
    by_key = {(r.hostel_id, r.day): r for r in rows}
    hostels = {h.id: h for h in session.exec(select(Hostel).where(Hostel.id.in_(hostel_ids)))}
    out = []
    for i in range(days):
        day = today - timedelta(days=i)
        exp = expected_by_hostel(session, hostel_ids, day)
        for hid in hostel_ids:
            h = by_key.get((hid, day))
            out.append({"day": day, "hostel": hostels[hid], "expected": h.expected if h else exp.get(hid, 0),
                        "handover": h, "is_today": day == today,
                        "missing": h is None and day < today and exp.get(hid, 0) > 0})
    return out


def attention(session: Session, hostel_ids: list[int]) -> dict:
    """For the owner's home screen."""
    rows = recent(session, hostel_ids)
    return {
        "to_confirm": sum(1 for r in rows if r["handover"] and r["handover"].status == HandoverStatus.pending),
        "missing": sum(1 for r in rows if r["missing"]),
        "short": sum(max(r["handover"].short, 0) for r in rows if r["handover"]),
    }


def submit(session: Session, *, user: User, hostel_id: int, day: date, amount: int, note: str = "") -> CashHandover:
    if user.role not in (Role.manager, Role.staff) or not can(user, "cash") or user.hostel_id != hostel_id:
        raise PermissionError("Only this hostel's manager (or staff allowed to) hands over its cash")
    today = today_pkt()
    if day > today or day < today - timedelta(days=WINDOW_DAYS - 1):
        raise ValueError("Pick a day from the last week")
    if amount < 0:
        raise ValueError("Amount can't be negative")
    h = CashHandover(organization_id=user.organization_id, hostel_id=hostel_id, day=day,
                     expected=expected_by_hostel(session, [hostel_id], day)[hostel_id],
                     handed_over=amount, note=note.strip()[:200], submitted_by=user.id)
    session.add(h)
    try:
        session.flush()
    except IntegrityError:
        session.rollback()
        raise ValueError("Cash for this day is already handed over") from None
    audit.record(session, actor=user, action="create", entity=h)
    return h


def receive(session: Session, *, owner: User, handover: CashHandover, amount: int | None = None,
            note: str = "") -> CashHandover:
    if owner.role != Role.owner or handover.organization_id != owner.organization_id:
        raise PermissionError("Only the owner confirms cash")
    if handover.status != HandoverStatus.pending:
        raise ValueError("Already confirmed")
    before = audit.snapshot(handover)
    handover.received_amount = handover.handed_over if amount is None else amount
    handover.owner_note = note.strip()[:200]
    handover.status = HandoverStatus.received
    handover.received_by, handover.received_at = owner.id, utcnow()
    session.add(handover)
    session.flush()
    audit.record(session, actor=owner, action="approve", entity=handover, before=before)
    return handover
