"""Recent public uploads and posts, with no account credentials or media copies."""

from __future__ import annotations

import json
import re
from dataclasses import replace
from datetime import UTC, datetime

import httpx

from ..models import Candidate
from .rss import FeedError, parse_feed

_YOUTUBE = "https://www.youtube.com/feeds/videos.xml"
_BLUESKY = "https://public.api.bsky.app/xrpc/app.bsky.feed.getAuthorFeed"
_POST_URI = re.compile(
    r"at://(did:(?:plc|web):[A-Za-z0-9.:-]+)/app\.bsky\.feed\.post/([A-Za-z0-9_-]{1,512})"
)
_MAX_BYTES = 4 * 1024 * 1024


def _youtube(content: bytes, channel: str, now: datetime):
    url = f"{_YOUTUBE}?channel_id={channel}"
    for item in parse_feed(content, feed_url=url, discovered_at=now):
        match = re.fullmatch(r"yt:video:([A-Za-z0-9_-]{11})", item.source_id)
        if not match:
            continue
        video_id = match[1]
        yield replace(
            item,
            id=f"youtube:{video_id}",
            source="youtube",
            source_id=video_id,
            canonical_url=f"https://www.youtube.com/watch?v={video_id}",
            content_type="video",
            metadata={
                "video_id": video_id,
                "thumbnail_url": f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
            },
            provenance={**item.provenance, "adapter": "youtube", "channel_id": channel},
        )


def _preview(embed: dict) -> tuple[str, dict]:
    media = embed.get("media", embed)
    if media.get("images"):
        kind, thumb = "image", media["images"][0].get("thumb")
    elif media.get("playlist"):
        kind, thumb = "video", media.get("thumbnail")
    else:
        kind, thumb = "post", media.get("external", {}).get("thumb")
    if isinstance(thumb, str) and thumb.startswith("https://cdn.bsky.app/img/"):
        return kind, {"thumbnail_url": thumb}
    return kind, {}


def _bluesky(content: bytes, handle: str, now: datetime):
    data = json.loads(content)
    if not isinstance(data, dict) or not isinstance(data.get("feed"), list):
        raise FeedError("invalid Bluesky feed")
    for entry in data["feed"]:
        try:
            post = entry["post"]
            match = _POST_URI.fullmatch(post["uri"])
            if not match or post["author"]["did"] != match[1]:
                continue
            did, key = match.groups()
            author = post["author"]["handle"]
            body = post["record"]["text"].strip()
            posted = datetime.fromisoformat(post["record"]["createdAt"])
            if not isinstance(author, str) or not author or posted.tzinfo is None:
                continue
            kind, metadata = _preview(post.get("embed", {}))
            # JSON can encode isolated surrogate code points that SQLite cannot store.
            (author + body + metadata.get("thumbnail_url", "")).encode()
        except (KeyError, IndexError, AttributeError, TypeError, ValueError):
            # A single unavailable or malformed post must not hide the rest.
            continue
        source_id = f"{did}:{key}"
        title = body.splitlines()[0] if body else f"{kind.capitalize()} by @{author}"
        if len(title) > 120:
            title = title[:120].rsplit(" ", 1)[0]
        yield Candidate(
            id=f"bluesky:{source_id}",
            source="bluesky",
            source_id=source_id,
            canonical_url=f"https://bsky.app/profile/{did}/post/{key}",
            title=title,
            summary=body[len(title):].strip() or None,
            author=f"@{author}",
            published_at=posted,
            discovered_at=now,
            content_type=kind,
            topics=tuple(dict.fromkeys(re.findall(r"(?<!\w)#([\w-]+)", body.lower()))),
            metadata=metadata,
            provenance={"adapter": "bluesky", "handle": handle, "uri": post["uri"]},
        )


def fetch_public_feed(
    kind: str, identifier: str, max_results: int, *, http: httpx.Client | None = None,
) -> tuple[Candidate, ...]:
    if kind == "youtube":
        url, params, parse = _YOUTUBE, {"channel_id": identifier}, _youtube
    elif kind == "bluesky":
        url, parse = _BLUESKY, _bluesky
        params = {"actor": identifier, "filter": "posts_no_replies", "limit": max_results}
    else:
        raise FeedError("unsupported public feed")
    try:
        with (http or httpx).stream(
            "GET", url, params=params, timeout=12, follow_redirects=False,
            headers={"User-Agent": "ThePersonalAlgorithm/0.1 (+self-hosted feed reader)"},
        ) as response:
            response.raise_for_status()
            content = bytearray()
            for chunk in response.iter_bytes():
                if len(content) + len(chunk) > _MAX_BYTES:
                    raise FeedError("public feed exceeds size limit")
                content.extend(chunk)
        items = parse(bytes(content), identifier, datetime.now(UTC))
        return tuple({item.id: item for item in items}.values())[:max_results]
    except (httpx.HTTPError, ValueError, RecursionError) as exc:
        raise FeedError(f"could not load {kind} feed") from exc
