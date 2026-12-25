"""Turn explicitly selected links and saved-post lists into private candidates.

No remote lookups, script evaluation, or recursive searches through personal exports.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from urllib.parse import parse_qsl, urlsplit

from ..models import Candidate, utcnow

_DOMAINS = {
    "youtube": ("youtube.com", "youtu.be", "youtube-nocookie.com"),
    "tiktok": ("tiktok.com",),
    "instagram": ("instagram.com", "instagr.am"),
    "facebook": ("facebook.com", "fb.com", "fb.watch"),
    "reddit": ("reddit.com", "redd.it"),
    "twitter": ("x.com", "twitter.com"),
    "bluesky": ("bsky.app",),
}
_CREDENTIAL_KEYS = {"access_token", "refresh_token", "id_token", "oauth_token", "client_secret"}
_VIDEO = r"[a-zA-Z0-9_-]{11}"
_X_ASSIGNMENT = re.compile(r"window\.YTD\.(?:like|bookmark)\.part[0-9]+\s*=\s*")


def _valid_host(parsed) -> bool:
    host = parsed.hostname or ""
    if ":" in host:
        return bool(re.fullmatch(r"\[[0-9a-fA-F:.]+\](?::[0-9]+)?", parsed.netloc))
    domain = host.removesuffix(".").encode("idna").decode()
    return 0 < len(domain) <= 253 and "[" not in parsed.netloc and all(
        re.fullmatch(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?", label)
        for label in domain.split(".")
    )


def clean_url(url: str) -> str:
    """Validate a browser destination, never a target for server-side fetching."""
    if not isinstance(url, str) or not url:
        raise ValueError("A link is required")
    url = url.strip(" ")
    if len(url) > 4096 or re.search(r'[\s\x00-\x1f\x7f\\<>"\ud800-\udfff]', url):
        raise ValueError("Use a URL of up to 4096 characters without spaces or controls")
    try:
        parsed = urlsplit(url)
        port = parsed.port
        valid_host = _valid_host(parsed)
    except ValueError:
        raise ValueError("Invalid link address or port") from None
    if (parsed.scheme not in {"http", "https"} or not valid_host or port == 0
            or parsed.netloc.endswith(":") or parsed.username is not None):
        raise ValueError("Use a complete HTTP or HTTPS link without login details")
    for part in (parsed.query, parsed.fragment):
        if any(key.lower() in _CREDENTIAL_KEYS for key, _ in parse_qsl(part)):
            raise ValueError("Remove authorization credentials from the link")
    return url


def platform(url: str) -> str:
    host = (urlsplit(url).hostname or "").rstrip(".")
    for name, domains in _DOMAINS.items():
        if any(host == domain or host.endswith("." + domain) for domain in domains):
            return name
    return "web"


def youtube_video_id(url: str) -> str | None:
    """Recognize video destinations, including links from YouTube's Share button."""
    if platform(url) != "youtube":
        return None
    parts = urlsplit(url)
    if parts.hostname in {"youtu.be", "www.youtu.be"}:
        video = parts.path.strip("/")
    elif parts.path.rstrip("/") == "/watch":
        video = next((v for key, v in parse_qsl(parts.query) if key == "v"), "")
    else:
        match = re.fullmatch(rf"/(?:shorts|embed|live)/({_VIDEO})/?", parts.path)
        return match[1] if match else None
    return video if re.fullmatch(_VIDEO, video) else None


def direct_post(url: str) -> tuple[str, str] | None:
    """Return a provider ID and clean permalink for a supported, direct post."""
    parts = urlsplit(clean_url(url))
    host = parts.netloc.lower().removeprefix("www.")
    if (host in {"youtube.com", "m.youtube.com", "youtube-nocookie.com", "youtu.be"}
            and (video := youtube_video_id(url))):
        return video, f"https://www.youtube.com/watch?v={video}"
    if host in {"x.com", "twitter.com", "mobile.twitter.com", "mobile.x.com"}:
        match = re.fullmatch(
            r"/([A-Za-z0-9_]{1,15}|i/web)/status/([0-9]{1,20})(?:/(?:photo|video)/[1-4])?/?",
            parts.path,
        )
        if match:
            user = "i" if match[1] == "i/web" else match[1]
            return match[2], f"https://x.com/{user}/status/{match[2]}"
    if host in {"tiktok.com", "m.tiktok.com"}:
        match = re.fullmatch(r"/(@[A-Za-z0-9._]{1,32})/(video|photo)/([0-9]{1,22})/?", parts.path)
        if match:
            return match[3], f"https://www.tiktok.com/{match[1]}/{match[2]}/{match[3]}"
    if host in {"instagram.com", "instagr.am"}:
        match = re.fullmatch(
            r"/(?:(?!share/)[A-Za-z0-9_][A-Za-z0-9_.]{0,29}/)?(p|reels?)/([A-Za-z0-9_-]{1,32})/?",
            parts.path,
        )
        if match:
            kind = "p" if match[1] == "p" else "reel"
            return match[2], f"https://www.instagram.com/{kind}/{match[2]}/"
    return None


def _source_id(source: str, url: str) -> str:
    if post := direct_post(url):
        return post[0]
    if source == "bluesky":
        match = re.fullmatch(r"/profile/(did:[\w.:-]+)/post/([\w.~-]+)/?", urlsplit(url).path)
        if match:
            return ":".join(match.groups())
    return hashlib.sha256(url.encode()).hexdigest()[:24]


def _content_kind(source: str, path: str, is_video: bool) -> str:
    if source == "tiktok" and "/photo/" in path:
        return "image"
    if (is_video or (source == "tiktok" and "/photo/" not in path)
            or (source in {"instagram", "facebook"} and path.startswith("/reel/"))):
        return "video"
    return "link" if source == "web" else "post"


