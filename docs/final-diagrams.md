# SkyConnect prototype diagrams

These editable Mermaid diagrams describe the implemented passenger disruption workflow. The referenced use-case families are listed in Assignment 3 §2.2.

## Use cases and component boundaries

```mermaid
flowchart LR
    OCC[OCC controller] --> Auth[Flask routes · session · role checks]
    Passenger --> Auth
    Auth --> Ops[UC-01 · View and update flight status]
    Auth --> Trips[UC-02 · View disruption alerts]
    Auth --> Rebook[UC-03 · Find seats and rebook]
    Auth --> Reconcile[OCC · Reconcile pending requests]
    Ops --> SQL[(SkyConnect SQLite)]
    SQL --> Outbox[Outbox dispatcher]
    Outbox --> Delivery[In-app and mock email delivery]
    Delivery --> SQL
    Trips --> SQL
    Rebook --> SQL
    Rebook --> Adapter[Sabre adapter]
    Reconcile --> Adapter
    Adapter --> Sabre[(Mock Sabre SQLite)]
```

## Passenger disruption sequence

```mermaid
sequenceDiagram
    actor OCC as OCC controller
    actor Pax as Passenger
    participant App as Flask and domain services
    participant DB as SkyConnect SQLite
    participant Sabre as Mock Sabre via adapter
    OCC->>App: Submit delay with reason and version
    App->>DB: Commit status, outbox event and before/after audit
    App->>DB: Dispatch outbox and record localized alerts
    Pax->>App: Open trips and request alternatives
    App->>Sabre: Check live seats for eligible candidate flights
    Sabre-->>App: Available seat counts
    App-->>Pax: Show alternatives
    Pax->>App: Submit selected flight and idempotency key
    App->>DB: Commit PENDING request and audit entry
    App->>Sabre: Exchange ticket with request ID
    alt Confirmation returned
        Sabre-->>App: Sabre reference
    else Timeout after Sabre committed
        App-->>Pax: Show PENDING
        OCC->>App: Reconcile pending requests
        App->>Sabre: Look up existing exchange by request ID
        Sabre-->>App: Existing Sabre reference
    end
    App->>DB: Confirm once, update itinerary and enqueue confirmation
    App->>DB: Dispatch confirmation notification
    Pax->>App: Open rebooking status
    App-->>Pax: Show confirmed itinerary and reference
```

## Operational data model

```mermaid
erDiagram
    PASSENGER ||--o{ APP_USER : identifies
    PASSENGER ||--o{ ITINERARY : holds
    FLIGHT ||--|| FLIGHT_STATUS : has
    FLIGHT ||--o{ ITINERARY : serves
    PASSENGER ||--o{ REBOOKING_REQUEST : submits
    ITINERARY ||--o{ REBOOKING_REQUEST : has
    FLIGHT ||--o{ REBOOKING_REQUEST : from_flight
    FLIGHT ||--o{ REBOOKING_REQUEST : to_flight
    EVENT ||--o{ NOTIFICATION_DELIVERY : generates
    PASSENGER ||--o{ NOTIFICATION_DELIVERY : receives
    PASSENGER {
        text passenger_id PK
        text locale
        text consent_version
    }
    APP_USER {
        int user_id PK
        text passenger_id FK
        text role
    }
    FLIGHT {
        text flight_id PK
        text flight_date
    }
    FLIGHT_STATUS {
        text flight_id PK,FK
        int source_version
        text updated_at
    }
    ITINERARY {
        text booking_ref PK
        text passenger_id FK
        text flight_id FK
    }
    REBOOKING_REQUEST {
        text request_id PK
        text idempotency_key UK
        text booking_ref FK
        text passenger_id FK
        text from_flight_id FK
        text to_flight_id FK
        text status
        text sabre_ref
    }
    EVENT {
        text event_id PK
        int entity_version
        text published_at
    }
    NOTIFICATION_DELIVERY {
        int delivery_id PK
        text event_id FK
        text passenger_id FK
        text channel
    }
    AUDIT_RECORD {
        int audit_id PK
        text actor_id
        text action
        text reason
        text at
    }
```

Controller accounts have no passenger key. The delivery table enforces uniqueness across event, passenger and channel. Audit actors and event entities are recorded as application identifiers. Mock Sabre has its own inventory, bookings, exchange ledger and failure-mode setting. Booking and exchange references cross the adapter boundary as application identifiers.
