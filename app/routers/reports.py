"""Daily report (P7): today's money in/out per hostel + combined, with a WhatsApp summary."""

from datetime import date, timedelta

from fastapi import APIRouter, Depends, Request
from sqlmodel import Session, select

from app.auth import require_staff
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
                 user: User = Depends(require_staff), session: Session = Depends(get_session)):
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
