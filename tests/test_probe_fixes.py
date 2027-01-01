"""Regression checks for worker probes use no real outbound services."""

import math
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer
from threading import Thread
from unittest.mock import MagicMock, Mock

import httpx
import pytest
from pydantic import ValidationError

from app import probes
from app.probes import Policy, ProbeResult, run

URL = "https://monitor.example/"


@pytest.mark.parametrize(
    ("code", "status"),
    [(199, "down"), (200, "up"), (204, "up"), (302, "down"), (401, "down"), (404, "down"), (500, "down")],
)
def test_default_http_policy(monkeypatch, code, status):
    fake = MagicMock()
    fake.__enter__.return_value.status_code = code
    monkeypatch.setattr(httpx.Client, "stream", lambda *a, **kw: fake)
    result = run(URL, Policy())
    assert result.status_code == code and result.outcome == status


@pytest.mark.parametrize(
    "protocol,reply,expected",
    [
        ("redis", [b"+PO", b"NG\r\n"], "up"),
        ("redis", [b""], "down"),
        ("postgres", [b"S"], "up"),
        ("postgres", [b"N"], "up"),
        ("postgres", [b"?"], "down"),
    ],
)
def test_protocol(monkeypatch, protocol, reply, expected):
    stream = MagicMock()
    stream.__enter__.return_value.recv.side_effect = reply
    monkeypatch.setattr(probes, "addresses", lambda *args: ["127.0.0.1"])
    monkeypatch.setattr(probes.socket, "create_connection", Mock(return_value=stream))
    assert run(URL, Policy(kind="tcp", tcp_protocol=protocol)).outcome == expected


def test_content_checks(monkeypatch):
    import hashlib

    stream = MagicMock()
    response = stream.__enter__.return_value
    response.status_code = 200
    response.headers = {}
    response.iter_raw.return_value = [b"re", b"ady"]
    monkeypatch.setattr(httpx.Client, "stream", lambda *a, **kw: stream)
    policy = Policy(content_sha256=hashlib.sha256(b"ready").hexdigest(), forbidden_keyword="offline")
    assert run(URL, policy).outcome == "up"
    assert run(URL, Policy(forbidden_keyword="ready")).outcome == "down"
    response.iter_raw.return_value = [b"changed"]
    assert run(URL, policy).reason == "Response content changed"
    response.iter_raw.return_value = [b"x" * 1048576]
    assert run(URL, Policy(forbidden_keyword="error")).outcome == "down"
    with pytest.raises(ValidationError):
        Policy(content_sha256="wrong")
    with pytest.raises(ValidationError):
        Policy(kind="tcp", forbidden_keyword="oops")


def test_post_and_keyword_mismatch(monkeypatch):
    stream = MagicMock()
    response = stream.__enter__.return_value
    response.status_code = 200
    response.iter_raw.return_value = [b"re", b"ady"]
    mock = Mock(return_value=stream)
    monkeypatch.setattr(httpx.Client, "stream", mock)
    request = run(URL, Policy(method="POST", keyword="ready", body="ok", headers={"X-Test": "1"}))
    assert request.outcome == "up"
    assert mock.call_args.args == ("POST", URL)
    assert mock.call_args.kwargs["headers"]["X-Test"] == "1"
    assert mock.call_args.kwargs["content"] == "ok"
    missing = run(URL, Policy(keyword="missing"))
    assert missing.status_code == 200 and missing.outcome == "down"
    assert "keyword" in missing.reason
    assert run(URL, Policy(expected=201)).outcome == "down"
    response.status_code = 404
    assert run(URL, Policy(expected=404)).outcome == "up"
    for code in (201, 404, 409):
        response.status_code = code
        assert run(URL, Policy(accepted=[201, "404-409"])).outcome == "up"


@pytest.mark.parametrize(
    "values",
    [
        {"accepted": ["400-399"]},
        {"accepted": [999]},
        {"accepted": ["200-"]},
        {"accepted": []},
        {"expected": 200, "accepted": [201]},
        {"expected_answer": "::1"},
    ],
)
def test_bad_policy(values):
    with pytest.raises(ValidationError):
        Policy(**values)


