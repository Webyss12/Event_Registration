import csv
import io
import re

from flask import (Blueprint, Response, flash, jsonify, redirect, render_template,
                   request, session, url_for)
from flask_login import current_user, login_required, login_user, logout_user

from . import models
from .auth import authenticate
from .database import get_db
from .extensions import limiter
from .utils import (EVENT_STATUSES, csv_safe, is_safe_next, to_manila_text,
                    validate_event_form)

bp = Blueprint("staff", __name__)


# ---------- sign in / out ----------

@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("staff.dashboard"))
    next_url = request.values.get("next", "")
    if request.method == "POST":
        user = authenticate(request.form.get("username", ""), request.form.get("password", ""))
        if user is None:
            flash("Incorrect username or password.", "error")
            return render_template("login.html", next_url=next_url,
                                   username=request.form.get("username", "")), 401
        session.clear()  # new session on login
        login_user(user)
        session.permanent = True
        return redirect(next_url if is_safe_next(next_url) else url_for("staff.dashboard"))
    return render_template("login.html", next_url=next_url, username="")


@bp.post("/logout")
@login_required
def logout():
    logout_user()
    session.clear()
    flash("You have been signed out.", "success")
    return redirect(url_for("staff.login"))


def _selected_event(events):
    """Event chosen with ?event_id=, else the soonest event that has not ended."""
    wanted = request.values.get("event_id", type=int)
    by_id = {e["id"]: e for e in events}
    if wanted in by_id:
        return by_id[wanted]
    upcoming = [e for e in events if not e["ended"]]
    return (upcoming or events or [None])[0]


@bp.get("/")
@login_required
def home():
    return redirect(url_for("staff.dashboard"))


# ---------- dashboard ----------

@bp.get("/dashboard")
@login_required
def dashboard():
    return render_template("dashboard.html", rows=models.dashboard_rows(get_db()))


# ---------- event management ----------

@bp.get("/events")
@login_required
def events_list():
    return render_template("staff_events.html", events=models.list_events(get_db()))


def _event_form_values(event: dict | None) -> dict:
    if event is None:
        return {"status": "draft"}
    return {k: event[k] for k in ("title", "description", "venue", "event_date",
                                  "start_time", "end_time", "capacity", "status")}


@bp.route("/events/new", methods=["GET", "POST"])
@login_required
def event_new():
    if request.method == "GET":
        return render_template("event_form.html", event=None, values=_event_form_values(None),
                               errors={}, statuses=EVENT_STATUSES)
    values, errors = validate_event_form(request.form, is_new=True)
    if errors:
        return render_template("event_form.html", event=None, values=values, errors=errors,
                               statuses=EVENT_STATUSES), 422
    models.create_event(get_db(), values)
    flash(f"Event created as {values['status']}.", "success")
    return redirect(url_for("staff.events_list"))


@bp.route("/events/<int:event_id>/edit", methods=["GET", "POST"])
@login_required
def event_edit(event_id):
    db = get_db()
    event = models.get_event(db, event_id)
    if event is None:
        return render_template("error.html", title="Event not found",
                               message="We could not find that event."), 404
    if request.method == "GET":
        return render_template("event_form.html", event=event, values=_event_form_values(event),
                               errors={}, statuses=EVENT_STATUSES)

    values, errors = validate_event_form(request.form, is_new=False)
    if "capacity" not in errors and values["capacity"] < event["registered"]:
        errors["capacity"] = (f"Capacity cannot be lower than the {event['registered']} "
                              f"{'person' if event['registered'] == 1 else 'people'} already registered.")
    if not errors and models.update_event(db, event_id, values) == "capacity_below_registered":
        # Someone registered between the check above and the save. The database caught it.
        errors["capacity"] = "More people just registered. Capacity cannot be lower than the confirmed count."
    if errors:
        return render_template("event_form.html", event=event, values=values, errors=errors,
                               statuses=EVENT_STATUSES), 422
    flash("Event updated.", "success")
    return redirect(url_for("staff.events_list"))


@bp.post("/events/<int:event_id>/close")
@login_required
def event_close(event_id):
    db = get_db()
    if models.get_event(db, event_id) is None:
        return redirect(url_for("staff.events_list"))
    models.close_event(db, event_id)
    flash("Event closed. It no longer accepts registrations.", "success")
    return redirect(url_for("staff.events_list"))


# ---------- check-in ----------

