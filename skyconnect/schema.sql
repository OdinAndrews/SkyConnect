-- SkyConnect operational database (system of record for SkyConnect-owned data).
-- Mirrors the Assignment 3 logical tables (Section 5.2). Sabre remains the booking
-- authority; it lives in a separate database (see sabre_schema.sql).

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS Passenger (
    passenger_id     TEXT PRIMARY KEY,
    full_name        TEXT NOT NULL,
    email            TEXT NOT NULL,
    locale           TEXT NOT NULL DEFAULT 'en'
                     CHECK (locale IN ('en', 'es', 'pt', 'ht')),
    consent_version  TEXT NOT NULL,
    notify_in_app    INTEGER NOT NULL DEFAULT 1 CHECK (notify_in_app IN (0, 1)),
    notify_email     INTEGER NOT NULL DEFAULT 0 CHECK (notify_email IN (0, 1))
);

CREATE TABLE IF NOT EXISTS AppUser (
    user_id          INTEGER PRIMARY KEY AUTOINCREMENT,
    username         TEXT NOT NULL UNIQUE,
    password_hash    TEXT NOT NULL,
    role             TEXT NOT NULL CHECK (role IN ('passenger', 'ops_controller')),
    passenger_id     TEXT REFERENCES Passenger(passenger_id),
    failed_attempts  INTEGER NOT NULL DEFAULT 0,
    locked_until     TEXT,
    CHECK ((role = 'passenger' AND passenger_id IS NOT NULL)
        OR (role <> 'passenger' AND passenger_id IS NULL))
);

CREATE TABLE IF NOT EXISTS Flight (
    flight_id        TEXT PRIMARY KEY,
    flight_number    TEXT NOT NULL,
    flight_date      TEXT NOT NULL,
    origin           TEXT NOT NULL,
    destination      TEXT NOT NULL,
    sched_dep        TEXT NOT NULL,
    sched_arr        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS FlightStatus (
    flight_id        TEXT PRIMARY KEY REFERENCES Flight(flight_id),
    status           TEXT NOT NULL
                     CHECK (status IN ('SCHEDULED', 'DELAYED', 'CANCELLED')),
    gate             TEXT,
    delay_minutes    INTEGER NOT NULL DEFAULT 0 CHECK (delay_minutes >= 0),
    est_dep          TEXT NOT NULL,
    source_version   INTEGER NOT NULL DEFAULT 1,
    updated_at       TEXT NOT NULL
);

-- Read model of the passenger's current itinerary. booking_ref points to Sabre,
-- which stays authoritative; this row is only updated after Sabre confirms.
CREATE TABLE IF NOT EXISTS Itinerary (
    booking_ref      TEXT PRIMARY KEY,
    passenger_id     TEXT NOT NULL REFERENCES Passenger(passenger_id),
    flight_id        TEXT NOT NULL REFERENCES Flight(flight_id),
    updated_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS RebookingRequest (
    request_id       TEXT PRIMARY KEY,
    idempotency_key  TEXT NOT NULL UNIQUE,
    passenger_id     TEXT NOT NULL REFERENCES Passenger(passenger_id),
    booking_ref      TEXT NOT NULL REFERENCES Itinerary(booking_ref),
    from_flight_id   TEXT NOT NULL REFERENCES Flight(flight_id),
    to_flight_id     TEXT NOT NULL REFERENCES Flight(flight_id),
    status           TEXT NOT NULL
                     CHECK (status IN ('PENDING', 'CONFIRMED', 'FAILED')),
    sabre_ref        TEXT,
    detail           TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

-- Transactional outbox / event archive (ADR-02). Written in the same transaction
-- as the business change; dispatched afterwards.
CREATE TABLE IF NOT EXISTS Event (
    event_id         TEXT PRIMARY KEY,
    event_type       TEXT NOT NULL,
    entity_id        TEXT NOT NULL,
    entity_version   INTEGER NOT NULL,
    payload          TEXT NOT NULL,
    occurred_at      TEXT NOT NULL,
    published_at     TEXT
);

CREATE TABLE IF NOT EXISTS NotificationDelivery (
    delivery_id      INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id         TEXT NOT NULL REFERENCES Event(event_id),
    passenger_id     TEXT NOT NULL REFERENCES Passenger(passenger_id),
    channel          TEXT NOT NULL CHECK (channel IN ('in_app', 'email')),
    message          TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN ('QUEUED', 'DELIVERED', 'FAILED')),
    created_at       TEXT NOT NULL,
    delivered_at     TEXT,
    latency_ms       INTEGER,
    UNIQUE (event_id, passenger_id, channel)
);

CREATE TABLE IF NOT EXISTS AuditRecord (
    audit_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_id         TEXT NOT NULL,
    action           TEXT NOT NULL,
    entity           TEXT,
    detail           TEXT,
    reason           TEXT,
    at               TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_itinerary_flight ON Itinerary(flight_id);
CREATE INDEX IF NOT EXISTS idx_notif_passenger ON NotificationDelivery(passenger_id);
CREATE INDEX IF NOT EXISTS idx_event_unpublished ON Event(published_at);
CREATE INDEX IF NOT EXISTS idx_rebook_status ON RebookingRequest(status);
