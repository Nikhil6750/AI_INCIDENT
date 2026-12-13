from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from time import perf_counter

from backend.app.models import Evidence, now, uid
from backend.app.storage import collect


@dataclass
class Span:
    service: str
    trace_id: str
    parent_span_id: str | None
    operation: str
    peer: str | None = None

    def __post_init__(self):
        self.id = uid()
        self.started_at: datetime = now()
        self.started_clock = perf_counter()

    def finish(self, path: Path, status: int, outcome=None):
        collect(path, Evidence(
            kind="span", service=self.service, operation=self.operation,
            trace_id=self.trace_id, span_id=self.id, parent_span_id=self.parent_span_id,
            started_at=self.started_at, peer=self.peer, status=status,
            duration_ms=(perf_counter() - self.started_clock) * 1000,
            outcome=outcome or ("error" if status >= 400 else "ok"),
        ))

    def log(self, path: Path, code: str, message: str, level="error"):
        collect(path, Evidence(
            kind="log", service=self.service, operation=self.operation, trace_id=self.trace_id,
            span_id=self.id, parent_span_id=self.parent_span_id,
            code=code, message=message, level=level,
        ))
