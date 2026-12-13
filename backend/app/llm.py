import json
import os
from typing import Protocol

import httpx

from .models import Answer, Candidate, Claim, Incident, Report


class ExplanationProvider(Protocol):
    def select(self, task: str, options: dict[str, str]) -> list[str]: ...


class OpenAIProvider:
    def __init__(self, key: str, model: str):
        self.key, self.model = key, model

    def select(self, task: str, options: dict[str, str]) -> list[str]:
        with httpx.Client(timeout=8, trust_env=False) as client:
            response = client.post(
                "https://api.openai.com/v1/responses",
                headers={"Authorization": f"Bearer {self.key}"},
                json={"model": self.model, "store": False, "max_output_tokens": 160,
                      "instructions": "Select and order relevant option IDs. Return only a JSON array "
                                      "of unique IDs. Never create new assertions or actions.",
                      "input": json.dumps({"task": task, "options": options})},
            )
            response.raise_for_status()
            outputs = response.json()["output"]
        body = next(item["text"] for output in outputs if output["type"] == "message"
                    for item in output["content"] if item["type"] == "output_text")
        return json.loads(body)


def configured_provider() -> ExplanationProvider | None:
    key, model = os.getenv("OPENAI_API_KEY"), os.getenv("AIC_OPENAI_MODEL")
    if os.getenv("AIC_REASONING") == "openai" and key and model:
        return OpenAIProvider(key, model)
    return None


def confirmed(candidate: Candidate) -> list[Claim]:
    return [item.claim for item in candidate.verification if item.status == "verified"]


def leading(incident: Incident) -> Candidate | None:
    if not incident.candidates:
        return None
    first = incident.candidates[0]
    direct = any(claim.service == first.service and claim.kind in {"log", "span", "metric", "health"}
                 for claim in confirmed(first))
    complete = len(confirmed(first)) == len(first.claims)
    return first if first.score >= 6 and direct and complete else None


def describe(claim: Claim) -> str:
    if claim.kind == "dependency":
        return f"Observed call from {claim.service} to {claim.value}."
    if claim.kind == "metric":
        value = float(claim.value)
        formatted = f"{value:.1%}" if claim.field == "error_rate" else f"{value:.2f} ms"
        return f"{claim.service} {claim.field.replace('_', ' ')} measured {formatted}."
    return f"{claim.service} {claim.kind} recorded {str(claim.value).rstrip('.')}."


def failed_calls(candidate: Candidate) -> list[tuple[Claim, Claim]]:
    claims = confirmed(candidate)
    outcomes = {tuple(claim.evidence_ids): claim for claim in claims
                if claim.kind == "span" and claim.field == "outcome"
                and claim.value in {"error", "timeout"}}
    return [(claim, outcomes[tuple(claim.evidence_ids)]) for claim in claims
            if claim.kind == "dependency" and claim.service == candidate.service
            and tuple(claim.evidence_ids) in outcomes]


def describe_failure(call: Claim, outcome: Claim) -> str:
    result = "timed out" if outcome.value == "timeout" else "failed"
    return f"{call.service}'s request to {call.value} {result}."


def selection(provider: ExplanationProvider | None, task: str, options: dict[str, str]) -> list[str]:
    if provider and options:
        try:
            result = provider.select(task, options)
            if (isinstance(result, list) and result and len(result) <= len(options)
                and all(isinstance(item, str) and item in options for item in result)
                and len(set(result)) == len(result)):
                return result
        except Exception:
            pass
    return []


def explain(incident: Incident, provider: ExplanationProvider | None = None) -> Report:
    first = leading(incident)
    summary = f"{incident.severity.title()} incident. Anomalies observed in {', '.join(incident.services)}."
    if not first:
        return Report(
            mode="offline", summary=summary,
            explanation="Insufficient verified evidence to identify an originating failure.",
            evidence=[], impact=f"{len(incident.services)} services showed anomalies.",
            next_checks=["Collect local request spans, health probes and error logs for the affected services."],
            uncertainties=incident.missing,
        )
    claims = confirmed(first)
    # The external adapter sees categories and measured values, never message text, IDs or trace data.
    safe = {str(index): (describe(claim) if claim.kind in {"metric", "dependency", "health", "span"}
                         else f"{claim.service} recorded a verified {claim.kind} event")
            for index, claim in enumerate(claims)}
    order = selection(provider, "Order the most relevant verified observations for an incident report.", safe)
    keys = [*order, *(key for key in safe if key not in order)]
    return Report(
        mode="openai" if order else "offline", summary=summary,
        explanation=f"Leading hypothesis for {first.service}. {first.cause}. Ranking score {first.score}.",
        evidence=[describe(claims[int(key)]) for key in keys],
        impact=f"{first.affected_traces} measured traces associated with {first.service}. "
               f"Correlated affected services include {', '.join(first.affected_services)}.",
        next_checks=first.next_checks,
        uncertainties=list(dict.fromkeys(["The ranking score is an evidence heuristic.",
                                         *first.gaps, *incident.missing])),
    )


