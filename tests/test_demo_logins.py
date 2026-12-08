"""Demo deployments show tap-to-login accounts on the login page; real ones (DEMO_LOGINS=false) don't."""

from app.config import get_settings


def test_login_page_lists_demo_accounts_and_they_work(client):
    page = client.get("/login").text
    assert "Demo accounts" in page and "0300-1234567" in page and "Manager" in page and "Student" in page
    r = client.post("/login", data={"phone": "0300-1234567", "password": "demo1234"}, follow_redirects=False)
    assert r.headers["location"] == "/owner"


def test_demo_accounts_hidden_when_turned_off(client, monkeypatch):
    monkeypatch.setattr(get_settings(), "demo_logins", False)
    page = client.get("/login").text
    assert "Demo accounts" not in page and "demo1234" not in page
