"""Authenticated social intake, merge and local OAuth callback integration."""

from contextlib import closing
from dataclasses import replace
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from personal_algorithm.application import ApplicationSettings, create_private_app
from personal_algorithm.local import local_app
from personal_algorithm.models import utcnow
from personal_algorithm.sources.social import link_candidate
from personal_algorithm.store import Store

BASE = "http://127.0.0.1:8000"
NAVIGATION = {"sec-fetch-site": "cross-site", "sec-fetch-dest": "document", "sec-fetch-mode": "navigate"}
POSTS = [
    "https://www.youtube.com/shorts/aBcDef12345?feature=share",
    "https://tiktok.com/@channel/video/1234567890123?x=2",
    "https://instagram.com/creator/reels/Ex_001/?igsh=drop",
    "https://twitter.com/example/status/123/photo/2?s=123",
]


@pytest.fixture
def local(tmp_path, monkeypatch):
    monkeypatch.setenv("TPA_DATABASE", str(tmp_path / "local.sqlite"))
    monkeypatch.setenv("TPA_ARCHIVE_DIR", str(tmp_path / "archives"))
    monkeypatch.delenv("TPA_CONFIG", raising=False)
    for name in ("GOOGLE", "X"):
        monkeypatch.delenv(f"TPA_{name}_CLIENT_ID", raising=False)
        monkeypatch.delenv(f"TPA_{name}_CLIENT_SECRET", raising=False)
    return {"client": ("127.0.0.1", 3210), "base_url": BASE}


def test_inbox_clean_post_identity_and_no_publication(local):
    app = local_app()
    store = app.state.store
    with closing(store.connection), TestClient(app, **local) as client:
        assert client.get("/feed/revision").json() == {"revision": 0}
        for url in POSTS:
            assert client.post("/feed/inbox", json={"url": url}).json() == {"count": 1}
        revision = client.get("/feed/revision").json()["revision"]
        for url in [
            "https://youtu.be/aBcDef12345", POSTS[1].split("?")[0],
            "https://www.instagram.com/p/Ex_001/", "https://x.com/i/web/status/123",
        ]:
            assert client.post("/feed/inbox", json={"url": url}).json() == {"count": 0}
        for url in ["https://x.com/home", "https://www.instagram.com/direct/inbox/",
                    "https://not.youtube.com/watch?v=aBcDef12345", "http://x.com/i/status/123",
                    "https://x.com/i/status/123?access_token=drop"]:
            assert client.post("/feed/inbox", json={"url": url}).status_code == 422
        assert client.post("/feed/inbox", json={"url": POSTS[1]}, headers=NAVIGATION).status_code == 403
        assert client.get("/feed/revision").json()["revision"] == revision
        result = client.post("/feed/run", json={}).json()
        assert result["revision"] == revision
        assert {i["url"] for i in result["items"]} == {
            "https://www.youtube.com/watch?v=aBcDef12345",
            "https://www.tiktok.com/@channel/video/1234567890123",
            "https://www.instagram.com/reel/Ex_001/", "https://x.com/example/status/123",
        }
        assert store.list_shares() == []
        assert not client.get("/feed/accounts").json()["google"]["configured"]
        assert client.post("/feed/x", json={"use_api_credits": True}).status_code == 409


def test_large_import_reserves_sources_and_refresh_preserves_discovery():
    store = Store()
    with closing(store.connection):
        item = link_candidate(POSTS[0], "Original")
        store.add_to_feed([item])
        latest = replace(item, title="Edited", discovered_at=utcnow()+timedelta(days=1))
        store.add_to_feed([latest])
        store.add_to_feed([link_candidate(f"https://x.com/user/status/{i}") for i in range(510)])
        items = store.feed_candidates()
        assert len(items) == 500
        video, = [c for c in items if c.source == "youtube"]
        assert video.discovered_at == item.discovered_at
        assert video.title == "Edited"


def test_display_mixing_preserves_reference_and_seen_contract(local):
    app = local_app()
    store = app.state.store
    now = utcnow()
    urls = ["https://x.com/u/status/11", "https://x.com/u/status/12", *POSTS[:3]]
    with closing(store.connection), TestClient(app, **local) as client:
        store.add_to_feed([replace(link_candidate(url), discovered_at=now-timedelta(minutes=i))
                           for i, url in enumerate(urls)])
        result = client.post("/feed/run", json={}).json()
        items = result["items"]
        assert [c["source"] for c in items] == ["twitter","youtube","tiktok","instagram","twitter"]
        assert [c["reference_position"] for c in items] == [1, 3, 4, 5, 2]
        frozen = store.get_ranking_run(result["run_id"])
        assert [m.ranked.candidate.canonical_url for m in frozen.members] == urls
        assert client.post("/feed/seen", json={"candidate_id":items[1]["id"],
                                              "run_id":result["run_id"]}).is_success


