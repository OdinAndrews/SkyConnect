"""SkyConnect prototype test suite. Test IDs (T1–T8) match the Part 6 test table."""
import json
import re
import sqlite3
import time

import pytest

from conftest import login, ops_update, post


def text(resp):
    return resp.get_data(as_text=True)


def idem_key(html):
    return re.search(r'name="idempotency_key" value="([^"]+)"', html).group(1)


def delay_sc101(client, db, fid, minutes=120):
    login(client, "ops.controller")
    r = ops_update(client, db, fid("SC101"), "delay", delay_minutes=minutes)
    assert r.status_code == 302
    client.post("/logout", data={"csrf_token": _token(client)})


def _token(client):
    with client.session_transaction() as s:
        return s["csrf_token"]


# --- T1 Successful login --------------------------------------------------------

def test_T1_successful_login_routes_each_role(client):
    r = login(client, "maria.d")
    assert r.status_code == 302
    assert client.get("/", follow_redirects=True).request.path == "/passenger"
    client.post("/logout", data={"csrf_token": _token(client)})
    login(client, "ops.controller")
    assert client.get("/", follow_redirects=True).request.path == "/ops"


# --- T2 Invalid / unauthorized login -----------------------------------------------

def test_T2_wrong_password_and_unknown_user_get_same_generic_error(client):
    r1 = login(client, "maria.d", "wrong-password")
    r2 = login(client, "nobody.here", "wrong-password")
    assert r1.status_code == r2.status_code == 401
    assert "Invalid username or password." in text(r1)
    assert "Invalid username or password." in text(r2)
    assert client.get("/passenger").status_code == 302  # still not signed in


def test_T2_account_locks_after_five_failures(client, db):
    for _ in range(5):
        login(client, "james.o", "bad")
    r = login(client, "james.o")  # correct password, but locked
    assert r.status_code == 401 and "temporarily locked" in text(r)
    assert db.execute("SELECT locked_until FROM AppUser WHERE username='james.o'").fetchone()[0]


def test_T2_passwords_are_hashed_not_stored(db):
    hashes = [r[0] for r in db.execute("SELECT password_hash FROM AppUser")]
    assert all(h.startswith(("scrypt:", "pbkdf2:")) for h in hashes)
    assert not any("Passenger#2026" in h for h in hashes)


# --- T3 Main workflow (acceptance test for UC-02/UC-03) ------------------------------

def test_T3_acceptance_delay_notify_rebook_confirm(client, db, sabre, fid):
    # GIVEN Maria is booked on SC101, which OCC delays by 2 hours
    delay_sc101(client, db, fid)

    # THEN all 3 SC101 passengers are notified on both consented channels,
    # in their own language
    rows = db.execute("SELECT passenger_id, channel, message, status FROM NotificationDelivery"
                      " ORDER BY passenger_id, channel").fetchall()
    assert len(rows) == 6 and all(r["status"] == "DELIVERED" for r in rows)
    maria_msg = next(r["message"] for r in rows if r["passenger_id"] == "P001")
    assert "retraso de 120 min" in maria_msg  # Spanish (FR-PP-07)

    # WHEN Maria signs in she sees the alert and can view alternatives
    login(client, "maria.d")
    home = text(client.get("/passenger"))
    assert "retraso de 120 min" in home and "See alternative flights" in home
    page = client.get("/passenger/booking/QX7RTA/alternatives")
    html = text(page)
    assert "SC103" in html and "SC107" in html
    assert fid("SC105") not in html  # today's SC105 is sold out: never offered

    # AND she rebooks onto SC103
    seats_before = sabre.execute("SELECT seats_available FROM SabreInventory WHERE flight_id=?",
                                 (fid("SC103"),)).fetchone()[0]
    r = post(client, "/passenger/booking/QX7RTA/rebook",
             {"to_flight_id": fid("SC103"), "idempotency_key": idem_key(html)})
    assert r.status_code == 302
    confirm = text(client.get(r.location))

    # THEN a confirmation with a Sabre reference is displayed
    assert "You're rebooked" in confirm and "SBR-" in confirm
    # AND both databases are updated consistently
    assert db.execute("SELECT flight_id FROM Itinerary WHERE booking_ref='QX7RTA'"
                      ).fetchone()[0] == fid("SC103")
    assert sabre.execute("SELECT flight_id FROM SabreBooking WHERE booking_ref='QX7RTA'"
                         ).fetchone()[0] == fid("SC103")
    assert sabre.execute("SELECT seats_available FROM SabreInventory WHERE flight_id=?",
                         (fid("SC103"),)).fetchone()[0] == seats_before - 1
    # AND a confirmation notification and audit trail exist
    assert "Confirmado" in text(client.get("/passenger"))
    actions = [r[0] for r in db.execute("SELECT action FROM AuditRecord ORDER BY audit_id")]
    assert {"FLIGHT_DELAY", "REBOOK_REQUESTED", "REBOOK_CONFIRMED"} <= set(actions)


