import sys
from unittest.mock import Mock

import pytest

from scripts import check_source as source


@pytest.mark.parametrize("state", ["running", "healthy", "unhealthy", "exited", "starting"])
def test_docker(monkeypatch, state):
    monkeypatch.setattr(source.subprocess, "run", Mock(return_value=Mock(stdout=state)))
    assert source.healthy("api") == (state in {"running", "healthy"})
    with pytest.raises(ValueError):
        source.healthy("--help")


@pytest.mark.parametrize("status", [200, 302, 503])
def test_regional(monkeypatch, status):
    target = "https://store.example/health"
    endpoint = "https://monitor.example/api/v1/monitors/1/ping"
    monkeypatch.setenv("PW_PING_URL", endpoint)
    monkeypatch.setenv("PW_HEARTBEAT_TOKEN", "secret")
    monkeypatch.setattr(sys, "argv", ["source", "--url", target])
    conn = Mock()
    conn.getresponse.side_effect = [Mock(status=status), Mock(status=204)]
    monkeypatch.setattr(source.http.client, "HTTPSConnection", Mock(return_value=conn))
    assert source.main() == (0 if status == 200 else 1)
    calls = conn.request.call_args_list
    assert calls[0].kwargs["headers"] == {}
    assert len(calls) == (2 if status == 200 else 1)
    if status == 200:
        assert calls[1].kwargs["headers"] == {"X-Heartbeat-Token": "secret"}
