"""Uploaded files are served only after an access check (rule 8). Keys never appear in URLs."""

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse
from sqlmodel import Session

from app.auth import Forbidden, can, get_current_user
from app.db import get_session
from app.models import Payment, PaymentComplaint, Role, Student, User
from app.scoping import get_student_or_403
from app.services.storage import storage

router = APIRouter(prefix="/files")


def _send(key: str | None):
    if not key:
        raise Forbidden()
    path = storage.path(key)
    if not path.exists():
        raise Forbidden()
    return FileResponse(path, headers={"Cache-Control": "private, max-age=300"})


@router.get("/payment/{pid}")
def payment_proof(pid: int, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    p = session.get(Payment, pid)
    if p is None:
        raise Forbidden()
    get_student_or_403(session, user, p.student_id)
    return _send(p.proof_image)


@router.get("/complaint/{cid}")
def complaint_screenshot(cid: int, user: User = Depends(get_current_user),
                         session: Session = Depends(get_session)):
    c = session.get(PaymentComplaint, cid)
    if c is None or c.organization_id != user.organization_id or user.role not in (Role.owner, Role.student):
        raise Forbidden()
    if user.role == Role.student:
        get_student_or_403(session, user, c.student_id)
    return _send(c.screenshot)


@router.get("/online/{oid}")
def online_screenshot(oid: int, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    from app.models import OnlinePayment

    op = session.get(OnlinePayment, oid)
    if op is None or op.organization_id != user.organization_id or user.role not in (Role.owner, Role.student):
        raise Forbidden()  # the owner verifies; the student sees his own
    if user.role == Role.student:
        get_student_or_403(session, user, op.student_id)
    return _send(op.screenshot)


@router.get("/student/{sid}/photo")
def student_photo(sid: int, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    if user.role not in (Role.owner, Role.manager):
        raise Forbidden()  # photos: owner + that hostel's manager only (rule 8)
    st: Student = get_student_or_403(session, user, sid)
    return _send(st.photo)


@router.get("/expense/{eid}")
def expense_receipt(eid: int, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    from app.models import Expense
    from app.scoping import allowed_hostel_ids

    e = session.get(Expense, eid)
    if e is None or not can(user, "expenses") or e.hostel_id not in allowed_hostel_ids(session, user):
        raise Forbidden()
    return _send(e.receipt_image)


TICKET_FILES = {"issue": "issue_photo", "before": "before_photo", "after": "after_photo", "bill": "bill_image"}


@router.get("/ticket/{tid}/{kind}")
def ticket_file(tid: int, kind: str, user: User = Depends(get_current_user), session: Session = Depends(get_session)):
    from app.routers.ops import ticket_for_user

    if kind not in TICKET_FILES or (kind == "bill" and user.role == Role.student):
        raise Forbidden()
    t = ticket_for_user(session, user, tid)
    return _send(getattr(t, TICKET_FILES[kind]))