def test_T3_on_time_flight_is_not_eligible(client):
    login(client, "maria.d")
    r = client.get("/passenger/booking/QX7RTA/alternatives")
    assert r.status_code == 302  # redirected home with an explanation


# --- T4 Invalid input --------------------------------------------------------------

@pytest.mark.parametrize("fields,message", [
    ({"delay_minutes": "abc"}, "whole number"),
    ({"delay_minutes": "0"}, "between 5 and 1440"),
    ({"delay_minutes": "5000"}, "between 5 and 1440"),
    ({"delay_minutes": "60", "reason": ""}, "reason of 5"),
])
def test_T4_invalid_delay_input_rejected_and_nothing_changes(client, db, fid, fields, message):
    login(client, "ops.controller")
    r = ops_update(client, db, fid("SC101"), "delay", **fields)
    assert message in text(client.get(r.location))
    row = db.execute("SELECT status, source_version FROM FlightStatus WHERE flight_id=?",
                     (fid("SC101"),)).fetchone()
    assert (row["status"], row["source_version"]) == ("SCHEDULED", 1)
    assert db.execute("SELECT COUNT(*) FROM Event").fetchone()[0] == 0


def test_T4_invalid_gate_rejected(client, db, fid):
    login(client, "ops.controller")
    r = ops_update(client, db, fid("SC101"), "gate", gate="Z99")
    assert "Gate must look like" in text(client.get(r.location))


def test_T4_html_in_input_is_escaped_not_executed(client, db, fid):
    login(client, "ops.controller")
    ops_update(client, db, fid("SC101"), "delay", delay_minutes="30",
               reason="<script>alert(1)</script>")
    audit_html = text(client.get("/ops/audit"))
    assert "<script>alert(1)</script>" not in audit_html
    assert "&lt;script&gt;" in audit_html


def test_T4_forged_rebook_target_rejected(client, db, fid):
    delay_sc101(client, db, fid)
    login(client, "maria.d")
    html = text(client.get("/passenger/booking/QX7RTA/alternatives"))
    key = idem_key(html)
    for target in (fid("SC105"), fid("SC201"), "'; DROP TABLE Flight;--"):
        r = post(client, "/passenger/booking/QX7RTA/rebook",
                 {"to_flight_id": target, "idempotency_key": key})
        assert "no longer available" in text(client.get(r.location))
    assert db.execute("SELECT COUNT(*) FROM RebookingRequest").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM Flight").fetchone()[0] == 20  # table intact


def test_T4_bad_idempotency_key_rejected(client, db, fid):
    delay_sc101(client, db, fid)
    login(client, "maria.d")
    r = post(client, "/passenger/booking/QX7RTA/rebook",
             {"to_flight_id": fid("SC103"), "idempotency_key": "not-a-uuid"})
    assert "form has expired" in text(client.get(r.location))


# --- T5 Database transactions --------------------------------------------------------

