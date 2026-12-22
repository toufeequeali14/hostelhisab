"""Screens shared by the owner and managers. Every handler scopes data via app.scoping."""

from datetime import date

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlalchemy import func, or_
from sqlmodel import Session, select

from app.auth import Forbidden, get_current_user, require_boss, require_manager, require_perm
from app.db import get_session
from app.i18n import t
from app.models import (
    EditRequest,
    FeeInvoice,
    Hostel,
    MaintenanceTicket,
    Payment,
    PaymentComplaint,
    PaymentMethod,
    RequestStatus,
    Role,
    Room,
    Student,
    StudentStatus,
    TicketStatus,
    User,
)
from app.scoping import get_hostel_or_403, get_student_or_403
from app.services import audit, fees, metrics
from app.services.approvals import create_edit_request
from app.services.flash import flash
from app.services.notifications import normalize_pk_phone
from app.services.storage import storage
from app.templating import pkr, render

router = APIRouter()


def _payment_or_403(session: Session, user: User, payment_id: int) -> Payment:
    p = session.get(Payment, payment_id)
    if p is None:
        raise Forbidden()
    get_student_or_403(session, user, p.student_id)
    return p


def _room_usage(session: Session, hostel_id: int) -> list[dict]:
    used = dict(session.exec(
        select(Student.room_id, func.count(Student.id))
        .where(Student.hostel_id == hostel_id, Student.status == StudentStatus.active,
               Student.deleted_at.is_(None))
        .group_by(Student.room_id)).all())
    rooms = session.exec(select(Room).where(Room.hostel_id == hostel_id).order_by(Room.number)).all()
    return [{"room": r, "used": int(used.get(r.id, 0)), "free": max(r.capacity - int(used.get(r.id, 0)), 0)}
            for r in rooms]


# ---------- hostel home ----------


def hostel_page(request: Request, session: Session, user: User, hostel: Hostel):
    fig = metrics.hostel_figures(session, [hostel.id])[hostel.id]
    recent = session.exec(
        select(Payment, Student).join(Student, Student.id == Payment.student_id)
        .where(Payment.hostel_id == hostel.id, Payment.deleted_at.is_(None))
        .order_by(Payment.created_at.desc()).limit(8)).all()
    invoices_missing = session.exec(
        select(func.count(Student.id)).where(
            Student.hostel_id == hostel.id, Student.status == StudentStatus.active,
            Student.deleted_at.is_(None),
            ~Student.id.in_(select(FeeInvoice.student_id).where(FeeInvoice.month == fees.current_month())))
    ).one()
    my_requests = []
    if user.role == Role.manager:
        my_requests = session.exec(
            select(EditRequest).where(EditRequest.hostel_id == hostel.id)
            .order_by(EditRequest.created_at.desc()).limit(5)).all()
    return render(request, "staff/hostel.html", {
        "hostel": hostel, "f": fig, "recent": recent, "daily": metrics.daily_collection(session, [hostel.id]),
        "invoices_missing": invoices_missing, "month": fees.current_month(), "my_requests": my_requests,
    })


