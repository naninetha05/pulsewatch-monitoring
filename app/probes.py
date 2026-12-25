"""Probe only endpoints approved in the local, operator-controlled worker policy."""

import math
import socket
import ssl
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from functools import lru_cache
from ipaddress import ip_address
from typing import Literal
from urllib.parse import urljoin, urlsplit

import dns.resolver
import httpx
from pydantic import BaseModel, Field, model_validator

from app.http_pool import http_client
from app.schemas import MetricIn


def _status_range(value: int | str) -> tuple[int, int]:
    first, _, last = str(value).partition("-")
    if not (first.isdigit() and (last.isdigit() or "-" not in str(value))):
        raise ValueError("Use a status code or a range such as 200-299")
    lo, hi = int(first), int(last or first)
    if not 100 <= lo <= hi <= 599:
        raise ValueError("Invalid HTTP status interval")
    return lo, hi


class Policy(BaseModel):
    kind: Literal["http", "tcp", "dns", "tls", "domain", "heartbeat"] = "http"
    method: Literal["GET", "POST"] = "GET"
    body: str | None = None
    headers: dict[str, str] = {}
    keyword: str = ""
    timeout: float = Field(default=5, gt=0, le=15)
    retries: int = Field(default=0, ge=0, le=2)
    days: int = Field(default=14, ge=0)
    expected: int | None = Field(default=None, ge=100, le=599)
    accepted: list[int | str] | None = Field(default=None, min_length=1)
    record_type: Literal["A", "AAAA"] = "A"
    expected_answer: str | None = None
    bootstrap: bool = False

    @model_validator(mode="after")
    def validate_values(self) -> "Policy":
        if self.expected is not None and self.accepted is not None:
            raise ValueError("Choose either expected or accepted")
        for item in self.accepted or []:
            _status_range(item)
        if self.expected_answer and ip_address(self.expected_answer).version != (4 if self.record_type == "A" else 6):
            raise ValueError("Expected address does not match DNS record type")
        return self

    def accepts(self, code: int) -> bool:
        if self.expected is not None:
            return code == self.expected
        return any(lo <= code <= hi for lo, hi in map(_status_range, self.accepted or ["200-299"]))


@dataclass(frozen=True)
class ProbeResult:
    outcome: Literal["up", "warning", "down"]
    reason: str
    status_code: int = 0


def _expiry(label: str, expiry: float, days: int) -> ProbeResult:
    seconds = expiry - time.time()
    if seconds <= 0:
        return ProbeResult("down", f"{label} expired")
    left = math.ceil(seconds / 86400)
    return ProbeResult("warning" if seconds <= days * 86400 else "up", f"{label} expires in {left} days")


def _origin(url: str) -> tuple[str, int]:
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("Invalid RDAP endpoint")
    return parsed.hostname, parsed.port or 443


def _rdap_data(url: str, timeout: float) -> dict:
    """Permit up to three redirects on the same HTTPS origin only."""
    origin = _origin(url)
    for _ in range(4):
        response = httpx.get(url, timeout=timeout, follow_redirects=False, trust_env=False)
        if response.status_code in (301, 302, 303, 307, 308):
            target = urljoin(url, response.headers["location"])
            if _origin(target) != origin:
                raise ValueError("Cross-origin RDAP redirect")
            url = target
            continue
        return response.raise_for_status().json()
    raise ValueError("Too many RDAP redirects")


@lru_cache(maxsize=8)
def _registries(day: int, timeout: float) -> list:
    """Cache the IANA domain bootstrap for the UTC day, respecting the probe's timeout."""
    return _rdap_data("https://data.iana.org/rdap/dns.json", timeout)["services"]


def _registry_url(host: str, timeout: float) -> str:
    name = host.rstrip(".").lower()
    entries = _registries(int(time.time() // 86400), timeout)
    # [domain suffixes, registry endpoints] pairs, longest matching suffix first.
    matches = [
        (len(suffix), url)
        for suffixes, urls in entries
        for suffix in suffixes
        if name == suffix or name.endswith("." + suffix)
        for url in urls
        if url.startswith("https://")
    ]
    if not matches:
        raise ValueError("No matching HTTPS registry")
    endpoint = max(matches, key=lambda item: item[0])[1]
    return endpoint.rstrip("/") + "/domain/" + name


def _http(url: str, policy: Policy) -> ProbeResult:
    client = http_client()
    with client.stream(
        policy.method,
        url,
        timeout=policy.timeout,
        headers={"Accept-Encoding": "identity", **policy.headers},
        content=policy.body,
    ) as response:
        status = response.status_code
        if not 100 <= status <= 599:
            return ProbeResult("down", f"Invalid HTTP status {status}")
        if not policy.accepts(status):
            return ProbeResult("down", f"Unexpected HTTP {status}", status)
        if policy.keyword:
            content = bytearray()
            for chunk in response.iter_raw(chunk_size=8192):
                content.extend(chunk)
                if len(content) >= 1048576:
                    break
            if policy.keyword.encode() not in content:
                return ProbeResult("down", "Required keyword missing from response", status)
        return ProbeResult("up", f"HTTP {status}", status)


def check(url: str, p: Policy) -> ProbeResult:
    target = urlsplit(url)
    host = target.hostname
    if not host:
        return ProbeResult("down", "Missing target host")
    port = target.port or (443 if target.scheme == "https" else 80)
    if p.kind == "dns":
        records = dns.resolver.resolve(host, p.record_type, lifetime=p.timeout)
        if not records:
            return ProbeResult("down", f"DNS {p.record_type} returned no records")
        if p.expected_answer and not any(
            ip_address(str(record)) == ip_address(p.expected_answer) for record in records
        ):
            return ProbeResult("down", f"DNS {p.record_type} expected address missing")
        return ProbeResult("up", f"DNS {p.record_type} resolved")
    if p.kind in ("tcp", "tls"):
        with socket.create_connection((host, port), timeout=p.timeout) as sock:
            if p.kind == "tcp":
                return ProbeResult("up", "TCP connection established")
            with ssl.create_default_context().wrap_socket(sock, server_hostname=host) as tls:
                expires = ssl.cert_time_to_seconds(str((tls.getpeercert() or {})["notAfter"]))
                return _expiry("Certificate", expires, p.days)
    if p.kind == "domain":
        # Operators explicitly opt into IANA and registry access per check.
        endpoint = _registry_url(host, p.timeout) if p.bootstrap else url
        data = _rdap_data(endpoint, p.timeout)
        event = next(e for e in data["events"] if e["eventAction"] == "expiration")
        expiry = datetime.fromisoformat(event["eventDate"])
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=timezone.utc)
        return _expiry("Domain", expiry.timestamp(), p.days)
    return _http(url, p)


def run(url: str, p: Policy) -> MetricIn:
    """Return bounded metrics, preserving the distinction between attempt and total time."""
    if p.kind == "http":
        http_client()
    start = time.monotonic()
    for _attempt in range(1, p.retries + 2):
        before = time.monotonic()
        try:
            result = check(url, p)
        except Exception as exc:
            # Never include the exception text: request URLs or headers may contain secrets.
            result = ProbeResult("down", f"{p.kind.upper()} check failed ({type(exc).__name__})")
        end = time.monotonic()
        if result.outcome != "down":
            break
    return MetricIn(
        status_code=result.status_code,
        check_kind=p.kind,
        reason=result.reason,
        outcome=result.outcome,
        latency_ms=min(600000, (end - before) * 1000),
        total_ms=min(3600000, (end - start) * 1000),
        attempts=_attempt,
    )
