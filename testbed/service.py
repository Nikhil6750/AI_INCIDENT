import hmac
import json
import logging
import os
import re
import sqlite3
import sys
from contextlib import closing
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from time import sleep

from backend.app.models import uid
from backend.app.parent_pipe import wait_for_parent_signal
from .fault_injection import read_control
from .telemetry import Span


ROUTES = {
    "gateway": "/checkout",
    "order": "/orders",
    "payment": "/charge",
    "inventory": "/reserve",
    "database": "/transaction",
}
LOGGER = logging.getLogger(__name__)


class RequestFailure(Exception):
    def __init__(self, status: int, code: str, message: str):
        self.status = status
        self.code = code
        self.message = message


def context_id(value: str | None) -> str | None:
    return value if value and re.fullmatch(r"[a-f0-9]{32}", value) else None


class ServiceServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"

    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(3)
        return connection, address


def make_service(service: str, ports: dict[str, int], directory: Path, raw: Path, token: str):
    control = directory / "control.json"
    ledger = directory / "ledger.sqlite3"
    if service == "database":
        with closing(sqlite3.connect(ledger)) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS payments (trace_id TEXT PRIMARY KEY)")

    def database(settings):
        path = directory / "offline.sqlite3" if settings.get("database_file_unavailable") else ledger
        try:
            return sqlite3.connect(f"{path.as_uri()}?mode=rw", uri=True, timeout=1)
        except sqlite3.OperationalError as exc:
            raise RequestFailure(503, "database.open_failed", "SQLite connection failed: unable to open database file.") from exc

    conf_timeout = {"gateway": 1.6, "order": 0.60, "payment": 0.45}
    def call(peer: str, parent: Span):
        span = Span(service, parent.trace_id, parent.id, ROUTES[peer], peer=peer)
        headers = {"x-testbed-key": token, "x-trace-id": span.trace_id, "x-parent-span": span.id}
        try:
            with closing(HTTPConnection("127.0.0.1", ports[peer], timeout=conf_timeout[service])) as connection:
                connection.request("POST", ROUTES[peer], body=b"", headers=headers)
                with connection.getresponse() as response:
                    status = response.status
                    response.read()
        except TimeoutError as exc:
            span.finish(raw, 504, "timeout")
            raise RequestFailure(504, "dependency.timeout", f"{peer} request timed out.") from exc
        except (OSError, HTTPException) as exc:
            span.finish(raw, 503)
            raise RequestFailure(503, "dependency.connection", f"Could not connect to {peer}.") from exc
        span.finish(raw, status)
        if status >= 400:
            raise RequestFailure(502, "dependency.response", f"{peer} returned HTTP {status}.")

    def health():
        settings = read_control(control)
        try:
            if service == "inventory" and settings.get("inventory_unavailable"):
                raise RequestFailure(503, "inventory.unavailable", "Inventory reservations are unavailable.")
            if service == "database":
                with closing(database(settings)) as conn:
                    conn.execute("SELECT count(*) FROM payments").fetchone()
        except RequestFailure as failure:
            return failure.status, {"service": service, "code": failure.code}
        return 200, {"service": service}

    def handle(headers):
        trace_id = context_id(headers.get("x-trace-id")) or uid()
        span = Span(service, trace_id, context_id(headers.get("x-parent-span")), ROUTES[service])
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
            return status, {"trace_id": trace_id, "service": service}
        except RequestFailure as failure:
            status = failure.status
            span.log(raw, failure.code, failure.message)
            return status, {"trace_id": trace_id, "error": failure.code}
        except Exception:
            status = 500
            span.log(raw, "request.internal_error", "Unexpected service error.")
            LOGGER.exception("%s request failed", service)
            return status, {"trace_id": trace_id, "error": "request.internal_error"}
        finally:
            span.finish(raw, status)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            # Structured telemetry records checkout requests. Headers may contain local credentials.
            return

        def reply(self, status: int, payload: dict):
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                # A caller deadline can elapse while this service finishes its span.
                pass

        def authorized(self):
            if self.headers.get("Host") not in {"127.0.0.1", f"127.0.0.1:{ports[service]}"}:
                self.reply(400, {"error": "invalid_host"})
                return False
            if not hmac.compare_digest(self.headers.get("x-testbed-key", "").encode(), token.encode()):
                self.reply(403, {"error": "unauthorized"})
                return False
            return True

        def do_GET(self):
            if self.authorized():
                self.reply(*(health() if self.path == "/health" else (404, {"error": "not_found"})))

        def do_POST(self):
            if not self.authorized():
                return
            if self.path != ROUTES[service]:
                self.reply(404, {"error": "not_found"})
            elif self.headers.get("Content-Length", "0") != "0" or self.headers.get("Transfer-Encoding"):
                self.reply(400, {"error": "unexpected_request_body"})
            else:
                self.reply(*handle(self.headers))

    return ServiceServer(("127.0.0.1", ports[service]), Handler)


def stop_on_eof(server: ServiceServer):
    wait_for_parent_signal()
    server.shutdown()


if __name__ == "__main__":
    service = sys.argv[1]
    ports = json.loads(os.environ["AIC_TESTBED_PORTS"])
    print(f"Starting {service} on 127.0.0.1:{ports[service]}", flush=True)
    with make_service(service, ports, Path(os.environ["AIC_TESTBED_STATE"]),
                      Path(os.environ["AIC_TESTBED_RAW"]), os.environ["AIC_TESTBED_KEY"]) as server:
        print(f"Listening for {service} health and requests", flush=True)
        Thread(target=stop_on_eof, args=(server,), daemon=True).start()
        server.serve_forever(poll_interval=0.1)
