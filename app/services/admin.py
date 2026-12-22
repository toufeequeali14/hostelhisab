"""Owner-only administration: the team (managers, staff, technicians) and the organisation's settings.

Only the owner gives someone a role, moves him to another hostel, changes what a staff member may do,
resets a password or blocks a login. Every change is audited (password hashes are redacted by audit.snapshot).
"""

import re

from sqlmodel import Session, select

from app.auth import PERMISSIONS, hash_password
from app.models import Hostel, Organization, Role, User, Worker, WorkerTrade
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


TEAM_ROLES = (Role.manager, Role.staff, Role.technician)


def team(session: Session, org_id: int) -> list[User]:
    """Everyone the owner gave a role: managers, staff, technicians."""
    return list(session.exec(select(User).where(User.organization_id == org_id, User.role.in_(TEAM_ROLES))
                             .order_by(User.hostel_id, User.role, User.is_active.desc(), User.name)))


def managers(session: Session, org_id: int) -> list[User]:
    return [u for u in team(session, org_id) if u.role == Role.manager]


def worker_for(session: Session, user: User) -> Worker | None:
    return session.exec(select(Worker).where(Worker.user_id == user.id)).first()


def _clean(name: str, role: Role, permissions: list[str] | None) -> tuple[str, list[str]]:
    name = " ".join((name or "").split())
    if not name:
        raise ValueError("Enter the person's name")
    if role not in TEAM_ROLES:
        raise ValueError("Choose a role")
    perms = [p for p in PERMISSIONS if p in (permissions or [])] if role == Role.staff else []
    return name, perms


def _sync_worker(session: Session, actor: User, u: User, trade: WorkerTrade | None) -> None:
    """A technician is also a Worker, so repair jobs can be given to him."""
    if u.role != Role.technician:
        return
    w = worker_for(session, u)
    if w is None:
        w = Worker(organization_id=u.organization_id, name=u.name, phone=u.phone, user_id=u.id,
                   trade=trade or WorkerTrade.other)
        session.add(w)
        session.flush()
        audit.record(session, actor=actor, action="create", entity=w)
    elif w.name != u.name or (trade and w.trade != trade):
        before = audit.snapshot(w)
        w.name, w.trade = u.name, trade or w.trade
        session.add(w)
        session.flush()
        audit.record(session, actor=actor, action="update", entity=w, before=before)


def add_member(session: Session, *, actor: User, role: Role, name: str, phone: str, password: str,
               hostel_id: int, permissions: list[str] | None = None, trade: WorkerTrade | None = None) -> User:
    """Owner gives someone a role in one hostel. Staff get only the permissions ticked."""
    _require_owner(actor)
    name, perms = _clean(name, role, permissions)
    p = _phone(phone)
    taken = session.exec(select(User).where(User.phone == p)).first()
    if taken:
        raise ValueError(f"This number is already used by {taken.name} ({taken.role.value})")
    if len(password or "") < MIN_PASSWORD:
        raise ValueError(f"Password must be at least {MIN_PASSWORD} characters")
    hostel = _hostel(session, actor, hostel_id)
    u = User(organization_id=actor.organization_id, hostel_id=hostel.id, role=role, name=name, phone=p,
             password_hash=hash_password(password), permissions=perms)
    session.add(u)
    session.flush()
    audit.record(session, actor=actor, action="create", entity=u)
    _sync_worker(session, actor, u, trade)
    return u


def update_member(session: Session, *, actor: User, member: User, name: str, hostel_id: int, active: bool,
                  new_password: str = "", role: Role | None = None, permissions: list[str] | None = None,
                  trade: WorkerTrade | None = None) -> User:
    _require_owner(actor)
    if member.role not in TEAM_ROLES or member.organization_id != actor.organization_id:
        raise PermissionError("Not on your team")
    role = role or member.role
    name, perms = _clean(name, role, permissions if permissions is not None else member.permissions)
    if new_password and len(new_password) < MIN_PASSWORD:
        raise ValueError(f"Password must be at least {MIN_PASSWORD} characters")
    before = audit.snapshot(member)
    member.name, member.role, member.permissions = name, role, perms
    member.hostel_id = _hostel(session, actor, hostel_id).id
    member.is_active = active
    if new_password:
        member.password_hash = hash_password(new_password)
    session.add(member)
    session.flush()
    same = {k: v for k, v in audit.snapshot(member).items() if k != "password_hash"} == \
        {k: v for k, v in before.items() if k != "password_hash"}
    only_pw = bool(new_password) and same
    audit.record(session, actor=actor, action="reset_password" if only_pw else "update", entity=member,
                 before=before)
    _sync_worker(session, actor, member, trade)
    return member


def add_manager(session: Session, *, actor: User, name: str, phone: str, password: str, hostel_id: int) -> User:
    return add_member(session, actor=actor, role=Role.manager, name=name, phone=phone, password=password,
                      hostel_id=hostel_id)


def update_manager(session: Session, *, actor: User, manager: User, name: str, hostel_id: int,
                   active: bool, new_password: str = "") -> User:
    return update_member(session, actor=actor, member=manager, name=name, hostel_id=hostel_id, active=active,
                         new_password=new_password)


# ---------- organisation settings ----------


def _public(settings: dict) -> dict:
    """Settings as shown in the audit log (demo login passwords left out)."""
    return {k: v for k, v in (settings or {}).items() if k != "demo_logins"}


def save_settings(session: Session, *, actor: User, accounts: dict[str, dict], approval_limit: int,
                  security_deposit: int, report_time: str | None = None) -> Organization:
    _require_owner(actor)
    if approval_limit < 0 or security_deposit < 0:
        raise ValueError("Amounts can't be negative")
    if report_time is not None and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", report_time):
        raise ValueError("Choose a time for the daily report")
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
                    "security_deposit": security_deposit,
                    **({"report_time": report_time} if report_time is not None else {})}
    session.add(org)
    session.flush()
    audit.record(session, actor=actor, action="update", entity_type="settings", entity_id=org.id,
                 organization_id=org.id, before=before, after=_public(org.settings))
    return org
