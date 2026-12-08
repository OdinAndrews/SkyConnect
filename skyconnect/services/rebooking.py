"""Rebooking service (FR-PP-03, FR-PP-04, FR-INT-01; ADR-03).

A rebooking spans two systems (SkyConnect and Sabre), so it cannot be one database
transaction. It runs as a small saga:

  1. Record a PENDING request in SkyConnect (committed).
  2. Ask Sabre to exchange the ticket, keyed by request_id (idempotent).
  3. Only a Sabre confirmation moves the request to CONFIRMED and updates the
     passenger's itinerary. A timeout leaves it PENDING; reconciliation later asks
     Sabre what really happened. The app never shows a confirmation it does not have.
"""
import re
import uuid
from datetime import datetime, timedelta

from flask import current_app

from ..db import transaction, utcnow
from . import audit, events
from .errors import AuthorizationError, NotFoundError, ValidationError
from .sabre_adapter import SabreAdapter, SabreRejected, SabreTimeout, SabreUnavailable

UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")
ALTERNATIVE_WINDOW_H = 36


def is_eligible(flight) -> bool:
    """Self-service rebooking is offered for cancellations and long delays."""
    threshold = current_app.config["REBOOK_DELAY_THRESHOLD_MIN"]
    return flight["status"] == "CANCELLED" or (
        flight["status"] == "DELAYED" and flight["delay_minutes"] >= threshold)


def get_itinerary(conn, booking_ref: str, user) -> dict:
    row = conn.execute(
        "SELECT i.booking_ref, i.passenger_id, f.*, s.status, s.gate, s.delay_minutes,"
        " s.est_dep FROM Itinerary i JOIN Flight f USING (flight_id)"
        " JOIN FlightStatus s USING (flight_id) WHERE i.booking_ref = ?",
        (booking_ref,)).fetchone()
    # Same message for "doesn't exist" and "not yours", so booking refs can't be probed.
    if row is None or user["role"] != "passenger" or row["passenger_id"] != user["passenger_id"]:
        raise NotFoundError("Booking not found.")
    return row


def itineraries_for(conn, passenger_id: str):
    return conn.execute(
        "SELECT i.booking_ref, f.*, s.status, s.gate, s.delay_minutes, s.est_dep"
        " FROM Itinerary i JOIN Flight f USING (flight_id) JOIN FlightStatus s USING (flight_id)"
        " WHERE i.passenger_id = ? ORDER BY f.sched_dep", (passenger_id,)).fetchall()


def alternatives(conn, adapter: SabreAdapter, itin) -> list[dict]:
    """Flights on the same route, departing in the future within the window, not
    cancelled, with live Sabre seats. Raises SabreUnavailable if Sabre is down,
    because showing seats we cannot verify would be misleading."""
    now_local = datetime.now().isoformat(timespec="minutes")
    latest = (datetime.fromisoformat(itin["sched_dep"])
              + timedelta(hours=ALTERNATIVE_WINDOW_H)).isoformat(timespec="minutes")
    rows = conn.execute(
        "SELECT f.*, s.status, s.gate, s.delay_minutes, s.est_dep FROM Flight f"
        " JOIN FlightStatus s USING (flight_id)"
        " WHERE f.origin = ? AND f.destination = ? AND f.flight_id <> ?"
        " AND s.status <> 'CANCELLED' AND s.est_dep > ? AND s.est_dep <= ?"
        " ORDER BY s.est_dep",
        (itin["origin"], itin["destination"], itin["flight_id"], now_local, latest)).fetchall()
    seats = adapter.seat_availability([r["flight_id"] for r in rows])
    return [dict(r, seats=seats.get(r["flight_id"], 0)) for r in rows
            if seats.get(r["flight_id"], 0) > 0]


def get_request(conn, request_id: str, user):
    row = conn.execute(
        "SELECT r.*, f.flight_number AS to_flight_number, s.est_dep AS to_est_dep,"
        " s.gate AS to_gate FROM RebookingRequest r JOIN Flight f ON f.flight_id = r.to_flight_id"
        " JOIN FlightStatus s ON s.flight_id = r.to_flight_id WHERE r.request_id = ?",
        (request_id,)).fetchone()
    if row is None or (user["role"] == "passenger" and row["passenger_id"] != user["passenger_id"]):
        raise NotFoundError("Rebooking request not found.")
    return row


