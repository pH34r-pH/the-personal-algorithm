"""Independent cases for build/reference-ranking/tests.md (RR-001..RR-009).

The cases state the specified behavior of the deterministic reference ranker, its policy
validation and the core value objects, using synthetic candidates and a fixed clock.
"""
import dataclasses
import math
from datetime import UTC, datetime, timedelta, timezone

import pytest

from personal_algorithm.models import (
    Candidate,
    Impression,
    Interaction,
    InteractionKind,
    PersonalEvent,
    Policy,
    RankedCandidate,
    finite_number_map,
)
from personal_algorithm.ranking import ReferenceRanker

NOW = datetime(2026, 1, 1, 12, tzinfo=UTC)
REASONS = {
    "topic_affinity": "matches explicitly configured topic interests",
    "source_affinity": "reflects explicitly configured source preference",
    "recency": "rewards recently published or discovered candidates",
}


def candidate(**fields):
    base = {"id": "c1", "source": "synthetic", "source_id": "c1", "canonical_url": "https://example.invalid/c1", "title": "T",
            "discovered_at": NOW - timedelta(days=30), "content_type": "test"}
    return Candidate(**{**base, **fields})


def rank(cand=None, policy=None, now=NOW):
    return ReferenceRanker().rank(cand or candidate(), policy or Policy("p", {}), now=now)


def test_rr_001_a_ranking_names_its_ranker_policy_and_time():
    assert ReferenceRanker.name == "reference-v0" and ReferenceRanker().name == "reference-v0"
    ranked = rank(policy=Policy("policy-7", {"recency": 1.0}))
    assert (ranked.ranker, ranked.policy_version, ranked.ranked_at) == ("reference-v0", "policy-7", NOW)
    assert isinstance(ranked, RankedCandidate) and ranked.candidate == candidate()
    before = datetime.now(UTC)
    unstamped = ReferenceRanker().rank(candidate(discovered_at=before), Policy("p", {"recency": 1.0}))
    after = datetime.now(UTC)
    assert before <= unstamped.ranked_at <= after and unstamped.ranked_at.utcoffset() == timedelta(0)
    assert unstamped.score == pytest.approx(1.0, abs=1e-3)


@pytest.mark.parametrize("field", ["weights", "topic_affinity", "source_affinity"])
def test_rr_002_policy_numbers_must_be_named_finite_ints_or_floats(field):
    def policy(value):
        return Policy("p", **{"weights": {}, field: value})

    for good in ({"a": 1}, {"a": -2.5}, {"a": 0}, {"a b": 1e300}, {}):
        rank(policy=policy(good))
    for bad in ({"a": float("inf")}, {"a": float("-inf")}, {"a": float("nan")}, {"a": True}, {"a": False}, {"a": "1"}, {"a": None},
                {"a": [1]}, {"a": 10**400}, {"": 1}, {"  ": 1}, {"\t\n": 1}, {1: 1}, {None: 1}):
        with pytest.raises(ValueError, match=f"{field} must map names to finite numbers"):
            rank(policy=policy(bad))
    for bad in (None, [("a", 1)], "a", 5):
        with pytest.raises(TypeError, match=f"{field} must map names to finite numbers"):
            rank(policy=policy(bad))
    assert finite_number_map({"a": 1, "b": 2.5}, "n") == {"a": 1.0, "b": 2.5}
    assert all(type(value) is float for value in finite_number_map({"a": 1}, "n").values())


def test_rr_002_the_first_invalid_map_is_the_one_reported():
    bad = {"x": float("nan")}
    with pytest.raises(ValueError, match="weights must map"):
        rank(policy=Policy("p", bad, bad, bad))
    with pytest.raises(ValueError, match="topic_affinity must map"):
        rank(policy=Policy("p", {}, bad, bad))
    with pytest.raises(ValueError, match="source_affinity must map"):
        rank(policy=Policy("p", {}, {}, bad))


def test_rr_003_topic_affinity_is_the_best_matching_topic_and_zero_without_a_match():
    policy = Policy("p", {"topic_affinity": 1.0}, topic_affinity={"a": 0.25, "b": 0.75, "c": -1.0})

    def value(*topics):
        return rank(candidate(topics=topics), policy).explanation.contributions[0].value

    assert value("a", "b") == 0.75
    assert value("b", "a") == 0.75
    assert value("a", "zzz") == 0.25
    assert value("zzz") == 0.0
    assert value() == 0.0
    assert value("c") == -1.0
    assert value("c", "zzz") == 0.0
    assert value("A") == 0.0


def test_rr_004_source_affinity_is_the_configured_value_for_the_exact_source():
    policy = Policy("p", {"source_affinity": 2.0}, source_affinity={"rss": 0.5, "arxiv": -0.25})

    def contribution(source):
        return rank(candidate(source=source), policy).explanation.contributions[1]

    assert (contribution("rss").value, contribution("rss").contribution) == (0.5, 1.0)
    assert contribution("arxiv").value == -0.25
    assert contribution("RSS").value == 0.0 and contribution("other").value == 0.0


def test_rr_005_recency_halves_every_72_hours_and_prefers_the_publication_time():
    policy = Policy("p", {"recency": 1.0})

    def score(**fields):
        return rank(candidate(**fields), policy).score

    assert score(published_at=NOW) == pytest.approx(1.0)
    assert score(published_at=NOW - timedelta(hours=72)) == pytest.approx(0.5)
    assert score(published_at=NOW - timedelta(hours=144)) == pytest.approx(0.25)
    assert score(published_at=NOW - timedelta(hours=36)) == pytest.approx(math.sqrt(0.5))
    assert score(published_at=NOW + timedelta(days=9)) == 1.0
    assert score(published_at=None, discovered_at=NOW - timedelta(hours=72)) == pytest.approx(0.5)
    old_publication = score(published_at=NOW - timedelta(hours=72), discovered_at=NOW)
    assert old_publication == pytest.approx(0.5)
    assert score(published_at=NOW, discovered_at=NOW - timedelta(days=90)) == pytest.approx(1.0)
    offset = timezone(timedelta(hours=5))
    assert score(published_at=(NOW - timedelta(hours=72)).astimezone(offset)) == pytest.approx(0.5)
    assert 0 < score(published_at=NOW - timedelta(days=365)) < 1e-30


