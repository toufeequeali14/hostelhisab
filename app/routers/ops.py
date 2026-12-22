"""Expenses and repairs (P6). Owner: all hostels; manager: own hostel; students: report + confirm own repairs."""

import re

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from fastapi.responses import RedirectResponse
from sqlmodel import Session, select

from app.auth import Forbidden, can, get_current_user, require_perm, require_student, require_team
from app.db import get_session
from app.i18n import t as tr
from app.models import (
    ApprovalStatus,
    EditRequest,
    Expense,
    ExpenseCategory,
    Hostel,
    MaintenanceTicket,
    RequestStatus,
    Role,
    Room,
    Student,
    TicketStatus,
    User,
    Worker,
    WorkerTrade,
)
from app.scoping import allowed_hostel_ids, get_hostel_or_403, pick_hostels, student_for_user
from app.services import audit, expenses, fees, repairs
from app.services.approvals import approval_limit, create_edit_request
from app.services.flash import flash
from app.services.notifications import normalize_pk_phone
from app.services.storage import storage
from app.templating import render

router = APIRouter()


def _save(upload: UploadFile | None, folder: str) -> str | None:
    return storage.save(upload, folder) if upload and upload.filename else None


def _hostel_list(session: Session, user: User) -> list[Hostel]:
    return list(session.exec(select(Hostel).where(Hostel.id.in_(allowed_hostel_ids(session, user)))
                             .order_by(Hostel.id)))


def _expense_or_403(session: Session, user: User, eid: int) -> Expense:
    e = session.get(Expense, eid)
    if e is None or e.deleted_at or e.hostel_id not in allowed_hostel_ids(session, user):
        raise Forbidden()
    return e


def ticket_for_user(session: Session, user: User, tid: int) -> MaintenanceTicket:
    """Who may open a repair job.

    Owner / manager / staff with "repairs": jobs in their hostels. Technician: only jobs given to him.
    Student: only jobs he reported.
    """
    t = session.get(MaintenanceTicket, tid)
    if t is None or t.organization_id != user.organization_id:
        raise Forbidden()
    if user.role == Role.student:
        if t.reported_by_user_id != user.id:
            raise Forbidden()
    elif user.role == Role.technician:
        if not is_my_job(session, user, t):
            raise Forbidden()
    elif not can(user, "repairs") or t.hostel_id not in allowed_hostel_ids(session, user):
        raise Forbidden()
    return t


def is_my_job(session: Session, user: User, t: MaintenanceTicket) -> bool:
    w = session.get(Worker, t.worker_id) if t.worker_id else None
    return w is not None and w.user_id == user.id and t.hostel_id in allowed_hostel_ids(session, user)


# ======================= expenses =======================


@router.get("/expenses")
def expenses_list(request: Request, month: str = "", cat: str = "", h: str | None = None,
                  user: User = Depends(require_perm("expenses")), session: Session = Depends(get_session)):
    ids, selected = pick_hostels(request, session, user, h)
    cur = fees.current_month()
    months = [fees.shift_month(cur, -i) for i in range(6)]
    if not re.fullmatch(r"\d{4}-\d{2}", month or ""):
        month = cur
    rows = expenses.month_expenses(session, ids, month)
    counted = [e for e in rows if e.approval_status in expenses.COUNTED]
    by_cat: dict[str, int] = {}
    for e in counted:
        by_cat[e.category.value] = by_cat.get(e.category.value, 0) + e.amount
    if cat in ExpenseCategory.__members__:
        rows = [e for e in rows if e.category.value == cat]
    hostels = {x.id: x for x in _hostel_list(session, user)}
    users = {u.id: u for u in session.exec(select(User).where(User.id.in_({e.created_by for e in rows})))} \
        if rows else {}
    return render(request, "ops/expenses.html", {
        "rows": rows, "month": month, "months": months, "cat": cat, "by_cat": sorted(by_cat.items(),
                                                                                    key=lambda kv: -kv[1]),
        "total": sum(by_cat.values()), "pending": sum(e.amount for e in rows
                                                       if e.approval_status == ApprovalStatus.pending),
        "labels": {k.value: v for k, v in expenses.CATEGORY_LABELS.items()}, "hostels": hostels, "users": users,
        "selected": selected, "chip_hostels": list(hostels.values()), "multi": len(ids) > 1,
    })


@router.get("/expenses/new")
def expense_form(request: Request, hostel_id: int | None = None, user: User = Depends(require_perm("expenses")),
                 session: Session = Depends(get_session)):
    hostels = _hostel_list(session, user)
    sel = request.session.get("hostel_scope")
    return render(request, "ops/expense_new.html", {
        "hostels": hostels, "hostel_id": hostel_id or sel or hostels[0].id, "form": {},
        "labels": expenses.CATEGORY_LABELS, "limit": approval_limit(session, user.organization_id)})


