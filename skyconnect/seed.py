"""Synthetic demo data. Every person, booking and reference here is invented."""
from datetime import date, timedelta

from werkzeug.security import generate_password_hash

from .db import _connect, init_schema, utcnow

PASSENGER_PASSWORD = "Passenger#2026"
OPS_PASSWORD = "OpsControl#2026"

# (number, origin, destination, dep, arr, seats)
ROUTES = [
    ("SC101", "MIA", "ATL", "07:00", "09:05", 6),
    ("SC103", "MIA", "ATL", "10:30", "12:35", 2),
    ("SC105", "MIA", "ATL", "14:15", "16:20", 0),   # sold out: must never be offered
    ("SC107", "MIA", "ATL", "19:00", "21:05", 40),
    ("SC201", "MIA", "DFW", "08:00", "10:15", 4),
    ("SC203", "MIA", "DFW", "13:00", "15:15", 12),
    ("SC205", "MIA", "DFW", "18:30", "20:45", 25),
    ("SC301", "MIA", "JFK", "06:45", "09:50", 3),
    ("SC303", "MIA", "JFK", "12:00", "15:05", 9),
    ("SC305", "MIA", "JFK", "17:30", "20:35", 30),
]
GATES = ["D12", "D14", "D17", "D21", "D25", "E4", "E6", "E8", "F3", "F7"]

# (passenger_id, name, email, locale, username, booking_ref, flight_number)
PASSENGERS = [
    ("P001", "Maria Delgado", "maria.d@example.test", "es", "maria.d", "QX7RTA", "SC101"),
    ("P002", "James Okafor", "james.o@example.test", "en", "james.o", "QX8LMB", "SC101"),
    ("P003", "Lucia Ferreira", "lucia.f@example.test", "pt", "lucia.f", "QX9PNC", "SC101"),
    ("P004", "Jean-Baptiste Pierre", "jb.p@example.test", "ht", "jb.p", "QY1KDD", "SC201"),
    ("P005", "Hannah Whitfield", "hannah.w@example.test", "en", "hannah.w", "QY2WRE", "SC201"),
    ("P006", "Diego Navarro", "diego.n@example.test", "es", "diego.n", "QY3ZSF", "SC301"),
    ("P007", "Priya Raman", "priya.r@example.test", "en", "priya.r", "QY4HTG", "SC301"),
    ("P008", "Tomas Beaulieu", "tomas.b@example.test", "en", "tomas.b", "QY5JVH", "SC303"),
]

OPS_USERS = ["ops.controller", "ops.lead"]


def flight_id(number: str, day: date) -> str:
    return f"{number}-{day.isoformat()}"


def seed(db_path: str, sabre_path: str, base_day: date | None = None):
    """Create both databases from scratch and load synthetic data.

    Flights are generated for tomorrow and the day after so the demo never
    shows flights that have already departed.
    """
    init_schema(db_path, sabre_path)
    base_day = base_day or (date.today() + timedelta(days=1))
    now = utcnow()
    db, sabre = _connect(db_path), _connect(sabre_path)

    db.execute("BEGIN")
    sabre.execute("BEGIN")
    for offset in (0, 1):
        day = base_day + timedelta(days=offset)
        for i, (num, org, dst, dep, arr, seats) in enumerate(ROUTES):
            fid = flight_id(num, day)
            sched_dep = f"{day.isoformat()}T{dep}"
            db.execute(
                "INSERT INTO Flight VALUES (?,?,?,?,?,?,?)",
                (fid, num, day.isoformat(), org, dst, sched_dep, f"{day.isoformat()}T{arr}"),
            )
            db.execute(
                "INSERT INTO FlightStatus (flight_id, status, gate, delay_minutes, est_dep,"
                " source_version, updated_at) VALUES (?, 'SCHEDULED', ?, 0, ?, 1, ?)",
                (fid, GATES[i], sched_dep, now),
            )
            # Day-two flights get plenty of seats so next-day options exist.
            sabre.execute(
                "INSERT INTO SabreInventory VALUES (?, ?)",
                (fid, seats if offset == 0 else 20),
            )

    for pid, name, email, locale, username, ref, num in PASSENGERS:
        fid = flight_id(num, base_day)
        db.execute(
            "INSERT INTO Passenger (passenger_id, full_name, email, locale, consent_version,"
            " notify_in_app, notify_email) VALUES (?,?,?,?, 'v1.0', 1, 1)",
            (pid, name, email, locale),
        )
        db.execute(
            "INSERT INTO AppUser (username, password_hash, role, passenger_id)"
            " VALUES (?, ?, 'passenger', ?)",
            (username, generate_password_hash(PASSENGER_PASSWORD), pid),
        )
        db.execute("INSERT INTO Itinerary VALUES (?,?,?,?)", (ref, pid, fid, now))
        sabre.execute("INSERT INTO SabreBooking VALUES (?,?,?)", (ref, pid, fid))

    for username in OPS_USERS:
        db.execute(
            "INSERT INTO AppUser (username, password_hash, role) VALUES (?, ?, 'ops_controller')",
            (username, generate_password_hash(OPS_PASSWORD)),
        )
    sabre.execute("INSERT INTO SabreControl VALUES (1, 'normal')")
    db.execute("COMMIT")
    sabre.execute("COMMIT")
    db.close()
    sabre.close()
    return base_day
