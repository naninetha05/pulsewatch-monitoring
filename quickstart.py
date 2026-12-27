"""Start a fresh local Compose project and verify its first scheduled check."""

import base64
import os
import secrets
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# Execute inside the API container. The key stays out of command arguments
# and requests never leave the container's loopback interface.
FIRST_CHECK = """
import os
import time

import httpx

with httpx.Client(base_url="http://127.0.0.1:8000/api/v1/", trust_env=False,
                  headers={"X-API-Key": os.environ["PULSEWATCH_API_KEY"]}) as api:
    target = "http://api:8000/health"
    monitors = api.get("monitors").raise_for_status().json()
    if monitors:
        raise SystemExit("Expected a fresh database. No monitors were added.")
    monitor = api.post("monitors", json={
        "name": "Local API", "target_url": target, "interval_seconds": 30
    }).raise_for_status().json()
    for _ in range(60):
        rows = api.get(f"monitors/{monitor['id']}/metrics").raise_for_status().json()
        if any(row["status_code"] == 200 and row["up"] for row in rows):
            break
        time.sleep(1)
    else:
        raise SystemExit("No successful check after 60 seconds. Inspect docker compose logs worker.")
"""


def initialize(path: Path) -> None:
    project = "pulsewatch-" + secrets.token_hex(6)
    values = {
        "COMPOSE_PROJECT_NAME": project,
        "PULSEWATCH_IMAGE": project + ":local",
        "PULSEWATCH_API_KEY": secrets.token_urlsafe(32),
        "PULSEWATCH_ENCRYPTION_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "POSTGRES_PASSWORD": secrets.token_hex(24),
        "PULSEWATCH_POLICY_FILE": "./deploy/ci.json",
    }
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as out:
        for key, value in values.items():
            print(f"{key}={value}", file=out)


def main() -> int:
    path = ROOT / ".env"
    if path.exists() or path.is_symlink():
        print("Existing .env detected. Use a fresh checkout or restart with docker compose up -d.")
        return 1
    if any(k.startswith(("COMPOSE_", "PULSEWATCH_")) or k == "POSTGRES_PASSWORD" for k in os.environ):
        print("Use a clean shell without COMPOSE_*, POSTGRES_PASSWORD or PULSEWATCH_* overrides.")
        return 1
    compose = ["docker", "compose", "-f", "docker-compose.yml"]
    try:
        subprocess.run([*compose, "version"], cwd=ROOT, check=True)
        initialize(path)
    except (OSError, subprocess.CalledProcessError):
        print("Check Docker Compose v2 and write access to a fresh checkout.", file=sys.stderr)
        return 1
    try:
        subprocess.run([*compose, "build", "migrate"], cwd=ROOT, check=True)
        subprocess.run([*compose, "up", "-d", "--wait", "--wait-timeout", "150"], cwd=ROOT, check=True)
        subprocess.run(
            [*compose, "exec", "-T", "api", "python", "-"], input=FIRST_CHECK, text=True, cwd=ROOT, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        print("Setup incomplete. Keep .env. Inspect docker compose ps -a and see the README recovery steps.")
        return 1
    print("Local API returned HTTP 200. Open http://127.0.0.1:8000/ and use PULSEWATCH_API_KEY from .env.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
