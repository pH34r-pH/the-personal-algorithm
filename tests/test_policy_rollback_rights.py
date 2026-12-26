"""Synthetic evidence checks when restoring a previously promoted policy."""
import json
import sys
from datetime import datetime, timedelta

import pytest
import test_policy_promotion as promotion
import test_replay_outcomes as fixtures

from personal_algorithm import policy_promotion, preference_replay
from personal_algorithm.config import load_config
from personal_algorithm.store import Store

frozen = promotion.frozen
reviewed_sources = promotion.reviewed_sources
comparison = promotion.comparison
release = promotion.release


def prepare(release, tmp_path, *, status="ALLOW", elapsed=2, duration=timedelta(hours=1)):
    config, approval, files, now = release
    promoted = promotion._approve(tmp_path / "promotion.json", approval)
    policy_promotion._change(config, "promote", promoted, files, now)
    original = promotion._rollback(approval, promoted.sha256)
    original["decided_at"] = now.isoformat()
    rollback = promotion._approve(tmp_path / "original-rollback.json", original)
    policy_promotion._change(config, "rollback", rollback, {}, now + timedelta(seconds=1))

    decision_time = now + timedelta(seconds=elapsed)
    expiry = now + duration
    review = files["activation-source-use"].read()
    for row in review["sources"]:
        previous = row["decisions"]["derive"]
        row["decisions"] = {"derive": promotion._fixture_derive(previous, decision_time.isoformat(), status)}
        row["fresh_until"] = expiry.isoformat()
    fresh = fixtures.pin(tmp_path / "fresh-derive.json", preference_replay._json(review))
    restore = {
        **{key: approval[key] for key in policy_promotion.COMMON},
        "action": "rollback", "decided_at": decision_time.isoformat(),
        "previous_approval_sha256": rollback.sha256, "restore_approval_sha256": promoted.sha256,
        "previous_policy_sha256": approval["previous_policy_sha256"],
        "policy_sha256": approval["policy_sha256"], "activation_source_use_sha256": fresh.sha256,
    }
    pinned = promotion._approve(tmp_path / "restore.json", restore)
    reviews = {"source-use": files["activation-source-use"], "activation-source-use": fresh}
    return config, pinned, reviews, decision_time + timedelta(seconds=1), expiry, rollback


def snapshot(config):
    selected = load_config(config)
    store = Store(selected.database)
    try:
        return (store.ranking_policy_status(selected.policy), store.connection.execute(
            "SELECT action, approval_sha256, policy_sha256, valid_until FROM ranking_policy_changes ORDER BY sequence"
        ).fetchall())
    finally:
        store.connection.close()


def test_restore_requires_fresh_review_and_uses_its_shorter_expiry(release, tmp_path):
    config, approval, reviews, now, expiry, _ = prepare(release, tmp_path)
    result = policy_promotion._change(config, "rollback", approval, reviews, now)
    state, history = snapshot(config)
    assert result["result"] == "recorded"
    assert state["approval_sha256"] == approval.sha256
    assert state["valid_until"] == expiry.isoformat()
    assert [row[0] for row in history] == ["promote", "rollback", "rollback"]


@pytest.mark.parametrize("case", ["deny", "missing-historical", "missing-fresh", "substituted-historical",
                                  "substituted-fresh"])
def test_restore_rejects_denial_missing_or_substituted_reviews_without_history_change(release, tmp_path, case):
    config, approval, reviews, now, _, _ = prepare(release, tmp_path, status="DENY" if case == "deny" else "ALLOW")
    before = snapshot(config)
    if case == "missing-historical":
        del reviews["source-use"]
    elif case == "missing-fresh":
        del reviews["activation-source-use"]
    elif case == "substituted-historical":
        reviews["source-use"] = reviews["activation-source-use"]
    elif case == "substituted-fresh":
        reviews["activation-source-use"] = reviews["source-use"]
    with pytest.raises(ValueError):
        policy_promotion._change(config, "rollback", approval, reviews, now)
    assert snapshot(config) == before


def test_prior_allow_alone_cannot_restore_derived_policy(release, tmp_path):
    config, approval, _, now, _, _ = prepare(release, tmp_path, status="DENY")
    prior_only = approval.read()
    del prior_only["activation_source_use_sha256"]
    legacy = promotion._approve(tmp_path / "prior-only.json", prior_only)
    before = snapshot(config)
    with pytest.raises(ValueError):
        policy_promotion._change(config, "rollback", legacy, {}, now)
    assert snapshot(config) == before


def test_rollback_cli_does_not_renew_or_duplicate_the_original_grant(release, tmp_path, monkeypatch, capsys):
    config, approval, reviews, at, _, _ = prepare(release, tmp_path, duration=timedelta(days=2))

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz)

    monkeypatch.setattr(policy_promotion, "datetime", Clock)
    monkeypatch.setattr(sys, "argv", promotion._cli_args(config, "rollback", approval, reviews))
    for expected in ("recorded", "already-recorded"):
        assert policy_promotion.main() == 0
        assert json.loads(capsys.readouterr().out)["result"] == expected
    status, history = snapshot(config)
    assert len(history) == 3
    assert status["valid_until"] == history[0][3]


def test_approval_must_follow_intervening_transition(release, tmp_path):
    config, approval, reviews, now, _, _ = prepare(release, tmp_path, elapsed=0)
    before = snapshot(config)
    with pytest.raises(ValueError, match="after the last transition"):
        policy_promotion._change(config, "rollback", approval, reviews, now)
    assert snapshot(config) == before


def test_original_restore_cannot_move_the_review_clock_backwards(release, tmp_path):
    config, approval, files, now = release
    promoted = promotion._approve(tmp_path / "promotion.json", approval)
    policy_promotion._change(config, "promote", promoted, files, now)
    original = promotion._rollback(approval, promoted.sha256)
    earlier = datetime.fromisoformat(approval["decided_at"]) - timedelta(seconds=1)
    original["decided_at"] = earlier.isoformat()
    backdated = promotion._approve(tmp_path / "backdated.json", original)
    before = snapshot(config)
    with pytest.raises(ValueError, match="predates"):
        policy_promotion._change(config, "rollback", backdated, {}, now)
    assert snapshot(config) == before


@pytest.mark.parametrize("case", ["changed-membership", "review-expired", "promotion-expired"])
def test_reapproved_review_cannot_drop_a_source_or_revive_expired_permission(release, tmp_path, case):
    config, approval, reviews, now, expiry, _ = prepare(release, tmp_path, duration=timedelta(days=2))
    before = snapshot(config)
    if case == "changed-membership":
        review = reviews["activation-source-use"].read()
        review["sources"].pop()
        fresh = fixtures.pin(tmp_path / "partial.json", preference_replay._json(review))
        reviews["activation-source-use"] = fresh
        approval = promotion._approve(tmp_path / "partial-approval.json", {
            **approval.read(), "activation_source_use_sha256": fresh.sha256,
        })
    elif case == "review-expired":
        now = expiry
    else:
        now = datetime.fromisoformat(before[1][0][3])
    with pytest.raises(ValueError):
        policy_promotion._change(config, "rollback", approval, reviews, now)
    assert snapshot(config) == before
