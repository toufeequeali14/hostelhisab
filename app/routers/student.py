"""Student self-service. A student only ever sees their own record."""

from datetime import date

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import or_
from sqlmodel import Session, select

from app.auth import require_student
from app.db import get_session
from app.i18n import t
from app.models import (
    AuditLog,
    FeeInvoice,
    Hostel,
    MaintenanceTicket,
    Notice,
    OnlinePayment,
    Organization,
    Payment,
    PaymentComplaint,
    PaymentMethod,
    Room,
    Rule,
    User,
)
from app.scoping import student_for_user
from app.services import fees, mess, online
from app.services.flash import flash
from app.services.notifications import whatsapp_link
from app.services.storage import storage
from app.templating import pkr, render

router = APIRouter(prefix="/student")


@router.get("")
def home(request: Request, user: User = Depends(require_student), session: Session = Depends(get_session)):
    st = student_for_user(session, user)
    hostel = session.get(Hostel, st.hostel_id)
    invoices = fees.student_invoices(session, st.id)
    current = next((i for i in invoices if i["inv"].month == fees.current_month()), None)
    payments = session.exec(select(Payment).where(Payment.student_id == st.id, Payment.deleted_at.is_(None))
                            .order_by(Payment.created_at.desc())).all()
    notices = session.exec(select(Notice).where(
        Notice.organization_id == st.organization_id,
        or_(Notice.hostel_id.is_(None), Notice.hostel_id == st.hostel_id))
        .order_by(Notice.created_at.desc()).limit(5)).all()
    rules = session.exec(select(Rule).where(
        Rule.organization_id == st.organization_id,
        or_(Rule.hostel_id.is_(None), Rule.hostel_id == st.hostel_id)).order_by(Rule.order)).all()
    complaints = session.exec(select(PaymentComplaint).where(PaymentComplaint.student_id == st.id)
                              .order_by(PaymentComplaint.created_at.desc())).all()
    org = session.get(Organization, st.organization_id)
    tickets = session.exec(select(MaintenanceTicket).where(MaintenanceTicket.reported_by_user_id == user.id)
                           .order_by(MaintenanceTicket.created_at.desc()).limit(5)).all()
    return render(request, "student/home.html", {
        "tickets": tickets,
        "st": st, "hostel": hostel, "room": session.get(Room, st.room_id) if st.room_id else None,
        "invoices": invoices, "current": current, "balance": sum(i["balance"] for i in invoices),
        "payments": payments, "notices": notices, "rules": rules, "complaints": complaints,
        "accounts": (org.settings or {}).get("payment_accounts", []),
        "online": session.exec(select(OnlinePayment).where(OnlinePayment.student_id == st.id)
                               .order_by(OnlinePayment.created_at.desc()).limit(5)).all(),
        "food": mess.today_menu(session, st.hostel_id),
        "meal_labels": {m.value: v for m, v in mess.MEAL_LABELS.items()},
        "deposit_paid": fees.deposits_paid(session, [st.id]).get(st.id, 0),
        "org_name": org.name,
    })


@router.get("/complaint")
def complaint_form(request: Request, user: User = Depends(require_student),
                   session: Session = Depends(get_session)):
    st = student_for_user(session, user)
    open_invs = [i for i in fees.student_invoices(session, st.id) if i["balance"] > 0]
    return render(request, "student/complaint.html", {
        "st": st, "open_invs": open_invs, "methods": list(PaymentMethod),
        "today": fees.today_pkt().isoformat(), "default_amount": open_invs[-1]["balance"] if open_invs
        else st.monthly_fee})


@router.post("/complaint")
def complaint_create(
    request: Request, amount_claimed: int = Form(...), date_paid: date = Form(...),
    method: PaymentMethod = Form(PaymentMethod.cash), paid_to: str = Form(""), message: str = Form(""),
    screenshot: UploadFile | None = File(None),
    user: User = Depends(require_student), session: Session = Depends(get_session),
):
    st = student_for_user(session, user)
    if amount_claimed <= 0 or date_paid > fees.today_pkt():
        flash(request, "Please enter a valid amount and date.", "error")
        return RedirectResponse("/student/complaint", status_code=303)
    shot = storage.save(screenshot, "complaints") if screenshot and screenshot.filename else None
    c = PaymentComplaint(organization_id=st.organization_id, hostel_id=st.hostel_id, student_id=st.id,
                         amount_claimed=amount_claimed, date_paid=date_paid, method=method,
                         paid_to=paid_to.strip(), message=message.strip(), screenshot=shot)
    session.add(c)
    session.flush()
    # Audit row is minimal: complaint details stay owner-only.
    session.add(AuditLog(organization_id=st.organization_id, hostel_id=st.hostel_id, actor_user_id=user.id,
                         action="create", entity_type="paymentcomplaint", entity_id=c.id,
                         after={"amount_claimed": amount_claimed}))
    session.commit()
    return RedirectResponse(f"/student/complaint/{c.id}/sent", status_code=303)


@router.get("/complaint/{cid}/sent")
def complaint_sent(cid: int, request: Request, user: User = Depends(require_student),
                   session: Session = Depends(get_session)):
    st = student_for_user(session, user)
    c = session.get(PaymentComplaint, cid)
    if c is None or c.student_id != st.id:
        return RedirectResponse("/student", status_code=303)
    org = session.get(Organization, st.organization_id)
    hostel = session.get(Hostel, st.hostel_id)
    room = session.get(Room, st.room_id) if st.room_id else None
    text = t("*Fee complaint #{id}* - {hostel}\nStudent: {name} (Room {room})\nAmount paid: {amount} by {method} "
             "on {day}\nPaid to: {to}\nMessage: {msg}\nThe app still shows it as unpaid. Please check.",
             id=c.id, hostel=hostel.name, name=st.name, room=room.number if room else "-",
             amount=pkr(c.amount_claimed), method=t(c.method.value.capitalize()),
             day=c.date_paid.strftime("%d %b %Y"), to=c.paid_to or "-", msg=c.message or "-")
    return render(request, "student/complaint_sent.html", {
        "c": c, "wa_owner": whatsapp_link(org.owner_phone, text)})




