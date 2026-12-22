"""Anti-theft rules (CLAUDE.md section 5)."""

from datetime import date

from sqlmodel import select

from app.main import app
from app.models import (
    AuditLog,
    ComplaintStatus,
    EditRequest,
    FeeInvoice,
    Hostel,
    InvoiceStatus,
    Payment,
    PaymentComplaint,
    RequestStatus,
    Role,
    Student,
    StudentStatus,
)
from app.services import fees
from tests.conftest import first_user, login


def _hostels(session):
    return session.exec(select(Hostel).order_by(Hostel.id)).all()


def _student_with_open_invoice(session, hostel_id):
    inv = session.exec(select(FeeInvoice).where(FeeInvoice.hostel_id == hostel_id,
                                                FeeInvoice.status == InvoiceStatus.unpaid)).first()
    return session.get(Student, inv.student_id), inv


def test_no_delete_routes_exist():
    """Rule 1: nothing can be hard-deleted through the app."""
    for route in app.routes:
        assert "DELETE" not in getattr(route, "methods", set()), route.path


def test_manager_records_payment_with_receipt_and_audit(client, session):
    h = _hostels(session)[0]
    manager = first_user(session, Role.manager, h.id)
    st, inv = _student_with_open_invoice(session, h.id)
    login(client, manager)
    r = client.post(f"/students/{st.id}/pay", data={"invoice_id": inv.id, "amount": inv.amount_due,
                                                    "method": "cash"}, follow_redirects=False)
    assert r.status_code == 303 and "/receipt" in r.headers["location"]

    session.rollback()  # end read txn -> see the app's writes
    p = session.exec(select(Payment).where(Payment.invoice_id == inv.id)).one()
    assert p.received_by_user_id == manager.id and p.receipt_no.startswith("R-")
    assert session.get(FeeInvoice, inv.id).status == InvoiceStatus.paid
    assert session.exec(select(AuditLog).where(AuditLog.entity_type == "payment",
                                               AuditLog.entity_id == p.id)).first()   # rule 2

    receipt = client.get(r.headers["location"]).text                                  # rule 4
    assert p.receipt_no in receipt and "https://wa.me/92" in receipt


def test_cannot_overpay_an_invoice(client, session):
    h = _hostels(session)[0]
    st, inv = _student_with_open_invoice(session, h.id)
    login(client, first_user(session, Role.manager, h.id))
    r = client.post(f"/students/{st.id}/pay", data={"invoice_id": inv.id, "amount": inv.amount_due + 1,
                                                    "method": "cash"})
    assert r.status_code == 400


def test_manager_cannot_touch_other_hostel(client, session):
    h1, h2 = _hostels(session)[:2]
    st, inv = _student_with_open_invoice(session, h2.id)
    login(client, first_user(session, Role.manager, h1.id))
    assert client.get(f"/students/{st.id}/pay").status_code == 403
    r = client.post(f"/students/{st.id}/pay", data={"invoice_id": inv.id, "amount": 100, "method": "cash"})
    assert r.status_code == 403
    assert client.get(f"/hostels/{h2.id}/students").status_code == 403


def test_manager_edit_needs_owner_approval(client, session):
    """Rule 3: the payment only changes after the owner approves; every step is audited."""
    h = _hostels(session)[0]
    manager = first_user(session, Role.manager, h.id)
    p = session.exec(select(Payment).where(Payment.hostel_id == h.id, Payment.amount >= 15000)).first()
    original = p.amount

    login(client, manager)
    r = client.post(f"/payments/{p.id}/edit", data={"amount": original - 5000, "method": p.method.value,
                                                    "reference": p.reference, "reason": "typo"},
                    follow_redirects=False)
    assert r.status_code == 303
    session.rollback()  # end read txn -> see the app's writes
    assert session.get(Payment, p.id).amount == original            # unchanged
    er = session.exec(select(EditRequest).where(EditRequest.entity_id == p.id,
                                                EditRequest.status == RequestStatus.pending)).one()

    # Manager can't approve their own request.
    assert client.post(f"/owner/approvals/edit/{er.id}", data={"decision": "approve"}).status_code == 403

    login(client, first_user(session, Role.owner))
    assert client.post(f"/owner/approvals/edit/{er.id}", data={"decision": "approve"},
                       follow_redirects=False).status_code == 303
    session.rollback()  # end read txn -> see the app's writes
    assert session.get(Payment, p.id).amount == original - 5000
    actions = set(session.exec(select(AuditLog.action).where(
        AuditLog.entity_type.in_(["payment", "editrequest"]),
        AuditLog.entity_id.in_([p.id, er.id]))).all())
    assert {"request_edit", "approve", "update"} <= actions
    upd = session.exec(select(AuditLog).where(AuditLog.entity_type == "payment", AuditLog.entity_id == p.id,
                                              AuditLog.action == "update")).one()
    assert upd.before["amount"] == original and upd.after["amount"] == original - 5000


