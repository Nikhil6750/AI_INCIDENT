import json
import os
import secrets
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from time import monotonic, perf_counter, sleep

import httpx

from backend.app.models import Evidence, Scenario, Window, now
from backend.app.storage import Storage, collect
from .fault_injection import SERVICES, apply


class TestbedError(RuntimeError):
    pass


class Supervisor:
    def __init__(self, storage: Storage, base_port: int):
        if not 1024 <= base_port <= 65531:
            raise ValueError("Testbed base port must be between 1024 and 65531.")
        self.storage = storage
        self.ports = {service: base_port + index for index, service in enumerate(SERVICES)}
        self.children: dict[str, subprocess.Popen] = {}
        self.directory = storage.directory / "testbed"
        self.scenario: Scenario | None = None
        self.started_at: datetime | None = None
        self.starting = False
        self.key = secrets.token_urlsafe(32)
        self.client = httpx.Client(headers={"x-testbed-key": self.key}, trust_env=False)

    @property
    def running(self) -> bool:
        children = tuple(self.children.values())
        return self.started_at is not None and len(children) == len(SERVICES) and all(
            child.poll() is None for child in children
        )

    def start(self):
        if self.running:
            return
        self.stop()
        self.directory.mkdir(parents=True, exist_ok=True)
        for port in self.ports.values():
            with socket.socket() as sock:
                if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                try:
                    sock.bind(("127.0.0.1", port))
                except OSError as error:
                    raise TestbedError(f"Local testbed port {port} is in use. Choose another base port.") from error
        apply(Scenario.NORMAL, self.directory / "control.json", self.storage.raw_path)
        env = {name: os.environ[name] for name in (
            "PATH", "SystemRoot", "WINDIR", "TEMP", "TMP", "SYSTEMDRIVE", "PATHEXT"
        ) if name in os.environ}
        env.update(AIC_TESTBED_PORTS=json.dumps(self.ports), AIC_TESTBED_KEY=self.key,
                   AIC_TESTBED_STATE=str(self.directory.resolve()),
                   AIC_TESTBED_RAW=str(self.storage.raw_path.resolve()), PYTHONUTF8="1")
        self.starting = True
        try:
            for service in reversed(SERVICES):
                with (self.directory / f"{service}.log").open("wb") as log:
                    self.children[service] = subprocess.Popen(
                        [sys.executable, "-m", "testbed.service", service], stdin=subprocess.PIPE,
                        stdout=log, stderr=subprocess.STDOUT, env=env,
                        cwd=Path(__file__).resolve().parent.parent,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    )
            deadline = monotonic() + 30
            pending = set(SERVICES)
            last = {}
            with ThreadPoolExecutor(max_workers=len(SERVICES)) as probes:
                while pending and monotonic() < deadline:
                    services = sorted(pending)
                    for service in services:
                        exit_code = self.children[service].poll()
                        if exit_code is not None:
                            raise TestbedError(f"{service} exited at startup ({exit_code}). See {self.directory / (service + '.log')}.")
                    for probe in probes.map(self.probe, services):
                        last[probe.service] = probe
                        if probe.outcome == "ok":
                            pending.remove(probe.service)
                        elif probe.status == 403 or probe.code == "health.identity_mismatch":
                            raise TestbedError(f"Port {self.ports[probe.service]} did not identify the expected {probe.service} worker.")
                    if pending:
                        sleep(0.10)
            if pending:
                summary = ", ".join(
                    f"{service}:{self.ports[service]} ({last[service].code or last[service].status})"
                    for service in sorted(pending)
                )
                raise TestbedError(f"Workers did not become ready: {summary}. See logs in {self.directory}.")
            collect(self.storage.raw_path, *(Evidence(
                kind="change", service=service, operation="start local service",
                code="deployment.started", message="Local service process became ready.",
            ) for service in SERVICES))
            self.scenario = Scenario.NORMAL
            self.started_at = now()
        except BaseException:
            self.stop()
            raise
        finally:
            self.starting = False

    def stop(self):
        self.started_at = None
        for child in self.children.values():
            if child.stdin:
                child.stdin.close()
        deadline = monotonic() + 4
        for child in self.children.values():
            try:
                child.wait(timeout=max(0.05, deadline - monotonic()))
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait(timeout=3)
        self.children.clear()
        self.scenario = None

    def probe(self, service: str) -> Evidence:
        start = perf_counter()
        status, code = None, None
        try:
            response = self.client.get(f"http://127.0.0.1:{self.ports[service]}/health", timeout=0.65)
            status = response.status_code
            code = {403: "health.unauthorized", 503: "health.unavailable"}.get(status)
            success = status == 200 and response.json().get("service") == service
            if status == 200 and not success:
                code = "health.identity_mismatch"
        except (ValueError, AttributeError):
            success = False
            code = "health.identity_mismatch"
        except httpx.TimeoutException:
            success = False
            code = "health.timeout"
        except httpx.RequestError:
            success = False
            code = "health.unreachable"
        return Evidence(kind="health", service=service, operation="GET /health", status=status,
                        duration_ms=(perf_counter() - start) * 1000,
                        outcome="ok" if success else "error", code=code)

    def exercise(self, count: int, scenario: Scenario | None = None) -> tuple[Window, datetime]:
        if not self.running:
            raise TestbedError("Start the local testbed first.")
        start = now()
        onset = apply(scenario, self.directory / "control.json", self.storage.raw_path) if scenario else start
        if scenario:
            self.scenario = scenario
        collect(self.storage.raw_path, *(self.probe(service) for service in SERVICES))
        for _ in range(count):
            try:
                self.client.post(f"http://127.0.0.1:{self.ports['gateway']}/checkout", timeout=2.2)
            except httpx.RequestError as error:
                collect(self.storage.raw_path, Evidence(
                    kind="log", service="gateway", operation="POST /checkout",
                    level="error", code="load.request_failed", message=type(error).__name__,
                ))
            sleep(0.025)
        # Downstream work can still finish after its caller times out.
        if self.scenario == Scenario.CASCADE:
            sleep(0.95)
        return Window(start=start, end=now()), onset
