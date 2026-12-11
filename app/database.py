"""SQLite connection handling, schema, and demo data."""
import sqlite3
from datetime import timedelta
from pathlib import Path

import click
from flask import current_app, g
from werkzeug.security import generate_password_hash

from .utils import now_manila

SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    title       TEXT    NOT NULL,
    description TEXT    NOT NULL,
    event_date  TEXT    NOT NULL,              -- YYYY-MM-DD, Cebu time
    start_time  TEXT    NOT NULL,              -- HH:MM, Cebu time
    end_time    TEXT    NOT NULL,              -- HH:MM, Cebu time
    venue       TEXT    NOT NULL,
    capacity    INTEGER NOT NULL CHECK (capacity > 0),
    status      TEXT    NOT NULL DEFAULT 'published'
                CHECK (status IN ('draft', 'published', 'closed')),
    CHECK (end_time > start_time)
);

CREATE TABLE IF NOT EXISTS staff (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS registrations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      INTEGER NOT NULL REFERENCES events(id),
    full_name     TEXT    NOT NULL,
    email         TEXT    NOT NULL,            -- stored lowercase
    mobile        TEXT    NOT NULL,
    ticket_code   TEXT    NOT NULL UNIQUE,
    status        TEXT    NOT NULL DEFAULT 'confirmed'
                  CHECK (status IN ('confirmed', 'waitlisted', 'cancelled')),
    registered_at TEXT    NOT NULL,            -- UTC, ISO 8601
    cancelled_at  TEXT,
    cancelled_by  INTEGER REFERENCES staff(id) -- NULL means the attendee cancelled
);
CREATE INDEX IF NOT EXISTS idx_registrations_event ON registrations(event_id, status);

-- One live registration per email per event. A cancelled one does not block a new one.
CREATE UNIQUE INDEX IF NOT EXISTS uq_registrations_active_email
    ON registrations(event_id, email) WHERE status != 'cancelled';

CREATE TABLE IF NOT EXISTS check_ins (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    registration_id INTEGER NOT NULL REFERENCES registrations(id),
    checked_in_at   TEXT    NOT NULL,          -- UTC, ISO 8601
    checked_in_by   INTEGER REFERENCES staff(id),
    undone_at       TEXT,                      -- set when staff undo a mistaken check-in
    undone_by       INTEGER REFERENCES staff(id),
    CHECK ((undone_at IS NULL) = (undone_by IS NULL))
);
-- Only one ACTIVE check-in per registration. Undone rows stay as history.
CREATE UNIQUE INDEX IF NOT EXISTS uq_check_ins_active
    ON check_ins(registration_id) WHERE undone_at IS NULL;

-- Confirmed registrations can never exceed capacity (new sign-ups)...
CREATE TRIGGER IF NOT EXISTS registrations_capacity_guard
BEFORE INSERT ON registrations
WHEN NEW.status = 'confirmed'
 AND (SELECT COUNT(*) FROM registrations WHERE event_id = NEW.event_id AND status = 'confirmed')
     >= (SELECT capacity FROM events WHERE id = NEW.event_id)
BEGIN
    SELECT RAISE(ABORT, 'event_full');
END;

-- ...or when a waitlisted person is promoted.
CREATE TRIGGER IF NOT EXISTS registrations_capacity_guard_update
BEFORE UPDATE OF status ON registrations
WHEN NEW.status = 'confirmed' AND OLD.status != 'confirmed'
 AND (SELECT COUNT(*) FROM registrations WHERE event_id = NEW.event_id AND status = 'confirmed')
     >= (SELECT capacity FROM events WHERE id = NEW.event_id)
BEGIN
    SELECT RAISE(ABORT, 'event_full');
END;

-- A cancelled registration stays cancelled.
CREATE TRIGGER IF NOT EXISTS registrations_cancel_is_final
BEFORE UPDATE OF status ON registrations
WHEN OLD.status = 'cancelled' AND NEW.status != 'cancelled'
BEGIN
    SELECT RAISE(ABORT, 'cancelled_is_final');
END;

-- Checked-in registrations cannot be cancelled.
CREATE TRIGGER IF NOT EXISTS registrations_no_cancel_after_check_in
BEFORE UPDATE OF status ON registrations
WHEN NEW.status = 'cancelled'
 AND EXISTS (SELECT 1 FROM check_ins WHERE registration_id = OLD.id AND undone_at IS NULL)
BEGIN
    SELECT RAISE(ABORT, 'already_checked_in');
END;

