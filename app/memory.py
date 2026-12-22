import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class SharedFinOpsMemory:
    """Persistent SQLite memory shared across all FinOps agents and the UI."""
    def add_trace_event(
        self,
        incident_id: str,
        agent_name: str,
        step_type: str,
        title: str,
        detail: str = "",
    ) -> None:
        """Records a human-readable agent step for the live UI flow diagram."""
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO trace_events (incident_id, agent_name, step_type, title, detail, created_at_utc)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (incident_id, agent_name, step_type, title, detail, now),
            )

    def get_trace_events(self, incident_id: str) -> list[dict[str, Any]]:
        """Returns ordered trace steps for a specific incident."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM trace_events WHERE incident_id = ? ORDER BY event_id ASC",
                (incident_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def __init__(self, db_path: str = "finops_memory.db") -> None:
        self.db_path = Path(db_path)
        self._init_db()

    @contextmanager
    def _conn(self):
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS incidents (
                    incident_id TEXT PRIMARY KEY,
                    pubsub_message_id TEXT UNIQUE,
                    project_id TEXT,
                    budget_name TEXT,
                    cost_amount REAL,
                    budget_amount REAL,
                    threshold REAL,
                    root_cause TEXT,
                    proposed_action TEXT,
                    outage_risk TEXT,
                    approval_status TEXT,
                    approval_deadline_utc TEXT,
                    execution_result TEXT,
                    impact_score INTEGER,
                    usd_saved REAL,
                    created_at_utc TEXT
                );
                CREATE TABLE IF NOT EXISTS trace_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    incident_id TEXT NOT NULL,
                    agent_name TEXT NOT NULL,
                    step_type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    detail TEXT,
                    created_at_utc TEXT
                );

                CREATE TABLE IF NOT EXISTS learned_rules (
                    rule_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope_key TEXT,
                    rule_text TEXT NOT NULL,
                    source_incident_id TEXT,
                    confidence REAL DEFAULT 0.8,
                    created_at_utc TEXT
                );
                """
            )

    def is_duplicate_message(self, pubsub_message_id: str) -> bool:
        """Guards against GCP Pub/Sub at-least-once duplicate deliveries."""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT 1 FROM incidents WHERE pubsub_message_id = ?",
                (pubsub_message_id,),
            ).fetchone()
            return row is not None

    def get_learned_rules(self, scope_key: str | None = None) -> list[dict[str, Any]]:
        with self._conn() as conn:
            if scope_key:
                rows = conn.execute(
                    "SELECT * FROM learned_rules WHERE scope_key = ? OR scope_key = 'global' ORDER BY rule_id DESC",
                    (scope_key,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM learned_rules ORDER BY rule_id DESC LIMIT 25"
                ).fetchall()
            return [dict(r) for r in rows]

    def add_learned_rule(self, scope_key: str, rule_text: str, source_incident_id: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO learned_rules (scope_key, rule_text, source_incident_id, created_at_utc)
                VALUES (?, ?, ?, ?)
                """,
                (scope_key, rule_text, source_incident_id, now),
            )

    def get_expired_pending_approvals(self) -> list[dict[str, Any]]:
        """Finds HITL tasks whose deadline passed so the worker can auto-approve them."""
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT * FROM incidents
                WHERE approval_status = 'PENDING' AND approval_deadline_utc <= ?
                """,
                (now,),
            ).fetchall()
            return [dict(r) for r in rows]

    def upsert_incident(
        self,
        incident_id: str,
        pubsub_message_id: str,
        project_id: str,
        budget_name: str,
        cost_amount: float,
        budget_amount: float,
        threshold: float | None,
        root_cause: str = "",
        proposed_action: str = "",
        outage_risk: str = "NONE",
        approval_status: str = "NOT_REQUIRED",
        approval_deadline_utc: str | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO incidents (
                    incident_id, pubsub_message_id, project_id, budget_name,
                    cost_amount, budget_amount, threshold, root_cause,
                    proposed_action, outage_risk, approval_status,
                    approval_deadline_utc, created_at_utc
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(incident_id) DO UPDATE SET
                    root_cause=excluded.root_cause,
                    proposed_action=excluded.proposed_action,
                    outage_risk=excluded.outage_risk,
                    approval_status=excluded.approval_status,
                    approval_deadline_utc=excluded.approval_deadline_utc
                """,
                (
                    incident_id, pubsub_message_id, project_id, budget_name,
                    cost_amount, budget_amount, threshold, root_cause,
                    proposed_action, outage_risk, approval_status,
                    approval_deadline_utc, now,
                ),
            )

    def get_incident(self, incident_id: str) -> dict[str, Any] | None:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM incidents WHERE incident_id = ?", (incident_id,)
            ).fetchone()
            return dict(row) if row else None

    def set_approval_status(self, incident_id: str, status: str) -> None:
        with self._conn() as conn:
            conn.execute(
                "UPDATE incidents SET approval_status = ? WHERE incident_id = ?",
                (status, incident_id),
            )

    def record_execution_and_evaluation(
        self,
        incident_id: str,
        execution_result: str | None = None,
        impact_score: int | None = None,
        usd_saved: float | None = None,
    ) -> None:
        with self._conn() as conn:
            if execution_result is not None:
                conn.execute(
                    "UPDATE incidents SET execution_result = ? WHERE incident_id = ?",
                    (execution_result, incident_id),
                )
            if impact_score is not None and usd_saved is not None:
                conn.execute(
                    "UPDATE incidents SET impact_score = ?, usd_saved = ? WHERE incident_id = ?",
                    (impact_score, usd_saved, incident_id),
                )

    def consolidate_rules(self) -> int:
        """Deduplicates identical learned rules in shared memory (async-safe housekeeping)."""
        with self._conn() as conn:
            cur = conn.execute(
                """
                DELETE FROM learned_rules
                WHERE rule_id NOT IN (
                    SELECT MAX(rule_id) FROM learned_rules GROUP BY scope_key, rule_text
                )
                """
            )
            return cur.rowcount

    def list_incidents(self, limit: int = 30) -> list[dict[str, Any]]:
        """Returns recent FinOps incidents for the dashboard and API."""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM incidents ORDER BY created_at_utc DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]
