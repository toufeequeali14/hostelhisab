"""Invoices, payments, balances and receipts."""

from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import func
from sqlmodel import Session, select

from app.i18n import localize_date, t
from app.models import (
    FeeInvoice,
    Hostel,
    InvoiceStatus,
    Organization,
    Payment,
    PaymentKind,
    PaymentMethod,
    Student,
    StudentStatus,
    User,
)
from app.services import audit
from app.services.notifications import whatsapp_link
from app.templating import PKT, pkr

FEE_DUE_DAY = 10
DEFAULT_SECURITY_DEPOSIT = 5000
ONLINE_METHODS = (PaymentMethod.jazzcash, PaymentMethod.easypaisa, PaymentMethod.bank)


# ---------- time helpers (business days are Pakistan days) ----------


def today_pkt() -> date:
    return datetime.now(PKT).date()


def current_month() -> str:
    return today_pkt().strftime("%Y-%m")


def month_label(month: str) -> str:
    return localize_date(datetime.strptime(month, "%Y-%m").strftime("%b %Y"))


def shift_month(month: str, delta: int) -> str:
    y, m = map(int, month.split("-"))
    m += delta
    y += (m - 1) // 12
    m = (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def pkt_day_bounds_utc(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=PKT).astimezone(UTC)
    return start, start + timedelta(days=1)


def pkt_month_bounds_utc(month: str) -> tuple[datetime, datetime]:
    y, m = map(int, month.split("-"))
    start = datetime(y, m, 1, tzinfo=PKT)
    ny, nm = map(int, shift_month(month, 1).split("-"))
    end = datetime(ny, nm, 1, tzinfo=PKT)
    return start.astimezone(UTC), end.astimezone(UTC)


# ---------- balances ----------


def invoice_paid(session: Session, invoice_id: int) -> int:
    return int(session.exec(
        select(func.coalesce(func.sum(Payment.amount), 0))
        .where(Payment.invoice_id == invoice_id, Payment.deleted_at.is_(None))
    ).one())


def invoice_total(inv: FeeInvoice) -> int:
    return inv.amount_due + inv.late_fee


def refresh_invoice_status(session: Session, inv: FeeInvoice) -> None:
    paid = invoice_paid(session, inv.id)
    inv.status = (InvoiceStatus.paid if paid >= invoice_total(inv)
                  else InvoiceStatus.partial if paid > 0 else InvoiceStatus.unpaid)
    session.add(inv)


def student_invoices(session: Session, student_id: int) -> list[dict]:
    """Invoices newest first, each with paid and balance."""
    invs = session.exec(
        select(FeeInvoice).where(FeeInvoice.student_id == student_id).order_by(FeeInvoice.month.desc())
    ).all()
    out = []
    for inv in invs:
        paid = invoice_paid(session, inv.id)
        out.append({"inv": inv, "paid": paid, "balance": max(invoice_total(inv) - paid, 0),
                    "label": month_label(inv.month)})
    return out


def student_balance(session: Session, student_id: int) -> int:
    return sum(r["balance"] for r in student_invoices(session, student_id))


def oldest_open_invoice(session: Session, student_id: int) -> FeeInvoice | None:
    return session.exec(
        select(FeeInvoice)
        .where(FeeInvoice.student_id == student_id, FeeInvoice.status != InvoiceStatus.paid)
        .order_by(FeeInvoice.month)
    ).first()


def dues_by_student(session: Session, hostel_ids: list[int], overdue_only: bool = False) -> dict[int, dict]:
    """student_id -> {balance, months, oldest} for every student with an open balance.

    overdue_only=True counts only invoices past their due date (true defaulters)."""
    paid_sq = (
        select(Payment.invoice_id, func.sum(Payment.amount).label("paid"))
        .where(Payment.deleted_at.is_(None), Payment.invoice_id.is_not(None))
        .group_by(Payment.invoice_id).subquery()
    )
    q = (
        select(FeeInvoice.student_id, FeeInvoice.month,
               FeeInvoice.amount_due + FeeInvoice.late_fee - func.coalesce(paid_sq.c.paid, 0))
        .join(paid_sq, paid_sq.c.invoice_id == FeeInvoice.id, isouter=True)
        .where(FeeInvoice.hostel_id.in_(hostel_ids), FeeInvoice.status != InvoiceStatus.paid)
    )
    if overdue_only:
        q = q.where(FeeInvoice.due_date < today_pkt())
    rows = session.exec(q).all()
    out: dict[int, dict] = {}
    for sid, month, bal in rows:
        if bal <= 0:
            continue
        d = out.setdefault(sid, {"balance": 0, "months": 0, "oldest": month})
        d["balance"] += int(bal)
        d["months"] += 1
        d["oldest"] = min(d["oldest"], month)
    return out


# ---------- writes ----------


def generate_invoices(session: Session, actor: User, hostel_ids: list[int], month: str) -> int:
    """Create the month's invoice for every active student who doesn't have one yet."""
    existing = set(session.exec(select(FeeInvoice.student_id).where(FeeInvoice.month == month)))
    y, m = map(int, month.split("-"))
    students = session.exec(select(Student).where(
        Student.hostel_id.in_(hostel_ids), Student.status == StudentStatus.active,
        Student.deleted_at.is_(None))).all()
    count = 0
    for s in students:
        if s.id in existing:
            continue
        session.add(FeeInvoice(organization_id=s.organization_id, hostel_id=s.hostel_id, student_id=s.id,
                               month=month, amount_due=s.monthly_fee, due_date=date(y, m, FEE_DUE_DAY)))
        count += 1
    for hid in hostel_ids:
        audit.record(session, actor=actor, action="generate_invoices", entity_type="feeinvoice",
                     hostel_id=hid, after={"month": month, "created": count})
    return count


def next_receipt_no(session: Session, org_id: int) -> str:
    n = session.exec(select(func.count(Payment.id)).where(Payment.organization_id == org_id)).one()
    return f"R-{today_pkt().year}-{n + 1:05d}"


def record_payment(
    session: Session, *, actor: User, student: Student, invoice: FeeInvoice, amount: int,
    method: PaymentMethod, reference: str = "", proof_image: str | None = None,
    created_at: datetime | None = None, paid_by: str = "",
) -> Payment:
    if amount <= 0:
        raise ValueError("Amount must be more than zero")
    if invoice.student_id != student.id:
        raise ValueError("Invoice does not belong to this student")
    balance = invoice_total(invoice) - invoice_paid(session, invoice.id)
    if amount > balance:
        raise ValueError(f"Amount is more than the balance ({pkr(balance)}) for {month_label(invoice.month)}")
    p = Payment(organization_id=student.organization_id, hostel_id=student.hostel_id,
                student_id=student.id, invoice_id=invoice.id, kind=PaymentKind.fee,
                receipt_no=next_receipt_no(session, student.organization_id),
                amount=amount, method=method, reference=reference, proof_image=proof_image,
                received_by_user_id=actor.id, paid_by=clean_paid_by(paid_by, student))
    if created_at:
        p.created_at = created_at
    session.add(p)
    session.flush()
    refresh_invoice_status(session, invoice)
    audit.record(session, actor=actor, action="create", entity=p)
    return p


# ---------- security deposits (no invoice; Payment.kind == deposit) ----------


def default_deposit(session: Session, org_id: int) -> int:
    org = session.get(Organization, org_id)
    return int((org.settings or {}).get("security_deposit", DEFAULT_SECURITY_DEPOSIT))


def deposits_paid(session: Session, student_ids: list[int]) -> dict[int, int]:
    """student_id -> live deposit amount received."""
    if not student_ids:
        return {}
    rows = session.exec(
        select(Payment.student_id, func.sum(Payment.amount))
        .where(Payment.student_id.in_(student_ids), Payment.kind == PaymentKind.deposit,
               Payment.deleted_at.is_(None))
        .group_by(Payment.student_id)).all()
    return {sid: int(v or 0) for sid, v in rows}


def deposit_status(required: int, paid: int) -> str:
    if paid >= required:
        return "collected"
    return "partial" if paid > 0 else "pending"


def record_deposit(
    session: Session, *, actor: User, student: Student, amount: int, method: PaymentMethod,
    reference: str = "", proof_image: str | None = None, created_at: datetime | None = None,
    paid_by: str = "",
) -> Payment:
    if amount <= 0:
        raise ValueError("Amount must be more than zero")
    remaining = student.security_deposit - deposits_paid(session, [student.id]).get(student.id, 0)
    if remaining <= 0:
        raise ValueError("Security deposit is already fully collected")
    if amount > remaining:
        raise ValueError(f"Amount is more than the remaining deposit ({pkr(remaining)})")
    p = Payment(organization_id=student.organization_id, hostel_id=student.hostel_id,
                student_id=student.id, invoice_id=None, kind=PaymentKind.deposit,
                receipt_no=next_receipt_no(session, student.organization_id),
                amount=amount, method=method, reference=reference, proof_image=proof_image,
                received_by_user_id=actor.id, paid_by=clean_paid_by(paid_by, student))
    if created_at:
        p.created_at = created_at
    session.add(p)
    session.flush()
    audit.record(session, actor=actor, action="create", entity=p)
    return p


# ---------- who paid ----------


def clean_paid_by(paid_by: str, student: Student) -> str:
    """'' means the student paid it himself."""
    v = " ".join((paid_by or "").split())[:80]
    return "" if v.lower() in ("", "self", "khud", student.name.lower()) else v


def paid_by_label(p: Payment, student: Student) -> str:
    return p.paid_by or f"{student.name} ({t('student')})"


# ---------- receipt text ----------


def receipt_text(session: Session, p: Payment) -> str:
    student = session.get(Student, p.student_id)
    hostel = session.get(Hostel, p.hostel_id)
    inv = session.get(FeeInvoice, p.invoice_id) if p.invoice_id else None
    receiver = session.get(User, p.received_by_user_id)
    when = p.created_at.astimezone(PKT).strftime("%d %b %Y, %I:%M %p")
    is_deposit = p.kind == PaymentKind.deposit
    lines = [
        f"*{hostel.name}* - " + (t("Security deposit receipt") if is_deposit else t("Fee receipt")),
        t("Receipt #: {no}", no=p.receipt_no),
        t("Student: {name}", name=student.name),
        t("For: Security deposit (refunded at check-out)") if is_deposit
        else t("Month: {month}", month=month_label(inv.month) if inv else "-"),
        t("Amount: {amount}", amount=pkr(p.amount)),
        t("Method: {method}", method=t(p.method.value.capitalize())) + (f" ({p.reference})" if p.reference else ""),
        t("Paid by: {who}", who=paid_by_label(p, student)),
        t("Received by: {who}", who=receiver.name if receiver else "-"),
        t("Date: {when}", when=localize_date(when)),
    ]
    if inv:
        bal = invoice_total(inv) - invoice_paid(session, inv.id)
        lines.append(t("Still due for {month}: {amount}", month=month_label(inv.month), amount=pkr(bal))
                     if bal > 0 else t("Status: paid in full"))
    if is_deposit:
        left = student.security_deposit - deposits_paid(session, [student.id]).get(student.id, 0)
        lines.append(t("Deposit still due: {amount}", amount=pkr(left)) if left > 0 else t("Deposit: fully received"))
    lines.append(t("If this receipt is wrong, tap \"I already paid\" in the app."))
    return "\n".join(lines)


def receipt_whatsapp(session: Session, p: Payment) -> str:
    student = session.get(Student, p.student_id)
    return whatsapp_link(student.phone, receipt_text(session, p))


def reminder_whatsapp(student: Student, hostel: Hostel, balance: int, months: int) -> str:
    text = t("Hello {name},\nA reminder from {hostel}: your fee of {amount} is due ({months}). "
             "Please pay soon and keep your receipt. Thank you.",
             name=student.name, hostel=hostel.name, amount=pkr(balance),
             months=t("1 month") if months == 1 else t("{n} months", n=months))
    return whatsapp_link(student.phone, text)
