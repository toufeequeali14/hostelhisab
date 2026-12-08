"""Owner-only administration: who is a manager, and the organisation's settings.

Only the owner can make someone a manager, move a manager to another hostel, reset a manager's password or
block a manager. Every change is audited (password hashes are redacted by audit.snapshot).
"""

import re

from sqlmodel import Session, select

from app.auth import hash_password
from app.models import Hostel, Organization, Role, User
from app.services import audit
from app.services.notifications import normalize_pk_phone

ACCOUNT_METHODS = ("jazzcash", "easypaisa", "bank")
MIN_PASSWORD = 6


def _require_owner(actor: User) -> None:
    if actor.role != Role.owner:
        raise PermissionError("Only the owner can do this")


def _phone(raw: str) -> str:
    p = normalize_pk_phone(raw or "")
    if not re.fullmatch(r"923\d{9}", p):
        raise ValueError("Enter a valid mobile number, e.g. 0300-1234567")
    return p


def _hostel(session: Session, actor: User, hostel_id: int) -> Hostel:
    h = session.get(Hostel, hostel_id)
    if h is None or h.organization_id != actor.organization_id:
        raise ValueError("Choose a hostel")
    return h


def managers(session: Session, org_id: int) -> list[User]:
    return list(session.exec(select(User).where(User.organization_id == org_id, User.role == Role.manager)
                             .order_by(User.hostel_id, User.is_active.desc(), User.name)))


def add_manager(session: Session, *, actor: User, name: str, phone: str, password: str, hostel_id: int) -> User:
    _require_owner(actor)
    name = " ".join((name or "").split())
    if not name:
        raise ValueError("Enter the manager's name")
    p = _phone(phone)
    taken = session.exec(select(User).where(User.phone == p)).first()
    if taken:
        raise ValueError(f"This number is already used by {taken.name} ({taken.role.value})")
    if len(password or "") < MIN_PASSWORD:
        raise ValueError(f"Password must be at least {MIN_PASSWORD} characters")
    hostel = _hostel(session, actor, hostel_id)
    u = User(organization_id=actor.organization_id, hostel_id=hostel.id, role=Role.manager, name=name, phone=p,
             password_hash=hash_password(password))
    session.add(u)
    session.flush()
    audit.record(session, actor=actor, action="create", entity=u)
    return u


def update_manager(session: Session, *, actor: User, manager: User, name: str, hostel_id: int,
                   active: bool, new_password: str = "") -> User:
    _require_owner(actor)
    if manager.role != Role.manager or manager.organization_id != actor.organization_id:
        raise PermissionError("Not a manager of your hostels")
    name = " ".join((name or "").split())
    if not name:
        raise ValueError("Enter the manager's name")
    if new_password and len(new_password) < MIN_PASSWORD:
        raise ValueError(f"Password must be at least {MIN_PASSWORD} characters")
    before = audit.snapshot(manager)
    manager.name = name
    manager.hostel_id = _hostel(session, actor, hostel_id).id
    manager.is_active = active
    if new_password:
        manager.password_hash = hash_password(new_password)
    session.add(manager)
    session.flush()
    action = "reset_password" if new_password and before["name"] == name and before["is_active"] == active \
        and before["hostel_id"] == manager.hostel_id else "update"
    audit.record(session, actor=actor, action=action, entity=manager, before=before)
    return manager


# ---------- organisation settings ----------


def _public(settings: dict) -> dict:
    """Settings as shown in the audit log (demo login passwords left out)."""
    return {k: v for k, v in (settings or {}).items() if k != "demo_logins"}


def save_settings(session: Session, *, actor: User, accounts: dict[str, dict], approval_limit: int,
                  security_deposit: int) -> Organization:
    _require_owner(actor)
    if approval_limit < 0 or security_deposit < 0:
        raise ValueError("Amounts can't be negative")
    org = session.get(Organization, actor.organization_id)
    before = _public(org.settings)
    accts = []
    for m in ACCOUNT_METHODS:
        a = accounts.get(m) or {}
        number = " ".join((a.get("number") or "").split())[:60]
        if number:
            accts.append({"method": m, "title": " ".join((a.get("title") or "").split())[:60] or org.name,
                          "number": number})
    org.settings = {**(org.settings or {}), "payment_accounts": accts, "approval_limit": approval_limit,
                    "security_deposit": security_deposit}
    session.add(org)
    session.flush()
    audit.record(session, actor=actor, action="update", entity_type="settings", entity_id=org.id,
                 organization_id=org.id, before=before, after=_public(org.settings))
    return org
