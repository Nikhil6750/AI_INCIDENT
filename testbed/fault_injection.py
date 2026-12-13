import json
import os
from pathlib import Path

from backend.app.models import Evidence, Scenario, now
from backend.app.storage import collect

SERVICES = ("gateway", "order", "payment", "inventory", "database")

SETTINGS = {
    Scenario.NORMAL: {},
    Scenario.PAYMENT_LATENCY: {"payment_delay": 0.30},
    Scenario.DATABASE: {"database_file_unavailable": True},
    Scenario.INVENTORY: {"inventory_unavailable": True},
    Scenario.CASCADE: {"payment_delay": 0.90},
    Scenario.REGRESSION: {"order_currency": ""},
}


def read_control(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def apply(scenario: Scenario, path: Path, raw: Path):
    previous = read_control(path) if path.exists() else {}
    settings = SETTINGS[scenario]
    temporary = path.with_suffix(".next")
    temporary.write_text(json.dumps(settings), encoding="utf-8")
    os.replace(temporary, path)
    started = now()
    if previous.get("order_currency") != settings.get("order_currency"):
        collect(raw, Evidence(
            kind="change", service="order", operation="reload checkout configuration",
            code="configuration.changed", message="Checkout configuration was reloaded.",
        ))
    return started
