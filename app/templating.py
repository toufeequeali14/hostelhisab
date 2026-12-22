from datetime import UTC, datetime, timedelta, timezone

from fastapi import Request
from fastapi.templating import Jinja2Templates

from app.config import BASE_DIR, get_settings
from app.i18n import get_lang, is_rtl, localize_date, t
from app.services.audit import mask_cnic

PKT = timezone(timedelta(hours=5), "PKT")

templates = Jinja2Templates(directory=BASE_DIR / "app" / "templates")


def pkr(amount: int | None) -> str:
    """South-Asian digit grouping: 13600000 -> 'Rs 1,36,00,000'."""
    n = int(amount or 0)
    sign = "-" if n < 0 else ""
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        s = ",".join(groups) + "," + tail
    return f"{sign}Rs {s}"  # non-breaking: never wrap "Rs" from the number


def pkr_short(amount: int | None) -> str:
    """Compact for big tiles: 1.36 Cr, 4.5 Lac, 17,000."""
    n = int(amount or 0)
    if abs(n) >= 1_00_00_000:
        return f"{n / 1_00_00_000:.2f} Cr"
    if abs(n) >= 1_00_000:
        return f"{n / 1_00_000:.1f} Lac"
    return pkr(n).replace("Rs ", "")


def to_pkt(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(PKT)


def fmt_dt(dt: datetime | None, fmt: str = "%d %b %Y, %I:%M %p") -> str:
    local = to_pkt(dt)
    return localize_date(local.strftime(fmt)) if local else ""


templates.env.filters["pkr"] = pkr
templates.env.filters["pkr_short"] = pkr_short
templates.env.filters["mask_cnic"] = mask_cnic
templates.env.filters["dt"] = fmt_dt
templates.env.globals["app_name"] = get_settings().app_name
templates.env.globals["_"] = t
templates.env.filters["localdate"] = localize_date
templates.env.filters["tr"] = lambda s: localize_date(t(s)) if isinstance(s, str) else s
templates.env.globals["lang"] = get_lang
templates.env.globals["rtl"] = is_rtl


def _can(user, perm: str) -> bool:
    from app.auth import can

    return can(user, perm)


templates.env.globals["can"] = _can


def _help_suggestions(user) -> list[str]:
    from app.services import guide

    return guide.suggestions(user)


templates.env.globals["help_suggestions"] = _help_suggestions


def _nav_badges(user) -> dict:
    """Counts shown on the owner's bottom nav (complaints / approvals)."""
    from sqlmodel import Session

    from app.db import engine
    from app.models import Role
    from app.services.metrics import open_complaints_count, pending_approvals_count

    if user is None or user.role != Role.owner:
        return {}
    with Session(engine) as s:
        return {"complaints": open_complaints_count(s, user.organization_id),
                "approvals": pending_approvals_count(s, user.organization_id)}


# What the people who pay are called, by business type. Same account type (Role.student) underneath.
TERMS: dict[str, dict[str, str]] = {
    "gym": {"student": "member", "students": "members", "Student": "Member", "Students": "Members"},
    "rental": {"student": "tenant", "students": "tenants", "Student": "Tenant", "Students": "Tenants"},
}
_BUSINESS: dict[int, str] = {}


def business_type(org_id: int | None) -> str:
    if org_id is None:
        return "hostel"
    if org_id not in _BUSINESS:
        from sqlmodel import Session

        from app.db import engine
        from app.models import Organization

        with Session(engine) as s:
            org = s.get(Organization, org_id)
            _BUSINESS[org_id] = org.business_type.value if org else "hostel"
    return _BUSINESS[org_id]


def term(word: str, org_id: int | None = None) -> str:
    """'Student' -> 'Member' for a gym, 'Tenant' for rentals; hostels, schools and academies keep 'Student'."""
    return TERMS.get(business_type(org_id), {}).get(word, word)


def render(request: Request, name: str, context: dict | None = None, status_code: int = 200):
    from app.services.flash import pop_flashes

    user = getattr(request.state, "user", None)
    org_id = user.organization_id if user else None
    ctx = {"user": user, "flashes": pop_flashes(request), "badges": _nav_badges(user),
           "term": lambda word: term(word, org_id)}
    ctx.update(context or {})
    return templates.TemplateResponse(request, name, ctx, status_code=status_code)


def month_label(month: str) -> str:
    return localize_date(datetime.strptime(month, "%Y-%m").strftime("%b %Y"))


def time_ago(dt: datetime | None) -> str:
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    secs = int((datetime.now(UTC) - dt).total_seconds())
    if secs < 60:
        return t("just now")
    if secs < 3600:
        return t("{n} min ago", n=secs // 60)
    if secs < 86400:
        return t("{n} hr ago", n=secs // 3600)
    days = secs // 86400
    return t("yesterday") if days == 1 else t("{n} days ago", n=days)


def hostel_short(name: str) -> str:
    """'IBH Boys Hostel-1' -> 'Hostel-1'; names without a number stay whole."""
    last = (name or "").split()[-1] if name else ""
    return last if any(c.isdigit() for c in last) else name


templates.env.filters["month"] = month_label
templates.env.filters["hshort"] = hostel_short
templates.env.filters["ago"] = time_ago
