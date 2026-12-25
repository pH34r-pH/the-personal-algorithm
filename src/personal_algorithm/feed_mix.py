"""Mix already ranked cards for display without changing the stored ranking."""

from collections import defaultdict, deque
from datetime import timedelta

_MAX_SCORE_GAP = 0.15
_MAX_AGE_GAP = timedelta(hours=72)  # One reference recency half-life.


def _creator(card: dict) -> str:
    return card["author"].strip().lstrip("@").casefold()


def _score(card: dict) -> float:
    return card.get("personal_score", card["explanation"]["final_score"])


def merge_cards(cards: list[dict]) -> list[dict]:
    """Rotate comparable source heads, retaining personalized order within each source.

    Eligibility follows the highest-ranked remaining card. Prefer a different
    creator, then the least recently displayed source, then the original rank.
    """
    queues = defaultdict(deque)
    for rank, card in enumerate(cards):
        queues[card["source"]].append(rank)

    mixed = []
    last_shown = {}
    previous_creator = ""
    while queues:
        leader = cards[min(queue[0] for queue in queues.values())]
        floor = _score(leader) - _MAX_SCORE_GAP
        choices = []
        for source, queue in queues.items():
            card = cards[queue[0]]
            if _score(card) < floor:
                continue
            if leader["date"] - card["date"] > _MAX_AGE_GAP:
                continue
            repeated = bool(previous_creator) and _creator(card) == previous_creator
            choices.append((repeated, last_shown.get(source, -1), queue[0]))

        _, _, rank = min(choices)
        card = cards[rank]
        source = card["source"]
        queues[source].popleft()
        if not queues[source]:
            del queues[source]
        last_shown[source] = len(mixed)
        previous_creator = _creator(card)
        mixed.append(card)
    return mixed
