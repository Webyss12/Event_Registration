"""Time helpers, display filters, and input validation."""
import re
from datetime import date, datetime, time, timezone
from zoneinfo import ZoneInfo

# Cebu uses Philippine Standard Time (UTC+8, no daylight saving).
MANILA = ZoneInfo("Asia/Manila")

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}$")
MOBILE_RE = re.compile(r"^09\d{9}$")


def now_manila() -> datetime:
    return datetime.now(MANILA)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def event_end_dt(event) -> datetime:
    return datetime.fromisoformat(f"{event['event_date']}T{event['end_time']}").replace(tzinfo=MANILA)


# ---------- display filters ----------

def fmt_date(value: str) -> str:
    d = date.fromisoformat(value)
    return f"{d.strftime('%a')}, {d.strftime('%b')} {d.day}, {d.year}"


def fmt_time(value: str) -> str:
    t = time.fromisoformat(value)
    hour = t.hour % 12 or 12
    return f"{hour}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


def fmt_timestamp(value: str) -> str:
    """Convert a stored UTC timestamp to Cebu time for display."""
    dt = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone(MANILA)
    return f"{fmt_date(dt.date().isoformat())}, {fmt_time(dt.strftime('%H:%M'))}"


def register_filters(app) -> None:
    app.jinja_env.filters["date"] = fmt_date
    app.jinja_env.filters["time12"] = fmt_time
    app.jinja_env.filters["stamp"] = fmt_timestamp


# ---------- validation ----------

def clean_name(raw: str) -> str:
    return " ".join((raw or "").split())


def normalize_email(raw: str) -> str:
    return (raw or "").strip().lower()


def normalize_mobile(raw: str) -> str:
    return re.sub(r"[\s-]", "", raw or "")


def validate_registration(full_name: str, email: str, mobile: str) -> dict:
    """Return {field: message} for every invalid field. Empty dict means valid."""
    errors = {}
    if not full_name:
        errors["full_name"] = "Enter your full name."
    elif len(full_name) > 100:
        errors["full_name"] = "Full name must be 100 characters or fewer."

    if not email:
        errors["email"] = "Enter your email address."
    elif len(email) > 254 or not EMAIL_RE.match(email):
        errors["email"] = "Enter a valid email address, like name@example.com."

    if not mobile:
        errors["mobile"] = "Enter your mobile number."
    elif not MOBILE_RE.match(mobile):
        errors["mobile"] = "Use an 11-digit Philippine mobile number that starts with 09."
    return errors


def is_safe_next(target: str | None) -> bool:
    """Only allow same-site relative redirects after login."""
    return bool(target) and target.startswith("/") and not target.startswith("//") and "\\" not in target

# ---------- Level 2 additions ----------

EVENT_STATUSES = ("draft", "published", "closed")


def event_start_dt(event) -> datetime:
    return datetime.fromisoformat(f"{event['event_date']}T{event['start_time']}").replace(tzinfo=MANILA)


def to_manila_text(value: str | None) -> str:
    """Stored UTC timestamp to 'YYYY-MM-DD HH:MM:SS' in Cebu time (used for CSV)."""
    if not value:
        return ""
    dt = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone(MANILA)
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def csv_safe(value) -> str:
    """Stop spreadsheet formula injection: a cell that starts with = + - @ is treated as text."""
    text = "" if value is None else str(value)
    return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def _parse_time(value: str):
    try:
        return datetime.strptime(value, "%H:%M").time()
    except ValueError:
        return None


def validate_event_form(raw, *, is_new: bool):
    """Returns (clean_values, errors). Errors is {field: message}."""
    clean = {
        "title": " ".join((raw.get("title") or "").split()),
        "description": (raw.get("description") or "").strip(),
        "venue": " ".join((raw.get("venue") or "").split()),
        "event_date": (raw.get("event_date") or "").strip(),
        "start_time": (raw.get("start_time") or "").strip(),
        "end_time": (raw.get("end_time") or "").strip(),
        "capacity": (raw.get("capacity") or "").strip(),
        "status": (raw.get("status") or "").strip(),
    }
    errors = {}

    if not clean["title"]:
        errors["title"] = "Enter a title."
    elif len(clean["title"]) > 120:
        errors["title"] = "Title must be 120 characters or fewer."
    if not clean["description"]:
        errors["description"] = "Enter a description."
    elif len(clean["description"]) > 2000:
        errors["description"] = "Description must be 2000 characters or fewer."
    if not clean["venue"]:
        errors["venue"] = "Enter a venue."
    elif len(clean["venue"]) > 200:
        errors["venue"] = "Venue must be 200 characters or fewer."

    try:
        day = date.fromisoformat(clean["event_date"])
        if is_new and day < now_manila().date():
            errors["event_date"] = "The date cannot be in the past."
    except ValueError:
        errors["event_date"] = "Enter a valid date."

    start = _parse_time(clean["start_time"])
    end = _parse_time(clean["end_time"])
    if start is None:
        errors["start_time"] = "Enter a valid start time."
    if end is None:
        errors["end_time"] = "Enter a valid end time."
    if start and end and end <= start:
        errors["end_time"] = "End time must be after the start time."

    if clean["capacity"].isdigit() and 1 <= int(clean["capacity"]) <= 10000:
        clean["capacity"] = int(clean["capacity"])
    else:
        errors["capacity"] = "Capacity must be a whole number from 1 to 10000."

    if clean["status"] not in EVENT_STATUSES:
        errors["status"] = "Choose Draft, Published, or Closed."
    return clean, errors