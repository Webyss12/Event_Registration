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
    CHECK (end_time > start_time)
);

CREATE TABLE IF NOT EXISTS registrations (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      INTEGER NOT NULL REFERENCES events(id),
    full_name     TEXT    NOT NULL,
    email         TEXT    NOT NULL,            -- stored lowercase
    mobile        TEXT    NOT NULL,
    ticket_code   TEXT    NOT NULL UNIQUE,
    registered_at TEXT    NOT NULL,            -- UTC, ISO 8601
    UNIQUE (event_id, email)
);
CREATE INDEX IF NOT EXISTS idx_registrations_event ON registrations(event_id);

CREATE TABLE IF NOT EXISTS staff (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS check_ins (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    registration_id INTEGER NOT NULL UNIQUE REFERENCES registrations(id),
    checked_in_at   TEXT    NOT NULL,          -- UTC, ISO 8601
    checked_in_by   INTEGER REFERENCES staff(id)
);

-- The database refuses to exceed capacity even if application code is wrong.
CREATE TRIGGER IF NOT EXISTS registrations_capacity_guard
BEFORE INSERT ON registrations
WHEN (SELECT COUNT(*) FROM registrations WHERE event_id = NEW.event_id)
     >= (SELECT capacity FROM events WHERE id = NEW.event_id)
BEGIN
    SELECT RAISE(ABORT, 'event_full');
END;

-- The first check-in time can never be rewritten.
CREATE TRIGGER IF NOT EXISTS check_ins_immutable
BEFORE UPDATE ON check_ins
BEGIN
    SELECT RAISE(ABORT, 'check_in_is_immutable');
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
                "Makerspace Room, Cebu City", 40,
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
