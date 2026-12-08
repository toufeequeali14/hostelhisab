"""Phase 2: expenses, repairs (rules 3, 6, 7), daily report, notices and rules."""

from sqlmodel import select

from app.models import (
    ApprovalStatus,
    AuditLog,
    EditRequest,
    Expense,
    Hostel,
    MaintenanceTicket,
    Notice,
    RequestStatus,
    Role,
    Rule,
    Student,
    TicketStatus,
    User,
    Worker,
)
from tests.conftest import first_user, login


def _hostels(session):
    return session.exec(select(Hostel).order_by(Hostel.id)).all()


def _new_id(r) -> int:
    return int(r.headers["location"].rstrip("/").split("/")[-1])


# ---------- expenses ----------


def test_expense_limit_and_approval(client, session):
    h1 = _hostels(session)[0]
    login(client, first_user(session, Role.manager, h1.id))
    small = client.post("/expenses/new", data={"hostel_id": h1.id, "category": "water", "amount": 3000,
                                               "description": "ZZ tanker"}, follow_redirects=False)
    big = client.post("/expenses/new", data={"hostel_id": h1.id, "category": "repair", "amount": 9000,
                                             "description": "ZZ geyser"}, follow_redirects=False)
    assert small.status_code == big.status_code == 303
    session.rollback()
    e_small, e_big = session.get(Expense, _new_id(small)), session.get(Expense, _new_id(big))
    assert e_small.approval_status == ApprovalStatus.auto_approved
    assert e_big.approval_status == ApprovalStatus.pending
    assert session.exec(select(AuditLog).where(AuditLog.entity_type == "expense",
                                               AuditLog.entity_id == e_big.id)).first()

    client.cookies.clear()
    login(client, first_user(session, Role.owner))
    assert "ZZ geyser" in client.get("/owner/approvals").text
    client.post(f"/owner/approvals/expense/{e_big.id}", data={"decision": "approve"})
    session.rollback()
    assert session.get(Expense, e_big.id).approval_status == ApprovalStatus.approved


def test_manager_cannot_see_other_hostel_expense(client, session):
    h1, h2 = _hostels(session)[:2]
    other = session.exec(select(Expense).where(Expense.hostel_id == h2.id)).first()
    login(client, first_user(session, Role.manager, h1.id))
    assert client.get(f"/expenses/{other.id}").status_code == 403
    assert client.post("/expenses/new", data={"hostel_id": h2.id, "category": "gas", "amount": 100,
                                              "description": "x"}).status_code == 403


def test_expense_edit_needs_owner_approval(client, session):
    h1 = _hostels(session)[0]
    e = session.exec(select(Expense).where(Expense.hostel_id == h1.id, Expense.amount > 1000)).first()
    old = e.amount
    login(client, first_user(session, Role.manager, h1.id))
    client.post(f"/expenses/{e.id}/edit", data={"amount": old - 500, "reason": "typo"})
    session.rollback()
    assert session.get(Expense, e.id).amount == old  # unchanged (rule 3)
    er = session.exec(select(EditRequest).where(EditRequest.entity_type == "expense",
                                                EditRequest.entity_id == e.id)).one()
    assert er.status == RequestStatus.pending

    client.cookies.clear()
    login(client, first_user(session, Role.owner))
    assert "Change expense" in client.get("/owner/approvals").text
    client.post(f"/owner/approvals/edit/{er.id}", data={"decision": "approve"})
    session.rollback()
    assert session.get(Expense, e.id).amount == old - 500


# ---------- repairs ----------


