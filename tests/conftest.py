import shutil
import tempfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlmodel import Session, SQLModel, create_engine, select

import app.audit_guard  # noqa: F401
from app.db import get_session
from app.main import app
from app.models import Role, User
from app.seed import DEMO_PASSWORD, seed

# Plain tempfile dirs: pytest's tmp_path creates symlinks, which hang on some Windows setups.
_TMP = Path(tempfile.mkdtemp(prefix="hh-tests-"))


@pytest.fixture(scope="session")
def seeded_db_file():
    """Seed once per test run; each test gets its own copy."""
    path = _TMP / "template.db"
    eng = create_engine(f"sqlite:///{path.as_posix()}")
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        seed(s)
    eng.dispose()
    return path


@pytest.fixture()
def engine(seeded_db_file):
    path = Path(tempfile.mkdtemp(dir=_TMP)) / "test.db"
    shutil.copy(seeded_db_file, path)
    eng = create_engine(f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False})

    @event.listens_for(eng, "connect")
    def _pragmas(conn, _):
        conn.execute("PRAGMA journal_mode=WAL")  # same as app.db: readers don't block writers
        conn.execute("PRAGMA busy_timeout=5000")

    yield eng
    eng.dispose()


@pytest.fixture()
def session(engine):
    with Session(engine) as s:
        yield s


@pytest.fixture()
def client(engine, monkeypatch):
    def _get_session():
        with Session(engine) as s:
            yield s

    # render() opens its own session for nav badges; point it at the test DB too.
    monkeypatch.setattr("app.db.engine", engine)
    app.dependency_overrides[get_session] = _get_session
    yield TestClient(app)
    app.dependency_overrides.clear()


def first_user(session: Session, role: Role, hostel_id: int | None = None) -> User:
    q = select(User).where(User.role == role)
    if hostel_id is not None:
        q = q.where(User.hostel_id == hostel_id)
    return session.exec(q.order_by(User.id)).first()


def login(client: TestClient, user: User) -> TestClient:
    client.cookies.clear()
    r = client.post("/login", data={"phone": "0" + user.phone[2:], "password": DEMO_PASSWORD},
                    follow_redirects=False)
    assert r.status_code == 303, r.text
    return client
