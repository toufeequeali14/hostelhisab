"""English / Urdu text.

English is the default and is written straight into the templates and code. Wrap any text a
person reads in ``t()`` (``_()`` in templates). In Urdu mode it is looked up in ``UR``
(app/i18n_ur.py); text with no Urdu entry falls back to English. The language comes from the
``lang`` cookie and is set per request by middleware in app/main.py.
"""

import re
from contextvars import ContextVar

from app.i18n_ur import UR

LANGS = ("en", "ur")
COOKIE = "lang"
_lang: ContextVar[str] = ContextVar("lang", default="en")

MONTHS_UR = {"January": "جنوری", "February": "فروری", "March": "مارچ", "April": "اپریل", "May": "مئی",
             "June": "جون", "July": "جولائی", "August": "اگست", "September": "ستمبر", "October": "اکتوبر",
             "November": "نومبر", "December": "دسمبر"}
DAYS_UR = {"Monday": "پیر", "Tuesday": "منگل", "Wednesday": "بدھ", "Thursday": "جمعرات", "Friday": "جمعہ",
           "Saturday": "ہفتہ", "Sunday": "اتوار"}
_NAMES = {**MONTHS_UR, **DAYS_UR, **{k[:3]: v for k, v in (MONTHS_UR | DAYS_UR).items()}, "Sept": "ستمبر",
          "AM": "صبح", "PM": "شام"}
_NAME_RE = re.compile(r"\b(" + "|".join(sorted(_NAMES, key=len, reverse=True)) + r")\b")


def set_lang(code: str | None) -> str:
    code = code if code in LANGS else "en"
    _lang.set(code)
    return code


def get_lang() -> str:
    return _lang.get()


def is_rtl() -> bool:
    return _lang.get() == "ur"


def t(text: str, **kw) -> str:
    """Translate ``text`` to the current language, then fill ``{name}`` slots from ``kw``."""
    if not isinstance(text, str):
        return text
    s = UR.get(text, text) if _lang.get() == "ur" else text
    return s.format(**kw) if kw else s


def localize_date(text: str) -> str:
    """Swap English month and day names in an already formatted date ('19 Dec 2026')."""
    if _lang.get() != "ur" or not text:
        return text
    return _NAME_RE.sub(lambda m: _NAMES[m.group(1)], text)
