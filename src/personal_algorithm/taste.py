"""Personalize the display order using local votes and the upstream feed position."""

from __future__ import annotations

from collections import defaultdict
from math import fsum, sqrt

from .channels import steering_keys
from .models import Candidate

# One example can match several related tags. Count it in the strongest group only.
_GROUPS = (
    ("author:", "Creator", 0.20),
    ("topic:", "Topic", 0.10),
    ("channel:", "Channel", 0.06),
)
_POSITION_WEIGHT = 0.04


def _vote_counts(likes: int, dislikes: int) -> str:
    return ", ".join(f"{n} {label}{'s' if n != 1 else ''}"
                     for n, label in ((likes, "like"), (dislikes, "dislike")) if n)


def personalize(cards: list[dict], ratings: dict[str, int], examples: list[Candidate]) -> list[dict]:
    """Return copies ordered by personal score, retaining reference order on ties.

    A neutral prior of one observation limits the influence of a single vote.
    A card's own vote is a separate UI preference and never predicts its score.
    """
    by_key = defaultdict(set)
    for item in examples:
        if ratings.get(item.id) in (-1, 1):
            for key in steering_keys(item):
                by_key[key].add(item.id)

    result = []
    for card in cards:
        counted = {card["id"]}
        contributions = [card["explanation"]["final_score"]]
        reasons = []
        for prefix, label, weight in _GROUPS:
            matches = set()
            for key in card["steering"]:
                if key.startswith(prefix):
                    matches.update(by_key.get(key, ()))
            matches.difference_update(counted)
            if not matches:
                continue
            counted.update(matches)
            likes = sum(ratings[item_id] == 1 for item_id in matches)
            dislikes = len(matches) - likes
            delta = weight * (likes - dislikes) / (len(matches) + 1)
            contributions.append(delta)
            reasons.append(f"{label} · {_vote_counts(likes, dislikes)} ({delta:+.3f})")

        position = card.get("provider_position")
        if type(position) is int and position > 0:
            delta = _POSITION_WEIGHT / sqrt(position)
            contributions.append(delta)
            reasons.append(f"Provider position #{position} ({delta:+.3f})")
        result.append(dict(card, personal_score=fsum(contributions), personal_reasons=reasons))

    return sorted(result, key=lambda row: row["personal_score"], reverse=True)
