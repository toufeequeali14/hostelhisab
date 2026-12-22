from fastapi import Request

from app.i18n import t


def flash(request: Request, message: str, kind: str = "success") -> None:
    request.session.setdefault("_flash", []).append({"msg": t(message), "kind": kind})


def pop_flashes(request: Request) -> list[dict]:
    return request.session.pop("_flash", []) if "session" in request.scope else []
