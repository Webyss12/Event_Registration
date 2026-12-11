"""All SQL lives here. Routes call these functions."""
import re
import secrets
import sqlite3
from dataclasses import dataclass

from .utils import (event_end_dt, event_start_dt, normalize_mobile, now_manila,
                    utc_now_iso)

# No 0/O, 1/I/L so codes are easy to read aloud and type.
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"

ACTIVE_CHECK_IN = "c.undone_at IS NULL"


def _rollback(db) -> None:
    if db.in_transaction:
        db.execute("ROLLBACK")


# ---------- events ----------

_EVENT_SELECT = """
    SELECT e.*,
      (SELECT COUNT(*) FROM registrations r WHERE r.event_id = e.id AND r.status = 'confirmed')  AS registered,
      (SELECT COUNT(*) FROM registrations r WHERE r.event_id = e.id AND r.status = 'waitlisted') AS waitlisted
    FROM events e
"""


def _decorate(row) -> dict:
    event = dict(row)
    event["spots_left"] = max(event["capacity"] - event["registered"], 0)
    event["is_full"] = event["spots_left"] == 0
    event["ended"] = event_end_dt(event) < now_manila()
    event["started"] = event_start_dt(event) <= now_manila()
    return event


def list_events(db, published_only: bool = False) -> list[dict]:
    sql = _EVENT_SELECT
    if published_only:
        sql += " WHERE e.status = 'published'"
    rows = db.execute(sql + " ORDER BY e.event_date, e.start_time").fetchall()
    return [_decorate(r) for r in rows]


def get_event(db, event_id: int) -> dict | None:
    row = db.execute(_EVENT_SELECT + " WHERE e.id = ?", (event_id,)).fetchone()
    return _decorate(row) if row else None


def create_event(db, data: dict) -> int:
    cur = db.execute(
        "INSERT INTO events (title, description, event_date, start_time, end_time, venue, capacity, status) "
        "VALUES (:title, :description, :event_date, :start_time, :end_time, :venue, :capacity, :status)",
        data,
    )
    return cur.lastrowid


def update_event(db, event_id: int, data: dict) -> str:
    """Returns 'ok' or 'capacity_below_registered'."""
    try:
        db.execute(
            "UPDATE events SET title=:title, description=:description, event_date=:event_date, "
            "start_time=:start_time, end_time=:end_time, venue=:venue, capacity=:capacity, status=:status "
            "WHERE id=:id",
            {**data, "id": event_id},
        )
    except sqlite3.IntegrityError as exc:
        if "capacity_below_registered" in str(exc):
            return "capacity_below_registered"
        raise
    return "ok"


def close_event(db, event_id: int) -> None:
    db.execute("UPDATE events SET status = 'closed' WHERE id = ?", (event_id,))


# ---------- registration and waitlist ----------

@dataclass
class RegResult:
    # ok, duplicate, full, not_full, closed, ended, not_found
    status: str
    ticket_code: str | None = None


def ticket_prefix(title: str) -> str:
    initials = "".join(w[0].upper() for w in re.findall(r"[A-Za-z]+", title))
    return initials[:4] or "EVT"


def _new_code(title: str) -> str:
    return ticket_prefix(title) + "-" + "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))


