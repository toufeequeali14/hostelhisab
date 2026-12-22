"""Dashboard numbers. All figures come straight from the database, scoped to hostel_ids."""

from datetime import timedelta

from sqlalchemy import func
from sqlmodel import Session, select

from app.models import (
    ApprovalStatus,
    ComplaintStatus,
    EditRequest,
    Expense,
    ExpenseCategory,
    FeeInvoice,
    InvoiceStatus,
    MaintenanceTicket,
    Payment,
    PaymentComplaint,
    PaymentKind,
    RequestStatus,
    Room,
    Student,
    StudentStatus,
)
from app.services.fees import (
    ONLINE_METHODS,
    current_month,
    dues_by_student,
    pkt_day_bounds_utc,
    pkt_month_bounds_utc,
    today_pkt,
)
from app.templating import PKT


def _by_hostel(rows) -> dict[int, int]:
    return {hid: int(v or 0) for hid, v in rows}


def hostel_figures(session: Session, hostel_ids: list[int]) -> dict[int, dict]:
    """Per-hostel figures for the current PKT day/month."""
    if not hostel_ids:
        return {}
    month = current_month()
    d0, d1 = pkt_day_bounds_utc(today_pkt())
    m0, m1 = pkt_month_bounds_utc(month)
    live = (Payment.deleted_at.is_(None), Payment.hostel_id.in_(hostel_ids))

    def pay_sum(*where):
        return _by_hostel(session.exec(
            select(Payment.hostel_id, func.sum(Payment.amount)).where(*live, *where)
            .group_by(Payment.hostel_id)).all())

    today_cash = pay_sum(Payment.created_at >= d0, Payment.created_at < d1, Payment.method == "cash")
    today_online = pay_sum(Payment.created_at >= d0, Payment.created_at < d1,
                           Payment.method.in_([m.value for m in ONLINE_METHODS]))
    month_coll = pay_sum(Payment.created_at >= m0, Payment.created_at < m1)

    expected = _by_hostel(session.exec(
        select(FeeInvoice.hostel_id, func.sum(FeeInvoice.amount_due + FeeInvoice.late_fee))
        .where(FeeInvoice.hostel_id.in_(hostel_ids), FeeInvoice.month == month)
        .group_by(FeeInvoice.hostel_id)).all())
    # Collected *against this month's invoices* (excludes old-dues recovery), for the progress bar.
    month_inv_paid = _by_hostel(session.exec(
        select(Payment.hostel_id, func.sum(Payment.amount))
        .join(FeeInvoice, FeeInvoice.id == Payment.invoice_id)
        .where(*live, FeeInvoice.month == month).group_by(Payment.hostel_id)).all())

    active = (Student.hostel_id.in_(hostel_ids), Student.status == StudentStatus.active,
              Student.deleted_at.is_(None))
    students = _by_hostel(session.exec(
        select(Student.hostel_id, func.count(Student.id)).where(*active).group_by(Student.hostel_id)).all())
    deposits_required = _by_hostel(session.exec(
        select(Student.hostel_id, func.sum(Student.security_deposit)).where(*active)
        .group_by(Student.hostel_id)).all())
    # Held = deposit payments actually received from students who are still staying.
    deposits = _by_hostel(session.exec(
        select(Payment.hostel_id, func.sum(Payment.amount))
        .join(Student, Student.id == Payment.student_id)
        .where(*live, *active, Payment.kind == PaymentKind.deposit).group_by(Payment.hostel_id)).all())
    dep_paid_by_student = dict(session.exec(
        select(Payment.student_id, func.sum(Payment.amount))
        .where(*live, Payment.kind == PaymentKind.deposit).group_by(Payment.student_id)).all())
    deposit_due_students: dict[int, int] = {}
    for sid, hid, req in session.exec(select(Student.id, Student.hostel_id, Student.security_deposit)
                                      .where(*active)).all():
        if int(dep_paid_by_student.get(sid, 0) or 0) < req:
            deposit_due_students[hid] = deposit_due_students.get(hid, 0) + 1
    beds = _by_hostel(session.exec(
        select(Room.hostel_id, func.sum(Room.capacity)).where(Room.hostel_id.in_(hostel_ids))
        .group_by(Room.hostel_id)).all())

    exp_ok = (Expense.hostel_id.in_(hostel_ids), Expense.deleted_at.is_(None),
              Expense.created_at >= m0, Expense.created_at < m1,
              Expense.approval_status.in_([ApprovalStatus.auto_approved.value, ApprovalStatus.approved.value]))
    expenses = _by_hostel(session.exec(
        select(Expense.hostel_id, func.sum(Expense.amount)).where(*exp_ok).group_by(Expense.hostel_id)).all())
    repair_exp = _by_hostel(session.exec(
        select(Expense.hostel_id, func.sum(Expense.amount))
        .where(*exp_ok, Expense.category == ExpenseCategory.repair.value).group_by(Expense.hostel_id)).all())
    repair_tix = _by_hostel(session.exec(
        select(MaintenanceTicket.hostel_id,
               func.sum(MaintenanceTicket.parts_cost + MaintenanceTicket.labour_cost))
        .where(MaintenanceTicket.hostel_id.in_(hostel_ids),
               MaintenanceTicket.created_at >= m0, MaintenanceTicket.created_at < m1)
        .group_by(MaintenanceTicket.hostel_id)).all())

    dues: dict[int, int] = {}
    defaulters: dict[int, int] = {}
    student_hostel = dict(session.exec(select(Student.id, Student.hostel_id)
                                       .where(Student.hostel_id.in_(hostel_ids))).all())
    for sid, d in dues_by_student(session, hostel_ids, overdue_only=True).items():
        hid = student_hostel.get(sid)
        dues[hid] = dues.get(hid, 0) + d["balance"]
        defaulters[hid] = defaulters.get(hid, 0) + 1
    out = {}
    for hid in hostel_ids:
        exp_ = expected.get(hid, 0)
        out[hid] = {
            "today_cash": today_cash.get(hid, 0),
            "today_online": today_online.get(hid, 0),
            "today_total": today_cash.get(hid, 0) + today_online.get(hid, 0),
            "month_collection": month_coll.get(hid, 0),
            "month_expected": exp_,
            "month_invoice_paid": month_inv_paid.get(hid, 0),
            "month_pct": round(100 * month_inv_paid.get(hid, 0) / exp_) if exp_ else 0,
            "dues": dues.get(hid, 0),
            "defaulters": defaulters.get(hid, 0),
            "students": students.get(hid, 0),
            "beds": beds.get(hid, 0),
            "empty_beds": max(beds.get(hid, 0) - students.get(hid, 0), 0),
            "occupancy_pct": round(100 * students.get(hid, 0) / beds[hid]) if beds.get(hid) else 0,
            "deposits": deposits.get(hid, 0),
            "deposits_pending": max(deposits_required.get(hid, 0) - deposits.get(hid, 0), 0),
            "deposit_due_students": deposit_due_students.get(hid, 0),
            "expenses": expenses.get(hid, 0),
            "repair_cost": repair_exp.get(hid, 0) + repair_tix.get(hid, 0),
        }
    return out


