"""Students pay the owner's JazzCash / Easypaisa / bank directly from the app (P8).

The student only types the amount: the fee is fixed per student, so paying less than the balance makes the month
"partial" and paying the rest makes it "paid" automatically. The OWNER verifies each one against his own account;
only then does it become a real Payment (receipt number, WhatsApp receipt, audit row).
"""

from sqlalchemy import func
from sqlmodel import Session, select

from app.models import (
    FeeInvoice,
    OnlinePayment,
    OnlinePaymentStatus,
    Organization,
    Payment,
    PaymentMethod,
    Role,
    Student,
    User,
    utcnow,
)
from app.services import audit
from app.services.fees import invoice_paid, invoice_total, pkr, record_payment

METHOD_LABELS = {"jazzcash": "JazzCash", "easypaisa": "Easypaisa", "bank": "Bank transfer"}


def accounts(session: Session, org_id: int) -> list[dict]:
    """The owner's receiving accounts (org setting), only online methods."""
    org = session.get(Organization, org_id)
    return [a for a in (org.settings or {}).get("payment_accounts", []) if a.get("method") in METHOD_LABELS]


def pending_for_invoice(session: Session, invoice_id: int) -> int:
    return int(session.exec(select(func.coalesce(func.sum(OnlinePayment.amount), 0)).where(
        OnlinePayment.invoice_id == invoice_id, OnlinePayment.status == OnlinePaymentStatus.pending)).one())


def payable(session: Session, invoice: FeeInvoice) -> int:
    """What the student can still send for this month: balance minus what is already waiting for verification."""
    return max(invoice_total(invoice) - invoice_paid(session, invoice.id) - pending_for_invoice(session, invoice.id), 0)


def submit(session: Session, *, user: User, student: Student, invoice: FeeInvoice, amount: int,
           method: PaymentMethod, reference: str = "", screenshot: str | None = None) -> OnlinePayment:
    if invoice.student_id != student.id:
        raise ValueError("Please choose a month")
    accts = {a["method"]: a for a in accounts(session, student.organization_id)}
    if method.value not in accts:
        raise ValueError("Please choose JazzCash, Easypaisa or bank")
    if amount <= 0:
        raise ValueError("Amount must be more than zero")
    left = payable(session, invoice)
    if amount > left:
        raise ValueError(f"Amount is more than what is left to pay ({pkr(left)})")
    if not reference.strip() and not screenshot:
        raise ValueError("Please add the TXN ID or a screenshot so the owner can find your payment")
    op = OnlinePayment(organization_id=student.organization_id, hostel_id=student.hostel_id, student_id=student.id,
                       invoice_id=invoice.id, amount=amount, method=method, account=accts[method.value]["number"],
                       reference=reference.strip()[:60], screenshot=screenshot)
    session.add(op)
    session.flush()
    audit.record(session, actor=user, action="create", entity=op)
    return op


def decide(session: Session, *, actor: User, op: OnlinePayment, approve: bool, note: str = "") -> Payment | None:
    """Owner only: money arrived -> real Payment (invoice becomes partial/paid by itself); or reject with a note."""
    if actor.role != Role.owner or op.organization_id != actor.organization_id:
        raise PermissionError("Only the owner can verify online payments")
    if op.status != OnlinePaymentStatus.pending:
        raise ValueError("Already decided")
    before = audit.snapshot(op)
    p = None
    if approve:
        p = record_payment(session, actor=actor, student=session.get(Student, op.student_id),
                           invoice=session.get(FeeInvoice, op.invoice_id), amount=op.amount, method=op.method,
                           reference=op.reference, proof_image=op.screenshot)
        op.payment_id = p.id
    op.status = OnlinePaymentStatus.verified if approve else OnlinePaymentStatus.rejected
    op.note = note.strip()[:200]
    op.decided_by, op.decided_at = actor.id, utcnow()
    session.add(op)
    session.flush()
    audit.record(session, actor=actor, action="approve" if approve else "reject", entity=op, before=before)
    return p


def pending_count(session: Session, org_id: int) -> int:
    return session.exec(select(func.count(OnlinePayment.id)).where(
        OnlinePayment.organization_id == org_id, OnlinePayment.status == OnlinePaymentStatus.pending)).one()
