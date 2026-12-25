from copy import deepcopy
from datetime import UTC, datetime, timedelta

from personal_algorithm.feed_mix import merge_cards


def _card(source, index, *, score=1.0, age=0, author="", rating=0):
    return {
        "id": f"{source}-{index}",
        "source": source,
        "date": datetime(2026, 1, 1, tzinfo=UTC) - timedelta(hours=age),
        "explanation": {"final_score": score},
        "author": author,
        "rating": rating,
    }


def test_backlogged_sources_take_turns_without_losing_rank_within_a_source():
    cards = [
        *(_card("youtube", i) for i in range(100)),
        _card("tiktok", 1, rating=-1),
        _card("tiktok", 2, rating=1),
        _card("instagram", 1),
        _card("twitter", 1),
    ]
    original = deepcopy(cards)
    mixed = merge_cards(cards)
    assert mixed == [
        cards[0],
        cards[100],
        cards[102],
        cards[103],
        cards[1],
        cards[101],
        *cards[2:100],
    ]
    assert cards == original
    assert merge_cards(cards) == mixed


def test_eligible_creators_can_break_up_a_cross_post():
    cards = [
        _card("youtube", 1, author="@Ada"),
        _card("instagram", 1, author=" ada "),
        _card("twitter", 1, author="Charles"),
    ]
    assert merge_cards(cards) == [cards[0], cards[2], cards[1]]


def test_large_score_gap_prevents_rotation_until_the_leader_changes():
    cards = [
        _card("youtube", 1),
        _card("youtube", 2, score=0.99),
        _card("youtube", 3, score=0.6),
        _card("twitter", 1, score=0.5),
    ]
    assert merge_cards(cards) == [cards[0], cards[1], cards[3], cards[2]]


def test_older_source_stays_behind_fresh_cards_even_with_equal_scores():
    cards = [
        _card("instagram", 1),
        _card("instagram", 2, age=1),
        _card("youtube", 1, age=168),
    ]
    assert merge_cards(cards) == cards


def test_source_at_both_rotation_limits_gets_a_turn():
    cards = [
        _card("youtube", 1),
        _card("youtube", 2),
        _card("instagram", 1, score=0.85, age=72),
    ]
    assert merge_cards(cards) == [cards[0], cards[2], cards[1]]


def test_empty_and_single_source_feed():
    assert merge_cards([]) == []
    cards = [_card("tiktok", i, author="one creator") for i in range(3)]
    assert merge_cards(cards) == cards
