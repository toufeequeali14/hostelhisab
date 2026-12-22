# CLAUDE.md: Hostel Management App ("HostelHisab", working name)

This file is the standing context for this project. Read it fully before doing any work, and keep it updated when decisions change.

---

## 1. Background

I'm Toufeeque Ali, a Software Engineer / AI Engineer in Islamabad (BS CS, Sukkur IBA). I live in a boys' hostel in E-11/3, Islamabad. I recently got laid off, so this project needs to turn into paying work **fast**.

**The client (first customer):**
- Owns **4 hostels** in Islamabad, roughly **150–200 students each (600–800 total)**.
- **The number of hostels is never hard-coded.** An organization can have 1 or many hostels. The demo seeds **3** (from `HOSTEL_NAMES`).
- Average fee is **about PKR 17,000 per student per month**, so **PKR 1–1.36 crore a month** flows through his hostels.
- Everything is currently done by hand in **registers and notebooks**. Managers write entries, and the owner only knows what the manager tells him or writes down.
- **A previous manager stole money and ran away** a few months ago. This is his main pain point.

**What we're really selling:** not "an app" but *"aap ko kisi bhi manager par andha bharosa na karna pare"* ("you won't have to blindly trust any manager"). Every feature should reduce the chance of theft or record errors, save time, or give the owner peace of mind.

**The plan:**
1. Build a **working demo in 2–3 days** using the client's real hostel names and realistic sample data.
2. Show it to the owner **in person on my phone**, then give him the written proposal.
3. Offer a **2-week trial in one hostel**, then expand to all 4.
4. Price (discussed in person only): about **PKR 1–1.5 lakh setup plus PKR 15–25k a month** for all 4 hostels.
5. Sell the same product to **other hostel owners**, then to **gyms, tuition academies, small schools and landlords** (same pattern: members, monthly fee, dues, receipts, staff handling cash).

---

## 2. Tech stack (decided)

Optimise for **speed of building and a polished feel on a phone**. I work in Python / PyCharm.

- **Backend:** Python 3.12 (venv at `venv/`, created with `uv`), **FastAPI**, **SQLModel** (SQLAlchemy + Pydantic), **Alembic** for migrations
- **Database:** **SQLite** for local development and the demo. **PostgreSQL** (Supabase or Neon) in production. Keep the code database-agnostic.
- **Frontend:** server-rendered **Jinja2** templates + **HTMX** + **Tailwind CSS** (CDN for the demo). No separate SPA.
- **PWA:** `manifest.json` + a simple service worker, so the owner can tap "Add to Home Screen" and it opens full-screen like an app.
- **Auth:** session cookie login (phone number + password), password hashing with **`bcrypt` directly** (passlib dropped: unmaintained and incompatible with new bcrypt), role-based access. `User.phone` is stored normalised (`923001234567`).
- **Files:** uploaded images (receipts, payment screenshots, before/after photos, student photos) stored on local disk under `/uploads` for the demo, behind a storage interface so S3 can be swapped in later
- **WhatsApp (demo):** `https://wa.me/<number>?text=<prefilled message>` links. No API yet. Put this behind a `notifications` service so the real WhatsApp Business API can replace it later.
- **AI assistant:** an LLM through **Groq** (OpenAI-compatible API) with **tool calling**. API key read from `.env`.
- **Deploy (demo link):** Render or Railway (free tier). Must be reachable over HTTPS from a phone.
- **Tooling:** `uv` or `pip` + `requirements.txt`, `ruff` for linting, `pytest` for tests, `.env` + `python-dotenv` for settings

If you think a different choice is clearly better for a specific part, propose it and explain why. Don't switch silently.

---

## 3. Users and roles

