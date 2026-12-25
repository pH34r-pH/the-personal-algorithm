"""Public post frames use known providers and only the fields needed for playback."""

from urllib.parse import parse_qs, urlsplit

import pytest

from personal_algorithm.social_embeds import POST_FRAME_ORIGINS, post_embed

DID = "did:plc:" + "a" * 24


@pytest.mark.parametrize(("permalink", "frame"), [
    ("www.instagram.com/p/A-B_c/", "www.instagram.com/p/A-B_c/embed/"),
    ("instagram.com/artist/reel/abc", "www.instagram.com/reel/abc/embed/"),
    ("instagr.am/reels/abc/", "www.instagram.com/reel/abc/embed/"),
    ("mobile.twitter.com/writer/status/123/photo/1",
     "platform.twitter.com/embed/Tweet.html?id=123&dnt=true"),
    ("x.com/i/status/123", "platform.twitter.com/embed/Tweet.html?id=123&dnt=true"),
    ("x.com/i/web/status/123", "platform.twitter.com/embed/Tweet.html?id=123&dnt=true"),
    ("old.reddit.com/r/demo/comments/a1/bats/", "embed.reddit.com/r/demo/comments/a1/?embed=true"),
    ("www.reddit.com/r/demo/comments/a1", "embed.reddit.com/r/demo/comments/a1/?embed=true"),
    (f"bsky.app/profile/{DID}/post/abc", f"embed.bsky.app/embed/{DID}/app.bsky.feed.post/abc"),
])
def test_only_an_identifier_from_the_permalink_reaches_the_provider(permalink, frame):
    actual = post_embed(f"https://{permalink}?ref=private&other=sensitive#local")
    assert actual == f"https://{frame}"
    assert f"https://{urlsplit(actual).netloc}" in POST_FRAME_ORIGINS


@pytest.mark.parametrize(("path", "plugin"), [
    ("artist/posts/123", "post"),
    ("artist/posts/pfbidABC12", "post"),
    ("123/videos/456", "video"),
    ("reel/456", "video"),
])
def test_facebook_plugin_receives_a_clean_canonical_url(path, plugin):
    frame = post_embed(f"https://m.facebook.com/{path}/?href=https://example.invalid/#private")
    assert frame.startswith(f"https://www.facebook.com/plugins/{plugin}.php?")
    assert "https://www.facebook.com" in POST_FRAME_ORIGINS
    assert parse_qs(urlsplit(frame).query) == {
        "href": [f"https://www.facebook.com/{path}"], "show_text": ["true"],
    }


@pytest.mark.parametrize("url", [
    "https://instagram.com.example.invalid/p/abc",
    "https://instagram.com/p/abc%2fdef/",
    "https://instagram.com/stories/abc",
    "https://instagram.com/share/reel/abc",
    "https://www.facebook.com/../posts/123",
    "https://www.facebook.com/share/r/123",
    "https://www.facebook.com/watch/?v=123",
    "https://user@x.com/i/status/42",
    "https://x.com:8000/i/status/42",
    "https://unexpected.x.com/i/status/42",
    "https://x.com/i/status/1%26dnt=false",
    "https://x.com/i/status/١",
    "https://x.com/i/status/1\n2",
    "https://reddit.com/r/demo/comments/a1/title/comment",
    "https://www.reddit.com/r/demo/s/shortcut",
    "https://bsky.app/profile/handle.example/post/abc",
    "https://bsky.app/profile/did:web:../post/abc",
    f"https://bsky.app/profile/{DID}/post/../",
    "javascript://x.com/i/status/1",
])
def test_unsupported_or_invalid_urls_keep_the_link_fallback(url):
    assert post_embed(url) is None
