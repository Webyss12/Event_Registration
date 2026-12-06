from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from . import models
from .database import get_db
from .extensions import limiter
from .qr import ticket_qr_data_uri
from .utils import clean_name, normalize_email, normalize_mobile, validate_registration

bp = Blueprint("attendee", __name__)

MAX_TICKETS_IN_SESSION = 20


def _remember_ticket(code: str) -> None:
    """The session is the proof that this browser registered or verified this ticket."""
    codes = [c for c in session.get("tickets", []) if c != code]
    codes.append(code)
    session["tickets"] = codes[-MAX_TICKETS_IN_SESSION:]


@bp.get("/")
def events():
    all_events = models.list_events(get_db())
    upcoming = [e for e in all_events if not e["ended"]]
    ended = sorted((e for e in all_events if e["ended"]),
                   key=lambda e: (e["event_date"], e["start_time"]), reverse=True)
    return render_template("events.html", upcoming=upcoming, ended=ended)


@bp.get("/events/<int:event_id>")
def event_detail(event_id):
    event = models.get_event(get_db(), event_id)
    if event is None:
        return render_template("error.html", title="Event not found",
                               message="We could not find that event."), 404
    return render_template("event_detail.html", event=event)


@bp.route("/events/<int:event_id>/register", methods=["GET", "POST"])
@limiter.limit("20 per minute", methods=["POST"])
def register(event_id):
    db = get_db()
    event = models.get_event(db, event_id)
    if event is None:
        return render_template("error.html", title="Event not found",
                               message="We could not find that event."), 404
    if event["ended"] or event["is_full"]:
        flash("Registration is closed for this event." if event["ended"]
              else "This event is full.", "error")
        return redirect(url_for("attendee.event_detail", event_id=event_id))

    if request.method == "GET":
        return render_template("register.html", event=event, values={}, errors={})

    values = {
        "full_name": clean_name(request.form.get("full_name", "")),
        "email": normalize_email(request.form.get("email", "")),
        "mobile": normalize_mobile(request.form.get("mobile", "")),
    }
    errors = validate_registration(**values)
    if errors:
        return render_template("register.html", event=event, values=values, errors=errors), 422

    result = models.register(db, event_id, **values)
    if result.status == "ok":
        _remember_ticket(result.ticket_code)
        flash("You are registered. Keep this ticket and show the QR code at check-in.", "success")
        return redirect(url_for("attendee.ticket", code=result.ticket_code))
    if result.status == "duplicate":
        errors["email"] = "This email is already registered for this event."
        return render_template("register.html", event=event, values=values, errors=errors,
                               duplicate=True), 409
    if result.status == "full":
        flash("Sorry, the last spot was just taken. This event is now full.", "error")
    elif result.status == "ended":
        flash("Registration is closed for this event.", "error")
    else:
        flash("We could not find that event.", "error")
    return redirect(url_for("attendee.event_detail", event_id=event_id))


@bp.get("/ticket/<code>")
def ticket(code):
    code = code.strip().upper()
    if code not in session.get("tickets", []):
        flash("Enter your ticket code and the email or mobile number you registered with.", "error")
        return redirect(url_for("attendee.find_ticket"))
    row = models.get_ticket_by_code(get_db(), code)
    if row is None:
        return redirect(url_for("attendee.find_ticket"))
    return render_template("ticket.html", t=row, qr=ticket_qr_data_uri(row["ticket_code"]))


@bp.route("/find-ticket", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def find_ticket():
    if request.method == "GET":
        return render_template("find_ticket.html", values={})
    code = request.form.get("ticket_code", "")
    contact = request.form.get("contact", "")
    row = models.find_ticket(get_db(), code, contact)
    if row is None:
        # Same message for every failure. Nothing about the ticket or event is revealed.
        return render_template("find_ticket.html", values={"ticket_code": code.strip()},
                               not_found=True), 404
    _remember_ticket(row["ticket_code"])
    return redirect(url_for("attendee.ticket", code=row["ticket_code"]))


@bp.get("/privacy")
def privacy():
    return render_template("privacy.html")


@bp.get("/terms")
def terms():
    return render_template("terms.html")
