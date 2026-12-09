"""SkyConnect Smart Flight Operations prototype (ECE 412 final assignment).

Layered as in Assignment 3: web layer (routes/templates) -> security (auth, CSRF,
role checks) -> domain services (flight status, notifications, rebooking) ->
data and integration (SQLite system of record, outbox, Sabre adapter).
"""
import logging
import os
import secrets
from datetime import timedelta
from pathlib import Path

from flask import Flask, abort, g, render_template, request, session

from . import db
from .services.sabre_adapter import CircuitBreaker


def create_app(test_config: dict | None = None) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    instance = Path(app.instance_path)
    instance.mkdir(parents=True, exist_ok=True)
    app.config.update(
        SECRET_KEY=os.environ.get("SKYCONNECT_SECRET_KEY") or secrets.token_hex(32),
        DATABASE=str(instance / "skyconnect.db"),
        SABRE_DATABASE=str(instance / "sabre_mock.db"),
        REBOOK_DELAY_THRESHOLD_MIN=60,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # Set SKYCONNECT_HTTPS=1 when served over HTTPS so the cookie is never sent in clear text.
        SESSION_COOKIE_SECURE=os.environ.get("SKYCONNECT_HTTPS") == "1",
        PERMANENT_SESSION_LIFETIME=timedelta(minutes=30),
        SABRE_BREAKER_THRESHOLD=3,
        SABRE_BREAKER_COOLDOWN_S=30.0,
    )
    if test_config:
        app.config.update(test_config)

    app.extensions["sabre_breaker"] = CircuitBreaker(
        app.config["SABRE_BREAKER_THRESHOLD"], app.config["SABRE_BREAKER_COOLDOWN_S"])
    app.teardown_appcontext(db.close_dbs)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    @app.before_request
    def csrf_protect():
        session.permanent = True
        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_urlsafe(32)
        if request.method == "POST":
            sent = request.form.get("csrf_token", "")
            if not secrets.compare_digest(sent, session["csrf_token"]):
                abort(400, "Your session expired or the form was not valid. Please try again.")

    @app.context_processor
    def inject_globals():
        return {"csrf_token": session.get("csrf_token", ""), "current_user": g.get("user")}

    @app.after_request
    def security_headers(resp):
        resp.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; frame-ancestors 'none'")
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "same-origin"
        resp.headers["Cache-Control"] = "no-store"
        return resp

    def error_page(code, title, message):
        return render_template("error.html", code=code, title=title, message=message), code

    @app.errorhandler(400)
    def bad_request(e):
        return error_page(400, "Request not accepted", e.description)

    @app.errorhandler(403)
    def forbidden(_e):
        return error_page(403, "Access denied",
                          "Your role does not have permission to view this page.")

    @app.errorhandler(404)
    def not_found(_e):
        return error_page(404, "Not found", "We couldn't find that page.")

    @app.errorhandler(405)
    def not_allowed(_e):
        return error_page(405, "Not allowed", "That action isn't available here.")

    @app.errorhandler(500)
    def server_error(_e):
        # Details go to the server log only; users never see stack traces or SQL.
        return error_page(500, "Something went wrong",
                          "The problem has been logged. Please try again in a moment.")

    from .routes import bp
    app.register_blueprint(bp)

    @app.cli.command("init-db")
    def init_db_command():
        """Delete and recreate both databases with synthetic demo data."""
        from .seed import seed
        for key in ("DATABASE", "SABRE_DATABASE"):
            for suffix in ("", "-wal", "-shm"):
                Path(app.config[key] + suffix).unlink(missing_ok=True)
        day = seed(app.config["DATABASE"], app.config["SABRE_DATABASE"])
        print(f"Databases created with synthetic flights for {day} and the day after.")

    return app
