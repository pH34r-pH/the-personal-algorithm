from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from personal_algorithm.ingest import ingest_ranking_run
from personal_algorithm.models import Policy
from personal_algorithm.source_config import ArxivSource, RssSource, acquire, social_source
from personal_algorithm.sources.rss import FeedError
from personal_algorithm.store import Store

FIXTURES = Path(__file__).parent / "fixtures"
CHANNEL = "UC" + "a" * 22
YOUTUBE = social_source("youtube", CHANNEL, 1)
BLUESKY = social_source("bluesky", "author.example")


def _public_request(request: httpx.Request):
    assert "Authorization" not in request.headers
    assert request.method == "GET" and request.url.scheme == "https"
    if request.url.host == "www.youtube.com":
        assert request.url.path == "/feeds/videos.xml"
        assert dict(request.url.params) == {"channel_id": CHANNEL}
        return httpx.Response(200, content=(FIXTURES / "sample-youtube.xml").read_bytes())
    if request.url.host == "example.invalid":
        return httpx.Response(200, content=(FIXTURES / "sample-rss.xml").read_bytes())
    if request.url.host == "export.arxiv.org":
        return httpx.Response(200, content=(FIXTURES / "sample-arxiv.xml").read_bytes())
    assert request.url.host == "public.api.bsky.app"
    assert request.url.path == "/xrpc/app.bsky.feed.getAuthorFeed"
    assert dict(request.url.params) == {
        "actor": "author.example", "filter": "posts_no_replies", "limit": "25",
    }
    post = {
        "uri": "at://did:plc:example/app.bsky.feed.post/abc123",
        "author": {"did": "did:plc:example", "handle": "author.example"},
        "record": {"text": "The night sky\n#Stars", "createdAt": "2026-01-02T01:00:00+01:00"},
        "embed": {"images": [{"thumb": "https://cdn.bsky.app/img/example"}]},
    }
    return httpx.Response(200, json={"feed": [
        {"post": {}},
        {"post": {**post, "uri": "at://did:plc:other/app.bsky.feed.post/bad"}},
        {"post": post},
        {"post": post},
    ]})


def test_public_feeds_use_native_ids_and_fixed_destinations():
    with httpx.Client(transport=httpx.MockTransport(_public_request)) as http:
        video, = acquire(YOUTUBE, http=http)
        post, = acquire(BLUESKY, http=http)
    assert video.id == "youtube:ABC12345-_6"
    assert video.canonical_url == "https://www.youtube.com/watch?v=ABC12345-_6"
    assert video.content_type == "video"
    assert video.author == "Sample astronomer"
    assert video.summary == "Learn to see the stars."
    assert video.provenance["channel_id"] == CHANNEL
    assert video.metadata["thumbnail_url"] == "https://i.ytimg.com/vi/ABC12345-_6/hqdefault.jpg"
    assert post.id == "bluesky:did:plc:example:abc123"
    assert post.canonical_url == "https://bsky.app/profile/did:plc:example/post/abc123"
    assert post.author == "@author.example"
    assert post.title == "The night sky" and post.summary == "#Stars"
    assert post.topics == ("stars",)
    assert post.published_at == datetime(2026, 1, 2, tzinfo=UTC)
    assert post.provenance["handle"] == "author.example"
    assert post.metadata == {"thumbnail_url": "https://cdn.bsky.app/img/example"}


def test_video_post_uses_a_text_fallback_and_ignores_offsite_media():
    def video(_request):
        return httpx.Response(200, json={"feed": [{"post": {
            "uri": "at://did:plc:example/app.bsky.feed.post/video",
            "author": {"did": "did:plc:example", "handle": "author.example"},
            "record": {"text": "", "createdAt": "2026-01-02T00:00:00Z"},
            "embed": {"playlist": "https://example.invalid/video",
                      "thumbnail": "https://cdn.bsky.app.example.invalid/img/example"},
        }}]})

    with httpx.Client(transport=httpx.MockTransport(video)) as http:
        post, = acquire(BLUESKY, http=http)
    assert post.title == "Video by @author.example"
    assert post.content_type == "video"
    assert not post.metadata


def test_mixed_ingestion_uses_the_owner_policy(tmp_path):
    store = Store(tmp_path / "feed.sqlite")
    sources = [YOUTUBE, BLUESKY, RssSource("https://example.invalid/feed"), ArxivSource("stars")]
    policy = Policy("test", {"source_affinity": 1}, source_affinity={"bluesky": 1})
    try:
        with httpx.Client(transport=httpx.MockTransport(_public_request)) as http:
            run = ingest_ranking_run(
                sources, policy=policy, store=store, fetcher=lambda src: acquire(src, http=http),
            )
        ranked = [member.ranked.candidate.source for member in run.members]
        assert ranked[0] == "bluesky"
        assert set(ranked) == {"youtube", "bluesky", "arxiv", "rss"}
    finally:
        store.connection.close()


@pytest.mark.parametrize("source", [YOUTUBE, BLUESKY])
@pytest.mark.parametrize("status", [200, 302, 429])
def test_public_feed_rejects_invalid_payload_and_never_follows_redirects(source, status):
    def failure(request):
        assert request.url.host != "example.invalid"
        return httpx.Response(
            status, headers={"Location": "https://example.invalid"}, text="unexpected payload",
        )

    with (
        httpx.Client(transport=httpx.MockTransport(failure), follow_redirects=True) as http,
        pytest.raises(FeedError, match=source.kind),
    ):
        acquire(source, http=http)
