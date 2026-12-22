"""App guide for the help chat: "where do I see reports?" -> which tab or menu item, for THIS person's role.

Each topic lists the words people use (English, Roman Urdu, Urdu), and per role what to tap and where it opens.
A role missing from ``say`` never gets that topic (a student never learns where the Team screen is).
Staff get a topic only when the owner gave them its permission (``perm``).
"""

import re
from dataclasses import dataclass, field

from app.auth import can
from app.i18n import t
from app.models import User

O, M, S, T, U = "owner", "manager", "staff", "technician", "student"  # noqa: E741


@dataclass(frozen=True)
class Topic:
    key: str
    words: tuple[str, ...]
    say: dict[str, str]
    href: dict[str, str] = field(default_factory=dict)
    perm: str | None = None  # staff need this permission
    label: str = "Open screen"


TOPICS: list[Topic] = [
    Topic("daily_report", ("daily report", "whatsapp report", "night report", "summary", "8 pm", "10 pm",
                           "report time", "روزانہ رپورٹ", "واٹس ایپ رپورٹ"),
          {O: "Open the menu (top right) and tap Daily WhatsApp report. Change its time in Menu, Settings.",
           M: "Open the menu (top right) and tap Daily report."},
          {O: "/owner/summary", M: "/report/daily", S: "/report/daily"}, perm="reports"),
    Topic("reports", ("report", "reports", "hisab", "profit", "money in", "رپورٹ", "حساب"),
          {O: "Tap Reports at the bottom. It shows money in and out for each hostel, and who is overdue.",
           M: "Open the menu (top right) and tap Reports."},
          {O: "/reports", M: "/reports", S: "/reports"}, perm="reports"),
    Topic("approvals", ("approval", "approve", "approvals", "pending", "منظوری"),
          {O: "Tap Approvals at the bottom. Expenses over your limit, payment changes and online payments wait there."},
          {O: "/owner/approvals"}),
    Topic("add_student", ("add student", "new student", "admission", "add member", "add tenant", "join",
                          "نیا طالب", "داخلہ"),
          {O: "On Home tap Add student. Choose the hostel, then the room and bed.",
           M: "Tap Students at the bottom, choose a free bed, then Add student to free bed."},
          {O: "/students/new", M: "/students/new", S: "/students/new"}, perm="students"),
    Topic("record_payment", ("record payment", "receive fee", "fee received", "payment entry", "fee jama",
                             "enter fee", "receipt for", "فیس درج", "ادائیگی درج"),
          {O: "On Home tap Record payment, pick the student, enter the amount and how they paid, then Save. "
              "The WhatsApp receipt is ready to send.",
           M: "Tap Payments at the bottom, find the student, tap Record fee, then Save. "
              "The WhatsApp receipt is ready to send."},
          {O: "/fees?status=unpaid", M: "/fees?status=unpaid", S: "/fees?status=unpaid"}, perm="fees"),
    Topic("payment_history", ("payment history", "all payments", "who paid", "receipts", "receipt", "history",
                              "رسید", "ادائیگیوں"),
          {O: "Open the menu (top right) and tap Payment history.",
           M: "Open the menu (top right) and tap Payment history.",
           U: "Tap View receipts on your home screen."},
          {O: "/payments", M: "/payments", S: "/payments", U: "/student#history"}, perm="fees"),
    Topic("expenses", ("expense", "expenses", "kharcha", "kharch", "bill", "خرچ"),
          {O: "On Home tap Add expense. All expenses are in the menu, Expense history.",
           M: "Open the menu (top right) and tap Expenses. Add one with the + button."},
          {O: "/expenses", M: "/expenses", S: "/expenses"}, perm="expenses"),
    Topic("repairs", ("repair", "repairs", "marammat", "kharab", "broken", "fan", "tap", "leak", "مرمت", "خراب"),
          {O: "On Home tap Open repairs, or open the menu and tap Repairs.",
           M: "Tap Repairs at the bottom. Add a new one with the + button.",
           T: "Your repair jobs are on Home, under My jobs.",
           U: "Open the menu (top right) and tap Report a problem. Add a photo if you can."},
          {O: "/repairs", M: "/repairs", S: "/repairs", T: "/team", U: "/student/repair"}, perm="repairs"),
    Topic("cash", ("cash handover", "hand over", "cash box", "cash short", "count cash", "کیش حوالے", "حوالگی"),
          {O: "On Home tap the things that need attention, or open the menu and tap Cash handover.",
           M: "Open the menu (top right) and tap Cash handover. Hand over the day's cash there."},
          {O: "/cash", M: "/cash", S: "/cash"}, perm="cash"),
    Topic("team", ("team", "manager", "staff", "technician", "sweeper", "add manager", "block", "reset password",
                   "ٹیم", "مینیجر", "سٹاف"),
          {O: "Open the menu (top right) and tap Team. Add a person, choose the role, and tick what staff can do."},
          {O: "/owner/team"}),
    Topic("settings", ("settings", "jazzcash number", "easypaisa number", "bank account", "account number",
                       "approval limit", "deposit amount", "سیٹنگ", "ترتیبات"),
          {O: "Open the menu (top right) and tap Settings: your payment accounts, approval limit, deposit and "
              "report time."},
          {O: "/owner/settings"}),
    Topic("audit", ("audit", "activity log", "who changed", "changes", "log", "تبدیلی"),
          {O: "Open the menu (top right) and tap Activity log. Every change is there, with who and when."},
          {O: "/owner/audit"}),
    Topic("complaints", ("complaint", "complaints", "shikayat", "not recorded", "paid but", "not showing",
                         "شکایت"),
          {O: "On Home tap the things that need attention, then Fee not recorded. Or menu, Fee complaints.",
           U: "On your home screen tap 'Paid but not showing? Tell the owner'. It goes only to the owner."},
          {O: "/owner/complaints", U: "/student/complaint"}),
    Topic("pay", ("pay fee", "pay my fee", "how to pay", "pay now", "easypaisa", "jazzcash", "bank transfer",
                  "pay online", "fee kaise", "فیس کیسے", "ادا"),
          {U: "Tap Pay now on your home screen. Choose Easypaisa, bank or another way, pay, then tap "
              "I have paid and send the screenshot."},
          {U: "/student/pay"}),
    Topic("mess", ("mess", "food", "khana", "breakfast", "lunch", "dinner", "کھانا", "میس"),
          {O: "Open the menu (top right) and tap Mess menu.", M: "Open the menu (top right) and tap Mess menu.",
           U: "Today's food is on your home screen. The full week is in the menu, Mess menu."},
          {O: "/mess", M: "/mess", S: "/mess", U: "/student/mess"}, perm="mess"),
    Topic("notices", ("notice", "notices", "rules", "rule", "announcement", "نوٹس", "قواعد"),
          {O: "Open the menu (top right) and tap Notices & rules.",
           M: "Open the menu (top right) and tap Notices & rules.",
           U: "Notices and rules are at the bottom of your home screen."},
          {O: "/notices", M: "/notices", S: "/notices", U: "/student"}, perm="notices"),
    Topic("deposits", ("deposit", "security", "ڈپازٹ", "سیکیورٹی"),
          {O: "Open the menu (top right) and tap Security deposits.",
           M: "Open the menu (top right) and tap Security deposits."},
          {O: "/deposits", M: "/deposits", S: "/deposits"}, perm="fees"),
    Topic("work", ("work report", "work", "kaam", "cleaning", "safai", "log work", "photos", "کام", "صفائی"),
          {O: "Open the menu (top right) and tap Work report. Everyone's work with photos is there.",
           M: "Open the menu (top right) and tap Work report.",
           S: "Tap Log work at the bottom, say what you did and add photos.",
           T: "Tap Log work at the bottom, say what you did and add photos."},
          {O: "/work", M: "/work", S: "/work/new", T: "/work/new"}),
    Topic("rooms", ("room", "rooms", "bed", "beds", "empty bed", "students list", "کمرہ", "بستر"),
          {O: "Tap Students at the bottom. You see every room; tap one to see who stays there.",
           M: "Tap Students at the bottom. You see every room; tap one to see who stays there."},
          {O: "/students", M: "/students", S: "/students"}, perm="students"),
    Topic("overdue", ("overdue", "defaulter", "remind", "reminder", "unpaid", "dues", "baqi", "باقی", "یاد دہانی"),
          {O: "On Home tap Remaining, or Reports, Overdue. Each student has a Remind button for WhatsApp.",
           M: "Tap Payments at the bottom and choose Unpaid. Each student has a WhatsApp reminder."},
          {O: "/fees?status=unpaid", M: "/fees?status=unpaid", S: "/fees?status=unpaid"}, perm="fees"),
    Topic("language", ("urdu", "english", "language", "زبان", "اردو", "انگریزی"),
          {"*": "Tap اردو or English at the top of any screen."}),
    Topic("sign_out", ("sign out", "log out", "logout", "password", "پاس ورڈ", "لاگ آؤٹ"),
          {"*": "Open the menu (top right). Sign out is at the bottom. Forgot your password? Ask the owner "
                "to reset it.",
           O: "Open the menu (top right). Sign out is at the bottom. Reset anyone's password in Menu, Team."}),
]

