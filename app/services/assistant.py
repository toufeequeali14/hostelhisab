"""Owner's assistant (P10). Questions in Roman Urdu, Urdu or English; every number comes from the database.

The model (Groq, OpenAI-compatible API) can only call the fixed READ-ONLY tools below. No SQL from the model.
Every answer lists the tools it used as its sources, each with a link to the matching screen.
Without a GROQ_API_KEY (or if Groq fails), a small keyword matcher answers the common questions instead.
"""

import json
import logging
import re
from datetime import timedelta

import httpx
from sqlmodel import Session, select

from app.config import get_settings
from app.i18n import get_lang, t
from app.models import (
    ApprovalStatus,
    ComplaintStatus,
    Expense,
    Hostel,
    MaintenanceTicket,
    Payment,
    PaymentComplaint,
    Room,
    Student,
    TicketStatus,
    User,
)
from app.services import cash, fees, metrics
from app.services.fees import pkr
from app.templating import PKT as PKT_TZ

log = logging.getLogger(__name__)
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
PERIODS = ["today", "yesterday", "this_month", "last_month"]


class Tools:
    """Read-only lookups, always limited to the owner's own organisation."""

    def __init__(self, session: Session, owner: User):
        self.s, self.owner = session, owner
        self.hostels = session.exec(select(Hostel).where(Hostel.organization_id == owner.organization_id)
                                    .order_by(Hostel.id)).all()
        self.sources: list[tuple[str, str]] = []

    # ---- helpers ----
    def _hostels(self, hostel: str | None) -> list[Hostel]:
        if not hostel or hostel.strip().lower() in ("all", "sab", "every", "*"):
            return self.hostels
        q = hostel.strip().lower()
        num = re.findall(r"\d+", q)
        if num:
            hit = [h for h in self.hostels if re.search(rf"(\D|^){num[0]}$", h.name.strip())]
            if hit:
                return hit
        hit = [h for h in self.hostels if q in h.name.lower()]
        return hit or self.hostels

    def _label(self, hs: list[Hostel]) -> str:
        return "All hostels" if len(hs) == len(self.hostels) else ", ".join(h.name for h in hs)

    def _qs(self, hs: list[Hostel]) -> str:
        return "" if len(hs) == len(self.hostels) else f"?h={hs[0].id}"

    def _period(self, period: str | None):
        today = fees.today_pkt()
        period = period if period in PERIODS else "today"
        if period in ("today", "yesterday"):
            day = today if period == "today" else today - timedelta(days=1)
            return period, *fees.pkt_day_bounds_utc(day), f"{day:%d %b %Y}"
        month = fees.current_month() if period == "this_month" else fees.shift_month(fees.current_month(), -1)
        return period, *fees.pkt_month_bounds_utc(month), fees.month_label(month)

    def _src(self, label: str, link: str) -> None:
        if (label, link) not in self.sources:
            self.sources.append((label, link))

    # ---- tools ----
    def dashboard_summary(self, hostel: str | None = None) -> dict:
        hs = self._hostels(hostel)
        figs = metrics.hostel_figures(self.s, [h.id for h in hs])
        tot = metrics.totals(figs)
        self._src(f"{self._label(hs)} · today · {tot['students']} students", "/owner" + self._qs(hs))
        return {"hostels": self._label(hs), "collected_today": tot["today_total"], "cash_today": tot["today_cash"],
                "online_today": tot["today_online"], "month": fees.month_label(fees.current_month()),
                "month_fees_received": tot["month_invoice_paid"], "month_fees_expected": tot["month_expected"],
                "month_pct": tot["month_pct"], "overdue_students": tot["defaulters"], "overdue_amount": tot["dues"],
                "students": tot["students"], "empty_beds": tot["empty_beds"], "deposits_held": tot["deposits"],
                "per_hostel": [{"hostel": h.name, "collected_today": figs[h.id]["today_total"],
                                "month_fees_received": figs[h.id]["month_invoice_paid"],
                                "month_pct": figs[h.id]["month_pct"], "overdue_students": figs[h.id]["defaulters"],
                                "empty_beds": figs[h.id]["empty_beds"]} for h in hs]}

    def list_defaulters(self, hostel: str | None = None, min_months: int = 1) -> dict:
        hs = self._hostels(hostel)
        dues = fees.dues_by_student(self.s, [h.id for h in hs], overdue_only=True)
        dues = {k: v for k, v in dues.items() if v["months"] >= (min_months or 1)}
        rows = self.s.exec(select(Student, Room, Hostel).join(Room, Room.id == Student.room_id, isouter=True)
                           .join(Hostel, Hostel.id == Student.hostel_id)
                           .where(Student.id.in_(list(dues)), Student.deleted_at.is_(None))).all()
        out = sorted(({"name": s.name, "room": r.number if r else None, "hostel": h.name,
                       "balance": dues[s.id]["balance"], "months": dues[s.id]["months"]} for s, r, h in rows),
                     key=lambda d: -d["balance"])
        self._src(f"{self._label(hs)} · overdue fees · {len(out)} students",
                  f"/hostels/{hs[0].id}/defaulters" if len(hs) == 1 else "/fees?status=unpaid&h=all")
        return {"hostels": self._label(hs), "count": len(out), "total": sum(d["balance"] for d in out),
                "students": out[:15], "more": max(len(out) - 15, 0)}

    def get_collection(self, hostel: str | None = None, period: str = "today") -> dict:
        hs = self._hostels(hostel)
        period, t0, t1, label = self._period(period)
        pays = self.s.exec(select(Payment).where(Payment.hostel_id.in_([h.id for h in hs]),
                                                 Payment.deleted_at.is_(None),
                                                 Payment.created_at >= t0, Payment.created_at < t1)).all()
        per = {h.id: {"hostel": h.name, "cash": 0, "online": 0} for h in hs}
        for p in pays:
            per[p.hostel_id]["cash" if p.method.value == "cash" else "online"] += p.amount
        rows = [d | {"total": d["cash"] + d["online"]} for d in per.values()]
        self._src(f"{self._label(hs)} · collection · {label}", "/report/daily" + self._qs(hs))
        return {"period": label, "hostels": rows, "total": sum(r["total"] for r in rows),
                "receipts": len(pays)}

    def get_expenses(self, hostel: str | None = None, period: str = "this_month") -> dict:
        hs = self._hostels(hostel)
        period, t0, t1, label = self._period(period)
        rows = self.s.exec(select(Expense).where(Expense.hostel_id.in_([h.id for h in hs]),
                                                 Expense.deleted_at.is_(None), Expense.created_at >= t0,
                                                 Expense.created_at < t1)).all()
        by_cat: dict[str, int] = {}
        pending = 0
        for e in rows:
            if e.approval_status == ApprovalStatus.pending:
                pending += e.amount
            elif e.approval_status != ApprovalStatus.rejected:
                by_cat[e.category.value] = by_cat.get(e.category.value, 0) + e.amount
        self._src(f"{self._label(hs)} · expenses · {label}", "/expenses" + self._qs(hs))
        return {"period": label, "hostels": self._label(hs), "total": sum(by_cat.values()), "by_category": by_cat,
                "waiting_approval": pending}

    def find_student(self, name_or_room: str) -> dict:
        q = (name_or_room or "").strip()
        ids = [h.id for h in self.hostels]
        stmt = (select(Student, Room, Hostel).join(Room, Room.id == Student.room_id, isouter=True)
                .join(Hostel, Hostel.id == Student.hostel_id)
                .where(Student.hostel_id.in_(ids), Student.deleted_at.is_(None)))
        stmt = stmt.where(Room.number == q) if q.isdigit() else stmt.where(Student.name.ilike(f"%{q}%"))
        rows = self.s.exec(stmt.limit(8)).all()
        out = [{"name": s.name, "father": s.father_name, "hostel": h.name, "room": r.number if r else None,
                "status": s.status.value, "monthly_fee": s.monthly_fee,
                "balance_due": fees.student_balance(self.s, s.id)} for s, r, h in rows]
        if len(rows) == 1:
            self._src(f"Student · {rows[0][0].name}", f"/students/{rows[0][0].id}")
        else:
            self._src(f"Students matching “{q}” · {len(out)}", "/fees?h=all")
        return {"query": q, "matches": out}

    def get_repairs(self, hostel: str | None = None, status: str = "open") -> dict:
        hs = self._hostels(hostel)
        stmt = select(MaintenanceTicket, Hostel).join(Hostel, Hostel.id == MaintenanceTicket.hostel_id).where(
            MaintenanceTicket.hostel_id.in_([h.id for h in hs]))
        if status != "all":
            stmt = stmt.where(MaintenanceTicket.status.in_(
                [TicketStatus.reported, TicketStatus.assigned, TicketStatus.in_progress]))
        rows = self.s.exec(stmt.order_by(MaintenanceTicket.created_at.desc()).limit(15)).all()
        self._src(f"{self._label(hs)} · repairs · {len(rows)}", "/repairs")
        return {"hostels": self._label(hs), "repairs": [
            {"hostel": h.name, "problem": t.description, "status": t.status.value,
             "cost": t.parts_cost + t.labour_cost, "approval": t.approval_status.value if t.approval_status else None}
            for t, h in rows]}

    def get_complaints(self) -> dict:
        rows = self.s.exec(select(PaymentComplaint, Student, Hostel)
                           .join(Student, Student.id == PaymentComplaint.student_id)
                           .join(Hostel, Hostel.id == PaymentComplaint.hostel_id)
                           .where(PaymentComplaint.organization_id == self.owner.organization_id,
                                  PaymentComplaint.status == ComplaintStatus.open)).all()
        self._src(f"Fee complaints · {len(rows)} open", "/owner/complaints")
        return {"open": [{"student": s.name, "hostel": h.name, "amount": c.amount_claimed,
                          "paid_on": c.date_paid.isoformat(), "paid_to": c.paid_to} for c, s, h in rows]}

    def get_cash_handover(self, hostel: str | None = None) -> dict:
        hs = self._hostels(hostel)
        rows = cash.recent(self.s, [h.id for h in hs])
        self._src(f"{self._label(hs)} · cash handover · last 7 days", "/cash" + self._qs(hs))
        return {"days": [{"day": r["day"].isoformat(), "hostel": r["hostel"].name, "expected": r["expected"],
                          "handed_over": r["handover"].handed_over if r["handover"] else None,
                          "short": max(r["handover"].short, 0) if r["handover"] else None,
                          "missing": r["missing"]} for r in rows if r["handover"] or r["expected"]]}

    def empty_beds(self, hostel: str | None = None) -> dict:
        hs = self._hostels(hostel)
        figs = metrics.hostel_figures(self.s, [h.id for h in hs])
        self._src(f"{self._label(hs)} · rooms", f"/hostels/{hs[0].id}/students" if len(hs) == 1 else "/owner")
        return {"hostels": [{"hostel": h.name, "beds": figs[h.id]["beds"], "students": figs[h.id]["students"],
                             "empty_beds": figs[h.id]["empty_beds"]} for h in hs],
                "total_empty": sum(f["empty_beds"] for f in figs.values())}

    def _days(self, period: str | None):
        today = fees.today_pkt()
        if period == "yesterday":
            d = today - timedelta(days=1)
            return d, d, f"{d:%d %b}", "today"
        if period == "this_week":
            return today - timedelta(days=6), today, "last 7 days", "week"
        if period == "this_month":
            return today.replace(day=1), today, fees.month_label(fees.current_month()), "month"
        return today, today, "today", "today"

    def get_work_log(self, hostel: str | None = None, period: str | None = "today", person: str | None = None) -> dict:
        """What the team logged (cleaning, repairs, other work), newest first."""
        from app.services import work

        hs = self._hostels(hostel)
        start, end, label, key = self._days(period)
        people = {u.id: u for u in self.s.exec(select(User).where(
            User.organization_id == self.owner.organization_id, User.role.in_(work.WRITERS)))}
        who = None
        if person:
            hit = [u for u in people.values() if person.strip().lower() in u.name.lower()]
            who = hit[0].id if hit else -1
        rows = work.entries(self.s, [h.id for h in hs], start, end, user_id=who)
        names = {h.id: h.name for h in hs}
        self._src(f"{self._label(hs)} · work log · {label} · {len(rows)} entries",
                  f"/work?period={key}" + (f"&h={hs[0].id}" if len(hs) == 1 and len(self.hostels) > 1 else ""))
        return {"period": label, "count": len(rows), "entries": [
            {"who": people[w.user_id].name if w.user_id in people else "?",
             "role": people[w.user_id].role.value if w.user_id in people else "?", "hostel": names[w.hostel_id],
             "area": w.area, "work": w.description, "photos": len(w.photos or []),
             "at": w.created_at.astimezone(PKT_TZ).strftime("%d %b %I:%M %p")} for w in rows[:25]],
            "more": max(len(rows) - 25, 0)}

    def staff_performance(self, hostel: str | None = None, period: str | None = "this_week") -> dict:
        """Per team member: work entries, photos, repair jobs done, hours on jobs, jobs still open."""
        from app.services import work

        hs = self._hostels(hostel)
        start, end, label, key = self._days(period)
        perf = work.performance(self.s, [h.id for h in hs], start, end)
        names = {h.id: h.name for h in hs}
        self._src(f"{self._label(hs)} · team · {label} · {len(perf)} people", f"/work?period={key}")
        return {"period": label, "people": [
            {"name": r["user"].name, "role": r["user"].role.value, "hostel": names.get(r["user"].hostel_id),
             "work_entries": r["entries"], "photos": r["photos"], "repair_jobs_done": r["jobs_done"],
             "hours_on_jobs": r["job_hours"], "open_jobs": r["open_jobs"],
             "sent_nothing": not r["entries"] and not r["jobs_done"]} for r in perf]}

    def where_is(self, thing: str) -> dict:
        """Where a screen or feature is in the app (for "where do I see ...?" questions)."""
        from app.services import guide

        topic = guide.find(self.owner, thing)
        if topic is None:
            return {"found": False}
        a = guide.answer(self.owner, topic)
        if a["href"]:
            self._src(t("Open screen"), a["href"])
        return {"found": True, "how": a["text"]}


