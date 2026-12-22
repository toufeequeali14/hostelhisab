"""Who has paid / not paid: monthly fees and security deposits. Owner (any hostel) and managers (own hostel)."""

import re

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import func
from sqlmodel import Session, select

from app.auth import require_perm
from app.db import get_session
from app.i18n import t
from app.models import (
    FeeInvoice,
    Hostel,
    Payment,
    PaymentMethod,
    Room,
    Student,
    StudentStatus,
    User,
)
from app.scoping import allowed_hostel_ids, get_student_or_403, pick_hostels
from app.services import fees
from app.services.notifications import whatsapp_link
from app.services.storage import storage
from app.templating import pkr, render

router = APIRouter()

STATUS_ORDER = {"unpaid": 0, "partial": 1, "pending": 0, "paid": 2, "collected": 2}


def _hostels(session: Session, ids: list[int]) -> dict[int, Hostel]:
    return {h.id: h for h in session.exec(select(Hostel).where(Hostel.id.in_(ids)).order_by(Hostel.id))}


# ---------- monthly fees: paid / partial / unpaid ----------


@router.get("/fees")
def fees_list(request: Request, month: str = "", status: str = "all", h: str | None = None,
              user: User = Depends(require_perm("fees")), session: Session = Depends(get_session)):
    ids, selected = pick_hostels(request, session, user, h)
    months = list(session.exec(select(FeeInvoice.month).where(FeeInvoice.hostel_id.in_(ids))
                               .distinct().order_by(FeeInvoice.month.desc())))
    if not re.fullmatch(r"\d{4}-\d{2}", month or "") or month not in months:
        month = fees.current_month() if fees.current_month() in months else (months[0] if months else
                                                                              fees.current_month())
    paid_by_inv = dict(session.exec(
        select(Payment.invoice_id, func.sum(Payment.amount))
        .join(FeeInvoice, FeeInvoice.id == Payment.invoice_id)
        .where(Payment.deleted_at.is_(None), FeeInvoice.month == month, FeeInvoice.hostel_id.in_(ids))
        .group_by(Payment.invoice_id)).all())
    raw = session.exec(
        select(FeeInvoice, Student, Room)
        .join(Student, Student.id == FeeInvoice.student_id)
        .join(Room, Room.id == Student.room_id, isouter=True)
        .where(FeeInvoice.hostel_id.in_(ids), FeeInvoice.month == month, Student.deleted_at.is_(None))).all()
    hostels = _hostels(session, ids)
    pays_by_inv: dict[int, list[Payment]] = {}
    for p in session.exec(select(Payment).where(Payment.invoice_id.in_([inv.id for inv, _, _ in raw]),
                                                Payment.deleted_at.is_(None)).order_by(Payment.created_at)):
        pays_by_inv.setdefault(p.invoice_id, []).append(p)
    receivers = dict(session.exec(select(User.id, User.name).where(
        User.id.in_(list({p.received_by_user_id for ps in pays_by_inv.values() for p in ps})))).all()) \
        if pays_by_inv else {}
    today = fees.today_pkt()
    rows, counts = [], {"all": 0, "paid": 0, "partial": 0, "unpaid": 0}
    tot = {"expected": 0, "collected": 0, "outstanding": 0}
    for inv, st, room in raw:
        total = fees.invoice_total(inv)
        paid = int(paid_by_inv.get(inv.id, 0) or 0)
        bal = max(total - paid, 0)
        state = "paid" if bal == 0 else "partial" if paid > 0 else "unpaid"
        counts["all"] += 1
        counts[state] += 1
        tot["expected"] += total
        tot["collected"] += min(paid, total)
        tot["outstanding"] += bal
        if status in ("paid", "partial", "unpaid") and state != status:
            continue
        rows.append({
            "inv": inv, "st": st, "room": room, "hostel": hostels[st.hostel_id], "total": total, "paid": paid,
            "balance": bal, "state": state, "overdue": bal > 0 and inv.due_date < today,
            "wa": fees.reminder_whatsapp(st, hostels[st.hostel_id], bal, 1) if bal else None,
            "pays": [{"p": p, "by": fees.paid_by_label(p, st), "receiver": receivers.get(p.received_by_user_id, "-")}
                     for p in pays_by_inv.get(inv.id, [])],
        })
    rows.sort(key=lambda r: (STATUS_ORDER[r["state"]], not r["overdue"], r["hostel"].id,
                             r["room"].number if r["room"] else "", r["st"].name))
    tot["pct"] = round(100 * tot["collected"] / tot["expected"]) if tot["expected"] else 0
    return render(request, "money/fees.html", {
        "rows": rows, "counts": counts, "tot": tot, "month": month, "months": months, "status": status,
        "selected": selected, "chip_hostels": list(_hostels(session, allowed_hostel_ids(session, user)).values()),
        "multi": len(ids) > 1,
    })


