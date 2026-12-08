import re
import sqlite3

import pytest

from skyconnect import create_app
from skyconnect.seed import OPS_PASSWORD, PASSENGER_PASSWORD, flight_id, seed


@pytest.fixture
def app(tmp_path):
    app = create_app({
        "TESTING": True,
        "DATABASE": str(tmp_path / "skyconnect.db"),
        "SABRE_DATABASE": str(tmp_path / "sabre.db"),
    })
    app.config["BASE_DAY"] = seed(app.config["DATABASE"], app.config["SABRE_DATABASE"])
    return app


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def db(app):
    conn = sqlite3.connect(app.config["DATABASE"], isolation_level=None)
    conn.row_factory = sqlite3.Row
    yield conn
    conn.close()


@pytest.fixture
def sabre(app):
    conn = sqlite3.connect(app.config["SABRE_DATABASE"], isolation_level=None)
    conn.row_factory = sqlite3.Row
    yield conn
    conn.close()


@pytest.fixture
def fid(app):
    """fid('SC101') -> flight_id for the first seeded day."""
    return lambda number, offset=0: flight_id(
        number, app.config["BASE_DAY"].fromordinal(app.config["BASE_DAY"].toordinal() + offset))


def csrf(client, path="/login") -> str:
    html = client.get(path).get_data(as_text=True)
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


def login(client, username, password=None):
    password = password or (OPS_PASSWORD if username.startswith("ops.") else PASSENGER_PASSWORD)
    return client.post("/login", data={"username": username, "password": password,
                                       "csrf_token": csrf(client)})


def post(client, path, data, page="/"):
    """POST with a valid CSRF token taken from the current session."""
    with client.session_transaction() as s:
        token = s["csrf_token"]
    return client.post(path, data={**data, "csrf_token": token})


def ops_update(client, db, flight, action, **fields):
    version = db.execute("SELECT source_version FROM FlightStatus WHERE flight_id = ?",
                         (flight,)).fetchone()[0]
    data = {"action": action, "version": version, "reason": "Thunderstorm ground stop", **fields}
    return post(client, f"/ops/flight/{flight}/update", data)
