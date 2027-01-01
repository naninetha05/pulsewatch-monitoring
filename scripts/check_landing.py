import os
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

with sync_playwright() as runtime:
    browser = runtime.chromium.launch(channel="msedge")
    page = browser.new_page(reduced_motion="reduce", color_scheme="light")
    errors = []
    page.on("pageerror", errors.append)
    page.set_default_timeout(3500)
    page.goto((Path(__file__).resolve().parents[1] / "docs/start/index.html").as_uri())
    get = page.locator
    assert not page.evaluate(
        "Array.from(document.querySelectorAll('[id]')).map(e=>e.id).filter((id,i,a)=>a.indexOf(id)!=i)"
    )
    for width in (320, 390, 768, 900, 1024, 1101, 1440, 3840):
        page.set_viewport_size({"width": width, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth") <= width, width
        for status in ("Down", "Recovered", "Healthy"):
            get("#scenario").click()
            expect(get("#signal")).to_contain_text(status)
        print("layout", width, flush=True)
        if width not in (390, 1440):
            continue
        get("iframe").scroll_into_view_if_needed()
        frame = page.frame_locator("iframe")
        frame.locator("#simulate").click()
        expect(frame.locator("#simulate")).to_contain_text("Restore")
        frame.locator("#simulate").click()
        frame.locator("#period").select_option("30")
        frame.locator("#reset").click()
        get("#seek").press("ArrowLeft")
        expect(get("#reading")).to_contain_text("HTTP")
        get("#service").fill("Test API")
        get("#limit").select_option("2")
        get("#lab button").click()
        for outcome in ("Holding", "Opened", "Still down"):
            get("#fail").click()
            expect(get("#lab-result")).to_contain_text(outcome)
        get("#pass").click()
        expect(get("#lab-result")).to_contain_text("Closed")
        with page.expect_download() as download:
            get("#report").click()
        assert len(download.value.path().read_text(encoding="utf8").splitlines()) == 5
        for system in ("Linux", "macOS", "Windows"):
            get("#platform").select_option(label=system)
            expect(get("#launcher")).to_have_text("py" if system == "Windows" else "python3")
        for mode in ("Dark", "Light"):
            get("#theme").click()
            expect(get("html")).to_have_attribute("data-theme", mode)
            if os.getenv("AXE_JS"):
                if not page.evaluate("!!window.axe"):
                    page.add_script_tag(path=os.environ["AXE_JS"])
                print(
                    width,
                    mode,
                    page.evaluate(
                        """async()=> (await axe.run(document,{runOnly:{type:'tag',
                          values:['wcag2a','wcag2aa','wcag21aa','wcag22aa']}})).violations.map(
                          v=>[v.id,v.nodes.length,v.nodes.slice(0,4).map(n=>n.target)])"""
                    ),
                    flush=True,
                )
    page.route("https://api.github.com/**", lambda route: route.abort())
    get("#stats").click()
    expect(get("#counts")).to_contain_text("unavailable")
    page.route(
        "https://api.github.com/**",
        lambda route: route.fulfill(
            json={"stargazers_count": 12, "forks_count": 8}, headers={"access-control-allow-origin": "*"}
        ),
    )
    get("#stats").click()
    expect(get("#counts")).to_contain_text("12 stars")
    get("#t-docker").press("ArrowRight")
    expect(get("#p-compose")).to_be_visible()
    get("#t-compose").press("ArrowRight")
    expect(get("#p-python")).to_be_visible()
    page.set_viewport_size({"width": 1440, "height": 900})
    page.emulate_media(reduced_motion="no-preference")
    page.reload()
    page.evaluate("window.scrollTo({top:0, behavior:'instant'})")
    expect(get("#signal")).to_contain_text("Down", timeout=6000)
    get("#pause").click()
    expect(get("#pause")).to_have_text("Play motion")
    get("#pause").click()
    expect(get("#signal")).to_contain_text("Recovered", timeout=8500)
    get("#watch").click()
    expect(get("#signal")).to_contain_text("Slow")
    expect(get("#signal")).to_contain_text("Down")
    expect(get("#signal")).to_contain_text("Recovered", timeout=8500)
    assert not errors, errors
    browser.close()
