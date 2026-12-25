"""Composed private feed tests, using synthetic links and in-process providers."""

from contextlib import closing
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from personal_algorithm.application import ApplicationSettings, create_private_app
from personal_algorithm.local import local_app
from personal_algorithm.models import PersonalEvent
from personal_algorithm.sources.social import link_candidate

OWNER = {"x-ms-client-principal-id": "owner", "content-type": "application/json"}
CHANNEL = "UC" + "a" * 22
URLS = [
    "https://youtu.be/ABC12345-_6",
    "https://www.tiktok.com/@example/video/123456789012345678",
    "https://www.instagram.com/p/sample/",
    "https://www.facebook.com/example/posts/123",
    "https://www.reddit.com/r/example/comments/abc/",
    "https://twitter.com/example/status/123",
    "https://bsky.app/profile/did:plc:other/post/example",
]


@pytest.fixture
def settings(tmp_path):
    return ApplicationSettings(str(tmp_path / "feed.sqlite"), "owner",
                               archive_dir=str(tmp_path / "archives"))


def _http(request):
    assert "authorization" not in request.headers
    assert "x-ms-client-principal-id" not in request.headers
    if request.url.host == "www.youtube.com":
        assert request.url.params["channel_id"] == CHANNEL
        fixture = Path(__file__).parent / "fixtures" / "sample-youtube.xml"
        return httpx.Response(200, content=fixture.read_bytes())
    assert request.url.host == "public.api.bsky.app"
    return httpx.Response(503)


def _client(settings):
    http = httpx.Client(transport=httpx.MockTransport(_http))
    return TestClient(create_private_app(settings, feed_http=http), headers=OWNER)


def test_all_platforms_rank_explain_record_feedback_and_reopen(settings):
    client = _client(settings)
    store = client.app.state.store
    with closing(store.connection), client:
        home = client.get("/app/")
        assert home.status_code == 200 and 'id="deck"' in home.text
        assert home.headers["cache-control"] == "no-store"
        assert client.get("/app/library").status_code == 200
        assert client.post("/feed/run").json()["items"] == []
        batch = {"text": "\n".join(URLS + [URLS[0]])}
        assert client.post("/feed/import", json=batch).json() == {"count": 7}
        first = client.post("/feed/run").json()
        assert {item["source"] for item in first["items"]} == {
            "youtube", "tiktok", "instagram", "facebook", "reddit", "twitter", "bluesky",
        }
        assert client.put("/feed/affinity", json={"youtube": 1, "twitter": -1}).is_success
        result = client.post("/feed/run").json()
        assert result["editable"] and result["run_id"] != first["run_id"]
        video = result["items"][0]
        assert video["url"] == URLS[0] and "youtube-nocookie.com" in video["player"]
        assert result["items"][-1]["source"] == "twitter"
        assert "tiktok.com/player/" in next(i for i in result["items"] if i["source"] == "tiktok")["player"]
        actual = store.get_ranking_run(result["run_id"])
        assert video["explanation"]["final_score"] == actual.members[0].ranked.score
        assert store.connection.execute("SELECT count(*) FROM impressions").fetchone()[0] == 0
        seen = {"run_id": result["run_id"], "candidate_id": video["id"]}
        assert client.post("/feed/seen", json={**seen, "run_id": "unknown"}).status_code == 409
        impression = client.post("/feed/seen", json=seen).json()["id"]
        feedback = {"impression_id": impression, "kind": "saved"}
        invalid = {**feedback, "candidate_id": result["items"][1]["id"]}
        assert client.post("/feed/feedback", json=invalid).status_code == 409
        for kind in ("saved", "more_like_this", "less_like_this"):
            event = {**feedback, "candidate_id": video["id"], "kind": kind}
            assert client.post("/feed/feedback", json=event).is_success
        assert store.connection.execute("SELECT count(*) FROM interaction_impressions").fetchone()[0] == 3
        assert not store.list_shares()
    reopened = _client(settings)
    with closing(reopened.app.state.store.connection), reopened:
        saved, = reopened.post("/feed/run?saved=true").json()["items"]
        assert saved["id"] == video["id"]
        assert reopened.post("/feed/run").json()["policy"] == result["policy"]


