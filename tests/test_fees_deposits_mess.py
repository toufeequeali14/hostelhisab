"""Fees paid/unpaid lists, hostel selector, security deposits, mess menu."""

from sqlmodel import select

from app.models import AuditLog, Hostel, MessMenu, Payment, PaymentKind, Role, Student, StudentStatus
from app.services import fees
from tests.conftest import first_user, login


def _hostels(session):
    return session.exec(select(Hostel).order_by(Hostel.id)).all()


def _link(st: Student) -> str:
    return f'href="/students/{st.id}"'


def _student(session, hostel_id) -> Student:
    return session.exec(select(Student).where(Student.hostel_id == hostel_id, Student.status == StudentStatus.active)
                        .order_by(Student.id)).first()


def _pending_deposit_student(session, hostel_id) -> Student:
    sts = session.exec(select(Student).where(Student.hostel_id == hostel_id,
                                             Student.status == StudentStatus.active)).all()
    paid = fees.deposits_paid(session, [s.id for s in sts])
    return next(s for s in sts if paid.get(s.id, 0) == 0)


# ---------- fees list + hostel selector ----------


def test_owner_fees_hostel_selector_filters_and_is_remembered(client, session):
    h1, h2 = _hostels(session)[:2]
    s1, s2 = _student(session, h1.id), _student(session, h2.id)
    login(client, first_user(session, Role.owner))

    page = client.get("/fees").text
    assert _link(s1) in page and _link(s2) in page  # all hostels by default

    page = client.get(f"/fees?h={h2.id}").text
    assert _link(s2) in page and _link(s1) not in page
    page = client.get("/fees").text  # remembered in the session
    assert _link(s2) in page and _link(s1) not in page
    dash = client.get("/owner").text  # dashboard follows the same selection
    assert f'href="/owner?h={h2.id}" aria-current="true"' in dash

    page = client.get("/fees?h=all").text
    assert _link(s1) in page and _link(s2) in page


def test_owner_cannot_select_foreign_hostel(client, session):
    login(client, first_user(session, Role.owner))
    assert client.get("/fees?h=99999").status_code == 403
    assert client.get("/fees?h=abc").status_code == 403


def test_manager_fees_only_own_hostel_even_with_h(client, session):
    h1, h2 = _hostels(session)[:2]
    login(client, first_user(session, Role.manager, h1.id))
    page = client.get(f"/fees?h={h2.id}").text
    assert _link(_student(session, h1.id)) in page
    assert _link(_student(session, h2.id)) not in page


def test_fees_status_filter(client, session):
    h1 = _hostels(session)[0]
    login(client, first_user(session, Role.owner))
    client.get(f"/fees?h={h1.id}")
    demo_unpaid = _student(session, h1.id)  # seed: first student of hostel 1 hasn't paid this month
    assert _link(demo_unpaid) in client.get("/fees?status=unpaid").text
    assert _link(demo_unpaid) not in client.get("/fees?status=paid").text


# ---------- security deposits ----------


def test_manager_collects_deposit_with_receipt_and_audit(client, session):
    h1 = _hostels(session)[0]
    st = _pending_deposit_student(session, h1.id)
    assert _link(st) in (login(client, first_user(session, Role.manager, h1.id))
                         .get("/deposits?status=pending").text)

    r = client.post(f"/students/{st.id}/deposit", data={"amount": st.security_deposit + 1, "method": "cash"})
    assert r.status_code == 400  # can't take more than the deposit

    r = client.post(f"/students/{st.id}/deposit", data={"amount": 3000, "method": "cash"}, follow_redirects=False)
    assert r.status_code == 303 and "/receipt" in r.headers["location"]
    receipt = client.get(r.headers["location"]).text
    assert "Security deposit receipt" in receipt and "wa.me/92" in receipt

    session.rollback()
    p = session.exec(select(Payment).where(Payment.student_id == st.id, Payment.kind == PaymentKind.deposit)).one()
    assert p.amount == 3000 and p.invoice_id is None and p.receipt_no.startswith("R-")
    assert session.exec(select(AuditLog).where(AuditLog.entity_type == "payment",
                                               AuditLog.entity_id == p.id)).first()
    assert _link(st) in client.get("/deposits?status=partial").text


def test_manager_cannot_collect_deposit_in_other_hostel(client, session):
    h1, h2 = _hostels(session)[:2]
    st = _pending_deposit_student(session, h2.id)
    login(client, first_user(session, Role.manager, h1.id))
    assert client.post(f"/students/{st.id}/deposit", data={"amount": 1000, "method": "cash"}).status_code == 403


def test_checkout_refund_is_deposit_actually_received(client, session):
    h1 = _hostels(session)[0]
    st = _pending_deposit_student(session, h1.id)
    login(client, first_user(session, Role.owner))
    page = client.get(f"/students/{st.id}/checkout").text
    assert "Refund to student" in page and "Rs 0" in page.split("Refund to student")[1][:300]


# ---------- mess menu ----------


def test_manager_edits_own_mess_menu_and_student_sees_it(client, session):
    h1, h2 = _hostels(session)[:2]
    login(client, first_user(session, Role.manager, h1.id))
    form = {f"m_{d}_{m}": "Paratha" for d in range(7) for m in ("breakfast", "lunch", "dinner")}
    form.update({f"m_{d}_dinner": "ZZ Mutton karahi" for d in range(7)})
    r = client.post(f"/hostels/{h1.id}/mess/edit", data=form, follow_redirects=False)
    assert r.status_code == 303
    assert "ZZ Mutton karahi" in client.get("/mess").text
    assert client.post(f"/hostels/{h2.id}/mess/edit", data=form).status_code == 403

    session.rollback()
    rows = session.exec(select(MessMenu).where(MessMenu.hostel_id == h1.id, MessMenu.meal == "dinner")).all()
    assert len(rows) == 7 and all(r.items == "ZZ Mutton karahi" for r in rows)
    assert session.exec(select(AuditLog).where(AuditLog.entity_type == "messmenu",
                                               AuditLog.hostel_id == h1.id)).first()
    # other hostel untouched
    assert not session.exec(select(MessMenu).where(MessMenu.hostel_id == h2.id,
                                                   MessMenu.items == "ZZ Mutton karahi")).first()

    client.cookies.clear()
    login(client, first_user(session, Role.student, h1.id))
    assert "ZZ Mutton karahi" in client.get("/student/mess").text
    assert "ZZ Mutton karahi" in client.get("/student").text  # "Aaj ka khana"
    assert client.get("/mess").status_code == 403  # staff page


def test_owner_can_copy_menu_to_all_hostels(client, session):
    hs = _hostels(session)
    login(client, first_user(session, Role.owner))
    form = {f"m_{d}_{m}": "ZZ Daal" for d in range(7) for m in ("breakfast", "lunch", "dinner")}
    form["all_hostels"] = "1"
    assert client.post(f"/hostels/{hs[0].id}/mess/edit", data=form, follow_redirects=False).status_code == 303
    session.rollback()
    for h in hs:
        assert len(session.exec(select(MessMenu).where(MessMenu.hostel_id == h.id,
                                                       MessMenu.items == "ZZ Daal")).all()) == 21


def test_owner_more_and_pages_render(client, session):
    login(client, first_user(session, Role.owner))
    for url in ("/owner/more", "/deposits", "/mess", "/fees?status=partial", "/owner?h=all"):
        assert client.get(url).status_code == 200, url
