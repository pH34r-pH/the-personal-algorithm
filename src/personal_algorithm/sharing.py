"""Explicit, revocable public snapshots and owner-controlled Top 8."""

from __future__ import annotations

import re
from html import escape
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from .social_embeds import POST_FRAME_ORIGINS, post_embed
from .sources.social import clean_url, link_candidate, platform, youtube_video_id
from .store import Store

WEB = Path(__file__).with_name("web")
HEADERS = {
    "Cache-Control": "no-store",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
        "font-src data:; connect-src 'self'; img-src https://cdn.bsky.app https://i.ytimg.com; "
        "frame-src https://www.youtube-nocookie.com https://www.tiktok.com "
        f"{' '.join(POST_FRAME_ORIGINS)}; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    ),
}
Slot = Annotated[int, Field(strict=True, ge=1, le=8)]


class Profile(BaseModel):
    name: str = Field(default="The Personal Algorithm", max_length=60, min_length=1)
    bio: str = Field(default="A few things worth passing along.", max_length=200)
    theme: Literal["tomato", "ocean", "pine", "plum"] = "tomato"


class Share(BaseModel):
    url: str
    title: str = Field(default="", max_length=300)
    note: str = Field(default="", max_length=1000)
    slot: Slot | None = None


class Pin(BaseModel):
    slot: Slot | None


def media(url: str) -> dict:
    """Construct player URLs from validated IDs, never from supplier HTML."""
    parts = urlsplit(url)
    host = parts.hostname
    source = platform(url)
    result = {"host": host, "platform": source}
    if source == "youtube":
        video = youtube_video_id(url)
        if video:
            result["player"] = f"https://www.youtube-nocookie.com/embed/{video}?autoplay=1"
            result["poster"] = f"https://i.ytimg.com/vi/{video}/hqdefault.jpg"
    elif source == "tiktok":
        match = re.fullmatch(r"/(?:@[^/]+/(?:video|photo)|v|player/v1)/([0-9]{10,22})(?:\.html)?/?",
                             parts.path)
        if match:
            result["player"] = f"https://www.tiktok.com/player/v1/{match[1]}?autoplay=1"
    elif embed := post_embed(url):
        result["embed"] = embed
    return result


def _profile(store: Store) -> Profile:
    return Profile(**store.feed_setting("profile"))


def create_sharing_router(store: Store) -> APIRouter:
    router = APIRouter(prefix="/shares")

    @router.get("")
    def manage():
        return {"shares": store.list_shares(), "profile": _profile(store).model_dump()}

    @router.put("/profile")
    def profile(payload: Profile):
        if not payload.name.strip():
            raise HTTPException(422, "Add a display name.")
        store.set_feed_setting("profile", payload.model_dump())
        return payload

    @router.post("", status_code=201)
    def publish(payload: Share):
        try:
            url = clean_url(payload.url)
        except ValueError as exc:
            raise HTTPException(422, "Use an HTTP or HTTPS link without credentials.") from exc
        title = payload.title.strip() or link_candidate(url).title
        slug = store.create_share(url, title, payload.note.strip(), payload.slot)
        return {"slug": slug, "path": f"/s/{slug}"}

    @router.put("/{slug}/pin")
    def pin(slug: str, payload: Pin):
        try:
            store.pin_share(slug, payload.slot)
        except KeyError as exc:
            raise HTTPException(404, "Share not found.") from exc
        return {"slot": payload.slot}

    @router.delete("/{slug}", status_code=204)
    def revoke(slug: str):
        store.revoke_share(slug)

    return router


def page(title: str, body: str, *, theme: str = "tomato", meta: str = "") -> HTMLResponse:
    # Keep the page self-contained, including the licensed Latin display font.
    sheets = ("tokens.css", "brygada.css", "style.css")
    style = "".join((WEB / name).read_text(encoding="utf-8") for name in sheets)
    return HTMLResponse(f"""<!doctype html>
<html lang="en" data-register="folio" data-theme="light"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{escape(title)}</title>{meta}<style>{style}</style></head>
<body class="{theme}">{body}</body></html>""", headers=HEADERS)


def _cover(info: dict) -> str:
    labels = {"web": info["host"], "tiktok": "TikTok", "twitter": "X / Twitter",
              "youtube": "YouTube"}
    label = labels.get(info["platform"], info["platform"])
    poster = ""
    if "poster" in info:
        poster = f'<img alt="" referrerpolicy="no-referrer" src="{escape(info["poster"])}">'
    return f'<div class="art {info["platform"]}"><strong>{escape(label)}</strong>{poster}</div>'


def _landing(profile: Profile, pins: list[dict]) -> HTMLResponse:
    cards = []
    for pin in pins:
        info = media(pin["url"])
        cards.append(f"""<a class="pin" href="/s/{pin['slug']}">
            {_cover(info)}<div><small>0{pin['slot']} &nbsp; {escape(info['host'])}</small>
            <h2>{escape(pin['title'])}</h2></div></a>""")
    empty = '<p class="muted">No links pinned yet.</p>'
    return page(profile.name, f"""
    <main class="public"><header><span class="mark" aria-hidden="true"></span>
    <a href="/app/">Owner sign in ↗</a></header>
    <h1>{escape(profile.name)}</h1><p class="bio">{escape(profile.bio)}</p>
    <section><div class="rule"><h2>Top 8</h2><small>pinned by the owner</small></div>
    <div class="grid">{''.join(cards) or empty}</div></section>
    <footer>This published feed only shows pins. Private saves and reactions stay private.
    Follow a pin to open or share its page.</footer></main>""", theme=profile.theme)


def _preview(profile: Profile, share: dict) -> HTMLResponse:
    url = share["url"]
    info = media(url)
    title = escape(share["title"])
    note = escape(share["note"])
    host = escape(info["host"])
    name = escape(profile.name)
    meta = f"""<meta property="og:type" content="website">
    <meta property="og:title" content="{title}"><meta property="og:site_name" content="{name}">
    <meta property="og:description" content="{note or host}">
    <meta name="description" content="{note or host}">"""
    play = ""
    if "poster" in info:
        meta += f'<meta property="og:image" content="{info["poster"]}">'
    if frame := info.get("player") or info.get("embed"):
        action = "▶ Play" if "player" in info else "Load post"
        play = f'<button class="play" data-player="{escape(frame)}">{action} · {host}</button>'
    script = (WEB / "preview.js").read_text(encoding="utf-8")
    return page(f"{share['title']} · {profile.name}", f"""
    <main class="public single"><header><a href="/" class="brand">
    <span class="mark" aria-hidden="true"></span>{name}</a><a href="/">Top 8 ↗</a></header>
    <article><div class="cover">{_cover(info)}{play}</div>
    <small>Shared from {host}</small><h1>{title}</h1><p class="bio">{note}</p>
    <div class="actions"><a class="button primary" href="{escape(url)}"
    rel="noopener noreferrer" target="_blank">Open original ↗</a>
    <button id="copy">Copy shortlink</button></div><output id="result"></output></article>
    </main><script>{script}</script>""", theme=profile.theme, meta=meta)


def create_public_router(store: Store) -> APIRouter:
    router = APIRouter()

    @router.get("/", response_class=HTMLResponse)
    def landing():
        return _landing(_profile(store), store.list_shares(pinned_only=True))

    @router.get("/s/{slug}", response_class=HTMLResponse)
    def preview(slug: str):
        share = store.get_share(slug)
        if share is None:
            raise HTTPException(404, "Share not found.")
        return _preview(_profile(store), share)

    return router