| Role | Can see | Can do |
|---|---|---|
| **Owner** | All 4 hostels, everything | Approve or reject edit/delete requests and expenses or repairs over the limit; resolve payment complaints; send notices; view the audit log; use the AI assistant |
| **Manager** (one per hostel) | **Only their own hostel** | Add students, record payments, log expenses and repairs, request edits. **Cannot delete anything. Cannot edit a saved financial entry without the owner's approval.** |
| **Staff** (sweeper, office assistant, guard...) | Only their own hostel, and only what the owner ticked | Log their work with photos. Owner ticks any of: fees, students, expenses, repairs, cash, mess, notices, reports (`auth.PERMISSIONS`, `can()`, `require_perm`). Never complaints, approvals, audit, CNIC/photos |
| **Technician** | Only repair jobs given to him (his linked `Worker`) | Start / finish his jobs (time in/out, photos, parts + labour + bill), log extra work with photos. No money, no student records |
| **Student** | **Only their own record** | See fee status and history, file a payment complaint, report a repair problem, read notices and rules, confirm a repair is fixed |

The **owner** (who buys the app) gives every role on the Team screen (`/owner/team`); everyone else who signs up is a "user" of the business: Student for hostels/schools/academies, Member for gyms, Tenant for rentals (`term()` in templates; same `Role.student` underneath).

Enforce access rules **on the server for every request**, not only by hiding buttons. A manager must never see another hostel's data, and a student must never see another student's data.

---

## 4. Data model (multi-tenant from day one)

Every business table carries `organization_id`, so one deployment can serve many hostel owners (and later gyms or academies). Every hostel-scoped table also carries `hostel_id`.

- **Organization**: id, name, business_type (`hostel` | `gym` | `academy` | `school` | `rental`), owner phone, settings JSON (approval limit, label overrides, late fee rules)
- **User**: id, organization_id, hostel_id (nullable for the owner), role (`owner` | `manager` | `staff` | `technician` | `student`), name, phone, password_hash, is_active, permissions (JSON list, staff only)
- **Hostel**: id, organization_id, name, address (the manager is the `User` with role=manager and this `hostel_id`; no `manager_user_id` column, which avoids a circular FK)
- **Room**: id, hostel_id, number, capacity
- **Student**: id, hostel_id, room_id, user_id, name, father_name, CNIC, phone, guardian_phone, home_city, photo, joining_date, monthly_fee, security_deposit, status (`active` | `checked_out`), checkout_date
- **FeeInvoice** (one per student per month): id, student_id, month (YYYY-MM), amount_due, due_date, late_fee, status (`unpaid` | `partial` | `paid`)
- **Payment**: id, student_id, invoice_id (null for deposits), kind (`fee` | `deposit`), amount, method (`cash` | `jazzcash` | `easypaisa` | `bank`), reference, proof_image, received_by_user_id, created_at
- **PaymentComplaint**: id, student_id, amount_claimed, date_paid, method, screenshot, message, status (`open` | `resolved` | `rejected`), owner_note, resolved_at. **Visible to the owner only, never to managers.**
- **Expense**: id, hostel_id, category (`electricity` | `gas` | `water` | `mess` | `repair` | `salary` | `other`), amount, description, receipt_image, created_by, approval_status (`auto_approved` | `pending` | `approved` | `rejected`)
- **Worker**: id, organization_id, name, trade (`plumber` | `electrician` | `carpenter` | `mechanic` | `painter` | `other`), phone, user_id (set when the worker is a technician login)
- **WorkLog**: id, organization_id, hostel_id, user_id, area, description, photos (JSON list of storage keys), created_at. Written by managers/staff/technicians, never edited, audited.
- **MaintenanceTicket**: id, hostel_id, room_id, reported_by_user_id, description, issue_photo, status (`reported` | `assigned` | `in_progress` | `done` | `confirmed`), worker_id, time_in, time_out, work_done, before_photo, after_photo, parts_cost, labour_cost, bill_image, approval_status, student_confirmed_at
- **EditRequest**: id, entity_type, entity_id, proposed_changes JSON, reason, requested_by, status (`pending` | `approved` | `rejected`), decided_by, decided_at
- **AuditLog** (append-only, never updated or deleted): id, organization_id, hostel_id, actor_user_id, action, entity_type, entity_id, before JSON, after JSON, created_at
- **Notice**: id, organization_id, hostel_id (null = all hostels), title, body, created_at
- **Rule**: id, organization_id, hostel_id (nullable), title, body, order
- **MessMenu**: id, organization_id, hostel_id, weekday (0=Mon), meal (`breakfast` | `lunch` | `dinner`), items, updated_by, updated_at (unique hostel+weekday+meal)
- **OnlinePayment** (P8): id, organization_id, hostel_id, student_id, invoice_id, amount, method (jazzcash/easypaisa/bank), account, reference (TXN ID), screenshot, status (`pending` | `verified` | `rejected`), note, payment_id, decided_by, decided_at. Becomes a real `Payment` only when the owner verifies it.

