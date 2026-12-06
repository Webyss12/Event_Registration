import secrets

from flask import Flask, render_template, request
from flask_wtf.csrf import CSRFError

from config import Config

from . import database
from .extensions import csrf, limiter, login_manager
from .utils import register_filters


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    if not app.config.get("SECRET_KEY"):
        if app.config["APP_ENV"] == "production":
            raise RuntimeError("SECRET_KEY must be set in the environment when APP_ENV=production.")
        # Development fallback: sessions reset each time the server restarts.
        app.config["SECRET_KEY"] = secrets.token_hex(32)
        app.logger.warning("SECRET_KEY is not set. Using a temporary key. Set one in .env.")

    database.init_app(app)
    csrf.init_app(app)
    limiter.init_app(app)
    login_manager.init_app(app)
    register_filters(app)

    from . import auth  # noqa: F401  (registers the user loader)
    from .attendee_routes import bp as attendee_bp
    from .staff_routes import bp as staff_bp

    app.register_blueprint(attendee_bp)
    app.register_blueprint(staff_bp, url_prefix="/staff")

    @app.context_processor
    def inject_globals():
        return {"app_name": app.config["APP_NAME"]}

    @app.after_request
    def security_headers(resp):
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; script-src 'self'; style-src 'self'; "
            "form-action 'self'; frame-ancestors 'none'; base-uri 'self'"
        )
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if app.config["APP_ENV"] == "production":
            resp.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        endpoint = request.endpoint or ""
        if endpoint.startswith("staff.") or endpoint == "attendee.ticket":
            resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.errorhandler(404)
    def not_found(_e):
        return render_template("error.html", title="Page not found",
                               message="That page does not exist."), 404

    @app.errorhandler(429)
    def too_many(_e):
        return render_template("error.html", title="Too many attempts",
                               message="Please wait a minute and try again."), 429

    @app.errorhandler(CSRFError)
    def csrf_failed(_e):
        return render_template("error.html", title="Form expired",
                               message="Your form session expired. Go back, reload the page, and try again."), 400

    @app.errorhandler(413)
    def too_large(_e):
        return render_template("error.html", title="Request too large",
                               message="That request was too large."), 413

    @app.errorhandler(500)
    def server_error(_e):
        return render_template("error.html", title="Something went wrong",
                               message="An unexpected error occurred. Please try again."), 500

    return app
