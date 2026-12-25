"""Typed source configuration and acquisition dispatch."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import httpx

from .models import Candidate
from .serialization import ValidationError
from .sources.arxiv import fetch_arxiv
from .sources.public_feeds import fetch_public_feed
from .sources.rss import fetch_feed


@dataclass(frozen=True, slots=True)
class RssSource:
    url: str
    kind: str = "rss"


@dataclass(frozen=True, slots=True)
class ArxivSource:
    query: str
    max_results: int = 25
    kind: str = "arxiv"


@dataclass(frozen=True, slots=True)
class SocialSource:
    kind: str
    identifier: str
    max_results: int = 25


SourceConfig = RssSource | ArxivSource | SocialSource


def social_source(kind: str, identifier: str, max_results: int = 25) -> SocialSource:
    """Accept only identifiers for the fixed-origin, public feed adapters."""
    if type(max_results) is not int or not 1 <= max_results <= 100:
        raise ValidationError("max_results must be an integer from 1 to 100")
    if not isinstance(identifier, str):
        raise ValidationError("a source identifier is required")
    identifier = identifier.strip()
    if kind == "youtube":
        if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", identifier):
            raise ValidationError("enter a 24-character YouTube channel ID starting with UC")
    elif kind == "bluesky":
        identifier = identifier.removeprefix("@").lower()
        labels = identifier.split(".")
        if (len(identifier) > 253 or len(labels) < 2 or not labels[-1][:1].isalpha()
                or not all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                           for label in labels)):
            raise ValidationError("enter a Bluesky handle such as name.bsky.social")
    else:
        raise ValidationError("choose a YouTube channel or a Bluesky handle")
    return SocialSource(kind, identifier, max_results)


def source_from_dict(data: dict[str, Any]) -> SourceConfig:
    kind = data.get("type")
    if kind == "rss":
        url = data.get("url")
        if not isinstance(url, str) or not url.startswith(("http://", "https://")):
            raise ValidationError("rss source requires an HTTP(S) url")
        return RssSource(url=url)

    if kind == "arxiv":
        query = data.get("query")
        limit = data.get("max_results", 25)
        if not isinstance(query, str) or not query.strip():
            raise ValidationError("arxiv source requires a non-empty query")
        if not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValidationError("arxiv max_results must be an integer from 1 to 100")
        return ArxivSource(query=query, max_results=limit)

    if kind in ("youtube", "bluesky"):
        key = "channel_id" if kind == "youtube" else "handle"
        return social_source(kind, data.get(key), data.get("max_results", 25))

    raise ValidationError(f"unsupported source type: {kind!r}")


def acquire(source: SourceConfig, *, http: httpx.Client | None = None) -> tuple[Candidate, ...]:
    if isinstance(source, RssSource):
        return fetch_feed(source.url, http=http)
    if isinstance(source, ArxivSource):
        return fetch_arxiv(source.query, max_results=source.max_results, http=http)
    if isinstance(source, SocialSource):
        return fetch_public_feed(source.kind, source.identifier, source.max_results, http=http)
    raise TypeError(f"unsupported source config: {type(source)!r}")
