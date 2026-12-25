"""Owner preferences affect presentation only, with explainable bounded adjustments."""

from copy import deepcopy
from dataclasses import replace

import pytest

from personal_algorithm.channels import steering_keys
from personal_algorithm.sources.social import link_candidate
from personal_algorithm.taste import personalize


def _example(n, author="", topics=(), title="Title"):
    return replace(link_candidate(f"https://x.com/i/status/{n}", title),
                   author=author, topics=topics)


def _card(item, score=1.0, **fields):
    return {"id": item.id, "steering": steering_keys(item),
            "explanation": {"final_score": score}, **fields}


def test_no_evidence_keeps_reference_order_and_scores_without_mutating_cards():
    item = _example(1, "Someone")
    cards = [_card(item, reference_position=1), _card(_example(2), reference_position=2)]
    original = deepcopy(cards)
    assert personalize(cards, {item.id: 1}, [item]) == [
        dict(card, personal_score=1.0, personal_reasons=[]) for card in original
    ]
    assert cards == original
    assert personalize([], {}, []) == []


def test_prioritizes_creator_then_shared_topics_and_transfers_channels_across_platforms():
    example = _example(1, "@Author", ("timelapse",), "Science news")
    creator = _example(2, "author")
    topic = replace(link_candidate("https://instagram.com/p/a/", "A #Timelapse"), author="@Author")
    channel = link_candidate("https://www.tiktok.com/@fixture/video/123", "Physics")
    unrelated = _example(3)
    cards = [_card(c) for c in (unrelated, channel, topic, creator)]
    result = personalize(cards, {example.id: 1}, [example])
    assert [c["id"] for c in result] == [creator.id, topic.id, channel.id, unrelated.id]
    assert [c["personal_score"] for c in result] == pytest.approx([1.1, 1.05, 1.03, 1])
    assert "creator" in result[0]["personal_reasons"][0].lower()
    assert "topic" in result[1]["personal_reasons"][0].lower()
    assert "channel" in result[2]["personal_reasons"][0].lower()
    assert result[-1]["personal_reasons"] == []


def test_identical_tags_and_examples_count_once_and_the_owner_can_clear_a_vote():
    example = _example(1, "Ada", ("stars", "galaxies", "science"), "Secret title")
    card = _card(replace(example, id="other"))
    result, = personalize([card], {example.id: -1}, [example, example])
    assert result["personal_score"] == pytest.approx(0.9)
    reason, = result["personal_reasons"]
    assert "1 dislike" in reason and "-0.100" in reason
    assert "Secret title" not in reason
    for ratings in ({}, {example.id: 0}):
        neutral, = personalize([card], ratings, [example])
        assert neutral["personal_score"] == 1
        assert neutral["personal_reasons"] == []


def test_balances_conflicting_votes_and_never_learns_from_source_fallback_alone():
    liked = _example(1, topics=("maps",))
    disliked = _example(2, topics=("maps",))
    untagged = _example(3)
    votes = {liked.id: 1, disliked.id: -1, untagged.id: -1}
    result = personalize([_card(_example(4, topics=("maps",))), _card(_example(5))],
                         votes, [liked, disliked, untagged])
    assert [c["personal_score"] for c in result] == [1, 1]
    assert result[1]["personal_reasons"] == []


def test_provider_prior_is_small_and_never_rewrites_frozen_explanations():
    first = _card(_example(1), provider_position=1, reference_position=2)
    later = _card(_example(2), provider_position=4, reference_position=1)
    better = _card(_example(3), 1.05)
    result = personalize([better, later, first], {}, [])
    assert [c["personal_score"] for c in result] == pytest.approx([1.05, 1.04, 1.02])
    assert result[1]["reference_position"] == 2
    assert result[1]["explanation"] == {"final_score": 1}
    reason, = result[1]["personal_reasons"]
    assert "#1" in reason and "+0.040" in reason
    for invalid in (True, 0, -1, "1", None):
        card, = personalize([dict(first, provider_position=invalid)], {}, [])
        assert card["personal_score"] == 1


def test_adjustments_stay_bounded_even_with_many_examples_in_all_groups():
    items = [_example(i, "Creator") for i in range(50)]
    items += [_example(i, topics=("outdoors",)) for i in range(50, 100)]
    items += [_example(i, title="Technology") for i in range(100, 150)]
    card = _card(_example(150, "Creator", ("outdoors",), "Tech"), provider_position=1)
    for sign in (1, -1):
        result, = personalize([card], {item.id: sign for item in items}, items)
        assert 0.30 < sign * (result["personal_score"] - 1.04) < 0.36
        assert len(result["personal_reasons"]) == 4
