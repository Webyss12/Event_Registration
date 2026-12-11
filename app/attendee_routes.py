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


def _not_found_event():
    return render_template("error.html", title="Event not found",
                           message="We could not find that event."), 404


@bp.get("/")
def events():
    all_events = models.list_events(get_db(), published_only=True)
    upcoming = [e for e in all_events if not e["ended"]]
    ended = sorted((e for e in all_events if e["ended"]),
                   key=lambda e: (e["event_date"], e["start_time"]), reverse=True)
    return render_template("events.html", upcoming=upcoming, ended=ended)


@bp.get("/events/<int:event_id>")
def event_detail(event_id):
    event = models.get_event(get_db(), event_id)
    if event is None or event["status"] == "draft":
        return _not_found_event()
    return render_template("event_detail.html", event=event)


def _handle_registration(event_id: int, waitlist: bool):
    db = get_db()
    event = models.get_event(db, event_id)
    if event is None or event["status"] == "draft":
        return _not_found_event()
    detail = redirect(url_for("attendee.event_detail", event_id=event_id))

    if event["status"] == "closed" or event["ended"]:
        flash("Registration is closed for this event.", "error")
        return detail
    if waitlist and not event["is_full"]:
        flash("There are spots open, so you can register normally.", "success")
        return redirect(url_for("attendee.register", event_id=event_id))
    if not waitlist and event["is_full"]:
        flash("This event is full. You can join the waitlist.", "error")
        return detail

    if request.method == "GET":
        return render_template("register.html", event=event, values={}, errors={}, waitlist=waitlist)

    values = {
        "full_name": clean_name(request.form.get("full_name", "")),
        "email": normalize_email(request.form.get("email", "")),
        "mobile": normalize_mobile(request.form.get("mobile", "")),
    }
    errors = validate_registration(**values)
    if errors:
        return render_template("register.html", event=event, values=values, errors=errors,
                               waitlist=waitlist), 422

    result = models.register(db, event_id, **values, waitlist=waitlist)
    if result.status == "ok":
        _remember_ticket(result.ticket_code)
        if waitlist:
            flash("You are on the waitlist. This is not a confirmed ticket yet.", "success")
        else:
            flash("You are registered. Keep this ticket and show the QR code at check-in.", "success")
        return redirect(url_for("attendee.ticket", code=result.ticket_code))
    if result.status == "duplicate":
        errors["email"] = "This email is already registered for this event."
        return render_template("register.html", event=event, values=values, errors=errors,
                               waitlist=waitlist, duplicate=True), 409
    if result.status == "full":
        flash("Sorry, the last spot was just taken. You can join the waitlist.", "error")
    elif result.status == "not_full":
        flash("A spot just opened. You can register normally.", "success")
        return redirect(url_for("attendee.register", event_id=event_id))
    elif result.status in ("closed", "ended"):
        flash("Registration is closed for this event.", "error")
    else:
        flash("We could not find that event.", "error")
    return detail


@bp.route("/events/<int:event_id>/register", methods=["GET", "POST"])
@limiter.limit("20 per minute", methods=["POST"])
def register(event_id):
    return _handle_registration(event_id, waitlist=False)


@bp.route("/events/<int:event_id>/waitlist", methods=["GET", "POST"])
@limiter.limit("20 per minute", methods=["POST"])
def join_waitlist(event_id):
    return _handle_registration(event_id, waitlist=True)


@bp.get("/ticket/<code>")
def ticket(code):
    code = code.strip().upper()
    if code not in session.get("tickets", []):
        flash("Enter your ticket code and the email or mobile number you registered with.", "error")
        return redirect(url_for("attendee.find_ticket"))
    db = get_db()
    row = models.get_ticket_by_code(db, code)
    if row is None:
        return redirect(url_for("attendee.find_ticket"))
    position = None
    qr = None
    if row["status"] == "waitlisted":
        position = models.waitlist_position(db, row["registration_id"], row["event_id"])
    elif row["status"] == "confirmed":
        qr = ticket_qr_data_uri(row["ticket_code"])  # only confirmed tickets get a QR
    return render_template("ticket.html", t=row, qr=qr, position=position)


@bp.post("/ticket/<code>/cancel")
@limiter.limit("10 per minute")
def cancel_ticket(code):
    code = code.strip().upper()
    if code not in session.get("tickets", []):
        return redirect(url_for("attendee.find_ticket"))
    row = models.get_ticket_by_code(get_db(), code)
    if row is None:
        return redirect(url_for("attendee.find_ticket"))
    outcome = models.cancel_registration(get_db(), row["registration_id"], staff_id=None)
    if outcome == "cancelled":
        flash("Your registration has been cancelled.", "success")
    elif outcome == "checked_in":
        flash("This ticket is already checked in, so it cannot be cancelled.", "error")
    else:
        flash("This registration was already cancelled.", "error")
    return redirect(url_for("attendee.ticket", code=code))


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