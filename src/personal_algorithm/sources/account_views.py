"""Normalize selected, rendered home cards at the local browser boundary."""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from ..models import Candidate, utcnow
from .social import direct_post, link_candidate

SourceName = Literal["youtube", "tiktok", "instagram", "twitter"]


class ViewCard(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(max_length=512)
    title: str = Field(default="", max_length=220)
    author: str = Field(default="", max_length=100)


class AccountViews(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sources: dict[SourceName, list[ViewCard]] = Field(min_length=1, max_length=4)


def _plain(value: str) -> str:
    if re.search(r"[\x00\ud800-\udfff]", value):
        raise ValueError("Invalid card text")
    return " ".join(value.split())


def view_candidates(payload: AccountViews) -> list[Candidate]:
    """Keep only a stable direct post URL, plain preview text and source order."""
    now = utcnow()
    results = {}
    for source, rows in payload.sources.items():
        if not 1 <= len(rows) <= 20:
            raise ValueError("Expect one visible page per source")
        for position, row in enumerate(rows, 1):
            post = direct_post(row.url)
            if not post or urlsplit(row.url).scheme != "https":
                raise ValueError("Unsupported recommendation")
            title = _plain(row.title)
            item = link_candidate(post[1], title)
            if item.source != source:
                raise ValueError("Recommendation source mismatch")
            author = _plain(row.author)
            if not title:
                label = {"youtube": "YouTube video", "tiktok": "TikTok " + item.content_type,
                         "instagram": "Instagram reel" if item.content_type == "video" else "Instagram post",
                         "twitter": "Post on X"}[source]
                title = f"{label} by {author}" if author else label
            results.setdefault(item.id, replace(
                item, title=title, author=author or None, discovered_at=now,
                topics=tuple(dict.fromkeys(re.findall(r"(?<!\w)#([\w-]{1,48})", title.lower()))),
                provenance={"method": "account_view", "position": position},
            ))
    return list(results.values())
