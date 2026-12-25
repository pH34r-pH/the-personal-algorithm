"""Private acquisition, inspectable mixed ranking and explicit local feedback."""

from __future__ import annotations

from dataclasses import asdict, replace
from sqlite3 import IntegrityError
from threading import Lock
from typing import Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from .channels import channels, steering_keys
from .config import InstanceConfig
from .feed_mix import merge_cards
from .models import Interaction, InteractionKind, Policy, utcnow
from .ranking_runs import create_ranking_run
from .sharing import WEB, media, page
from .source_config import acquire, social_source
from .sources.account_views import AccountViews, view_candidates
from .sources.rss import FeedError
from .sources.social import clean_url, direct_post, import_links, link_candidate, youtube_video_id
from .store import Store
from .taste import personalize
from .x_discovery import can_read_x, pull_x
from .youtube_discovery import can_like, can_read, send_like

PLATFORMS = ("youtube", "tiktok", "instagram", "facebook", "reddit", "twitter", "bluesky",
             "web", "rss", "arxiv", "github")


class Categorized(BaseModel):
    channel: Literal["", "comedy", "politics", "science", "tech"] = ""


class Source(Categorized):
    kind: str
    identifier: str = Field(max_length=256)


class Link(Categorized):
    url: str
    title: str = Field(default="", max_length=300)
    summary: str = Field(default="", max_length=2000)


class Post(BaseModel):
    model_config = ConfigDict(extra="forbid")
    url: str = Field(max_length=4096, pattern="^https://")


class TimelineRead(BaseModel):
    use_api_credits: bool = Field(strict=True)


class Batch(Categorized):
    text: str = Field(max_length=2 * 1024 * 1024)


class Feedback(BaseModel):
    candidate_id: str
    impression_id: str
    kind: Literal["more_like_this", "less_like_this", "saved"]


class Seen(BaseModel):
    run_id: str
    candidate_id: str


class Rating(BaseModel):
    candidate_id: str
    impression_id: str
    rating: Literal[-1, 0, 1]
    send_to_youtube: bool = Field(default=False, strict=True)


def private_request(request: Request, response: Response):
    response.headers["Cache-Control"] = "no-store"
    # Cross-origin HTML forms must never publish a link using the owner's session.
    if request.method not in ("GET", "HEAD") and (
        request.headers.get("content-type", "").split(";")[0].lower() != "application/json"
        or request.headers.get("sec-fetch-site", "same-origin") != "same-origin"
    ):
        raise HTTPException(403, "Same-origin JSON request required.")


def feed_page():
    html = (WEB / "feed.html").read_text(encoding="utf-8")
    script = (WEB / "feed.js").read_text(encoding="utf-8")
    accounts = (WEB / "accounts.js").read_text(encoding="utf-8")
    views = (WEB / "views.js").read_text(encoding="utf-8")
    return page("Feed · The Personal Algorithm", f"{html}<script>{script}\n{accounts}\n{views}</script>")


def _default_policy(store: Store, config: InstanceConfig | None) -> Policy:
    if config:
        return config.policy
    return Policy("feed-v1", {"recency": 1.0, "source_affinity": 0.5},
                  source_affinity=store.feed_setting("affinity"))


def _read_only(item):
    origin = item.provenance if isinstance(item.provenance, dict) else {}
    return origin.get("method") == "account_view" or "view_position" in origin


def _card(ranked, ratings):
    item = ranked.candidate
    info = media(item.canonical_url)
    if item.source == "bluesky" and isinstance(item.metadata, dict):
        thumb = item.metadata.get("thumbnail_url")
        if isinstance(thumb, str) and thumb.startswith("https://cdn.bsky.app/img/"):
            info["poster"] = thumb
    return {
        **info, "id": item.id, "source": item.source, "url": item.canonical_url,
        "rating": ratings.get(item.id, 0), "channels": channels(item), "read_only": _read_only(item),
        "steering": steering_keys(item),
        "title": item.title[:300], "summary": str(item.summary or "")[:2000],
        "author": str(item.author or "")[:150], "type": item.content_type,
        "date": item.published_at or item.discovered_at, "topics": item.topics[:10],
        "explanation": asdict(ranked.explanation),
    }