def test_T5_stale_update_rejected_with_no_partial_write(client, db, fid):
    login(client, "ops.controller")
    r = post(client, f"/ops/flight/{fid('SC101')}/update",
             {"action": "delay", "version": "0", "delay_minutes": "30", "reason": "Old screen"})
    assert "updated by someone else" in text(client.get(r.location))
    assert db.execute("SELECT COUNT(*) FROM Event").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM AuditRecord WHERE action LIKE 'FLIGHT_%'"
                      ).fetchone()[0] == 0


def test_T5_failure_mid_transaction_rolls_back_everything(app, client, db, fid, monkeypatch):
    from skyconnect.services import audit

    def boom(*a, **k):
        raise RuntimeError("simulated crash after status update, before commit")
    login(client, "ops.controller")  # sign in first: login writes an audit row too
    monkeypatch.setattr(audit, "record", boom)
    app.config["PROPAGATE_EXCEPTIONS"] = False  # let the 500 handler run as in production
    r = ops_update(client, db, fid("SC101"), "delay", delay_minutes="45")
    assert r.status_code == 500
    row = db.execute("SELECT status, delay_minutes, source_version FROM FlightStatus"
                     " WHERE flight_id=?", (fid("SC101"),)).fetchone()
    assert tuple(row) == ("SCHEDULED", 0, 1)
    assert db.execute("SELECT COUNT(*) FROM Event").fetchone()[0] == 0


def test_T5_double_submit_is_idempotent(client, db, sabre, fid):
    delay_sc101(client, db, fid)
    login(client, "maria.d")
    key = idem_key(text(client.get("/passenger/booking/QX7RTA/alternatives")))
    seats = sabre.execute("SELECT seats_available FROM SabreInventory WHERE flight_id=?",
                          (fid("SC107"),)).fetchone()[0]
    r1 = post(client, "/passenger/booking/QX7RTA/rebook",
              {"to_flight_id": fid("SC107"), "idempotency_key": key})
    r2 = post(client, "/passenger/booking/QX7RTA/rebook",
              {"to_flight_id": fid("SC107"), "idempotency_key": key})
    assert r1.location == r2.location
    assert db.execute("SELECT COUNT(*) FROM RebookingRequest").fetchone()[0] == 1
    assert sabre.execute("SELECT seats_available FROM SabreInventory WHERE flight_id=?",
                         (fid("SC107"),)).fetchone()[0] == seats - 1


def test_T5_duplicate_event_dispatch_sends_no_duplicate_notifications(app, client, db, fid):
    from skyconnect.db import get_db
    from skyconnect.services import events
    delay_sc101(client, db, fid)
    before = db.execute("SELECT COUNT(*) FROM NotificationDelivery").fetchone()[0]
    db.execute("UPDATE Event SET published_at = NULL")  # simulate broker redelivery
    with app.app_context():
        events.dispatch_pending(get_db())
    assert db.execute("SELECT COUNT(*) FROM NotificationDelivery").fetchone()[0] == before


def test_T5_startup_dispatches_committed_alert_after_interruption(app, db, fid, monkeypatch):
    import run
    from skyconnect.db import get_db
    from skyconnect.services import flight_status

    flight = fid("SC101")
    with app.app_context():
        event_id = flight_status.update_status(
            get_db(), "ops.controller", flight, "cancel", reason="Ground stop",
            expected_version=1)
    assert db.execute("SELECT published_at FROM Event WHERE event_id=?", (event_id,)).fetchone()[0] is None

    monkeypatch.setattr(run, "app", app)
    run.prepare_demo()
    run.prepare_demo()
    assert db.execute("SELECT published_at FROM Event WHERE event_id=?", (event_id,)).fetchone()[0]
    assert db.execute("SELECT COUNT(*) FROM NotificationDelivery WHERE event_id=?",
                      (event_id,)).fetchone()[0] == 6