def totals(figs: dict[int, dict]) -> dict:
    keys = ["today_cash", "today_online", "today_total", "month_collection", "month_expected",
            "month_invoice_paid", "dues", "defaulters", "students", "beds", "empty_beds", "deposits",
            "deposits_pending", "deposit_due_students", "expenses", "repair_cost"]
    t = {k: sum(f[k] for f in figs.values()) for k in keys}
    t["month_pct"] = round(100 * t["month_invoice_paid"] / t["month_expected"]) if t["month_expected"] else 0
    t["occupancy_pct"] = round(100 * t["students"] / t["beds"]) if t["beds"] else 0
    return t


def daily_collection(session: Session, hostel_ids: list[int], days: int = 14) -> list[dict]:
    """Last `days` PKT days, oldest first: {date, cash, online, total}."""
    end = today_pkt()
    start = end - timedelta(days=days - 1)
    s0, _ = pkt_day_bounds_utc(start)
    rows = session.exec(
        select(Payment.created_at, Payment.method, Payment.amount)
        .where(Payment.hostel_id.in_(hostel_ids), Payment.deleted_at.is_(None), Payment.created_at >= s0)
    ).all() if hostel_ids else []
    buckets = {start + timedelta(days=i): {"cash": 0, "online": 0} for i in range(days)}
    for created, method, amount in rows:
        d = created.astimezone(PKT).date()
        if d in buckets:
            buckets[d]["cash" if method == "cash" else "online"] += amount
    return [{"date": d, "cash": v["cash"], "online": v["online"], "total": v["cash"] + v["online"]}
            for d, v in buckets.items()]


def open_complaints_count(session: Session, org_id: int) -> int:
    return session.exec(select(func.count(PaymentComplaint.id)).where(
        PaymentComplaint.organization_id == org_id,
        PaymentComplaint.status == ComplaintStatus.open)).one()


def pending_approvals_count(session: Session, org_id: int) -> int:
    er = session.exec(select(func.count(EditRequest.id)).where(
        EditRequest.organization_id == org_id, EditRequest.status == RequestStatus.pending)).one()
    ex = session.exec(select(func.count(Expense.id)).where(
        Expense.organization_id == org_id, Expense.approval_status == ApprovalStatus.pending,
        Expense.deleted_at.is_(None))).one()
    mt = session.exec(select(func.count(MaintenanceTicket.id)).where(
        MaintenanceTicket.organization_id == org_id,
        MaintenanceTicket.approval_status == ApprovalStatus.pending)).one()
    from app.services.online import pending_count

    return er + ex + mt + pending_count(session, org_id)


def month_paid_count(session: Session, hostel_ids: list[int], month: str) -> dict:
    """This month: active students whose fee is fully paid vs the rest (partial or unpaid, or no invoice yet)."""
    if not hostel_ids:
        return {"paid": 0, "remaining": 0, "total": 0, "pct": 0}
    total = session.exec(select(func.count(Student.id)).where(
        Student.hostel_id.in_(hostel_ids), Student.status == StudentStatus.active,
        Student.deleted_at.is_(None))).one()
    paid = session.exec(select(func.count(FeeInvoice.id)).join(Student, Student.id == FeeInvoice.student_id).where(
        FeeInvoice.hostel_id.in_(hostel_ids), FeeInvoice.month == month, FeeInvoice.status == InvoiceStatus.paid,
        Student.status == StudentStatus.active, Student.deleted_at.is_(None))).one()
    paid = min(paid, total)
    return {"paid": paid, "remaining": total - paid, "total": total,
            "pct": round(100 * paid / total) if total else 0}
