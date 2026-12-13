import hmac
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from threading import Thread
from time import sleep

import httpx
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from backend.app.models import uid
from .fault_injection import read_control
from .telemetry import Span


ROUTES = {
    "gateway": "/checkout",
    "order": "/orders",
    "payment": "/charge",
    "inventory": "/reserve",
    "database": "/transaction",
}


class RequestFailure(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message


def context_id(value: str | None) -> str | None:
    return value if value and re.fullmatch(r"[a-f0-9]{32}", value) else None


def make_service(service: str, ports: dict[str, int], directory: Path, raw: Path, token: str):
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1"])
    control = directory / "control.json"
    ledger = directory / "ledger.sqlite3"
    if service == "database":
        with closing(sqlite3.connect(ledger)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS payments (trace_id TEXT PRIMARY KEY)")

    def authorized(request: Request) -> bool:
        return hmac.compare_digest(
            request.headers.get("x-testbed-key", "").encode(), token.encode()
        )

    def database(settings):
        path = directory / "offline.sqlite3" if settings.get("database_file_unavailable") else ledger
        try:
            return sqlite3.connect(f"{path.as_uri()}?mode=rw", uri=True, timeout=1)
        except sqlite3.OperationalError as exc:
            raise RequestFailure(503, "database.open_failed", "SQLite connection failed: unable to open database file.") from exc

    conf_timeout = {"gateway": 1.6, "order": 0.60, "payment": 0.45}
    client = httpx.Client(trust_env=False)

    def call(peer: str, parent: Span):
        span = Span(service, parent.trace_id, parent.id, ROUTES[peer], peer=peer)
        headers = {"x-testbed-key": token, "x-trace-id": span.trace_id, "x-parent-span": span.id}
        try:
            response = client.post(f"http://127.0.0.1:{ports[peer]}{ROUTES[peer]}",
                                   headers=headers, timeout=conf_timeout[service])
            status = response.status_code
        except httpx.TimeoutException as exc:
            span.finish(raw, 504, "timeout")
            raise RequestFailure(504, "dependency.timeout", f"{peer} request timed out.") from exc
        except httpx.RequestError as exc:
            span.finish(raw, 503)
            raise RequestFailure(503, "dependency.connection", f"Could not connect to {peer}.") from exc
        span.finish(raw, status)
        if status >= 400:
            raise RequestFailure(502, "dependency.response", f"{peer} returned HTTP {status}.")

    @app.get("/health")
    def health(request: Request):
        if not authorized(request):
            return JSONResponse({"error": "unauthorized"}, 403)
        settings = read_control(control)
        try:
            if service == "inventory" and settings.get("inventory_unavailable"):
                raise RequestFailure(503, "inventory.unavailable", "Inventory reservations are unavailable.")
            if service == "database":
                with closing(database(settings)) as conn:
                    conn.execute("SELECT count(*) FROM payments").fetchone()
        except RequestFailure as failure:
            return JSONResponse({"service": service, "code": failure.code}, failure.status)
        return {"service": service}

    @app.post(ROUTES[service])
    def handle(request: Request):
        if not authorized(request):
            return JSONResponse({"error": "unauthorized"}, 403)
        trace_id = context_id(request.headers.get("x-trace-id")) or uid()
        span = Span(service, trace_id, context_id(request.headers.get("x-parent-span")), ROUTES[service])
        status = 200
        try:
            settings = read_control(control)
            if service == "gateway":
                call("order", span)
            elif service == "order":
                if not settings.get("order_currency", "USD"):
                    raise RequestFailure(500, "configuration.invalid", "Checkout currency configuration is empty.")
                call("inventory", span)
                call("payment", span)
            elif service == "payment":
                sleep(settings.get("payment_delay", 0))
                call("database", span)
            elif service == "inventory" and settings.get("inventory_unavailable"):
                raise RequestFailure(503, "inventory.unavailable", "Inventory reservations are unavailable.")
            elif service == "database":
                with closing(database(settings)) as conn, conn:
                    conn.execute("INSERT OR IGNORE INTO payments VALUES (?)", (span.trace_id,))
            span.log(raw, "request.completed", f"Completed {span.operation}.", "info")
            return {"trace_id": trace_id, "service": service}
        except RequestFailure as failure:
            status = failure.status
            span.log(raw, failure.code, failure.message)
            return JSONResponse({"trace_id": trace_id, "error": failure.code}, status)
        except Exception:
            status = 500
            span.log(raw, "request.internal_error", "Unexpected service error.")
            raise
        finally:
            span.finish(raw, status)

    return app


def stop_on_eof(server: uvicorn.Server):
    sys.stdin.buffer.read(1)
    server.should_exit = True


if __name__ == "__main__":
    service = sys.argv[1]
    ports = json.loads(os.environ["AIC_TESTBED_PORTS"])
    app = make_service(service, ports, Path(os.environ["AIC_TESTBED_STATE"]),
                       Path(os.environ["AIC_TESTBED_RAW"]), os.environ["AIC_TESTBED_KEY"])
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=ports[service],
                                           access_log=False, timeout_graceful_shutdown=2))
    Thread(target=stop_on_eof, args=(server,), daemon=True).start()
    server.run()
