"""Data scoping: which hostels / students a user may touch.

Every query for hostel-scoped data must go through these helpers.
- Owner: all hostels in their organization.
- Manager, staff, technician: only their own hostel (what they may do there: auth.can).
- Student: only their own Student record.
"""

from sqlmodel import Session, select

from app.auth import Forbidden
from app.models import Hostel, Role, Student, User


def allowed_hostel_ids(session: Session, user: User) -> list[int]:
    if user.role == Role.owner:
        return list(
            session.exec(select(Hostel.id).where(Hostel.organization_id == user.organization_id))
        )
    if user.role in (Role.manager, Role.staff, Role.technician) and user.hostel_id:
        return [user.hostel_id]
    return []


def get_hostel_or_403(session: Session, user: User, hostel_id: int) -> Hostel:
    hostel = session.get(Hostel, hostel_id)
    if (
        hostel is None
        or hostel.organization_id != user.organization_id
        or hostel.id not in allowed_hostel_ids(session, user)
    ):
        raise Forbidden()
    return hostel


def get_student_or_403(session: Session, user: User, student_id: int) -> Student:
    student = session.get(Student, student_id)
    if student is None or student.organization_id != user.organization_id:
        raise Forbidden()
    if user.role == Role.student:
        if student.user_id != user.id:
            raise Forbidden()
    elif user.role == Role.technician or (user.role == Role.staff and not (
            "students" in user.permissions or "fees" in user.permissions)):
        raise Forbidden()  # technicians and staff without student/fee work never open student records
    elif student.hostel_id not in allowed_hostel_ids(session, user):
        raise Forbidden()
    return student


def student_for_user(session: Session, user: User) -> Student:
    student = session.exec(select(Student).where(Student.user_id == user.id)).first()
    if student is None:
        raise Forbidden()
    return student


HOSTEL_SCOPE_KEY = "hostel_scope"


def pick_hostels(request, session: Session, user: User, h: str | None = None) -> tuple[list[int], int | None]:
    """Hostels a list screen should cover, plus the selected hostel id (None = all).

    Owner: all hostels, or the one picked with ?h=<id> (remembered in the session; ?h=all clears it).
    Manager: always and only their own hostel, whatever ?h says.
    """
    ids = allowed_hostel_ids(session, user)
    if user.role != Role.owner:
        return ids, (ids[0] if ids else None)
    if h is not None:
        if h in ("", "all"):
            request.session.pop(HOSTEL_SCOPE_KEY, None)
        else:
            try:
                hid = int(h)
            except ValueError:
                raise Forbidden() from None
            if hid not in ids:
                raise Forbidden()
            request.session[HOSTEL_SCOPE_KEY] = hid
    sel = request.session.get(HOSTEL_SCOPE_KEY)
    if sel in ids:
        return [sel], sel
    return ids, None