Money is stored as **integer rupees** (no floats). Timestamps are **timezone-aware UTC**, shown in PKT. Payment, Expense and Student have `deleted_at` for owner-approved soft deletes; Payment has a unique `receipt_no` and `paid_by` (who handed over the money; empty = the student); PaymentComplaint has `paid_to`; MaintenanceTicket has `category` (for recurring-problem reports). The AuditLog is append-only, enforced by DB triggers (`app/audit_guard.py`).

---

## 5. Core rules (the anti-theft logic; never break these)

1. **No hard deletes** of financial or student records. Use soft delete only after owner approval.
2. **Every create, update and approval writes an AuditLog row** with the before and after state, the user and a timestamp. AuditLog rows are never changed.
3. **Managers can't edit a saved Payment or Expense directly.** They submit an EditRequest; it applies only when the owner approves it.
4. **Every recorded Payment produces a receipt** and a WhatsApp link to the student with the amount, month, method, a receipt number and who received it.
5. **Payment complaints bypass managers entirely.** They go to the owner (dashboard alert plus WhatsApp link to the owner). Managers can't query them.
6. **Expenses and repairs above the approval limit** (default **PKR 5,000**, configurable per organization) stay `pending` until the owner approves them.
7. **A repair ticket isn't "confirmed"** until the reporting student (or the owner) confirms it was fixed.
8. Students' **CNIC and photos are sensitive**: show them only to the owner and that hostel's manager, never in URLs or logs, and mask the CNIC in lists (e.g. `35202-*****-1`).

---

## 6. Features and acceptance criteria (demo priority order)

### P1: Owner dashboard (the first screen the owner sees)
- One screen for all hostels (1..N). **Big numbers at the top:** today's collection (cash / online), this month's collection, total outstanding dues, security deposits held, empty beds, open complaints, pending approvals.
- A card for each hostel with the same figures; tap a card to open that hostel.
- Hostel comparison: collection, dues, occupancy and repair cost this month.
- Looks good on a **360–420px wide phone screen**.

### P2: Students and rooms
- List students per hostel with search, filter by status and dues, and room occupancy (beds used / capacity).
- Add a new student (newcomer form), assign a room, set the monthly fee and security deposit.
- Student profile: details, fee history, payments, complaints, repairs.
- **Check-out clearance:** shows outstanding dues and the security deposit to refund, and can't complete while dues are unpaid (unless the owner overrides).

### P3: Fees and payments
- Generate monthly invoices for all active students (a button, plus a script/cron later).
- Record a payment: amount, method, optional proof image. Partial payments supported.
- **After saving:** show the receipt and a **"Send WhatsApp receipt"** button that opens a `wa.me` link to the student with the receipt text.
- Defaulters list: who is unpaid, by how much and for how long, with a **WhatsApp reminder** button for each student and for all of them.

### P4: Student view and payment complaints (the key demo moment)
- Students log in and see: current month status (paid / partial / unpaid), history, notices and rules.
- Button: **"Maine fee de di hai"** ("I've paid my fee") → form (amount, date, method, screenshot, message) → creates a PaymentComplaint.
- The owner sees it on the dashboard immediately, with a WhatsApp link to themselves (demo). Managers never see it.
- The owner can resolve it (e.g. link it to a correction EditRequest) or reject it, with a note.

