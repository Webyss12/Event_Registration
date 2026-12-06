# Event Registration and QR Ticketing System

Flask + SQLite. Attendees register for an event, get a ticket with a QR code, and
show it to staff, who check them in.

## Features

- Event list and details in Cebu time (Asia/Manila), with spots left calculated from the database
- Registration with server-side validation, duplicate-email blocking, and capacity checks inside a transaction
- Ticket page with QR code (phone-friendly) and ticket retrieval by code plus email or mobile
- Staff sign-in, check-in screen (green / yellow / red results), and attendee list with search

## Setup

Requires Python 3.10 or newer.

```bash
# 1. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1

# 2. Install packages
pip install -r requirements.txt

# 3. Create your local config
cp .env.example .env               # Windows: copy .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"
# paste the output after SECRET_KEY= in .env

# 4. Create the database, sample events, and the demo staff account
flask --app run init-db

# 5. Run
python run.py
```

Open http://127.0.0.1:5000

## Demo staff login (local testing only)

| Username | Password |
| --- | --- |
| `staff` | `ChangeMe-Demo-2026` |

Change these in `.env` (`DEMO_STAFF_USERNAME`, `DEMO_STAFF_PASSWORD`) before running
`init-db`, or add a real account with `flask --app run create-staff <username>`.
Never use the demo password anywhere that is reachable from the internet.

## Database

SQLite file at `instance/events.db` (override with `DATABASE_PATH`). `init-db` is safe to
run more than once. Sample event dates are set relative to the day you run it, and one is
already in the past so you can see the Ended state. To start over, delete the file and run
`init-db` again.

Rules enforced by the database itself: foreign keys (on for every connection),
`UNIQUE(event_id, email)`, unique `ticket_code`, one check-in row per registration,
a trigger that refuses inserts beyond capacity, and a trigger that blocks edits to a check-in time.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```

## Manual test pass (desktop and phone)

1. Register for Cebu Dev Meetup 2026 and confirm the ticket and QR appear.
2. Check it at 360px wide using browser dev tools device mode, or on a phone.
3. Sign in as staff, pick the event, type the ticket code, and check in. Submit it again and confirm the original time is shown.
4. Try a made-up code and a code from the other event. Both must show Invalid ticket.

## Security notes

- Secrets come from `.env`, which is git-ignored. Nothing secret is in the code.
- CSRF tokens on every form. Rate limits on login, registration, ticket lookup, and check-in.
- Passwords are stored as Werkzeug hashes. Staff routes are protected server-side with Flask-Login.
- Content Security Policy, X-Frame-Options, nosniff, and a referrer policy on every response.
- Session cookies are HttpOnly and SameSite=Lax. Set `APP_ENV=production` behind HTTPS to also turn on Secure cookies and HSTS.
- Debug mode is off unless `FLASK_DEBUG=1`, and is ignored in production.
- The ticket page opens only for a browser that just registered or verified the ticket.
- Before any public deployment: serve over HTTPS, use a production server such as gunicorn or waitress, and use a shared rate-limit store.

## Project layout

```
app/
  __init__.py          app factory, security headers, error pages
  extensions.py        CSRF, rate limiter, login manager
  database.py          schema, connections, seed data, CLI commands
  models.py            all SQL: events, registration transaction, check-in, lists
  attendee_routes.py   events, registration, ticket, ticket retrieval
  staff_routes.py      login, check-in, attendee list
  auth.py              staff authentication helpers
  qr.py                QR code generation
  utils.py             Cebu time helpers and validation
  templates/  static/
tests/
config.py  run.py  requirements.txt  .env.example
```
