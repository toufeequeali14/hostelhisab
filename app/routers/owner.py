"""Owner-only screens: dashboard, complaints, approvals, audit log."""

from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import func
from sqlmodel import Session, select

from app.auth import Forbidden, require_owner
from app.db import get_session
from app.i18n import t
from app.models import (
    ApprovalStatus,
    AuditLog,
    ComplaintStatus,
    EditRequest,
    Expense,
    FeeInvoice,
    Hostel,
    MaintenanceTicket,
    OnlinePayment,
    OnlinePaymentStatus,
    Payment,
    PaymentComplaint,
    RequestStatus,
    Room,
    Student,
    TicketStatus,
    User,
    Worker,
)
from app.scoping import allowed_hostel_ids, pick_hostels
from app.services import approvals, cash, fees, metrics, online
from app.services.flash import flash
from app.services.notifications import whatsapp_link
from app.templating import PKT, pkr, render

router = APIRouter(prefix="/owner")


def _own(obj, user: User):
    if obj is None or obj.organization_id != user.organization_id:
        raise Forbidden()
    return obj


# ---------- dashboard ----------


@router.get("")
def dashboard(request: Request, h: str | None = None, user: User = Depends(require_owner),
              session: Session = Depends(get_session)):
    ids, selected = pick_hostels(request, session, user, h)
    all_hostels = session.exec(select(Hostel).where(Hostel.id.in_(allowed_hostel_ids(session, user)))
                               .order_by(Hostel.id)).all()
    hostels = [x for x in all_hostels if x.id in ids]
    figs = metrics.hostel_figures(session, ids)
    complaints = session.exec(
        select(PaymentComplaint, Student, Hostel)
        .join(Student, Student.id == PaymentComplaint.student_id)
        .join(Hostel, Hostel.id == PaymentComplaint.hostel_id)
        .where(PaymentComplaint.organization_id == user.organization_id,
               PaymentComplaint.status == ComplaintStatus.open)
        .order_by(PaymentComplaint.created_at.desc())).all()
    recent = session.exec(
        select(Payment, Student, Hostel, User)
        .join(Student, Student.id == Payment.student_id)
        .join(Hostel, Hostel.id == Payment.hostel_id)
        .join(User, User.id == Payment.received_by_user_id)
        .where(Payment.hostel_id.in_(ids), Payment.deleted_at.is_(None))
        .order_by(Payment.created_at.desc()).limit(6)).all()
    daily = metrics.daily_collection(session, ids, days=14)
    open_repairs = session.exec(select(func.count(MaintenanceTicket.id)).where(
        MaintenanceTicket.hostel_id.in_(ids),
        MaintenanceTicket.status.in_([TicketStatus.reported, TicketStatus.assigned, TicketStatus.in_progress]))).one()
    t = metrics.totals(figs)
    return render(request, "owner/dashboard.html", {
        "open_repairs": open_repairs, "cash_att": cash.attention(session, ids),
        "pc": metrics.month_paid_count(session, ids, fees.current_month()),
        "attention": len(attention_rows(session, user, ids, selected, complaints=len(complaints), t=t)),
        "hostels": hostels, "figs": figs, "t": metrics.totals(figs), "daily": daily,
        "daily_max": max([d["total"] for d in daily] + [1]),
        "complaints": complaints, "recent": recent, "chip_hostels": all_hostels, "selected": selected,
        "pending": metrics.pending_approvals_count(session, user.organization_id),
        "now": datetime.now(PKT), "month": fees.current_month(),
    })