### P5: Audit log and edit approvals
- The owner's audit log screen: filter by hostel, user, action and date.
- An approvals inbox for the owner: edit requests, expenses and repairs over the limit. One tap to approve or reject.

### P6: Expenses, maintenance and repairs
- Log an expense with a receipt photo; it's auto-approved below the limit and pending above it.
- Maintenance flow: problem reported (student or manager, with a photo) → worker assigned → time in / time out → work done → before/after photos → parts + labour cost + bill photo → owner approval if over the limit → student confirms it's fixed.
- Reports: repair cost per hostel per month, **problems that keep recurring** (same room + category), cost per worker.

### P7: Daily report
- A per-hostel summary of today's cash, online payments, expenses and new students, and a combined summary for the owner.
- A "Send to WhatsApp" link for the demo; later, sent automatically each night.

### P8: Online payments to the owner's account
- Show the owner's JazzCash / Easypaisa / bank details to students. A student can upload a payment screenshot, which creates a pending payment for the manager or owner to verify. (A real payment gateway comes later.)

### P9: Notices and rules
- The owner posts a notice to **all hostels or one hostel**. Students see it in their view. Rules page per hostel.

### P10: AI assistant (bonus; build last)
- A chat box for the owner. Questions in **Urdu (Roman or script) or English**, e.g. "Hostel 2 me kis ka fee due hai?" ("Who has fees due in Hostel 2?"), "Is mahine sab se kam collection kis hostel ka hai?" ("Which hostel collected the least this month?"), "Aaj kitna cash aaya?" ("How much cash came in today?")
- **Numbers must come from the database, never from the model's guess.** Use **tool calling** with a fixed set of **read-only** functions, for example: `get_dashboard_summary(hostel?, date_range?)`, `list_defaulters(hostel?, min_months?)`, `get_collection(hostel?, date_range, method?)`, `get_expenses(hostel?, category?, date_range)`, `find_student(name_or_room)`, `get_repairs(hostel?, status?)`, `get_complaints(status?)`.
- No free-form SQL from the model. The tools respect the user's role (owner only for now).
- **RAG only for documents** (hostel rules, policies, agreements): embed the Rule and Notice text and retrieve it for "rules" questions.
- Every answer shows **its source** (e.g. "Hostel 2 · Dec 2026 · 12 students") and a link to the matching list.
- Fallback if time is short: support 3–4 fixed question types first.

---

## 7. Demo requirements

- **Seed script** (`python -m app.seed`): 1 organization, the owner, one hostel per name in the `HOSTEL_NAMES` setting (demo: 3: **IBH Boys Hostel-1, IBH Boys Hostel-2, IBH Boys Hostel-3**), 1 manager per hostel, about 25 rooms and 40–60 students per hostel (enough to look real), 3 months of invoices and payments with a realistic mix (mostly paid, some partial, some defaulters), expenses, 5–8 repair tickets in various states, 2 open payment complaints, a few notices and rules. Use Pakistani names, Islamabad addresses, PKR amounts around 17,000.
- **Demo logins** printed by the seed script: owner, each manager, and 2 students (one with an open complaint).
- **Demo script (must work end to end in under 2 minutes):**
  1. The owner opens the dashboard and sees all hostels and today's money.
  2. Switch to a manager and record a cash payment → WhatsApp receipt.
  3. Show the "theft" case: a student paid cash but there's no entry → log in as the student, who sees "unpaid" → taps "Maine fee de di hai" → it appears on the owner's dashboard with an alert. The manager can't see it.
  4. The manager tries to change a payment → it becomes an edit request → the owner approves it → it shows in the audit log.
  5. A repair of PKR 8,000 → pending owner approval → before/after photos and the bill.
  6. (Bonus) The owner asks the AI assistant in Urdu: "Hostel 2 me kis ka fee due hai?"