# Words that show the person wants to find a screen, not a number.
NAV_WORDS = ("where", "how do", "how to", "how can", "which tab", "find", "open", "show me", "kahan", "kahaan",
             "kaise", "kesay", "کہاں", "کیسے", "کدھر")


def _role(user: User) -> str:
    return user.role.value


def _allowed(topic: Topic, user: User) -> bool:
    role = _role(user)
    if role == S:
        return bool(topic.perm and can(user, topic.perm)) or topic.key in ("work", "language", "sign_out")
    return role in topic.say or "*" in topic.say


def _tokens(text: str) -> list[str]:
    return re.findall(r"\w+", text.lower())


def _matches(phrase: str, words: list[str]) -> bool:
    """Every word of the phrase appears in the question (as a word start: "report" matches "reports")."""
    return all(any(w.startswith(p) for w in words) for p in _tokens(phrase))


def find(user: User, question: str) -> Topic | None:
    words = _tokens(question)
    best, score = None, 0
    for topic in TOPICS:
        if not _allowed(topic, user):
            continue
        hits = sum(len(ph) for ph in topic.words if _matches(ph, words))
        if hits > score:
            best, score = topic, hits
    return best


def answer(user: User, topic: Topic) -> dict:
    role = _role(user)
    text = topic.say.get(role) or topic.say.get("*")
    if text is None and role == S:  # staff: their screens are tiles on Home
        text = topic.say.get(M, "")
        text = t("On your Home screen, under 'You can also', tap the matching item.") if "menu" not in text \
            else t(text)
    else:
        text = t(text)
    href = topic.href.get(role) or (topic.href.get(M) if role == S else None)
    return {"text": text, "href": href, "label": t(topic.label)}


