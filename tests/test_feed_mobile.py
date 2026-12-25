"""Optional mobile regression with in-process HTTP and no external network."""

from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from personal_algorithm.application import ApplicationSettings, create_private_app
from personal_algorithm.sources.social import link_candidate

playwright = pytest.importorskip("playwright.sync_api")
ORIGIN = "https://feed.example"


def _swipe(session, dx=0, dy=0):
    for event, x, y in [("touchStart", 140, 320), ("touchMove", 140+dx, 320+dy),
                        ("touchEnd", 0, 0)]:
        session.send("Input.dispatchTouchEvent", {
            "type": event, "touchPoints": [{"x": x, "y": y}] if y else [],
        })


def _verify_steering_and_share(page, session, store):
    title = page.locator("#original")
    expect = playwright.expect
    expect(title).to_contain_text("Comedy sketch")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    _swipe(session, dy=-120)
    expect(title).to_contain_text("Science research")
    _swipe(session, dy=120)
    expect(title).to_contain_text("Comedy sketch")
    _swipe(session, dx=110)
    expect(title).to_contain_text("Comedy hour")
    page.locator("#mix").tap()
    expect(title).to_contain_text("Comedy sketch")
    _swipe(session, dx=-110)
    expect(title).to_contain_text("Science research")
    _swipe(session, dy=-120)
    expect(title).to_contain_text("Tech news")
    assert store.feed_ratings() == {}
    page.locator("#mix").tap()
    expect(title).to_contain_text("Comedy sketch")
    _swipe(session, dy=-120)
    expect(title).to_contain_text("Science research")
    _swipe(session, dy=-120)
    expect(title).to_contain_text("Comedy hour")
    page.locator("#like").tap()
    expect(page.locator("#like")).to_have_attribute("aria-pressed", "true")
    page.locator('[data-channel="comedy"]').tap()
    expect(title).to_contain_text("Comedy hour")
    expect(page.locator("#position")).to_have_text("1 / 2")


def test_mobile_steering_is_temporary_and_ratings_and_pins_survive(tmp_path):
    app = create_private_app(ApplicationSettings(
        str(tmp_path / "feed.sqlite"), "owner", archive_dir=str(tmp_path / "archives"),
    ))
    store = app.state.store
    with closing(store.connection), TestClient(app, base_url=ORIGIN) as client, playwright.sync_playwright() as pw:
        if not Path(pw.chromium.executable_path).exists():
            pytest.skip("Install Chromium with playwright install chromium")
        now = datetime.now(UTC)
        for n, title in enumerate(("Comedy sketch", "Science research", "Comedy hour", "Tech news")):
            item = link_candidate(f"https://example.org/{n}", title, "A private summary")
            store.put_candidate(replace(item, discovered_at=now-timedelta(hours=n)))

        def respond(route):
            request = route.request
            if not request.url.startswith(ORIGIN + "/"):
                return route.abort()
            response = client.request(request.method, request.url, content=request.post_data_buffer,
                                      headers={**request.headers, "x-ms-client-principal-id": "owner"})
            route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width":375, "height":667}, has_touch=True, is_mobile=True,
                                reduced_motion="reduce")
        page.route("**/*", respond)
        page.set_default_timeout(4000)
        session = page.context.new_cdp_session(page)
        page.goto(ORIGIN + "/app/")
        _verify_steering_and_share(page, session, store)
        expect = playwright.expect
        page.reload()
        expect(page.locator("#original")).to_contain_text("Comedy hour")
        page.locator("#dislike").tap()
        expect(page.locator("#dislike")).to_have_attribute("aria-pressed", "true")
        page.locator("#share").tap()
        page.locator("#slot").select_option("2")
        page.locator("#publish button").tap()
        expect(page.locator("#short")).to_be_visible()
        url = page.locator("#short").get_attribute("href")
        assert url.startswith(ORIGIN + "/s/")
        page.goto(url)
        assert "A private summary" not in page.content()
        page.goto(ORIGIN)
        expect(page.locator(".pin")).to_contain_text("Comedy hour")
        browser.close()