- UI language: **plain English by default** (no Roman Urdu anywhere). An **English / اردو switch** (top of every screen and the sign-in page) turns the whole app into real Urdu script (Nastaliq, right to left). Big tap targets, big numbers, minimal clutter.

---

## 8. Build phases (stop and show me at the end of each)

1. **Phase 0, setup:** project structure, settings, database models, Alembic, auth and roles, base mobile layout, PWA manifest, seed script skeleton.
2. **Phase 1, the core demo (most important):** P1 owner dashboard, P2 students/rooms, P3 fees/payments with WhatsApp receipts, P4 student view and payment complaints, P5 audit log and approvals. Full seed data.
3. **Phase 2:** P6 expenses and maintenance, P7 daily report, P9 notices and rules.
4. **Phase 3:** P10 AI assistant (tool calling first, then RAG over rules), P8 online payment screenshots.
5. **Phase 4, deploy:** Render or Railway, HTTPS link, check on a real phone, "Add to Home Screen".

---

## 8a. Progress log

- **2026-12-06: Phase 0 done.** Models, Alembic initial migration (with audit triggers), session auth and role guards, scoping helpers, audit/notification/storage services, mobile base layout, PWA (manifest, service worker, icons), seed skeleton (3 hostels, 5 students each), 12 passing tests.
- **2026-12-06: Phase 1 done.** Owner dashboard (today hero, month progress, complaint alarm, KPI tiles, 14-day chart, hostel cards + comparison, latest payments), hostel page, students list (HTMX search, dues filter, room grid), add student, profile, record payment → receipt → WhatsApp, edit requests, defaulters + WhatsApp reminders, check-out clearance (owner override), student home + "Maine fee de di hai" → owner only, complaint resolve (adds correcting payment), approvals inbox (HTMX), audit log with filters and before/after. Full seed (3 months, relative to today). 22 tests.
  - Decisions: "Overdue" = unpaid invoices past due date (10th); current-month unpaid before the 10th is not counted as a default. One payment = one invoice (to pay 2 months, record twice). Payments are voided (soft delete) only via owner-approved edit requests; owner's own edits auto-apply but are still audited. SQLite runs in WAL mode. New student login = their phone, password = last 4 digits of the phone.

