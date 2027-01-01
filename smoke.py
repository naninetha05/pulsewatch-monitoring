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
from cryptography.fernet import Fernet
from playwright.sync_api import sync_playwright


def accessibility(page, label):
    if not (file := os.getenv("PW_AXE")):
        return
    page.evaluate(Path(file).read_text(encoding="utf8"))
    failures = page.evaluate("""async () => (await axe.run()).violations.map(v=>
             [v.id,v.nodes.map(n=>[n.target,n.failureSummary])])""")
    print("Accessibility", label, failures, flush=True)
    return failures


with tempfile.TemporaryDirectory() as tmp:
    env = dict(
        os.environ,
        PULSEWATCH_ENCRYPTION_KEY=Fernet.generate_key().decode(),
        PULSEWATCH_API_KEY="ci-browser",
        PULSEWATCH_BACKUP_DIR=str(tmp),
        PULSEWATCH_PUBLIC_IDS="[1]",
        PULSEWATCH_PUBLIC_PAGES='{"shop":{"brand":"Shop status","ids":[1]}}',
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
                if not thread.is_alive():
                    raise RuntimeError("Dashboard server stopped during startup")
                if not server.started:
                    time.sleep(0.2)
                    continue
                try:
                    api.get("/ready").raise_for_status()
                    break
                except (httpx.ConnectError, httpx.ConnectTimeout):
                    time.sleep(0.2)
            else:
                raise TimeoutError("Dashboard did not become ready")
            for name in ["Catalog", "Checkout API"]:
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
            violations = accessibility(page, "login") or []
            page.fill("#key", "ci-browser")
            page.click("#login button")
            page.wait_for_selector("#list svg", timeout=7000)
            assert "Checkout API" in page.inner_text("#list")
            page.locator("#opsHealth").filter(has_text="Database").wait_for(timeout=5000)
            page.locator("#list .row:has(svg)").first.focus()
            page.keyboard.press("ArrowLeft")
            assert "Reading" in page.inner_text(".chartDetails:visible")
            page.locator("#diagnostics").evaluate("el => el.open=true")
            page.evaluate("document.fonts.ready")
            page.click("#manageChannels")
            page.get_by_text("No channels.", exact=False).wait_for(timeout=5000)
            page.click("#composeChannel summary")
            page.fill("#destination [name=name]", "ops")
            page.fill("#providerFields [name=url]", "https://example.org/test")
            page.click("#nextRouting")
            page.click("#nextReview")
            assert "example.org" not in page.inner_text("#routeSummary")
            page.click("#saveDest")
            page.locator("#destResult").filter(has_text="Destination saved").wait_for(timeout=5000)
            page.click("#composeChannel summary")
            page.click("#batchPanel summary")
            page.fill("#batchFilter", "Catalog")
            page.click("#selectVisible")
            page.select_option("#operation", "group")
            page.fill("#batchValue", "Retail")
            page.once("dialog", lambda dialog: dialog.accept())
            page.click("#batch button")
            page.locator("#members").filter(has_text="Retail").wait_for(timeout=5000)
            page.click("#batchPanel summary")
            page.click("#policyGuide summary")
            page.click("#makePolicy")
            page.locator("#policyText").filter(has_text="https://example.org/").wait_for(timeout=7000)
            page.click("#policyGuide summary")
            page.click("#backupPanel summary")
            page.click("#createBackup")
            page.locator("#backupResult").filter(has_text="Verified backup-").wait_for(timeout=7000)
            page.click("#rehearse")
            page.locator("#backupResult").filter(has_text="Restore verified").wait_for(timeout=7000)
            page.click("#restoreBackup")
            page.locator("#backupResult").filter(has_text="Verified restored-").wait_for(timeout=7000)
            page.click("#backupPanel summary")
            page.locator("#diagnostics").evaluate("el => el.open=false")
            page.click("#planPanel summary")
            page.select_option("#monitor", "1")
            page.fill("#start", "2038-03-02T10:00")
            page.fill("#end", "2038-03-02T11:00")
            page.fill("#occurrences", "3")
            page.fill("#noteText", "Rolling upgrade")
            page.click("#plan button")
            page.locator("#windowResult").filter(has_text="saved").wait_for(timeout=5000)
            page.click("#calendar summary")
            page.locator("#month").evaluate("el=>{el.value='2038-03';el.dispatchEvent(new Event('change'))}")
            assert page.locator("#monthGrid button").count() == 3
            page.locator("#monthGrid button").first.click()
            assert "Rolling upgrade" in page.inner_text("#dayAgenda")
            page.click("#calendar summary")
            named = browser.new_page()
            named.goto(url + "/status/shop")
            named.locator("#list .row").first.wait_for(timeout=5000)
            assert named.inner_text("#brand") == "Shop status"
            assert named.get_by_text("Subscribe via RSS").get_attribute("href") == "/feeds/shop"
            assert "Checkout API" not in named.inner_text("#list")
            named.close()
            page.click('button[data-group="up"]')
            assert page.locator("#list .row:visible").count() == 1
            page.fill("#search", "PRIVATE")
            assert "No matches" in page.inner_text("#match")
            page.click("#clearFilters")
            page.keyboard.press("/")
            assert page.locator("#search").evaluate("el => el === document.activeElement")
            assert page.locator("#list .row:visible").count() == 2
            page.click('button[data-group="other"]')
            assert "Checkout API" in page.inner_text("#list")
            page.locator("summary").first.click()
            page.fill("#name", "Search service")
            page.fill("#url", "https://example.org/app")
            page.click("#create button")
            page.locator("#list").get_by_text("Search service", exact=True).wait_for(timeout=7000)
            assert "first result" in page.inner_text("#guide")
            for width in (320, 375, 768, 1440):
                page.set_viewport_size({"width": width, "height": 850})
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), page.evaluate(
                    "[...document.querySelectorAll('*')].filter(x=>x.getBoundingClientRect().right>innerWidth).map(x=>x.id||x.tagName)"
                )
            page.fill("#search", "catalog")
            page.click("#replayPanel summary")
            page.select_option("#replayMonitor", "1")
            page.click("#replayForm button")
            page.locator("#replaySummary").filter(has_text="3 samples").wait_for(timeout=7000)
            page.click("#replayPanel summary")
            page.click("#rulePanel summary")
            page.fill("#ruleName", "Checkout")
            page.fill("#episodes", "4")
            page.fill("#windowSeconds", "900")
            assert page.inner_text("#ruleJson") == '{"Checkout":{"episodes":4,"window_seconds":900}}'
            page.fill("#episodes", "1")
            assert "Checkout" not in page.inner_text("#ruleJson")
            assert page.is_hidden("#assistant")
            page.click("#clearFilters")
            page.route("**/api/v1/dashboard?*", lambda route: route.fulfill(status=503, body="busy"))
            page.click("#refresh")
            page.wait_for_selector("#retry")
            assert page.get_by_role("button", name="Pause Catalog").is_disabled()
            assert "Checkout API" in page.locator("#list").aria_snapshot()
            assert "Updated" in page.locator("#content").aria_snapshot()
            violations.extend(accessibility(page, "read-only snapshot") or [])
            page.unroute("**/api/v1/dashboard?*")
            page.click("#retry")
            page.wait_for_selector("#retry", state="hidden")
            page.click('button[aria-label="Pause Catalog"]')
            page.get_by_text("● Disabled", exact=True).wait_for(timeout=7000)
            page.click('button[aria-label="Resume Catalog"]')
            page.click('button[aria-label="Edit Catalog"]')
            page.fill("#slow", "1200")
            page.click("#save")
            page.locator("#save", has_text="Create").wait_for(timeout=7000)
            with httpx.Client(base_url=url, headers={"X-API-Key": "ci-browser"}, trust_env=False) as setup:
                for mid in (1, 2, 3):
                    for i in range(14):
                        failed = mid == 2 and i >= 12
                        setup.post(
                            f"/api/v1/monitors/{mid}/metrics",
                            json={
                                "status_code": 503 if failed else 200,
                                "latency_ms": (65 + mid * 20 + (i * i * mid) % 45) if not failed else 320,
                            },
                        ).raise_for_status()
                viewer = setup.post("/api/v1/admin/users", json={"name": "support", "role": "viewer"}).json()["api_key"]
            page.click("#refresh")
            page.wait_for_selector("#open strong")
            assert page.locator("#list .row").first.locator("strong").first.inner_text() == "Checkout API"
            for mode, first in (("name", "Catalog"), ("state", "Checkout API")):
                page.select_option("#sortBy", mode)
                page.locator("#list .row").first.get_by_text(first, exact=True).wait_for(timeout=7000)
            page.locator("#addPanel summary").click()
            page.locator("#rulePanel summary").click()
            page.evaluate("document.getElementById('diagnostics').open=false")
            if path := os.getenv("PW_SCREENSHOT"):
                page.screenshot(path=path, full_page=True)
            violations.extend(accessibility(page, "admin") or [])
            page.click("#theme")
            page.wait_for_selector("body.dark")
            violations.extend(accessibility(page, "dark") or [])
            page.emulate_media(color_scheme="light")
            assert page.locator("body.dark").count() == 1
            page.click("#theme")
            page.wait_for_selector("body:not(.dark)")
            page.emulate_media(color_scheme="dark")
            assert page.locator("body.dark").count() == 0
            page.emulate_media(color_scheme="light")
            page.click("#logout")
            assert not page.inner_text("#list")
            assert not page.input_value("#search")
            assert page.is_hidden("#filters")
            page.fill("#key", viewer)
            page.click("#login button")
            page.wait_for_selector("#open strong")
            assert page.is_hidden("#diagnostics") and page.is_hidden("#addPanel")
            assert page.locator("#list button").count() == 0
            page.click("#logout")
            assert not page.inner_text("#open")
            page.set_viewport_size({"width": 375, "height": 800})
            page.goto(url + "/status")
            page.locator("#list").get_by_text("Catalog", exact=False).wait_for(timeout=7000)
            assert page.is_hidden("#filters")
            assert page.is_hidden("#guide")
            assert "Checkout API" not in page.inner_text("body")
            assert page.evaluate("document.documentElement.scrollWidth<=innerWidth")
            violations.extend(accessibility(page, "public") or [])
            errors = []
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(Path("docs/index.html").resolve().as_uri())
            for width in (320, 375, 414, 768, 1024, 1280, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                assert page.evaluate("document.documentElement.scrollWidth<=innerWidth"), width
            for days in ("1", "7", "30", "90"):
                page.select_option("#period", days)
                page.focus("#graph")
                for key, value in [
                    ("Home", "0"),
                    ("ArrowLeft", "0"),
                    ("PageUp", "10"),
                    ("PageDown", "0"),
                    ("ArrowRight", "1"),
                    ("End", "95"),
                    ("ArrowRight", "95"),
                ]:
                    page.keyboard.press(key)
                    assert page.get_attribute("#graph", "aria-valuenow") == value
            violations.extend(accessibility(page, "demo") or [])
            page.focus('[data-service="0"]')
            assert page.evaluate("draw();draw();document.activeElement.dataset.service==='0'")
            page.click("#simulate")
            assert "Checkout API" in page.inner_text("#simulate")
            page.click("#simulate")
            page.click('a[href="alerts.html"]')
            for width in (320, 375, 768, 1024, 1440):
                page.set_viewport_size({"width": width, "height": 900})
                page.click("#reset-rules")
                assert "+00:15" in page.inner_text("#headline")
                for case in ("brief", "repeat", "flapping", "outage"):
                    page.click(f'[data-case="{case}"]')
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    if case in ("brief", "flapping"):
                        assert "No incident" in page.inner_text("#headline")
                    elif case == "repeat":
                        assert "+04:30" in page.inner_text("#headline")
                page.select_option("#fail", "3")
                page.select_option("#retry", "60")
                page.select_option("#recover", "2")
                page.select_option("#episodes", "0")
                assert "+02:00" in page.inner_text("#headline")
                assert page.eval_on_selector("#json", "el => JSON.parse(el.value)") == {
                    "Checkout API": {"confirmations": 3, "recovery": 2}
                }
            page.evaluate('Object.defineProperty(navigator, "clipboard", {value: null, configurable: true})')
            page.click("#copy")
            assert "selected" in page.inner_text("#notice")
            page.evaluate('Object.defineProperty(navigator, "clipboard", {value: {writeText: x => window.copied=x}})')
            page.click("#copy")
            assert page.evaluate("window.copied") == page.input_value("#json")
            violations.extend(accessibility(page, "simulator") or [])
            assert not errors, errors
            assert not violations, violations
            browser.close()
    finally:
        server.should_exit = True
        thread.join(timeout=15)
        assert not thread.is_alive()
        engine.dispose()