def attention_rows(session: Session, user: User, ids: list[int], selected: int | None,
                   complaints: int | None = None, t: dict | None = None) -> list[dict]:
    """What needs the owner, money first. Each row: group, href, icon, tone, title, sub, value, color."""
    if complaints is None:
        complaints = session.exec(select(func.count(PaymentComplaint.id)).where(
            PaymentComplaint.organization_id == user.organization_id,
            PaymentComplaint.status == ComplaintStatus.open)).one()
    t = t or metrics.totals(metrics.hostel_figures(session, ids))
    ca = cash.attention(session, ids)
    pending = metrics.pending_approvals_count(session, user.organization_id)
    amp = f"&h={selected}" if selected else ""
    red, orange, blue = "#D70015", "#C93400", "#0071E3"
    rows = []
    if complaints:
        rows.append(("money", "/owner/complaints", "!", red, "Fee not recorded", "Students say they paid",
                     complaints, red))
    if ca["short"]:
        rows.append(("money", "/cash", "Rs", red, "Cash short", "Less than recorded", pkr(ca["short"]), red))
    if ca["missing"]:
        rows.append(("money", "/cash", "Rs", red, "Cash not handed over", "Manager still holds it", ca["missing"], red))
    if ca["to_confirm"]:
        rows.append(("money", "/cash", "Rs", orange, "Cash to count", "Today's cash box", ca["to_confirm"], "#B25000"))
    if pending:
        rows.append(("you", "/owner/approvals", "✓", orange, "Approvals", "Expenses and changes", pending, "#B25000"))
    if t["defaulters"]:
        rows.append(("you", f"/fees?status=unpaid{amp}", "Rs", blue, "Overdue fees", "Students not paid yet",
                     t["defaulters"], "#1D1D1F"))
    keys = ("group", "href", "icon", "bg", "title", "sub", "value", "color")
    return [dict(zip(keys, r, strict=True)) for r in rows]


@router.get("/attention")
def attention(request: Request, h: str | None = None, user: User = Depends(require_owner),
              session: Session = Depends(get_session)):
    ids, selected = pick_hostels(request, session, user, h)
    return render(request, "owner/attention.html", {"rows": attention_rows(session, user, ids, selected),
                                                    "selected": selected})


@router.get("/more")
def more_redirect():
    return RedirectResponse("/more", status_code=303)


# ---------- payment complaints (owner only, rule 5) ----------


@router.get("/complaints")
def complaints(request: Request, user: User = Depends(require_owner), session: Session = Depends(get_session)):
    rows = session.exec(
        select(PaymentComplaint, Student, Hostel)
        .join(Student, Student.id == PaymentComplaint.student_id)
        .join(Hostel, Hostel.id == PaymentComplaint.hostel_id)
        .where(PaymentComplaint.organization_id == user.organization_id)
        .order_by(PaymentComplaint.status != ComplaintStatus.open, PaymentComplaint.created_at.desc())).all()
    return render(request, "owner/complaints.html", {"rows": rows})


@router.get("/complaints/{cid}")
def complaint_detail(cid: int, request: Request, user: User = Depends(require_owner),
                     session: Session = Depends(get_session)):
    c = _own(session.get(PaymentComplaint, cid), user)
    st = session.get(Student, c.student_id)
    hostel = session.get(Hostel, c.hostel_id)
    open_invs = [i for i in fees.student_invoices(session, st.id) if i["balance"] > 0]
    open_invs.reverse()
    recent_payments = session.exec(select(Payment).where(Payment.student_id == st.id)
                                   .order_by(Payment.created_at.desc()).limit(5)).all()
    manager = session.exec(select(User).where(User.hostel_id == hostel.id, User.role == "manager")).first()
    wa_manager = whatsapp_link(manager.phone, t(
        "{hostel}: {name} (Room {room}) says he paid {amount} by {method} on {day}, but there is no entry "
        "in the system. Please explain.",
        hostel=hostel.name, name=st.name, room=session.get(Room, st.room_id).number if st.room_id else "-",
        amount=pkr(c.amount_claimed), method=t(c.method.value.capitalize()), day=c.date_paid.strftime("%d %b"),
    )) if manager else None
    return render(request, "owner/complaint_detail.html", {
        "c": c, "st": st, "hostel": hostel, "open_invs": open_invs, "recent_payments": recent_payments,
        "wa_manager": wa_manager,
        "wa_student": whatsapp_link(st.phone, t("Hello {name}, about your fee complaint #{id}: ",
                                                name=st.name, id=c.id)),
    })


@router.post("/complaints/{cid}/decide")
def complaint_decide(cid: int, request: Request, decision: str = Form(...), note: str = Form(""),
                     invoice_id: int | None = Form(None), amount: int | None = Form(None),
                     user: User = Depends(require_owner), session: Session = Depends(get_session)):
    c = _own(session.get(PaymentComplaint, cid), user)
    inv = session.get(FeeInvoice, invoice_id) if invoice_id else None
    if inv is not None and inv.student_id != c.student_id:
        raise Forbidden()
    try:
        p = approvals.resolve_complaint(session, actor=user, complaint=c, accept=decision == "accept",
                                        note=note, invoice=inv, amount=amount)
    except ValueError as e:
        session.rollback()
        flash(request, str(e), "error")
        return RedirectResponse(f"/owner/complaints/{cid}", status_code=303)
    session.commit()
    if p:
        flash(request, t("Resolved. Payment {no} of {amount} added to the record.",
                         no=p.receipt_no, amount=pkr(p.amount)))
        return RedirectResponse(f"/payments/{p.id}/receipt?new=1", status_code=303)
    flash(request, "Complaint resolved." if decision == "accept" else "Complaint rejected.")
    return RedirectResponse("/owner/complaints", status_code=303)