- **2026-12-07: Owner lists + deposits + mess (added before Phase 2).**
  - **Hostel selector:** chips (All / Hostel-1 / -2 / -3) on the dashboard, Fees, Deposits and Mess. `?h=<id>` is remembered in the session (`scoping.pick_hostels`); `?h=all` clears it. Managers are always pinned to their own hostel, whatever `?h` says.
  - **Fees screen** (`/fees`): any month, with Paid / Partial / Unpaid counts and filter, collected vs. still-to-collect totals, overdue marker, search, WhatsApp reminder and Record fee per student.
  - **Security deposits:** a flat **Rs 5,000 for everyone** (org setting `security_deposit`; still stored per student). Collected as a `Payment` with `kind="deposit"` and no invoice, so it gets a receipt number, WhatsApp receipt, audit row and the same edit-approval rules. `/deposits` lists Collected / Partial / Not paid. "Deposits held" = deposit payments received from students still staying. The check-out refund uses the deposit actually received.
  - **Mess:** a **menu only** (no separate mess fee; it's inside the monthly fee). `MessMenu` stores hostel × weekday × meal. Owner and managers edit it; the owner can copy one menu to all hostels; changes are audited. Students see "Aaj ka khana" on their home screen and the full week at `/student/mess`.
  - Nav: owner = Home · Fees · Approvals · Complaints · More (Deposits, Mess, Audit, Hostels); manager = Home · Students · Fees · Deposits · Mess; student = Home · Mess menu.
- **2026-12-08: Phase 2 done.** 41 tests.
  - **Expenses** (`/expenses`): month + hostel + category view with totals, add with receipt photo (camera), ≤ limit auto-approved, above → owner Approvals (with receipt link / "no receipt" warning). The owner's own expenses are approved directly (audited). Edit/void = EditRequest (rule 3), shown in Approvals as "Change expense".
  - **Repairs** (`/repairs`): reported (student from their home, or staff with room number) → assign worker (or add a new one inline) → time in + before photo → time out + work done + parts/labour + after photo + bill → over limit = owner approval (Approvals shows before/after/bill links) → **confirmed only by the reporting student or the owner, never the manager** (rule 7; staff-reported jobs are confirmed by the owner). "Not fixed" sends it back to assigned. Reports: repeat problems (same room + type, 90 days), cost per hostel by month, cost per worker. Ticket files served via `/files/ticket/{id}/{issue|before|after|bill}` (students never get the bill).
  - **Daily report** (`/report/daily`): per hostel + total: fees cash/online, deposits, expenses (pending listed separately), "cash in hand change" = cash received − expenses, new students / check-outs, any past day; WhatsApp summary to the owner's number.
  - **Notices & rules** (`/notices`): owner posts to all hostels or one; managers only to their own hostel. Rules: owner edits all; managers edit only their own hostel's rules.
  - Nav: owner = Home · Fees · Approvals · Complaints · More; manager = Home · Students · Fees · Repairs · More; shared `/more` page (Daily report, Repairs/Fees, Expenses, Deposits, Mess, Notices & rules, Audit log for owner).
- **2026-12-09: Demo deployed on Railway** (trial: 30 days / $5 credit, no card): https://hostelhisab-production.up.railway.app, built from the `Dockerfile` on GitHub `toufeequeali14/hostelhisab` (private), auto-deploys on push to `main`. Variables: `SECRET_KEY`, `SESSION_HTTPS_ONLY=true`. No volume: each deploy/restart reseeds fresh demo data. Render needs a card on the free plan and Hugging Face Docker Spaces need PRO, so both are skipped for now (`render.yaml` kept for later). Local: `docker compose up --build`.
- **2026-12-09: Paid-by, payment dates, online payments (P8).** 50 tests.
  - **Paid by** on every fee/deposit payment (quick picks: Student khud / Father / Brother / Other), on the receipt, WhatsApp text, profile and fees list.
  - **Fees list:** each row shows "paid on <date>" and an expandable list of payments (date + time, method, paid by, received by, receipt link).
  - **Students pay online from the app** (`/student/pay`): pick month (oldest unpaid first), pick the owner's JazzCash / Easypaisa / bank account (org setting `payment_accounts`, copy button), type the amount (pre-filled with what's left), TXN ID or screenshot. **No full/partial choice:** the fee is fixed per student, so the invoice becomes partial/paid automatically. Can't claim more than balance minus claims already waiting.
  - **Only the owner verifies** ("Paise aa gaye" / "Not received" in Approvals); verify = `record_payment` (receipt + WhatsApp receipt + audit). Managers can't verify or see the screenshot. Seed: 3 waiting online payments (one partial).