def test_repair_full_flow_with_approval_and_student_confirm(client, session):
    h1 = _hostels(session)[0]
    st = session.exec(select(Student).where(Student.hostel_id == h1.id).order_by(Student.id.desc())).first()
    student_user = session.get(User, st.user_id)
    manager = first_user(session, Role.manager, h1.id)
    worker = session.exec(select(Worker)).first()

    login(client, student_user)
    assert client.post("/student/repair", data={"category": "mechanic", "description": "ZZ AC not cooling"},
                       follow_redirects=False).status_code == 303
    session.rollback()
    t = session.exec(select(MaintenanceTicket).where(MaintenanceTicket.description == "ZZ AC not cooling")).one()
    assert t.room_id == st.room_id and t.hostel_id == h1.id

    client.cookies.clear()
    login(client, manager)
    assert "ZZ AC not cooling" in client.get("/repairs").text
    client.post(f"/repairs/{t.id}/assign", data={"worker_id": worker.id})
    client.post(f"/repairs/{t.id}/start")
    client.post(f"/repairs/{t.id}/finish", data={"work_done": "Gas refill", "parts_cost": 6000, "labour_cost": 2000})
    session.rollback()
    t = session.get(MaintenanceTicket, t.id)
    assert t.status == TicketStatus.done and t.time_in and t.time_out
    assert t.approval_status == ApprovalStatus.pending  # 8,000 > limit (rule 6)
    # the manager who did the job can't close it (rule 7)
    assert client.post(f"/repairs/{t.id}/confirm", data={"fixed": "yes"}).status_code == 403

    client.cookies.clear()
    login(client, first_user(session, Role.owner))
    client.post(f"/owner/approvals/ticket/{t.id}", data={"decision": "approve"})

    client.cookies.clear()
    login(client, student_user)
    assert "Kya theek ho gaya" in client.get("/student").text
    client.post(f"/repairs/{t.id}/confirm", data={"fixed": "yes"})
    session.rollback()
    t = session.get(MaintenanceTicket, t.id)
    assert t.status == TicketStatus.confirmed and t.student_confirmed_at
    actions = {a.action for a in session.exec(select(AuditLog).where(
        AuditLog.entity_type == "maintenanceticket", AuditLog.entity_id == t.id))}
    assert {"create", "assign", "start", "finish", "approve", "confirm"} <= actions


def test_student_cannot_open_someone_elses_repair(client, session):
    h1 = _hostels(session)[0]
    t = session.exec(select(MaintenanceTicket).where(MaintenanceTicket.hostel_id == h1.id)).first()
    students = session.exec(select(User).where(User.role == Role.student, User.hostel_id == h1.id)).all()
    other = next(u for u in students if u.id != t.reported_by_user_id)
    login(client, other)
    assert client.get(f"/repairs/{t.id}").status_code == 403
    assert client.get("/repairs").status_code == 403
    assert client.get(f"/files/ticket/{t.id}/bill").status_code == 403


def test_repair_reports_render(client, session):
    login(client, first_user(session, Role.owner))
    page = client.get("/repairs/reports").text
    assert "keep coming back" in page and "2×" in page  # seeded: same washroom tap twice


# ---------- daily report ----------


def test_daily_report(client, session):
    h1, h2 = _hostels(session)[:2]
    login(client, first_user(session, Role.manager, h1.id))
    page = client.get(f"/report/daily?h={h2.id}").text
    assert h1.name in page and h2.name not in page  # manager pinned to own hostel
    assert "wa.me/92" in page and "Sabzi, doodh" in page

    client.cookies.clear()
    login(client, first_user(session, Role.owner))
    page = client.get("/report/daily?h=all").text
    assert all(h.name in page for h in _hostels(session))


# ---------- notices and rules ----------


def test_notices_scope(client, session):
    h1, h2 = _hostels(session)[:2]
    login(client, first_user(session, Role.manager, h1.id))
    assert client.post("/notices", data={"title": "ZZ all", "hostel_id": "all"}).status_code == 403
    assert client.post("/notices", data={"title": "ZZ h2", "hostel_id": h2.id}).status_code == 403
    client.post("/notices", data={"title": "ZZ mine", "hostel_id": h1.id})
    org_rule = session.exec(select(Rule).where(Rule.hostel_id.is_(None))).first()
    assert client.post("/rules", data={"rule_id": org_rule.id, "title": "hacked"}).status_code == 403

    client.cookies.clear()
    login(client, first_user(session, Role.owner))
    client.post("/notices", data={"title": "ZZ everyone", "body": "Eid holidays", "hostel_id": "all"})
    session.rollback()
    assert session.exec(select(Notice).where(Notice.title == "ZZ mine")).one().hostel_id == h1.id

    client.cookies.clear()
    login(client, first_user(session, Role.student, h2.id))
    home = client.get("/student").text
    assert "ZZ everyone" in home and "ZZ mine" not in home


def test_more_page_both_roles(client, session):
    for u in (first_user(session, Role.owner), first_user(session, Role.manager, _hostels(session)[0].id)):
        client.cookies.clear()
        login(client, u)
        for url in ("/more", "/expenses", "/expenses/new", "/repairs", "/repairs/new", "/notices"):
            assert client.get(url).status_code == 200, (u.role, url)
