"""Who handed over the money (paid_by) + payment dates on the fees list."""

from sqlmodel import select

from app.models import FeeInvoice, Hostel, InvoiceStatus, Payment, Role, Student, StudentStatus
from app.services import fees
from tests.conftest import first_user, login


def _h1(session):
    return session.exec(select(Hostel).order_by(Hostel.id)).first()


def _unpaid_invoice(session, hostel_id):
    return session.exec(select(FeeInvoice, Student).join(Student, Student.id == FeeInvoice.student_id)
                        .where(FeeInvoice.hostel_id == hostel_id, FeeInvoice.status == InvoiceStatus.unpaid,
                               Student.status == StudentStatus.active)).first()


def test_cash_paid_by_father_on_receipt_and_whatsapp(client, session):
    h1 = _h1(session)
    inv, st = _unpaid_invoice(session, h1.id)
    login(client, first_user(session, Role.manager, h1.id))
    assert "Who handed over the money?" in client.get(f"/students/{st.id}/pay?invoice_id={inv.id}").text
    r = client.post(f"/students/{st.id}/pay", data={"invoice_id": inv.id, "amount": 1000, "method": "cash",
                                                     "paid_by": "  Father -   Muhammad   Aslam "},
                    follow_redirects=False)
    assert r.status_code == 303
    receipt = client.get(r.headers["location"]).text
    assert "Father - Muhammad Aslam" in receipt
    session.rollback()
    p = session.exec(select(Payment).where(Payment.invoice_id == inv.id)).one()
    assert p.paid_by == "Father - Muhammad Aslam"
    assert "Paid by: Father - Muhammad Aslam" in fees.receipt_text(session, p)


def test_blank_paid_by_means_student_himself(client, session):
    h1 = _h1(session)
    inv, st = _unpaid_invoice(session, h1.id)
    login(client, first_user(session, Role.manager, h1.id))
    client.post(f"/students/{st.id}/pay", data={"invoice_id": inv.id, "amount": 500, "method": "cash"})
    session.rollback()
    p = session.exec(select(Payment).where(Payment.invoice_id == inv.id)).one()
    assert p.paid_by == "" and f"Paid by: {st.name} (student)" in fees.receipt_text(session, p)


def test_fees_list_shows_payment_date_and_details(client, session):
    login(client, first_user(session, Role.owner))
    page = client.get("/fees?status=paid&h=all").text
    assert " paid on " in page and "View receipt" in page and "received by" in page
    assert "Father - " in page  # seeded cash payments handed over by fathers
