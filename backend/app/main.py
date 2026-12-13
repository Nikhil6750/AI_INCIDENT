import argparse
import os
import secrets
import socket
import sys
from pathlib import Path
from threading import Thread

from .env import load_local_env
from .parent_pipe import wait_for_parent_signal


def main():
    load_local_env()
    parser = argparse.ArgumentParser(description="Run the local AI Incident Commander backend")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--testbed-base-port", type=int, default=8810)
    parser.add_argument("--data-dir", type=Path, default=Path(".local"))
    parser.add_argument("--watch-stdin", action="store_true")
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535 or not 1024 <= args.testbed_base_port <= 65531:
        parser.error("Use an unprivileged backend port and testbed base port with room for five services.")
    if args.testbed_base_port <= args.port < args.testbed_base_port + 5:
        parser.error("Backend port overlaps the testbed ports.")

    # Reserve the loopback socket before publishing credentials.
    with socket.socket() as sock:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", args.port))
        except OSError:
            parser.exit(1, f"Local backend port {args.port} is in use.\n")
        print(f"Preparing local backend on 127.0.0.1:{args.port}", file=sys.stderr, flush=True)
        for setting in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
            os.environ.setdefault(setting, "1")
        import uvicorn

        from .api import create_app

        directory = args.data_dir.resolve()
        directory.mkdir(parents=True, exist_ok=True)
        token_path = directory / f"session-{args.port}.key"
        token = secrets.token_urlsafe(32)
        temp = directory / f"session-{args.port}-{os.getpid()}.tmp"
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as handle:
            handle.write(token)
        os.replace(temp, token_path)
        app = create_app(directory, args.testbed_base_port, token)
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=args.port,
                                               access_log=False, timeout_graceful_shutdown=3))

        def watch():
            wait_for_parent_signal()
            server.should_exit = True

        if args.watch_stdin:
            Thread(target=watch, daemon=True).start()
        try:
            server.run(sockets=[sock])
        finally:
            if token_path.exists() and token_path.read_text() == token:
                token_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
