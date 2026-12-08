"""Expenses (rule 6: above the approval limit they wait for the owner)."""

from sqlmodel import Session, select

from app.models import ApprovalStatus, Expense, ExpenseCategory, Hostel, Role, User, utcnow
from app.services import audit
from app.services.approvals import approval_limit
from app.services.fees import pkt_month_bounds_utc

COUNTED = (ApprovalStatus.auto_approved, ApprovalStatus.approved)
CATEGORY_LABELS = {
    ExpenseCategory.electricity: "Electricity", ExpenseCategory.gas: "Gas", ExpenseCategory.water: "Water",
    ExpenseCategory.mess: "Mess / ration", ExpenseCategory.repair: "Repair", ExpenseCategory.salary: "Salary",
    ExpenseCategory.other: "Other",
}


def create_expense(session: Session, *, actor: User, hostel: Hostel, category: ExpenseCategory, amount: int,
                   description: str, receipt_image: str | None = None) -> Expense:
    if amount <= 0:
        raise ValueError("Amount must be more than zero")
    if not description.strip():
        raise ValueError("Please write what the money was spent on")
    limit = approval_limit(session, hostel.organization_id)
    if actor.role == Role.owner:
        status = ApprovalStatus.approved  # the owner's own spending needs no approval (still audited)
    else:
        status = ApprovalStatus.auto_approved if amount <= limit else ApprovalStatus.pending
    e = Expense(organization_id=hostel.organization_id, hostel_id=hostel.id, category=category, amount=amount,
                description=description.strip(), receipt_image=receipt_image, created_by=actor.id,
                approval_status=status)
    if status == ApprovalStatus.approved:
        e.decided_by, e.decided_at = actor.id, utcnow()
    session.add(e)
    session.flush()
    audit.record(session, actor=actor, action="create", entity=e)
    return e


def month_expenses(session: Session, hostel_ids: list[int], month: str) -> list[Expense]:
    m0, m1 = pkt_month_bounds_utc(month)
    return list(session.exec(select(Expense).where(
        Expense.hostel_id.in_(hostel_ids), Expense.deleted_at.is_(None),
        Expense.created_at >= m0, Expense.created_at < m1).order_by(Expense.created_at.desc())))