@router.post("/expenses/new")
def expense_create(request: Request, hostel_id: int = Form(...), category: ExpenseCategory = Form(...),
                   amount: int = Form(...), description: str = Form(""), receipt: UploadFile | None = File(None),
                   user: User = Depends(require_perm("expenses")), session: Session = Depends(get_session)):
    hostel = get_hostel_or_403(session, user, hostel_id)
    try:
        e = expenses.create_expense(session, actor=user, hostel=hostel, category=category, amount=amount,
                                    description=description, receipt_image=_save(receipt, "expenses"))
    except ValueError as err:
        session.rollback()
        return render(request, "ops/expense_new.html", {
            "hostels": _hostel_list(session, user), "hostel_id": hostel_id, "error": str(err),
            "form": {"category": category.value, "amount": amount, "description": description},
            "labels": expenses.CATEGORY_LABELS, "limit": approval_limit(session, user.organization_id)},
            status_code=400)
    session.commit()
    flash(request, "Expense saved." if e.approval_status != ApprovalStatus.pending
          else "Expense saved and sent to the owner for approval (over the limit).")
    return RedirectResponse(f"/expenses/{e.id}", status_code=303)


@router.get("/expenses/{eid}")
def expense_detail(eid: int, request: Request, user: User = Depends(require_perm("expenses")),
                   session: Session = Depends(get_session)):
    e = _expense_or_403(session, user, eid)
    pending_edit = session.exec(select(EditRequest).where(
        EditRequest.entity_type == "expense", EditRequest.entity_id == e.id,
        EditRequest.status == RequestStatus.pending)).first()
    return render(request, "ops/expense_detail.html", {
        "e": e, "hostel": session.get(Hostel, e.hostel_id), "by": session.get(User, e.created_by),
        "decider": session.get(User, e.decided_by) if e.decided_by else None, "pending_edit": pending_edit,
        "labels": expenses.CATEGORY_LABELS})


@router.post("/expenses/{eid}/edit")
def expense_edit_request(eid: int, request: Request, amount: str = Form(""), description: str = Form(""),
                         delete: str = Form(""), reason: str = Form(""),
                         user: User = Depends(require_perm("expenses")), session: Session = Depends(get_session)):
    """Rule 3: managers can't change a saved expense; they ask the owner."""
    e = _expense_or_403(session, user, eid)
    if session.exec(select(EditRequest).where(EditRequest.entity_type == "expense", EditRequest.entity_id == e.id,
                                              EditRequest.status == RequestStatus.pending)).first():
        flash(request, "There is already a pending request for this expense", "error")
        return RedirectResponse(f"/expenses/{e.id}", status_code=303)
    changes: dict = {"_delete": True} if delete else {}
    if not delete:
        if amount and amount.isdigit() and int(amount) != e.amount:
            changes["amount"] = amount
        if description.strip() and description.strip() != e.description:
            changes["description"] = description.strip()
    try:
        create_edit_request(session, actor=user, entity_type="expense", entity=e, changes=changes, reason=reason)
    except ValueError as err:
        session.rollback()
        flash(request, str(err), "error")
        return RedirectResponse(f"/expenses/{e.id}", status_code=303)
    session.commit()
    flash(request, "Change applied and logged." if user.role == Role.owner
          else "Request sent to the owner. The expense stays unchanged until approved.")
    return RedirectResponse(f"/expenses/{e.id}" if not delete or user.role != Role.owner else "/expenses",
                            status_code=303)


# ======================= repairs =======================

OPEN = (TicketStatus.reported, TicketStatus.assigned, TicketStatus.in_progress)


def _ticket_rows(session: Session, tickets) -> dict:
    rooms = {r.id: r for r in session.exec(select(Room).where(Room.id.in_({t.room_id for t in tickets if t.room_id})))}
    workers = {w.id: w for w in session.exec(select(Worker).where(
        Worker.id.in_({t.worker_id for t in tickets if t.worker_id})))}
    return {"rooms": rooms, "workers": workers}


@router.get("/repairs")
def repairs_list(request: Request, status: str = "open", h: str | None = None,
                 user: User = Depends(require_perm("repairs")), session: Session = Depends(get_session)):
    ids, selected = pick_hostels(request, session, user, h)
    all_t = session.exec(select(MaintenanceTicket).where(MaintenanceTicket.hostel_id.in_(ids))
                         .order_by(MaintenanceTicket.created_at.desc())).all()
    groups = {
        "open": [t for t in all_t if t.status in OPEN],
        "done": [t for t in all_t if t.status == TicketStatus.done],
        "confirmed": [t for t in all_t if t.status == TicketStatus.confirmed],
        "all": list(all_t),
    }
    groups["closed"] = groups["done"] + groups["confirmed"]
    rows = groups.get(status, groups["open"])
    hostels = _hostel_list(session, user)
    return render(request, "ops/repairs.html", {
        "rows": rows, "counts": {k: len(v) for k, v in groups.items()}, "status": status,
        "hostels": {x.id: x for x in hostels}, "chip_hostels": hostels, "selected": selected,
        "multi": len(ids) > 1, "labels": repairs.STATUS_LABELS, "trades": repairs.TRADE_LABELS,
        **_ticket_rows(session, rows)})