- **2026-12-09: Tap-to-login demo accounts** on the login page (owner, each manager, 2 students, password shown), from org setting `demo_logins` written by the seed. Controlled by `DEMO_LOGINS` (default **true** for demos). **Must be set to `false` before any real hostel uses the app.** 52 tests.
- **2026-12-09: Owner-only Managers + Settings** (More menu). `/owner/managers`: only the owner makes someone a manager (name, phone, password >= 6, hostel), moves him, resets his password, or blocks him (`is_active=False` logs him out on the next request). Number already used by anyone = refused. `/owner/settings`: owner's JazzCash / Easypaisa / bank (shown on student Pay now; blank = hidden), approval limit, deposit for new students. All audited (password hash redacted, demo logins left out). 53 tests.
- **2026-12-22: Clean redesign + cash handover + night summary + assistant.** 59 tests.
  - **Look:** follows the user's design canvas (claude.ai artifact "HostelHisab clean screens"): Inter, canvas #F5F5F7, ink #1D1D1F, muted #6E6E73, blue #0071E3 pill buttons, navy #0A2540 photo heroes (`app/static/img/hostel.jpg`, `room.jpg`), white 18–22px cards, minimal words. Tailwind `brand` palette remapped to blue/navy so older screens follow. Done to design: sign in, student home, pay flow, owner home. Still old layout (new colours only): Approvals, Rooms, Reports, Record payment, Repairs.
  - **Student pay flow:** `/student/pay` (choose method: owner's configured accounts + cash) → `/student/pay/{method}` (account, copy buttons, "I have paid" → amount + screenshot/TXN) → `/student/pay/{id}/sent` ("One last step": wa.me to the owner's number; the text carries an owner-only link to the screenshot, since wa.me can't attach images).
  - **Cash handover** (`/cash`, model `CashHandover`, migration `d2e4f6a8b0c1`): expected = that day's cash received − approved expenses (same sum as the daily report), frozen when the manager submits; one per hostel per day, no edits; only the owner confirms the amount he counted. Owner home shows "Cash short", "Cash not handed over", "Cash to count".
  - **Night summary** (`/owner/summary`): text for 10 pm; demo = "Send to my WhatsApp" (wa.me). `notifications.send_whatsapp` is a stub for the WhatsApp Business API.
  - **Assistant** (`/owner/assistant`, owner nav "Ask"): Groq tool calling over fixed read-only tools in `app/services/assistant.py`, sources + links under each answer; keyword fallback when `GROQ_API_KEY` is empty or Groq fails. `GROQ_MODEL` default `llama-3.3-70b-versatile`. Owner nav is now Home · Fees · Approvals · Ask · More (Complaints moved to More and the home "Needs your attention" list).
- **2026-12-22 (later): every screen on the design.** 60 tests. Photo header on all inner pages (`room2.jpg` from the user's `img_1.png`, navy shade, "‹ Back", 32px title; `{% block action %}` for a header button). Rebuilt to the PDF: **Approvals** (icon + title + amount cards, Decline/Approve pills; online = "Not received"/"Received"), **Rooms** (`/hostels/{id}/students`: room grid with one bar per bed: green paid, orange due, red overdue, outline free; tap a room for its students and "Add student to free bed" → `?room_id=`), **Record payment** (student card, Full/Part, big amount, Paid with, "Handed over by", TXN/screenshot only for online), **Repairs** (Open/Done, + in header, 4-step progress, next-step button), new **Reports** (`/reports`: Today/This month, left after expenses, collected vs spent, in/out bars per hostel, Overdue with Remind). Owner nav = Home · Approvals · Reports · Ask · More (Fees moved to More).
- **2026-12-22 (later): English / Urdu.** 65 tests. All Roman Urdu removed (screens, WhatsApp texts, seed data, assistant examples). Wrap any text a person reads in `_()` (templates) or `t()` (Python, `app/i18n.py`); `{slots}` for data, e.g. `_("Room {n}", n=room.number)`. Urdu lives in `app/i18n_ur.py` (key = exact English); `tests/test_i18n.py` fails if a string has no Urdu or the slots differ. Language = `lang` cookie (1 year, survives log-out), set by `/lang/{en|ur}?next=`; middleware puts it in a contextvar so services (WhatsApp texts, flashes, assistant) follow it too. Urdu mode: `<html lang="ur" dir="rtl">`, Noto Nastaliq Urdu, Latin digits kept in Inter; month/day names translated by `localize_date` / the `localdate` filter. Use logical Tailwind classes (`ps-/pe-/ms-/me-/start-/end-/text-start/text-end`) so RTL lays out right; `.flip` mirrors chevrons. The assistant replies in Urdu script when the app is in Urdu.
- **2026-12-22 (later): Team roles, work log, scheduled daily report.** 72 tests. Migration `e3f5a7b9c1d2`.
  - **Roles:** owner gives roles at `/owner/team` (old `/owner/managers` redirects): Manager, Staff (permission ticks), Technician (trade; creates a linked `Worker`, so jobs assigned to that worker are his). All audited; blocking = untick "Can log in".
  - **Access:** routes use `require_perm(...)` / `require_team` / `require_boss`. Technician: `ops.ticket_for_user` allows only his own jobs; no student records (`get_student_or_403`). Complaint/online screenshots: owner + that student only; student photos: owner + manager only; expense receipts need `expenses`. Cash handover: manager or staff with `cash`.
  - **Team home** `/team` (staff/technician): Log work, My jobs (technician), tiles for permitted screens. Nav: Home · Log work · My work · More.
  - **Work log:** `/work/new` (area chips, text, up to 4 photos), `/work` report (Today / 7 days / This month, per person: entries, photos, jobs done, hours, open jobs, "Nothing sent"), photos at `/files/work/{id}/{i}`.
  - **Daily WhatsApp report:** owner picks the time in Settings (`report_time`, default 22:00; seed 20:00). `main.py` lifespan loop calls `summary.send_due` each minute (turn off with `REPORT_SCHEDULER=false`; `PUBLIC_URL` for links). The report now has a Work section. `notifications.send_whatsapp` is still a stub, so the day is marked "ready" and the owner taps "Send to my WhatsApp"; real auto-send needs the WhatsApp Business API.
  - **Assistant:** new tools `get_work_log`, `staff_performance` (+ keyword fallback for work/performance/cleaning).
  - **Seed:** technician Akram (Hostel-2, electrician, one assigned job), a sweeper per hostel (no permissions; the last one sends nothing today), an office assistant in Hostel-1 (fees, students, mess), 7 days of work entries with photos. Demo logins include Technician and Staff.
- **2026-12-22 (later): Screens in the design's order + help chat everywhere.** 79 tests.
  - **Owner home** follows design screen 3 exactly: hostel dropdown (top left) + menu (top right) → Collected today + month bar → Students paid / Remaining (`metrics.month_paid_count`) → Add student / Record payment / Add expense → "N things need attention" (opens `/owner/attention`, design 3a: Cash and fees first, then Waiting on you; rows from `owner.attention_rows`) → Empty beds / Open repairs.
  - **Menu** (`/more`, design 3b, every role, no bottom bar): profile card, then History (Payment history `/payments`, Expense history, Work report, Activity log), Money, Hostel, Manage (owner: Hostels and rooms, Team, Settings), Sign out. Students get My fee / Hostel groups. Opened from the ☰ in every header (student: avatar). Logout moved here.
  - **Bottom bars:** owner Home · Students · Approvals · Reports (design); manager Home · Payments · Students · Repairs; staff/technician Home · Log work · My work; students none (design 2). `/students` opens the rooms of the chosen hostel (hostel chips on Rooms); `/students/new` asks which hostel when "All" is chosen.
  - **Help chat** (`_help.html`, round button bottom-end on every screen, `POST /help/ask`): `services/guide.py` maps the words people use (English, Roman Urdu, Urdu) to the right tab or menu item **for that role** (students never learn owner screens; staff only their permitted ones). Owner questions without "where/how" go to the data assistant (which also has a `where_is` tool); students can ask "how much do I owe?". `tests/test_i18n.py` checks every guide answer has Urdu.
  - **Manager home** (`/manager`, `staff/manager_home.html`) uses the owner's order: hostel + menu → Collected today → Students paid / Remaining → Record payment / Add student / Add expense → To do (make this month's fees, cash not handed over, hand over today's cash, overdue fees, change requests waiting for the owner) → Empty beds / Open repairs → Today's payments. 80 tests.
  - **Help is an "Ask" card at the bottom of every signed-in screen** (`_help_card.html`, included by `base.html` after the content; `{% block help_cls %}` insets it on edge-to-edge pages): title, question box and suggestion chips; asking opens the chat sheet (`_help.html`) so the conversation continues. Not on the sign-in screen, not on the full Ask page. 81 tests.