def test_void_is_soft_delete(client, session):
    h = _hostels(session)[0]
    p = session.exec(select(Payment).where(Payment.hostel_id == h.id, Payment.invoice_id.is_not(None))).first()
    login(client, first_user(session, Role.owner))  # owner changes auto-apply (still audited)
    client.post(f"/payments/{p.id}/edit", data={"delete": "1", "reason": "duplicate entry"})
    session.rollback()  # end read txn -> see the app's writes
    p2 = session.get(Payment, p.id)
    assert p2 is not None and p2.deleted_at is not None
    inv = session.get(FeeInvoice, p2.invoice_id)
    assert inv.status != InvoiceStatus.paid or fees.invoice_paid(session, inv.id) >= inv.amount_due


def test_student_complaint_reaches_owner_only(client, session):
    """Rule 5: complaints bypass managers entirely."""
    h = _hostels(session)[0]
    student_user = first_user(session, Role.student, h.id)
    st = session.exec(select(Student).where(Student.user_id == student_user.id)).one()

    login(client, student_user)
    today = date.today().isoformat()
    r = client.post("/student/complaint", data={"amount_claimed": 17000, "date_paid": today,
                                                "method": "cash", "paid_to": "Manager",
                                                "message": "ZZ-UNIQUE-MSG"}, follow_redirects=False)
    assert r.status_code == 303
    c = session.exec(select(PaymentComplaint).where(PaymentComplaint.message == "ZZ-UNIQUE-MSG")).one()
    assert "wa.me/92" in client.get(r.headers["location"]).text

    login(client, first_user(session, Role.manager, h.id))
    assert client.get("/owner/complaints").status_code == 403
    assert client.get(f"/owner/complaints/{c.id}").status_code == 403
    assert client.get(f"/files/complaint/{c.id}").status_code == 403
    for page in ["/manager", f"/students/{st.id}", f"/hostels/{h.id}/students"]:
        assert "ZZ-UNIQUE-MSG" not in client.get(page).text

    login(client, first_user(session, Role.owner))
    assert "need attention" in client.get("/owner").text or "needs attention" in client.get("/owner").text
    assert "Fee not recorded" in client.get("/owner/attention").text  # dashboard alert
    assert st.name in client.get("/owner/complaints").text
    assert "ZZ-UNIQUE-MSG" in client.get(f"/owner/complaints/{c.id}").text


def test_owner_accepts_complaint_and_records_payment(client, session):
    c = session.exec(select(PaymentComplaint).where(PaymentComplaint.status == ComplaintStatus.open)).first()
    inv = session.exec(select(FeeInvoice).where(FeeInvoice.student_id == c.student_id,
                                                FeeInvoice.status != InvoiceStatus.paid)
                       .order_by(FeeInvoice.month)).first()
    login(client, first_user(session, Role.owner))
    r = client.post(f"/owner/complaints/{c.id}/decide",
                    data={"decision": "accept", "invoice_id": inv.id, "amount": inv.amount_due,
                          "note": "Manager confirmed"}, follow_redirects=False)
    assert r.status_code == 303
    session.rollback()  # end read txn -> see the app's writes
    assert session.get(PaymentComplaint, c.id).status == ComplaintStatus.resolved
    assert session.exec(select(Payment).where(Payment.reference == f"Complaint #{c.id}")).one()


def test_checkout_blocked_with_dues_unless_owner(client, session):
    h = _hostels(session)[0]
    due = fees.dues_by_student(session, [h.id])
    sid = next(iter(due))
    login(client, first_user(session, Role.manager, h.id))
    client.post(f"/students/{sid}/checkout", data={"override": "1"})
    session.rollback()  # end read txn -> see the app's writes
    assert session.get(Student, sid).status == StudentStatus.active   # manager can't override

    login(client, first_user(session, Role.owner))
    client.post(f"/students/{sid}/checkout", data={"override": "1"})
    session.rollback()  # end read txn -> see the app's writes
    assert session.get(Student, sid).status == StudentStatus.checked_out


def test_complaint_details_not_in_audit_log(client, session):
    login(client, first_user(session, Role.student))
    client.post("/student/complaint", data={"amount_claimed": 5000, "date_paid": date.today().isoformat(),
                                            "method": "cash", "message": "SECRET-NOTE"})
    rows = session.exec(select(AuditLog).where(AuditLog.entity_type == "paymentcomplaint")).all()
    assert rows and all("SECRET-NOTE" not in str(r.after) for r in rows)
