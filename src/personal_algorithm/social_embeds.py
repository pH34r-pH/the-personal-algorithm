"""Construct optional provider frames locally, without fetching pages or embedding HTML."""

from __future__ import annotations

import re
from urllib.parse import urlencode, urlsplit

from .sources.social import clean_url

_INSTAGRAM = "https://www.instagram.com"
_FACEBOOK = "https://www.facebook.com"
_TWITTER = "https://platform.twitter.com"
_REDDIT = "https://embed.reddit.com"
_BLUESKY = "https://embed.bsky.app"
POST_FRAME_ORIGINS = (_INSTAGRAM, _FACEBOOK, _TWITTER, _REDDIT, _BLUESKY)


def _facebook_embed(path: str) -> str | None:
    post = re.fullmatch(
        r"/([A-Za-z0-9][A-Za-z0-9.]{0,63})/posts/([0-9]{1,22}|pfbid[A-Za-z0-9]{1,128})/?",
        path,
    )
    video = re.fullmatch(
        r"/(?:[A-Za-z0-9][A-Za-z0-9.]{0,63}/videos|reel)/[0-9]{1,22}/?", path,
    )
    if not post and not video:
        return None
    plugin = "post" if post else "video"
    params = urlencode({"href": _FACEBOOK + path.rstrip("/"), "show_text": "true"})
    return f"{_FACEBOOK}/plugins/{plugin}.php?{params}"


def post_embed(url: str) -> str | None:
    """Return a click-to-load URL for direct permalinks only. Never forward query data."""
    try:
        parts = urlsplit(clean_url(url))
    except ValueError:
        return None
    host = parts.netloc.lower().removeprefix("www.")
    path = parts.path
    if host in ("instagram.com", "instagr.am"):
        match = re.fullmatch(
            r"/(?:(?!share/)[A-Za-z0-9_][A-Za-z0-9_.]{0,29}/)?(p|reels?)/([A-Za-z0-9_-]{1,32})/?",
            path,
        )
        if match:
            kind = "p" if match[1] == "p" else "reel"
            return f"{_INSTAGRAM}/{kind}/{match[2]}/embed/"
    elif host in ("facebook.com", "m.facebook.com", "fb.com"):
        return _facebook_embed(path)
    elif host in ("x.com", "twitter.com", "mobile.twitter.com", "mobile.x.com"):
        match = re.fullmatch(
            r"/(?:[A-Za-z0-9_]{1,15}|i/web)/status/([0-9]{1,20})(?:/(?:photo|video)/[1-4])?/?",
            path,
        )
        if match:
            return f"{_TWITTER}/embed/Tweet.html?id={match[1]}&dnt=true"
    elif host in ("reddit.com", "old.reddit.com", "new.reddit.com", "m.reddit.com"):
        match = re.fullmatch(
            r"/r/([A-Za-z0-9_]{1,32})/comments/([a-z0-9]{1,16})(?:/[^/]+)?/?", path,
        )
        if match:
            return f"{_REDDIT}/r/{match[1]}/comments/{match[2]}/?embed=true"
    elif host == "bsky.app":
        # Resolving a handle to the DID required by the embed would involve a lookup.
        match = re.fullmatch(
            r"/profile/(did:plc:[a-z2-7]{24}|did:web:(?:[a-z0-9][a-z0-9-]{0,62}\.)+[a-z]{2,63})"
            r"/post/([A-Za-z0-9_-]{1,512})/?", path,
        )
        if match:
            return f"{_BLUESKY}/embed/{match[1]}/app.bsky.feed.post/{match[2]}"
    return None
