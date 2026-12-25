"""One owner action assembles a private queue from permitted home previews."""

import json
import shutil
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from personal_algorithm.application import ApplicationSettings, create_private_app
from personal_algorithm.local import local_app
from personal_algorithm.sources.social import link_candidate

BASE = "http://127.0.0.1:8000"
X = "https://x.com"
PAGES = {
    "youtube":[{"url":"https://www.youtube.com/watch?v=12345678901&list=private", "title":"Comet"}],
    "twitter":[{"url":X + "/science/status/81?s=click", "author":"@science", "title":"#Space launch"},
               {"url":X + "/other/status/55", "author":"@other", "title":"Nothing alike"},
               {"url":X + "/science/status/101", "author":"@science", "title":"#Space return"}],
}


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("TPA_DATABASE", str(tmp_path / "account.db"))
    monkeypatch.setenv("TPA_ARCHIVE_DIR", str(tmp_path / "archives"))
    monkeypatch.delenv("TPA_CONFIG", raising=False)
    app = local_app()
    with closing(app.state.store.connection), TestClient(
        app, base_url=BASE, client=("127.0.0.1", 1234)
    ) as client:
        yield client


def test_private_snapshot_deduplicates_preserves_local_work_and_learns_from_votes(local):
    store = local.app.state.store
    note = link_candidate("https://youtu.be/12345678901", "My own title", "Private notes")
    store.put_candidate(note)
    pages = {**PAGES, "twitter":[*PAGES["twitter"], {"url":"https://twitter.com/i/status/81"}]}
    assert local.post("/feed/views", json={"sources":pages}).json() == {"count":4}
    first = local.post("/feed/run", json={}).json()
    assert first["view_updated"] and len(first["view_order"]) == 4
    cards = {item["id"]: item for item in first["items"]}
    assert cards[note.id]["summary"] == "Private notes"
    assert cards["twitter:81"]["url"] == X + "/science/status/81"
    assert cards["twitter:81"]["provider_position"] == 1
    assert first["view_order"].index("twitter:101") > first["view_order"].index("twitter:55")
    seen = local.post("/feed/seen", json={"run_id":first["run_id"], "candidate_id":"twitter:81"})
    vote = {"candidate_id":"twitter:81", "rating":1, "impression_id":seen.json()["id"]}
    assert local.post("/feed/rating", json=vote).json() == {"rating":1, "sent":False}
    result = local.post("/feed/run", json={}).json()
    assert result["view_order"].index("twitter:101") < result["view_order"].index("twitter:55")
    similar = next(item for item in result["items"] if item["id"] == "twitter:101")
    assert similar["personal_score"] > similar["explanation"]["final_score"]
    frozen = store.get_ranking_run(result["run_id"])
    assert similar["explanation"]["final_score"] == next(
        member.ranked.score for member in frozen.members if member.ranked.candidate.id == "twitter:101"
    )
    assert any("Creator" in reason for reason in similar["personal_reasons"])
    assert local.post("/feed/views", json={"sources":{"twitter":PAGES["twitter"][1:]}}).is_success
    updated = local.post("/feed/run", json={}).json()
    assert updated["view_order"] == ["twitter:101","twitter:55"]
    assert len(updated["items"]) == 4
    assert store.feed_ratings() == {"twitter:81":1}
    assert not store.list_shares()
    assert "Private notes" not in local.get("/").text


def test_account_impression_cannot_send_a_remote_like_after_queue_changes(local, monkeypatch):
    calls = []
    monkeypatch.setattr("personal_algorithm.feed.can_like", lambda *_: True)
    monkeypatch.setattr("personal_algorithm.feed.send_like", lambda *a, **kw: calls.append(a))
    local.app.state.store.put_candidate(link_candidate("https://youtu.be/12345678901"))
    local.post("/feed/views", json={"sources":PAGES}).raise_for_status()
    run = local.post("/feed/run", json={}).json()
    card = next(c for c in run["items"] if c["source"] == "youtube")
    assert card["read_only"] and run["youtube_likes"]
    seen = local.post("/feed/seen", json={"candidate_id":card["id"], "run_id":run["run_id"]})
    local.post("/feed/views", json={"sources":{"twitter":PAGES["twitter"]}}).raise_for_status()
    result = local.post("/feed/rating", json={"candidate_id":card["id"], "rating":1,
                                             "send_to_youtube": True, "impression_id":seen.json()["id"]})
    assert result.json() == {"rating":1,"sent":False}
    assert not calls


def test_view_validation_is_atomic_local_only_and_same_origin(local, tmp_path):
    assert local.post("/feed/views", json={"sources":PAGES}).is_success
    previous = local.app.state.store.account_view()
    for source, items in [
        ("youtube", []), ("unknown", PAGES["twitter"]), ("youtube", PAGES["twitter"]),
        ("twitter", [{"url": X + "/messages/1"}]), ("twitter", [{"url": X + "/home"}]),
        ("twitter", [{"url": X + "/a/status/1", "cookies":"forbidden"}]),
        ("twitter", [{"url":"http://x.com/a/status/1"}]),
        ("twitter", [{"url": X + "/a/status/1", "title":"x"*221}]),
        ("twitter", PAGES["twitter"] * 7),
    ]:
        data = {"sources":{"instagram":[{"url":"https://instagram.com/p/AB1/"}], source:items}}
        assert local.post("/feed/views", json=data).status_code == 422
    assert local.app.state.store.account_view() == previous
    assert len(local.app.state.store.feed_candidates()) == 4
    for headers in [{"sec-fetch-site":"cross-site"}, {"origin":"https://example.org"}]:
        assert local.post("/feed/views", json={"sources":PAGES}, headers=headers).status_code == 403
    hosted = create_private_app(ApplicationSettings(
        str(tmp_path / "hosted.db"), "owner", archive_dir=str(tmp_path / "inbox")))
    with closing(hosted.state.store.connection), TestClient(hosted) as client:
        assert client.post("/feed/views", json={"sources":PAGES},
                           headers={"x-ms-client-principal-id":"owner"}).status_code == 404


