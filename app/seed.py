"""Demo data.  Usage:

    python -m app.seed            # seed an empty database (runs migrations first)
    python -m app.seed --reset    # SQLite only: delete the DB file and reseed from scratch
    python -m app.seed --if-empty # migrate, seed only if there is no data yet (used by Docker)

Creates: 1 organization, the owner, one hostel per name in HOSTEL_NAMES, a manager per hostel,
25 rooms and 45-60 students per hostel, 3 months of invoices + payments (mostly paid, some
partial, some defaulters, a few payments "today"), expenses, workers, repair tickets,
2 open payment complaints, a suspicious pending edit request, notices and rules.

Dates are relative to today, so the demo always looks fresh.
"""

import calendar
import random
import sys
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path

from alembic.config import Config
from sqlmodel import Session, select

from alembic import command
from app.auth import hash_password
from app.config import BASE_DIR, get_settings
from app.db import engine
from app.models import (
    ApprovalStatus,
    AuditLog,
    CashHandover,
    ComplaintStatus,
    EditRequest,
    Expense,
    ExpenseCategory,
    FeeInvoice,
    HandoverStatus,
    Hostel,
    InvoiceStatus,
    MaintenanceTicket,
    Meal,
    MessMenu,
    Notice,
    OnlinePayment,
    Organization,
    Payment,
    PaymentComplaint,
    PaymentKind,
    PaymentMethod,
    Role,
    Room,
    Rule,
    Student,
    StudentStatus,
    TicketStatus,
    User,
    Worker,
    WorkerTrade,
    WorkLog,
)
from app.services import audit
from app.services.fees import DEFAULT_SECURITY_DEPOSIT, FEE_DUE_DAY, current_month, shift_month, today_pkt
from app.services.notifications import normalize_pk_phone
from app.templating import PKT

DEMO_PASSWORD = "demo1234"
_DEMO_HASH: str | None = None  # bcrypt is slow on purpose; hash once, reuse for all demo users
rng = random.Random(42)

FIRST_NAMES = [
    "Ahmed", "Ali", "Hamza", "Usman", "Bilal", "Hassan", "Hussain", "Zain", "Saad", "Fahad",
    "Abdullah", "Umer", "Talha", "Haris", "Asad", "Danish", "Faizan", "Junaid", "Kashif", "Moiz",
    "Noman", "Rizwan", "Shahzaib", "Waqas", "Yasir", "Zeeshan", "Arslan", "Awais", "Ehsan", "Sami",
    "Imran", "Adeel", "Owais", "Sheraz", "Taimoor", "Waleed", "Musa", "Ibrahim", "Shayan", "Raheel",
]
LAST_NAMES = [
    "Khan", "Ahmed", "Ali", "Raza", "Hussain", "Shah", "Malik", "Qureshi", "Butt", "Chaudhry",
    "Abbasi", "Awan", "Baloch", "Memon", "Siddiqui", "Mirza", "Rana", "Jatoi", "Soomro", "Niazi",
    "Khattak", "Bhatti", "Gondal", "Lashari", "Bugti", "Durrani", "Kazmi", "Naqvi", "Tareen", "Afridi",
]
FATHER_FIRST = [
    "Muhammad", "Abdul", "Ghulam", "Mushtaq", "Nazir", "Rashid", "Tariq", "Javed", "Iqbal", "Aslam",
]
CITIES = [
    "Lahore", "Multan", "Sukkur", "Larkana", "Peshawar", "Quetta", "Faisalabad", "Bahawalpur",
    "Dera Ismail Khan", "Gilgit", "Muzaffarabad", "Hyderabad", "Sargodha", "Abbottabad", "Mardan",
    "Swat", "Rahim Yar Khan", "Jhang", "Kohat", "Skardu",
]
ADDRESSES = [
    "Street 7, E-11/3, Islamabad", "Street 22, E-11/3, Islamabad", "Street 3, E-11/2, Islamabad",
    "Street 14, G-11/1, Islamabad", "Street 9, F-10/3, Islamabad",
]
CNIC_PREFIX = {"Lahore": "35202", "Multan": "36302", "Sukkur": "45504", "Larkana": "43203",
               "Peshawar": "17301", "Quetta": "54400", "Faisalabad": "33100"}
FEES = [15000, 16000, 17000, 17000, 17000, 17000, 18000, 18000, 20000]