# ---------- approvals inbox (rules 3 & 6) ----------


def _approval_items(session: Session, user: User) -> dict:
    org = user.organization_id
    hostels = {h.id: h for h in session.exec(select(Hostel).where(Hostel.organization_id == org))}
    users = {u.id: u for u in session.exec(select(User).where(User.organization_id == org, User.role != "student"))}
    edits = []
    for er in session.exec(select(EditRequest).where(EditRequest.organization_id == org,
                                                     EditRequest.status == RequestStatus.pending)
                           .order_by(EditRequest.created_at)):
        target = session.get(Payment if er.entity_type == "payment" else Expense, er.entity_id)
        st = session.get(Student, target.student_id) if er.entity_type == "payment" else None
        edits.append({"er": er, "target": target, "st": st})
    expenses = session.exec(select(Expense).where(Expense.organization_id == org,
                                                  Expense.approval_status == ApprovalStatus.pending,
                                                  Expense.deleted_at.is_(None))
                            .order_by(Expense.created_at)).all()
    tickets = session.exec(select(MaintenanceTicket).where(
        MaintenanceTicket.organization_id == org,
        MaintenanceTicket.approval_status == ApprovalStatus.pending)).all()
    workers = {w.id: w for w in session.exec(select(Worker).where(Worker.organization_id == org))}
    rooms = {r.id: r for r in session.exec(select(Room).where(Room.organization_id == org))}
    onl = []
    for op in session.exec(select(OnlinePayment).where(OnlinePayment.organization_id == org,
                                                       OnlinePayment.status == OnlinePaymentStatus.pending)
                           .order_by(OnlinePayment.created_at)):
        inv = session.get(FeeInvoice, op.invoice_id)
        left = fees.invoice_total(inv) - fees.invoice_paid(session, inv.id)
        onl.append({"op": op, "st": session.get(Student, op.student_id), "inv": inv, "left": left,
                    "after": left - op.amount})
    return {"edits": edits, "expenses": expenses, "tickets": tickets, "online": onl,
            "hostels": hostels, "users": users,
            "workers": workers, "rooms": rooms,
            "limit": approvals.approval_limit(session, org)}


@router.get("/approvals")
def approvals_inbox(request: Request, user: User = Depends(require_owner), session: Session = Depends(get_session)):
    return render(request, "owner/approvals.html", _approval_items(session, user))


@router.post("/approvals/{kind}/{obj_id}")
def approvals_decide(kind: str, obj_id: int, request: Request, decision: str = Form(...),
                     user: User = Depends(require_owner), session: Session = Depends(get_session)):
    approve = decision == "approve"
    if kind == "edit":
        approvals.decide_edit_request(session, actor=user, er=_own(session.get(EditRequest, obj_id), user),
                                      approve=approve)
    elif kind == "expense":
        approvals.decide_expense(session, actor=user, expense=_own(session.get(Expense, obj_id), user),
                                 approve=approve)
    elif kind == "online":
        op = _own(session.get(OnlinePayment, obj_id), user)
        try:
            p = online.decide(session, actor=user, op=op, approve=approve)
        except ValueError as e:
            session.rollback()
            flash(request, str(e), "error")
            return RedirectResponse("/owner/approvals", status_code=303)
        session.commit()
        wa = fees.receipt_whatsapp(session, p) if p else None
        if request.headers.get("HX-Request"):
            return render(request, "owner/_decided.html", {"approve": approve, "wa": wa,
                                                           "receipt": f"/payments/{p.id}/receipt" if p else None})
        flash(request, "Verified: receipt created" if approve else "Rejected")
        return RedirectResponse(f"/payments/{p.id}/receipt?new=1" if p else "/owner/approvals", status_code=303)
    elif kind == "ticket":
        approvals.decide_ticket(session, actor=user, ticket=_own(session.get(MaintenanceTicket, obj_id), user),
                                approve=approve)
    else:
        raise Forbidden()
    session.commit()
    if request.headers.get("HX-Request"):
        return render(request, "owner/_decided.html", {"approve": approve})
    flash(request, "Approved" if approve else "Rejected")
    return RedirectResponse("/owner/approvals", status_code=303)


