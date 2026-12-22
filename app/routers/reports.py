"""Daily report (P7): today's money in/out per hostel + combined, with a WhatsApp summary."""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from sqlmodel import Session, select

from app.auth import require_perm
from app.db import get_session
from app.models import ApprovalStatus, Expense, Hostel, Organization, Payment, PaymentKind, Student, User
from app.scoping import allowed_hostel_ids, pick_hostels
from app.services import fees
from app.services.notifications import whatsapp_link
from app.templating import pkr, render

router = APIRouter()

KEYS = ["fee_cash", "fee_online", "deposits", "total_in", "cash_in", "expenses", "pending_expenses", "net_cash",
        "receipts", "new_students", "checkouts"]


def day_figures(session: Session, hostel_ids: list[int], day: date) -> dict[int, dict]:
    d0, d1 = fees.pkt_day_bounds_utc(day)
    out = {h: {k: 0 for k in KEYS} | {"lines": []} for h in hostel_ids}
    for p in session.exec(select(Payment).where(Payment.hostel_id.in_(hostel_ids), Payment.deleted_at.is_(None),
                                                Payment.created_at >= d0, Payment.created_at < d1)):
        f = out[p.hostel_id]
        if p.kind == PaymentKind.deposit:
            f["deposits"] += p.amount
        elif p.method.value == "cash":
            f["fee_cash"] += p.amount
        else:
            f["fee_online"] += p.amount
        if p.method.value == "cash":
            f["cash_in"] += p.amount
        f["total_in"] += p.amount
        f["receipts"] += 1
    for e in session.exec(select(Expense).where(Expense.hostel_id.in_(hostel_ids), Expense.deleted_at.is_(None),
                                                Expense.created_at >= d0, Expense.created_at < d1)):
        f = out[e.hostel_id]
        if e.approval_status == ApprovalStatus.pending:
            f["pending_expenses"] += e.amount
        elif e.approval_status != ApprovalStatus.rejected:
            f["expenses"] += e.amount
            f["lines"].append(e)
    for s in session.exec(select(Student).where(Student.hostel_id.in_(hostel_ids), Student.deleted_at.is_(None))
                          .where((Student.joining_date == day) | (Student.checkout_date == day))):
        out[s.hostel_id]["new_students" if s.joining_date == day else "checkouts"] += 1
    for f in out.values():
        f["net_cash"] = f["cash_in"] - f["expenses"]
    return out


def whatsapp_text(org_name: str, day: date, hostels: list[Hostel], figs: dict, total: dict) -> str:
    lines = [f"*Daily report - {day:%a %d %b %Y}*", org_name, ""]
    for h in hostels:
        f = figs[h.id]
        lines += [f"*{h.name}*",
                  f"Fees: cash {pkr(f['fee_cash'])}, online {pkr(f['fee_online'])}",
                  f"Deposits: {pkr(f['deposits'])}",
                  f"Expenses: {pkr(f['expenses'])}" + (f" (+{pkr(f['pending_expenses'])} pending)"
                                                       if f["pending_expenses"] else ""),
                  f"Cash in hand change: {pkr(f['net_cash'])}",
                  f"New students: {f['new_students']}, check-outs: {f['checkouts']}", ""]
    if len(hostels) > 1:
        lines += ["*Total*", f"Received: {pkr(total['total_in'])} ({total['receipts']} receipts)",
                  f"Expenses: {pkr(total['expenses'])}", f"Cash in hand change: {pkr(total['net_cash'])}"]
    return "\n".join(lines).strip()


@router.get("/report/daily")
def daily_report(request: Request, day: date | None = None, h: str | None = None,
                 user: User = Depends(require_perm("reports")), session: Session = Depends(get_session)):
    ids, selected = pick_hostels(request, session, user, h)
    today = fees.today_pkt()
    day = min(day or today, today)
    all_hostels = session.exec(select(Hostel).where(Hostel.id.in_(allowed_hostel_ids(session, user)))
                               .order_by(Hostel.id)).all()
    hostels = [x for x in all_hostels if x.id in ids]
    figs = day_figures(session, ids, day)
    total = {k: sum(f[k] for f in figs.values()) for k in KEYS}
    org = session.get(Organization, user.organization_id)
    return render(request, "ops/daily.html", {
        "day": day, "prev": day - timedelta(days=1), "next": day + timedelta(days=1) if day < today else None,
        "is_today": day == today, "hostels": hostels, "figs": figs, "total": total,
        "chip_hostels": all_hostels, "selected": selected,
        "wa": whatsapp_link(org.owner_phone, whatsapp_text(org.name, day, hostels, figs, total)),
    })


# ---------- Reports (owner): money in vs out per hostel, today or this month, plus overdue ----------


@router.get("/reports")
def reports_page(request: Request, period: str = "month", user: User = Depends(require_perm("reports")),
                 session: Session = Depends(get_session)):
    from sqlalchemy import func

    from app.models import ApprovalStatus as AS
    from app.models import Room

    ids = allowed_hostel_ids(session, user)
    hostels = session.exec(select(Hostel).where(Hostel.id.in_(ids)).order_by(Hostel.id)).all()
    period = "today" if period == "today" else "month"
    t0, t1 = (fees.pkt_day_bounds_utc(fees.today_pkt()) if period == "today"
              else fees.pkt_month_bounds_utc(fees.current_month()))

    def by_hostel(rows):
        return {hid: int(v or 0) for hid, v in rows}

    money_in = by_hostel(session.exec(
        select(Payment.hostel_id, func.sum(Payment.amount)).where(
            Payment.hostel_id.in_(ids), Payment.deleted_at.is_(None), Payment.created_at >= t0,
            Payment.created_at < t1).group_by(Payment.hostel_id)).all())
    money_out = by_hostel(session.exec(
        select(Expense.hostel_id, func.sum(Expense.amount)).where(
            Expense.hostel_id.in_(ids), Expense.deleted_at.is_(None), Expense.created_at >= t0,
            Expense.created_at < t1, Expense.approval_status.in_([AS.auto_approved, AS.approved]))
        .group_by(Expense.hostel_id)).all())
    top = max([*money_in.values(), *money_out.values(), 1])
    rows = [{"hostel": h, "in": money_in.get(h.id, 0), "out": money_out.get(h.id, 0)} for h in hostels]

    dues = fees.dues_by_student(session, ids, overdue_only=True)
    overdue = []
    hmap = {h.id: h for h in hostels}
    for st, room in session.exec(select(Student, Room).join(Room, Room.id == Student.room_id, isouter=True)
                                 .where(Student.id.in_(list(dues)), Student.deleted_at.is_(None))).all():
        d = dues[st.id]
        overdue.append({"st": st, "room": room, "balance": d["balance"], "months": d["months"],
                        "wa": whatsapp_link(st.guardian_phone or st.phone,
                                            fees.reminder_whatsapp(st, hmap[st.hostel_id], d["balance"], d["months"]))})
    overdue.sort(key=lambda x: -x["balance"])
    total_in, total_out = sum(money_in.values()), sum(money_out.values())
    return render(request, "ops/reports.html", {
        "period": period, "rows": rows, "top": top, "total_in": total_in, "total_out": total_out,
        "overdue": overdue[:12], "overdue_count": len(overdue), "overdue_total": sum(x["balance"] for x in overdue),
        "month": fees.current_month()})