def _extension_fixture(tmp_path):
    fixture = tmp_path / "extension"
    shutil.copytree(Path(__file__).resolve().parents[1] / "edge", fixture)
    # Only the temporary test copy has grants. All site traffic is intercepted.
    manifest = fixture / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["host_permissions"].extend(data.pop("optional_host_permissions"))
    manifest.write_text(json.dumps(data), encoding="utf-8")
    return fixture


def _verify_views_flow(page, expect, fixture_pages, opened, sends, context):
    page.goto(BASE + "/app/")
    page.locator("#myFeeds").click()
    expect(page.locator("#buildViews")).to_be_visible()
    for key in ("youtube","tiktok","instagram","twitter"):
        page.locator("#view-" + key).check()
    page.evaluate("document.getElementById('buildViews').click()")
    assert not opened and not sends
    page.locator("#buildViews").click()
    expect(page.locator("#position")).to_have_text("1 / 4", timeout=20000)
    assert set(opened) == set(fixture_pages) and len(opened) == 4
    assert len(sends) == 1 and "igsh" not in str(sends) and "omit" not in str(sends)
    assert len(context.pages) == 1 and page.url == BASE + "/app/"
    expect(page.locator("#social")).to_have_text("For You")
    assert page.locator("#original").get_attribute("href") is None
    page.locator("#why").click()
    expect(page.locator("#math")).to_contain_text("Provider position #1")
    page.locator("#whyPanel .close").click()
    page.locator("#tune").click()
    page.locator("#mutedTerms").fill("solar, INSTAGRAM")
    page.locator("#muteForm button").click()
    expect(page.locator("#position")).to_have_text("1 / 2")


def test_owner_click_to_mixed_queue_in_an_isolated_browser(local, tmp_path):
    pw = pytest.importorskip("playwright.sync_api")
    fixture = _extension_fixture(tmp_path)
    fixture_pages = {
        "https://www.youtube.com/":'<article><h3><a href="/watch?v=12345678901&list=omit">Sky</a></h3></article>',
        "https://www.tiktok.com/foryou":'<article><a href="/@maker/video/12345678901">Clip</a></article>',
        "https://www.instagram.com/":'<article><a href="/reel/Art1/?igsh=ignore"><time>1d</time></a></article>',
        X + "/home":'<article data-testid="tweet"><a href="/maker/status/1"><time>now</time></a>'
                    '<div data-testid="tweetText">Solar research</div></article>',
    }
    opened, sends, unexpected = [], [], []

    def respond(route):
        request = route.request
        if request.url.startswith(BASE + "/"):
            if request.url == BASE + "/feed/views":
                sends.append(request.post_data_json)
            response = local.request(request.method, request.url, content=request.post_data_buffer,
                                     headers=request.all_headers())
            return route.fulfill(status=response.status_code, headers=dict(response.headers), body=response.content)
        if request.url in fixture_pages and request.method == "GET":
            opened.append(request.url)
            return route.fulfill(content_type="text/html", body="<main>" + fixture_pages[request.url] + "</main>")
        if request.url.startswith(("https://www.tiktok.com/player/", "https://www.youtube-nocookie.com/embed/")):
            return route.fulfill(content_type="text/html", body="<main>Player</main>")
        if request.resource_type != "image":
            unexpected.append(request.url)
        return route.abort()

    with pw.sync_playwright() as session:
        if not Path(session.chromium.executable_path).exists():
            pytest.skip("Install Chromium with playwright install chromium")
        context = session.chromium.launch_persistent_context(
            tmp_path / "browser", channel="chromium", headless=True,
            args=[f"--disable-extensions-except={fixture}", f"--load-extension={fixture}"],
            viewport={"width":375,"height":740},
        )
        context.route("**/*", respond)
        page = context.pages[0]
        page.set_default_timeout(5000)
        expect = pw.expect
        _verify_views_flow(page, expect, fixture_pages, opened, sends, context)
        page.locator("#myFeeds").click()
        page.locator("#inlinePosts").check()
        page.locator("#viewsPanel .close").click()
        page.locator("#next").click()
        expect(page.locator("#media iframe")).to_have_count(1)
        frame = page.locator("#media iframe").element_handle()
        initial = page.locator("#original").text_content()
        fixture_pages[X + "/home"] = '<a href="/login">Log in</a>'
        page.locator("#refresh").click()
        expect(page.locator("#status")).to_contain_text("Sign-in needed", timeout=20000)
        assert page.locator("#original").text_content() == initial
        assert frame.evaluate("element => element.isConnected")
        assert len(sends) == 2 and "twitter" not in sends[1]["sources"]
        assert len(context.pages) == 1
        page.reload()
        expect(page.locator("#position")).to_have_text("1 / 2")
        assert not page.locator("#inlinePosts").is_checked()
        assert len(opened) == 8
        assert not unexpected
        context.close()