@router.get("/repairs/new")
def repair_form(request: Request, hostel_id: int | None = None, user: User = Depends(require_perm("repairs")),
                session: Session = Depends(get_session)):
    hostels = _hostel_list(session, user)
    return render(request, "ops/repair_new.html", {
        "hostels": hostels, "hostel_id": hostel_id or request.session.get("hostel_scope") or hostels[0].id,
        "trades": repairs.TRADE_LABELS, "form": {}})


@router.post("/repairs/new")
def repair_create(request: Request, hostel_id: int = Form(...), room_number: str = Form(""),
                  category: WorkerTrade = Form(WorkerTrade.other), description: str = Form(""),
                  photo: UploadFile | None = File(None),
                  user: User = Depends(require_perm("repairs")), session: Session = Depends(get_session)):
    hostel = get_hostel_or_403(session, user, hostel_id)
    room = session.exec(select(Room).where(Room.hostel_id == hostel.id, Room.number == room_number.strip())).first() \
        if room_number.strip() else None
    try:
        if room_number.strip() and room is None:
            raise ValueError(f"Room {room_number} not found in {hostel.name}")
        t = repairs.report(session, actor=user, hostel=hostel, room=room, category=category,
                           description=description, issue_photo=_save(photo, "repairs"))
    except ValueError as err:
        session.rollback()
        return render(request, "ops/repair_new.html", {
            "hostels": _hostel_list(session, user), "hostel_id": hostel_id, "trades": repairs.TRADE_LABELS,
            "error": str(err), "form": {"room_number": room_number, "category": category.value,
                                        "description": description}}, status_code=400)
    session.commit()
    flash(request, "Repair reported. Now assign a worker.")
    return RedirectResponse(f"/repairs/{t.id}", status_code=303)


@router.get("/repairs/reports")
def repair_reports(request: Request, h: str | None = None, user: User = Depends(require_perm("repairs")),
                   session: Session = Depends(get_session)):
    ids, selected = pick_hostels(request, session, user, h)
    hostels = _hostel_list(session, user)
    rec = repairs.recurring(session, ids)
    per_worker = repairs.cost_per_worker(session, ids)
    rooms = {r.id: r for r in session.exec(select(Room).where(Room.id.in_({r["room_id"] for r in rec})))} \
        if rec else {}
    workers = {w.id: w for w in session.exec(select(Worker).where(Worker.organization_id == user.organization_id))}
    by_month = repairs.cost_by_hostel_month(session, ids, fees.current_month())
    return render(request, "ops/repair_reports.html", {
        "recurring": rec, "per_worker": per_worker, "rooms": rooms, "workers": workers, "by_month": by_month,
        "hostels": {x.id: x for x in hostels}, "shown": [x for x in hostels if x.id in ids],
        "chip_hostels": hostels, "selected": selected, "trades": repairs.TRADE_LABELS})


@router.get("/repairs/{tid}")
def repair_detail(tid: int, request: Request, user: User = Depends(get_current_user),
                  session: Session = Depends(get_session)):
    t = ticket_for_user(session, user, tid)
    workers = session.exec(select(Worker).where(Worker.organization_id == user.organization_id)
                           .order_by(Worker.trade, Worker.name)).all() if user.role != Role.student else []
    reporter = session.get(User, t.reported_by_user_id)
    return render(request, "ops/repair_detail.html", {
        "t": t, "hostel": session.get(Hostel, t.hostel_id), "room": session.get(Room, t.room_id) if t.room_id
        else None, "worker": session.get(Worker, t.worker_id) if t.worker_id else None, "workers": workers,
        "reporter": reporter, "steps": repairs.STEPS, "labels": repairs.STATUS_LABELS,
        "trades": repairs.TRADE_LABELS, "cost": repairs.total_cost(t), "can_confirm": repairs.can_confirm(user, t),
        "is_staff": user.role != Role.student, "can_manage": can(user, "repairs"),
        "back": "/team" if user.role == Role.technician else "/repairs" if user.role != Role.student else "/student",
        "limit": approval_limit(session, t.organization_id)})


def _done(request: Request, t: MaintenanceTicket, msg: str):
    flash(request, msg)
    return RedirectResponse(f"/repairs/{t.id}", status_code=303)


