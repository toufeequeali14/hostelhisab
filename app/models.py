"""All database tables.

Conventions:
- Money is integer rupees (never floats).
- Every business table carries organization_id; hostel-scoped tables also carry hostel_id.
- Timestamps are timezone-aware UTC (see utcnow()); convert to PKT for display.
- No hard deletes of financial/student records: use deleted_at (soft delete, owner-approved).
"""

from datetime import UTC, date, datetime
from enum import StrEnum

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    return datetime.now(UTC)


# ---------- enums ----------


class BusinessType(StrEnum):
    hostel = "hostel"
    gym = "gym"
    academy = "academy"
    school = "school"
    rental = "rental"


class Role(StrEnum):
    owner = "owner"  # bought the app; sees and decides everything
    manager = "manager"  # runs one hostel
    staff = "staff"  # one hostel; can do only what the owner ticked (User.permissions)
    technician = "technician"  # one hostel; sees only the repair jobs given to him, logs his work
    student = "student"  # everyone else: the resident / member / tenant


class StudentStatus(StrEnum):
    active = "active"
    checked_out = "checked_out"


class InvoiceStatus(StrEnum):
    unpaid = "unpaid"
    partial = "partial"
    paid = "paid"


class PaymentMethod(StrEnum):
    cash = "cash"
    jazzcash = "jazzcash"
    easypaisa = "easypaisa"
    bank = "bank"


class PaymentKind(StrEnum):
    fee = "fee"          # against a monthly FeeInvoice
    deposit = "deposit"  # security deposit, no invoice


class Meal(StrEnum):
    breakfast = "breakfast"
    lunch = "lunch"
    dinner = "dinner"


class ComplaintStatus(StrEnum):
    open = "open"
    resolved = "resolved"
    rejected = "rejected"


class ExpenseCategory(StrEnum):
    electricity = "electricity"
    gas = "gas"
    water = "water"
    mess = "mess"
    repair = "repair"
    salary = "salary"
    other = "other"


class ApprovalStatus(StrEnum):
    auto_approved = "auto_approved"
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


class WorkerTrade(StrEnum):
    plumber = "plumber"
    electrician = "electrician"
    carpenter = "carpenter"
    mechanic = "mechanic"
    painter = "painter"
    other = "other"


class TicketStatus(StrEnum):
    reported = "reported"
    assigned = "assigned"
    in_progress = "in_progress"
    done = "done"
    confirmed = "confirmed"


class RequestStatus(StrEnum):
    pending = "pending"
    approved = "approved"
    rejected = "rejected"


# ---------- tables ----------