_H = {"type": "string", "description": "Hostel name or number, e.g. 'Hostel 2'. Leave out for all hostels."}
_P = {"type": "string", "enum": PERIODS}
_WP = {"type": "string", "enum": ["today", "yesterday", "this_week", "this_month"]}
TOOL_SPECS = [
    ("dashboard_summary", "Today's collection, this month's fee progress, overdue totals, empty beds.", {"hostel": _H}),
    ("list_defaulters", "Students whose fee is overdue (unpaid past the due date), biggest first.",
     {"hostel": _H, "min_months": {"type": "integer", "description": "Only students overdue this many months"}}),
    ("get_collection", "Money received (cash and online) for a period, per hostel.", {"hostel": _H, "period": _P}),
    ("get_expenses", "Approved expenses by category for a period.", {"hostel": _H, "period": _P}),
    ("find_student", "Look up a student by name or room number.",
     {"name_or_room": {"type": "string"}}),
    ("get_repairs", "Repair jobs.", {"hostel": _H, "status": {"type": "string", "enum": ["open", "all"]}}),
    ("get_complaints", "Open complaints from students who say they paid but it is not recorded.", {}),
    ("get_cash_handover", "Daily cash handed over by managers vs expected, last 7 days.", {"hostel": _H}),
    ("empty_beds", "Beds, students and empty beds per hostel.", {"hostel": _H}),
    ("get_work_log", "Work the team logged (cleaning, washing, repairs, other jobs) with photos count.",
     {"hostel": _H, "period": _WP, "person": {"type": "string", "description": "Part of a team member's name"}}),
    ("staff_performance", "Per manager/staff/technician: work entries, photos, repair jobs done, hours, open jobs, "
     "and who sent nothing.", {"hostel": _H, "period": _WP}),
    ("where_is", "Where to find a screen or feature in this app (reports, approvals, team, settings, ...).",
     {"thing": {"type": "string", "description": "What the owner wants to find, in his words"}}),
]


