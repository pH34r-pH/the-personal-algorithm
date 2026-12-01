---
schema_version: 1
document_id: the-personal-algorithm/reference-ranking
role: feature
feature_id: reference-ranking
revision: 1
target_status: mature-complete-product
approval_status: proposed
artifact_acceptance: candidate-review
delivery_status: designed-only
delivery_evidence: []
qualifiers: [living-spec-paradigm, brownfield-characterized]
---

# Reference ranking: the inspectable baseline ranker

This feature characterizes how one candidate is scored against a policy by the reference ranker. It describes `src/personal_algorithm/ranking.py` and the core value objects and number validation in `src/personal_algorithm/models.py` as they behave today. Frozen ranking runs and their replay, the serialization of policies and rankings, storage, acquisition, personal-event import, the API and UI, and every provider and deployment concern are outside this specification and keep their existing authority, including `src/AGENTS.md`.

## Product description

The application recommends from a candidate pool using a baseline that a person can read end to end. Each candidate gets a score that is the sum of three weighted features: how well its topics match the topics the owner configured, how much the owner prefers its source, and how recent it is. Nothing is learned and nothing is hidden: the score comes with an explanation that lists each feature's value, its weight, its contribution and a fixed sentence saying what the feature means.

A policy is just three small maps of names to numbers plus a version label. The ranker refuses any number that is not finite, so a scoring run can never silently produce a meaningless score, and it never modifies the policy or the candidate it is given. The ranker is deliberately replaceable: other rankers can be written against the same candidate, policy and explanation shapes.

## Actors and acceptance scenarios

| Story | Actor and outcome | Independent acceptance scenarios |
| --- | --- | --- |
| RR-US1 | The owner understands why something ranked where it did | AS1: every ranking lists the three features with value, weight, contribution and reason. AS2: the final score equals the sum of the contributions. AS3: a feature with no weight contributes nothing. |
| RR-US2 | The owner tunes the policy | AS1: raising a topic's affinity raises the score of candidates with that topic. AS2: a negative weight lowers the score. AS3: an unrecognized topic or source contributes nothing. |
| RR-US3 | The owner is protected from nonsense | AS1: non-finite, boolean, text or blank-named entries in any map are refused. AS2: a score that overflows is refused. AS3: a timestamp without a time zone is refused. |
| RR-US4 | A maintainer can rely on the ranker as a pure function | AS1: the same inputs and time give the same ranking. AS2: the policy and the candidate are never modified. AS3: the value objects cannot be changed after creation. |

## Functional requirements

| ID | Required observable behavior |
| --- | --- |
| RR-FR-001 | The reference ranker is named `reference-v0`. A ranking carries that name, the policy's version label, the candidate and the time of the ranking. The time is the one supplied, or the current UTC time when none is supplied. |
| RR-FR-002 | The weights, the topic affinities and the source affinities of a policy are each checked before ranking, in that order, and the first invalid one is reported. A map must be a dictionary, otherwise the error is a type error; every key must be a text that is not blank and every value must be an integer or a float that is finite, otherwise the error is a value error. Booleans, text, null, lists, other numeric types, infinities, not-a-number and integers too large to convert are all refused. Both error messages read `<map name> must map names to finite numbers`. Values are used as floating-point numbers. |
| RR-FR-003 | The topic affinity feature of a candidate is the highest affinity the policy configures among the candidate's topics, counting a topic the policy does not mention as zero, and zero when the candidate has no topics. Topic names match exactly, including case. |
| RR-FR-004 | The source affinity feature is the affinity the policy configures for the candidate's exact source name, or zero when none is configured. |
| RR-FR-005 | The recency feature is 1 at the ranking time, half after 72 hours and falls off exponentially with the age of the candidate, measured from its publication time or, when it has none, its discovery time, and is 1 for a time that lies in the future. Both the ranking time and the timestamp used must carry a time zone, or the ranking is refused with `ranking evaluation and candidate timestamps must include a timezone`; a discovery time without a zone is not examined when a publication time exists. |
| RR-FR-006 | The explanation lists the features in the order topic affinity, source affinity, recency. Each entry has the feature name, its value, its weight, a contribution equal to value times weight and a fixed reason: `matches explicitly configured topic interests`, `reflects explicitly configured source preference` and `rewards recently published or discovered candidates`. A feature the policy gives no weight has weight 0 and contributes nothing. The score and the explanation's final score are the sum of the contributions. |
| RR-FR-007 | A sum that is not finite is refused with `reference ranker produced a non-finite score`. |
| RR-FR-008 | Ranking is deterministic for a given candidate, policy and time, and does not modify the policy, its maps or the candidate, nor change the type of a number a caller put in a map. |
| RR-FR-009 | The core records are immutable once created: candidates, personal events, interactions, impressions, policies, score contributions, explanations and rankings reject attribute changes. Optional fields default to absent, empty maps and tuples are independent per instance, a personal event or candidate has no author, subject, time or payload unless given, an interaction is explicit by default, and the interaction kinds are exactly opened, skimmed, finished, saved, cited, shared, learned, already knew, disagreed, misleading, irrelevant, more like this and less like this, each equal to its lowercase text. A policy's weight for a feature it does not list is 0. |

## Success criteria

| ID | Observable measure |
| --- | --- |
| RR-SC-001 | Every independent case in the reference-ranking test contract passes. |

## Boundaries

This feature scores one candidate at a time. It does not choose which candidates exist, fetch anything, learn from interactions or reorder a list; ordering, tie-breaking, freezing a run and replaying it belong to the ranking-run feature, and turning a policy or a ranking into stored or transmitted data belongs to serialization and storage. It does not decide what a good policy is, and the weights, affinities and version label are the owner's. Source acquisition, provider import, storage, authentication, the API and UI and the deployment are specified elsewhere and keep their existing authority.