def test_rr_005_every_timestamp_must_carry_a_timezone():
    policy = Policy("p", {"recency": 1.0})
    message = "ranking evaluation and candidate timestamps must include a timezone"
    naive = datetime(2026, 1, 1, 12)
    with pytest.raises(ValueError, match=message):
        rank(candidate(published_at=naive), policy)
    with pytest.raises(ValueError, match=message):
        rank(candidate(published_at=None, discovered_at=naive), policy)
    with pytest.raises(ValueError, match=message):
        rank(candidate(published_at=NOW), policy, now=naive)
    assert rank(candidate(published_at=NOW, discovered_at=naive), policy).score == pytest.approx(1.0)


def test_rr_006_the_explanation_lists_three_weighted_features_with_fixed_reasons():
    policy = Policy("p", {"topic_affinity": 0.5, "recency": -2.0}, {"t": 4.0}, {"synthetic": 3.0})
    ranked = rank(candidate(topics=("t",), published_at=NOW - timedelta(hours=72)), policy)
    items = ranked.explanation.contributions
    assert [item.feature for item in items] == ["topic_affinity", "source_affinity", "recency"]
    assert [item.reason for item in items] == [REASONS[item.feature] for item in items]
    assert [(item.value, item.weight) for item in items[:2]] == [(4.0, 0.5), (3.0, 0.0)]
    assert items[0].contribution == 2.0 and items[1].contribution == 0.0
    assert items[2].weight == -2.0 and items[2].contribution == pytest.approx(-1.0)
    assert ranked.score == pytest.approx(1.0) and ranked.explanation.final_score == ranked.score
    assert ranked.score == sum(item.contribution for item in items)
    assert all(type(item.weight) is float for item in items)
    assert all(item.contribution == item.value * item.weight for item in items)
    unweighted = rank(candidate(topics=("t",)), Policy("p", {}, {"t": 4.0}, {"synthetic": 3.0}))
    assert unweighted.score == 0.0 and [item.weight for item in unweighted.explanation.contributions] == [0.0, 0.0, 0.0]
    assert Policy("p", {"unknown": 5.0}).weight("topic_affinity") == 0.0


def test_rr_007_a_score_that_is_not_finite_is_refused():
    huge = Policy("p", {"topic_affinity": 1e308, "source_affinity": 1e308, "recency": 1e308}, {"t": 1.0}, {"synthetic": 1.0})
    with pytest.raises(ValueError, match="reference ranker produced a non-finite score"):
        rank(candidate(topics=("t",), published_at=NOW), huge)
    assert math.isfinite(rank(candidate(topics=("t",), published_at=NOW), Policy("p", {"topic_affinity": 1e308}, {"t": 1.0})).score)


def test_rr_008_ranking_is_deterministic_and_leaves_its_inputs_alone():
    weights, topics, sources = {"recency": 1, "topic_affinity": 2}, {"t": 3}, {"synthetic": 4}
    policy = Policy("p", weights, topics, sources)
    cand = candidate(topics=("t",), published_at=NOW - timedelta(hours=10), metadata={"k": [1]})
    first, second = rank(cand, policy), rank(cand, policy)
    assert first == second
    assert (weights, topics, sources) == ({"recency": 1, "topic_affinity": 2}, {"t": 3}, {"synthetic": 4})
    assert policy == Policy("p", {"recency": 1, "topic_affinity": 2}, {"t": 3}, {"synthetic": 4})
    assert cand.metadata == {"k": [1]} and first.candidate is cand
    assert type(policy.weights["recency"]) is int
    other = rank(cand, policy, now=NOW + timedelta(hours=1))
    assert other.score < first.score and other.ranked_at == NOW + timedelta(hours=1)


def test_rr_009_the_core_value_objects_are_immutable_with_independent_defaults():
    cand = candidate()
    assert (cand.author, cand.summary, cand.published_at, cand.topics) == (None, None, None, ())
    assert candidate().metadata is not candidate().metadata and candidate().provenance == {}
    policy = Policy("p", {})
    assert policy.topic_affinity == {} and policy.source_affinity == {}
    assert Policy("a", {}).topic_affinity is not Policy("b", {}).topic_affinity
    event = PersonalEvent(id="e", source="s", event_type="t")
    assert (event.occurred_at, event.subject, event.canonical_url, event.payload, event.provenance) == (None, None, None, {}, {})
    interaction = Interaction("c1", InteractionKind.SAVED, NOW)
    assert (interaction.explicit, interaction.metadata, interaction.impression_id) == (True, {}, None)
    impression = Impression("i", "r", NOW, ("c1",))
    ranked = rank()
    for value in (cand, policy, event, interaction, impression, ranked, ranked.explanation, ranked.explanation.contributions[0]):
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(value, dataclasses.fields(value)[0].name, "changed")
    assert {kind.value for kind in InteractionKind} == {
        "opened", "skimmed", "finished", "saved", "cited", "shared", "learned", "already_knew", "disagreed", "misleading",
        "irrelevant", "more_like_this", "less_like_this"}
    assert InteractionKind("saved") is InteractionKind.SAVED and InteractionKind.SAVED == "saved"