def _schema():
    return [{"type": "function", "function": {
        "name": n, "description": d,
        "parameters": {"type": "object", "properties": p, "required": ["name_or_room"] if n == "find_student" else []}}}
        for n, d, p in TOOL_SPECS]


def _system(tools: Tools) -> str:
    return (
        "You are the assistant inside HostelHisab, a hostel management app. You talk to the OWNER.\n"
        f"Today is {fees.today_pkt():%A %d %B %Y} (Pakistan time). Hostels: "
        + ", ".join(h.name for h in tools.hostels) + ".\n"
        "Rules:\n"
        "- Every number, name or amount MUST come from a tool result. Never guess or invent. If no tool covers "
        "the question, say you can only answer about fees, collection, expenses, students, rooms, repairs, "
        "complaints, cash handover, and the team's work and performance.\n"
        "- If the owner asks where something is or how to do something in the app, call where_is and repeat "
        "its 'how' in your words.\n"
        + ("- The app is in Urdu mode: reply in Urdu script (اردو). Keep names and 'Rs 17,000' as they are.\n"
           if get_lang() == "ur"
           else "- Reply in the language and script of the question (English, Roman Urdu or Urdu).\n") +
        "- Be short: one or two sentences, or a short list of at most 8 lines. Money as 'Rs 17,000'.\n"
        "- 'Hostel 2' means the hostel whose name ends in 2.")