@bp.route("/check-in", methods=["GET", "POST"])
@login_required
@limiter.limit("120 per minute", methods=["POST"])
def check_in():
    db = get_db()
    events = models.list_events(db)
    event = _selected_event(events)

    if request.method == "POST":
        if event is None:
            return redirect(url_for("staff.check_in"))
        result = models.check_in(db, event["id"], request.form.get("ticket_code", ""), int(current_user.id))
        session["checkin_result"] = {
            "status": result.status,
            "name": result.full_name,
            "code": result.ticket_code or request.form.get("ticket_code", "").strip().upper()[:40],
            "at": result.checked_in_at,
            "reg_id": result.registration_id,
        }
        # Post/redirect/get: refreshing the page cannot resubmit the scan.
        return redirect(url_for("staff.check_in", event_id=event["id"]))

    result = session.pop("checkin_result", None)
    totals = models.event_totals(db, event["id"]) if event else None
    return render_template("check_in.html", events=events, event=event, result=result, totals=totals)


@bp.get("/events/<int:event_id>/counts")
@login_required
def counts(event_id):
    """Polled by the check-in screen so the live counter follows other scanners too."""
    return jsonify(models.event_totals(get_db(), event_id))


@bp.post("/registrations/<int:reg_id>/undo-check-in")
@login_required
def undo_check_in(reg_id):
    db = get_db()
    reg = models.get_registration(db, reg_id)
    if reg is None:
        return redirect(url_for("staff.dashboard"))
    if models.undo_check_in(db, reg_id, int(current_user.id)):
        flash(f"Check-in undone for {reg['full_name']}.", "success")
    else:
        flash("That ticket has no active check-in to undo.", "error")
    back = "staff.check_in" if request.form.get("back") == "check-in" else "staff.attendees"
    return redirect(url_for(back, event_id=reg["event_id"]))


# ---------- attendees ----------

@bp.get("/attendees")
@login_required
def attendees():
    db = get_db()
    events = models.list_events(db)
    event = _selected_event(events)
    query = request.args.get("q", "").strip()[:100]
    rows = models.list_attendees(db, event["id"], query) if event else []
    totals = models.event_totals(db, event["id"]) if event else None
    can_promote = bool(event and totals["waitlisted"] and totals["confirmed"] < event["capacity"]
                       and event["status"] != "closed")
    return render_template("attendees.html", events=events, event=event, rows=rows,
                           totals=totals, query=query, can_promote=can_promote)


@bp.post("/events/<int:event_id>/promote")
@login_required
def promote(event_id):
    result = models.promote_next(get_db(), event_id)
    if result.status == "ok":
        flash(f"{result.full_name} is now confirmed (ticket {result.ticket_code}). "
              "They can open their ticket from Find my ticket.", "success")
    elif result.status == "no_spot":
        flash("No spot is open. Cancel a registration or raise the capacity first.", "error")
    else:
        flash("Nobody is on the waitlist.", "error")
    return redirect(url_for("staff.attendees", event_id=event_id))


@bp.post("/registrations/<int:reg_id>/cancel")
@login_required
def cancel_registration(reg_id):
    db = get_db()
    reg = models.get_registration(db, reg_id)
    if reg is None:
        return redirect(url_for("staff.dashboard"))
    outcome = models.cancel_registration(db, reg_id, staff_id=int(current_user.id))
    if outcome == "cancelled":
        flash(f"Cancelled the registration for {reg['full_name']}.", "success")
    elif outcome == "checked_in":
        flash("A checked-in registration cannot be cancelled. Undo the check-in first.", "error")
    else:
        flash("That registration was already cancelled.", "error")
    return redirect(url_for("staff.attendees", event_id=reg["event_id"]))


@bp.get("/attendees/export.csv")
@login_required
def export_csv():
    db = get_db()
    event = models.get_event(db, request.args.get("event_id", type=int) or 0)
    if event is None:
        flash("Choose an event to export.", "error")
        return redirect(url_for("staff.attendees"))

    out = io.StringIO()
    out.write("\ufeff")  # byte order mark so Excel reads names with accents correctly
    writer = csv.writer(out)
    writer.writerow(["Name", "Email", "Mobile", "Ticket code", "Status", "Waitlist position",
                     "Registered (Cebu time)", "Checked in (Cebu time)", "Cancelled (Cebu time)"])
    for r in models.list_attendees(db, event["id"]):
        m = r["mobile"]
        mobile = f"{m[:4]} {m[4:7]} {m[7:]}" if len(m) == 11 else m  # spaces stop Excel dropping the leading 0
        writer.writerow([
            csv_safe(r["full_name"]), csv_safe(r["email"]), mobile, r["ticket_code"], r["status"],
            r["waitlist_position"] or "", to_manila_text(r["registered_at"]),
            to_manila_text(r["checked_in_at"]), to_manila_text(r["cancelled_at"]),
        ])
    slug = re.sub(r"[^a-z0-9]+", "-", event["title"].lower()).strip("-") or "event"
    return Response(out.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{slug}-attendees.csv"'})