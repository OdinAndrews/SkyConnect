"""Transactional outbox and in-process dispatcher (ADR-02).

In production the dispatcher would publish to a managed broker. In the prototype
it delivers to in-process consumers, but the guarantees are the same: an event is
written in the same transaction as the change, published after commit, and each
consumer is idempotent so re-dispatching an event has no extra effect.
"""
import json
import uuid

from ..db import transaction, utcnow


def emit(conn, event_type: str, entity_id: str, entity_version: int, payload: dict) -> str:
    """Write an event to the outbox. Must be called inside the business transaction."""
    event_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO Event (event_id, event_type, entity_id, entity_version, payload,"
        " occurred_at) VALUES (?,?,?,?,?,?)",
        (event_id, event_type, entity_id, entity_version, json.dumps(payload), utcnow()),
    )
    return event_id


def dispatch_pending(conn) -> int:
    """Deliver every unpublished event to its consumers. Returns the number dispatched."""
    from . import notifications  # local import avoids a cycle

    consumers = {
        "FlightDelayed": [notifications.on_flight_event],
        "FlightCancelled": [notifications.on_flight_event],
        "GateChanged": [notifications.on_flight_event],
        "RebookingConfirmed": [notifications.on_rebooking_confirmed],
    }
    pending = conn.execute(
        "SELECT * FROM Event WHERE published_at IS NULL ORDER BY occurred_at, rowid"
    ).fetchall()
    for event in pending:
        with transaction(conn):
            for consumer in consumers.get(event["event_type"], []):
                consumer(conn, event)
            conn.execute(
                "UPDATE Event SET published_at = ? WHERE event_id = ?",
                (utcnow(), event["event_id"]),
            )
    return len(pending)
