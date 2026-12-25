import json

import pytest

from personal_algorithm.sources.social import (
    clean_url,
    import_links,
    link_candidate,
    platform,
    youtube_video_id,
)

VIDEO = "aBcDef123_-"
POST = "https://bsky.app/profile/did:plc:example/post/abc123"


@pytest.mark.parametrize("url", [
    "data:text/html,Hello", "javascript:alert(1)", "example.org", "//example.org",
    "https:///example.org", "https://user:pass@example.org/", "https://@example.org",
    "https://host:90000/", "http://[::1]foo/", "https://invalid..org/", "http://#example.org",
    "https://exa mple.org/", "https://www.youtube.com\\@example.org/", "https://ex\nample.org/",
    "https://example.org/#access_token=secret", "http://example.org/?refresh_token=secret",
    "https://example.org/" + "z" * 4096,
])
def test_rejects_invalid_or_credential_bearing_urls(url):
    with pytest.raises(ValueError):
        clean_url(url)


def test_url_and_candidate_identity():
    url = "https://example.org/item?a=1&b=2#text"
    assert clean_url(f" {url} ") == url
    assert clean_url("http://[::1]:3000/") == "http://[::1]:3000/"
    assert platform("https://youtu.be.example.org/") == "web"
    assert platform("https://notinstagram.com/") == "web"
    assert platform("https://m.FB.watch/foo") == "facebook"
    assert platform("https://mobile.twitter.com") == "twitter"
    candidate = link_candidate(url, " My title ", " My summary ")
    assert candidate.title == "My title" and candidate.summary == "My summary"
    assert candidate.id == link_candidate(url).id != link_candidate(url + "2").id
    assert candidate.discovered_at.utcoffset() is not None


def test_text_and_csv_match_public_channel_identity():
    rows = import_links(
        f"https://youtu.be/{VIDEO}\n\nhttps://www.youtube.com/watch?v={VIDEO}&t=60\n{POST}"
    )
    assert [row.id for row in rows] == [f"youtube:{VIDEO}", "bluesky:did:plc:example:abc123"]
    assert rows[0].content_type == "video"
    assert import_links(f"Video ID,Time Added\n{VIDEO},2025-01-01")[0].id == rows[0].id
    reddit = import_links("\ufeffid,permalink\na1,/r/test/comments/a1/example/")[0]
    assert reddit.canonical_url == "https://www.reddit.com/r/test/comments/a1/example/"
    assert reddit.source == "reddit"
    other = import_links('url,title,summary\nhttps://example.org/,"Book, 2",Review')[0]
    assert other.title == "Book, 2" and other.summary == "Review"


def test_only_recognizes_known_youtube_video_paths():
    assert youtube_video_id(f"https://m.youtube.com/shorts/{VIDEO}?t=30") == VIDEO
    assert youtube_video_id(f"https://www.youtube-nocookie.com/embed/{VIDEO}") == VIDEO
    assert youtube_video_id(f"https://example.org/watch?v={VIDEO}") is None
    assert youtube_video_id(f"https://youtube.com/redirect?v={VIDEO}") is None
    assert youtube_video_id("https://youtu.be/invalid") is None


def test_json_read_only_selected_fields_and_saved_collections():
    data = {
        "Activity": {
            "Like List": {"ItemFavoriteList": [{"link": "https://www.tiktok.com/@a/video/1"}]},
            "Favorite Videos": {"FavoriteVideoList": [{"Link": "https://vm.tiktok.com/item"}]},
            "Watch History": [{"Link": "https://private.example"}],
        },
        "saved_saved_media": [
            {"string_map_data": {"Saved on": {"href": "https://www.instagram.com/reel/a/"}}},
        ],
        "likes_media_likes": [
            {"string_list_data": [{"href": "https://instagram.com/p/abc/"}]},
        ],
        "saved_items_v2": [
            {"attachments": [{"data": [{"external_context": {"url": "https://fb.watch/a"}}]}]},
        ],
        "messages": [{"url": "https://private.example"}],
    }
    rows = import_links(json.dumps(data))
    assert sorted(row.source for row in rows) == [
        "facebook", "instagram", "instagram", "tiktok", "tiktok",
    ]
    assert "private.example" not in str(rows)


def test_json_posts_and_x_archive_wrapper():
    uri = "at://did:plc:example/app.bsky.feed.post/abc123"
    rows = import_links(json.dumps([
        {"$type": "app.bsky.feed.like", "subject": {"uri": uri}},
        {"url": "https://facebook.com/posts/1", "title": "Flowers"},
        "https://redd.it/a1",
    ]))
    assert rows[0].canonical_url == POST
    assert rows[1].title == "Flowers"
    assert rows[2].source == "reddit"
    x = import_links('window.YTD.like.part0 = [{"like":{"tweetId":"123","fullText":"Title"}}];')
    assert x[0].source == "twitter" and x[0].title == "Title"
    assert x[0].canonical_url.endswith("/status/123")


@pytest.mark.parametrize("text", [
    "", "{", "[null]", '[{"url":false}]', '{"messages":[{"url":"https://private.example"}]}',
    "window.YTD.like.part0 = []; doSomething()", "url,title\nhttps://example.org/",
    "url,URL\nhttps://example.org/,https://other.example.org",
    "https://example.org/\njavascript:alert(1)",
    '[{"url":"https://example.org/", "title":"\\ud800"}]',
])
def test_invalid_input_fails_the_batch_without_echoing_sensitive_data(text):
    with pytest.raises(ValueError) as error:
        import_links(text)
    assert "private.example" not in str(error.value)


def test_enforces_record_limit():
    text = "\n".join(f"https://example.org/{i}" for i in range(500))
    assert len(import_links(text)) == 500
    with pytest.raises(ValueError, match="500"):
        import_links(text + "\nhttps://example.org/more")
    with pytest.raises(ValueError, match="2 MiB"):
        import_links("é" * (1024 * 1024 + 1))
