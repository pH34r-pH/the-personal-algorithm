import pytest

from personal_algorithm.serialization import ValidationError
from personal_algorithm.source_config import (
    ArxivSource,
    RssSource,
    SocialSource,
    social_source,
    source_from_dict,
)


def test_typed_rss_source():
    source = source_from_dict({"type": "rss", "url": "https://example.invalid/feed.xml"})
    assert source == RssSource(url="https://example.invalid/feed.xml")


def test_typed_arxiv_source():
    source = source_from_dict(
        {"type": "arxiv", "query": "cat:cs.IR", "max_results": 40}
    )
    assert source == ArxivSource(query="cat:cs.IR", max_results=40)


def test_public_feed_identifiers_use_the_same_normalization_for_ui_and_config():
    source = source_from_dict({"type": "bluesky", "handle": " @A.Bsky.Social ", "max_results": 2})
    assert source == SocialSource("bluesky", "a.bsky.social", 2)
    channel = "UC" + "_" * 22
    assert source_from_dict({"type": "youtube", "channel_id": channel}) == social_source(
        "youtube", channel,
    )
    with pytest.raises(ValidationError):
        social_source("rss", "https://example.invalid/feed.xml")


@pytest.mark.parametrize(
    "payload",
    [
        {"type": "rss", "url": "file:///tmp/feed"},
        {"type": "arxiv", "query": ""},
        {"type": "arxiv", "query": "all:test", "max_results": 101},
        {"type": "youtube", "channel_id": "UC" + "a" * 21 + "/"},
        {"type": "youtube", "channel_id": "short"},
        {"type": "bluesky", "handle": "https://example.invalid"},
        {"type": "bluesky", "handle": "example..invalid"},
        {"type": "bluesky", "handle": "example.invalid?limit=200"},
        {"type": "bluesky", "handle": "a.b", "max_results": True},
        {"type": "bluesky", "handle": "a.b", "max_results": 101},
        {"type": "bluesky"},
        {"type": "unknown"},
    ],
)
def test_invalid_typed_sources(payload):
    with pytest.raises(ValidationError):
        source_from_dict(payload)
