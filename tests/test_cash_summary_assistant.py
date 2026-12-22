"""Cash handover, the owner's night summary, and the assistant (basic engine; Groq is not called in tests)."""

from datetime import timedelta

import pytest
from sqlmodel import select

from app.config import get_settings
from app.models import CashHandover, HandoverStatus, Hostel, Payment, PaymentMethod, Role, Student
from app.services import cash, fees
from tests.conftest import first_user, login


@pytest.fixture(autouse=True)
def no_groq(monkeypatch):
    monkeypatch.setattr(get_settings(), "groq_api_key", "")


def _cash_today(session, hostel, amount=4000):
    st = session.exec(select(Student).where(Student.hostel_id == hostel.id)).first()
    mgr = first_user(session, Role.manager, hostel.id)
    session.add(Payment(organization_id=hostel.organization_id, hostel_id=hostel.id, student_id=st.id,
                        amount=amount, method=PaymentMethod.cash, received_by_user_id=mgr.id,
                        receipt_no=f"T-{hostel.id}-{amount}"))
    session.commit()
    return mgr


def test_manager_hands_over_owner_counts_short(client, session):
    h = session.exec(select(Hostel).order_by(Hostel.id)).first()
    mgr = _cash_today(session, h)
    today = fees.today_pkt()
    expected = cash.expected_by_hostel(session, [h.id], today)[h.id]
    assert expected >= 4000

    login(client, mgr)
    assert "Cash to hand over" in client.get("/cash").text
    r = client.post("/cash", data={"day": today.isoformat(), "amount": expected, "note": ""}, follow_redirects=False)
    assert r.status_code == 303
    session.expire_all()
    ho = session.exec(select(CashHandover).where(CashHandover.hostel_id == h.id, CashHandover.day == today)).one()
    assert ho.expected == expected and ho.status == HandoverStatus.pending
    # once saved, the manager can't hand over the same day again (no edits)
    client.post("/cash", data={"day": today.isoformat(), "amount": 1, "note": ""})
    session.expire_all()
    assert session.get(CashHandover, ho.id).handed_over == expected
    # a manager can't confirm cash
    assert client.post(f"/cash/{ho.id}/receive", data={"amount": expected}).status_code == 403

    client.cookies.clear()
    login(client, first_user(session, Role.owner))
    client.post(f"/cash/{ho.id}/receive", data={"amount": expected - 500})
    session.expire_all()
    ho = session.get(CashHandover, ho.id)
    assert ho.status == HandoverStatus.received and ho.short == 500
    assert "things need attention" in client.get("/owner").text or "thing needs attention" in client.get("/owner").text
    assert "Cash short" in client.get("/owner/attention").text


def test_other_hostels_manager_cannot_hand_over_for_you(session):
    h1, h2 = session.exec(select(Hostel).order_by(Hostel.id)).all()[:2]
    mgr2 = first_user(session, Role.manager, h2.id)
    with pytest.raises(PermissionError):
        cash.submit(session, user=mgr2, hostel_id=h1.id, day=fees.today_pkt(), amount=1)
    with pytest.raises(ValueError):
        cash.submit(session, user=mgr2, hostel_id=h2.id, day=fees.today_pkt() + timedelta(days=1), amount=1)


def test_seeded_week_shows_missing_and_short(session):
    ids = [h.id for h in session.exec(select(Hostel))]
    att = cash.attention(session, ids)
    assert att["short"] >= 3000 or att["missing"] >= 1


def test_night_summary_owner_only(client, session):
    login(client, first_user(session, Role.manager))
    assert client.get("/owner/summary").status_code == 403
    client.cookies.clear()
    login(client, first_user(session, Role.owner))
    page = client.get("/owner/summary").text
    assert "Send to my WhatsApp" in page and "https://wa.me/" in page and "Collected" in page


def test_assistant_answers_from_records(client, session):
    login(client, first_user(session, Role.owner))
    assert client.get("/owner/assistant").status_code == 200
    r = client.post("/owner/assistant", data={"q": "Hostel 2 me kis ka fee due hai?"})
    assert r.status_code == 200 and "students are overdue in" in r.text and "overdue fees" in r.text  # answer + source
    r = client.post("/owner/assistant", data={"q": "Kitne beds khali hain?"})
    assert "empty beds" in r.text


def test_assistant_owner_only(client, session):
    login(client, first_user(session, Role.manager))
    assert client.post("/owner/assistant", data={"q": "Aaj kitna cash aaya?"}).status_code == 403
    client.cookies.clear()
    login(client, first_user(session, Role.student))
    assert client.get("/owner/assistant").status_code == 403


def test_reports_page(client, session):
    login(client, first_user(session, Role.owner))
    r = client.get("/reports?period=today")
    assert r.status_code == 200 and "Left after expenses" in r.text and "Overdue" in r.text
    assert client.get("/reports").status_code == 200
