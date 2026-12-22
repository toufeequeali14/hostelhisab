"""Team roles: the owner gives roles (manager / staff / technician); staff get only ticked permissions,
technicians see only their own jobs, everyone on the team logs work with photos, and the daily report goes out
at the owner's chosen time."""

import io
from datetime import datetime

from sqlmodel import select

from app.models import (
    AuditLog,
    MaintenanceTicket,
    Organization,
    Role,
    Student,
    TicketStatus,
    User,
    Worker,
    WorkLog,
)
from app.services import summary
from app.services.fees import PKT
from tests.conftest import first_user, login

PNG = (b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
       b"\x00\x00\x00\rIDATx\x9cc\xf8\x0f\x00\x00\x01\x01\x00\x05\x18\xd8N\x00\x00\x00\x00IEND\xaeB`\x82")


def _add(client, **data):
    return client.post("/owner/team", data={"password": "secret1", **data}, follow_redirects=False)


def test_owner_adds_staff_with_only_ticked_permissions(client, session):
    h1 = first_user(session, Role.manager).hostel_id
    login(client, first_user(session, Role.owner))
    r = _add(client, role="staff", name="Imran Office", phone="0321-7770001", hostel_id=h1, perm=["fees"])
    assert r.status_code == 303
    session.rollback()
    u = session.exec(select(User).where(User.phone == "923217770001")).one()
    assert u.role == Role.staff and u.permissions == ["fees"] and u.hostel_id == h1
    assert session.exec(select(AuditLog).where(AuditLog.entity_type == "user", AuditLog.entity_id == u.id)).first()

    client.cookies.clear()
    client.post("/login", data={"phone": "03217770001", "password": "secret1"})
    assert client.get("/fees").status_code == 200
    assert client.get("/expenses").status_code == 403
    assert client.get("/repairs").status_code == 403
    assert client.get("/owner").status_code == 403
    assert client.get("/owner/complaints").status_code == 403
    assert client.get("/team").status_code == 200
    # a student of another hostel is still off limits
    other = session.exec(select(Student).where(Student.hostel_id != h1)).first()
    assert client.get(f"/students/{other.id}").status_code == 403


def test_owner_can_change_staff_permissions(client, session):
    staff = session.exec(select(User).where(User.role == Role.staff, User.permissions != "[]")).first()
    login(client, first_user(session, Role.owner))
    client.post(f"/owner/team/{staff.id}", data={"name": staff.name, "role": "staff", "hostel_id": staff.hostel_id,
                                                  "active": "1", "has_perms": "1", "perm": ["expenses"]})
    session.refresh(staff)
    assert staff.permissions == ["expenses"]


def test_technician_sees_only_his_own_jobs(client, session):
    tech = first_user(session, Role.technician)
    worker = session.exec(select(Worker).where(Worker.user_id == tech.id)).one()
    mine = session.exec(select(MaintenanceTicket).where(MaintenanceTicket.worker_id == worker.id,
                                                        MaintenanceTicket.hostel_id == tech.hostel_id,
                                                        MaintenanceTicket.status == TicketStatus.assigned)).first()
    other = session.exec(select(MaintenanceTicket).where(MaintenanceTicket.worker_id != worker.id)).first()
    login(client, tech)
    home = client.get("/team")
    assert home.status_code == 200 and mine.description in home.text
    assert client.get(f"/repairs/{mine.id}").status_code == 200
    assert client.get(f"/repairs/{other.id}").status_code == 403
    for url in ("/repairs", "/fees", "/expenses", "/cash", f"/hostels/{tech.hostel_id}/students"):
        assert client.get(url).status_code == 403, url
    st = session.exec(select(Student).where(Student.hostel_id == tech.hostel_id)).first()
    assert client.get(f"/students/{st.id}").status_code == 403
    # he can start his job, but not assign it to someone else
    assert client.post(f"/repairs/{mine.id}/start", data={}).status_code in (200, 303)
    session.refresh(mine)
    assert mine.status == TicketStatus.in_progress
    assert client.post(f"/repairs/{other.id}/start", data={}).status_code == 403


