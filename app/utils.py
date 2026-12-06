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
