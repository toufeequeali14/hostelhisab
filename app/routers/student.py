"""Student self-service. A student only ever sees their own record."""

from datetime import date

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import or_
from sqlmodel import Session, select

from app.auth import require_student
from app.db import get_session
from app.models import (
    AuditLog,
    Hostel,
    MaintenanceTicket,
    Notice,
    Organization,
    Payment,
    PaymentComplaint,
    PaymentMethod,
    Room,
    Rule,
    User,
)
from app.scoping import student_for_user
from app.services import fees, mess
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
        "food": mess.today_menu(session, st.hostel_id),
        "meal_labels": {m.value: v for m, v in mess.MEAL_LABELS.items()},
        "deposit_paid": fees.deposits_paid(session, [st.id]).get(st.id, 0),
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
    text = (f"*Fee complaint #{c.id}* - {hostel.name}\n"
            f"Student: {st.name} (Room {room.number if room else '-'})\n"
            f"Amount paid: {pkr(c.amount_claimed)} via {c.method.value} on {c.date_paid:%d %b %Y}\n"
            f"Paid to: {c.paid_to or '-'}\n"
            f"Message: {c.message or '-'}\n"
            f"App me abhi bhi unpaid dikh raha hai. Meharbani kar ke check karein.")
    return render(request, "student/complaint_sent.html", {
        "c": c, "wa_owner": whatsapp_link(org.owner_phone, text)})