@router.get("/more")
def more(request: Request, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    """The menu: account, history, the hostel's other screens, owner settings. Built per role."""
    from app.auth import home_path
    from app.scoping import allowed_hostel_ids

    ids = allowed_hostel_ids(session, user) if user.role != Role.student else (
        [user.hostel_id] if user.hostel_id else [])
    hostels = session.exec(select(Hostel).where(Hostel.id.in_(ids)).order_by(Hostel.id)).all()
    complaints = session.exec(select(func.count(PaymentComplaint.id)).where(
        PaymentComplaint.organization_id == user.organization_id,
        PaymentComplaint.status == "open")).one() if user.role == Role.owner else 0
    labels = {"manager": "Manager", "staff": "Staff", "technician": "Technician", "student": "Student",
              "owner": "Owner"}
    return render(request, "more.html", {"hostels": hostels, "complaints": complaints, "home": home_path(user),
                                         "role_label": labels[user.role.value]})


@router.get("/manager")
def manager_home(request: Request, user: User = Depends(require_manager),
                 session: Session = Depends(get_session)):
    """Manager home, same order as the owner's: money today -> who paid -> the three daily jobs ->
    his to-do list -> beds and repairs -> today's payments."""
    from app.services import cash

    hostel = get_hostel_or_403(session, user, user.hostel_id or 0)
    hid = hostel.id
    f = metrics.hostel_figures(session, [hid])[hid]
    today = fees.today_pkt()
    start, end = fees.pkt_day_bounds_utc(today)
    todays = session.exec(
        select(Payment, Student).join(Student, Student.id == Payment.student_id)
        .where(Payment.hostel_id == hid, Payment.deleted_at.is_(None), Payment.created_at >= start,
               Payment.created_at < end).order_by(Payment.created_at.desc())).all()
    rows = cash.recent(session, [hid])
    today_cash = next((r for r in rows if r["is_today"]), None)
    open_repairs = session.exec(select(func.count(MaintenanceTicket.id)).where(
        MaintenanceTicket.hostel_id == hid,
        MaintenanceTicket.status.in_([TicketStatus.reported, TicketStatus.assigned, TicketStatus.in_progress]))).one()
    invoices_missing = session.exec(select(func.count(Student.id)).where(
        Student.hostel_id == hid, Student.status == StudentStatus.active, Student.deleted_at.is_(None),
        ~Student.id.in_(select(FeeInvoice.student_id).where(FeeInvoice.month == fees.current_month())))).one()
    waiting = session.exec(select(func.count(EditRequest.id)).where(
        EditRequest.hostel_id == hid, EditRequest.status == RequestStatus.pending)).one()

    todo = []  # (href, icon, bg, title, sub, value, color)
    if invoices_missing:
        todo.append(("#make-fees", "Rs", "#C93400", t("Make this month's fees"),
                     t("{n} students have no fee for {month} yet", n=invoices_missing,
                       month=fees.month_label(fees.current_month())), invoices_missing, "#B25000"))
    missed = sum(1 for r in rows if r["missing"])
    if missed:
        todo.append(("/cash", "Rs", "#D70015", t("Cash not handed over"), t("Earlier days, still with you"),
                     missed, "#D70015"))
    if today_cash and today_cash["handover"] is None and today_cash["expected"] > 0:
        todo.append(("/cash", "Rs", "#1D7A35", t("Hand over today's cash"), t("Before you leave tonight"),
                     pkr(today_cash["expected"]), "#1D1D1F"))
    if f["defaulters"]:
        todo.append(("/fees?status=unpaid", "Rs", "#0071E3", t("Overdue fees"), t("Remind them on WhatsApp"),
                     f["defaulters"], "#1D1D1F"))
    if waiting:
        todo.append(("/payments", "✓", "#6E6E73", t("Waiting for the owner"), t("Your change requests"),
                     waiting, "#6E6E73"))
    keys = ("href", "icon", "bg", "title", "sub", "value", "color")
    return render(request, "staff/manager_home.html", {
        "hostel": hostel, "f": f, "todays": todays, "open_repairs": open_repairs,
        "pc": metrics.month_paid_count(session, [hid], fees.current_month()),
        "todo": [dict(zip(keys, r, strict=True)) for r in todo]})


@router.get("/hostels/{hostel_id}")
def hostel_home(hostel_id: int, request: Request, user: User = Depends(require_boss),
                session: Session = Depends(get_session)):
    return hostel_page(request, session, user, get_hostel_or_403(session, user, hostel_id))


@router.post("/hostels/{hostel_id}/invoices/generate")
def generate_invoices(hostel_id: int, request: Request, user: User = Depends(require_perm("fees")),
                      session: Session = Depends(get_session)):
    hostel = get_hostel_or_403(session, user, hostel_id)
    month = fees.current_month()
    n = fees.generate_invoices(session, user, [hostel.id], month)
    session.commit()
    flash(request, t("{n} invoices generated for {month}", n=n, month=fees.month_label(month)) if n
          else "All invoices for this month already exist")
    return RedirectResponse(f"/hostels/{hostel.id}", status_code=303)


# ---------- students ----------


@router.get("/hostels/{hostel_id}/students")
def students_list(hostel_id: int, request: Request, q: str = "", status: str = "active", dues: str = "",
                  user: User = Depends(require_perm("students", "fees")), session: Session = Depends(get_session)):
    hostel = get_hostel_or_403(session, user, hostel_id)
    query = select(Student, Room).join(Room, Room.id == Student.room_id, isouter=True).where(
        Student.hostel_id == hostel.id, Student.deleted_at.is_(None))
    if status in ("active", "checked_out"):
        query = query.where(Student.status == status)
    if q.strip():
        like = f"%{q.strip()}%"
        query = query.where(or_(Student.name.ilike(like), Student.phone.ilike(like),
                                Student.father_name.ilike(like), Room.number.ilike(like)))
    rows = session.exec(query.order_by(Room.number, Student.name)).all()
    due_map = fees.dues_by_student(session, [hostel.id])
    if dues == "due":
        rows = [r for r in rows if r[0].id in due_map]
    elif dues == "clear":
        rows = [r for r in rows if r[0].id not in due_map]
    ctx = {"hostel": hostel, "rows": rows, "due_map": due_map, "q": q, "status": status, "dues": dues}
    if request.headers.get("HX-Request"):
        return render(request, "staff/_student_rows.html", ctx)
    ctx["rooms"] = _room_usage(session, hostel.id)
    # Per bed: paid / due (this month, not late yet) / overdue, for the colour-coded room grid.
    overdue = fees.dues_by_student(session, [hostel.id], overdue_only=True)
    in_room: dict[int, list] = {}
    for st in session.exec(select(Student).where(Student.hostel_id == hostel.id, Student.deleted_at.is_(None),
                                                 Student.status == StudentStatus.active).order_by(Student.name)):
        state = "overdue" if st.id in overdue else "due" if st.id in due_map else "paid"
        in_room.setdefault(st.room_id, []).append({"st": st, "state": state,
                                                   "balance": due_map.get(st.id, {}).get("balance", 0)})
    ctx["in_room"] = in_room
    ctx["beds_free"] = sum(r["free"] for r in ctx["rooms"])
    ctx["switch_hostels"] = _my_hostels(session, user)
    return render(request, "staff/students.html", ctx)


def _my_hostels(session: Session, user: User) -> list[Hostel]:
    from app.scoping import allowed_hostel_ids

    return list(session.exec(select(Hostel).where(Hostel.id.in_(allowed_hostel_ids(session, user)))
                             .order_by(Hostel.id)))


def _pick_one(request: Request, session: Session, user: User, h: str | None) -> int | None:
    """The hostel to open: the one asked for, else the one picked on the dashboard, else the only one."""
    from app.scoping import pick_hostels

    ids, selected = pick_hostels(request, session, user, h)
    return selected or (ids[0] if len(ids) == 1 else None)


@router.get("/students")
def students_tab(request: Request, h: str | None = None, user: User = Depends(require_perm("students", "fees")),
                 session: Session = Depends(get_session)):
    """Bottom-bar "Students": the rooms of the chosen hostel (first hostel when "All" is chosen)."""
    hid = _pick_one(request, session, user, h) or _my_hostels(session, user)[0].id
    return RedirectResponse(f"/hostels/{hid}/students", status_code=303)


@router.get("/students/new")
def student_new_pick(request: Request, h: str | None = None, user: User = Depends(require_perm("students")),
                     session: Session = Depends(get_session)):
    """Home "Add student": straight to the form, or first ask which hostel."""
    hid = _pick_one(request, session, user, h)
    if hid:
        return RedirectResponse(f"/hostels/{hid}/students/new", status_code=303)
    return render(request, "staff/pick_hostel.html", {"hostels": _my_hostels(session, user),
                                                      "next": "/hostels/{id}/students/new"})


@router.get("/payments")
def payment_history(request: Request, h: str | None = None, month: str | None = None,
                    user: User = Depends(require_perm("fees")), session: Session = Depends(get_session)):
    """Every payment received (fees and deposits), newest first, with who received it."""
    from app.scoping import allowed_hostel_ids, pick_hostels

    ids, selected = pick_hostels(request, session, user, h)
    month = month if month and len(month) == 7 else fees.current_month()
    start, end = fees.pkt_month_bounds_utc(month)
    rows = session.exec(
        select(Payment, Student, User).join(Student, Student.id == Payment.student_id)
        .join(User, User.id == Payment.received_by_user_id)
        .where(Payment.hostel_id.in_(ids), Payment.deleted_at.is_(None),
               Payment.created_at >= start, Payment.created_at < end)
        .order_by(Payment.created_at.desc())).all()
    return render(request, "staff/payments.html", {
        "rows": rows, "month": month, "prev": fees.shift_month(month, -1),
        "next": fees.shift_month(month, 1) if month < fees.current_month() else None,
        "total": sum(p.amount for p, _, _ in rows), "selected": selected,
        "chip_hostels": session.exec(select(Hostel).where(Hostel.id.in_(allowed_hostel_ids(session, user)))
                                     .order_by(Hostel.id)).all()})


@router.get("/hostels/{hostel_id}/students/new")
def student_new_form(hostel_id: int, request: Request, room_id: int | None = None,
                     user: User = Depends(require_perm("students")), session: Session = Depends(get_session)):
    hostel = get_hostel_or_403(session, user, hostel_id)
    rooms = [r for r in _room_usage(session, hostel.id) if r["free"] > 0]
    return render(request, "staff/student_new.html", {
        "hostel": hostel, "rooms": rooms, "today": fees.today_pkt().isoformat(),
        "form": {"security_deposit": fees.default_deposit(session, hostel.organization_id), "room_id": room_id}})


@router.post("/hostels/{hostel_id}/students/new")
def student_create(
    hostel_id: int, request: Request,
    name: str = Form(...), father_name: str = Form(""), cnic: str = Form(""), phone: str = Form(...),
    guardian_phone: str = Form(""), home_city: str = Form(""), room_id: int = Form(...),
    joining_date: date = Form(...), monthly_fee: int = Form(...), security_deposit: int = Form(0),
    photo: UploadFile | None = File(None),
    user: User = Depends(require_perm("students")), session: Session = Depends(get_session),
):
    from app.auth import hash_password

    hostel = get_hostel_or_403(session, user, hostel_id)
    room = session.get(Room, room_id)
    usage = {r["room"].id: r for r in _room_usage(session, hostel.id)}
    error = None
    if room is None or room.hostel_id != hostel.id:
        error = "Please choose a room"
    elif usage[room.id]["free"] <= 0:
        error = f"Room {room.number} is full"
    elif monthly_fee <= 0:
        error = "Monthly fee must be more than zero"
    elif session.exec(select(User).where(User.phone == normalize_pk_phone(phone))).first():
        error = "This phone number is already registered"
    if error:
        rooms = [r for r in usage.values() if r["free"] > 0]
        return render(request, "staff/student_new.html", {
            "hostel": hostel, "rooms": rooms, "error": error, "today": fees.today_pkt().isoformat(),
            "form": {"name": name, "father_name": father_name, "cnic": cnic, "phone": phone,
                     "guardian_phone": guardian_phone, "home_city": home_city, "room_id": room_id,
                     "monthly_fee": monthly_fee, "security_deposit": security_deposit}}, status_code=400)

    photo_key = storage.save(photo, "students") if photo and photo.filename else None
    # Student login: phone + last 4 digits of phone as first password (shown to the manager once).
    initial_pw = normalize_pk_phone(phone)[-4:]
    su = User(organization_id=hostel.organization_id, hostel_id=hostel.id, role=Role.student, name=name.strip(),
              phone=normalize_pk_phone(phone), password_hash=hash_password(initial_pw))
    session.add(su)
    session.flush()
    st = Student(organization_id=hostel.organization_id, hostel_id=hostel.id, room_id=room.id, user_id=su.id,
                 name=name.strip(), father_name=father_name.strip(), cnic=cnic.strip(), phone=phone.strip(),
                 guardian_phone=guardian_phone.strip(), home_city=home_city.strip(), photo=photo_key,
                 joining_date=joining_date, monthly_fee=monthly_fee, security_deposit=security_deposit)
    session.add(st)
    session.flush()
    audit.record(session, actor=user, action="create", entity=st)
    fees.generate_invoices(session, user, [hostel.id], fees.current_month())
    session.commit()
    flash(request, t("{name} added to Room {room}. Student login: {phone} / password {pw}", name=st.name,
                      room=room.number, phone=phone, pw=initial_pw))
    return RedirectResponse(f"/students/{st.id}", status_code=303)


@router.get("/students/{student_id}")
def student_profile(student_id: int, request: Request, user: User = Depends(require_perm("students", "fees")),
                    session: Session = Depends(get_session)):
    st = get_student_or_403(session, user, student_id)
    invoices = fees.student_invoices(session, st.id)
    payments = session.exec(select(Payment).where(Payment.student_id == st.id)
                            .order_by(Payment.created_at.desc())).all()
    receivers = {u.id: u.name for u in session.exec(select(User).where(
        User.id.in_([p.received_by_user_id for p in payments]))).all()} if payments else {}
    # Complaints are owner-only (rule 5): never even queried for managers.
    complaints = session.exec(select(PaymentComplaint).where(PaymentComplaint.student_id == st.id)
                              .order_by(PaymentComplaint.created_at.desc())).all() \
        if user.role == Role.owner else []
    deposit_paid = fees.deposits_paid(session, [st.id]).get(st.id, 0)
    pending_edits = {e.entity_id for e in session.exec(select(EditRequest).where(
        EditRequest.entity_type == "payment", EditRequest.status == RequestStatus.pending,
        EditRequest.entity_id.in_([p.id for p in payments]))).all()} if payments else set()
    return render(request, "staff/student_profile.html", {
        "st": st, "hostel": session.get(Hostel, st.hostel_id),
        "room": session.get(Room, st.room_id) if st.room_id else None,
        "invoices": invoices, "balance": sum(i["balance"] for i in invoices), "payments": payments,
        "receivers": receivers, "complaints": complaints, "pending_edits": pending_edits,
        "deposit_paid": deposit_paid, "deposit_state": fees.deposit_status(st.security_deposit, deposit_paid),
    })


# ---------- payments ----------


@router.get("/students/{student_id}/pay")
def payment_form(student_id: int, request: Request, invoice_id: int | None = None,
                 user: User = Depends(require_perm("fees")), session: Session = Depends(get_session)):
    st = get_student_or_403(session, user, student_id)
    open_invs = [i for i in fees.student_invoices(session, st.id) if i["balance"] > 0]
    open_invs.reverse()  # oldest first
    selected = invoice_id or (open_invs[0]["inv"].id if open_invs else None)
    return render(request, "staff/payment_new.html", {
        "st": st, "open_invs": open_invs, "selected": selected, "methods": list(PaymentMethod),
        "room": session.get(Room, st.room_id) if st.room_id else None})


@router.post("/students/{student_id}/pay")
def payment_create(
    student_id: int, request: Request, invoice_id: int = Form(...), amount: int = Form(...),
    method: PaymentMethod = Form(PaymentMethod.cash), reference: str = Form(""),
    paid_by: str = Form(""), proof: UploadFile | None = File(None),
    user: User = Depends(require_perm("fees")), session: Session = Depends(get_session),
):
    st = get_student_or_403(session, user, student_id)
    inv = session.get(FeeInvoice, invoice_id)
    try:
        if inv is None or inv.student_id != st.id:
            raise ValueError("Please choose a month")
        proof_key = storage.save(proof, "payments") if proof and proof.filename else None
        p = fees.record_payment(session, actor=user, student=st, invoice=inv, amount=amount, method=method,
                                reference=reference.strip(), proof_image=proof_key, paid_by=paid_by)
    except ValueError as e:
        session.rollback()
        open_invs = [i for i in fees.student_invoices(session, st.id) if i["balance"] > 0]
        open_invs.reverse()
        return render(request, "staff/payment_new.html", {
            "st": st, "open_invs": open_invs, "selected": invoice_id, "methods": list(PaymentMethod),
            "error": str(e), "amount": amount, "method": method.value, "reference": reference,
            "paid_by": paid_by, "room": session.get(Room, st.room_id) if st.room_id else None},
            status_code=400)
    session.commit()
    return RedirectResponse(f"/payments/{p.id}/receipt?new=1", status_code=303)


@router.get("/payments/{payment_id}/receipt")
def payment_receipt(payment_id: int, request: Request, new: int = 0, user: User = Depends(require_perm("fees")),
                    session: Session = Depends(get_session)):
    p = _payment_or_403(session, user, payment_id)
    st = session.get(Student, p.student_id)
    inv = session.get(FeeInvoice, p.invoice_id) if p.invoice_id else None
    return render(request, "staff/receipt.html", {
        "p": p, "st": st, "inv": inv, "hostel": session.get(Hostel, p.hostel_id),
        "receiver": session.get(User, p.received_by_user_id), "new": new,
        "remaining": (fees.invoice_total(inv) - fees.invoice_paid(session, inv.id)) if inv
        else max(st.security_deposit - fees.deposits_paid(session, [st.id]).get(st.id, 0), 0),
        "wa_link": fees.receipt_whatsapp(session, p),
    })


@router.get("/payments/{payment_id}/edit")
def payment_edit_form(payment_id: int, request: Request, user: User = Depends(require_perm("fees")),
                      session: Session = Depends(get_session)):
    p = _payment_or_403(session, user, payment_id)
    return render(request, "staff/payment_edit.html", {
        "p": p, "st": session.get(Student, p.student_id), "methods": list(PaymentMethod)})


@router.post("/payments/{payment_id}/edit")
def payment_edit_request(
    payment_id: int, request: Request, amount: str = Form(""), method: str = Form(""),
    reference: str = Form(""), delete: str = Form(""), reason: str = Form(""),
    user: User = Depends(require_perm("fees")), session: Session = Depends(get_session),
):
    p = _payment_or_403(session, user, payment_id)
    if p.deleted_at:
        raise Forbidden()
    pending = session.exec(select(EditRequest).where(
        EditRequest.entity_type == "payment", EditRequest.entity_id == p.id,
        EditRequest.status == RequestStatus.pending)).first()
    changes: dict = {"_delete": True} if delete else {}
    if not delete:
        if amount and int(amount) != p.amount:
            changes["amount"] = amount
        if method and method != p.method.value:
            changes["method"] = method
        if reference.strip() != (p.reference or ""):
            changes["reference"] = reference.strip()
    try:
        if pending:
            raise ValueError("There is already a pending request for this payment")
        create_edit_request(session, actor=user, entity_type="payment", entity=p, changes=changes,
                            reason=reason)
    except ValueError as e:
        session.rollback()
        return render(request, "staff/payment_edit.html", {
            "p": p, "st": session.get(Student, p.student_id), "methods": list(PaymentMethod),
            "error": str(e)}, status_code=400)
    session.commit()
    flash(request, "Change applied and logged." if user.role == Role.owner
          else "Request sent to the owner for approval. The payment stays unchanged until approved.")
    return RedirectResponse(f"/students/{p.student_id}", status_code=303)


# ---------- defaulters ----------


@router.get("/hostels/{hostel_id}/defaulters")
def defaulters(hostel_id: int, request: Request, user: User = Depends(require_perm("fees")),
               session: Session = Depends(get_session)):
    hostel = get_hostel_or_403(session, user, hostel_id)
    due_map = fees.dues_by_student(session, [hostel.id], overdue_only=True)
    students = session.exec(select(Student, Room).join(Room, Room.id == Student.room_id, isouter=True)
                            .where(Student.id.in_(list(due_map)))).all() if due_map else []
    rows = sorted(({"st": s, "room": r, **due_map[s.id],
                    "wa": fees.reminder_whatsapp(s, hostel, due_map[s.id]["balance"], due_map[s.id]["months"])}
                   for s, r in students), key=lambda x: (-x["months"], -x["balance"]))
    return render(request, "staff/defaulters.html", {
        "hostel": hostel, "rows": rows, "total": sum(r["balance"] for r in rows)})


# ---------- check-out clearance ----------


@router.get("/students/{student_id}/checkout")
def checkout_form(student_id: int, request: Request, user: User = Depends(require_perm("students")),
                  session: Session = Depends(get_session)):
    st = get_student_or_403(session, user, student_id)
    balance = fees.student_balance(session, st.id)
    held = fees.deposits_paid(session, [st.id]).get(st.id, 0)
    return render(request, "staff/checkout.html", {
        "st": st, "balance": balance, "held": held, "refund": max(held - balance, 0)})


@router.post("/students/{student_id}/checkout")
def checkout(student_id: int, request: Request, override: str = Form(""),
             user: User = Depends(require_perm("students")), session: Session = Depends(get_session)):
    st = get_student_or_403(session, user, student_id)
    if st.status != StudentStatus.active:
        raise Forbidden()
    balance = fees.student_balance(session, st.id)
    if balance > 0 and not (override and user.role == Role.owner):
        flash(request, "Dues are unpaid. Clear the dues first (only the owner can override).", "error")
        return RedirectResponse(f"/students/{st.id}/checkout", status_code=303)
    before = audit.snapshot(st)
    st.status, st.checkout_date = StudentStatus.checked_out, fees.today_pkt()
    session.add(st)
    su = session.get(User, st.user_id) if st.user_id else None
    if su:
        su.is_active = False
        session.add(su)
    audit.record(session, actor=user, action="checkout", entity=st, before=before)
    session.commit()
    held = fees.deposits_paid(session, [st.id]).get(st.id, 0)
    flash(request, t("{name} checked out. Refund deposit: {amount}", name=st.name, amount=pkr(max(held - balance, 0))))
    return RedirectResponse(f"/students/{st.id}", status_code=303)


