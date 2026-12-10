"""Launch, check, drive and stop Amanah for one verification run.

uv run python .claude/skills/verify-amanah/verify.py launch            -> prints the run id
uv run python .claude/skills/verify-amanah/verify.py doctor <run-id>
uv run python .claude/skills/verify-amanah/verify.py get <run-id> health health
uv run python .claude/skills/verify-amanah/verify.py cleanup <run-id>

Each run lives in .verify/<run-id>/: server.json (pid, port), server.log and the evidence.
Cleanup stops only the server this run started and leaves the folder in place.
"""

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VERIFY_DIR = ROOT / ".verify"
READY_TIMEOUT_S = 30.0


def run_dir(run_id: str) -> Path:
    return VERIFY_DIR / run_id


def server_info(run_id: str) -> dict[str, int]:
    return json.loads((run_dir(run_id) / "server.json").read_text(encoding="utf-8"))


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def fetch(port: int, path: str) -> tuple[int, str]:
    url = f"http://127.0.0.1:{port}{path}"
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8")


def launch() -> int:
    run_id = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    folder = run_dir(run_id)
    folder.mkdir(parents=True, exist_ok=True)
    port = free_port()
    log = (folder / "server.log").open("w", encoding="utf-8")
    server = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        stdout=log,
        stderr=subprocess.STDOUT,
    )
    (folder / "server.json").write_text(json.dumps({"pid": server.pid, "port": port}), "utf-8")
    deadline = time.monotonic() + READY_TIMEOUT_S
    while time.monotonic() < deadline:
        if server.poll() is not None:
            sys.stderr.write(
                f"server exited with {server.returncode}; see {folder / 'server.log'}\n"
            )
            return 1
        try:
            if fetch(port, "/health")[0] == 200:
                sys.stdout.write(f"{run_id}\n")
                return 0
        except OSError:
            pass
        time.sleep(0.3)
    sys.stderr.write(f"server not ready after {READY_TIMEOUT_S:.0f} s; run cleanup {run_id}\n")
    return 1


def doctor(run_id: str) -> int:
    port = server_info(run_id)["port"]
    try:
        status, body = fetch(port, "/health")
    except OSError as error:
        sys.stdout.write(f"DOWN: http://127.0.0.1:{port}/health refused ({error})\n")
        return 1
    healthy = status == 200 and json.loads(body).get("status") == "ok"
    sys.stdout.write(f"{'UP' if healthy else 'UNHEALTHY'}: /health {status} {body}\n")
    return 0 if healthy else 1


def get(run_id: str, path: str, name: str) -> int:
    """Request a page the way a browser would and save its status and body as evidence.

    The path may omit its leading slash, because Git Bash rewrites "/health" into a file path.
    """
    port = server_info(run_id)["port"]
    path = "/" + path.lstrip("/")
    status, body = fetch(port, path)
    evidence = {
        "path": path,
        "status": status,
        "body": body,
        "saved_at": datetime.now(UTC).isoformat(),
    }
    target = run_dir(run_id) / f"{name}.json"
    target.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    sys.stdout.write(f"{status} {path} -> {target.relative_to(ROOT)}\n")
    return 0 if status < 400 else 1


def cleanup(run_id: str) -> int:
    info = server_info(run_id)
    kept = run_dir(run_id).relative_to(ROOT)
    try:
        fetch(info["port"], "/health")
    except OSError:
        sys.stdout.write(f"server {info['pid']} not running; nothing killed; evidence in {kept}\n")
        return 0
    os.kill(info["pid"], signal.SIGTERM)
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            fetch(info["port"], "/health")
        except OSError:
            sys.stdout.write(f"stopped server {info['pid']}; evidence kept in {kept}\n")
            return 0
        time.sleep(0.3)
    sys.stderr.write(f"server {info['pid']} still answers on port {info['port']}\n")
    return 1


def main(argv: list[str]) -> int:
    match argv:
        case ["launch"]:
            return launch()
        case ["doctor", run_id]:
            return doctor(run_id)
        case ["get", run_id, path, name]:
            return get(run_id, path, name)
        case ["cleanup", run_id]:
            return cleanup(run_id)
        case _:
            sys.stderr.write(__doc__ or "")
            return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
