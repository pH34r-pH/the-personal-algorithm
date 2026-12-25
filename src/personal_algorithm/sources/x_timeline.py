"""Read one page of public posts from the owner's authorized X following timeline."""

from __future__ import annotations

import json
import re
from datetime import datetime

import httpx

from ..models import Candidate, utcnow
from .rss import FeedError

_MAX_RESULTS = 25
_MAX_BYTES = 1024 * 1024
_MAX_TITLE = 120
_MAX_SUMMARY = 2000
_USERNAME = re.compile(r"[A-Za-z0-9_]{1,15}")
_UNSAFE_TEXT = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff]")


def _valid_id(value: object) -> bool:
    return isinstance(value, str) and re.fullmatch(r"[0-9]{1,19}", value) is not None


def _public_authors(users: list) -> dict[str, str]:
    # A user-context token can read protected accounts. Only import posts for
    # which the expanded author explicitly confirms public visibility.
    authors = {}
    seen = set()
    for user in users:
        if not isinstance(user, dict) or not _valid_id(user.get("id")):
            continue
        user_id = user["id"]
        if user_id in seen:
            # An ambiguous expansion must never override a protected record.
            authors.pop(user_id, None)
            continue
        seen.add(user_id)
        handle = user.get("username")
        if (user.get("protected") is False and user.get("withheld") is None
                and isinstance(handle, str) and _USERNAME.fullmatch(handle)):
            authors[user_id] = handle
    return authors


def _parse_post(post: object, authors: dict[str, str], now: datetime) -> tuple[str, Candidate] | None:
    if not isinstance(post, dict) or post.get("withheld") is not None:
        return None
    post_id, author_id = post.get("id"), post.get("author_id")
    if not _valid_id(post_id) or not _valid_id(author_id) or author_id not in authors:
        return None
    body = post.get("text")
    if not isinstance(body, str) or _UNSAFE_TEXT.search(body):
        return None
    body = body.strip()[:_MAX_TITLE + _MAX_SUMMARY]
    if not body:
        return None
    try:
        posted = datetime.fromisoformat(post.get("created_at"))
    except (TypeError, ValueError):
        return None
    if posted.tzinfo is None:
        return None
    username = authors[author_id]
    title = body.splitlines()[0]
    if len(title) > _MAX_TITLE:
        title = title[:_MAX_TITLE].rsplit(" ", 1)[0]
    return post_id, Candidate(
        id=f"twitter:{post_id}", source="twitter", source_id=post_id,
        canonical_url=f"https://x.com/{username}/status/{post_id}",
        content_type="post", author=f"@{username}", title=title,
        summary=body[len(title):].strip()[:_MAX_SUMMARY] or None,
        topics=tuple(dict.fromkeys(re.findall(r"(?<!\w)#([\w-]+)", body.lower()))),
        published_at=posted, discovered_at=now, provenance={"adapter": "x_timeline"},
    )


def _candidates(payload: object) -> tuple[Candidate, ...]:
    if not isinstance(payload, dict):
        raise FeedError("Invalid X timeline response")
    posts = payload.get("data")
    meta = payload.get("meta")
    if not posts and payload.get("errors"):
        raise FeedError("X could not return timeline posts")
    if "data" not in payload and isinstance(meta, dict) and meta.get("result_count") == 0:
        return ()
    if not isinstance(posts, list):
        raise FeedError("Invalid X timeline posts")
    if not posts:
        return ()
    includes = payload.get("includes")
    if not isinstance(includes, dict) or not isinstance(includes.get("users"), list):
        raise FeedError("Missing X timeline authors")
    authors = _public_authors(includes["users"])
    now = utcnow()
    items = {}
    for post in posts[:_MAX_RESULTS]:
        parsed = _parse_post(post, authors, now)
        if parsed and parsed[0] not in items:
            items[parsed[0]] = parsed[1]
    return tuple(items.values())


def _validate_timeline_args(account_id: str, access_token: str, since_id: str | None) -> None:
    if not _valid_id(account_id) or (since_id is not None and not _valid_id(since_id)):
        raise FeedError("Invalid X account or post ID")
    if not isinstance(access_token, str) or not re.fullmatch(r"[!-~]+", access_token):
        raise FeedError("Invalid X authorization")


def fetch_timeline(
    account_id: str, access_token: str, *, since_id: str | None = None,
    http: httpx.Client | None = None,
) -> tuple[Candidate, ...]:
    """Fetch the latest page only. Each request may consume X API credits."""
    _validate_timeline_args(account_id, access_token, since_id)
    url = f"https://api.x.com/2/users/{account_id}/timelines/reverse_chronological"
    # Endpoint-specific field names follow https://docs.x.com/x-api/users/get-timeline
    params = {
        "max_results": str(_MAX_RESULTS), "expansions": "author_id",
        "post.fields": "created_at,withheld", "user.fields": "username,protected,withheld",
    }
    if since_id is not None:
        params["since_id"] = since_id
    try:
        with (http or httpx).stream(
            "GET", url, params=params, timeout=12, follow_redirects=False,
            headers={"Authorization": f"Bearer {access_token}"},
        ) as response:
            if response.status_code in (401, 403):
                raise FeedError("X authorization failed. Reconnect the account and check access.")
            if response.status_code == 402:
                raise FeedError("Check your X API credits before refreshing.")
            if response.status_code == 429:
                raise FeedError("X rate limit reached. Try again later.")
            if response.status_code != 200:
                raise FeedError("Could not load the X timeline")
            content = bytearray()
            for chunk in response.iter_bytes():
                if len(content) + len(chunk) > _MAX_BYTES:
                    raise FeedError("X timeline exceeds size limit")
                content.extend(chunk)
        payload = json.loads(content)
    except FeedError:
        raise
    except (httpx.HTTPError, ValueError, RecursionError):
        # Provider errors and transport exceptions can contain request credentials.
        raise FeedError("Could not load the X timeline") from None
    return _candidates(payload)