def link_candidate(url: str, title: str = "", summary: str = "") -> Candidate:
    url = clean_url(url)
    source = platform(url)
    identifier = _source_id(source, url)
    parts = urlsplit(url)
    if not isinstance(title, str) or not isinstance(summary, str):
        raise TypeError("Title and summary must be text")
    video = source == "youtube" and re.fullmatch(_VIDEO, identifier) is not None
    default_title = (
        f"YouTube video {identifier}" if video else (parts.hostname or "") + parts.path.rstrip("/")
    )
    title = title.strip() or default_title
    if re.search(r"[\x00\ud800-\udfff]", title + summary):
        raise ValueError("Invalid title or summary")
    kind = _content_kind(source, parts.path, video)
    return Candidate(
        id=f"{source}:{identifier}", source=source, source_id=identifier,
        canonical_url=url, title=title[:300], summary=summary.strip()[:2000] or None,
        discovered_at=utcnow(), content_type=kind, provenance={"method": "selected_link"},
    )


def _get(value, *path):
    """Read one known export field without searching siblings."""
    for key in path:
        if isinstance(value, list) and key == 0 and value:
            value = value[0]
        elif isinstance(value, dict):
            value = value.get(key)
        else:
            return None
    return value


def _json_rows(data):
    if isinstance(data, list):
        yield from data
        return
    if not isinstance(data, dict):
        return
    if any(key in data for key in ("url", "link", "href", "uri")):
        yield data
        return
    for key in ("links", "bookmarks", "likes_media_likes", "saved_saved_media",
                "saved_items", "saved_items_v2", "ItemFavoriteList", "FavoriteVideoList"):
        if isinstance(data.get(key), list):
            yield from data[key]
    for section in (data, data.get("Activity"), data.get("Your Activity"),
                    data.get("Likes and Favourites")):
        for name, key in (("Like List", "ItemFavoriteList"),
                          ("Favorite Videos", "FavoriteVideoList"),
                          ("Favourite Videos", "FavoriteVideoList")):
            items = _get(section, name, key)
            if isinstance(items, list):
                yield from items


def _rows(text: str):
    if _X_ASSIGNMENT.match(text):
        text = _X_ASSIGNMENT.sub("", text, count=1).removesuffix(";")
    if text.startswith(("[", "{")):
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            raise ValueError("Invalid saved links JSON") from None
        yield from _json_rows(data)
    elif text.lower().startswith(("https://", "http://")):
        yield from (line.strip() for line in text.splitlines() if line.strip())
    else:
        try:
            reader = csv.DictReader(io.StringIO(text), strict=True)
            fields = [key.strip().lower() for key in reader.fieldnames or []]
            if not {"url", "link", "permalink", "video id"}.intersection(fields):
                raise ValueError("Use one HTTP(S) link per line or a CSV with a URL column")
            if len(fields) != len(set(fields)):
                raise ValueError("CSV headers must be unique")
            reader.fieldnames = fields
            for row in reader:
                if None in row or None in row.values():
                    raise ValueError("CSV column count does not match header")
                yield row
        except csv.Error:
            raise ValueError("Invalid CSV format") from None


def _extract_row_url(row: dict) -> object:
    for key in ("url", "link", "Link", "href"):
        if row.get(key):
            return row[key]
    for path in (("string_list_data", 0, "href"),
                 ("string_map_data", "Saved on", "href"),
                 ("attachments", 0, "data", 0, "external_context", "url")):
        found = _get(row, *path)
        if found:
            return found
    permalink = row.get("permalink")
    if isinstance(permalink, str):
        return "https://www.reddit.com" + permalink if permalink.startswith(("/r/", "/comments/")) else permalink
    return None


def _candidate(row) -> Candidate:
    if isinstance(row, str):
        return link_candidate(row)
    if not isinstance(row, dict):
        raise TypeError("Expected a link or saved post")
    tweet = row.get("like") or row.get("bookmark")
    tweet_id = _get(tweet, "tweetId")
    if isinstance(tweet_id, (str, int)) and re.fullmatch(r"[0-9]{1,20}", str(tweet_id)):
        return link_candidate(f"https://x.com/i/status/{tweet_id}", tweet.get("fullText", ""))
    video = row.get("video id")
    if isinstance(video, str) and re.fullmatch(_VIDEO, video):
        return link_candidate(f"https://www.youtube.com/watch?v={video}", row.get("title", ""))
    uri = _get(row, "subject", "uri") if row.get("$type") == "app.bsky.feed.like" else row.get("uri")
    if isinstance(uri, str) and (post := re.fullmatch(r"at://([\w.:-]+)/app\.bsky\.feed\.post/([\w.~-]+)", uri)):
        return link_candidate(f"https://bsky.app/profile/{post[1]}/post/{post[2]}")
    return link_candidate(_extract_row_url(row), row.get("title", ""), row.get("summary", ""))


def import_links(text: str) -> list[Candidate]:
    """Validate the whole batch, preserving the first occurrence of each item."""
    if len(text.encode("utf-8")) > 2 * 1024 * 1024:
        raise ValueError("Import up to 2 MiB of selected links at a time")
    candidates = {}
    for number, row in enumerate(_rows(text.removeprefix("\ufeff").strip()), 1):
        if number > 500:
            raise ValueError("Import up to 500 records at a time")
        try:
            item = _candidate(row)
        except (ValueError, TypeError) as exc:
            raise ValueError(f"Record {number}: {exc}") from None
        candidates.setdefault(item.id, item)
    if not candidates:
        raise ValueError("No selected links found in this format")
    return list(candidates.values())