def _verify_takeout_follow(page, channel, calls, store):
    expect = playwright.expect
    page.locator("#sources").tap()
    page.locator("#sourcePanel [data-open='accountsPanel']").tap()
    expect(page.locator("#youtubeStatus")).to_contain_text("Takeout")
    expect(page.locator("#pullX")).to_be_hidden()
    page.locator("#takeout summary").tap()
    csv = f"Channel Id,Channel Url,Channel Title\n{channel},https://www.youtube.com/channel/{channel},Stars"
    page.locator("#takeoutCsv").set_input_files({
        "name":"subscriptions.csv", "mimeType":"text/csv", "buffer":csv.encode(),
    })
    page.locator("#previewCsv").tap()
    expect(page.locator("#choices")).to_contain_text("Stars")
    assert not calls and not store.feed_sources()
    page.locator("#choices input").check()
    page.locator("#followChoices").tap()
    expect(page.locator("#youtubeStatus")).to_contain_text("1 followed")
    assert len(calls) == 1 and store.feed_sources() == [("youtube", channel, "")]
    page.locator("#viewSocial").tap()
    expect(page.locator("#position")).to_have_text("1 / 4")
    page.locator("#mix").tap()
    expect(page.locator("#position")).to_have_text("1 / 5")


def _verify_live_tail_updates(page, client, owner, seen):
    expect = playwright.expect
    expect(page.locator('[data-channel="social"]')).to_have_attribute("aria-pressed", "true")
    expect(page.locator("#position")).to_have_text("1 / 1")
    assert page.evaluate("document.documentElement.scrollWidth === innerWidth")
    assert page.evaluate("document.querySelector('.rail').scrollWidth <= innerWidth")
    page.locator("#media .play").tap()
    frame = page.locator("#media iframe").element_handle()
    assert seen == [200]
    response = client.post("/feed/inbox", json={"url":"https://x.com/example/status/123"}, headers=owner)
    assert response.json() == {"count": 1}
    page.evaluate("window.dispatchEvent(new Event('focus'))")
    expect(page.locator("#position")).to_have_text("1 / 2")
    assert frame.evaluate("el => el.isConnected")
    assert seen == [200]
    page.locator("#next").tap()
    expect(page.locator("#source")).to_contain_text("Twitter")
    page.locator("#prev").tap()
    expect(page.locator("#original")).to_contain_text("First post")
    page.locator("#like").tap()
    expect(page.locator("#like")).to_have_attribute("aria-pressed", "true")
    assert seen == [200, 200, 200]
    page.locator("#mix").tap()
    expect(page.locator("#original")).to_contain_text("First post")
    expect(page.locator("#like")).to_have_attribute("aria-pressed", "true")


def test_social_setup_and_live_tail_do_not_interrupt_current_card(tmp_path):
    channel = "UC" + "a" * 22
    calls = []

    def uploads(request):
        calls.append(str(request.url))
        assert request.url.host == "www.youtube.com"
        assert request.url.params["channel_id"] == channel
        fixture = Path(__file__).parent / "fixtures" / "sample-youtube.xml"
        return httpx.Response(200, content=fixture.read_bytes())

    app = create_private_app(ApplicationSettings(
        str(tmp_path / "feed.sqlite"), "owner", archive_dir=str(tmp_path / "archives"),
    ), feed_http=httpx.Client(transport=httpx.MockTransport(uploads)))
    store = app.state.store
    owner = {"x-ms-client-principal-id": "owner"}
    with closing(store.connection), TestClient(app, base_url=ORIGIN) as client, playwright.sync_playwright() as pw:
        if not Path(pw.chromium.executable_path).exists():
            pytest.skip("Install Chromium with playwright install chromium")
        store.put_candidate(link_candidate("https://www.instagram.com/reel/ab12/", "First post"))
        store.put_candidate(link_candidate("https://example.org/not-social", "Other link"))
        seen = []

        def respond(route):
            request = route.request
            if not request.url.startswith(ORIGIN + "/"):
                return route.abort()
            response = client.request(request.method, request.url, content=request.post_data_buffer,
                                      headers={**request.headers, **owner})
            if request.url.endswith("/feed/seen"):
                seen.append(response.status_code)
            route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)

        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width":360, "height":740}, has_touch=True, is_mobile=True)
        page.route("**/*", respond)
        page.set_default_timeout(4500)
        page.goto(ORIGIN + "/app/")
        _verify_live_tail_updates(page, client, owner, seen)
        _verify_takeout_follow(page, channel, calls, store)
        browser.close()