class Organization(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    name: str
    business_type: BusinessType = BusinessType.hostel
    owner_phone: str = ""
    # approval_limit, label overrides, late fee rules, payment account details
    settings: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    created_at: datetime = Field(default_factory=utcnow)


class Hostel(SQLModel, table=True):
    # The manager is the User with role=manager and this hostel_id
    # (avoids a circular FK between hostel and user).
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    name: str
    address: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class User(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int | None = Field(default=None, foreign_key="hostel.id", index=True)
    role: Role
    name: str
    phone: str = Field(index=True, unique=True)  # login id; stored normalised: 923001234567
    password_hash: str
    is_active: bool = True
    # Staff only: what the owner allowed (keys of auth.PERMISSIONS). Managers and the owner can do everything.
    permissions: list = Field(default_factory=list, sa_column=Column(JSON, nullable=False, server_default="[]"))
    created_at: datetime = Field(default_factory=utcnow)


class Room(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("hostel_id", "number"),)
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int = Field(foreign_key="hostel.id", index=True)
    number: str
    capacity: int = 2


class Student(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int = Field(foreign_key="hostel.id", index=True)
    room_id: int | None = Field(default=None, foreign_key="room.id", index=True)
    user_id: int | None = Field(default=None, foreign_key="user.id", unique=True)
    name: str
    father_name: str = ""
    cnic: str = ""  # sensitive: mask in lists, never in URLs/logs
    phone: str = ""
    guardian_phone: str = ""
    home_city: str = ""
    photo: str | None = None  # storage key, sensitive
    joining_date: date
    monthly_fee: int
    security_deposit: int = 0
    status: StudentStatus = StudentStatus.active
    checkout_date: date | None = None
    deleted_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)


class FeeInvoice(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("student_id", "month"),)
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int = Field(foreign_key="hostel.id", index=True)
    student_id: int = Field(foreign_key="student.id", index=True)
    month: str = Field(index=True)  # YYYY-MM
    amount_due: int
    due_date: date
    late_fee: int = 0
    status: InvoiceStatus = InvoiceStatus.unpaid
    created_at: datetime = Field(default_factory=utcnow)


class Payment(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int = Field(foreign_key="hostel.id", index=True)
    student_id: int = Field(foreign_key="student.id", index=True)
    invoice_id: int | None = Field(default=None, foreign_key="feeinvoice.id", index=True)
    receipt_no: str = Field(index=True, unique=True)
    kind: PaymentKind = Field(default=PaymentKind.fee, index=True)
    amount: int
    method: PaymentMethod = PaymentMethod.cash
    reference: str = ""
    proof_image: str | None = None
    received_by_user_id: int = Field(foreign_key="user.id")
    paid_by: str = ""  # who handed over the money, e.g. "Father - Muhammad Aslam"; "" = the student
    deleted_at: datetime | None = None  # voided only via an approved EditRequest
    created_at: datetime = Field(default_factory=utcnow, index=True)


class PaymentComplaint(SQLModel, table=True):
    """Visible to the OWNER ONLY. Never expose to managers."""

    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int = Field(foreign_key="hostel.id", index=True)
    student_id: int = Field(foreign_key="student.id", index=True)
    amount_claimed: int
    date_paid: date
    method: PaymentMethod = PaymentMethod.cash
    paid_to: str = ""  # who the student says they handed it to
    screenshot: str | None = None
    message: str = ""
    status: ComplaintStatus = ComplaintStatus.open
    owner_note: str = ""
    resolved_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)


class Expense(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int = Field(foreign_key="hostel.id", index=True)
    category: ExpenseCategory
    amount: int
    description: str = ""
    receipt_image: str | None = None
    created_by: int = Field(foreign_key="user.id")
    approval_status: ApprovalStatus = ApprovalStatus.auto_approved
    decided_by: int | None = Field(default=None, foreign_key="user.id")
    decided_at: datetime | None = None
    deleted_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow, index=True)


class Worker(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    name: str
    trade: WorkerTrade = WorkerTrade.other
    phone: str = ""
    user_id: int | None = Field(default=None, foreign_key="user.id", index=True)  # set when he has a login


class MaintenanceTicket(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int = Field(foreign_key="hostel.id", index=True)
    room_id: int | None = Field(default=None, foreign_key="room.id")
    reported_by_user_id: int = Field(foreign_key="user.id")
    category: WorkerTrade = WorkerTrade.other  # used for "recurring problem" reports
    description: str
    issue_photo: str | None = None
    status: TicketStatus = TicketStatus.reported
    worker_id: int | None = Field(default=None, foreign_key="worker.id")
    time_in: datetime | None = None
    time_out: datetime | None = None
    work_done: str = ""
    before_photo: str | None = None
    after_photo: str | None = None
    parts_cost: int = 0
    labour_cost: int = 0
    bill_image: str | None = None
    approval_status: ApprovalStatus | None = None
    decided_by: int | None = Field(default=None, foreign_key="user.id")
    student_confirmed_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow, index=True)


class EditRequest(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int | None = Field(default=None, foreign_key="hostel.id", index=True)
    entity_type: str  # "payment" | "expense" | "student"
    entity_id: int
    # {"field": new_value, ...} or {"_delete": true} for an owner-approved soft delete
    proposed_changes: dict = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    reason: str = ""
    requested_by: int = Field(foreign_key="user.id")
    status: RequestStatus = RequestStatus.pending
    decided_by: int | None = Field(default=None, foreign_key="user.id")
    decided_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow)


class AuditLog(SQLModel, table=True):
    """Append-only. Never update or delete rows (enforced in services/audit.py and by DB trigger)."""

    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int | None = Field(default=None, foreign_key="hostel.id", index=True)
    actor_user_id: int | None = Field(default=None, foreign_key="user.id", index=True)
    action: str = Field(index=True)  # e.g. "create", "update", "approve", "reject", "login"
    entity_type: str
    entity_id: int | None = None
    before: dict | None = Field(default=None, sa_column=Column(JSON))
    after: dict | None = Field(default=None, sa_column=Column(JSON))
    created_at: datetime = Field(default_factory=utcnow, index=True)


class Notice(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int | None = Field(default=None, foreign_key="hostel.id")  # None = all hostels
    title: str
    body: str = ""
    created_at: datetime = Field(default_factory=utcnow)


class Rule(SQLModel, table=True):
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int | None = Field(default=None, foreign_key="hostel.id")
    title: str
    body: str = ""
    order: int = 0


class MessMenu(SQLModel, table=True):
    """Weekly mess menu: one row per hostel x weekday (0=Mon) x meal."""

    __table_args__ = (UniqueConstraint("hostel_id", "weekday", "meal"),)
    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int = Field(foreign_key="hostel.id", index=True)
    weekday: int  # 0=Monday .. 6=Sunday
    meal: Meal
    items: str = ""
    updated_by: int | None = Field(default=None, foreign_key="user.id")
    updated_at: datetime = Field(default_factory=utcnow)


class OnlinePaymentStatus(StrEnum):
    pending = "pending"
    verified = "verified"
    rejected = "rejected"


class OnlinePayment(SQLModel, table=True):
    """A student says "I sent money to the owner's JazzCash/Easypaisa/bank". Becomes a real Payment only after
    the OWNER verifies it against his own account (managers never touch this money)."""

    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int = Field(foreign_key="hostel.id", index=True)
    student_id: int = Field(foreign_key="student.id", index=True)
    invoice_id: int = Field(foreign_key="feeinvoice.id", index=True)
    amount: int
    method: PaymentMethod
    account: str = ""  # the owner's account number the student sent to
    reference: str = ""  # TXN ID
    screenshot: str | None = None
    status: OnlinePaymentStatus = Field(default=OnlinePaymentStatus.pending, index=True)
    note: str = ""  # owner's reason when rejecting
    payment_id: int | None = Field(default=None, foreign_key="payment.id")
    decided_by: int | None = Field(default=None, foreign_key="user.id")
    decided_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow, index=True)


class HandoverStatus(StrEnum):
    pending = "pending"  # manager says he handed it over; owner hasn't counted it yet
    received = "received"  # owner confirmed the amount he actually got


class CashHandover(SQLModel, table=True):
    """Each evening the manager hands the day's cash to the owner and records it here.

    expected = cash received that day minus expenses (from the records, frozen when the manager submits).
    The owner then confirms what he actually received. Any gap shows in red on his home screen.
    One per hostel per day; the manager can't change it after saving.
    """

    __table_args__ = (UniqueConstraint("hostel_id", "day"),)

    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int = Field(foreign_key="hostel.id", index=True)
    day: date = Field(index=True)
    expected: int
    handed_over: int
    note: str = ""
    submitted_by: int = Field(foreign_key="user.id")
    status: HandoverStatus = Field(default=HandoverStatus.pending, index=True)
    received_amount: int | None = None
    owner_note: str = ""
    received_by: int | None = Field(default=None, foreign_key="user.id")
    received_at: datetime | None = None
    created_at: datetime = Field(default_factory=utcnow, index=True)

    @property
    def counted(self) -> int:
        return self.received_amount if self.received_amount is not None else self.handed_over

    @property
    def short(self) -> int:
        """Positive = money missing."""
        return self.expected - self.counted


class WorkLog(SQLModel, table=True):
    """Work a team member says he did ("Cleaned washrooms, 2nd floor"), with photos as proof.

    Written by managers, staff and technicians; read by the owner (and the hostel's manager). Never edited.
    """

    id: int | None = Field(default=None, primary_key=True)
    organization_id: int = Field(foreign_key="organization.id", index=True)
    hostel_id: int = Field(foreign_key="hostel.id", index=True)
    user_id: int = Field(foreign_key="user.id", index=True)
    area: str = ""  # "Room 104", "Kitchen", "Washrooms"
    description: str
    photos: list = Field(default_factory=list, sa_column=Column(JSON, nullable=False))  # storage keys
    created_at: datetime = Field(default_factory=utcnow, index=True)