def _rank(store: Store, config: InstanceConfig | None, saved: bool, *, local_views: bool = False):
    revision = store.feed_revision()
    view = store.account_view() if local_views else {"positions": {}, "updated": None}
    default = _default_policy(store, config)
    policy = store.active_ranking_policy(default)
    candidates = {}
    for item in store.feed_candidates(saved_only=saved):
        try:
            url = clean_url(item.canonical_url)
        except ValueError:
            continue
        if position := view["positions"].get(item.id):
            # Freeze the source position and read-only boundary on this exact run,
            # even when the same video already exists through a subscription.
            item = replace(item, provenance={**item.provenance, "view_position": position})
        candidates.setdefault(url, item)
    result = {"policy": asdict(policy), "items": [], "run_id": None,
              "editable": not config and not store.ranking_policy_status(default)["approval_sha256"],
              "sources": PLATFORMS, "revision": revision, "view_updated": view["updated"]}
    if candidates:
        run = create_ranking_run(candidates.values(), policy)
        store.put_ranking_run(run, configured_policy=default, existing_candidates=True)
        ratings = store.feed_ratings()
        cards = [dict(_card(member.ranked, ratings), reference_position=i,
                      provider_position=view["positions"].get(member.ranked.candidate.id))
                 for i, member in enumerate(run.members, 1)]
        ordered = personalize(cards, ratings, store.rated_examples())
        # A different feed's cards must not consume rotation slots in For You.
        selected = merge_cards([item for item in ordered if item["provider_position"]])
        result.update(run_id=run.id, items=merge_cards(ordered),
                      view_order=[item["id"] for item in selected])
    return result


def _tag(items, channel):
    if not channel:
        return items
    return [replace(item, topics=tuple(dict.fromkeys((*item.topics, channel)))) for item in items]


def _refresh_sources(store: Store, config: InstanceConfig | None, http, youtube_only: bool) -> dict:
    sources = [(social_source(kind, identifier), channel)
               for kind, identifier, channel in store.feed_sources()]
    if config:
        sources.extend((source, "") for source in config.sources)
    count = 0
    failed = []
    for source, channel in sources:
        if youtube_only and source.kind != "youtube":
            continue
        try:
            items = acquire(source, http=http)
            if items:
                store.add_to_feed(_tag(items, channel))
                count += len(items)
        except (FeedError, IntegrityError):
            failed.append(getattr(source, "identifier", source.kind))
    return {"count": count, "failed": failed}


def _intake_router(store: Store, config: InstanceConfig | None, http) -> APIRouter:
    router = APIRouter()

    @router.get("/revision")
    def revision():
        return {"revision": store.feed_revision()}

    @router.post("/inbox")
    def inbox(payload: Post):
        try:
            post = direct_post(payload.url)
        except ValueError:
            post = None
        if not post:
            raise HTTPException(422, "Choose a YouTube, TikTok, Instagram or X post link.")
        item = link_candidate(post[1])
        return {"count": store.add_to_feed([item], new_only=True)}

    @router.post("/link")
    def add(payload: Link):
        try:
            item = link_candidate(payload.url, payload.title, payload.summary)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        store.add_to_feed(_tag([item], payload.channel))
        return {"count": 1}

    @router.post("/import")
    def batch(payload: Batch):
        try:
            items = import_links(payload.text)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        store.add_to_feed(_tag(items, payload.channel))
        return {"count": len(items)}

    @router.get("/sources")
    def sources():
        return {"following": [{"kind": kind, "identifier": identifier, "channel": channel}
                              for kind, identifier, channel in store.feed_sources()],
                "configured": len(config.sources) if config else 0}

    @router.post("/sources")
    def follow(payload: Source):
        try:
            source = social_source(payload.kind, payload.identifier)
            items = acquire(source, http=http)
        except FeedError as exc:
            raise HTTPException(502, "Could not load this feed. Check the account and retry.") from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        store.add_to_feed(_tag(items, payload.channel),
                          subscription=(source.kind, source.identifier, payload.channel))
        return {"count": len(items)}

    @router.delete("/sources")
    def unfollow(payload: Source):
        store.unfollow(payload.kind, payload.identifier)
        return {"status": "removed"}

    @router.post("/refresh")
    def refresh(youtube_only: bool = False):
        return _refresh_sources(store, config, http, youtube_only)

    return router