def test_real_loopback_unexpected_status():
    class Stub(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(999)
            self.send_header("Content-Length", "0")
            self.end_headers()

    with HTTPServer(("127.0.0.1", 0), Stub) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            result = run(f"http://127.0.0.1:{server.server_port}/", Policy())
        finally:
            server.shutdown()
            thread.join()
    assert result.outcome == "down" and result.status_code == 0 and "999" in result.reason


def test_final_attempt_latency(monkeypatch):
    monkeypatch.setattr(
        probes, "check", Mock(side_effect=[TimeoutError("sensitive"), ProbeResult("up", "HTTP 204", 204)])
    )
    monkeypatch.setattr(probes, "time", Mock(monotonic=Mock(side_effect=[0, 0, 1.2, 1.2, 1.25])))
    result = run(URL, Policy(retries=1))
    assert result.attempts == 2 and result.status_code == 204
    assert math.isclose(result.latency_ms, 50) and math.isclose(result.total_ms, 1250)


def test_dns_and_tcp(monkeypatch):
    get_answers = Mock(side_effect=[["127.0.0.1"], ["2001:db8::1"], ["192.0.2.0"], [], OSError("sensitive")])
    monkeypatch.setattr(probes.dns.resolver, "resolve", get_answers)
    assert run(URL, Policy(kind="dns")).outcome == "up"
    assert run(URL, Policy(kind="dns", record_type="AAAA", expected_answer="2001:db8::1")).outcome == "up"
    assert get_answers.call_args.args == ("monitor.example", "AAAA")
    assert "missing" in run(URL, Policy(kind="dns", expected_answer="192.0.2.1")).reason
    assert run(URL, Policy(kind="dns")).outcome == "down"
    result = run(URL, Policy(kind="dns"))
    assert result.status_code == 0 and result.outcome == "down" and "sensitive" not in result.reason
    monkeypatch.setattr(probes, "addresses", lambda *args: ["127.0.0.1"])
    monkeypatch.setattr(probes.socket, "create_connection", MagicMock())
    result = run(URL, Policy(kind="tcp"))
    assert result.outcome == "up" and result.check_kind == "tcp" and result.status_code == 0


def test_expiry_warning_preserves_uptime(client, monkeypatch):
    expiry = datetime.now(timezone.utc) + timedelta(days=5)
    mock_context = MagicMock()
    mock_context.wrap_socket.return_value.__enter__.return_value.getpeercert.return_value = {
        "notAfter": expiry.strftime("%b %d %H:%M:%S %Y GMT")
    }
    with monkeypatch.context() as m:
        m.setattr(probes, "addresses", lambda *args: ["127.0.0.1"])
        m.setattr(probes.socket, "create_connection", MagicMock())
        m.setattr(probes.ssl, "create_default_context", lambda: mock_context)
        sample = run(URL, Policy(kind="tls"))
    assert sample.outcome == "warning" and sample.reason == "Certificate expires in 5 days"
    mid = client.post("/api/v1/monitors", json={"name": "tls", "target_url": URL}).json()["id"]
    for _ in range(2):
        r = client.post(f"/api/v1/monitors/{mid}/metrics", json=sample.model_dump())
        assert r.status_code == 201 and r.json()["up"]
    assert client.get("/api/v1/report").json()[0]["uptime"] == 100.0
    alert = client.get("/api/v1/alerts").json()[0]
    assert alert["severity"] == "warning" and sample.reason in alert["message"]


def rdap_response(data):
    return httpx.Response(200, json=data, request=httpx.Request("GET", URL))


def test_iana_bootstrap_and_redirect_boundaries(monkeypatch):
    probes._registries.cache_clear()
    soon = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    records = {"events": [{"eventAction": "expiration", "eventDate": soon}]}
    request = Mock(
        side_effect=[
            rdap_response({"services": [[["example"], ["https://registry.example/v1/"]]]}),
            httpx.Response(302, headers={"location": "/final"}),
            rdap_response(records),
            httpx.Response(302, headers={"location": "https://other.example/"}),
            httpx.Response(301, headers={"location": "http://registry.example/"}),
        ]
    )
    monkeypatch.setattr(httpx.Client, "get", request)
    try:
        policy = Policy(kind="domain", bootstrap=True)
        result = run(URL, policy)
        assert result.outcome == "warning" and "Domain expires" in result.reason
        assert request.call_args_list[1].args == ("https://registry.example/v1/domain/monitor.example",)
        assert request.call_args_list[2].args == ("https://registry.example/final",)
        assert run(URL, policy).outcome == "down"
        assert run(URL, policy).outcome == "down"
        assert request.call_count == 5
        assert run("https://unknown.test/", policy).outcome == "down"
        assert run("http://example.org/", Policy(kind="domain")).outcome == "down"
    finally:
        probes._registries.cache_clear()


def test_explicit_domain_endpoint(monkeypatch):
    response = rdap_response({"events": [{"eventAction": "expiration", "eventDate": "2099-01-01T00:00:00Z"}]})
    monkeypatch.setattr(httpx.Client, "get", Mock(return_value=response))
    result = run(URL, Policy(kind="domain"))
    assert result.outcome == "up" and result.check_kind == "domain" and result.status_code == 0
