from datetime import datetime, timezone
from enum import Enum
from typing import Literal
from uuid import uuid4

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator


def now() -> datetime:
    return datetime.now(timezone.utc)


def uid() -> str:
    return uuid4().hex


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Window(Model):
    start: AwareDatetime
    end: AwareDatetime

    @field_validator("start", "end")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        return value.astimezone(timezone.utc)

    @model_validator(mode="after")
    def chronological(self):
        if self.end < self.start:
            raise ValueError("end precedes start")
        return self

    def contains(self, timestamp: datetime) -> bool:
        return self.start <= timestamp <= self.end


class Evidence(Model):
    id: str = Field(default_factory=uid, pattern=r"^[a-f0-9]{32}$")
    timestamp: AwareDatetime = Field(default_factory=now)
    started_at: AwareDatetime | None = None
    kind: Literal["span", "log", "health", "change"]
    service: str = Field(pattern=r"^[a-z][a-z0-9-]{0,39}$")
    operation: str = Field(min_length=1, max_length=80)
    trace_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    span_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    parent_span_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    peer: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{0,39}$")
    status: int | None = Field(default=None, ge=100, le=599)
    duration_ms: float | None = Field(default=None, ge=0)
    outcome: Literal["ok", "error", "timeout"] | None = None
    code: str | None = Field(default=None, max_length=80)
    message: str | None = Field(default=None, max_length=500)
    level: Literal["info", "error"] | None = None

    @field_validator("timestamp", "started_at")
    @classmethod
    def clean_time(cls, value: datetime | None):
        return value.astimezone(timezone.utc) if value else None

    @field_validator("message", "code")
    @classmethod
    def clean_text(cls, value: str | None):
        return " ".join(value.split()) if value else None

    @model_validator(mode="after")
    def required_measurements(self):
        if self.kind == "span":
            if any(value is None for value in (
                self.trace_id, self.span_id, self.started_at, self.duration_ms, self.outcome
            )):
                raise ValueError("span lacks trace context or measurements")
            if self.started_at > self.timestamp:
                raise ValueError("span starts after it ends")
        if self.kind == "health" and self.outcome is None:
            raise ValueError("health probe lacks an outcome")
        if self.kind in {"log", "change"} and not (self.code and self.message):
            raise ValueError("log or change lacks a code or message")
        if self.kind == "log" and self.level is None:
            raise ValueError("log lacks a level")
        return self


class Metric(Model):
    service: str
    window: Window
    count: int
    failures: int
    request_rate: float
    error_rate: float
    p95_ms: float
    evidence_ids: list[str]


class Health(Model):
    service: str
    state: Literal["healthy", "degraded", "critical", "unknown"]
    probe: Evidence | None = None


class Edge(Model):
    source: str
    target: str
    calls: int
    failures: int
    evidence_ids: list[str]


class Graph(Model):
    nodes: list[Health]
    edges: list[Edge]
    suspected_service: str | None = None
    affected_services: list[str] = Field(default_factory=list)


class Snapshot(Model):
    window: Window
    records: list[Evidence]
    metrics: list[Metric]
    series: list[Metric]
    health: list[Health]
    issues: list[str]
    traces: dict[str, list[str]]


class Anomaly(Model):
    id: str = Field(default_factory=uid)
    service: str
    timestamp: AwareDatetime
    window: Window
    type: str
    observed: float
    baseline: float | None
    severity: Literal["warning", "critical"]
    method: Literal["threshold", "isolation_forest", "log_rule", "trace_rule"]
    evidence_ids: list[str]


class Stage(str, Enum):
    COLLECTION = "Telemetry Collection"
    PREPROCESSING = "Data Preprocessing"
    ANOMALY = "Anomaly Detection"
    INCIDENT = "Incident Identification"
    INVESTIGATION = "Agent Investigation"
    RCA = "Root Cause Analysis"
    VERIFICATION = "Evidence Verification"
    REPORT = "Report Generation"


class Step(Model):
    stage: Stage
    state: Literal["pending", "running", "completed", "failed", "unavailable"] = "pending"
    timestamp: AwareDatetime | None = None
    detail: str = ""