def test_T5_flight_audit_records_before_and_after_status(client, db, fid):
    login(client, "ops.controller")
    flight = fid("SC101")
    ops_update(client, db, flight, "delay", delay_minutes="120")
    ops_update(client, db, flight, "cancel")

    rows = db.execute("SELECT detail, actor_id, reason FROM AuditRecord WHERE entity=?"
                      " ORDER BY audit_id", (flight,)).fetchall()
    delayed, cancelled = [json.loads(row["detail"]) for row in rows]
    assert delayed["before"]["status"] == "SCHEDULED"
    assert delayed["before"]["delay_minutes"] == 0
    assert delayed["after"]["status"] == "DELAYED"
    assert delayed["after"]["delay_minutes"] == 120
    assert cancelled["before"] == delayed["after"]
    assert cancelled["after"]["status"] == "CANCELLED"
    assert all(row["actor_id"] == "ops.controller" and row["reason"] for row in rows)


# --- T6 Authorization -------------------------------------------------------------

def test_T6_passenger_cannot_use_ops_functions(client, db, fid):
    login(client, "maria.d")
    assert client.get("/ops").status_code == 403
    assert client.get("/ops/audit").status_code == 403
    r = post(client, f"/ops/flight/{fid('SC101')}/update",
             {"action": "cancel", "version": "1", "reason": "Unauthorized attempt"})
    assert r.status_code == 403
    assert db.execute("SELECT status FROM FlightStatus WHERE flight_id=?",
                      (fid("SC101"),)).fetchone()[0] == "SCHEDULED"


def test_T6_passenger_cannot_see_or_rebook_another_passengers_booking(client, db, fid):
    delay_sc101(client, db, fid)
    login(client, "james.o")  # QX7RTA belongs to Maria
    assert client.get("/passenger/booking/QX7RTA/alternatives").status_code == 404
    key = idem_key(text(client.get("/passenger/booking/QX8LMB/alternatives")))
    r = post(client, "/passenger/booking/QX7RTA/rebook",
             {"to_flight_id": fid("SC103"), "idempotency_key": key})
    assert r.status_code == 404
    assert db.execute("SELECT COUNT(*) FROM RebookingRequest").fetchone()[0] == 0


def test_T6_ops_cannot_rebook_as_passenger_and_anonymous_is_redirected(client, fid):
    assert client.get("/passenger").status_code == 302
    assert client.get("/ops").status_code == 302
    login(client, "ops.controller")
    assert client.get("/passenger").status_code == 403


def test_T6_post_without_csrf_token_rejected(client, db, fid):
    login(client, "ops.controller")
    r = client.post(f"/ops/flight/{fid('SC101')}/update",
                    data={"action": "cancel", "version": "1", "reason": "CSRF attempt"})
    assert r.status_code == 400
    assert db.execute("SELECT status FROM FlightStatus WHERE flight_id=?",
                      (fid("SC101"),)).fetchone()[0] == "SCHEDULED"


# --- T7 Error / failure conditions ---------------------------------------------------

def set_sabre(sabre, mode):
    sabre.execute("UPDATE SabreControl SET mode=?", (mode,))


def test_T7_sabre_timeout_stays_pending_then_reconciles_without_double_booking(
        client, db, sabre, fid):
    delay_sc101(client, db, fid)
    login(client, "maria.d")
    key = idem_key(text(client.get("/passenger/booking/QX7RTA/alternatives")))
    seats = sabre.execute("SELECT seats_available FROM SabreInventory WHERE flight_id=?",
                          (fid("SC107"),)).fetchone()[0]
    set_sabre(sabre, "timeout")
    r = post(client, "/passenger/booking/QX7RTA/rebook",
             {"to_flight_id": fid("SC107"), "idempotency_key": key})
    page = text(client.get(r.location))
    assert "Waiting for confirmation" in page and "not confirmed yet" in page
    # Sabre actually did the exchange, but SkyConnect must not claim it yet
    assert db.execute("SELECT flight_id FROM Itinerary WHERE booking_ref='QX7RTA'"
                      ).fetchone()[0] == fid("SC101")

    set_sabre(sabre, "normal")
    client.post("/logout", data={"csrf_token": _token(client)})
    login(client, "ops.controller")
    r = post(client, "/ops/reconcile", {})
    assert "1 confirmed" in text(client.get(r.location))
    assert db.execute("SELECT status FROM RebookingRequest").fetchone()[0] == "CONFIRMED"
    assert db.execute("SELECT flight_id FROM Itinerary WHERE booking_ref='QX7RTA'"
                      ).fetchone()[0] == fid("SC107")
    assert sabre.execute("SELECT seats_available FROM SabreInventory WHERE flight_id=?",
                         (fid("SC107"),)).fetchone()[0] == seats - 1  # exactly one seat used