def register(db, event_id: int, full_name: str, email: str, mobile: str, waitlist: bool = False) -> RegResult:
    """Check and insert inside one write transaction.

    BEGIN IMMEDIATE takes SQLite's write lock before we count, so two people
    taking the last spot cannot both succeed. The triggers and UNIQUE indexes
    in the schema are the second line of defense.

    waitlist=False: needs a free spot, creates a confirmed registration.
    waitlist=True:  only allowed while the event is full, creates a waitlisted one.
    """
    new_status = "waitlisted" if waitlist else "confirmed"
    for _attempt in range(5):  # retry only on the rare ticket-code collision
        db.execute("BEGIN IMMEDIATE")
        try:
            event = db.execute("SELECT * FROM events WHERE id = ?", (event_id,)).fetchone()
            if event is None or event["status"] == "draft":
                _rollback(db)
                return RegResult("not_found")
            if event["status"] == "closed":
                _rollback(db)
                return RegResult("closed")
            if event_end_dt(event) < now_manila():
                _rollback(db)
                return RegResult("ended")
            if db.execute(
                "SELECT 1 FROM registrations WHERE event_id = ? AND email = ? AND status != 'cancelled'",
                (event_id, email),
            ).fetchone():
                _rollback(db)
                return RegResult("duplicate")

            confirmed = db.execute(
                "SELECT COUNT(*) FROM registrations WHERE event_id = ? AND status = 'confirmed'", (event_id,)
            ).fetchone()[0]
            is_full = confirmed >= event["capacity"]
            if waitlist and not is_full:
                _rollback(db)
                return RegResult("not_full")
            if not waitlist and is_full:
                _rollback(db)
                return RegResult("full")

            code = _new_code(event["title"])
            db.execute(
                "INSERT INTO registrations (event_id, full_name, email, mobile, ticket_code, status, registered_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (event_id, full_name, email, mobile, code, new_status, utc_now_iso()),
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


def waitlist_position(db, registration_id: int, event_id: int) -> int:
    """1 = next in line. Order is the order people joined."""
    return db.execute(
        "SELECT COUNT(*) FROM registrations WHERE event_id = ? AND status = 'waitlisted' AND id <= ?",
        (event_id, registration_id),
    ).fetchone()[0]


@dataclass
class PromoteResult:
    status: str  # ok, no_spot, empty
    full_name: str | None = None
    ticket_code: str | None = None


def promote_next(db, event_id: int) -> PromoteResult:
    """Confirm the first person on the waitlist, if a spot is open."""
    db.execute("BEGIN IMMEDIATE")
    try:
        event = db.execute("SELECT capacity FROM events WHERE id = ?", (event_id,)).fetchone()
        confirmed = db.execute(
            "SELECT COUNT(*) FROM registrations WHERE event_id = ? AND status = 'confirmed'", (event_id,)
        ).fetchone()[0]
        if event is None or confirmed >= event["capacity"]:
            _rollback(db)
            return PromoteResult("no_spot")
        nxt = db.execute(
            "SELECT id, full_name, ticket_code FROM registrations "
            "WHERE event_id = ? AND status = 'waitlisted' ORDER BY id LIMIT 1",
            (event_id,),
        ).fetchone()
        if nxt is None:
            _rollback(db)
            return PromoteResult("empty")
        db.execute("UPDATE registrations SET status = 'confirmed' WHERE id = ?", (nxt["id"],))
        db.execute("COMMIT")
        return PromoteResult("ok", nxt["full_name"], nxt["ticket_code"])
    except sqlite3.IntegrityError as exc:
        _rollback(db)
        if "event_full" in str(exc):
            return PromoteResult("no_spot")
        raise
    except Exception:
        _rollback(db)
        raise


# ---------- cancel ----------

def get_registration(db, registration_id: int):
    return db.execute(
        "SELECT id, event_id, full_name, ticket_code, status FROM registrations WHERE id = ?",
        (registration_id,),
    ).fetchone()


def cancel_registration(db, registration_id: int, staff_id: int | None = None) -> str:
    """Returns cancelled, already_cancelled, checked_in, or not_found.

    staff_id is None when the attendee cancels their own registration.
    Cancelling a confirmed registration frees one spot automatically,
    because capacity only counts confirmed registrations.
    """
    db.execute("BEGIN IMMEDIATE")
    try:
        reg = db.execute("SELECT id, status FROM registrations WHERE id = ?", (registration_id,)).fetchone()
        if reg is None:
            _rollback(db)
            return "not_found"
        if reg["status"] == "cancelled":
            _rollback(db)
            return "already_cancelled"
        if db.execute(
            "SELECT 1 FROM check_ins WHERE registration_id = ? AND undone_at IS NULL", (registration_id,)
        ).fetchone():
            _rollback(db)
            return "checked_in"
        db.execute(
            "UPDATE registrations SET status = 'cancelled', cancelled_at = ?, cancelled_by = ? WHERE id = ?",
            (utc_now_iso(), staff_id, registration_id),
        )
        db.execute("COMMIT")
        return "cancelled"
    except sqlite3.IntegrityError as exc:
        _rollback(db)
        if "already_checked_in" in str(exc):
            return "checked_in"
        raise
    except Exception:
        _rollback(db)
        raise


# ---------- tickets ----------

_TICKET_SELECT = """
    SELECT r.id AS registration_id, r.full_name, r.email, r.mobile, r.ticket_code, r.registered_at, r.status,
           (SELECT COUNT(*) FROM check_ins c WHERE c.registration_id = r.id AND c.undone_at IS NULL) AS checked_in,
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


# ---------- check-in and undo ----------

@dataclass
class CheckInResult:
    status: str  # checked_in, already, invalid, waitlisted, cancelled
    full_name: str | None = None
    ticket_code: str | None = None
    checked_in_at: str | None = None
    registration_id: int | None = None


def check_in(db, event_id: int, code: str, staff_id: int) -> CheckInResult:
    code = (code or "").strip().upper()
    reg = db.execute(
        "SELECT id, full_name, ticket_code, status FROM registrations WHERE ticket_code = ? AND event_id = ?",
        (code, event_id),
    ).fetchone()
    if reg is None:
        return CheckInResult("invalid")
    if reg["status"] != "confirmed":
        return CheckInResult(reg["status"], reg["full_name"], reg["ticket_code"], None, reg["id"])

    db.execute("BEGIN IMMEDIATE")
    try:
        # The partial UNIQUE index makes a repeat insert a no-op while a check-in is active,
        # so the original timestamp is never overwritten, even with two scanners.
        cur = db.execute(
            "INSERT OR IGNORE INTO check_ins (registration_id, checked_in_at, checked_in_by) VALUES (?, ?, ?)",
            (reg["id"], utc_now_iso(), staff_id),
        )
        is_new = cur.rowcount == 1
        stamp = db.execute(
            "SELECT checked_in_at FROM check_ins WHERE registration_id = ? AND undone_at IS NULL", (reg["id"],)
        ).fetchone()["checked_in_at"]
        db.execute("COMMIT")
    except Exception:
        _rollback(db)
        raise
    return CheckInResult("checked_in" if is_new else "already", reg["full_name"], reg["ticket_code"],
                         stamp, reg["id"])


def undo_check_in(db, registration_id: int, staff_id: int) -> bool:
    """Mark the active check-in as undone, recording who and when. False if there was none."""
    db.execute("BEGIN IMMEDIATE")
    try:
        cur = db.execute(
            "UPDATE check_ins SET undone_at = ?, undone_by = ? "
            "WHERE registration_id = ? AND undone_at IS NULL",
            (utc_now_iso(), staff_id, registration_id),
        )
        db.execute("COMMIT")
        return cur.rowcount == 1
    except Exception:
        _rollback(db)
        raise


# ---------- attendee list, totals, dashboard ----------

def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def list_attendees(db, event_id: int, query: str = ""):
    sql = """
        SELECT r.id, r.full_name, r.email, r.mobile, r.ticket_code, r.status, r.registered_at, r.cancelled_at,
               c.checked_in_at,
               CASE WHEN r.status = 'waitlisted' THEN
                 (SELECT COUNT(*) FROM registrations w
                   WHERE w.event_id = r.event_id AND w.status = 'waitlisted' AND w.id <= r.id)
               END AS waitlist_position,
               (SELECT u.undone_at FROM check_ins u WHERE u.registration_id = r.id AND u.undone_at IS NOT NULL
                 ORDER BY u.id DESC LIMIT 1) AS last_undone_at,
               (SELECT s.username FROM check_ins u JOIN staff s ON s.id = u.undone_by
                 WHERE u.registration_id = r.id AND u.undone_at IS NOT NULL
                 ORDER BY u.id DESC LIMIT 1) AS last_undone_by
        FROM registrations r
        LEFT JOIN check_ins c ON c.registration_id = r.id AND c.undone_at IS NULL
        WHERE r.event_id = ?
    """
    params: list = [event_id]
    query = (query or "").strip()
    if query:
        pattern = f"%{_like_escape(query)}%"
        sql += " AND (r.full_name LIKE ? ESCAPE '\\' OR r.ticket_code LIKE ? ESCAPE '\\')"
        params += [pattern, pattern]
    sql += (" ORDER BY CASE r.status WHEN 'confirmed' THEN 0 WHEN 'waitlisted' THEN 1 ELSE 2 END,"
            " CASE WHEN r.status = 'waitlisted' THEN r.id ELSE -r.id END")
    return db.execute(sql, params).fetchall()


def event_totals(db, event_id: int) -> dict:
    row = db.execute(
        "SELECT COALESCE(SUM(status = 'confirmed'), 0)  AS confirmed, "
        "       COALESCE(SUM(status = 'waitlisted'), 0) AS waitlisted, "
        "       COALESCE(SUM(status = 'cancelled'), 0)  AS cancelled "
        "FROM registrations WHERE event_id = ?",
        (event_id,),
    ).fetchone()
    checked_in = db.execute(
        "SELECT COUNT(*) FROM check_ins c JOIN registrations r ON r.id = c.registration_id "
        "WHERE r.event_id = ? AND " + ACTIVE_CHECK_IN,
        (event_id,),
    ).fetchone()[0]
    return {
        "registered": row["confirmed"],  # same as confirmed; kept for the Level 1 templates
        "confirmed": row["confirmed"],
        "waitlisted": row["waitlisted"],
        "cancelled": row["cancelled"],
        "checked_in": checked_in,
    }


def dashboard_rows(db) -> list[dict]:
    """Every event that has not ended, with its counts. No-shows only exist once the event has started."""
    rows = []
    for event in list_events(db):
        if event["ended"]:
            continue
        totals = event_totals(db, event["id"])
        event.update(totals)
        event["no_shows"] = totals["confirmed"] - totals["checked_in"] if event["started"] else None
        rows.append(event)
    return rows