import json
from datetime import UTC, datetime
from functools import partial

import pytest

from personal_algorithm import cli, ingest, source_config
from personal_algorithm.ingest import ingest_feeds, ingest_ranking_run, ingest_sources
from personal_algorithm.models import Candidate, Policy
from personal_algorithm.source_config import RssSource
from personal_algorithm.store import Store

NOW = datetime(2026, 9, 23, 12, tzinfo=UTC)


def _candidate(candidate_id: str, topic: str) -> Candidate:
    return Candidate(
        id=candidate_id,
        source="rss",
        source_id=candidate_id,
        canonical_url=f"https://example.invalid/{candidate_id}",
        title=candidate_id,
        discovered_at=NOW,
        published_at=NOW,
        content_type="feed-entry",
        topics=(topic,),
        provenance={"feed_url": "synthetic"},
    )


def test_configured_feeds_are_deduplicated_ranked_and_persisted():
    feeds = {
        "feed-a": (_candidate("shared", "research"), _candidate("b", "other")),
        "feed-b": (_candidate("a", "research"), _candidate("shared", "research")),
    }

    def fetcher(url: str) -> tuple[Candidate, ...]:
        return feeds[url]

    store = Store()
    policy = Policy(
        version="ingest-v1",
        weights={"topic_affinity": 1.0},
        topic_affinity={"research": 1.0, "other": 0.1},
    )
    ranked = ingest_feeds(
        ["feed-a", "feed-b"],
        policy=policy,
        store=store,
        fetcher=fetcher,
        now=NOW,
    )

    assert len(ranked) == 3
    assert [item.candidate.id for item in ranked] == ["a", "shared", "b"]
    assert [item.score for item in ranked] == [1.0, 1.0, 0.1]
    assert all(item.policy_version == "ingest-v1" for item in ranked)
    assert all(item.ranked_at == NOW for item in ranked)
    assert store.connection.execute("SELECT COUNT(*) FROM candidates").fetchone()[0] == 3
    assert store.connection.execute("SELECT COUNT(*) FROM rankings").fetchone()[0] == 3


def test_ingestion_command_returns_the_replay_identity(tmp_path, monkeypatch):
    database = tmp_path / "ranking.sqlite"
    config = tmp_path / "config.json"
    config.write_text(json.dumps({
        "database": str(database),
        "feeds": ["https://example.invalid/feed.xml"],
        "policy": {"version": "fixture", "weights": {}},
    }), encoding="utf-8")

    def fetcher(_):
        return _candidate("b", "other"), _candidate("a", "research")

    monkeypatch.setattr(cli, "ingest_ranking_run", partial(ingest_ranking_run, fetcher=fetcher, now=NOW))
    ranked = cli.run(str(config))
    assert [(item["candidate_id"], item["position"]) for item in ranked] == [("a", 1), ("b", 2)]
    run_id = ranked[0]["run_id"]
    assert all(item["run_id"] == run_id for item in ranked)
    store = Store(database)
    try:
        run = store.get_ranking_run(run_id)
        assert [item["candidate_input_sha256"] for item in ranked] == [
            member.snapshot.sha256 for member in run.members
        ]
        assert store.connection.execute("SELECT COUNT(*) FROM impressions").fetchone()[0] == 0
    finally:
        store.connection.close()


def test_empty_acquisition_has_no_store_writes(monkeypatch):
    store = Store()
    monkeypatch.setattr(source_config, "fetch_feed", lambda *_args, **_kwargs: ())
    policy = Policy(version="empty", weights={})
    try:
        assert ingest_ranking_run([RssSource("synthetic")], policy=policy, store=store, now=NOW) is None
        assert ingest_sources([RssSource("synthetic")], policy=policy, store=store, now=NOW) == ()
        assert ingest_feeds(["synthetic"], policy=policy, store=store, now=NOW) == ()
        for table in ("candidates", "rankings", "ranking_runs", "ranking_inputs"):
            assert store.connection.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0
    finally:
        store.connection.close()


@pytest.mark.parametrize("entrypoint", ["run", "sources", "feeds"])
def test_default_acquisition_propagates_source_policy_time_and_store(entrypoint, monkeypatch):
    store = Store()
    calls = []
    policy = Policy(version="explicit-policy", weights={"topic_affinity": 1.0},
                    topic_affinity={"research": 0.75})

    def fetch(url, *, http=None):
        calls.append((url, http))
        return (_candidate("fixture", "research"),)

    def wrong_active(_policy):
        raise AssertionError("default ingestion must use its supplied policy")

    monkeypatch.setattr(source_config, "fetch_feed", fetch)
    monkeypatch.setattr(store, "active_ranking_policy", wrong_active)
    try:
        if entrypoint == "run":
            run = ingest_ranking_run([RssSource("synthetic")], policy=policy, store=store, now=NOW)
            ranked = tuple(member.ranked for member in run.members)
        elif entrypoint == "sources":
            ranked = ingest_sources([RssSource("synthetic")], policy=policy, store=store, now=NOW)
        else:
            ranked = ingest_feeds(["synthetic"], policy=policy, store=store, now=NOW)
        assert calls == [("synthetic", None)]
        [item] = ranked
        assert (item.candidate.id, item.score, item.policy_version, item.ranked_at) == (
            "fixture", 0.75, "explicit-policy", NOW,
        )
        assert store.connection.execute("SELECT count(*) FROM ranking_runs").fetchone()[0] == 1
        assert store.connection.execute("SELECT count(*) FROM candidates").fetchone()[0] == 1
    finally:
        store.connection.close()


@pytest.mark.parametrize("entrypoint", ["run", "sources", "feeds"])
def test_default_time_is_captured_before_acquisition(entrypoint, monkeypatch):
    events = []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            events.append("clock")
            return NOW

    def fetch(_url, *, http=None):
        events.append("fetch")
        return (_candidate("fixture", "research"),)

    monkeypatch.setattr(ingest, "datetime", Clock)
    monkeypatch.setattr(source_config, "fetch_feed", fetch)
    store = Store()
    try:
        policy = Policy(version="clock", weights={})
        if entrypoint == "run":
            run = ingest_ranking_run([RssSource("synthetic")], policy=policy, store=store)
            assert run.evaluated_at == NOW
            [item] = [member.ranked for member in run.members]
        elif entrypoint == "sources":
            [item] = ingest_sources([RssSource("synthetic")], policy=policy, store=store)
        else:
            [item] = ingest_feeds(["synthetic"], policy=policy, store=store)
        assert events == ["clock", "fetch"]
        assert item.ranked_at == NOW
    finally:
        store.connection.close()