def test_local_oauth_callback_and_explicit_timeline_read(local, monkeypatch):
    monkeypatch.setenv("TPA_X_CLIENT_ID", "test-client")
    monkeypatch.setenv("TPA_X_CLIENT_SECRET", "test-secret")
    timeline_reads = []

    def respond(request):
        assert request.url.host == "api.x.com"
        if request.url.path == "/2/oauth2/token":
            assert request.headers["authorization"].startswith("Basic ")
            assert b"code_verifier=" in request.content
            return httpx.Response(200, json={
                "access_token":"fixture-access", "refresh_token":"fixture-renew",
                "expires_in":7200, "scope":"users.read tweet.read offline.access",
            })
        assert request.headers["authorization"] == "Bearer fixture-access"
        if request.url.path == "/2/users/me":
            return httpx.Response(200, json={"data":{"id":"777"}})
        assert request.url.path == "/2/users/777/timelines/reverse_chronological"
        timeline_reads.append(request.url.params.get("since_id"))
        if len(timeline_reads) > 1:
            return httpx.Response(200, json={"meta":{"result_count":0}})
        return httpx.Response(200, json={
            "data":[{"id":"123", "author_id":"41", "text":"New science post",
                     "created_at":"2025-02-04T00:00:00Z"}],
            "includes":{"users":[{"id":"41", "username":"lab", "protected":False}]},
        })

    http = httpx.Client(transport=httpx.MockTransport(respond))
    app = local_app(oauth_http=http, feed_http=http)
    with closing(app.state.store.connection), TestClient(app, **local) as client:
        assert client.get("/connections/x/connect", headers=NAVIGATION).status_code == 403
        start = client.get("/connections/x/connect", follow_redirects=False)
        location = urlsplit(start.headers["location"])
        assert location.netloc == "x.com"
        params = parse_qs(location.query)
        assert params["code_challenge_method"] == ["S256"]
        callback = BASE + "/connections/x/callback"
        assert params["redirect_uri"] == [callback]
        grant = {"code":"mock-code", "state":params["state"][0]}
        assert client.get(callback, params=grant, headers={"sec-fetch-site":"cross-site"}).status_code == 403
        result = client.get(callback, params=grant, headers=NAVIGATION)
        assert result.status_code == 200 and "url=/app/" in result.text
        assert result.headers["referrer-policy"] == "no-referrer"
        assert client.get(callback, params=grant, headers=NAVIGATION).status_code == 400
        assert client.get("/feed/accounts").json()["x"] == {"configured":True, "connected":True}
        assert client.post("/feed/inbox", json={"url":POSTS[3]}).is_success
        assert client.post("/feed/refresh", json={}).is_success
        assert client.post("/feed/x", json={"use_api_credits":False}).status_code == 422
        assert not timeline_reads
        for count in (1, 0):
            assert client.post("/feed/x", json={"use_api_credits":True}).json() == {"count":count}
        assert timeline_reads == [None, "123"]
        item, = client.post("/feed/run", json={}).json()["items"]
        assert item["title"] == "New science post" and item["author"] == "@lab"
        assert client.post("/feed/inbox", json={"url":POSTS[3]}).json() == {"count":0}
        assert app.state.store.feed_candidates()[0].author == "@lab"
        dump = "\n".join(app.state.store.connection.iterdump())
        assert all(value not in dump for value in ["fixture-access", "fixture-renew", "test-secret",
                                                  "mock-code", grant["state"], "session://"])
    reopened = local_app()
    with closing(reopened.state.store.connection), TestClient(reopened, **local) as client:
        assert not client.get("/feed/accounts").json()["x"]["connected"]
        assert len(reopened.state.store.feed_candidates()) == 1


def test_hosted_oauth_rejects_local_redirects(tmp_path):
    settings = ApplicationSettings(
        str(tmp_path/"database.sqlite"), "owner", archive_dir=str(tmp_path/"archives"),
        x_client_id="id", x_client_secret="secret", x_redirect_uri=BASE + "/connections/x/callback",
    )
    with pytest.raises(ValueError, match="HTTPS"):
        create_private_app(settings, credentials=object())