def test_owner_makes_technician_linked_to_worker(client, session):
    h = first_user(session, Role.manager).hostel_id
    login(client, first_user(session, Role.owner))
    assert _add(client, role="technician", name="Sajid Plumber", phone="0321-7770002", hostel_id=h,
                trade="plumber").status_code == 303
    session.rollback()
    u = session.exec(select(User).where(User.phone == "923217770002")).one()
    w = session.exec(select(Worker).where(Worker.user_id == u.id)).one()
    assert u.role == Role.technician and w.trade.value == "plumber" and u.permissions == []


def test_work_log_with_photos_visible_to_owner_not_students(client, session):
    sweeper = session.exec(select(User).where(User.role == Role.staff, User.permissions == "[]")).first()
    login(client, sweeper)
    r = client.post("/work/new", data={"area": "Kitchen", "description": "Washed the kitchen floor"},
                    files=[("photos", ("a.png", io.BytesIO(PNG), "image/png")),
                           ("photos", ("b.png", io.BytesIO(PNG), "image/png"))], follow_redirects=False)
    assert r.status_code == 303
    session.rollback()
    w = session.exec(select(WorkLog).order_by(WorkLog.id.desc())).first()
    assert w.user_id == sweeper.id and len(w.photos) == 2 and w.hostel_id == sweeper.hostel_id
    assert client.get(f"/files/work/{w.id}/0").status_code == 200
    assert "Washed the kitchen floor" in client.get("/team").text
    assert client.post("/work/new", data={"description": "  "}).status_code == 400

    login(client, first_user(session, Role.owner))
    page = client.get("/work?h=all")
    assert page.status_code == 200 and "Washed the kitchen floor" in page.text and sweeper.name in page.text
    assert client.get(f"/files/work/{w.id}/1").status_code == 200

    login(client, first_user(session, Role.student, sweeper.hostel_id))
    assert client.get("/work").status_code == 403
    assert client.get(f"/files/work/{w.id}/0").status_code == 403
    assert client.post("/work/new", data={"description": "x"}).status_code == 403

    # another hostel's manager can't see this hostel's work photos
    other_mgr = session.exec(select(User).where(User.role == Role.manager,
                                                User.hostel_id != sweeper.hostel_id)).first()
    login(client, other_mgr)
    assert client.get(f"/files/work/{w.id}/0").status_code == 403


def test_report_goes_out_once_at_the_owners_time(session):
    org = session.exec(select(Organization)).first()
    org.settings = {**org.settings, "report_time": "20:00"}
    org.settings.pop("report_last_day", None)
    session.add(org)
    session.commit()
    day = datetime.now(PKT).date()
    assert summary.send_due(session, datetime.combine(day, datetime.min.time(), PKT).replace(hour=19, minute=59)) == []
    at8 = datetime.combine(day, datetime.min.time(), PKT).replace(hour=20, minute=0)
    assert summary.send_due(session, at8) == [org.id]
    session.refresh(org)
    assert org.settings["report_last_day"] == day.isoformat() and org.settings["report_last_status"] == "ready"
    assert summary.send_due(session, at8.replace(minute=30)) == []  # not twice the same day
    text = summary.build(session, org, day)["text"]
    assert "*Work*" in text and "work entr" in text


def test_owner_sets_report_time_and_assistant_answers_work_questions(client, session):
    login(client, first_user(session, Role.owner))
    client.post("/owner/settings", data={"approval_limit": "5000", "security_deposit": "5000",
                                         "report_time": "20:30"})
    session.rollback()
    org = session.exec(select(Organization)).first()
    assert org.settings["report_time"] == "20:30"
    assert "8:30 pm" in client.get("/owner/summary").text
    r = client.post("/owner/assistant", data={"q": "Who did no work today?"})
    assert r.status_code == 200 and "Sent nothing" in r.text