def test_T7_stale_reconciliation_results_leave_confirmation_intact(app, client, db, sabre, fid):
    from skyconnect.db import get_db
    from skyconnect.services import rebooking

    delay_sc101(client, db, fid)
    login(client, "maria.d")
    key = idem_key(text(client.get("/passenger/booking/QX7RTA/alternatives")))
    set_sabre(sabre, "timeout")
    post(client, "/passenger/booking/QX7RTA/rebook",
         {"to_flight_id": fid("SC107"), "idempotency_key": key})
    pending = db.execute("SELECT * FROM RebookingRequest").fetchone()
    assert pending["status"] == "PENDING"
    sabre_ref = sabre.execute("SELECT sabre_ref FROM SabreExchange WHERE request_id=?",
                             (pending["request_id"],)).fetchone()[0]

    with app.app_context():
        conn = get_db()
        rebooking._confirm(conn, pending, sabre_ref, "ops.controller")
        rebooking._mark(conn, pending, "PENDING", "Late timeout", "maria.d")
        rebooking._confirm(conn, pending, sabre_ref, "ops.lead")

    req = db.execute("SELECT status, sabre_ref FROM RebookingRequest").fetchone()
    assert tuple(req) == ("CONFIRMED", sabre_ref)
    assert db.execute("SELECT COUNT(*) FROM Event WHERE event_type='RebookingConfirmed'").fetchone()[0] == 1
    assert db.execute("SELECT COUNT(*) FROM AuditRecord WHERE action='REBOOK_CONFIRMED'").fetchone()[0] == 1


def test_T7_sabre_down_shows_message_and_circuit_breaker_opens(app, client, db, sabre, fid):
    delay_sc101(client, db, fid)
    set_sabre(sabre, "down")
    login(client, "maria.d")
    for _ in range(3):
        page = text(client.get("/passenger/booking/QX7RTA/alternatives"))
        assert "be checked right now" in page
    assert app.extensions["sabre_breaker"].state == "open"


def test_T7_seat_taken_between_listing_and_submit_fails_cleanly(client, db, sabre, fid):
    delay_sc101(client, db, fid)
    login(client, "maria.d")
    key = idem_key(text(client.get("/passenger/booking/QX7RTA/alternatives")))
    # Seats disappear after alternatives were shown, but before Sabre processes the exchange
    from skyconnect.services import sabre_adapter
    original = sabre_adapter.SabreAdapter.exchange

    def sell_out_then_exchange(self, *args):
        self.db.execute("UPDATE SabreInventory SET seats_available=0 WHERE flight_id=?",
                        (fid("SC103"),))
        return original(self, *args)
    sabre_adapter.SabreAdapter.exchange = sell_out_then_exchange
    try:
        r = post(client, "/passenger/booking/QX7RTA/rebook",
                 {"to_flight_id": fid("SC103"), "idempotency_key": key})
    finally:
        sabre_adapter.SabreAdapter.exchange = original
    page = text(client.get(r.location))
    assert "Rebooking not completed" in page and "No seats left" in page
    assert db.execute("SELECT flight_id FROM Itinerary WHERE booking_ref='QX7RTA'"
                      ).fetchone()[0] == fid("SC101")


def test_T7_unknown_pages_and_server_errors_show_safe_pages(client):
    r = client.get("/no/such/page")
    assert r.status_code == 404 and "Traceback" not in text(r)


# --- T8 Non-functional ---------------------------------------------------------------

