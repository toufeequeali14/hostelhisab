"""P8: student pays the owner's JazzCash / Easypaisa / bank from the app; owner verifies; status is automatic."""

from sqlmodel import select

from app.models import (
    FeeInvoice,
    Hostel,
    InvoiceStatus,
    OnlinePayment,
    OnlinePaymentStatus,
    Payment,
    Role,
    Student,
    StudentStatus,
    User,
)
from app.services import online
from tests.conftest import first_user, login


def _unpaid(session):
    h1 = session.exec(select(Hostel).order_by(Hostel.id)).first()
    seeded = {o.student_id for o in session.exec(select(OnlinePayment))}
    for inv, st in session.exec(select(FeeInvoice, Student).join(Student, Student.id == FeeInvoice.student_id)
                                .where(FeeInvoice.hostel_id == h1.id, FeeInvoice.status == InvoiceStatus.unpaid,
                                       Student.status == StudentStatus.active).order_by(Student.id.desc())):
        if st.id not in seeded and online.payable(session, inv) == inv.amount_due:
            return inv, st, session.get(User, st.user_id)
    raise AssertionError("no unpaid invoice in seed")


def test_partial_online_payment_verified_by_owner(client, session):
    inv, st, su = _unpaid(session)
    login(client, su)
    home = client.get("/student").text
    assert "Pay now" in home
    page = client.get("/student/pay").text  # 1. choose how to pay
    assert "/student/pay/jazzcash" in page and "/student/pay/easypaisa" in page and "/student/pay/cash" in page
    page = client.get("/student/pay/jazzcash").text  # 2. owner's account, then "I have paid"
    assert "0300-1234567" in page and "I have paid" in page
    assert "partial" not in page.lower().split("<form")[1].split("</form>")[0]  # no full/partial picker

    partial = inv.amount_due - 2000
    r = client.post("/student/pay", data={"invoice_id": inv.id, "amount": partial, "method": "easypaisa",
                                          "reference": "88112233"}, follow_redirects=False)
    assert r.status_code == 303
    sent = client.get(r.headers["location"]).text  # 3. one last step: WhatsApp to the owner
    assert "One last step" in sent and "https://wa.me/" in sent and "Waiting for owner" in sent
    session.rollback()
    op = session.exec(select(OnlinePayment).where(OnlinePayment.invoice_id == inv.id)).one()
    assert op.status == OnlinePaymentStatus.pending and op.account == "0345-7654321"
    assert session.get(FeeInvoice, inv.id).status == InvoiceStatus.unpaid  # nothing counted before verifying

    # can't claim more than what's left (balance minus waiting claims)
    assert client.post("/student/pay", data={"invoice_id": inv.id, "amount": 2001, "method": "jazzcash",
                                             "reference": "x"}).status_code == 400

    # managers can't verify or see the screenshot
    client.cookies.clear()
    login(client, first_user(session, Role.manager, st.hostel_id))
    assert client.post(f"/owner/approvals/online/{op.id}", data={"decision": "approve"}).status_code == 403

    client.cookies.clear()
    login(client, first_user(session, Role.owner))
    assert "88112233" in client.get("/owner/approvals").text
    client.post(f"/owner/approvals/online/{op.id}", data={"decision": "approve"})
    session.rollback()
    op = session.get(OnlinePayment, op.id)
    p = session.get(Payment, op.payment_id)
    assert op.status == OnlinePaymentStatus.verified and p.amount == partial and p.method.value == "easypaisa"
    assert session.get(FeeInvoice, inv.id).status == InvoiceStatus.partial  # automatic


def test_full_online_payment_marks_paid_and_reject_changes_nothing(client, session):
    inv, st, su = _unpaid(session)
    login(client, su)
    assert client.post("/student/pay", data={"invoice_id": inv.id, "amount": inv.amount_due,
                                             "method": "jazzcash"}).status_code == 400  # needs TXN or screenshot
    client.post("/student/pay", data={"invoice_id": inv.id, "amount": inv.amount_due, "method": "jazzcash",
                                      "reference": "T1"})
    session.rollback()
    op = session.exec(select(OnlinePayment).where(OnlinePayment.invoice_id == inv.id)).one()

    client.cookies.clear()
    login(client, first_user(session, Role.owner))
    client.post(f"/owner/approvals/online/{op.id}", data={"decision": "reject"})
    session.rollback()
    assert session.get(OnlinePayment, op.id).status == OnlinePaymentStatus.rejected
    assert session.get(FeeInvoice, inv.id).status == InvoiceStatus.unpaid

    client.cookies.clear()
    login(client, su)
    client.post("/student/pay", data={"invoice_id": inv.id, "amount": inv.amount_due, "method": "jazzcash",
                                      "reference": "T2"})
    session.rollback()
    op2 = session.exec(select(OnlinePayment).where(OnlinePayment.invoice_id == inv.id,
                                                   OnlinePayment.status == OnlinePaymentStatus.pending)).one()
    client.cookies.clear()
    login(client, first_user(session, Role.owner))
    client.post(f"/owner/approvals/online/{op2.id}", data={"decision": "approve"})
    session.rollback()
    assert session.get(FeeInvoice, inv.id).status == InvoiceStatus.paid


def test_seeded_online_payments_in_owner_inbox(client, session):
    login(client, first_user(session, Role.owner))
    page = client.get("/owner/approvals").text
    assert "Not received" in page and " payment · " in page
