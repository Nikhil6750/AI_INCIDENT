import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from .models import Evidence, Incident, Snapshot, Window


@contextmanager
def connection(path: Path):
    conn = sqlite3.connect(path, timeout=5)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


class Storage:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self.raw_path = directory / "raw.sqlite3"
        self.processed_path = directory / "processed.sqlite3"
        with connection(self.raw_path) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("CREATE TABLE IF NOT EXISTS evidence (id TEXT PRIMARY KEY, occurred REAL, body TEXT)")
            conn.execute("CREATE INDEX IF NOT EXISTS evidence_time ON evidence(occurred)")
        with connection(self.processed_path) as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS snapshots (start REAL PRIMARY KEY, body TEXT);
                CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, detected REAL, body TEXT);
            """)
        for incident in self.incidents():
            if incident.status == "investigating":
                incident.status = "investigation failed"
                incident.missing.append("Previous backend stopped before investigation finished.")
                for step in incident.stages:
                    if step.state == "running":
                        step.state = "failed"
                        step.detail = "Interrupted by backend shutdown."
                self.save_incident(incident)

    def raw(self, window: Window) -> list[dict]:
        with connection(self.raw_path) as conn:
            return [
                json.loads(body) for body, in conn.execute(
                    "SELECT body FROM evidence WHERE occurred BETWEEN ? AND ? ORDER BY occurred, id",
                    (window.start.timestamp(), window.end.timestamp()),
                )
            ]

    def evidence(self, evidence_id: str) -> Evidence | None:
        with connection(self.raw_path) as conn:
            row = conn.execute("SELECT body FROM evidence WHERE id = ?", (evidence_id,)).fetchone()
        return Evidence.model_validate_json(row[0]) if row else None

    def recent_changes(self, limit: int = 30) -> list[Evidence]:
        with connection(self.raw_path) as conn:
            rows = conn.execute(
                "SELECT body FROM evidence WHERE json_extract(body, '$.kind') = 'change' "
                "ORDER BY occurred DESC LIMIT ?", (limit,)
            )
            return [Evidence.model_validate_json(body) for body, in rows]

    def save_snapshot(self, snapshot: Snapshot):
        with connection(self.processed_path) as conn:
            conn.execute("INSERT OR REPLACE INTO snapshots VALUES (?, ?)",
                         (snapshot.window.start.timestamp(), snapshot.model_dump_json()))

    def snapshot(self, window: Window | None = None) -> Snapshot | None:
        with connection(self.processed_path) as conn:
            if window:
                row = conn.execute("SELECT body FROM snapshots WHERE start = ?",
                                   (window.start.timestamp(),)).fetchone()
            else:
                row = conn.execute("SELECT body FROM snapshots ORDER BY start DESC LIMIT 1").fetchone()
        return Snapshot.model_validate_json(row[0]) if row else None

    def save_incident(self, incident: Incident):
        with connection(self.processed_path) as conn:
            conn.execute("INSERT OR REPLACE INTO incidents VALUES (?, ?, ?)", (
                incident.id, incident.detected_at.timestamp(), incident.model_dump_json()
            ))

    def incident(self, incident_id: str) -> Incident | None:
        with connection(self.processed_path) as conn:
            row = conn.execute("SELECT body FROM incidents WHERE id = ?", (incident_id,)).fetchone()
        return Incident.model_validate_json(row[0]) if row else None

    def incidents(self) -> list[Incident]:
        with connection(self.processed_path) as conn:
            return [Incident.model_validate_json(body) for body, in conn.execute(
                "SELECT body FROM incidents ORDER BY detected DESC"
            )]


def collect(raw_path: Path, *records: Evidence):
    with connection(raw_path) as conn:
        conn.executemany("INSERT OR IGNORE INTO evidence VALUES (?, ?, ?)", [
            (record.id, record.timestamp.timestamp(), record.model_dump_json())
            for record in records
        ])
