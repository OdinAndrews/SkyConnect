"""Web layer. Routes stay thin: they check identity and role, call a domain
service, and turn typed errors into user-facing messages."""
import logging
import secrets
import uuid
from functools import wraps
from urllib.parse import urlsplit

from flask import (Blueprint, abort, current_app, flash, g, redirect, render_template,
                   request, session, url_for)

from .db import get_db, get_sabre_db, transaction
from .services import audit, events, flight_status, notifications, rebooking
from .services.auth import authenticate, load_user
from .services.errors import (AuthorizationError, NotFoundError, SkyConnectError,
                              StaleUpdateError, ValidationError)
from .services.sabre_adapter import SabreAdapter, SabreUnavailable

bp = Blueprint("main", __name__)
log = logging.getLogger("skyconnect")


def adapter() -> SabreAdapter:
    return SabreAdapter(get_sabre_db(), current_app.extensions["sabre_breaker"])


@bp.before_app_request
def load_logged_in_user():
    g.user = load_user(get_db(), session.get("user_id")) if "user_id" in session else None


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            flash("Please sign in to continue.", "info")
            return redirect(url_for("main.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] not in roles:
                log.warning("Forbidden: %s (%s) tried %s", g.user["username"], g.user["role"],
                            request.path)
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator


def _safe_next(target: str | None) -> str | None:
    """Allow only same-site relative paths, to prevent open redirects.

    Browsers treat a backslash like a slash, so "/\\evil.com" means "//evil.com"
    (another site). Normalise backslashes first, then require a plain path with
    no scheme or host.
    """
    if not target:
        return None
    normalised = target.replace("\\", "/")
    parts = urlsplit(normalised)
    if (parts.scheme or parts.netloc or not normalised.startswith("/")
            or normalised.startswith("//") or any(ord(c) < 32 for c in normalised)):
        return None
    return normalised


# --- authentication -------------------------------------------------------------

@bp.get("/")
def index():
    if g.user is None:
        return redirect(url_for("main.login"))
    if g.user["role"] == "passenger":
        return redirect(url_for("main.passenger_home"))
    return redirect(url_for("main.ops_home"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        try:
            user = authenticate(get_db(), request.form.get("username"),
                                request.form.get("password"))
        except ValidationError as exc:
            flash(str(exc), "error")
            return render_template("login.html"), 401
        session.clear()  # new session on login (prevents session fixation)
        session["user_id"] = user["user_id"]
        session["csrf_token"] = secrets.token_urlsafe(32)  # fresh CSRF token per session
        return redirect(_safe_next(request.args.get("next")) or url_for("main.index"))
    return render_template("login.html")


@bp.post("/logout")
def logout():
    session.clear()
    flash("You have been signed out.", "info")
    return redirect(url_for("main.login"))


# --- passenger ------------------------------------------------------------------

@bp.get("/passenger")
@role_required("passenger")
def passenger_home():
    conn = get_db()
    pid = g.user["passenger_id"]
    itins = rebooking.itineraries_for(conn, pid)
    requests = conn.execute(
        "SELECT r.*, f.flight_number AS to_flight_number FROM RebookingRequest r"
        " JOIN Flight f ON f.flight_id = r.to_flight_id WHERE r.passenger_id = ?"
        " ORDER BY r.created_at DESC", (pid,)).fetchall()
    return render_template(
        "passenger_home.html", itineraries=itins,
        eligible={i["booking_ref"]: rebooking.is_eligible(i) for i in itins},
        notifications=notifications.for_passenger(conn, pid), requests=requests)


@bp.get("/passenger/booking/<booking_ref>/alternatives")
@role_required("passenger")
def alternatives(booking_ref):
    conn = get_db()
    try:
        itin = rebooking.get_itinerary(conn, booking_ref, g.user)
    except NotFoundError:
        abort(404)
    if not rebooking.is_eligible(itin):
        flash("This flight is on schedule, so self-service rebooking isn't available.", "info")
        return redirect(url_for("main.passenger_home"))
    sabre_error = None
    try:
        options = rebooking.alternatives(conn, adapter(), itin)
    except SabreUnavailable:
        options = []
        sabre_error = ("Live seat availability can't be checked right now, so we can't show "
                       "options yet. Please try again in a few minutes.")
    return render_template("alternatives.html", itin=itin, options=options,
                           sabre_error=sabre_error, idem_key=str(uuid.uuid4()))


@bp.post("/passenger/booking/<booking_ref>/rebook")
@role_required("passenger")
def rebook(booking_ref):
    try:
        req = rebooking.request_rebooking(
            get_db(), adapter(), g.user, booking_ref,
            request.form.get("to_flight_id", ""), request.form.get("idempotency_key", ""))
    except NotFoundError:
        abort(404)
    except (ValidationError, AuthorizationError, SabreUnavailable) as exc:
        flash(str(exc), "error")
        return redirect(url_for("main.alternatives", booking_ref=booking_ref))
    return redirect(url_for("main.rebooking_status", request_id=req["request_id"]))


@bp.get("/passenger/rebooking/<request_id>")
@role_required("passenger")
def rebooking_status(request_id):
    try:
        req = rebooking.get_request(get_db(), request_id, g.user)
    except NotFoundError:
        abort(404)
    return render_template("rebooking_status.html", req=req)


# --- operations control center ------------------------------------------------------

@bp.get("/ops")
@role_required("ops_controller")
def ops_home():
    conn = get_db()
    ad = adapter()
    return render_template(
        "ops_home.html", flights=flight_status.list_flights(conn),
        stats=notifications.latency_stats(conn), sabre_mode=ad.mode(),
        breaker=current_app.extensions["sabre_breaker"].state,
        requests=rebooking.pending_requests(conn))


@bp.post("/ops/flight/<flight_id>/update")
@role_required("ops_controller")
def ops_update(flight_id):
    conn = get_db()
    f = request.form
    try:
        flight_status.update_status(
            conn, g.user["username"], flight_id, f.get("action", ""),
            delay_minutes=f.get("delay_minutes"), gate=f.get("gate"),
            reason=f.get("reason"), expected_version=f.get("version"))
    except NotFoundError:
        abort(404)
    except (ValidationError, StaleUpdateError) as exc:
        flash(f"{flight_id}: {exc}", "error")
        return redirect(url_for("main.ops_home"))
    n = events.dispatch_pending(conn)
    flash(f"{flight_id} updated. {n} event(s) dispatched; affected passengers notified.", "ok")
    return redirect(url_for("main.ops_home"))


@bp.post("/ops/sabre-mode")
@role_required("ops_controller")
def ops_sabre_mode():
    mode = request.form.get("mode", "")
    if mode not in ("normal", "timeout", "down"):
        flash("Unknown Sabre mode.", "error")
        return redirect(url_for("main.ops_home"))
    adapter().set_mode(mode)
    conn = get_db()
    with transaction(conn):
        audit.record(conn, g.user["username"], "SABRE_MODE_SET", "sabre", {"mode": mode},
                     "Demo failure injection")
    flash(f"Mock Sabre set to '{mode}'.", "ok")
    return redirect(url_for("main.ops_home"))


@bp.post("/ops/reconcile")
@role_required("ops_controller")
def ops_reconcile():
    summary = rebooking.reconcile_pending(get_db(), adapter(), g.user["username"])
    flash("Reconciliation: {confirmed} confirmed, {failed} failed, {still_pending} still pending."
          .format(**summary), "ok")
    return redirect(url_for("main.ops_home"))


@bp.get("/ops/audit")
@role_required("ops_controller")
def ops_audit():
    return render_template("audit.html", records=audit.recent(get_db(), 200))


@bp.errorhandler(SkyConnectError)
def domain_error(exc):
    flash(str(exc), "error")
    return redirect(url_for("main.index"))