-- Only confirmed registrations can be checked in.
CREATE TRIGGER IF NOT EXISTS check_ins_confirmed_only
BEFORE INSERT ON check_ins
WHEN (SELECT status FROM registrations WHERE id = NEW.registration_id) != 'confirmed'
BEGIN
    SELECT RAISE(ABORT, 'not_confirmed');
END;

-- A check-in row can only be changed by marking it undone (once).
CREATE TRIGGER IF NOT EXISTS check_ins_immutable
BEFORE UPDATE ON check_ins
WHEN NEW.registration_id != OLD.registration_id
  OR NEW.checked_in_at != OLD.checked_in_at
  OR NEW.checked_in_by IS NOT OLD.checked_in_by
  OR OLD.undone_at IS NOT NULL
BEGIN
    SELECT RAISE(ABORT, 'check_in_is_immutable');
END;

-- Capacity cannot be lowered below the people already confirmed.
CREATE TRIGGER IF NOT EXISTS events_capacity_floor
BEFORE UPDATE OF capacity ON events
WHEN NEW.capacity < (SELECT COUNT(*) FROM registrations WHERE event_id = OLD.id AND status = 'confirmed')
BEGIN
    SELECT RAISE(ABORT, 'capacity_below_registered');
END;
"""


def connect(path: str) -> sqlite3.Connection:
    """Open a connection with foreign keys enforced.

    isolation_level=None means Python does not open transactions behind our back,
    so models.py can use explicit BEGIN IMMEDIATE ... COMMIT.
    """
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_db() -> sqlite3.Connection:
    if "db" not in g:
        g.db = connect(current_app.config["DATABASE"])
    return g.db


def close_db(_exc=None) -> None:
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_schema(db: sqlite3.Connection) -> None:
    cols = [r["name"] for r in db.execute("PRAGMA table_info(events)")]
    if cols and "status" not in cols:
        raise click.ClickException(
            "This database was created before Level 2. Delete instance/events.db "
            "and run init-db again (the old data was only test data)."
        )
    db.executescript(SCHEMA)


def seed_demo_data(db: sqlite3.Connection, staff_username: str, staff_password: str) -> None:
    """Idempotent. Event dates are relative to the day you seed."""
    if db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0:
        today = now_manila().date()
        events = [
            (
                "Cebu Dev Meetup 2026",
                "An evening for Cebu developers to meet, share what they are building, "
                "and swap notes. Expect three short talks followed by open networking.",
                (today + timedelta(days=14)).isoformat(), "18:00", "21:00",
                "Community Hall, Cebu IT Park, Cebu City", 30,
            ),
            (
                "Visayas Hardware Hack Night",
                "Bring an ESP32, Arduino, or any board you are stuck on. "
                "Work on it alongside other builders and get help debugging.",
                (today + timedelta(days=30)).isoformat(), "17:30", "21:30",
                "Makerspace Room, Cebu City", 2,
            ),
            (
                "Intro to Flask Workshop",
                "A hands-on beginner session covering routes, templates, and SQLite.",
                (today - timedelta(days=7)).isoformat(), "13:00", "16:00",
                "Computer Lab 2, Cebu City", 25,
            ),
        ]
        db.executemany(
            "INSERT INTO events (title, description, event_date, start_time, end_time, venue, capacity) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            events,
        )
    create_staff(db, staff_username, staff_password)


def create_staff(db: sqlite3.Connection, username: str, password: str) -> bool:
    """Returns True if created, False if the username already exists."""
    cur = db.execute(
        "INSERT OR IGNORE INTO staff (username, password_hash) VALUES (?, ?)",
        (username, generate_password_hash(password)),
    )
    return cur.rowcount == 1


def init_app(app) -> None:
    app.teardown_appcontext(close_db)
    app.cli.add_command(init_db_command)
    app.cli.add_command(create_staff_command)


@click.command("init-db")
def init_db_command():
    """Create tables and add sample events and the demo staff account."""
    db = get_db()
    init_schema(db)
    seed_demo_data(db, current_app.config["DEMO_STAFF_USERNAME"], current_app.config["DEMO_STAFF_PASSWORD"])
    click.echo(f"Database ready at {current_app.config['DATABASE']}")


@click.command("create-staff")
@click.argument("username")
@click.password_option()
def create_staff_command(username, password):
    """Create a staff account."""
    db = get_db()
    init_schema(db)
    if create_staff(db, username, password):
        click.echo(f"Created staff account '{username}'.")
    else:
        click.echo(f"A staff account named '{username}' already exists.")
