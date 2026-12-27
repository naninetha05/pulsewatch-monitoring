"""Chromium smoke test for CI. Requires Playwright and Chromium."""

import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx
import uvicorn
from playwright.sync_api import sync_playwright

with tempfile.TemporaryDirectory() as tmp:
    env = dict(
        os.environ,
        PULSEWATCH_API_KEY="ci-browser",
        PULSEWATCH_PUBLIC_IDS="[1]",
        PULSEWATCH_DATABASE_URL=f"sqlite:///{Path(tmp).as_posix()}/smoke.db",
    )
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], env=env, check=True)
    os.environ.update(env)
    from app.database import engine

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    url = f"http://127.0.0.1:{sock.getsockname()[1]}"
    server = uvicorn.Server(uvicorn.Config("app.main:app"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    try:
        with httpx.Client(base_url=url, headers={"X-API-Key": "ci-browser"}, trust_env=False) as api:
            for _ in range(100):
                try:
                    api.get("/ready").raise_for_status()
                    break
                except httpx.ConnectError:
                    time.sleep(0.2)
            for name in ["Catalog", "Private"]:
                api.post(
                    "/api/v1/monitors", json={"name": name, "target_url": "https://example.org"}
                ).raise_for_status()
            for latency in (20, 50, 80):
                api.post(
                    "/api/v1/monitors/1/metrics", json={"status_code": 200, "latency_ms": latency}
                ).raise_for_status()
        with sync_playwright() as p:
            browser = p.chromium.launch(channel=os.getenv("PW_BROWSER_CHANNEL"))
            page = browser.new_page()
            page.goto(url)
            page.fill("#key", "ci-browser")
            page.click("#login button")
            page.wait_for_selector("#list svg", timeout=7000)
            assert "Private" in page.inner_text("#list")
            if path := os.getenv("PW_SCREENSHOT"):
                page.screenshot(path=path, full_page=True)
            page.click('button[data-group="up"]')
            assert page.locator("#list .row:visible").count() == 1
            page.fill("#search", "PRIVATE")
            assert "No matches" in page.inner_text("#match")
            page.click("#clearFilters")
            assert page.locator("#list .row:visible").count() == 2
            page.click('button[data-group="other"]')
            assert "Private" in page.inner_text("#list")
            page.locator("summary").first.click()
            page.fill("#name", "Check from browser")
            page.fill("#url", "https://example.org/app")
            page.click("#create button")
            page.get_by_text("Check from browser", exact=True).wait_for(timeout=7000)
            assert "first result" in page.inner_text("#guide")
            for width in (320, 375, 768, 1440):
                page.set_viewport_size({"width": width, "height": 850})
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            page.fill("#search", "catalog")
            page.click("#rulePanel summary")
            page.fill("#ruleName", "Checkout")
            page.fill("#episodes", "4")
            page.fill("#windowSeconds", "900")
            assert page.inner_text("#ruleJson") == '{"Checkout":{"episodes":4,"window_seconds":900}}'
            page.fill("#episodes", "1")
            assert "Checkout" not in page.inner_text("#ruleJson")
            page.click("#theme")
            page.click("#logout")
            assert not page.inner_text("#list")
            assert not page.input_value("#search")
            assert page.is_hidden("#filters")
            page.set_viewport_size({"width": 375, "height": 800})
            page.goto(url + "/status")
            page.get_by_text("Catalog", exact=False).wait_for(timeout=7000)
            assert page.is_hidden("#filters")
            assert page.is_hidden("#guide")
            assert "Private" not in page.inner_text("body")
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        assert not thread.is_alive()
        engine.dispose()
