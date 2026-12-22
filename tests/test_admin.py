"""Owner-only: managers (add / move / block / reset password) and settings."""

from sqlmodel import select

from app.models import AuditLog, Hostel, Organization, Role, User
from tests.conftest import first_user, login


def _hostels(session):
    return session.exec(select(Hostel).order_by(Hostel.id)).all()


def test_only_owner_can_open_or_add_managers(client, session):
    h1 = _hostels(session)[0]
    login(client, first_user(session, Role.manager, h1.id))
    assert client.get("/owner/managers").status_code == 403
    assert client.post("/owner/managers", data={"name": "X", "phone": "03219998887", "password": "secret1",
                                                "hostel_id": h1.id}).status_code == 403
    assert client.get("/owner/settings").status_code == 403
    client.cookies.clear()
    login(client, first_user(session, Role.student, h1.id))
    assert client.get("/owner/managers").status_code == 403
    session.rollback()
    assert not session.exec(select(User).where(User.phone == "923219998887")).first()


def test_owner_adds_manager_who_sees_only_his_hostel(client, session):
    h1, h2 = _hostels(session)[:2]
    login(client, first_user(session, Role.owner))
    assert client.post("/owner/managers", data={"name": "Bilal Ahmed", "phone": "0321-9998887",
                                                "password": "abc", "hostel_id": h2.id}).status_code == 400
    taken = first_user(session, Role.student, h1.id)
    r = client.post("/owner/managers", data={"name": "Bilal", "phone": taken.phone, "password": "secret1",
                                             "hostel_id": h2.id})
    assert r.status_code == 400 and "already used" in r.text
    client.post("/owner/managers", data={"name": "Bilal Ahmed", "phone": "0321-9998887", "password": "secret1",
                                         "hostel_id": h2.id})
    session.rollback()
    m = session.exec(select(User).where(User.phone == "923219998887")).one()
    assert m.role == Role.manager and m.hostel_id == h2.id
    log = session.exec(select(AuditLog).where(AuditLog.entity_type == "user", AuditLog.entity_id == m.id)).one()
    assert log.after["password_hash"] == "[redacted]"

    client.cookies.clear()
    r = client.post("/login", data={"phone": "03219998887", "password": "secret1"}, follow_redirects=False)
    assert r.status_code == 303
    assert client.get(f"/hostels/{h2.id}").status_code == 200
    assert client.get(f"/hostels/{h1.id}").status_code == 403


def test_owner_blocks_and_moves_manager(client, session):
    h1, h2 = _hostels(session)[:2]
    mgr = first_user(session, Role.manager, h1.id)
    login(client, mgr)
    assert client.get(f"/hostels/{h1.id}").status_code == 200

    owner = client.__class__(client.app)
    login(owner, first_user(session, Role.owner))
    owner.post(f"/owner/managers/{mgr.id}", data={"name": mgr.name, "hostel_id": h1.id})  # untick "active"
    assert client.get(f"/hostels/{h1.id}", follow_redirects=False).status_code in (303, 401, 403)  # kicked out

    owner.post(f"/owner/managers/{mgr.id}", data={"name": mgr.name, "hostel_id": h2.id, "active": "1",
                                                  "new_password": "newpass1"})
    session.rollback()
    m = session.get(User, mgr.id)
    assert m.is_active and m.hostel_id == h2.id
    # the owner can't be edited through this screen
    me = first_user(session, Role.owner)
    assert owner.post(f"/owner/managers/{me.id}", data={"name": "x", "hostel_id": h1.id}).status_code == 403


def test_owner_settings_update_accounts_and_limit(client, session):
    login(client, first_user(session, Role.owner))
    client.post("/owner/settings", data={"jazzcash_title": "Haji Saleem", "jazzcash_number": "0301-5550001",
                                         "easypaisa_number": "", "bank_title": "", "bank_number": "HBL PK12",
                                         "approval_limit": 8000, "security_deposit": 6000})
    session.rollback()
    org = session.exec(select(Organization)).first()
    assert [a["method"] for a in org.settings["payment_accounts"]] == ["jazzcash", "bank"]
    assert org.settings["approval_limit"] == 8000 and org.settings["security_deposit"] == 6000
    st = first_user(session, Role.student)
    client.cookies.clear()
    login(client, st)
    page = client.get("/student/pay").text
    assert "/student/pay/jazzcash" in page and "/student/pay/easypaisa" not in page
    assert "0301-5550001" in client.get("/student/pay/jazzcash").text
