import base64
import os
import stat
import subprocess

import pytest

import quickstart


def test_private_configuration(tmp_path):
    path = tmp_path / ".env"
    quickstart.initialize(path)
    original = path.read_text()
    settings = dict(line.split("=", 1) for line in original.splitlines())
    assert len(base64.urlsafe_b64decode(settings["PULSEWATCH_ENCRYPTION_KEY"])) == 32
    assert settings["PULSEWATCH_POLICY_FILE"] == "./deploy/ci.json"
    assert settings["COMPOSE_PROJECT_NAME"] in settings["PULSEWATCH_IMAGE"]
    if os.name == "posix":
        assert not path.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO)
    with pytest.raises(FileExistsError):
        quickstart.initialize(path)
    assert path.read_text() == original


def test_preserve_existing_setup(monkeypatch, tmp_path):
    monkeypatch.setattr(quickstart, "ROOT", tmp_path)
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("Unexpected Docker invocation"))
    monkeypatch.setenv("PULSEWATCH_API_KEY", "override")
    assert quickstart.main() == 1
    path = tmp_path / ".env"
    assert not path.exists()
    path.write_text("existing")
    monkeypatch.delenv("PULSEWATCH_API_KEY")
    assert quickstart.main() == 1
    assert path.read_text() == "existing"