# ---------- pay the owner online (P8): choose method -> account -> "I have paid" -> WhatsApp ----------

METHOD_LOOK = {  # colour of the method tile, short line under its name
    "easypaisa": ("#00A652", "Easypaisa app"),
    "jazzcash": ("#C8102E", "JazzCash app"),
    "bank": ("#0A2540", "Any bank app"),
    "cash": ("#6E6E73", "At the hostel office"),
}


def _pay_ctx(session: Session, st, **extra) -> dict:
    """The month to pay is the oldest one with money left to send (after claims already waiting)."""
    open_invs = []
    for i in reversed(fees.student_invoices(session, st.id)):  # oldest first
        if i["balance"] > 0:
            i["pending"] = online.pending_for_invoice(session, i["inv"].id)
            i["payable"] = max(i["balance"] - i["pending"], 0)
            open_invs.append(i)
    target = next((i for i in open_invs if i["payable"] > 0), None)
    accts = online.accounts(session, st.organization_id)
    org = session.get(Organization, st.organization_id)
    return {"st": st, "target": target, "months_due": len([i for i in open_invs if i["payable"] > 0]),
            "waiting": sum(i["pending"] for i in open_invs), "accounts": accts,
            "methods": [a["method"] for a in accts] + ["cash"], "labels": {**online.METHOD_LABELS, "cash": "Cash"},
            "look": METHOD_LOOK, "org_name": org.name, **extra}


@router.get("/pay")
def pay_method(request: Request, user: User = Depends(require_student), session: Session = Depends(get_session)):
    st = student_for_user(session, user)
    return render(request, "student/pay.html", _pay_ctx(session, st))


@router.get("/pay/{method}")
def pay_account(method: str, request: Request, user: User = Depends(require_student),
                session: Session = Depends(get_session)):
    st = student_for_user(session, user)
    ctx = _pay_ctx(session, st)
    if method == "cash":
        manager = session.exec(select(User).where(User.hostel_id == st.hostel_id, User.role == "manager",
                                                  User.is_active)).first()
        return render(request, "student/pay_cash.html", {**ctx, "manager": manager,
                                                         "hostel": session.get(Hostel, st.hostel_id)})
    account = next((a for a in ctx["accounts"] if a["method"] == method), None)
    if account is None or ctx["target"] is None:
        return RedirectResponse("/student/pay", status_code=303)
    return render(request, "student/pay_account.html", {**ctx, "method": method, "account": account})


@router.post("/pay")
def pay_submit(
    request: Request, invoice_id: int = Form(...), amount: int = Form(...), method: PaymentMethod = Form(...),
    reference: str = Form(""), screenshot: UploadFile | None = File(None),
    user: User = Depends(require_student), session: Session = Depends(get_session),
):
    st = student_for_user(session, user)
    inv = session.get(FeeInvoice, invoice_id)
    try:
        if inv is None or inv.student_id != st.id:
            raise ValueError("Please choose a month")
        shot = storage.save(screenshot, "online") if screenshot and screenshot.filename else None
        op = online.submit(session, user=user, student=st, invoice=inv, amount=amount, method=method,
                           reference=reference, screenshot=shot)
    except ValueError as e:
        session.rollback()
        ctx = _pay_ctx(session, st)
        account = next((a for a in ctx["accounts"] if a["method"] == method.value), None)
        if account is None or ctx["target"] is None:
            flash(request, str(e), "error")
            return RedirectResponse("/student/pay", status_code=303)
        return render(request, "student/pay_account.html", {
            **ctx, "method": method.value, "account": account, "error": str(e), "amount": amount,
            "reference": reference, "open_form": True}, status_code=400)
    session.commit()
    return RedirectResponse(f"/student/pay/{op.id}/sent", status_code=303)


@router.get("/pay/{oid}/sent")
def pay_sent(oid: int, request: Request, user: User = Depends(require_student),
             session: Session = Depends(get_session)):
    st = student_for_user(session, user)
    op = session.get(OnlinePayment, oid)
    if op is None or op.student_id != st.id:
        return RedirectResponse("/student", status_code=303)
    org = session.get(Organization, st.organization_id)
    hostel = session.get(Hostel, st.hostel_id)
    inv = session.get(FeeInvoice, op.invoice_id)
    room = session.get(Room, st.room_id) if st.room_id else None
    lines = [
        f"*Fee paid* · {hostel.name}",
        f"{st.name}, Room {room.number if room else '-'}",
        f"{fees.month_label(inv.month)}: {pkr(op.amount)} by {online.METHOD_LABELS[op.method.value]}",
        f"TXN ID: {op.reference or '-'}",
    ]
    if op.screenshot:  # opens only for the owner, after login
        lines.append(f"Screenshot: {str(request.base_url).rstrip('/')}/files/online/{op.id}")
    lines.append("Please verify in HostelHisab.")
    return render(request, "student/pay_sent.html", {
        "op": op, "inv": inv, "wa_owner": whatsapp_link(org.owner_phone, "\n".join(lines))})