def test_T8_NFR_PERF_01_notifications_within_90_seconds_at_volume(app, client, db, fid):
    """500 extra passengers on SC101; 95% must be notified within 90 s of the event."""
    flight = fid("SC101")
    db.execute("BEGIN")
    for n in range(500):
        pid = f"L{n:04d}"
        db.execute("INSERT INTO Passenger (passenger_id, full_name, email, locale, consent_version,"
                   " notify_in_app, notify_email) VALUES (?, 'Load Test', 'l@example.test', 'en',"
                   " 'v1.0', 1, 1)", (pid,))
        db.execute("INSERT INTO Itinerary VALUES (?,?,?, '2026-01-01')", (f"LT{n:04d}", pid, flight))
    db.execute("COMMIT")

    login(client, "ops.controller")
    start = time.perf_counter()
    ops_update(client, db, flight, "cancel")
    elapsed = time.perf_counter() - start

    lat = sorted(r[0] for r in db.execute("SELECT latency_ms FROM NotificationDelivery"))
    assert len(lat) == 503 * 2
    p95 = lat[int(0.95 * len(lat)) - 1]
    print(f"\n  {len(lat)} notifications in {elapsed:.2f}s; p95 latency {p95} ms; max {lat[-1]} ms")
    assert p95 <= 90_000 and lat[int(0.99 * len(lat)) - 1] <= 120_000


def test_T8_security_headers_present(client):
    r = client.get("/login")
    assert "default-src 'self'" in r.headers["Content-Security-Policy"]
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["X-Content-Type-Options"] == "nosniff"


# --- Added after the security review (prompt 10) -----------------------------------

@pytest.mark.parametrize("target", ["//evil.example/x", "/\\evil.example/x", "/\\/evil.example",
                                    "https://evil.example", "/%5Cevil.example"])
def test_T6_login_next_parameter_cannot_redirect_off_site(client, target):
    from conftest import csrf
    token = csrf(client, "/login?next=" + target)
    r = client.post("/login?next=" + target, data={"username": "maria.d",
                    "password": "Passenger#2026", "csrf_token": token})
    assert r.status_code == 302
    loc = r.headers["Location"]
    assert loc in ("/", "http://localhost/"), f"redirected off-site to {loc!r}"


def test_T6_login_next_parameter_keeps_safe_local_path(client):
    from conftest import csrf
    token = csrf(client, "/login?next=/passenger")
    r = client.post("/login?next=/passenger", data={"username": "maria.d",
                    "password": "Passenger#2026", "csrf_token": token})
    assert r.headers["Location"].endswith("/passenger")


def test_T5_two_passengers_racing_for_last_seat_only_one_wins(app, db, sabre, fid):
    """Two passengers submit at the same moment for the last seat on SC103."""
    import threading
    from conftest import login as do_login
    sabre.execute("UPDATE SabreInventory SET seats_available = 1 WHERE flight_id = ?",
                  (fid("SC103"),))
    ops = app.test_client()
    delay_sc101(ops, db, fid)

    clients, forms = [], []
    for user, ref in (("maria.d", "QX7RTA"), ("james.o", "QX8LMB")):
        c = app.test_client()
        do_login(c, user)
        html = text(c.get(f"/passenger/booking/{ref}/alternatives"))
        assert fid("SC103") in html  # both see the last seat on offer
        clients.append((c, ref)); forms.append(idem_key(html))

    start = threading.Barrier(2)
    def submit(i):
        c, ref = clients[i]
        start.wait()
        post(c, f"/passenger/booking/{ref}/rebook",
             {"to_flight_id": fid("SC103"), "idempotency_key": forms[i]})
    threads = [threading.Thread(target=submit, args=(i,)) for i in range(2)]
    for t in threads: t.start()
    for t in threads: t.join()

    statuses = sorted(r[0] for r in db.execute("SELECT status FROM RebookingRequest"))
    assert statuses == ["CONFIRMED", "FAILED"]
    assert sabre.execute("SELECT seats_available FROM SabreInventory WHERE flight_id = ?",
                         (fid("SC103"),)).fetchone()[0] == 0
    on_sc103 = db.execute("SELECT COUNT(*) FROM Itinerary WHERE flight_id = ?",
                          (fid("SC103"),)).fetchone()[0]
    assert on_sc103 == 1  # exactly one passenger moved; the other kept their booking
