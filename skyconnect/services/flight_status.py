"""Flight Status service: controlled updates from the Operations Control Center.

Every update is one ACID transaction that (1) checks the controller saw the latest
version, (2) changes FlightStatus, (3) writes the outbox event and (4) writes the
audit record. Either all four happen or none do.
"""
import re
from datetime import datetime, timedelta

from ..db import transaction, utcnow
from . import audit, events
from .errors import NotFoundError, StaleUpdateError, ValidationError

GATE_RE = re.compile(r"^[A-H][0-9]{1,2}$")
ACTIONS = {"delay", "cancel", "gate"}
MIN_DELAY, MAX_DELAY = 5, 1440


def get_flight(conn, flight_id: str):
    row = conn.execute(
        "SELECT f.*, s.status, s.gate, s.delay_minutes, s.est_dep, s.source_version,"
        " s.updated_at FROM Flight f JOIN FlightStatus s USING (flight_id)"
        " WHERE f.flight_id = ?",
        (flight_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError("Flight not found.")
    return row


def list_flights(conn):
    return conn.execute(
        "SELECT f.*, s.status, s.gate, s.delay_minutes, s.est_dep, s.source_version,"
        " (SELECT COUNT(*) FROM Itinerary i WHERE i.flight_id = f.flight_id) AS pax"
        " FROM Flight f JOIN FlightStatus s USING (flight_id)"
        " ORDER BY f.flight_date, f.sched_dep"
    ).fetchall()


def _parse_int(value, field: str) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        raise ValidationError(f"{field} must be a whole number.")


def update_status(conn, actor: str, flight_id: str, action: str, *, delay_minutes=None,
                  gate=None, reason=None, expected_version=None) -> str:
    """Apply an OCC update. Returns the outbox event ID."""
    if action not in ACTIONS:
        raise ValidationError("Unknown action.")
    reason = (reason or "").strip()
    if not 5 <= len(reason) <= 200:
        raise ValidationError("A reason of 5–200 characters is required for every update.")
    expected_version = _parse_int(expected_version, "Version")

    if action == "delay":
        delay_minutes = _parse_int(delay_minutes, "Delay")
        if not MIN_DELAY <= delay_minutes <= MAX_DELAY:
            raise ValidationError(f"Delay must be between {MIN_DELAY} and {MAX_DELAY} minutes.")
    if action == "gate":
        gate = (gate or "").strip().upper()
        if not GATE_RE.match(gate):
            raise ValidationError("Gate must look like D12 (letter A–H, then 1–2 digits).")

    with transaction(conn):
        flight = get_flight(conn, flight_id)
        if flight["source_version"] != expected_version:
            raise StaleUpdateError(
                "This flight was updated by someone else since you loaded the page. "
                "Reload and check the current status before trying again.")
        if flight["status"] == "CANCELLED":
            raise ValidationError("This flight is cancelled and can no longer be changed here.")

        new_version = flight["source_version"] + 1
        if action == "delay":
            if delay_minutes <= flight["delay_minutes"]:
                raise ValidationError(
                    f"New total delay must be greater than the current {flight['delay_minutes']} min.")
            est_dep = (datetime.fromisoformat(flight["sched_dep"])
                       + timedelta(minutes=delay_minutes)).isoformat(timespec="minutes")
            conn.execute(
                "UPDATE FlightStatus SET status='DELAYED', delay_minutes=?, est_dep=?,"
                " source_version=?, updated_at=? WHERE flight_id=?",
                (delay_minutes, est_dep, new_version, utcnow(), flight_id))
            event_type = "FlightDelayed"
            payload = {"delay_minutes": delay_minutes, "est_dep": est_dep}
        elif action == "cancel":
            conn.execute(
                "UPDATE FlightStatus SET status='CANCELLED', source_version=?, updated_at=?"
                " WHERE flight_id=?", (new_version, utcnow(), flight_id))
            event_type, payload = "FlightCancelled", {}
        else:
            if gate == flight["gate"]:
                raise ValidationError(f"Flight is already at gate {gate}.")
            conn.execute(
                "UPDATE FlightStatus SET gate=?, source_version=?, updated_at=? WHERE flight_id=?",
                (gate, new_version, utcnow(), flight_id))
            event_type, payload = "GateChanged", {"gate": gate, "old_gate": flight["gate"]}

        event_id = events.emit(conn, event_type, flight_id, new_version, payload)
        updated = get_flight(conn, flight_id)
        fields = ("status", "gate", "delay_minutes", "est_dep")
        audit.record(conn, actor, f"FLIGHT_{action.upper()}", flight_id,
                     {"version": new_version, **payload, "event_id": event_id,
                      "before": {field: flight[field] for field in fields},
                      "after": {field: updated[field] for field in fields}}, reason)
    return event_id
