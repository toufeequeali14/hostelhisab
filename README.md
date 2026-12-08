# HostelHisab

Hostel fee, payment and records app for hostel owners. The owner sees everything; managers can't delete records or change money entries without approval; students can report "Maine fee de di hai" straight to the owner.

Stack: FastAPI · SQLModel · Alembic · Jinja2 + HTMX + Tailwind (CDN) · PWA. See `CLAUDE.md` for the full spec.

## Live demo

**https://hostelhisab-production.up.railway.app** (Railway; opens on any phone, HTTPS, "Add to Home Screen" works).
Deploys automatically when `main` is pushed to GitHub. Each deploy/restart starts with fresh demo data.

## Quick start with Docker (recommended)

```powershell
docker compose up --build
```

- First start: creates the database and the demo data (takes about a minute). Later starts keep your data (it lives in the `hostel-data` Docker volume).
- Open **http://localhost:8000** on this laptop.
- Fresh demo data ("today" numbers): `docker compose exec web python -m app.seed --reset`, then `docker compose restart`.
- Stop: `Ctrl+C`, or `docker compose down` (data is kept; `docker compose down -v` deletes it).

### Open on your phone (same Wi-Fi)

One time only: right-click **`scripts/allow-phone-access.ps1`** → *Run with PowerShell* **as Administrator**. It marks your home Wi-Fi as *Private*, allows port 8000 on private networks only, and prints the phone URL.
After that, open `http://<laptop IP>:8000` on the phone. The laptop IP can change from day to day; `scripts/phone-url.ps1` prints the current one.

## Setup without Docker (Windows, PowerShell)

```powershell
uv venv venv --python 3.12          # or: py -3.12 -m venv venv
uv pip install --python venv\Scripts\python.exe -r requirements.txt
copy .env.example .env              # then set SECRET_KEY and HOSTEL_NAMES
```

## Database + demo data

```powershell
venv\Scripts\python -m app.seed --reset   # SQLite: wipes hostel.db, runs migrations, seeds
```

`HOSTEL_NAMES` in `.env` (comma-separated) controls how many hostels are created: 1 or more.

Migrations only (no seed): `venv\Scripts\alembic upgrade head`
New migration after changing `app/models.py`: `venv\Scripts\alembic revision --autogenerate -m "msg"`

## Run

```powershell
venv\Scripts\python -m uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Open http://localhost:8000. To test on your phone on the same Wi-Fi, open `http://<your-PC-IP>:8000` (find the IP with `ipconfig`; allow Python through Windows Firewall if prompted).

## Demo logins

Password for all: **`demo1234`**. You can type phone numbers with or without dashes.

| Role | Phone |
|---|---|
| Owner | 0300-1234567 |
| Manager, IBH Boys Hostel-1 / 2 / 3 | 0311-0001001 / 0311-0001002 / 0311-0001003 |
| Student, Hostel-1 (unpaid this month, no complaint) | 0333-5000001 |
| Student, Hostel-1 (has an open complaint) | 0333-5000002 |

(The seed script prints the full list with names. Run `python -m app.seed --reset` before each demo so "today" figures are fresh.)

## Demo script (under 2 minutes)

1. **Owner** (0300-1234567): the dashboard shows today's cash/online, month progress, the red "Maine fee de di hai" alert, overdue fees, and all 3 hostels.
2. **Manager Hostel-1** (0311-0001001): Students → pick someone with dues → **Record fee** → Save → **Send WhatsApp receipt**.
3. **Theft case.** Log in as **student 0333-5000001**, who sees **UNPAID** → **Maine fee de di hai** → Send. Log in as the owner: the alert now shows that student. As the manager: Complaints isn't in the menu, and `/owner/complaints` gives 403.
4. **Edit approval.** As the manager, open a payment on a student profile → ✏️ → change the amount → *Send to owner*. As the owner: **Approvals** → shows the old → new amount and the red "reduces cash" warning → Approve → **Audit log** shows request, approval and the before/after change.
5. **Who has paid?** As the owner, tap **Fees**, then pick a hostel chip (All / Hostel-1 / -2 / -3) and **Unpaid**, and send a WhatsApp reminder. **More → Security deposits** shows who hasn't paid the Rs 5,000 deposit (tap **Collect** to record it with a receipt). **More → Mess menu** shows today's food in every hostel; pick a hostel to edit its week.
6. **Repair Rs 8,000** is already waiting in Approvals (AC compressor, Hostel-2). For the full flow live: as the manager, **Repairs → Report problem** → assign worker → *Time in* (take a before photo) → *Time out* with parts + labour over Rs 5,000, after photo and bill photo → owner sees it in **Approvals** with the photos. Only the student who reported it, or the owner, can mark it fixed.
7. **Student confirms a repair.** Student 0333-5000001 sees **"Kya theek ho gaya?"** for their fan repair, so the manager can't close a job that isn't really fixed.
8. **Daily report.** **More → Daily report** shows today's cash, online and expenses per hostel. **Send report on WhatsApp**.
9. **Pay online (student).** Student 0333-5000001 → **Pay now** → month, the owner's JazzCash / Easypaisa / bank (Copy button) → type 15000 (shows "Partial: Rs 2,000 will still be due") → TXN ID → Send. Owner → **Approvals → Online payments to verify** → **Paise aa gaye** → receipt + WhatsApp. The month now shows **Partial** by itself.
10. **When and who paid.** Owner → **Fees → Paid** → tap "1 payment · last …" on any row: date and time, method, **paid by** (e.g. Father - …), received by, receipt.

## Tests & lint

```powershell
venv\Scripts\python -m pytest -q
venv\Scripts\ruff check app tests
```

## Project layout

```
app/
  main.py           app, middleware, error handlers, PWA routes
  config.py         settings (.env)
  db.py             engine + session
  models.py         all tables (money = integer rupees, aware UTC timestamps)
  auth.py           bcrypt hashing, session login, role guards
  scoping.py        which hostels/students a user may access (use for every query)
  audit_guard.py    DB triggers: audit log is append-only
  services/         audit, fees, metrics, approvals, mess, notifications (wa.me links), storage
  routers/          auth, owner, staff (owner+manager), money (fees/deposits lists), mess, student, files
  templates/        base mobile layout + pages
  static/           manifest.json, sw.js, icons
  seed.py           demo data
alembic/            migrations
tests/              access + anti-theft rule tests
```
