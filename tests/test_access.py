"""Role access and data scoping (CLAUDE.md section 3 and rule 8)."""

import pytest
from sqlalchemy.exc import DatabaseError
from sqlmodel import select, text

from app.auth import Forbidden
from app.models import AuditLog, Hostel, Role, Student
from app.scoping import allowed_hostel_ids, get_hostel_or_403, get_student_or_403
from app.services.audit import mask_cnic, snapshot
from app.services.notifications import normalize_pk_phone
from tests.conftest import first_user, login


def test_login_redirects_each_role_home(client, session):
    for role, path in [(Role.owner, "/owner"), (Role.manager, "/manager"), (Role.student, "/student")]:
        client.cookies.clear()
        r = client.post("/login", data={"phone": "0" + first_user(session, role).phone[2:],
                                        "password": "demo1234"}, follow_redirects=False)
        assert r.headers["location"] == path
        assert client.get(path).status_code == 200


def test_wrong_password_rejected(client, session):
    owner = first_user(session, Role.owner)
    r = client.post("/login", data={"phone": owner.phone, "password": "nope"})
    assert r.status_code == 400


def test_anonymous_redirected_to_login(client):
    r = client.get("/owner", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"


@pytest.mark.parametrize("role,forbidden", [
    (Role.manager, ["/owner", "/student"]),
    (Role.student, ["/owner", "/manager"]),
    (Role.owner, ["/manager", "/student"]),
])
def test_role_pages_forbidden(client, session, role, forbidden):
    login(client, first_user(session, role))
    for path in forbidden:
        assert client.get(path).status_code == 403


def test_manager_scoped_to_own_hostel(session):
    hostels = session.exec(select(Hostel).order_by(Hostel.id)).all()
    manager = first_user(session, Role.manager, hostels[0].id)
    assert allowed_hostel_ids(session, manager) == [hostels[0].id]
    get_hostel_or_403(session, manager, hostels[0].id)
    with pytest.raises(Forbidden):
        get_hostel_or_403(session, manager, hostels[1].id)

    other_student = session.exec(select(Student).where(Student.hostel_id == hostels[1].id)).first()
    with pytest.raises(Forbidden):
        get_student_or_403(session, manager, other_student.id)


def test_owner_sees_all_hostels(session):
    owner = first_user(session, Role.owner)
    assert len(allowed_hostel_ids(session, owner)) == len(session.exec(select(Hostel)).all())


def test_student_sees_only_self(session):
    student_user = first_user(session, Role.student)
    me = session.exec(select(Student).where(Student.user_id == student_user.id)).one()
    get_student_or_403(session, student_user, me.id)
    other = session.exec(select(Student).where(Student.id != me.id)).first()
    with pytest.raises(Forbidden):
        get_student_or_403(session, student_user, other.id)


def test_audit_log_is_append_only(client, session):
    login(client, first_user(session, Role.owner))  # writes a "login" audit row
    row = session.exec(select(AuditLog)).first()
    assert row is not None
    with pytest.raises(DatabaseError):
        session.exec(text("UPDATE auditlog SET action='x'"))
    session.rollback()
    with pytest.raises(DatabaseError):
        session.exec(text("DELETE FROM auditlog"))
    session.rollback()


def test_cnic_masked_in_audit_snapshot(session):
    s = session.exec(select(Student)).first()
    snap = snapshot(s)
    assert snap["cnic"] == mask_cnic(s.cnic)
    assert "*****" in snap["cnic"] and s.cnic not in str(snap)


def test_phone_normalisation():
    for p in ["03001234567", "0300-1234567", "+92 300 1234567", "923001234567", "3001234567"]:
        assert normalize_pk_phone(p) == "923001234567"
