"""Owner home in the design's order, the per-role menu, and the help chat on every screen."""

from sqlmodel import select

from app.models import Hostel, Role
from tests.conftest import first_user, login


def test_owner_home_order(client, session):
    login(client, first_user(session, Role.owner))
    page = client.get("/owner?h=all").text
    order = ["All hostels", "Collected today", "Students paid", "Remaining", "Add student", "Record payment",
             "Add expense", "need", "Empty beds", "Open repairs"]
    pos = [page.find(x) for x in order]
    assert all(p > 0 for p in pos), dict(zip(order, pos, strict=True))
    assert pos == sorted(pos)
    assert 'href="/more"' in page and 'id="help-card"' in page


def test_attention_screen_groups_money_first(client, session):
    login(client, first_user(session, Role.owner))
    page = client.get("/owner/attention").text
    assert page.find("Cash and fees") < page.find("Waiting on you")
    assert "Approvals" in page
    login(client, first_user(session, Role.manager))
    assert client.get("/owner/attention").status_code == 403


def test_menu_is_built_per_role(client, session):
    login(client, first_user(session, Role.owner))
    page = client.get("/more").text
    for item in ("Payment history", "Expense history", "Activity log", "Team", "Settings", "Sign out"):
        assert item in page
    login(client, first_user(session, Role.manager))
    page = client.get("/more").text
    assert "Payment history" in page and "Activity log" not in page and "/owner/team" not in page
    login(client, first_user(session, Role.student))
    page = client.get("/more").text
    assert "Pay fee" in page and "Payment history" not in page and "/owner" not in page
    assert client.get("/payments").status_code == 403


def test_students_tab_and_add_student(client, session):
    h1, h2 = session.exec(select(Hostel).order_by(Hostel.id)).all()[:2]
    login(client, first_user(session, Role.owner))
    r = client.get(f"/students?h={h2.id}", follow_redirects=False)
    assert r.headers["location"] == f"/hostels/{h2.id}/students"
    client.get("/owner?h=all")
    assert "Which hostel" in client.get("/students/new").text
    r = client.get(f"/students/new?h={h1.id}", follow_redirects=False)
    assert r.headers["location"] == f"/hostels/{h1.id}/students/new"
    assert client.get("/payments").status_code == 200


def test_help_tells_each_role_where_things_are(client, session):
    login(client, first_user(session, Role.owner))
    r = client.post("/help/ask", data={"q": "Where do I see reports?"}).text
    assert "Tap Reports at the bottom" in r and 'href="/reports"' in r
    r = client.post("/help/ask", data={"q": "How do I add a manager?"}).text
    assert "Team" in r and 'href="/owner/team"' in r
    r = client.post("/help/ask", data={"q": "How much cash came in today?"}).text
    assert "received today" in r  # a data answer, not directions

    login(client, first_user(session, Role.manager))
    r = client.post("/help/ask", data={"q": "where do I add the team manager settings"}).text
    assert "/owner/team" not in r and "/owner/settings" not in r
    r = client.post("/help/ask", data={"q": "How do I record a payment?"}).text
    assert "Payments at the bottom" in r

    login(client, first_user(session, Role.student))
    r = client.post("/help/ask", data={"q": "How do I pay my fee?"}).text
    assert "Pay now" in r and 'href="/student/pay"' in r
    r = client.post("/help/ask", data={"q": "How much do I owe?"}).text
    assert "You owe" in r or "fully paid" in r
    r = client.post("/help/ask", data={"q": "where is the team audit log"}).text
    assert "/owner" not in r


def test_help_answers_in_urdu(client, session):
    login(client, first_user(session, Role.owner))
    client.get("/lang/ur")
    r = client.post("/help/ask", data={"q": "رپورٹ کہاں ہے"}).text
    assert "رپورٹس دبائیں" in r


def test_manager_home_order(client, session):
    login(client, first_user(session, Role.manager))
    page = client.get("/manager").text
    order = ["Collected today", "Students paid", "Remaining", "Record payment", "Add student", "Add expense",
             "To do", "Empty beds", "Open repairs", "s payments"]
    pos = [page.find(x) for x in order]
    assert all(p > 0 for p in pos), dict(zip(order, pos, strict=True))
    assert pos == sorted(pos)
    assert "/owner/attention" not in page and "Fee not recorded" not in page  # complaints stay owner-only


def test_help_on_sign_in_screen_reveals_nothing(client):
    client.cookies.clear()
    assert 'help-card' not in client.get("/login").text  # no chat on the sign-in screen
    r = client.post("/help/ask", data={"q": "I forgot my password"}).text
    assert "new password" in r
    r = client.post("/help/ask", data={"q": "how much cash came in today"}).text
    assert "Rs" not in r and "Sign in" in r
