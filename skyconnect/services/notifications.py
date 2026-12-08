"""Passenger notifications (FR-PP-02, FR-PP-06, FR-PP-07, NFR-PERF-01).

Each event produces at most one message per passenger per consented channel
(UNIQUE(event_id, passenger_id, channel)), so a re-dispatched event never spams.
Delivery is simulated: in-app messages are stored for the passenger dashboard and
email goes to a mock provider. Latency is measured from the moment the event was
recorded to the moment the message was delivered.
"""
import json
from datetime import datetime

from ..db import utcnow

# Template text for the four Assignment 2 languages. The Spanish, Portuguese and
# Haitian Creole strings are drafts that need review by a fluent speaker.
TEMPLATES = {
    "delay": {
        "en": "Flight {flight} to {dest} is delayed {mins} min. New departure {dep}. {extra}",
        "es": "El vuelo {flight} a {dest} tiene un retraso de {mins} min. Nueva salida {dep}. {extra}",
        "pt": "O voo {flight} para {dest} está atrasado {mins} min. Nova partida {dep}. {extra}",
        "ht": "Vòl {flight} pou {dest} an reta {mins} minit. Nouvo lè depa {dep}. {extra}",
    },
    "cancel": {
        "en": "Flight {flight} to {dest} has been cancelled. {extra}",
        "es": "El vuelo {flight} a {dest} ha sido cancelado. {extra}",
        "pt": "O voo {flight} para {dest} foi cancelado. {extra}",
        "ht": "Vòl {flight} pou {dest} anile. {extra}",
    },
    "gate": {
        "en": "Gate change: flight {flight} to {dest} now departs from gate {gate}.",
        "es": "Cambio de puerta: el vuelo {flight} a {dest} sale ahora por la puerta {gate}.",
        "pt": "Mudança de portão: o voo {flight} para {dest} parte agora do portão {gate}.",
        "ht": "Chanjman pòtay: vòl {flight} pou {dest} ap pati kounye a nan pòtay {gate}.",
    },
    "rebook_offer": {
        "en": "You can choose another flight in the SkyConnect app.",
        "es": "Puede elegir otro vuelo en la app de SkyConnect.",
        "pt": "Você pode escolher outro voo no app SkyConnect.",
        "ht": "Ou ka chwazi yon lòt vòl nan aplikasyon SkyConnect la.",
    },
    "rebooked": {
        "en": "Confirmed: booking {ref} is now on flight {flight} departing {dep}. Sabre ref {sabre}.",
        "es": "Confirmado: la reserva {ref} está ahora en el vuelo {flight} con salida {dep}. Ref. Sabre {sabre}.",
        "pt": "Confirmado: a reserva {ref} está agora no voo {flight} com partida {dep}. Ref. Sabre {sabre}.",
        "ht": "Konfime: rezèvasyon {ref} kounye a sou vòl {flight} ki pati {dep}. Ref Sabre {sabre}.",
    },
}


def _channels(passenger) -> list[str]:
    channels = []
    if passenger["notify_in_app"]:
        channels.append("in_app")
    if passenger["notify_email"]:
        channels.append("email")
    return channels


def _deliver(conn, event, passenger, message: str):
    """Queue then deliver one message per consented channel, idempotently."""
    occurred = datetime.fromisoformat(event["occurred_at"])
    for channel in _channels(passenger):
        cur = conn.execute(
            "INSERT OR IGNORE INTO NotificationDelivery (event_id, passenger_id, channel,"
            " message, status, created_at) VALUES (?,?,?,?, 'QUEUED', ?)",
            (event["event_id"], passenger["passenger_id"], channel, message, utcnow()),
        )
        if cur.rowcount == 0:
            continue  # already sent for this event: duplicate dispatch is a no-op
        delivered_at = utcnow()
        latency = int((datetime.fromisoformat(delivered_at) - occurred).total_seconds() * 1000)
        # Mock providers always accept. A real provider's acknowledgement would set
        # DELIVERED; a rejection would set FAILED and trigger the fallback channel.
        conn.execute(
            "UPDATE NotificationDelivery SET status = 'DELIVERED', delivered_at = ?,"
            " latency_ms = ? WHERE delivery_id = ?",
            (delivered_at, latency, cur.lastrowid),
        )


def _fmt_time(iso: str) -> str:
    return iso.replace("T", " ")[:16]


def on_flight_event(conn, event):
    from .rebooking import is_eligible  # local import avoids a cycle

    payload = json.loads(event["payload"])
    flight = conn.execute(
        "SELECT f.*, s.status, s.gate, s.delay_minutes, s.est_dep FROM Flight f"
        " JOIN FlightStatus s USING (flight_id) WHERE f.flight_id = ?",
        (event["entity_id"],),
    ).fetchone()
    passengers = conn.execute(
        "SELECT p.* FROM Passenger p JOIN Itinerary i USING (passenger_id)"
        " WHERE i.flight_id = ?",
        (event["entity_id"],),
    ).fetchall()
    for p in passengers:
        lang = p["locale"] if p["locale"] in TEMPLATES["delay"] else "en"
        extra = TEMPLATES["rebook_offer"][lang] if is_eligible(flight) else ""
        if event["event_type"] == "FlightDelayed":
            msg = TEMPLATES["delay"][lang].format(
                flight=flight["flight_number"], dest=flight["destination"],
                mins=payload["delay_minutes"], dep=_fmt_time(payload["est_dep"]), extra=extra)
        elif event["event_type"] == "FlightCancelled":
            msg = TEMPLATES["cancel"][lang].format(
                flight=flight["flight_number"], dest=flight["destination"], extra=extra)
        else:
            msg = TEMPLATES["gate"][lang].format(
                flight=flight["flight_number"], dest=flight["destination"], gate=payload["gate"])
        _deliver(conn, event, p, msg.strip())


def on_rebooking_confirmed(conn, event):
    payload = json.loads(event["payload"])
    p = conn.execute(
        "SELECT * FROM Passenger WHERE passenger_id = ?", (payload["passenger_id"],)
    ).fetchone()
    lang = p["locale"] if p["locale"] in TEMPLATES["rebooked"] else "en"
    msg = TEMPLATES["rebooked"][lang].format(
        ref=payload["booking_ref"], flight=payload["to_flight_number"],
        dep=_fmt_time(payload["to_est_dep"]), sabre=payload["sabre_ref"])
    _deliver(conn, event, p, msg)


def for_passenger(conn, passenger_id: str, limit: int = 20):
    return conn.execute(
        "SELECT * FROM NotificationDelivery WHERE passenger_id = ? AND channel = 'in_app'"
        " ORDER BY delivery_id DESC LIMIT ?",
        (passenger_id, limit),
    ).fetchall()


def latency_stats(conn) -> dict:
    rows = [r[0] for r in conn.execute(
        "SELECT latency_ms FROM NotificationDelivery WHERE latency_ms IS NOT NULL"
        " ORDER BY latency_ms").fetchall()]
    if not rows:
        return {"count": 0}

    def pct(p):
        return rows[min(len(rows) - 1, int(round(p / 100 * len(rows) + 0.5)) - 1)]

    return {"count": len(rows), "p95_ms": pct(95), "p99_ms": pct(99), "max_ms": rows[-1],
            "within_90s_pct": round(100 * sum(r <= 90_000 for r in rows) / len(rows), 1)}