# Typical hostel mess week: (breakfast, lunch, dinner), Monday first.
MESS_WEEK = [
    ("Paratha, omelette, chai", "Daal chawal, salad", "Chicken karahi, roti"),
    ("Anda paratha, chai", "Aloo palak, roti", "Chicken biryani, raita"),
    ("Halwa puri, chanay", "Kadhi pakora, chawal", "Mix sabzi, roti, kheer"),
    ("Bread, jam, boiled anda, chai", "Lobia, roti", "Qeema aloo, roti"),
    ("Paratha, aloo bhujia, chai", "Chicken pulao, salad", "Daal mash, roti"),
    ("Anda paratha, chai", "Chanay, roti", "Chicken qorma, naan"),
    ("Nihari, naan, chai", "Off (bahar khana)", "Beef pulao, raita, zarda"),
]


def _phone(prefix: str, n: int) -> str:
    return f"{prefix}{n:07d}"


def _cnic(city: str) -> str:
    pre = CNIC_PREFIX.get(city, f"{rng.randint(11000, 61999)}")
    return f"{pre}-{rng.randint(1000000, 9999999)}-{rng.randint(1, 9)}"


def _user(org: Organization, role: Role, name: str, phone: str, hostel_id: int | None = None) -> User:
    global _DEMO_HASH
    _DEMO_HASH = _DEMO_HASH or hash_password(DEMO_PASSWORD)
    return User(organization_id=org.id, hostel_id=hostel_id, role=role, name=name,
                phone=normalize_pk_phone(phone), password_hash=_DEMO_HASH)


def _at(day: date, hour_from: int = 9, hour_to: int = 21) -> datetime:
    """Random PKT time on `day`, returned as aware UTC. Never in the future."""
    t = time(rng.randint(hour_from, hour_to - 1), rng.randint(0, 59))
    dt = datetime.combine(day, t, tzinfo=PKT)
    now = datetime.now(PKT)
    if dt > now:
        start = datetime.combine(day, time(0, 5), tzinfo=PKT)
        span = max(int((now - start).total_seconds()) - 120, 60)
        dt = start + timedelta(seconds=rng.randint(0, span))
    return dt.astimezone(UTC)


def _last_day(month: str) -> int:
    y, m = map(int, month.split("-"))
    return calendar.monthrange(y, m)[1]


def _month_day(month: str, day: int) -> date:
    y, m = map(int, month.split("-"))
    return date(y, m, day)


def migrate() -> None:
    cfg = Config(str(BASE_DIR / "alembic.ini"))
    cfg.set_main_option("script_location", str(BASE_DIR / "alembic"))
    command.upgrade(cfg, "head")


def reset_sqlite() -> None:
    url = get_settings().database_url
    if not url.startswith("sqlite:///"):
        sys.exit("--reset only supported for SQLite. Drop the Postgres DB manually.")
    engine.dispose()
    db_file = Path(url.removeprefix("sqlite:///"))
    for f in (db_file, *(db_file.with_name(db_file.name + sfx) for sfx in ("-journal", "-wal", "-shm"))):
        f.unlink(missing_ok=True)


def _audit(session: Session, actor: User | None, action: str, obj, when: datetime) -> None:
    row = audit.record(session, actor=actor, action=action, entity=obj)
    row.created_at = when


