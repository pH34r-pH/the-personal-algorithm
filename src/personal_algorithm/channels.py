"""Local, deterministic subject filters and similarity keys for swipe feedback."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from urllib.parse import unquote, urlsplit

from .models import Candidate

# Whole words keep short labels like AI out of unrelated terms like "trail".
_WORDS = {
    "comedy": {
        "comedy", "comedic", "comedian", "comedians", "standup", "standupcomedy", "improv",
        "parody", "satire", "satirical", "spoof", "jokes", "joke", "funny", "hilarious", "humor",
        "humour", "humorous", "memes", "meme", "punchline", "sitcom", "bloopers", "prank",
        "sketches", "sketchcomedy", "politicalhumor",
    },
    "politics": {
        "politics", "political", "politician", "politicians", "elections", "election", "electoral",
        "vote", "votes", "voting", "voters", "ballots", "ballot", "presidential", "president",
        "congress", "congressional", "senate", "senator", "senators", "legislation", "lawmakers",
        "government", "parliament", "democracy", "democrats", "republicans", "democrat",
        "republican", "diplomacy", "geopolitics", "midterms", "governor", "mayor", "politicalhumor",
        "politicaldiscussion", "uspolitics", "ukpolitics", "worldpolitics",
    },
    "science": {
        "science", "sciences", "scientific", "scientist", "scientists", "askscience", "research",
        "experiments", "experiment", "physics", "biology", "chemistry", "astronomy", "astrophysics",
        "geology", "ecology", "climate", "genetics", "neuroscience", "medicine", "microbiology",
        "evolution", "quantum", "nasa", "telescope", "planets", "dna", "arxiv", "space", "fossils",
    },
    "tech": {
        "tech", "technology", "technologies", "software", "hardware", "programming", "coding",
        "developers", "developer", "engineering", "computer", "computers", "webdev", "ai", "llm",
        "llms", "machinelearning", "robotics", "robots", "gadgets", "smartphones", "iphone",
        "android", "cpu", "gpu", "linux", "python", "javascript", "cybersecurity", "openai",
        "chatgpt", "github", "devops", "databases", "webdevelopment",
    },
}
CHANNELS = tuple(_WORDS)
_PHRASES = {
    "comedy": ("stand up special", "stand up set"),
    "politics": ("white house", "supreme court", "city council", "prime minister"),
    "tech": ("machine learning", "artificial intelligence", "cloud computing"),
}


def _text(value, limit: int) -> str:
    return unicodedata.normalize("NFKC", value[:limit]) if isinstance(value, str) else ""


def _path(item: Candidate) -> str:
    # Never read tracking parameters or fragments as interests.
    try:
        return unquote(urlsplit(item.canonical_url).path[:512])
    except ValueError:
        return ""


def _caption(item: Candidate) -> str:
    text = _text(item.title, 300) + "\n" + _text(item.summary, 600)
    return re.sub(r"<[^>]*>|https?://\S+", " ", text, flags=re.IGNORECASE)


def channels(item: Candidate) -> tuple[str, ...]:
    """Return all matching channels in menu order. Unmatched posts stay in the main feed."""
    labels = item.metadata.get("channels", ()) if isinstance(item.metadata, dict) else ()
    if isinstance(labels, str):
        labels = (labels,)
    if not isinstance(labels, (tuple, list)):
        labels = ()
    fields = [_caption(item), _text(item.author, 150), _path(item)]
    # An owner-selected channel can be appended after a long list of provider tags.
    fields.extend(_text(tag, 80) for tag in item.topics[:32])
    if len(item.topics) > 32:
        fields.append(_text(item.topics[-1], 80))
    fields.extend(_text(label, 32) for label in labels[:4])
    # Split CamelCase handles and hashtags, hyphens and underscore-separated URL slugs.
    raw = "\n".join(fields)
    text = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", raw).casefold()
    text = re.sub(r"[ _-]+", " ", text)
    words = set(re.findall(r"[^\W_]+", raw.casefold() + "\n" + text))
    if item.source == "arxiv":
        words.add("science")
        if any(tag.startswith("cs.") for tag in item.topics):
            words.add("tech")
    return tuple(
        name for name in CHANNELS
        if not words.isdisjoint(_WORDS[name])
        or any(re.search(rf"\b{phrase}\b", text) for phrase in _PHRASES.get(name, ()))
    )


def _author(item: Candidate, path: str) -> str:
    # Public YouTube feeds carry stable, case-sensitive IDs even if creators rename a channel.
    if item.source == "youtube" and isinstance(item.provenance, dict):
        channel_id = item.provenance.get("channel_id")
        if isinstance(channel_id, str) and re.fullmatch(r"UC[\w-]{22}", channel_id, re.ASCII):
            return f"channel:{channel_id}"
    author = _text(item.author, 150).strip().lstrip("@")
    if author:
        return " ".join(author.casefold().split())
    # Recognize creator segments only, never a post ID or an arbitrary path.
    patterns = {
        "bluesky": r"/profile/([^/]+)/post/",
        "twitter": r"/(?!i/)(\w+)/status/",
        "tiktok": r"/@([\w.-]+)/(?:video|photo)/",
        "facebook": r"/([\w.]+)/(?:posts|videos)/",
        "instagram": r"/([\w.]+)/(?:p|reels?)/",
        "youtube": r"/@([\w.-]+)(?:/|$)",
    }
    pattern = patterns.get(item.source)
    match = pattern and re.match(pattern, path)
    return match[1].casefold() if match else ""


def steering_keys(item: Candidate) -> list[str]:
    """Prefer tags, then a source-specific creator and broad subjects. Fall back to source."""
    path = _path(item)
    tags = list(item.topics[:16])
    tags.extend(re.findall(r"(?<!\w)#([\w-]+)", _caption(item)))
    tags.extend(re.findall(r"/(?:tags?|hashtag)/([\w-]+)", path))
    if item.source == "reddit" and (match := re.match(r"/r/([\w-]+)", path)):
        tags.append(match[1])
    keys = []
    for tag in tags:
        tag = _text(tag, 80).casefold().strip().lstrip("#")
        if not re.fullmatch(r"[\w][\w .-]{0,47}", tag):
            continue
        tag = re.sub(r"[ _.-]+", "-", tag).strip("-")
        key = f"topic:{tag}"
        if tag and tag not in CHANNELS and key not in keys:
            keys.append(key)
        if len(keys) == 5:
            break
    source = item.source.casefold()
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", source):
        source = "other"
    if author := _author(item, path):
        digest = hashlib.sha256(f"{source}:{author}".encode()).hexdigest()[:24]
        keys.append(f"author:{source}:{digest}")
    keys.extend(f"channel:{name}" for name in channels(item))
    return keys or [f"source:{source}"]
