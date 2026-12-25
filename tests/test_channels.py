"""Subject filters and swipe similarity use only local content signals."""

from dataclasses import replace

import pytest

from personal_algorithm.channels import CHANNELS, channels, steering_keys
from personal_algorithm.sources.social import link_candidate


def _item(**fields):
    return replace(link_candidate("https://example.org/post", "Another story"), **fields)


@pytest.mark.parametrize(("fields", "expected"), [
    ({"title": "A stand-up special"}, ("comedy",)),
    ({"author": "@FunnyClips"}, ("comedy",)),
    ({"summary": "<p>Results from the latest election.</p>"}, ("politics",)),
    ({"topics": ("Astronomy", "Genetics")}, ("science",)),
    ({"source": "arxiv", "topics": ("cs.IR",)}, ("science", "tech")),
    ({"title": "How machine learning works"}, ("tech",)),
    ({"title": "#WebDev"}, ("tech",)),
    ({"canonical_url": "https://reddit.com/r/PoliticalHumor/comments/123"},
     ("comedy", "politics")),
    ({"canonical_url": "https://example.org/tags/%73cience"}, ("science",)),
    ({"title": "Railway trails and technicians"}, ()),
])
def test_channel_matches(fields, expected):
    assert channels(_item(**fields)) == expected


def test_explicit_labels_and_inferred_subjects_are_additive_in_stable_order():
    item = _item(title="Satire about Congress", metadata={"channels": ["tech", "other"]},
                 topics=("news",) * 40 + ("science",))
    assert channels(item) == CHANNELS == ("comedy", "politics", "science", "tech")
    assert channels(item) == channels(item)
    assert item.topics[-1] == "science"


def test_unrelated_fields_private_urls_and_long_descriptions_are_not_interest_keys():
    item = _item(
        canonical_url="https://example.org/a?tag=politics#science",
        summary='<a href="https://example.org/tech">more</a> ' + "x" * 600 + " #comedy",
        metadata={"notes": "politics"}, provenance={"handle": "science"},
        topics=("private@example.org", "https://example.org/profile"),
    )
    assert channels(item) == ()
    assert steering_keys(item) == ["source:web"]


def test_tags_and_creators_match_across_posts_without_storing_raw_personal_details():
    first = link_candidate("https://x.com/ExampleCreator/status/123",
                           "An update #Stargazing #SCIENCE")
    second = replace(first, canonical_url="https://x.com/examplecreator/status/456",
                     author="@examplecreator", topics=("stargazing", "science"))
    keys = steering_keys(first)
    assert keys == steering_keys(second)
    assert keys[0] == "topic:stargazing"
    assert keys[1].startswith("author:twitter:")
    assert keys[2:] == ["channel:science"]
    assert "examplecreator" not in "".join(keys)
    assert keys[1] not in steering_keys(replace(second, source="bluesky"))
    assert keys[1] not in steering_keys(replace(second, author="@different"))
    assert steering_keys(link_candidate("https://x.com/i/status/789")) == ["source:twitter"]


def test_tag_normalization_deduplication_and_limit():
    item = _item(topics=("Deep Space", "deep_space", "deep-space"), title="#deep_space")
    assert steering_keys(item) == ["topic:deep-space", "channel:science"]
    assert steering_keys(_item(title=" ".join(f"#tag{i}" for i in range(20)))) == [
        f"topic:tag{i}" for i in range(5)
    ]
    reddit = link_candidate("https://reddit.com/r/askscience/comments/abc")
    assert steering_keys(reddit) == ["topic:askscience", "channel:science"]


def test_youtube_steers_by_public_channel_id_across_display_name_changes():
    channel = "UC" + "a" * 22
    item = _item(source="youtube", author="First", provenance={"channel_id": channel})
    keys = steering_keys(item)
    assert keys[0].startswith("author:youtube:") and channel not in keys[0]
    assert steering_keys(replace(item, author="Second")) == keys
    assert steering_keys(replace(item, provenance={"channel_id": channel.upper()})) != keys
