from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user

from . import models
from .auth import authenticate
from .database import get_db
from .extensions import limiter
from .utils import is_safe_next

bp = Blueprint("staff", __name__)


@bp.route("/login", methods=["GET", "POST"])
@limiter.limit("10 per minute", methods=["POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("staff.check_in"))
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
        return redirect(next_url if is_safe_next(next_url) else url_for("staff.check_in"))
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
    return redirect(url_for("staff.check_in"))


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
        }
        # Post/redirect/get: refreshing the page cannot resubmit the scan.
        return redirect(url_for("staff.check_in", event_id=event["id"]))

    result = session.pop("checkin_result", None)
    totals = models.event_totals(db, event["id"]) if event else None
    return render_template("check_in.html", events=events, event=event, result=result, totals=totals)


@bp.get("/attendees")
@login_required
def attendees():
    db = get_db()
    events = models.list_events(db)
    event = _selected_event(events)
    query = request.args.get("q", "").strip()[:100]
    rows = models.list_attendees(db, event["id"], query) if event else []
    totals = models.event_totals(db, event["id"]) if event else None
    return render_template("attendees.html", events=events, event=event, rows=rows,
                           totals=totals, query=query)
