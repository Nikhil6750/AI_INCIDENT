import os
from pathlib import Path


def load_local_env(path: Path | None = None) -> Path | None:
    """Load key-value pairs from an ignored .env file without overriding non-empty env vars."""
    target = path if path is not None else Path(__file__).resolve().parents[2] / ".env"
    if not target.is_file():
        return None
    for raw_line in target.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        if not os.environ.get(key):
            os.environ[key] = value
    return target