def ask(incident: Incident, question: str, provider: ExplanationProvider | None = None) -> Answer:
    first = leading(incident)
    first_anomaly = min(incident.anomalies, key=lambda item: item.timestamp)
    claims = confirmed(first) if first else []
    failures = [pair for candidate in incident.candidates for pair in failed_calls(candidate)]
    report = incident.report
    if not report:
        return Answer(mode="offline", answer="Run the investigation to answer questions about this incident.",
                      evidence_ids=[])
    options = {
        "first": (f"The first anomaly evidence timestamp was {first_anomaly.timestamp.isoformat()}. "
                  f"{first_anomaly.service} showed {first_anomaly.type}.", first_anomaly.evidence_ids),
        "affected": (f"Anomalous services were {', '.join(incident.services)}. {report.impact}",
                     [i for claim in claims for i in claim.evidence_ids] or incident.evidence_ids),
        "propagation": (" ".join(dict.fromkeys(describe_failure(call, outcome) for call, outcome in failures))
                        or "The investigation found no verified failed dependency calls.",
                        [i for call, _ in failures for i in call.evidence_ids]),
        "next": (" ".join(report.next_checks), [i for claim in claims for i in claim.evidence_ids]),
        "evidence": (" ".join(report.evidence) or report.explanation,
                     [i for claim in claims for i in claim.evidence_ids]),
        "cause": (report.explanation, [i for claim in claims for i in claim.evidence_ids]),
    }
    question_lower = question.casefold()
    if any(token in question_lower for token in ("first", "earliest", "when")):
        topic = "first"
    elif any(token in question_lower for token in ("propagat", "cascade", "upstream", "downstream")):
        topic = "propagation"
    elif any(token in question_lower for token in ("affected", "impact", "which service")):
        topic = "affected"
    elif any(token in question_lower for token in ("next", "recommend", "mitigat", "check")):
        topic = "next"
    elif any(token in question_lower for token in ("evidence", "log", "proof", "support")):
        topic = "evidence"
    else:
        topic = "cause"
        for candidate in incident.candidates:
            if candidate.service not in question_lower or candidate is first:
                continue
            calls = failed_calls(candidate)
            if calls:
                messages = [describe_failure(call, outcome) for call, outcome in calls]
                if first:
                    messages.append(report.explanation)
                ids = [i for claim, _ in calls for i in claim.evidence_ids]
                ids.extend(i for claim in claims for i in claim.evidence_ids)
                return Answer(mode="offline", answer=" ".join(messages),
                              evidence_ids=list(dict.fromkeys(ids)))
            facts = confirmed(candidate)
            if facts:
                return Answer(mode="offline", answer=" ".join(describe(claim) for claim in facts),
                              evidence_ids=list(dict.fromkeys(i for claim in facts for i in claim.evidence_ids)))
    # A question may be sent only when the operator has explicitly enabled the provider.
    picked = selection(provider, question, {
        "first": "Time and type of earliest anomaly evidence", "affected": "Observed affected services and impact",
        "propagation": "Verified service calls involved in propagation", "next": "Recommended diagnostic checks",
        "evidence": "Verified supporting observations", "cause": "Leading hypothesis and uncertainty",
    })
    answers = [options[key] for key in picked] if picked else [options[topic]]
    return Answer(mode="openai" if picked else "offline",
                  answer=" ".join(message for message, _ in answers),
                  evidence_ids=list(dict.fromkeys(i for _, ids in answers for i in ids)))


def markdown(incident: Incident) -> str:
    report = incident.report
    if not report:
        raise ValueError("An investigation report is not ready.")
    lines = [f"# Incident {incident.id}", "", report.summary, "",
             f"- Detected at {incident.detected_at.isoformat()}",
             f"- Evidence window {incident.window.start.isoformat()} to {incident.window.end.isoformat()}",
             f"- Reasoning mode **{report.mode}**", "",
             "## Leading hypothesis", "", report.explanation, "", "## Impact", "", report.impact]
    for heading, values in (("Verified observations", report.evidence), ("Next checks", report.next_checks),
                            ("Uncertainties", report.uncertainties)):
        lines.extend(["", f"## {heading}", "", *(f"- {value.replace('<', '&lt;')}" for value in values)])
    for candidate in incident.candidates:
        lines.extend(["", f"## {candidate.service} · score {candidate.score}", "", candidate.cause, "",
                      *(f"- {reason}" for reason in candidate.reasons)])
        for outcome in candidate.verification:
            claim = outcome.claim
            text = describe(claim).replace("<", "&lt;") if outcome.status == "verified" else outcome.reason
            ids = ", ".join(claim.evidence_ids)
            lines.append(f"- **{outcome.status}** {text} Evidence IDs {ids}")
    return "\n".join(lines) + "\n"