def _accounts_router(store: Store, http, connections, google, x_auth, local_views: bool) -> APIRouter:
    router = APIRouter()
    x_lock = Lock()

    if local_views:
        @router.post("/views")
        def account_views(payload: AccountViews):
            try:
                items = view_candidates(payload)
                store.replace_account_view(items)
            except (ValueError, IntegrityError):
                raise HTTPException(422, "Invalid recommendation page. Previous queue kept.") from None
            return {"count": len(items)}

    @router.get("/accounts")
    def accounts():
        return {"google": {"configured": bool(google), "connected": can_read(connections, google)},
                "x": {"configured": bool(x_auth), "connected": can_read_x(connections, x_auth)}}

    @router.post("/x")
    def timeline(payload: TimelineRead):
        if not payload.use_api_credits:
            raise HTTPException(422, "Confirm X API usage before reading the timeline.")
        if not x_lock.acquire(blocking=False):
            raise HTTPException(409, "Already refreshing X.")
        try:
            return pull_x(store, connections, x_auth, http=http)
        finally:
            x_lock.release()

    return router


def _send_youtube_like(store: Store, run_id: str, candidate_id: str, connections, google, youtube_http) -> bool:
    # A later import may have changed the URL. Use the exact item shown.
    item = next(m.ranked.candidate for m in store.get_ranking_run(run_id).members
                if m.ranked.candidate.id == candidate_id)
    video = youtube_video_id(item.canonical_url)
    if not (video and not _read_only(item) and can_like(connections, google)):
        return False
    try:
        send_like(connections, google, video, http=youtube_http)
        return True
    except HTTPException:
        # Keep the local vote. Do not retry an ambiguous remote write.
        return False


def create_feed_router(store: Store, config: InstanceConfig | None, *, http=None,
                       connections=None, google=None, **options):
    youtube_http = options.pop("youtube_http", None)
    x_auth = options.pop("x_auth", None)
    local_views: bool = options.pop("local_views", False)
    if options:
        unexpected = ", ".join(sorted(options))
        raise TypeError(f"create_feed_router() got unexpected keyword arguments: {unexpected}")
    router = APIRouter(prefix="/feed")
    router.include_router(_intake_router(store, config, http))
    router.include_router(_accounts_router(store, http, connections, google, x_auth, local_views))

    @router.put("/affinity")
    def tune(values: dict[str, float]):
        default = _default_policy(store, config)
        if config or store.ranking_policy_status(default)["approval_sha256"]:
            raise HTTPException(409, "This policy is managed outside the feed.")
        if any(key not in PLATFORMS or not -1 <= value <= 1 for key, value in values.items()):
            raise HTTPException(422, "Choose a listed source and an affinity between −1 and 1.")
        store.set_feed_setting("affinity", values)
        return {"status": "updated"}

    @router.post("/run")
    def rank(saved: bool = False):
        try:
            result = _rank(store, config, saved, local_views=local_views)
            result["youtube_likes"] = can_like(connections, google)
            return result
        except (IntegrityError, ValueError) as exc:
            raise HTTPException(409, "Cannot rank. Check the active policy and stored inputs.") from exc

    @router.post("/seen")
    def seen(payload: Seen):
        try:
            impression = store.record_impression(
                payload.run_id, (payload.candidate_id,), presented_at=utcnow(),
            )
        except (KeyError, ValueError) as exc:
            raise HTTPException(409, "Card does not match the ranking run.") from exc
        return {"id": impression.id}

    @router.post("/feedback")
    def feedback(payload: Feedback):
        try:
            store.put_interaction(Interaction(
                payload.candidate_id, InteractionKind(payload.kind), utcnow(),
                impression_id=payload.impression_id,
            ))
        except (IntegrityError, ValueError) as exc:
            raise HTTPException(409, "Feedback requires a matching viewed card.") from exc
        return {"status": "recorded"}

    @router.post("/rating")
    def rate(payload: Rating):
        if payload.send_to_youtube and payload.rating != 1:
            raise HTTPException(422, "Only a positive rating can be sent to YouTube.")
        try:
            run_id = store.rate_card(payload.candidate_id, payload.impression_id, payload.rating)
        except (ValueError, IntegrityError) as exc:
            raise HTTPException(409, "Rating requires a matching viewed card.") from exc
        sent = (
            _send_youtube_like(store, run_id, payload.candidate_id, connections, google, youtube_http)
            if payload.send_to_youtube else False
        )
        return {"rating": payload.rating, "sent": sent}

    return router