# ---------- security deposits: collected / partial / pending ----------


@router.get("/deposits")
def deposits_list(request: Request, status: str = "all", h: str | None = None,
                  user: User = Depends(require_perm("fees")), session: Session = Depends(get_session)):
    ids, selected = pick_hostels(request, session, user, h)
    raw = session.exec(
        select(Student, Room).join(Room, Room.id == Student.room_id, isouter=True)
        .where(Student.hostel_id.in_(ids), Student.status == StudentStatus.active,
               Student.deleted_at.is_(None))).all()
    paid_map = fees.deposits_paid(session, [s.id for s, _ in raw])
    hostels = _hostels(session, ids)
    rows, counts = [], {"all": 0, "collected": 0, "partial": 0, "pending": 0}
    tot = {"required": 0, "held": 0, "pending": 0}
    for st, room in raw:
        paid = paid_map.get(st.id, 0)
        state = fees.deposit_status(st.security_deposit, paid)
        left = max(st.security_deposit - paid, 0)
        counts["all"] += 1
        counts[state] += 1
        tot["required"] += st.security_deposit
        tot["held"] += paid
        tot["pending"] += left
        if status in ("collected", "partial", "pending") and state != status:
            continue
        hostel = hostels[st.hostel_id]
        rows.append({
            "st": st, "room": room, "hostel": hostel, "paid": paid, "left": left, "state": state,
            "wa": whatsapp_link(st.phone, t(
                "Hello {name},\nA reminder from {hostel}: {left} of your security deposit is still due "
                "(total {total}, refunded at check-out). Please pay it and keep your receipt. Thank you.",
                name=st.name, hostel=hostel.name, left=pkr(left), total=pkr(st.security_deposit))) if left else None,
        })
    rows.sort(key=lambda r: (STATUS_ORDER[r["state"]], r["hostel"].id, r["room"].number if r["room"] else "",
                             r["st"].name))
    return render(request, "money/deposits.html", {
        "rows": rows, "counts": counts, "tot": tot, "status": status, "selected": selected,
        "chip_hostels": list(_hostels(session, allowed_hostel_ids(session, user)).values()), "multi": len(ids) > 1,
    })


@router.get("/students/{student_id}/deposit")
def deposit_form(student_id: int, request: Request, user: User = Depends(require_perm("fees")),
                 session: Session = Depends(get_session)):
    st = get_student_or_403(session, user, student_id)
    paid = fees.deposits_paid(session, [st.id]).get(st.id, 0)
    return render(request, "money/deposit_new.html", {
        "st": st, "paid": paid, "left": max(st.security_deposit - paid, 0), "methods": list(PaymentMethod)})


@router.post("/students/{student_id}/deposit")
def deposit_create(
    student_id: int, request: Request, amount: int = Form(...),
    method: PaymentMethod = Form(PaymentMethod.cash), reference: str = Form(""),
    paid_by: str = Form(""), proof: UploadFile | None = File(None),
    user: User = Depends(require_perm("fees")), session: Session = Depends(get_session),
):
    st = get_student_or_403(session, user, student_id)
    try:
        if st.status != StudentStatus.active:
            raise ValueError("Student has checked out")
        proof_key = storage.save(proof, "payments") if proof and proof.filename else None
        p = fees.record_deposit(session, actor=user, student=st, amount=amount, method=method,
                                reference=reference.strip(), proof_image=proof_key, paid_by=paid_by)
    except ValueError as e:
        session.rollback()
        paid = fees.deposits_paid(session, [st.id]).get(st.id, 0)
        return render(request, "money/deposit_new.html", {
            "st": st, "paid": paid, "left": max(st.security_deposit - paid, 0), "methods": list(PaymentMethod),
            "error": str(e), "amount": amount, "method": method.value, "reference": reference,
            "paid_by": paid_by}, status_code=400)
    session.commit()
    return RedirectResponse(f"/payments/{p.id}/receipt?new=1", status_code=303)
