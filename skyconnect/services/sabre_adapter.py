"""Sabre adapter (ADR-03) wrapping a mock Sabre reservation system.

SkyConnect never touches Sabre's tables directly. The adapter adds a circuit
breaker so repeated Sabre failures stop new calls for a cool-down period, and it
turns every Sabre problem into one of three typed errors that the Rebooking
service knows how to handle safely.

Failure injection (for testing and the demo) is set in SabreControl.mode:
  normal  – Sabre works.
  timeout – Sabre COMPLETES the exchange but the reply is lost. This is the
            dangerous case: SkyConnect must not assume failure or retry blindly.
  down    – Sabre refuses all calls; nothing changes.
"""
import time
import uuid

from ..db import transaction, utcnow


class SabreError(Exception):
    pass


class SabreUnavailable(SabreError):
    """Sabre could not be reached; the request did not happen."""


class CircuitOpen(SabreUnavailable):
    """Too many recent failures; the adapter is not calling Sabre for now."""


class SabreTimeout(SabreError):
    """No reply. The exchange may or may not have happened; must be reconciled."""


class SabreRejected(SabreError):
    """Sabre answered and refused the request (e.g. no seats)."""


class CircuitBreaker:
    def __init__(self, threshold: int = 3, cooldown_s: float = 30.0):
        self.threshold, self.cooldown_s = threshold, cooldown_s
        self.failures, self.opened_at = 0, None

    def before_call(self):
        if self.opened_at is not None:
            if time.monotonic() - self.opened_at < self.cooldown_s:
                raise CircuitOpen("Sabre is temporarily unavailable (circuit open).")
            self.opened_at = None  # half-open: allow one trial call

    def success(self):
        self.failures, self.opened_at = 0, None

    def failure(self):
        self.failures += 1
        if self.failures >= self.threshold:
            self.opened_at = time.monotonic()

    @property
    def state(self) -> str:
        if self.opened_at is None:
            return "closed"
        return "open" if time.monotonic() - self.opened_at < self.cooldown_s else "half-open"


class SabreAdapter:
    def __init__(self, sabre_conn, breaker: CircuitBreaker):
        self.db = sabre_conn
        self.breaker = breaker

    # -- mock Sabre internals -------------------------------------------------
    def _mode(self) -> str:
        return self.db.execute("SELECT mode FROM SabreControl WHERE id = 1").fetchone()["mode"]

    def _guard(self):
        self.breaker.before_call()
        if self._mode() == "down":
            self.breaker.failure()
            raise SabreUnavailable("Sabre is not responding.")

    # -- adapter API ----------------------------------------------------------
    def seat_availability(self, flight_ids: list[str]) -> dict[str, int]:
        self._guard()
        if not flight_ids:
            return {}
        marks = ",".join("?" * len(flight_ids))
        rows = self.db.execute(
            f"SELECT flight_id, seats_available FROM SabreInventory WHERE flight_id IN ({marks})",
            flight_ids).fetchall()
        self.breaker.success()
        return {r["flight_id"]: r["seats_available"] for r in rows}

    def exchange(self, request_id: str, booking_ref: str, from_flight: str, to_flight: str) -> str:
        """Move a booking to another flight. Idempotent on request_id. Returns sabre_ref."""
        self._guard()
        with transaction(self.db):
            done = self.db.execute(
                "SELECT sabre_ref FROM SabreExchange WHERE request_id = ?", (request_id,)
            ).fetchone()
            if done:
                sabre_ref = done["sabre_ref"]
            else:
                booking = self.db.execute(
                    "SELECT * FROM SabreBooking WHERE booking_ref = ?", (booking_ref,)).fetchone()
                if booking is None:
                    raise SabreRejected("Booking not found in Sabre.")
                if booking["flight_id"] != from_flight:
                    raise SabreRejected("Booking is no longer on the original flight.")
                seats = self.db.execute(
                    "SELECT seats_available FROM SabreInventory WHERE flight_id = ?",
                    (to_flight,)).fetchone()
                if seats is None or seats["seats_available"] < 1:
                    raise SabreRejected("No seats left on the selected flight.")
                self.db.execute("UPDATE SabreInventory SET seats_available = seats_available - 1"
                                " WHERE flight_id = ?", (to_flight,))
                self.db.execute("UPDATE SabreInventory SET seats_available = seats_available + 1"
                                " WHERE flight_id = ?", (from_flight,))
                self.db.execute("UPDATE SabreBooking SET flight_id = ? WHERE booking_ref = ?",
                                (to_flight, booking_ref))
                sabre_ref = "SBR-" + uuid.uuid4().hex[:8].upper()
                self.db.execute("INSERT INTO SabreExchange VALUES (?,?,?,?,?,?)",
                                (request_id, sabre_ref, booking_ref, from_flight, to_flight,
                                 utcnow()))
        if self._mode() == "timeout":
            self.breaker.failure()
            raise SabreTimeout("Sabre did not reply in time.")
        self.breaker.success()
        return sabre_ref

    def lookup_exchange(self, request_id: str) -> str | None:
        """Ask Sabre whether an exchange already happened (used for reconciliation)."""
        self._guard()
        row = self.db.execute(
            "SELECT sabre_ref FROM SabreExchange WHERE request_id = ?", (request_id,)).fetchone()
        self.breaker.success()
        return row["sabre_ref"] if row else None

    # -- demo controls ----------------------------------------------------------
    def set_mode(self, mode: str):
        if mode not in ("normal", "timeout", "down"):
            raise ValueError(mode)
        self.db.execute("UPDATE SabreControl SET mode = ? WHERE id = 1", (mode,))
        if mode == "normal":
            self.breaker.success()

    def mode(self) -> str:
        return self._mode()