class Claim(Model):
    kind: Literal["metric", "log", "dependency", "span", "change", "health"]
    service: str
    field: str
    value: str | float
    evidence_ids: list[str]


class Verification(Model):
    claim: Claim
    status: Literal["verified", "rejected"]
    reason: str


class Candidate(Model):
    service: str
    cause: str
    score: int
    reasons: list[str]
    claims: list[Claim]
    gaps: list[str]
    affected_services: list[str]
    affected_traces: int
    next_checks: list[str]
    verification: list[Verification] = Field(default_factory=list)


class ToolStep(Model):
    tool: str
    state: Literal["completed", "failed", "unavailable"]
    detail: str
    evidence_ids: list[str] = Field(default_factory=list)


ProviderName = Literal["offline", "gemini", "openai"]
ProviderConnectionState = Literal["offline", "not_configured", "configured", "connected", "unavailable"]


class ProviderStatus(Model):
    provider: ProviderName = "offline"
    state: ProviderConnectionState = "offline"
    model: str | None = None
    key_configured: bool = False
    detail: str = "Offline reasoning active."
    last_checked_at: AwareDatetime | None = None
    last_latency_ms: float | None = None
    last_usage: dict[str, int] | None = None
    available_models: list[str] = Field(default_factory=list)


class ProviderTestResult(Model):
    ok: bool
    provider_status: ProviderStatus
    available_models: list[str] = Field(default_factory=list)
    latency_ms: float | None = None
    usage: dict[str, int] | None = None


class Report(Model):
    mode: ProviderName
    model: str | None = None
    fallback_from: Literal["gemini", "openai"] | None = None
    fallback_reason: str | None = None
    summary: str
    explanation: str
    evidence: list[str]
    impact: str
    next_checks: list[str]
    uncertainties: list[str]


IncidentState = Literal["detected", "investigating", "findings ready", "reviewed",
                        "closed", "investigation failed"]


class Incident(Model):
    id: str = Field(default_factory=uid)
    detected_at: AwareDatetime = Field(default_factory=now)
    last_seen: AwareDatetime | None = None
    occurrences: int = 1
    window: Window
    severity: Literal["warning", "critical"]
    status: IncidentState = "detected"
    services: list[str]
    anomalies: list[Anomaly]
    evidence_ids: list[str]
    candidates: list[Candidate] = Field(default_factory=list)
    findings: list[ToolStep] = Field(default_factory=list)
    missing: list[str] = Field(default_factory=list)
    stages: list[Step]
    report: Report | None = None
    investigated_at: AwareDatetime | None = None
    investigation_ms: float | None = None


class Job(Model):
    id: str = Field(default_factory=uid)
    state: Literal["running", "completed", "failed"] = "running"
    stages: list[Step] = Field(default_factory=lambda: [Step(stage=stage) for stage in Stage])
    incident_ids: list[str] = Field(default_factory=list)
    window: Window | None = None
    detail: str = ""


class Scenario(str, Enum):
    NORMAL = "normal"
    PAYMENT_LATENCY = "payment-latency"
    DATABASE = "payment-database"
    INVENTORY = "inventory-unavailable"
    CASCADE = "cascade"
    REGRESSION = "configuration-regression"


class ScenarioRequest(Model):
    scenario: Scenario


class Question(Model):
    question: str = Field(min_length=1, max_length=500)


class Answer(Model):
    mode: ProviderName
    model: str | None = None
    fallback_from: Literal["gemini", "openai"] | None = None
    fallback_reason: str | None = None
    answer: str
    evidence_ids: list[str]
    topic: str = "incident"


class ReviewRequest(Model):
    status: Literal["reviewed", "closed"]


class TestbedStatus(Model):
    running: bool
    starting: bool = False
    scenario: Scenario | None
    states: list[Health]
    ports: dict[str, int]
    baseline_windows: int
    issue: str | None = None


class BackendHealth(Model):
    service: Literal["AI Incident Commander"] = "AI Incident Commander"
    reasoning: str
    state_key: str
    provider_status: ProviderStatus = Field(default_factory=ProviderStatus)
