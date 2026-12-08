"""Append-only audit trail (NFR-SEC-03, FR-FS-06). Call inside the business transaction
so the audit row commits or rolls back with the change it describes."""
import json

from ..db import utcnow


def record(conn, actor_id: str, action: str, entity: str | None = None,
           detail: dict | None = None, reason: str | None = None):
    conn.execute(
        "INSERT INTO AuditRecord (actor_id, action, entity, detail, reason, at)"
        " VALUES (?,?,?,?,?,?)",
        (actor_id, action, entity, json.dumps(detail or {}, sort_keys=True), reason, utcnow()),
    )


def recent(conn, limit: int = 100):
    return conn.execute(
        "SELECT * FROM AuditRecord ORDER BY audit_id DESC LIMIT ?", (limit,)
    ).fetchall()
