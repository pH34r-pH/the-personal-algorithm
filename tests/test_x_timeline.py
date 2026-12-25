import json
import traceback
from datetime import UTC, datetime

import httpx
import pytest

from personal_algorithm.sources.rss import FeedError
from personal_algorithm.sources.social import link_candidate
from personal_algorithm.sources.x_timeline import fetch_timeline
from personal_algorithm.store import Store

TOKEN = "synthetic-token-for-tests"
AUTHOR = {"id": "33", "username": "test_science", "protected": False}
POST = {
    "id": "1234567890123456789",
    "author_id": "33",
    "created_at": "2026-01-02T03:04:05.000Z",
    "text": "  Winter sky\n#Science and #SCIENCE  ",
}


def _read(response):
    with httpx.Client(transport=httpx.MockTransport(lambda _: response)) as http:
        return fetch_timeline("99", TOKEN, http=http)


def test_one_authenticated_page_with_cursor_and_public_fields_only():
    requests = []

    def timeline(request):
        requests.append(request)
        assert request.method == "GET"
        assert str(request.url).split("?")[0] == (
            "https://api.x.com/2/users/99/timelines/reverse_chronological"
        )
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert dict(request.url.params) == {
            "max_results": "25", "since_id": "123", "expansions": "author_id",
            "post.fields": "created_at,withheld", "user.fields": "username,protected,withheld",
        }
        return httpx.Response(200, json={
            "data": [{**POST, "extra": TOKEN}, POST],
            "includes": {"users": [{**AUTHOR, "extra": TOKEN}]},
            "meta": {"next_token": TOKEN},
        })

    with httpx.Client(transport=httpx.MockTransport(timeline)) as http:
        item, = fetch_timeline("99", TOKEN, since_id="123", http=http)
    assert len(requests) == 1
    assert item.id == f"twitter:{POST['id']}" and item.source_id == POST["id"]
    assert item.source == "twitter" and item.content_type == "post"
    assert item.canonical_url == f"https://x.com/test_science/status/{POST['id']}"
    assert item.author == "@test_science"
    assert item.title == "Winter sky" and item.summary == "#Science and #SCIENCE"
    assert item.topics == ("science",)
    assert item.published_at == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    assert item.discovered_at.tzinfo == UTC
    assert item.provenance == {"adapter": "x_timeline"}
    assert TOKEN not in repr(item)


def test_a_shared_twitter_link_and_a_timeline_post_make_one_card(tmp_path):
    shared = link_candidate(f"https://twitter.com/i/status/{POST['id']}?s=20")
    timeline = _read(httpx.Response(200, json={"data": [POST], "includes": {"users": [AUTHOR]}}))
    store = Store(tmp_path / "feed.sqlite")
    try:
        store.add_to_feed([shared])
        store.add_to_feed(timeline)
        card, = store.feed_candidates()
        assert card.id == shared.id and card.author == "@test_science"
        assert card.discovered_at == shared.discovered_at
    finally:
        store.connection.close()


def test_missing_protection_flag_withheld_and_malformed_rows_are_skipped():
    authors = [
        AUTHOR, {**AUTHOR, "id": "2", "protected": True},
        {"id": "3", "username": "unknown"}, {**AUTHOR, "id": "4", "username": "../x"},
        {**AUTHOR, "id": "5", "withheld": {"country_codes": ["US"]}},
        {**AUTHOR, "id": "6", "protected": 0}, None,
    ]
    rows = [
        *({**POST, "id": str(n), "author_id": str(n)} for n in range(1, 7)),
        None, {**POST, "id": "../123"}, {**POST, "author_id": []},
        {**POST, "created_at": "2026-01-02"}, {**POST, "created_at": "invalid"},
        {**POST, "text": None}, {**POST, "text": "bad\ud800"}, {**POST, "text": "\x00"},
        {**POST, "withheld": {"country_codes": ["US"]}}, POST,
    ]
    item, = _read(httpx.Response(200, content=json.dumps({
        "data": rows, "includes": {"users": authors},
    })))
    assert item.source_id == POST["id"] and item.title == "Winter sky"


def test_page_size_is_also_bounded_locally():
    rows = [{**POST, "id": str(i)} for i in range(30, 0, -1)]
    result = _read(httpx.Response(200, json={"data": rows, "includes": {"users": [AUTHOR]}}))
    assert [it.source_id for it in result] == [str(i) for i in range(30, 5, -1)]


def test_conflicting_author_visibility_is_not_treated_as_public():
    users = [AUTHOR, {**AUTHOR, "protected": True}]
    for order in (users, users[::-1]):
        assert _read(httpx.Response(200, json={"data": [POST], "includes": {"users": order}})) == ()


def test_no_new_posts_with_or_without_explicit_empty_data():
    for payload in ({"meta": {"result_count": 0}}, {"data": []}):
        assert _read(httpx.Response(200, json=payload)) == ()


@pytest.mark.parametrize(("account", "token", "cursor"), [
    ("99/../other", TOKEN, None), ("1" * 20, TOKEN, None), ("99", TOKEN, "٣"),
    ("99", TOKEN, ""), ("99", "", None), ("99", "bad\nheader", None),
])
def test_invalid_input_never_makes_a_request(account, token, cursor):
    def unexpected(request):
        pytest.fail("unexpected network request")

    with httpx.Client(transport=httpx.MockTransport(unexpected)) as http, pytest.raises(FeedError):
        fetch_timeline(account, token, since_id=cursor, http=http)


@pytest.mark.parametrize(("status", "message"), [
    (302, "X"), (401, "authorization"), (402, "credits"), (403, "authorization"),
    (429, "rate limit"), (503, "X"), (200, "X"),
])
def test_safe_error_messages_and_no_redirects(status, message):
    def fail(request):
        assert request.url.host == "api.x.com"
        return httpx.Response(status, headers={"Location": "https://example.invalid"}, text=TOKEN)

    with (
        httpx.Client(transport=httpx.MockTransport(fail), follow_redirects=True) as http,
        pytest.raises(FeedError, match=message) as exc,
    ):
        fetch_timeline("99", TOKEN, http=http)
    assert TOKEN not in "".join(traceback.format_exception(exc.value))


def test_transport_errors_do_not_expose_request_details():
    def fail(request):
        raise httpx.ReadTimeout(request.headers["Authorization"])

    with httpx.Client(transport=httpx.MockTransport(fail)) as http, pytest.raises(FeedError) as exc:
        fetch_timeline("99", TOKEN, http=http)
    assert TOKEN not in "".join(traceback.format_exception(exc.value))


@pytest.mark.parametrize("payload", [
    None, [], {}, {"data": {}}, {"errors": [{"detail": TOKEN}]},
    {"data": [], "errors": [{"detail": TOKEN}]}, {"data": [POST]},
])
def test_malformed_or_error_response_is_not_a_successful_refresh(payload):
    with pytest.raises(FeedError, match="X"):
        _read(httpx.Response(200, content=json.dumps(payload)))


def test_bounds_stream_without_trusting_content_length():
    response = httpx.Response(200, content=b" " * (1024 * 1024) + b'{"data":[]}')
    with pytest.raises(FeedError, match="size"):
        _read(response)