def _ask_groq(question: str, tools: Tools, history: list[dict]) -> str:
    key = get_settings().groq_api_key
    msgs = [{"role": "system", "content": _system(tools)}, *history[-6:], {"role": "user", "content": question}]
    with httpx.Client(timeout=25) as client:
        for _ in range(4):
            r = client.post(GROQ_URL, headers={"Authorization": f"Bearer {key}"}, json={
                "model": get_settings().groq_model, "messages": msgs, "tools": _schema(),
                "tool_choice": "auto", "temperature": 0})
            r.raise_for_status()
            msg = r.json()["choices"][0]["message"]
            calls = msg.get("tool_calls") or []
            if not calls:
                return (msg.get("content") or "").strip()
            msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls})
            for c in calls:
                name = c["function"]["name"]
                try:
                    args = json.loads(c["function"].get("arguments") or "{}") or {}
                    fn = getattr(tools, name) if name in {n for n, _, _ in TOOL_SPECS} else None
                    result = fn(**args) if fn else {"error": "unknown tool"}
                except Exception as e:  # bad arguments from the model: tell it, don't crash
                    result = {"error": str(e)[:200]}
                msgs.append({"role": "tool", "tool_call_id": c["id"], "content": json.dumps(result, default=str)})
    return "Sorry, I couldn't finish that. Please ask in a simpler way."


