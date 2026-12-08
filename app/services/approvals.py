"""Edit requests, owner approvals and complaint resolution (rules 1, 3, 5, 6)."""

from sqlmodel import Session

from app.models import (
    ApprovalStatus,
    ComplaintStatus,
    EditRequest,
    Expense,
    FeeInvoice,
    MaintenanceTicket,
    Payment,
    PaymentComplaint,
    PaymentMethod,
    RequestStatus,
    Role,
    Student,
    User,
    utcnow,
)
from app.services import audit
from app.services.fees import record_payment, refresh_invoice_status

# Which fields an edit request may change, per entity.
EDITABLE = {
    "payment": {"amount": int, "method": PaymentMethod, "reference": str},
    "expense": {"amount": int, "description": str},
}
ENTITY_MODELS = {"payment": Payment, "expense": Expense}


def approval_limit(session: Session, org_id: int) -> int:
    from app.models import Organization
    org = session.get(Organization, org_id)
    return int((org.settings or {}).get("approval_limit", 5000))


def clean_changes(entity_type: str, raw: dict) -> dict:
    """Validate and coerce proposed changes; drops unknown fields."""
    if raw.get("_delete"):
        return {"_delete": True}
    allowed = EDITABLE.get(entity_type, {})
    out = {}
    for k, v in raw.items():
        if k in allowed and v not in (None, ""):
            out[k] = allowed[k](v).value if allowed[k] is PaymentMethod else allowed[k](v)
    if "amount" in out and out["amount"] <= 0:
        raise ValueError("Amount must be more than zero")
    return out


def create_edit_request(session: Session, *, actor: User, entity_type: str, entity, changes: dict,
                        reason: str) -> EditRequest:
    """Managers can never change saved money entries directly: they ask. Owner requests auto-apply."""
    changes = clean_changes(entity_type, changes)
    if not changes:
        raise ValueError("Nothing to change")
    if not reason.strip():
        raise ValueError("Please give a reason")
    er = EditRequest(organization_id=entity.organization_id, hostel_id=entity.hostel_id,
                     entity_type=entity_type, entity_id=entity.id, proposed_changes=changes,
                     reason=reason.strip(), requested_by=actor.id)
    session.add(er)
    session.flush()
    audit.record(session, actor=actor, action="request_edit", entity=er)
    if actor.role == Role.owner:
        decide_edit_request(session, actor=actor, er=er, approve=True)
    return er


def decide_edit_request(session: Session, *, actor: User, er: EditRequest, approve: bool) -> None:
    if actor.role != Role.owner:
        raise PermissionError("Only the owner can decide edit requests")
    if er.status != RequestStatus.pending:
        raise ValueError("Already decided")
    er_before = audit.snapshot(er)
    er.status = RequestStatus.approved if approve else RequestStatus.rejected
    er.decided_by, er.decided_at = actor.id, utcnow()
    session.add(er)
    audit.record(session, actor=actor, action="approve" if approve else "reject", entity=er, before=er_before)
    if approve:
        _apply(session, actor, er)


def _apply(session: Session, actor: User, er: EditRequest) -> None:
    model = ENTITY_MODELS[er.entity_type]
    obj = session.get(model, er.entity_id)
    before = audit.snapshot(obj)
    changes = clean_changes(er.entity_type, er.proposed_changes)
    if changes.get("_delete"):
        obj.deleted_at = utcnow()  # soft delete only
        action = "soft_delete"
    else:
        for k, v in changes.items():
            setattr(obj, k, v)
        action = "update"
    session.add(obj)
    session.flush()
    if isinstance(obj, Payment) and obj.invoice_id:
        refresh_invoice_status(session, session.get(FeeInvoice, obj.invoice_id))
    audit.record(session, actor=actor, action=action, entity=obj, before=before)


def decide_expense(session: Session, *, actor: User, expense: Expense, approve: bool) -> None:
    if actor.role != Role.owner or expense.approval_status != ApprovalStatus.pending:
        raise PermissionError("Not allowed")
    before = audit.snapshot(expense)
    expense.approval_status = ApprovalStatus.approved if approve else ApprovalStatus.rejected
    expense.decided_by, expense.decided_at = actor.id, utcnow()
    session.add(expense)
    audit.record(session, actor=actor, action="approve" if approve else "reject", entity=expense, before=before)


def decide_ticket(session: Session, *, actor: User, ticket: MaintenanceTicket, approve: bool) -> None:
    if actor.role != Role.owner or ticket.approval_status != ApprovalStatus.pending:
        raise PermissionError("Not allowed")
    before = audit.snapshot(ticket)
    ticket.approval_status = ApprovalStatus.approved if approve else ApprovalStatus.rejected
    ticket.decided_by = actor.id
    session.add(ticket)
    audit.record(session, actor=actor, action="approve" if approve else "reject", entity=ticket, before=before)


def resolve_complaint(session: Session, *, actor: User, complaint: PaymentComplaint, accept: bool,
                      note: str, invoice: FeeInvoice | None = None, amount: int | None = None) -> Payment | None:
    """Owner only. Accepting can record the missing payment (correction) against an invoice."""
    if actor.role != Role.owner:
        raise PermissionError("Only the owner can resolve complaints")
    if complaint.status != ComplaintStatus.open:
        raise ValueError("Already decided")
    before = audit.snapshot(complaint)
    payment = None
    if accept and invoice is not None:
        student = session.get(Student, complaint.student_id)
        payment = record_payment(session, actor=actor, student=student, invoice=invoice,
                                 amount=amount or complaint.amount_claimed, method=complaint.method,
                                 reference=f"Complaint #{complaint.id}")
    complaint.status = ComplaintStatus.resolved if accept else ComplaintStatus.rejected
    complaint.owner_note = note.strip()
    complaint.resolved_at = utcnow()
    session.add(complaint)
    audit.record(session, actor=actor, action="resolve" if accept else "reject", entity=complaint,
                 before=before)
    return payment
