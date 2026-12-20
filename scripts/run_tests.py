"""Run every test: unit, database, then the public tests against the running service.

If nothing answers at BASE_URL, this starts the service itself (with the same Python), runs the
public tests, and stops it again. Works the same on Windows, macOS and Linux.

    python scripts/run_tests.py                # everything
    python scripts/run_tests.py --public-only  # only tests/public
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_env() -> None:
    """Read .env without overriding variables that are already set."""
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


def _healthy(base_url: str) -> bool:
    try:
        with urllib.request.urlopen(f"{base_url}/health", timeout=2) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError):
        return False


def _pytest(*args: str) -> int:
    return subprocess.call([sys.executable, "-m", "pytest", *args], cwd=ROOT)


def main() -> int:
    _load_env()
    public_only = "--public-only" in sys.argv
    if not public_only:
        code = _pytest("tests/unit", "tests/db", "-q")
        if code:
            return code

    base_url = os.environ.setdefault("BASE_URL", "http://localhost:8000").rstrip("/")
    server = None
    if not _healthy(base_url):
        port = base_url.rsplit(":", 1)[-1].split("/")[0]
        print(f"Starting the service on port {port} for the public tests...", flush=True)
        server = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", port],
            cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            if _healthy(base_url):
                break
            time.sleep(0.5)
        else:
            server.terminate()
            print("The service did not start. Run `make run` to see why.", file=sys.stderr)
            return 1
    try:
        return _pytest("tests/public", "-q", "-p", "no:cacheprovider")
    finally:
        if server is not None:
            server.terminate()
            server.wait(timeout=10)


if __name__ == "__main__":
    sys.exit(main())
