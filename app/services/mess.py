"""Weekly mess menu per hostel (menu only; mess cost is inside the monthly fee)."""

from sqlmodel import Session, select

from app.models import Hostel, Meal, MessMenu, User, utcnow
from app.services import audit
from app.services.fees import today_pkt

DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
MEALS = [Meal.breakfast, Meal.lunch, Meal.dinner]
MEAL_LABELS = {Meal.breakfast: "Breakfast", Meal.lunch: "Lunch", Meal.dinner: "Dinner"}
MEAL_TIMES = {Meal.breakfast: "7:00 - 9:00 AM", Meal.lunch: "1:00 - 3:00 PM", Meal.dinner: "8:00 - 10:00 PM"}
MAX_ITEMS_LEN = 120


def week_menu(session: Session, hostel_id: int) -> dict[tuple[int, str], str]:
    """(weekday, meal) -> items, for all 21 slots ('' when not set)."""
    rows = session.exec(select(MessMenu).where(MessMenu.hostel_id == hostel_id)).all()
    menu = {(d, m.value): "" for d in range(7) for m in MEALS}
    for r in rows:
        menu[(r.weekday, Meal(r.meal).value)] = r.items
    return menu


def today_menu(session: Session, hostel_id: int) -> dict[str, str]:
    wd = today_pkt().weekday()
    menu = week_menu(session, hostel_id)
    return {m.value: menu[(wd, m.value)] for m in MEALS}


def save_menu(session: Session, *, actor: User, hostel: Hostel, items: dict[tuple[int, str], str]) -> int:
    """Upsert the given slots; audits only the cells that changed. Returns how many changed."""
    existing = {(r.weekday, Meal(r.meal).value): r
                for r in session.exec(select(MessMenu).where(MessMenu.hostel_id == hostel.id))}
    before, after = {}, {}
    for (d, meal), text in items.items():
        text = " ".join((text or "").split())[:MAX_ITEMS_LEN]
        row = existing.get((d, meal))
        old = row.items if row else ""
        if text == old:
            continue
        key = f"{DAYS[d][:3]} {meal}"
        before[key], after[key] = old, text
        if row is None:
            row = MessMenu(organization_id=hostel.organization_id, hostel_id=hostel.id, weekday=d, meal=Meal(meal))
        row.items, row.updated_by, row.updated_at = text, actor.id, utcnow()
        session.add(row)
    if after:
        audit.record(session, actor=actor, action="update", entity_type="messmenu", hostel_id=hostel.id,
                     organization_id=hostel.organization_id, before=before, after=after)
    return len(after)
