"""Send one scoped heartbeat only after a successful local Docker or regional HTTPS check."""

import argparse
import http.client
import os
import re
import subprocess
from urllib.parse import urlsplit


def healthy(container: str) -> bool:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", container):
        raise ValueError("Invalid container name")
    template = "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}"
    result = subprocess.run(
        ["docker", "container", "inspect", "--format", template, container],
        capture_output=True, text=True, timeout=10, check=True,
    )
    return result.stdout.strip() in {"healthy", "running"}


def request(url: str, token: str | None = None) -> int:
    target = urlsplit(url)
    if target.scheme != "https" or not target.hostname or target.username is not None or target.fragment:
        raise ValueError("Use an HTTPS URL without credentials or fragments")
    conn = http.client.HTTPSConnection(target.hostname, target.port, timeout=8)
    try:
        path = (target.path or "/") + ("?" + target.query if target.query else "")
        headers = {"X-Heartbeat-Token": token} if token else {}
        conn.request("POST" if token else "GET", path, headers=headers)
        return conn.getresponse().status
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--container")
    source.add_argument("--url")
    args = parser.parse_args()
    token = os.environ.get("PW_HEARTBEAT_TOKEN")
    endpoint = os.environ.get("PW_PING_URL")
    if not token or not endpoint:
        parser.error("Set PW_HEARTBEAT_TOKEN and PW_PING_URL")
    try:
        ok = healthy(args.container) if args.container else 200 <= request(args.url) < 300
        return 0 if ok and request(endpoint, token) == 204 else 1
    except (OSError, ValueError, http.client.HTTPException, subprocess.SubprocessError):
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
