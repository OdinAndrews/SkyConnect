-- Mock Sabre reservation system. Kept in its own database file so the prototype
-- honours ADR-03: Sabre owns seat inventory and bookings, and SkyConnect can only
-- change them through the adapter (no shared transaction).

CREATE TABLE IF NOT EXISTS SabreInventory (
    flight_id        TEXT PRIMARY KEY,
    seats_available  INTEGER NOT NULL CHECK (seats_available >= 0)
);

CREATE TABLE IF NOT EXISTS SabreBooking (
    booking_ref      TEXT PRIMARY KEY,
    passenger_id     TEXT NOT NULL,
    flight_id        TEXT NOT NULL
);

-- Exchanges keyed by SkyConnect's request_id, which makes the exchange idempotent:
-- retrying the same request never moves a passenger twice.
CREATE TABLE IF NOT EXISTS SabreExchange (
    request_id       TEXT PRIMARY KEY,
    sabre_ref        TEXT NOT NULL UNIQUE,
    booking_ref      TEXT NOT NULL,
    from_flight_id   TEXT NOT NULL,
    to_flight_id     TEXT NOT NULL,
    at               TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS SabreControl (
    id               INTEGER PRIMARY KEY CHECK (id = 1),
    mode             TEXT NOT NULL CHECK (mode IN ('normal', 'timeout', 'down'))
);
