"""The owner's daily WhatsApp report: today's money, cash handed over, the team's work, what waits for him.

The owner picks the time in Settings (default 10 pm). A background loop (main.py) calls ``send_due`` every
minute; at the chosen time it builds the report and hands it to ``notifications.send_whatsapp``. Until the
WhatsApp Business API is connected that returns False, so the report is marked "ready" and the owner sends
it with one tap (wa.me link to his own number) from the report screen.
"""

import re
from datetime import date, datetime

from sqlmodel import Session, select

from app.i18n import t
from app.models import Hostel, Organization
from app.services import cash, metrics, work
from app.services.fees import pkr
from app.services.notifications import send_whatsapp

DEFAULT_TIME = "22:00"


def report_time(org: Organization) -> str:
    """The owner's chosen time, 'HH:MM' (24 h, Pakistan time)."""
    v = (org.settings or {}).get("report_time") or DEFAULT_TIME
    return v if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v) else DEFAULT_TIME


def time_label(hhmm: str) -> str:
    """'20:00' -> '8:00 pm'."""
    h, m = (int(x) for x in hhmm.split(":"))
    return t("{t} am", t=f"{h % 12 or 12}:{m:02d}") if h < 12 else t("{t} pm", t=f"{h % 12 or 12}:{m:02d}")


# Kept for older callers / templates.
SEND_AT = time_label(DEFAULT_TIME)


def build(session: Session, org: Organization, day: date, base_url: str = "") -> dict:
    from app.routers.reports import day_figures

    hostels = session.exec(select(Hostel).where(Hostel.organization_id == org.id).order_by(Hostel.id)).all()
    ids = [h.id for h in hostels]
    figs = day_figures(session, ids, day)
    handovers = {(r["hostel"].id): r for r in cash.recent(session, ids, days=1)} if day == cash.today_pkt() else {}
    totals = metrics.totals(metrics.hostel_figures(session, ids))
    waiting = metrics.pending_approvals_count(session, org.id)
    complaints = metrics.open_complaints_count(session, org.id)

    per_hostel = []
    for h in hostels:
        f, r = figs[h.id], handovers.get(h.id)
        ho = r["handover"] if r else None
        if ho is None:
            cash_line = "cash not handed over yet" if f["net_cash"] > 0 else "no cash today"
        elif ho.short > 0:
            cash_line = f"cash {pkr(ho.short)} SHORT"
        else:
            cash_line = "cash handed over"
        per_hostel.append({"hostel": h, "collected": f["total_in"], "expenses": f["expenses"],
                           "cash_line": cash_line, "alarm": "SHORT" in cash_line or "not handed" in cash_line})

    team = work.by_hostel(session, ids, day)
    for p in per_hostel:
        w = team.get(p["hostel"].id, {"entries": 0, "jobs_done": 0, "silent": []})
        p["work"] = w

    total_in = sum(f["total_in"] for f in figs.values())
    cash_in = sum(f["cash_in"] for f in figs.values())
    lines = [f"*{org.name} · {day:%a %d %b}*", "",
             f"Collected: {pkr(total_in)} (cash {pkr(cash_in)}, online {pkr(total_in - cash_in)})",
             f"Expenses: {pkr(sum(f['expenses'] for f in figs.values()))}", ""]
    lines += [f"{p['hostel'].name}: {pkr(p['collected'])}, {p['cash_line']}" for p in per_hostel]
    lines += ["", "*Work*"]
    for p in per_hostel:
        w = p["work"]
        line = f"{p['hostel'].name}: {w['entries']} work {'entry' if w['entries'] == 1 else 'entries'}"
        if w["jobs_done"]:
            line += f", {w['jobs_done']} repair jobs done"
        if w["silent"]:
            line += f". Sent nothing: {', '.join(w['silent'])}"
        lines.append(line)
    lines += [""]
    if waiting or complaints:
        lines.append(f"Waiting for you: {waiting} approvals" + (f", {complaints} fee complaints" if complaints else ""))
    lines.append(f"Overdue: {totals['defaulters']} students, {pkr(totals['dues'])}")
    if base_url:
        lines += ["", f"{base_url.rstrip('/')}/owner"]
    return {"text": "\n".join(lines), "per_hostel": per_hostel, "total_in": total_in, "cash_in": cash_in,
            "waiting": waiting, "complaints": complaints, "totals": totals}


def send_due(session: Session, now: datetime, base_url: str = "") -> list[int]:
    """Build and send today's report for every organisation whose time has come and that hasn't had it yet.

    ``now`` is Pakistan time. Returns the ids of organisations handled. Records the outcome in the org
    settings (report_last_day / report_last_status: "sent" or "ready" when WhatsApp isn't connected).
    """
    done = []
    today = now.date()
    for org in session.exec(select(Organization)).all():
        st = org.settings or {}
        if st.get("report_last_day") == today.isoformat() or now.strftime("%H:%M") < report_time(org):
            continue
        text = build(session, org, today, base_url=base_url)["text"]
        sent = bool(org.owner_phone) and send_whatsapp(org.owner_phone, text)
        org.settings = {**st, "report_last_day": today.isoformat(), "report_last_status": "sent" if sent else "ready",
                        "report_last_at": now.strftime("%H:%M")}
        session.add(org)
        done.append(org.id)
    session.commit()
    return done
