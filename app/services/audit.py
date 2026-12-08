"""Append-only audit trail. Every create / update / approval must call record()."""

from sqlmodel import Session, SQLModel

from app.models import AuditLog, User

# Never written to the audit log in clear text (rule 8).
_REDACT = {"password_hash", "photo"}
_MASK = {"cnic"}


def mask_cnic(cnic: str | None) -> str:
    """35202-1234567-1 -> 35202-*****-1"""
    if not cnic:
        return ""
    digits = cnic.replace("-", "")
    if len(digits) != 13:
        return "*****"
    return f"{digits[:5]}-*****-{digits[-1]}"


def snapshot(obj: SQLModel | None) -> dict | None:
    if obj is None:
        return None
    data = obj.model_dump(mode="json")
    for key in _REDACT & data.keys():
        data[key] = "[redacted]" if data[key] else None
    for key in _MASK & data.keys():
        data[key] = mask_cnic(data[key])
    return data


def record(
    session: Session,
    *,
    actor: User | None,
    action: str,
    entity: SQLModel | None = None,
    entity_type: str | None = None,
    entity_id: int | None = None,
    before: dict | None = None,
    after: dict | None = None,
    organization_id: int | None = None,
    hostel_id: int | None = None,
) -> AuditLog:
    """Add an AuditLog row to the session (caller commits with the business change).

    `before` should be captured with snapshot() *before* mutating the entity;
    `after` defaults to the entity's current state.
    """
    if entity is not None:
        entity_type = entity_type or entity.__class__.__name__.lower()
        entity_id = entity_id if entity_id is not None else getattr(entity, "id", None)
        if after is None:
            after = snapshot(entity)
        organization_id = organization_id or getattr(entity, "organization_id", None)
        hostel_id = hostel_id or getattr(entity, "hostel_id", None)

    if organization_id is None and actor is not None:
        organization_id = actor.organization_id
    if organization_id is None:
        raise ValueError("audit.record needs an organization_id")

    row = AuditLog(
        organization_id=organization_id,
        hostel_id=hostel_id,
        actor_user_id=actor.id if actor else None,
        action=action,
        entity_type=entity_type or "unknown",
        entity_id=entity_id,
        before=before,
        after=after,
    )
    session.add(row)
    return row