def request_rebooking(conn, adapter: SabreAdapter, user, booking_ref: str,
                      to_flight_id: str, idempotency_key: str):
    """Returns the request row. Safe to call twice with the same idempotency key."""
    if user["role"] != "passenger":
        raise AuthorizationError("Only the passenger can rebook their own booking.")
    if not UUID_RE.match(idempotency_key or ""):
        raise ValidationError("This form has expired. Please reload the page and try again.")

    existing = conn.execute("SELECT request_id, passenger_id FROM RebookingRequest"
                            " WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
    if existing:
        if existing["passenger_id"] != user["passenger_id"]:
            raise NotFoundError("Rebooking request not found.")
        return get_request(conn, existing["request_id"], user)  # double-click / refresh

    itin = get_itinerary(conn, booking_ref, user)
    if not is_eligible(itin):
        raise ValidationError("This flight is not disrupted enough to qualify for self-service "
                              "rebooking. Please contact an agent.")
    options = {a["flight_id"]: a for a in alternatives(conn, adapter, itin)}
    if to_flight_id not in options:
        raise ValidationError("That flight is no longer available. Please choose another option.")

    request_id = str(uuid.uuid4())
    now = utcnow()
    with transaction(conn):
        open_req = conn.execute(
            "SELECT 1 FROM RebookingRequest WHERE booking_ref = ? AND status = 'PENDING'",
            (booking_ref,)).fetchone()
        if open_req:
            raise ValidationError("A rebooking for this booking is already being confirmed. "
                                  "Please wait for it to finish.")
        conn.execute(
            "INSERT INTO RebookingRequest (request_id, idempotency_key, passenger_id,"
            " booking_ref, from_flight_id, to_flight_id, status, detail, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?, 'PENDING', 'Sent to Sabre', ?, ?)",
            (request_id, idempotency_key, user["passenger_id"], booking_ref,
             itin["flight_id"], to_flight_id, now, now))
        audit.record(conn, user["username"], "REBOOK_REQUESTED", booking_ref,
                     {"request_id": request_id, "from": itin["flight_id"], "to": to_flight_id})

    _submit(conn, adapter, request_id, actor=user["username"])
    return get_request(conn, request_id, user)


def _submit(conn, adapter: SabreAdapter, request_id: str, actor: str):
    req = conn.execute("SELECT * FROM RebookingRequest WHERE request_id = ?",
                       (request_id,)).fetchone()
    if req["status"] != "PENDING":
        return
    try:
        sabre_ref = adapter.exchange(request_id, req["booking_ref"],
                                     req["from_flight_id"], req["to_flight_id"])
    except SabreTimeout:
        _mark(conn, req, "PENDING", "Sabre did not reply. Awaiting confirmation.", actor)
    except SabreUnavailable as exc:
        _mark(conn, req, "PENDING", f"{exc} Request held for retry.", actor)
    except SabreRejected as exc:
        _mark(conn, req, "FAILED", str(exc), actor)
    else:
        _confirm(conn, req, sabre_ref, actor)


def _mark(conn, req, status: str, detail: str, actor: str):
    with transaction(conn):
        changed = conn.execute(
            "UPDATE RebookingRequest SET status=?, detail=?, updated_at=?"
            " WHERE request_id=? AND status='PENDING'",
            (status, detail, utcnow(), req["request_id"]))
        if not changed.rowcount:
            return
        audit.record(conn, actor, f"REBOOK_{status}", req["booking_ref"],
                     {"request_id": req["request_id"], "detail": detail})


def _confirm(conn, req, sabre_ref: str, actor: str):
    with transaction(conn):
        changed = conn.execute(
            "UPDATE RebookingRequest SET status='CONFIRMED', sabre_ref=?,"
            " detail='Confirmed by Sabre', updated_at=?"
            " WHERE request_id=? AND status='PENDING'",
            (sabre_ref, utcnow(), req["request_id"]))
        if not changed.rowcount:
            return
        to = conn.execute("SELECT f.flight_number, s.est_dep FROM Flight f JOIN FlightStatus s"
                          " USING (flight_id) WHERE f.flight_id = ?",
                          (req["to_flight_id"],)).fetchone()
        conn.execute("UPDATE Itinerary SET flight_id=?, updated_at=? WHERE booking_ref=?",
                     (req["to_flight_id"], utcnow(), req["booking_ref"]))
        events.emit(conn, "RebookingConfirmed", req["booking_ref"], 1, {
            "passenger_id": req["passenger_id"], "booking_ref": req["booking_ref"],
            "request_id": req["request_id"], "sabre_ref": sabre_ref,
            "to_flight_number": to["flight_number"], "to_est_dep": to["est_dep"]})
        audit.record(conn, actor, "REBOOK_CONFIRMED", req["booking_ref"],
                     {"request_id": req["request_id"], "sabre_ref": sabre_ref,
                      "to": req["to_flight_id"]})
    events.dispatch_pending(conn)


def reconcile_pending(conn, adapter: SabreAdapter, actor: str) -> dict:
    """Resolve PENDING requests against Sabre (A3 §7.6, §7.8)."""
    summary = {"confirmed": 0, "failed": 0, "still_pending": 0}
    pending = conn.execute("SELECT * FROM RebookingRequest WHERE status = 'PENDING'"
                           " ORDER BY created_at").fetchall()
    for req in pending:
        try:
            sabre_ref = adapter.lookup_exchange(req["request_id"])
        except SabreUnavailable:
            summary["still_pending"] += 1
            continue
        if sabre_ref:
            _confirm(conn, req, sabre_ref, actor)
        else:
            _submit(conn, adapter, req["request_id"], actor)  # safe: exchange is idempotent
        status = conn.execute("SELECT status FROM RebookingRequest WHERE request_id = ?",
                              (req["request_id"],)).fetchone()["status"]
        key = {"CONFIRMED": "confirmed", "FAILED": "failed"}.get(status, "still_pending")
        summary[key] += 1
    return summary


def pending_requests(conn):
    return conn.execute("SELECT * FROM RebookingRequest ORDER BY created_at DESC LIMIT 50").fetchall()
