# SkyConnect Smart Flight Operations — Prototype

ECE 412 Final Group Assignment · Adric Lumma and Odin Andrews

[![Tests](https://github.com/OdinAndrews/SkyConnect/actions/workflows/tests.yml/badge.svg)](https://github.com/OdinAndrews/SkyConnect/actions/workflows/tests.yml)

A working local prototype of the **passenger disruption and rebooking workflow**:

> OCC controller delays or cancels a flight → affected passengers notified (in their language) → passenger sees alternative flights with live seats → passenger rebooks → Sabre confirms → databases updated → confirmation displayed → full audit trail.

All data is synthetic. No real passengers, employees or airline systems are involved.

## Submission contents

Everything for the group submission is in this repository except the Final Portfolio PDF, which is submitted separately together with a link to this repository.

| Required deliverable | Location |
|---|---|
| Final Portfolio PDF (includes the AI Development Declaration) | Submitted separately |
| Application source code | [skyconnect/](skyconnect/), [run.py](run.py), [tests/](tests/) |
| Instructions for running the application | [Section 1 below](#1-running-it) |
| Editable diagrams: prototype (Mermaid) | [docs/final-diagrams.md](docs/final-diagrams.md) (renders as pictures on GitHub; editable as text) |
| Editable diagrams: Assignment 3 architecture (draw.io) | [docs/diagrams/assignment3/](docs/diagrams/assignment3/) (`.drawio` sources plus `.png` exports) |
| Product backlog, sprint plan, timeline and budget | [docs/final-planning.md](docs/final-planning.md) |
| Revised earlier work | [docs/previous-assignments/](docs/previous-assignments/) |
| Prototype screenshots | [docs/screenshots/](docs/screenshots/) |

Each team member submits a peer evaluation separately, and the team keeps a backup copy in Teams.

---

## 1. Running it

Requires Python 3.10 or newer. Verified with Python 3.13 on Linux; the automated test run on GitHub also covers Windows.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py                      # first run creates the databases with demo data
```

Open **http://127.0.0.1:5000**.

Run `python run.py --reset` before a fresh walkthrough. This replaces the local demo databases with flights for **tomorrow and the day after**. A normal restart preserves existing data and dispatches committed events that were left unpublished.

Run the tests:

```bash
python -m pytest -v
```

### Demo accounts

| Role | Username | Password | Booking |
|---|---|---|---|
| OCC controller | `ops.controller` (also `ops.lead`) | `OpsControl#2026` | — |
| Passenger (Spanish) | `maria.d` | `Passenger#2026` | QX7RTA on SC101 MIA→ATL |
| Passenger (English) | `james.o` | `Passenger#2026` | QX8LMB on SC101 |
| Passenger (Portuguese) | `lucia.f` | `Passenger#2026` | QX9PNC on SC101 |
| Passenger (Haitian Creole) | `jb.p` | `Passenger#2026` | QY1KDD on SC201 MIA→DFW |
| Other passengers | `hannah.w`, `diego.n`, `priya.r`, `tomas.b` | `Passenger#2026` | various |

---

## 2. Demo script

1. **Login, error handling.** Sign in as `maria.d` with a wrong password and you get a generic error. Five wrong attempts lock the account for 15 minutes.
2. **Role 1: OCC controller.** Sign in as `ops.controller`. On SC101 (tomorrow), choose *Delay*, enter `120`, give the reason `Thunderstorm ground stop`, then click **Apply**. The banner says the event was dispatched, and the timeliness panel updates.
3. **Validation.** Try delay `abc`, delay `0`, an empty reason, or gate `Z99`. Each is rejected with a clear message, and nothing changes.
4. **Role 2: passenger.** Sign out and sign in as `maria.d`. She has a Spanish delay alert and a **See alternative flights** button.
5. **Workflow.** The alternatives list shows only same-route flights with live Sabre seats. Tomorrow's SC105 is sold out, so it is not offered. Click **Rebook** on SC103 to get the confirmation with a Sabre reference. *My trips* now shows SC103 and a confirmation notification.
6. **Database interaction.** As OCC, open **Audit log**. It shows every step: login, delay, rebook requested, rebook confirmed.
7. **Authorization.** As `maria.d`, go to `/ops`, which returns 403. As `james.o`, try `/passenger/booking/QX7RTA/alternatives` (Maria's booking), which returns 404.
8. **Failure handling.** As OCC, set Mock Sabre to `timeout`, then rebook a delayed passenger (for example `lucia.f`). The page says **Waiting for confirmation**, not "confirmed". Then set Sabre back to `normal` and click **Reconcile pending rebookings**. The request confirms, and exactly one seat is used. Setting `down` instead shows the "can't check availability" message. After 3 failures the circuit breaker opens.
9. **Requirement traceability.** Follow `FR-PP-04` in the matrix below to the rebooking service and the T3 acceptance and T7 reconciliation tests. Show the itinerary and Sabre reference in the UI.
10. **AI-generated defect.** Show the missing-CSRF-token issue in Section 6, the fresh token issued in `routes.py` at sign-in, and the T3 workflow and T6 CSRF test results.
11. **Phone layout (optional).** Narrow the browser window to phone width (or use the browser's device toolbar): the passenger pages stack into cards and every button stays reachable.

---

## 3. How the code follows the Assignment 3 architecture

| A3 element | Where it is in the prototype |
|---|---|
| Layered architecture (ADR-01) | `routes.py` (web) → `services/auth.py` + CSRF/role checks (security) → `services/*` (domain) → `db.py`, `sabre_adapter.py` (data and integration) |
| Domain services | `flight_status.py`, `notifications.py`, `rebooking.py` |
| Event-driven, transactional outbox (ADR-02) | `services/events.py`: events are written in the same transaction as the change, dispatched after commit, and consumers are idempotent |
| Sabre adapter, Sabre as booking authority (ADR-03) | `services/sabre_adapter.py`: separate mock Sabre database, idempotent exchange keyed by request ID, circuit breaker, pending + reconciliation |
| Relational system of record (ADR-05) | `schema.sql`: Flight, FlightStatus, Passenger, RebookingRequest, NotificationDelivery, AuditRecord, as in A3 §5.2 |
| Identity and access (ADR-06) | Hashed passwords, lockout, role-based access, ownership checks, CSRF tokens, security headers, session timeout |
| Notification rules (ADR-09) | One message per event per passenger per consented channel; 4 languages; latency recorded |

### Design changes: Original design → problem → change → reason

| Original (A3) | Problem encountered | Change made | Reason |
|---|---|---|---|
| Managed cloud SQL across availability zones | Cloud deployment isn't required, and the demo must run on a laptop | SQLite with WAL and `BEGIN IMMEDIATE` transactions; the schema is portable to PostgreSQL | Keeps ACID behaviour and the same tables with zero setup |
| Durable message broker (ADR-02) | A broker adds infrastructure for a local demo | Outbox table, in-process dispatcher and startup recovery | Preserves commit-before-delivery and deduplication. A broker, scheduled retries and dead-letter handling remain target-design work |
| Real Sabre APIs | No vendor access | Mock Sabre in a **separate** database, reached only through the adapter | Preserves the two-system boundary, so pending, timeout and reconciliation are real |
| SSO + MFA for staff | No identity provider for a local demo | Local accounts with hashed passwords and lockout | MFA/SSO stays in the target design (Not Implemented) |
| Push/SMS/email providers | No provider accounts | In-app messages are stored; email goes to a mock provider that always accepts | Latency and dedup logic are still exercised |

The final portfolio records the local implementation updates to ADR-02 and ADR-05 and summarizes the remaining differences from the target architecture.

---

## 4. Implementation Traceability Matrix

| Req ID | Requirement | Feature implemented | Component | Test / evidence | Status |
|---|---|---|---|---|---|
| FR-PP-01 | Flight companion view | *My trips* card: status, estimated time, gate; responsive layout tested at 380 px phone width | Passenger UI, Flight Status | T3; [phone screenshots](docs/screenshots/) | Partially Implemented (responsive web, no native app) |
| FR-PP-02 | Notify affected passengers | Delay, cancel and gate events create notifications for eligible channels | Notifications, outbox | T3, T5 dedup/recovery, T8 | Partially Implemented (in-app and mock email only) |
| FR-PP-03 | In-app rebooking options | Alternatives page | Rebooking service | T3 | Partially Implemented (no vouchers/lounge) |
| FR-PP-04 | Rebooking without an agent | Self-service rebook with Sabre confirmation | Rebooking saga, Sabre adapter | T3, T5, T7 | Implemented |
| FR-PP-06 | Granular data-use controls | Seeded per-channel opt-in flags drive delivery | Passenger table, Notifications | T3 (channel count) | Partially Implemented (no controls for personalization or rebooking automation) |
| FR-PP-07 | Four languages | EN/ES/PT/HT notification templates | Notifications | T3 (Spanish check) | Partially Implemented (UI is English) |
| FR-FS-02 | Real-time status | OCC flight board, versioned status updates | Flight Status | T4, T5 | Partially Implemented (refresh required) |
| FR-FS-06 | Authorized flight override | Reason required; actor, before/after state, reason and time are audited | Flight Status, Audit | T4, T5 | Partially Implemented (delay, gate and cancellation controls) |
| FR-DM-01 | Coordinated disruption communication | One OCC action triggers notification + rebooking eligibility | Outbox, Notifications, Rebooking | T3 | Partially Implemented |
| FR-INT-01 | Sabre integration | Adapter with idempotent exchange, breaker, reconciliation | Sabre adapter (mock) | T7 | Partially Implemented (mock) |
| NFR-PERF-01 | ≥95% within 90 s and ≥99% within 120 s at peak load | Latency measured per delivery and shown on the OCC board | Notifications | T8 (1,006 mock deliveries) | Partially Implemented (local benchmark only) |
| NFR-SEC-03 | RBAC, audit, PII protection | Roles, ownership checks, audit log, hashed passwords | Auth, Audit | T2, T6 | Partially Implemented (no field encryption) |
| NFR-SAFE-01 | Permission-controlled override for automated flight decisions | OCC can manually delay, cancel or change the gate with audit evidence | Flight Status, Audit | T5, T6 | Partially Implemented (limited to supported actions) |
| FR-CM-01/02 | Crew scheduling, Part 117 | — | — | — | Not Implemented (crew workflow out of scope) |
| NFR-REL-01 | Offline/degraded Miami operation | — | — | — | Not Implemented |
| NFR-SEC-01 | PCI DSS | — | — | — | Not Implemented (no payments) |

---

## 5. Tests (Part 6)

`tests/test_skyconnect.py` has 38 automated tests, named T1–T8 to match the required categories:

| ID | Required test | Tests |
|---|---|---|
| T1 | Successful login | Both roles land on their own home page |
| T2 | Invalid / unauthorized login | Same generic error for a wrong password and an unknown user; lockout after 5 tries; passwords stored hashed |
| T3 | Main workflow (**acceptance**) | Given/When/Then: delay → 6 notifications in the right language → alternatives (sold-out flight excluded) → rebook → both databases and seat counts updated → confirmation + audit |
| T4 | Invalid input | Bad delay values, missing reason, bad gate, HTML/script injection escaped, forged or SQL-injection rebook targets, bad idempotency key |
| T5 | Database transaction | Rollback and stale updates; one request and seat after repeat submit; deduplicated delivery; recovery on restart; before/after flight audit; two passengers racing for the last seat (only one wins) |
| T6 | Authorization | Passenger blocked from OCC pages and actions; passenger can't view or rebook another passenger's booking; anonymous users redirected; POST without a CSRF token rejected; login `next` links cannot redirect to another site |
| T7 | Error / failure | Sabre timeout then reconciliation; stale results preserve confirmation; Sabre outage opens breaker; seat loss rejected; safe 404 page |
| T8 | Non-functional | NFR-PERF-01 with 503 passengers / 1,006 messages; security headers present |

The final portfolio records the observed results of the 38-test run. `pytest -s` prints the measured notification latency for a new run.

---

## 6. AI-generated defects found and fixed (Part 7)

These came up while Claude generated and tested this code. Each was a real problem in AI output.

1. **Login silently broke every form.** The generated login handler cleared the session (correct, to prevent session fixation) but in doing so deleted the CSRF token. The first POST after signing in had no token. *Why it mattered:* 18 of 28 tests failed, and in a browser the first action after login could fail. *Fix:* issue a fresh CSRF token at login. *Result:* all tests pass.
2. **Misleading transaction code.** One route wrapped an audit write in `with conn:`. With the database in autocommit mode, that does **not** start a transaction, so the code looked atomic but wasn't. A no-op `with get_db(): pass` was also left in the role check. *Fix:* use the explicit `transaction()` helper and delete the dead code.
3. **Wrong business assumption in a test.** The acceptance test asserted that flight number "SC105" never appears in the alternatives. But SC105 *on the next day* has seats and is a valid option; only tomorrow's SC105 is sold out. *Fix:* assert on the specific flight ID, not the flight number. *Lesson:* the AI encoded "sold-out flight number" instead of "sold-out flight instance".

Three more defects in the generated code were found in a later Codex review and fixed with regression tests. Each new test fails on the original code (commit c151dff):

4. **A late reconciliation could overwrite a confirmed booking.** *Fix:* status changes are allowed only while a request is still pending. *Test:* `test_T7_stale_reconciliation_results_leave_confirmation_intact`.
5. **An alert could be lost if the app stopped before sending it.** *Fix:* unsent outbox events are replayed at start-up. *Test:* `test_T5_startup_dispatches_committed_alert_after_interruption`.
6. **The override audit lacked before and after values**, which FR-FS-06 requires. *Fix:* status, gate, delay and departure are recorded before and after the change. *Test:* `test_T5_flight_audit_records_before_and_after_status`.

A security review prompt then found a seventh:

7. **Open redirect after login.** The `next` check blocked `//evil.com` but not `/\evil.com`, which browsers also treat as another site. *Fix:* normalise backslashes and require a plain local path. *Test:* `test_T6_login_next_parameter_cannot_redirect_off_site` (3 of its 5 cases fail on the old code).

---

## 7. Project layout

```
run.py                     start the server (auto-seeds on first run)
skyconnect/
  __init__.py              app factory, CSRF, security headers, error pages
  routes.py                web layer (thin)
  db.py                    connections and transaction helper
  schema.sql               SkyConnect operational database
  sabre_schema.sql         mock Sabre database (separate system)
  seed.py                  synthetic demo data
  services/
    auth.py                login, hashing, lockout
    flight_status.py       OCC updates (versioned, outbox, audit)
    events.py              transactional outbox + dispatcher
    notifications.py       localized, deduplicated delivery + latency
    rebooking.py           eligibility, alternatives, saga, reconciliation
    sabre_adapter.py       Sabre adapter, failure injection, circuit breaker
    audit.py, errors.py
  templates/, static/      UI
tests/                     pytest suite (T1–T8), 38 tests
docs/
  final-diagrams.md        editable Mermaid diagrams of the prototype
  final-planning.md        product backlog, sprint plan, timeline and budget
  diagrams/assignment3/    Assignment 3 draw.io sources and PNG exports
  previous-assignments/    earlier SkyConnect reports (PDF)
  screenshots/             desktop and phone walkthrough screenshots
.github/workflows/         automatic test run on every push (Linux and Windows)
```
