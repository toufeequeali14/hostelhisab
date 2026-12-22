"""English / Urdu: every translatable string has Urdu, and the switch works."""

import ast
import re
from pathlib import Path

from app.i18n import set_lang, t
from app.i18n_ur import UR
from app.models import Role
from tests.conftest import first_user, login

APP = Path(__file__).resolve().parent.parent / "app"


def _template_keys() -> set[str]:
    keys = set()
    for p in (APP / "templates").rglob("*.html"):
        src = p.read_text(encoding="utf-8")
        for m in re.finditer(r"""_\(\s*(?:"((?:[^"\\]|\\.)*)"|'((?:[^'\\]|\\.)*)')\s*[,)]""", src):
            keys.add(m.group(1) if m.group(1) is not None else m.group(2))
    return keys


def _python_keys() -> set[str]:
    keys = set()
    for p in APP.rglob("*.py"):
        if p.name.startswith("i18n"):
            continue
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", None) in ("t", "tr") and node.args
                    and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
                keys.add(node.args[0].value)
            if isinstance(node, ast.Assign) and any(
                    isinstance(x, ast.Name) and x.id.endswith(("_LABELS", "_LOOK", "EXAMPLES")) for x in node.targets):
                keys |= {c.value for c in ast.walk(node.value) if isinstance(c, ast.Constant)
                         and isinstance(c.value, str) and c.value[:1].isupper()}
    return keys


def test_every_string_has_urdu():
    missing = sorted(k for k in _template_keys() | _python_keys() if k.strip() and k not in UR)
    assert not missing, "No Urdu for:\n" + "\n".join(missing)


def test_urdu_keeps_the_slots():
    for en, ur in UR.items():
        assert set(re.findall(r"\{(\w+)\}", en)) == set(re.findall(r"\{(\w+)\}", ur)), en


def test_t_switches_language():
    set_lang("ur")
    try:
        assert t("Room {n}", n=5) == "کمرہ 5"
    finally:
        set_lang("en")
    assert t("Room {n}", n=5) == "Room 5"


def test_switch_sets_cookie_and_page_turns_urdu(client, session):
    r = client.get("/lang/ur?next=/login", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    page = client.get("/login").text
    assert 'lang="ur"' in page and 'dir="rtl"' in page and "سائن اِن" in page
    login(client, first_user(session, Role.owner))  # clears cookies
    client.get("/lang/ur")
    page = client.get("/owner").text
    assert "منظوریاں" in page and UR["Collected today"] in page
    client.get("/lang/en")
    page = client.get("/owner").text
    assert 'lang="en"' in page and "Approvals" in page


def test_switch_refuses_outside_redirect(client):
    r = client.get("/lang/ur?next=//evil.example", follow_redirects=False)
    assert r.headers["location"] == "/"


def test_help_guide_answers_have_urdu():
    from app.services import guide

    texts = {txt for topic in guide.TOPICS for txt in topic.say.values()} | {s for v in guide.SUGGESTIONS.values()
                                                                              for s in v}
    missing = sorted(x for x in texts if x not in UR)
    assert not missing, "No Urdu for:\n" + "\n".join(missing)