def seed(session: Session) -> list[tuple[str, str, str]]:  # noqa: C901 (demo data script)
    s = get_settings()
    today = today_pkt()
    cur = current_month()
    months = [shift_month(cur, -2), shift_month(cur, -1), cur]
    logins: list[tuple[str, str, str]] = []

    org = Organization(name=s.org_name, owner_phone=normalize_pk_phone(s.owner_phone), settings={
        "approval_limit": s.default_approval_limit,
        "security_deposit": DEFAULT_SECURITY_DEPOSIT,
        "payment_accounts": [
            {"method": "jazzcash", "title": "Muhammad Saleem", "number": "0300-1234567"},
            {"method": "easypaisa", "title": "Muhammad Saleem", "number": "0345-7654321"},
            {"method": "bank", "title": "IBH Boys Hostels", "number": "Meezan Bank PK00MEZN0000000000000000"},
        ],
    })
    session.add(org)
    session.flush()

    owner = _user(org, Role.owner, "Haji Muhammad Saleem", s.owner_phone)
    session.add(owner)
    session.flush()
    logins.append(("Owner", owner.name, s.owner_phone))

    workers = [Worker(organization_id=org.id, name=n, trade=t, phone=p) for n, t, p in [
        ("Ustad Rafiq", WorkerTrade.plumber, "03215550101"),
        ("Akram Electrician", WorkerTrade.electrician, "03215550102"),
        ("Shaukat Carpenter", WorkerTrade.carpenter, "03215550103"),
        ("Bashir Painter", WorkerTrade.painter, "03215550104"),
        ("Gul Khan (AC/Motor)", WorkerTrade.mechanic, "03215550105"),
    ]]
    session.add_all(workers)

    student_seq = 1
    payments: list[tuple[Payment, User]] = []
    demo_students: dict[str, Student] = {}
    hostels: list[Hostel] = []
    managers: list[User] = []

    for hi, hname in enumerate(s.hostel_name_list):
        hostel = Hostel(organization_id=org.id, name=hname, address=ADDRESSES[hi % len(ADDRESSES)])
        session.add(hostel)
        session.flush()
        hostels.append(hostel)

        mphone = _phone("0311", 1000 + hi + 1)
        manager = _user(org, Role.manager, f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}",
                        mphone, hostel.id)
        session.add(manager)
        session.flush()
        managers.append(manager)
        logins.append((f"Manager - {hname}", manager.name, mphone))

        rooms = [Room(organization_id=org.id, hostel_id=hostel.id, number=f"{fl}{r:02d}",
                      capacity=rng.choice([2, 3, 3, 3, 4]))
                 for fl in (1, 2, 3) for r in range(1, 10)][:25]
        session.add_all(rooms)
        session.flush()
        beds = [r for r in rooms for _ in range(r.capacity)]
        n_students = min(rng.randint(46, 60), len(beds) - 3)

        for k in range(n_students):
            name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
            city = rng.choice(CITIES)
            sphone = _phone("0333", 5000000 + student_seq)
            student_seq += 1
            su = _user(org, Role.student, name, sphone, hostel.id)
            session.add(su)
            session.flush()

            # Most joined before the 3-month window; a few joined last month or this month.
            r = rng.random()
            if (hi == 0 and k < 2) or (hi == 1 and k == 3):
                r = 0.0  # demo-story students must have the full 3-month history
            joined = (_month_day(months[0], 1) - timedelta(days=rng.randint(20, 400)) if r < 0.85
                      else _month_day(months[1], rng.randint(1, 20)) if r < 0.95
                      else _month_day(cur, 1))
            st = Student(
                organization_id=org.id, hostel_id=hostel.id, room_id=beds[k].id, user_id=su.id,
                name=name, father_name=f"{rng.choice(FATHER_FIRST)} {name.split()[-1]}",
                cnic=_cnic(city), phone=sphone, guardian_phone=_phone("0300", rng.randint(1000000, 9999999)),
                home_city=city, joining_date=joined, monthly_fee=rng.choice(FEES),
                security_deposit=DEFAULT_SECURITY_DEPOSIT,
            )
            session.add(st)
            session.flush()
            _audit(session, manager, "create", st, datetime.combine(joined, time(11), tzinfo=PKT))

            # Security deposit, taken at joining: most paid in full, some partial, some never collected.
            demo = (hi == 0 and k < 2) or (hi == 1 and k == 3)
            dr = 0.0 if demo else rng.random()
            dep = (DEFAULT_SECURITY_DEPOSIT if dr < 0.84 else rng.choice([2000, 2500, 3000]) if dr < 0.91 else 0)
            if dep:
                payments.append((Payment(organization_id=org.id, hostel_id=hostel.id, student_id=st.id,
                                         kind=PaymentKind.deposit, receipt_no="", amount=dep,
                                         method=PaymentMethod.cash, received_by_user_id=manager.id,
                                         created_at=_at(joined)), manager))

            # Payer profile drives the payment history.
            role = "good" if rng.random() < 0.76 else "late" if rng.random() < 0.6 else "defaulter"
            if hi == 0 and k == 0:
                role, demo_students["unpaid"] = "demo_unpaid", st
                logins.append((f"Student - {hname}", f"{name} (no complaint yet)", sphone))
            elif hi == 0 and k == 1:
                role, demo_students["complaint"] = "demo_complaint", st
                logins.append((f"Student - {hname}", f"{name} (has open complaint)", sphone))
            elif hi == 1 and k == 3:
                role, demo_students["complaint2"] = "demo_complaint", st

            for mi, month in enumerate(months):
                if _month_day(month, 28) < joined:
                    continue
                inv = FeeInvoice(organization_id=org.id, hostel_id=hostel.id, student_id=st.id, month=month,
                                 amount_due=st.monthly_fee, due_date=_month_day(month, FEE_DUE_DAY))
                session.add(inv)
                session.flush()

                is_current = month == cur
                if role == "demo_unpaid":
                    pay = 0 if is_current else st.monthly_fee
                elif role == "demo_complaint":
                    pay = 0 if mi >= 1 else st.monthly_fee
                elif role == "good":
                    pay = st.monthly_fee if (not is_current or rng.random() < 0.62) else 0
                elif role == "late":
                    pay = (st.monthly_fee if mi == 0 else st.monthly_fee // 2 if mi == 1
                           else (st.monthly_fee // 2 if rng.random() < 0.3 else 0))
                else:  # defaulter
                    pay = st.monthly_fee // 2 if mi == 0 and rng.random() < 0.5 else 0

                if not pay:
                    continue
                if is_current:
                    pay_day = _month_day(month, rng.randint(1, today.day))
                elif role in ("late", "defaulter"):
                    pay_day = _month_day(month, rng.randint(11, _last_day(month)))
                else:  # most people pay before the 10th; some a bit late
                    on_time = rng.random() < 0.8
                    pay_day = _month_day(month, rng.randint(1, 10) if on_time else rng.randint(11, _last_day(month)))
                method = rng.choices(
                    [PaymentMethod.cash, PaymentMethod.jazzcash, PaymentMethod.easypaisa, PaymentMethod.bank],
                    weights=[60, 20, 12, 8])[0]
                ref = "" if method == PaymentMethod.cash else f"TXN{rng.randint(10**9, 10**10 - 1)}"
                # Who handed over the cash (separate RNG so the rest of the demo data stays the same)
                prng = random.Random(st.id * 100 + pay_day.toordinal())
                who = prng.random()
                paid_by = ("" if method != PaymentMethod.cash or who < 0.65 else
                           f"Father - {st.father_name}" if who < 0.9
                           else f"Brother - {prng.choice(FIRST_NAMES)} {st.name.split()[-1]}")
                p = Payment(organization_id=org.id, hostel_id=hostel.id, student_id=st.id, invoice_id=inv.id,
                            receipt_no="", amount=pay, method=method, reference=ref, paid_by=paid_by,
                            received_by_user_id=manager.id, created_at=_at(pay_day))
                payments.append((p, manager))
                inv.status = InvoiceStatus.paid if pay >= inv.amount_due else InvoiceStatus.partial
                session.add(inv)

        # A few payments "today" so the dashboard's today figures are alive.
        todays = [p for p, _ in payments if p.hostel_id == hostel.id
                  and p.created_at.astimezone(PKT).date() == today]
        current_paid = [p for p, _ in payments if p.hostel_id == hostel.id and p.kind == PaymentKind.fee
                        and p.created_at.astimezone(PKT).date().strftime("%Y-%m") == cur]
        for p in rng.sample(current_paid, k=min(max(0, rng.randint(4, 7) - len(todays)), len(current_paid))):
            p.created_at = _at(today, 8, 20)

        # Weekly mess menu (each hostel's cook varies a couple of dishes)
        for d, meals in enumerate(MESS_WEEK):
            for meal, items in zip((Meal.breakfast, Meal.lunch, Meal.dinner), meals, strict=True):
                if hi == 1 and (d, meal) == (3, Meal.dinner):
                    items = "Machli (fish), roti"
                if hi == 2 and (d, meal) == (0, Meal.lunch):
                    items = "Rajma chawal, salad"
                session.add(MessMenu(organization_id=org.id, hostel_id=hostel.id, weekday=d, meal=meal,
                                     items=items, updated_by=manager.id))

        # Rules per hostel
        session.add(Rule(organization_id=org.id, hostel_id=hostel.id, order=1, title="Gate timing",
                         body="Main gate closes at 11:00 PM. Inform the manager before coming late."))

        # Expenses: 3 months of bills (approved), plus this month's
        for month in months:
            is_current = month == cur
            bills = [
                (ExpenseCategory.electricity, rng.randint(85, 140) * 1000, "IESCO bill"),
                (ExpenseCategory.gas, rng.randint(18, 45) * 1000, "SNGPL bill"),
                (ExpenseCategory.water, rng.randint(4, 9) * 1000, "Water tanker / CDA"),
                (ExpenseCategory.mess, rng.randint(160, 240) * 1000, "Mess ration (monthly)"),
                (ExpenseCategory.salary, 3 * 25000, "Staff salaries: cook, guard, cleaner"),
                (ExpenseCategory.repair, rng.randint(3, 15) * 1000, "Small repairs"),
                (ExpenseCategory.other, rng.randint(2, 6) * 1000, "Cleaning supplies"),
            ]
            for cat, amt, desc in bills:
                day = rng.randint(1, today.day) if is_current else rng.randint(2, 26)
                if is_current and cat in (ExpenseCategory.electricity, ExpenseCategory.gas,
                                          ExpenseCategory.salary):
                    continue  # bills not in yet this month
                when = _at(_month_day(month, day))
                status = (ApprovalStatus.auto_approved if amt <= s.default_approval_limit
                          else ApprovalStatus.approved)
                e = Expense(organization_id=org.id, hostel_id=hostel.id, category=cat, amount=amt,
                            description=desc, created_by=manager.id, approval_status=status,
                            decided_by=owner.id if status == ApprovalStatus.approved else None,
                            decided_at=when if status == ApprovalStatus.approved else None, created_at=when)
                session.add(e)
                session.flush()
                _audit(session, manager, "create", e, when)

    # A couple of expenses "today" so the daily report has something to show.
    for hostel, manager in zip(hostels, managers, strict=True):
        for cat, amt, desc in [(ExpenseCategory.mess, rng.randint(25, 48) * 100, "Sabzi, doodh, anday (daily ration)"),
                               (ExpenseCategory.other, rng.randint(5, 15) * 100, "Cleaning supplies")]:
            when = _at(today, 9, 13)
            e = Expense(organization_id=org.id, hostel_id=hostel.id, category=cat, amount=amt, description=desc,
                        created_by=manager.id, approval_status=ApprovalStatus.auto_approved
                        if amt <= s.default_approval_limit else ApprovalStatus.pending, created_at=when)
            session.add(e)
            session.flush()
            _audit(session, manager, "create", e, when)

    # Receipt numbers in date order.
    payments.sort(key=lambda t: t[0].created_at)
    for i, (p, _mgr) in enumerate(payments, 1):
        p.receipt_no = f"R-{p.created_at.astimezone(PKT).year}-{i:05d}"
        session.add(p)
    session.flush()
    for p, mgr in payments:
        _audit(session, mgr, "create", p, p.created_at)

    # ---------- Approvals inbox ----------
    h2 = hostels[min(1, len(hostels) - 1)]
    h3 = hostels[min(2, len(hostels) - 1)]
    m2 = managers[min(1, len(managers) - 1)]
    m3 = managers[min(2, len(managers) - 1)]
    e = Expense(organization_id=org.id, hostel_id=h2.id, category=ExpenseCategory.repair, amount=12500,
                description="Water motor replacement (1 HP)", created_by=m2.id,
                approval_status=ApprovalStatus.pending, created_at=_at(today - timedelta(days=1)))
    session.add(e)
    session.flush()
    _audit(session, m2, "create", e, e.created_at)

    # Suspicious: manager wants to reduce a cash payment from full fee to less.
    sus = next(p for p, _ in reversed(payments)
               if p.hostel_id == h3.id and p.method == PaymentMethod.cash and p.amount >= 17000)
    er = EditRequest(organization_id=org.id, hostel_id=h3.id, entity_type="payment", entity_id=sus.id,
                     proposed_changes={"amount": sus.amount - 2000},
                     reason="Ghalti se ziada amount likh di thi", requested_by=m3.id,
                     created_at=_at(today))
    session.add(er)
    session.flush()
    _audit(session, m3, "request_edit", er, er.created_at)

    # ---------- Repair tickets ----------
    def room_of(h: Hostel, idx: int) -> int:
        return session.exec(select(Room.id).where(Room.hostel_id == h.id).order_by(Room.id)).all()[idx]

    tickets = [
        (hostels[0], 2, WorkerTrade.plumber, "Washroom tap leaking, water wasting all night",
         TicketStatus.confirmed, 0, 1200, 800, ApprovalStatus.auto_approved, 20),
        (hostels[0], 2, WorkerTrade.plumber, "Same washroom tap leaking again",
         TicketStatus.done, 0, 900, 600, ApprovalStatus.auto_approved, 4),
        (h2, 5, WorkerTrade.electrician, "Ceiling fan not working",
         TicketStatus.in_progress, 1, 0, 0, None, 1),
        (h2, 9, WorkerTrade.mechanic, "Room AC compressor failed, needs gas + capacitor",
         TicketStatus.done, 4, 6000, 2000, ApprovalStatus.pending, 2),
        (h3, 1, WorkerTrade.carpenter, "Cupboard door broken",
         TicketStatus.assigned, 2, 0, 0, None, 1),
        (h3, 7, WorkerTrade.painter, "Damp wall: seepage near window",
         TicketStatus.reported, None, 0, 0, None, 0),
        (hostels[0], 12, WorkerTrade.electrician, "Switchboard sparking",
         TicketStatus.confirmed, 1, 1500, 1000, ApprovalStatus.auto_approved, 12),
    ]
    for h, ridx, trade, desc, status, widx, parts, labour, appr, ago in tickets:
        created = _at(today - timedelta(days=ago))
        t = MaintenanceTicket(organization_id=org.id, hostel_id=h.id, room_id=room_of(h, ridx),
                              reported_by_user_id=managers[hostels.index(h)].id, category=trade,
                              description=desc, status=status,
                              worker_id=workers[widx].id if widx is not None else None,
                              parts_cost=parts, labour_cost=labour, approval_status=appr, created_at=created)
        if status in (TicketStatus.in_progress, TicketStatus.done, TicketStatus.confirmed):
            t.time_in = created + timedelta(hours=3)
        if status in (TicketStatus.done, TicketStatus.confirmed):
            t.time_out = t.time_in + timedelta(hours=2)
            t.work_done = "Replaced faulty part and tested"
        if status == TicketStatus.confirmed:
            t.student_confirmed_at = t.time_out + timedelta(hours=5)
        session.add(t)
        session.flush()
        _audit(session, managers[hostels.index(h)], "create", t, created)

    # The demo student reported a fan problem; it's done and waits for THEIR confirmation (rule 7).
    if demo_students.get("unpaid"):
        st0 = demo_students["unpaid"]
        created = _at(today - timedelta(days=2))
        t = MaintenanceTicket(organization_id=org.id, hostel_id=st0.hostel_id, room_id=st0.room_id,
                              reported_by_user_id=st0.user_id, category=WorkerTrade.electrician,
                              description="Room fan making noise and running slow", status=TicketStatus.done,
                              worker_id=workers[1].id, time_in=created + timedelta(hours=20),
                              time_out=created + timedelta(hours=21), work_done="Capacitor replaced",
                              parts_cost=450, labour_cost=500, approval_status=ApprovalStatus.auto_approved,
                              created_at=created)
        session.add(t)
        session.flush()
        session.add(AuditLog(organization_id=org.id, hostel_id=st0.hostel_id, actor_user_id=st0.user_id,
                             action="create", entity_type="maintenanceticket", entity_id=t.id,
                             after={"description": t.description}, created_at=created))

    # ---------- Payment complaints (owner only) ----------
    for key, days_ago, method, msg in [
        ("complaint", 0, PaymentMethod.cash,
         "I paid my {m} fee of {a} in cash to the manager. He said he would give the receipt later. "
         "The app still shows it as unpaid."),
        ("complaint2", 2, PaymentMethod.jazzcash,
         "I sent my {m} fee by JazzCash and I have the screenshot. It still shows as unpaid."),
    ]:
        st = demo_students.get(key)
        if not st:
            continue
        inv = session.exec(select(FeeInvoice).where(FeeInvoice.student_id == st.id,
                                                    FeeInvoice.month == months[1])).first()
        mgr = managers[[h.id for h in hostels].index(st.hostel_id)]
        c = PaymentComplaint(
            organization_id=org.id, hostel_id=st.hostel_id, student_id=st.id, amount_claimed=st.monthly_fee,
            date_paid=_month_day(months[1], 5), method=method, paid_to=mgr.name,
            message=msg.format(m=datetime.strptime(inv.month, "%Y-%m").strftime("%B"),
                               a=f"Rs {st.monthly_fee:,}"),
            status=ComplaintStatus.open, created_at=_at(today - timedelta(days=days_ago)))
        session.add(c)
        session.flush()
        session.add(AuditLog(organization_id=org.id, hostel_id=st.hostel_id, actor_user_id=st.user_id,
                             action="create", entity_type="paymentcomplaint", entity_id=c.id,
                             after={"amount_claimed": c.amount_claimed}, created_at=c.created_at))

    # ---------- Online payments waiting for the owner to verify (P8) ----------
    demo_ids = {s.id for s in demo_students.values()}
    for hi, (method, part, hours_ago) in enumerate([(PaymentMethod.jazzcash, 0, 2), (PaymentMethod.easypaisa, 2000, 5),
                                                     (PaymentMethod.bank, 0, 20)]):
        hostel = hostels[hi % len(hostels)]
        inv, st = session.exec(
            select(FeeInvoice, Student).join(Student, Student.id == FeeInvoice.student_id)
            .where(FeeInvoice.hostel_id == hostel.id, FeeInvoice.month == months[2],
                   FeeInvoice.status == InvoiceStatus.unpaid, Student.status == StudentStatus.active,
                   Student.id.not_in(demo_ids)).order_by(Student.id.desc())).first() or (None, None)
        if inv is None:
            continue
        acct = next(a for a in org.settings["payment_accounts"] if a["method"] == method.value)
        op = OnlinePayment(organization_id=org.id, hostel_id=hostel.id, student_id=st.id, invoice_id=inv.id,
                           amount=inv.amount_due - part, method=method, account=acct["number"],
                           reference=f"{rng.randint(10**10, 10**11 - 1)}",
                           created_at=datetime.now(UTC) - timedelta(hours=hours_ago))
        session.add(op)
        session.flush()
        session.add(AuditLog(organization_id=org.id, hostel_id=hostel.id, actor_user_id=st.user_id, action="create",
                             entity_type="onlinepayment", entity_id=op.id,
                             after={"amount": op.amount, "method": method.value}, created_at=op.created_at))

    # ---------- Cash handover, last 6 days: most received in full, one SHORT, one NOT handed over, newest to count ----
    session.flush()
    from app.services.cash import expected_by_hostel

    days_with_cash = []  # newest first
    for back in range(1, 7):
        day = today - timedelta(days=back)
        for hostel, manager in zip(hostels, managers, strict=True):
            exp = expected_by_hostel(session, [hostel.id], day)[hostel.id]
            if exp:
                days_with_cash.append((day, hostel, manager, exp))
    last_hostel_days = [d for d in days_with_cash if d[1] is hostels[-1]]
    missing = last_hostel_days[-1] if len(days_with_cash) > 2 and last_hostel_days else None
    short = next((d for d in days_with_cash[1:] if d is not missing), None)
    for n, item in enumerate(days_with_cash):
        if item is missing:
            continue  # the manager "forgot": shows red on the owner's screen
        day, hostel, manager, exp = item
        gap = 3000 if item is short and exp > 3000 else 0
        pending = n == 0
        created = datetime.combine(day, time(21, 30), tzinfo=PKT).astimezone(UTC)
        h = CashHandover(organization_id=org.id, hostel_id=hostel.id, day=day, expected=exp,
                         handed_over=exp - gap, submitted_by=manager.id, created_at=created,
                         note="Will give the rest tomorrow" if gap else "",
                         status=HandoverStatus.pending if pending else HandoverStatus.received,
                         received_amount=None if pending else exp - gap,
                         received_by=None if pending else owner.id,
                         received_at=None if pending else created + timedelta(hours=1))
        session.add(h)
        session.flush()
        _audit(session, manager, "create", h, created)

    # ---------- Team: a technician (linked to a worker) and a sweeper per hostel, an office assistant ----------
    session.flush()
    tech_hostel = hostels[min(1, len(hostels) - 1)]
    akram = workers[1]
    tech = _user(org, Role.technician, akram.name.replace(" Electrician", ""), akram.phone, tech_hostel.id)
    session.add(tech)
    session.flush()
    akram.user_id = tech.id
    session.add(akram)
    logins.append((f"Technician - {tech_hostel.name}", tech.name, akram.phone))
    created = _at(today, 8, 10)
    job = MaintenanceTicket(organization_id=org.id, hostel_id=tech_hostel.id, room_id=room_of(tech_hostel, 14),
                            reported_by_user_id=managers[hostels.index(tech_hostel)].id,
                            category=WorkerTrade.electrician, description="Tube light and socket not working",
                            status=TicketStatus.assigned, worker_id=akram.id, created_at=created)
    session.add(job)
    session.flush()
    _audit(session, managers[hostels.index(tech_hostel)], "create", job, created)

    sweeper_names = ["Shabbir Masih", "Nadeem Masih", "Javed Iqbal", "Pervaiz Masih"]
    sweepers = []
    for hi, hostel in enumerate(hostels):
        sp = _phone("0312", 2000 + hi + 1)
        sw = _user(org, Role.staff, sweeper_names[hi % len(sweeper_names)], sp, hostel.id)
        session.add(sw)
        session.flush()
        sweepers.append(sw)
        if hi == 0:
            logins.append((f"Staff - {hostel.name}", sw.name, sp))
    ap = _phone("0312", 2101)
    assistant = _user(org, Role.staff, f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}", ap, hostels[0].id)
    assistant.permissions = ["fees", "students", "mess"]
    session.add(assistant)
    session.flush()

    # Work photos: copies of the demo pictures, so the report shows real thumbnails.
    from shutil import copyfile

    from app.services.storage import storage

    photo_keys = []
    for name in ("room.jpg", "room2.jpg", "hostel.jpg"):
        key = f"work/seed-{name}"
        dest = storage.path(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        copyfile(BASE_DIR / "app" / "static" / "img" / name, dest)
        photo_keys.append(key)
    jobs = [("Washrooms", "Cleaned all washrooms on the 1st and 2nd floor"),
            ("Corridors", "Swept and mopped corridors and stairs"),
            ("Kitchen", "Washed kitchen floor and cleaned the stove"),
            ("Rooms", "Cleaned empty rooms and changed bedsheets"),
            ("Outside", "Picked up rubbish around the gate and parking"),
            ("Water tank", "Cleaned the roof water tank")]
    for back in range(0, 7):
        day = today - timedelta(days=back)
        for hi, sw in enumerate(sweepers):
            if back == 0 and hi == len(sweepers) - 1:
                continue  # one sweeper hasn't sent anything today: shows as "Sent nothing"
            for k in range(2 if back else 1 + (hi == 0)):
                area, desc = jobs[(back * 2 + k + hi) % len(jobs)]
                when = _at(day, 8 + k * 4, 11 + k * 4)
                w = WorkLog(organization_id=org.id, hostel_id=sw.hostel_id, user_id=sw.id, area=area,
                            description=desc, created_at=when,
                            photos=photo_keys[: 1 + (back + k + hi) % 2] if (back + k) % 3 != 2 else [])
                session.add(w)
                session.flush()
                _audit(session, sw, "create", w, when)
    w = WorkLog(organization_id=org.id, hostel_id=tech.hostel_id, user_id=tech.id, area="Outside",
                description="Fixed the gate light and changed 3 corridor bulbs", photos=photo_keys[:1],
                created_at=_at(today - timedelta(days=1), 15, 17))
    session.add(w)
    session.flush()
    _audit(session, tech, "create", w, w.created_at)
    org.settings = {**org.settings, "report_time": "20:00"}

    # ---------- Notices + org-wide rules ----------
    session.add_all([
        Rule(organization_id=org.id, order=0, title="Fee due date",
             body=f"Monthly fee is due by the {FEE_DUE_DAY}th of every month. Always take a receipt."),
        Rule(organization_id=org.id, order=2, title="Guests",
             body="Guests are not allowed to stay overnight without the manager's permission."),
        Rule(organization_id=org.id, order=3, title="Security deposit",
             body="Refunded at check-out after clearing all dues and room inspection."),
        Notice(organization_id=org.id, title="Every payment now gets a WhatsApp receipt",
               body="If you paid your fee and the app still shows it as unpaid, tap \"I already paid\". "
                    "It goes straight to the owner.",
               created_at=_at(today - timedelta(days=3))),
        Notice(organization_id=org.id, hostel_id=hostels[0].id, title="Water tank cleaning on Sunday",
               body="There will be no water on Sunday from 10 am to 2 pm. Please store some water before then.",
               created_at=_at(today - timedelta(days=1))),
    ])
    # Shown as tap-to-login buttons on the login page while DEMO_LOGINS is on (demo deployments only).
    order = {"Owner": 0, "Manager": 1, "Technician": 2, "Staff": 3, "Student": 4}
    org.settings = {**org.settings, "demo_logins": [
        {"role": role, "name": name, "password": DEMO_PASSWORD,
         "phone": (lambda d: f"0{d[2:5]}-{d[5:]}")(normalize_pk_phone(phone))}
        for role, name, phone in sorted(logins, key=lambda r: order[r[0].split()[0]])]}
    session.add(org)
    session.commit()
    return logins


def main() -> None:
    if "--reset" in sys.argv:
        reset_sqlite()
    migrate()
    with Session(engine) as session:
        if session.exec(select(Organization)).first():
            if "--if-empty" in sys.argv:
                print("Database already has data: keeping it (reseed with --reset).")
                return
            sys.exit("Database already has data. Use: python -m app.seed --reset")
        logins = seed(session)

    print(f"\nSeed complete. Demo logins (password for all: {DEMO_PASSWORD})\n")
    order = {"Owner": 0, "Manager": 1, "Technician": 2, "Staff": 3, "Student": 4}
    for role, name, phone in sorted(logins, key=lambda r: order[r[0].split()[0]]):
        print(f"  {role:<28} {name:<42} {phone}")
    print()


if __name__ == "__main__":
    main()