# ---------- audit log ----------

ACTION_LABELS = {
    "create": "Created", "update": "Changed", "approve": "Approved", "reject": "Rejected",
    "request_edit": "Asked to edit", "soft_delete": "Voided", "login": "Logged in", "resolve": "Resolved",
    "checkout": "Checked out", "generate_invoices": "Generated invoices", "reset_password": "Reset password",
}


@router.get("/audit")
def audit_log(request: Request, hostel_id: int | None = None, actor_id: int | None = None, action: str = "",
              entity: str = "", start: date | None = None, end: date | None = None, page: int = 1,
              user: User = Depends(require_owner), session: Session = Depends(get_session)):
    org = user.organization_id
    q = select(AuditLog).where(AuditLog.organization_id == org)
    if hostel_id:
        q = q.where(AuditLog.hostel_id == hostel_id)
    if actor_id:
        q = q.where(AuditLog.actor_user_id == actor_id)
    if action:
        q = q.where(AuditLog.action == action)
    if entity:
        q = q.where(AuditLog.entity_type == entity)
    else:
        q = q.where(AuditLog.action != "login")
    if start:
        q = q.where(AuditLog.created_at >= datetime.combine(start, time.min, tzinfo=PKT))
    if end:
        q = q.where(AuditLog.created_at < datetime.combine(end + timedelta(days=1), time.min, tzinfo=PKT))
    per = 40
    rows = session.exec(q.order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                        .offset((page - 1) * per).limit(per + 1)).all()
    hostels = session.exec(select(Hostel).where(Hostel.organization_id == org).order_by(Hostel.id)).all()
    staff = session.exec(select(User).where(User.organization_id == org, User.role != "student")
                         .order_by(User.role, User.name)).all()
    actor_ids = {r.actor_user_id for r in rows if r.actor_user_id}
    actors = {u.id: u for u in session.exec(select(User).where(User.id.in_(actor_ids)))} if actor_ids else {}
    return render(request, "owner/audit.html", {
        "rows": rows[:per], "has_more": len(rows) > per, "page": page, "hostels": hostels,
        "hostel_map": {h.id: h for h in hostels}, "staff": staff, "actors": actors,
        "labels": ACTION_LABELS,
        "f": {"hostel_id": hostel_id, "actor_id": actor_id, "action": action, "entity": entity,
              "start": start, "end": end},
    })


# ---------- daily WhatsApp report (at the owner's chosen time; demo = one tap to WhatsApp) ----------


@router.get("/summary")
def night_summary(request: Request, user: User = Depends(require_owner), session: Session = Depends(get_session)):
    from app.models import Organization
    from app.services import summary

    org = session.get(Organization, user.organization_id)
    s = summary.build(session, org, fees.today_pkt(), base_url=str(request.base_url))
    return render(request, "owner/summary.html", {
        "s": s, "send_at": summary.time_label(summary.report_time(org)), "now": datetime.now(PKT),
        "last": org.settings or {},
        "wa": whatsapp_link(org.owner_phone, s["text"])})


# ---------- assistant (P10) ----------

ASSIST_EXAMPLES = ["Who has fees due in Hostel 2?", "How much cash came in today?",
                   "Which hostel collected the least this month?", "Who did no work today?"]


@router.get("/assistant")
def assistant_page(request: Request, user: User = Depends(require_owner)):
    request.session.pop("chat", None)  # a fresh conversation each time the screen opens
    return render(request, "owner/assistant.html", {"examples": ASSIST_EXAMPLES})


@router.post("/assistant")
def assistant_ask(request: Request, q: str = Form(...), user: User = Depends(require_owner),
                  session: Session = Depends(get_session)):
    from app.services import assistant

    q = q.strip()[:300]
    history = request.session.get("chat", [])
    answer = assistant.ask(session, user, q, history) if q else {"text": "", "sources": [], "engine": "basic"}
    # Keep the last two turns so follow-ups ("aur Hostel 3?") work; short, it lives in the cookie.
    request.session["chat"] = (history + [{"role": "user", "content": q},
                                          {"role": "assistant", "content": answer["text"][:400]}])[-4:]
    return render(request, "owner/_answer.html", {"q": q, "a": answer})
