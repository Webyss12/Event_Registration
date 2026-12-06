"""All SQL lives here. Routes call these functions."""
import re
import secrets
import sqlite3
from dataclasses import dataclass

from .utils import event_end_dt, normalize_mobile, now_manila, utc_now_iso

# No 0/O, 1/I/L so codes are easy to read aloud and type.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"


# ---------- events ----------

_EVENT_SELECT = """
    SELECT e.*, (SELECT COUNT(*) FROM registrations r WHERE r.event_id = e.id) AS registered
    FROM events e
"""


def _decorate(row) -> dict:
    event = dict(row)
    event["spots_left"] = max(event["capacity"] - event["registered"], 0)
    event["is_full"] = event["spots_left"] == 0
    event["ended"] = event_end_dt(event) < now_manila()
    return event


def list_events(db) -> list[dict]:
    rows = db.execute(_EVENT_SELECT + " ORDER BY e.event_date, e.start_time").fetchall()
    return [_decorate(r) for r in rows]


def get_event(db, event_id: int) -> dict | None:
    row = db.execute(_EVENT_SELECT + " WHERE e.id = ?", (event_id,)).fetchone()
    return _decorate(row) if row else None


# ---------- registration ----------

@dataclass
class RegResult:
    status: str  # ok, duplicate, full, ended, not_found
    ticket_code: str | None = None


def ticket_prefix(title: str) -> str:
    initials = "".join(w[0].upper() for w in re.findall(r"[A-Za-z]+", title))
    return initials[:4] or "EVT"


def _new_code(title: str) -> str:
    return ticket_prefix(title) + "-" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))


def _rollback(db) -> None:
    if db.in_transaction:
        db.execute("ROLLBACK")


def register(db, event_id: int, full_name: str, email: str, mobile: str) -> RegResult:
    """Check and insert inside one write transaction.

    BEGIN IMMEDIATE takes SQLite's write lock before we count, so two people
    registering for the last spot cannot both succeed. The capacity trigger and
    UNIQUE constraints in the schema are the second line of defense.
    """
    for _attempt in range(5):  # retry only on the rare ticket-code collision
        db.execute("BEGIN IMMEDIATE")
        try:
            event = db.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
            if event is None:
                _rollback(db)
                return RegResult("not_found")
            if event_end_dt(event) < now_manila():
                _rollback(db)
                return RegResult("ended")
            if db.execute(
                "SELECT 1 FROM registrations WHERE event_id = ? AND email = ?", (event_id, email)
            ).fetchone():
                _rollback(db)
                return RegResult("duplicate")
            count = db.execute(
                "SELECT COUNT(*) FROM registrations WHERE event_id = ?", (event_id,)
            ).fetchone()[0]
            if count >= event["capacity"]:
                _rollback(db)
                return RegResult("full")

            code = _new_code(event["title"])
            db.execute(
                "INSERT INTO registrations (event_id, full_name, email, mobile, ticket_code, registered_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (event_id, full_name, email, mobile, code, utc_now_iso()),
            )
            db.execute("COMMIT")
            return RegResult("ok", code)
        except sqlite3.IntegrityError as exc:
            _rollback(db)
            message = str(exc)
            if "ticket_code" in message:
                continue
            if "event_full" in message:
                return RegResult("full")
            if "email" in message:
                return RegResult("duplicate")
            raise
        except Exception:
            _rollback(db)
            raise
    raise RuntimeError("Could not generate a unique ticket code")


# ---------- tickets ----------

_TICKET_SELECT = """
    SELECT r.id AS registration_id, r.full_name, r.email, r.mobile, r.ticket_code, r.registered_at,
           e.id AS event_id, e.title, e.event_date, e.start_time, e.end_time, e.venue
    FROM registrations r JOIN events e ON e.id = r.event_id
"""


def get_ticket_by_code(db, code: str):
    return db.execute(_TICKET_SELECT + " WHERE r.ticket_code = ?", ((code or "").strip().upper(),)).fetchone()


def find_ticket(db, code: str, contact: str):
    """Ticket code plus the email or mobile used to register. None if no exact match."""
    code = (code or "").strip().upper()
    contact = (contact or "").strip()
    if not code or not contact:
        return None
    return db.execute(
        _TICKET_SELECT + " WHERE r.ticket_code = ? AND (r.email = ? OR r.mobile = ?)",
        (code, contact.lower(), normalize_mobile(contact)),
    ).fetchone()


# ---------- staff ----------

def get_staff(db, staff_id: int):
    return db.execute("SELECT * FROM staff WHERE id = ?", (staff_id,)).fetchone()


def get_staff_by_username(db, username: str):
    return db.execute("SELECT * FROM staff WHERE username = ?", (username,)).fetchone()


# ---------- check-in ----------

@dataclass
class CheckInResult:
    status: str  # checked_in, already, invalid
    full_name: str | None = None
    ticket_code: str | None = None
    checked_in_at: str | None = None


def check_in(db, event_id: int, code: str, staff_id: int) -> CheckInResult:
    code = (code or "").strip().upper()
    reg = db.execute(
        "SELECT id, full_name, ticket_code FROM registrations WHERE ticket_code = ? AND event_id = ?",
        (code, event_id),
    ).fetchone()
    if reg is None:
        return CheckInResult("invalid")

    db.execute("BEGIN IMMEDIATE")
    try:
        # UNIQUE(registration_id) makes a repeat insert a no-op, so the
        # original timestamp is never overwritten, even with two scanners.
        cur = db.execute(
            "INSERT OR IGNORE INTO check_ins (registration_id, checked_in_at, checked_in_by) VALUES (?, ?, ?)",
            (reg["id"], utc_now_iso(), staff_id),
        )
        is_new = cur.rowcount == 1
        stamp = db.execute(
            "SELECT checked_in_at FROM check_ins WHERE registration_id = ?", (reg["id"],)
        ).fetchone()["checked_in_at"]
        db.execute("COMMIT")
    except Exception:
        _rollback(db)
        raise
    return CheckInResult("checked_in" if is_new else "already", reg["full_name"], reg["ticket_code"], stamp)


# ---------- attendee list ----------

def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_attendees(db, event_id: int, query: str = ""):
    sql = """
        SELECT r.full_name, r.email, r.mobile, r.ticket_code, r.registered_at, c.checked_in_at
        FROM registrations r LEFT JOIN check_ins c ON c.registration_id = r.id
        WHERE r.event_id = ?
    """
    params: list = [event_id]
    query = (query or "").strip()
    if query:
        pattern = f"%{_like_escape(query)}%"
        sql += " AND (r.full_name LIKE ? ESCAPE '\\' OR r.ticket_code LIKE ? ESCAPE '\\')"
        params += [pattern, pattern]
    sql += " ORDER BY r.registered_at DESC, r.id DESC"
    return db.execute(sql, params).fetchall()


def event_totals(db, event_id: int) -> dict:
    registered = db.execute("SELECT COUNT(*) FROM registrations WHERE event_id = ?", (event_id,)).fetchone()[0]
    checked_in = db.execute(
        "SELECT COUNT(*) FROM check_ins c JOIN registrations r ON r.id = c.registration_id WHERE r.event_id = ?",
        (event_id,),
    ).fetchone()[0]
    return {"registered": registered, "checked_in": checked_in}