def wants_directions(question: str) -> bool:
    q = question.lower()
    return any(w in q for w in NAV_WORDS)


SUGGESTIONS = {
    O: ["Where do I see reports?", "How much cash came in today?", "Who has fees due in Hostel 2?",
        "How do I add a manager?"],
    M: ["How do I record a payment?", "Where do I add an expense?", "How do I hand over cash?",
        "How do I add a student?"],
    S: ["How do I log my work?", "Where is the mess menu?"],
    T: ["Where are my jobs?", "How do I log my work?"],
    U: ["How do I pay my fee?", "How much do I owe?", "Paid but it shows unpaid?", "How do I report a repair?"],
}


SIGNED_OUT = ["I forgot my password", "Which number do I use?", "اردو میں دکھائیں"]


def suggestions(user: User | None) -> list[str]:
    return SIGNED_OUT if user is None else SUGGESTIONS.get(_role(user), [])


def signed_out(question: str) -> dict:
    """Help on the sign-in screen. Never looks anything up: the person isn't signed in."""
    words = _tokens(question)
    if any(_matches(w, words) for w in ("forgot", "password", "pin", "reset", "bhool", "پاس ورڈ", "بھول")):
        text = "Ask the hostel owner or office to set a new password for you. Students: your first password is " \
               "the last 4 digits of your mobile number."
    elif any(_matches(w, words) for w in ("urdu", "english", "language", "اردو", "زبان")):
        text = "Tap اردو or English at the top of any screen."
    elif any(_matches(w, words) for w in ("number", "phone", "mobile", "login", "sign", "نمبر")):
        text = "Use the mobile number you gave the hostel office, like 0300 1234567."
    else:
        text = "Sign in with your mobile number and password. Forgot it? Ask the hostel owner or office."
    return {"text": t(text), "href": None, "label": None}


def generic(user: User) -> str:
    return {
        O: t("I can show you where things are, and answer about fees, cash, expenses, repairs and your team's "
             "work."),
        U: t("I can help you pay your fee, find your receipts, report a repair, or tell the owner you paid."),
    }.get(_role(user), t("Ask me where to find something, for example: \"How do I log my work?\""))


