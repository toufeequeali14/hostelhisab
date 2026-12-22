"""Help chat on every screen: "where is X?" for every role, plus live answers (owner: data; student: own fee)."""

from fastapi import APIRouter, Depends, Form, Request
from sqlmodel import Session, select

from app.auth import get_optional_user
from app.db import get_session
from app.i18n import t
from app.models import Role, Student, User
from app.services import fees, guide
from app.services.fees import pkr
from app.templating import render

router = APIRouter()

FEE_WORDS = ("owe", "how much", "my fee", "fee status", "balance", "due", "kitni", "baqi", "باقی", "کتنی",
             "میری فیس")


def _student_fee(session: Session, user: User) -> dict | None:
    st = session.exec(select(Student).where(Student.user_id == user.id, Student.deleted_at.is_(None))).first()
    if st is None:
        return None
    open_invs = [i for i in fees.student_invoices(session, st.id) if i["balance"] > 0]
    if not open_invs:
        return {"text": t("Your fee is fully paid. Nothing is due."), "href": "/student#history",
                "label": t("View receipts")}
    total = sum(i["balance"] for i in open_invs)
    months = ", ".join(i["label"] for i in reversed(open_invs))
    return {"text": t("You owe {amount} ({months}). Tap Pay now to pay online.", amount=pkr(total), months=months),
            "href": "/student/pay", "label": t("Pay now")}


def reply(session: Session, user: User, q: str, history: list[dict]) -> dict:
    topic = guide.find(user, q)
    if topic and (guide.wants_directions(q) or user.role != Role.owner):
        return guide.answer(user, topic)
    if user.role == Role.owner:
        from app.services import assistant

        a = assistant.ask(session, user, q, history)
        if topic and a["engine"] == "basic" and not a["sources"]:
            return guide.answer(user, topic)  # the data matcher didn't know it: show where it is instead
        first = a["sources"][0] if a["sources"] else None
        return {"text": a["text"], "href": first[1] if first else None, "label": first[0] if first else None,
                "sources": a["sources"]}
    if user.role == Role.student and any(w in q.lower() for w in FEE_WORDS):
        fee = _student_fee(session, user)
        if fee:
            return fee
    return {"text": guide.generic(user), "href": None, "label": None}


@router.post("/help/ask")
def help_ask(request: Request, q: str = Form(...), user: User | None = Depends(get_optional_user),
             session: Session = Depends(get_session)):
    q = q.strip()[:300]
    history = request.session.get("help_chat", [])
    if user is None:  # sign-in screen: only sign-in help, nothing about anyone's data
        ans = guide.signed_out(q)
    else:
        ans = reply(session, user, q, history) if q else {"text": guide.generic(user), "href": None, "label": None}
    request.session["help_chat"] = (history + [{"role": "user", "content": q},
                                               {"role": "assistant", "content": ans["text"]}])[-8:]
    return render(request, "_help_answer.html", {"q": q, "a": ans})