def _fail(request: Request, session: Session, t: MaintenanceTicket, err: Exception):
    session.rollback()
    flash(request, str(err), "error")
    return RedirectResponse(f"/repairs/{t.id}", status_code=303)


@router.post("/repairs/{tid}/assign")
def repair_assign(tid: int, request: Request, worker_id: str = Form(""), new_name: str = Form(""),
                  new_phone: str = Form(""), new_trade: WorkerTrade = Form(WorkerTrade.other),
                  user: User = Depends(require_perm("repairs")), session: Session = Depends(get_session)):
    t = ticket_for_user(session, user, tid)
    try:
        if new_name.strip():
            w = Worker(organization_id=user.organization_id, name=new_name.strip(), trade=new_trade,
                       phone=normalize_pk_phone(new_phone) if new_phone.strip() else "")
            session.add(w)
            session.flush()
            audit.record(session, actor=user, action="create", entity=w)
        else:
            w = session.get(Worker, int(worker_id)) if worker_id.isdigit() else None
            if w is None:
                raise ValueError("Choose a worker or add a new one")
        repairs.assign(session, actor=user, ticket=t, worker=w)
    except ValueError as err:
        return _fail(request, session, t, err)
    session.commit()
    return _done(request, t, f"{w.name} assigned.")


@router.post("/repairs/{tid}/start")
def repair_start(tid: int, request: Request, before_photo: UploadFile | None = File(None),
                 user: User = Depends(require_team), session: Session = Depends(get_session)):
    t = ticket_for_user(session, user, tid)
    try:
        repairs.start(session, actor=user, ticket=t, before_photo=_save(before_photo, "repairs"))
    except ValueError as err:
        return _fail(request, session, t, err)
    session.commit()
    return _done(request, t, "Worker checked in. Time in recorded.")


@router.post("/repairs/{tid}/finish")
def repair_finish(tid: int, request: Request, work_done: str = Form(""), parts_cost: int = Form(0),
                  labour_cost: int = Form(0), after_photo: UploadFile | None = File(None),
                  bill: UploadFile | None = File(None),
                  user: User = Depends(require_team), session: Session = Depends(get_session)):
    t = ticket_for_user(session, user, tid)
    try:
        repairs.finish(session, actor=user, ticket=t, work_done=work_done, parts_cost=parts_cost,
                       labour_cost=labour_cost, after_photo=_save(after_photo, "repairs"),
                       bill_image=_save(bill, "repairs"))
    except ValueError as err:
        return _fail(request, session, t, err)
    session.commit()
    msg = "Work done. Time out recorded."
    if t.approval_status == ApprovalStatus.pending:
        msg += " Cost is over the limit, so it was sent to the owner for approval."
    return _done(request, t, msg + " Waiting for the student to confirm it's fixed.")


@router.post("/repairs/{tid}/confirm")
def repair_confirm(tid: int, request: Request, fixed: str = Form("yes"), user: User = Depends(get_current_user),
                   session: Session = Depends(get_session)):
    t = ticket_for_user(session, user, tid)
    try:
        if fixed == "yes":
            repairs.confirm(session, actor=user, ticket=t)
        else:
            repairs.reopen(session, actor=user, ticket=t)
    except PermissionError as err:
        raise Forbidden() from err
    session.commit()
    flash(request, tr("Thanks! Marked as fixed.") if fixed == "yes" else tr("Sent back: the problem is not fixed."))
    return RedirectResponse("/student" if user.role == Role.student else f"/repairs/{t.id}", status_code=303)


# ---------- students report problems ----------


@router.get("/student/repair")
def student_repair_form(request: Request, user: User = Depends(require_student),
                        session: Session = Depends(get_session)):
    st = student_for_user(session, user)
    return render(request, "ops/student_repair.html", {
        "st": st, "room": session.get(Room, st.room_id) if st.room_id else None, "trades": repairs.TRADE_LABELS})


@router.post("/student/repair")
def student_repair_create(request: Request, category: WorkerTrade = Form(WorkerTrade.other),
                          description: str = Form(""), photo: UploadFile | None = File(None),
                          user: User = Depends(require_student), session: Session = Depends(get_session)):
    st: Student = student_for_user(session, user)
    try:
        repairs.report(session, actor=user, hostel=session.get(Hostel, st.hostel_id),
                       room=session.get(Room, st.room_id) if st.room_id else None, category=category,
                       description=description, issue_photo=_save(photo, "repairs"))
    except ValueError as err:
        session.rollback()
        flash(request, str(err), "error")
        return RedirectResponse("/student/repair", status_code=303)
    session.commit()
    flash(request, "Problem reported to the manager. You'll confirm here once it's fixed.")
    return RedirectResponse("/student", status_code=303)
