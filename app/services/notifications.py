"""Notification links. Demo: wa.me click-to-chat links.
Later: replace the body of these functions with WhatsApp Business API calls."""

from urllib.parse import quote


def normalize_pk_phone(phone: str) -> str:
    """03001234567 / +92 300 1234567 / 923001234567 -> 923001234567"""
    digits = "".join(c for c in phone if c.isdigit())
    if digits.startswith("0092"):
        digits = digits[2:]
    if digits.startswith("0"):
        digits = "92" + digits[1:]
    elif digits.startswith("3") and len(digits) == 10:
        digits = "92" + digits
    return digits


def whatsapp_link(phone: str, text: str) -> str:
    return f"https://wa.me/{normalize_pk_phone(phone)}?text={quote(text)}"


def send_whatsapp(phone: str, text: str) -> bool:
    """Send a message without anyone tapping a link (nightly summary).

    Demo: not connected yet, so nothing is sent and this returns False; callers fall back to wa.me links.
    Later: call the WhatsApp Business API (Meta Cloud API) here with a template message.
    """
    return False