# ---------- fallback: keyword matcher for the common questions ----------

def _hostel_in(q: str) -> str | None:
    m = re.search(r"(?:hostel|ہاسٹل)\s*-?\s*(\d+|[۰-۹]+)", q)
    if not m:
        return None
    return "Hostel " + m.group(1).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))


def _ask_basic(question: str, tools: Tools) -> str:
    q = question.lower()
    h = _hostel_in(q)
    has = lambda *words: any(w in q for w in words)  # noqa: E731
    if has("handover", "hand over", "short", "kam diya", "cash kam", "kam cash", "jama nahi", "manager ne cash",
           "حوالے", "کم دیا"):
        d = [x for x in tools.get_cash_handover(h)["days"] if x["missing"] or x["short"]]
        return t("All cash was handed over in full this week.") if not d else "\n".join(
            f"• {x['day']} {x['hostel']}: " + (t("not handed over") if x["missing"]
                                               else t("{amount} short", amount=pkr(x["short"]))) for x in d)
    if has("perform", "kaam", "work", "safai", "clean", "sweeper", "staff", "technician", "کام", "صفائی",
           "کارکردگی", "سٹاف"):
        week = has("week", "hafte", "hafta", "ہفت")
        d = tools.staff_performance(h, "this_week" if week else "today")
        lazy = [x["name"] for x in d["people"] if x["sent_nothing"]]
        lines = [t("Team work {period}:", period=t(d["period"]))]
        lines += [f"• {x['name']}: " + t("{n} entries", n=x["work_entries"])
                  + (", " + t("{n} jobs done", n=x["repair_jobs_done"]) if x["repair_jobs_done"] else "")
                  for x in d["people"] if not x["sent_nothing"]][:8]
        if lazy:
            lines.append(t("Sent nothing: {names}", names=", ".join(lazy)))
        return "\n".join(lines)
    if has("complaint", "shikayat", "شکایت"):
        d = tools.get_complaints()["open"]
        return t("{n} open fee complaints.", n=len(d)) + "".join(f"\n• {c['student']}, {pkr(c['amount'])}" for c in d)
    if has("bed", "khali", "خالی", "بستر", "room", "کمرے"):
        d = tools.empty_beds(h)
        return t("{n} empty beds.", n=d["total_empty"]) + "".join(
            f"\n• {x['hostel']}: {x['empty_beds']}" for x in d["hostels"])
    if has("repair", "marammat", "kharab", "مرمت", "خراب"):
        d = tools.get_repairs(h)["repairs"]
        return t("{n} open repairs.", n=len(d)) + "".join(f"\n• {r['hostel']}: {r['problem']}" for r in d[:8])
    if has("kharcha", "expense", "kharch", "خرچ"):
        d = tools.get_expenses(h, "this_month")
        return t("Expenses in {period}: {amount}.", period=d["period"], amount=pkr(d["total"]))
    if has("kam", "least", "lowest", "sab se", "سب سے کم") and has("collection", "کلیکشن", "وصولی"):
        d = tools.dashboard_summary()["per_hostel"]
        low = min(d, key=lambda x: x["month_pct"])
        return t("{hostel} has the lowest collection this month: {amount} ({pct}%).",
                 hostel=low["hostel"], amount=pkr(low["month_fees_received"]), pct=low["month_pct"])
    if has("due", "baqi", "باقی", "defaulter", "kis ka fee", "unpaid", "فیس"):
        d = tools.list_defaulters(h)
        lines = [t("{n} students are overdue in {hostels}, {amount} in total.",
                   n=d["count"], hostels=d["hostels"], amount=pkr(d["total"]))]
        lines += [f"• {s['name']} ({t('Room')} {s['room']}): {pkr(s['balance'])}" for s in d["students"][:8]]
        return "\n".join(lines)
    if has("aaj", "today", "cash", "collection", "kitna", "آج", "کیش", "کتنا"):
        d = tools.get_collection(h, "today")
        return t("{amount} received today ({n} receipts).", amount=pkr(d["total"]), n=d["receipts"]) + "".join(
            "\n• " + t("{hostel}: cash {cash}, online {online}", hostel=x["hostel"], cash=pkr(x["cash"]),
                         online=pkr(x["online"])) for x in d["hostels"])
    return t("I can answer about fees due, today's collection, expenses, empty beds, repairs, complaints, "
             "cash handover and the team's work. Try: \"Who has fees due in Hostel 2?\"")


def ask(session: Session, owner: User, question: str, history: list[dict] | None = None) -> dict:
    tools = Tools(session, owner)
    engine = "basic"
    text = ""
    if get_settings().groq_api_key:
        try:
            text, engine = _ask_groq(question, tools, history or []), "groq"
        except Exception as e:  # network, quota, bad response: fall back, never show a stack trace
            log.warning("Groq failed, using basic answers: %s", e)
            tools.sources.clear()
    if not text:
        text = _ask_basic(question, tools)
    return {"text": text, "sources": tools.sources, "engine": engine}
