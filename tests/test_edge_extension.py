"""Exercise the optional Edge menu with a temporary Chromium profile and no network."""

import json
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from personal_algorithm.local import local_app

EXTENSION = Path(__file__).resolve().parents[1] / "edge"
FEED = "http://127.0.0.1:8000/app/"
INBOX = "http://127.0.0.1:8000/feed/inbox"


def test_edge_needs_opt_in_for_each_provider_and_runs_only_on_the_local_feed():
    manifest = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert manifest["permissions"] == ["contextMenus", "scripting"]
    assert set(manifest["optional_host_permissions"]) == {
        "https://www.youtube.com/*", "https://www.tiktok.com/*",
        "https://www.instagram.com/*", "https://x.com/*",
    }
    assert manifest["host_permissions"] == [FEED]
    assert manifest["content_scripts"] == [{"matches": [FEED], "js": ["inbox.js"]}]
    assert "externally_connectable" not in manifest


def test_menu_delivers_only_selected_permalinks_to_one_open_feed(tmp_path, monkeypatch):
    playwright = pytest.importorskip("playwright.sync_api")
    delivered = []
    unexpected = []
    monkeypatch.setenv("TPA_DATABASE", str(tmp_path / "local.sqlite"))
    monkeypatch.setenv("TPA_ARCHIVE_DIR", str(tmp_path / "archives"))
    monkeypatch.delenv("TPA_CONFIG", raising=False)
    app = local_app()
    base = "http://127.0.0.1:8000"

    def respond(route):
        request = route.request
        if request.url == FEED and request.method == "GET":
            return route.fulfill(content_type="text/html", body="<title>Local feed</title>")
        if request.url == INBOX and request.method == "POST":
            body = request.post_data_json
            delivered.append(body)
            result = client.post("/feed/inbox", headers=request.all_headers(), content=request.post_data_buffer)
            return route.fulfill(status=result.status_code, json=result.json())
        unexpected.append(request.url)
        return route.abort()

    with closing(app.state.store.connection), TestClient(
        app, base_url=base, client=("127.0.0.1", 3456)
    ) as client, playwright.sync_playwright() as pw:
        if not Path(pw.chromium.executable_path).exists():
            pytest.skip("Install Chromium with playwright install chromium")
        context = pw.chromium.launch_persistent_context(
            tmp_path, channel="chromium", headless=True,
            args=[f"--disable-extensions-except={EXTENSION}", f"--load-extension={EXTENSION}"],
        )
        context.route("**/*", respond)
        worker = (context.service_workers or [context.wait_for_event("serviceworker", timeout=5000)])[0]

        def click(url, *, link=True):
            # Invoke the registered handler, using real extension messaging and fetch.
            return worker.evaluate("""async info => {
                const [tab] = await chrome.tabs.query({active:true});
                await sendPost(info, tab);
                return chrome.action.getBadgeText({tabId:tab.id});
            }""", {"menuItemId": "post-link", "linkUrl": url, "pageUrl": "https://x.com/home"}
                if link else {"menuItemId": "post-page", "pageUrl": url})

        yt = "https://youtu.be/ABCDEFGHI12?si=tracker#extra"
        assert click(yt) == "!"
        for _ in range(2):
            context.new_page().goto(FEED)
        assert click(yt) == "+1"
        assert click("https://www.youtube.com/shorts/ABCDEFGHI12", link=False) == "0"
        assert click("https://www.tiktok.com/@creator/video/12345678901?ref=tracker") == "+1"
        assert click("https://instagram.com/name/reels/AB_C/?igsh=a", link=False) == "+1"
        assert click("https://twitter.com/name/status/42/photo/1?s=20") == "+1"
        for url in (
            "https://www.instagram.com/direct/inbox/", "https://x.com/home",
            "https://x.com.example/name/status/42", "https://name@x.com/name/status/42",
            "https://www.tiktok.com/@creator", "https://youtu.be/short",
            "http://x.com/name/status/42", "https://x.com:8080/name/status/42",
        ):
            assert click(url) == "!"
        assert delivered == [
            {"url": "https://www.youtube.com/watch?v=ABCDEFGHI12"},
            {"url": "https://www.youtube.com/watch?v=ABCDEFGHI12"},
            {"url": "https://www.tiktok.com/@creator/video/12345678901"},
            {"url": "https://www.instagram.com/reel/AB_C/"},
            {"url": "https://x.com/name/status/42"},
        ]
        assert not unexpected
        assert len(app.state.store.feed_candidates()) == 4
        context.close()
