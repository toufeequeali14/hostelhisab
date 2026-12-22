"""Password hashing, session login and role guards.

Access rules are enforced here and in app/scoping.py on every request,
never only by hiding buttons in templates.
"""

from collections.abc import Callable

import bcrypt
from fastapi import Depends, Request
from sqlmodel import Session

from app.db import get_session
from app.models import Role, User

SESSION_KEY = "uid"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), password_hash.encode())
    except ValueError:
        return False


class NotAuthenticated(Exception):
    """Handled in main.py -> redirect to /login."""


class Forbidden(Exception):
    """Handled in main.py -> 403 page."""


def login_user(request: Request, user: User) -> None:
    request.session.clear()
    request.session[SESSION_KEY] = user.id


def logout_user(request: Request) -> None:
    request.session.clear()


def get_optional_user(request: Request, session: Session = Depends(get_session)) -> User | None:
    uid = request.session.get(SESSION_KEY)
    if not uid:
        return None
    user = session.get(User, uid)
    if user is None or not user.is_active:
        request.session.clear()
        return None
    request.state.user = user  # available to templates via render()
    return user


def get_current_user(user: User | None = Depends(get_optional_user)) -> User:
    if user is None:
        raise NotAuthenticated()
    return user


def require_role(*roles: Role) -> Callable[..., User]:
    def dep(user: User = Depends(get_current_user)) -> User:
        if user.role not in roles:
            raise Forbidden()
        return user

    return dep


require_owner = require_role(Role.owner)
require_manager = require_role(Role.manager)
require_boss = require_role(Role.owner, Role.manager)  # hostel money overview: owner and managers only
require_team = require_role(Role.owner, Role.manager, Role.staff, Role.technician)  # everyone but students
require_student = require_role(Role.student)

# What the owner can allow a staff member to do. Managers (and the owner) can do all of it.
PERMISSIONS: dict[str, str] = {
    "fees": "Record fees and deposits",
    "students": "Add and check out students",
    "expenses": "Log expenses",
    "repairs": "Manage repairs",
    "cash": "Hand over the day's cash",
    "mess": "Edit the mess menu",
    "notices": "Post notices and rules",
    "reports": "See reports",
}


def can(user: User | None, perm: str) -> bool:
    if user is None or not user.is_active:
        return False
    if user.role in (Role.owner, Role.manager):
        return True
    return user.role == Role.staff and perm in (user.permissions or [])


def require_perm(*perms: str) -> Callable[..., User]:
    """Owner, managers, and staff who were given at least one of ``perms``."""
    def dep(user: User = Depends(get_current_user)) -> User:
        if not any(can(user, p) for p in perms):
            raise Forbidden()
        return user

    return dep


def home_path(user: User) -> str:
    return {Role.owner: "/owner", Role.manager: "/manager", Role.staff: "/team", Role.technician: "/team",
            Role.student: "/student"}[user.role]