def test_failed_batch_is_atomic_and_private_history_is_not_ingested(settings):
    client = _client(settings)
    store = client.app.state.store
    with closing(store.connection), client:
        store.put_personal_event(PersonalEvent("p", "google", "activity_snapshot",
                                              canonical_url=URLS[1]))
        unsafe = replace(link_candidate(URLS[0]), canonical_url="javascript:alert(1)")
        store.put_candidate(unsafe)
        batch = {"text": URLS[2] + "\nfile:///private"}
        assert client.post("/feed/import", json=batch).status_code == 422
        assert client.post("/feed/run").json()["items"] == []
        assert client.put("/feed/affinity", json={"reddit": -3}).status_code == 422
        assert client.post("/feed/link", json={"url": "javascript:alert(1)"}).status_code == 422
        assert client.post("/feed/link", json={"url": URLS[1]},
                           headers={"sec-fetch-site": "cross-site"}).status_code == 403


def test_follow_refresh_remove_and_configured_policy(settings, tmp_path):
    config = tmp_path / "config.json"
    config.write_text("""{"sources":[{"type":"bluesky","handle":"unavailable.example"}],
      "policy":{"version":"custom","weights":{"source_affinity":1},
      "source_affinity":{"youtube":0.8}}}""")
    settings = replace(settings, feed_config=str(config))
    client = _client(settings)
    youtube = {"kind": "youtube", "identifier": CHANNEL, "channel": "science"}
    with closing(client.app.state.store.connection), client:
        assert client.post("/feed/sources", json={"kind":"rss", "identifier":URLS[0]}).status_code == 422
        assert client.post("/feed/sources", json={"kind":"bluesky", "identifier":"bad.example"}).status_code == 502
        assert client.post("/feed/sources", json=youtube).json()["count"] == 2
        assert client.get("/feed/sources").json() == {"following":[youtube], "configured":1}
        assert client.put("/feed/affinity", json={"youtube": -1}).status_code == 409
    client = _client(settings)
    with closing(client.app.state.store.connection), client:
        assert client.post("/feed/refresh").json() == {"count": 2, "failed": ["unavailable.example"]}
        result = client.post("/feed/run").json()
        assert not result["editable"] and result["policy"]["version"] == "custom"
        assert len(result["items"]) == 2
        video = result["items"][0]
        assert "science" in video["channels"]
        assert video["explanation"]["final_score"] == 0.8
        assert client.request("DELETE", "/feed/sources", json=youtube).is_success
        assert client.get("/feed/sources").json()["following"] == []
        assert client.post("/feed/run").json()["items"][0]["id"] == video["id"]


def test_local_app_does_not_accept_remote_or_cross_site_requests(settings, monkeypatch):
    monkeypatch.delenv("TPA_CONFIG", raising=False)
    monkeypatch.setenv("TPA_DATABASE", settings.database)
    monkeypatch.setenv("TPA_ARCHIVE_DIR", settings.archive_dir)
    app = local_app()
    base = "http://127.0.0.1:8000"
    with closing(app.state.store.connection), TestClient(
        app, base_url=base, client=("127.0.0.1", 1234)
    ) as client:
        assert client.get("/app/").status_code == 200
        assert client.get("/app/", headers={"host": "remote.invalid:8000"}).status_code == 403
        assert client.post("/shares", json={"url": URLS[2]},
                           headers={"origin": "https://other.example"}).status_code == 403
        assert client.get("/shares").json()["shares"] == []
        with TestClient(app, base_url=base, client=("192.0.2.1", 1234)) as remote:
            assert remote.get("/app/", headers=OWNER).status_code == 403
