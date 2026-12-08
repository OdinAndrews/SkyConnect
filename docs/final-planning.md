# SkyConnect project plan

Planning estimate for a locally demonstrated passenger disruption prototype. Estimates and milestone dates describe a proposed 2026 course schedule. The final acceptance date is an estimate.

## Prioritized product backlog

`FINAL` refers to a numbered section of the final group assignment. Estimates are combined person-hours for each item.

| ID | Product backlog item | Requirement ID | Priority | Estimate (h) | Sprint |
|---|---|---|---|---:|---|
| PB01 | Confirm local scope, rubric and acceptance criteria | FINAL-1, 3 | High | 10 | S1 |
| PB02 | Sketch OCC board, alerts and rebooking wireframes | FR-FS-02, FR-PP-03 | Medium | 10 | S1 |
| PB03 | Establish app layers, role boundaries and architecture diagrams | ADR-01, ADR-06 | High | 12 | S1 |
| PB04 | Implement schemas and synthetic database seed | ADR-05, FINAL-3 | High | 18 | S1 |
| PB05 | Build OCC status board and versioned update API | FR-FS-02, FR-FS-06 | High | 22 | S2 |
| PB06 | Build passenger trip, alert and alternatives views | FR-PP-01, FR-PP-03 | High | 20 | S2 |
| PB07 | Implement outbox and localized disruption notifications | FR-PP-02, FR-PP-07 | High | 26 | S2 |
| PB08 | Integrate mock Sabre inventory, exchange and failure modes | FR-INT-01, FR-PP-04 | High | 26 | S3 |
| PB09 | Enforce login, role boundaries, ownership and CSRF | NFR-SEC-03, ADR-06 | High | 20 | S3 |
| PB10 | Verify reconciliation, guard terminal states and recover outbox | ADR-02, ADR-03 | High | 26 | S3 |
| PB11 | Test validation, transactional rollback and authorization | FINAL-6 (T1, T2, T4–T7) | High | 12 | S4 |
| PB12 | Measure notification dispatch under synthetic volume | NFR-PERF-01, FINAL-6 (T8) | High | 8 | S4 |
| PB13 | Run end-to-end OCC and passenger acceptance | FINAL-6 (T3) | High | 12 | S4 |
| PB14 | Package traceability, test evidence, declarations and portfolio | FINAL-4–12 | High | 16 | S4 |
| PB15 | Rehearse the live workflow and recovery scenario | FINAL Demo | Medium | 10 | S4 |

## Sprint backlog and timeline

| Sprint | Three-week window | Backlog | Milestone and estimated date |
|---|---|---|---|
| S1 · Foundation | Sep 14–Oct 4 | PB01–PB04 | Scope, wireframes, architecture and seed accepted Oct 4 |
| S2 · Core development | Oct 5–Oct 25 | PB05–PB07 | OCC-to-passenger disruption path ready Oct 25 |
| S3 · Integration | Oct 26–Nov 15 | PB08–PB10 | Mock Sabre, authorization and failure handling integrated Nov 15 |
| S4 · Verification and delivery | Nov 16–Dec 6 | PB11–PB15 | Functional tests Nov 22, performance Nov 29, acceptance rehearsal and package Dec 6 |
| Final acceptance/demo | Dec 7 | Run acceptance and deliver | Estimated final walkthrough Dec 7 |

## Staffing and budget

The estimate uses two developer roles and one tester role throughout. Developers and testers are both $100 per hour. Hours are per person in the role. The staffing model is a cost estimate and does not assign work or credit to individual team members.

| Sprint | Developers | Hours each | Testers | Hours each | Labor |
|---|---:|---:|---:|---:|---:|
| S1 | 2 | 22 | 1 | 6 | $5,000 |
| S2 | 2 | 30 | 1 | 8 | $6,800 |
| S3 | 2 | 30 | 1 | 12 | $7,200 |
| S4 | 2 | 18 | 1 | 22 | $5,800 |
| **Total** | | **200 dev hours** | | **48 test hours** | **$24,800** |

| Cost category | Estimated cost | Assumption |
|---|---:|---|
| Development | $20,000 | 200 hours × $100 |
| Testing | $4,800 | 48 hours × $100 |
| Management and overhead | $7,440 | 30% × $24,800 |
| Software and AI tools | $120 | AI-assistant subscriptions for the project period |
| Design tools | $0 | draw.io and Mermaid (free) |
| Testing tools | $0 | pytest and Playwright (open source) |
| Software licenses | $0 | Python, Flask and SQLite (open source); GitHub free plan |
| Cloud and test services | $0 | Local SQLite and mock Sabre; no cloud deployment required |
| Hardware | $0 | Existing laptops |
| **Total estimated budget** | **$32,360** | Local course prototype |
