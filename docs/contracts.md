# Public contracts

M0 establishes four portable domain contracts and one policy contract. They are Python dataclasses internally; JSON is validated at the HTTP boundary.

## Candidate

A recommendation candidate is a pointer plus enough metadata to rank and explain it.

Required fields:

- `id`: stable identifier inside the Personal Algorithm instance
- `source`: adapter/source namespace
- `source_id`: source-native stable identifier
- `canonical_url`: destination for consumption
- `title`
- `discovered_at`: timezone-aware ISO-8601 timestamp
- `content_type`

Optional fields include author, summary, publication time, topics, arbitrary source metadata, and provenance.

The canonical URL and provenance are first-class because the default product behavior is discovery, not third-party-content replication.

## Policy

A Policy has a version plus named feature weights and explicit topic/source affinity maps. M0's reference ranker recognizes:

- `topic_affinity`
- `source_affinity`
- `recency`

Unknown weights are harmless to the reference ranker. Future rankers may introduce additional features without changing Candidate.

## RankedCandidate and Explanation

Every reference ranking contains:

- final score
- ranker identity
- policy version
- ranking timestamp
- an Explanation

An Explanation contains every feature's raw value, policy weight, signed contribution, and human-readable reason. The final score is the sum of contributions.

Domain, JSON, and stored replay tests check that the score, explanation total,
and sum of contributions agree. Checks use relative and absolute tolerances of
`1e-12`.

## RankingRun and Impression

A generated reference run records its identifier, one UTC evaluation time,
ranker version, policy content digest, and ordered members. The context fields
are null for the non-contextual reference ranker. Results sort by descending
score and then ascending candidate ID. Each member has a 1-based position,
content-addressed candidate snapshot, score, and explanation.

Candidate and policy snapshots use canonical UTF-8 JSON with sorted keys and
finite numbers. Candidate timestamps are normalized to UTC. SQLite deduplicates
identical snapshots by SHA-256 and writes a whole generated run in one
transaction. Replay reads those snapshots and verifies the retained ordering
and explanations using the original evaluation time. A new ranking creates a
new run identity.

The standalone local API accepts a candidate list at `POST /ranking-runs` and
keeps `POST /rank` for one candidate. `GET /ranking-runs/{id}` verifies and
returns the retained result. Ranking and ingestion create generated runs.

`POST /impressions` records a presentation confirmed by the caller. It
accepts the run ID, observed candidate IDs in presentation order, and actual
presentation time. The caller can supply a stable impression ID for retries.
Reusing that ID requires the same run, order, and time. Presentation evidence
and later interactions have separate identities. Records from before this
feature retain their original evidence.
`GET /impressions/{id}` retrieves the retained presentation order after checking
its run membership and chronology.

## Interaction

Interactions are immutable feedback events. Initial explicit vocabulary:

`opened`, `skimmed`, `finished`, `saved`, `cited`, `shared`, `learned`, `already_knew`, `disagreed`, `misleading`, `irrelevant`, `more_like_this`, `less_like_this`.

Explicit feedback is distinguished from future implicit telemetry.
Feedback can supply an `impression_id`. The associated impression must have
included that candidate at or before the feedback timestamp.

## Feed presentation and publication

`POST /feed/run` selects up to 500 candidates. The latest account view takes
priority, followed by the 20 most recently discovered per source, then the
remaining cards by discovery time. Saved limits this pool to saved cards.
TPA skips invalid links and collapses identical cleaned URLs. Each card keeps
its 1-based `reference_position` and explanation from the stored run.

The [personal score](../src/personal_algorithm/taste.py) starts with the
reference score. It uses up to 500 nonzero ratings ordered by the associated
impression time, newest first. It excludes the card's own rating. Each other
rated post counts once in the strongest matching group, ordered by creator
on the same platform (0.20), topic (0.10), then broad channel (0.06). A
group adds `weight × (likes − dislikes) / (likes + dislikes + 1)`. A current
account view adds `0.04 / √provider_position` using the 1-based position among
recognized cards on that page. The response includes `personal_score` and
`personal_reasons`. Ties keep reference order.

The mixer considers the highest-ranked remaining card from each source.
A card qualifies if it trails the overall leader by at most 0.15 personal score points
and is at most 72 hours older, using publication time or discovery time when
unavailable. It favors a different creator name, then the least recently shown
source, then the personalized rank. TPA mixes the latest account selection
independently into `view_order`, a list of card IDs. The browser applies
rating groups and swipe preferences after mixing.

The owner API records a shown card with `POST /feed/seen`. A save is an
impression-linked interaction. A global rating is separate mutable state keyed by
candidate ID, with a matching impression and a value of −1, 0 or 1. A horizontal
swipe influences only the in-memory queue. Neither action rewrites a frozen run.

A share owns its destination, title and public note. A random short code identifies
that snapshot. A slot is absent or unique from 1 through 8. Profile changes apply
to all previews. There is no public join to private candidate or event data.

## Private Social endpoints

The following routes require the instance owner. Send same-origin JSON for writes.

| Route | Request and result |
| --- | --- |
| `POST /feed/views` | Local launcher only. A `sources` object maps 1–4 of `youtube`, `tiktok`, `instagram` and `twitter` to 1–20 ordered previews each. Each has a direct HTTPS `url` (512 characters maximum), optional `title` (220) and optional `author` (100). Returns the distinct card `count`. [Replacement and retention](ingestion.md#private-feed-intake) |
| `GET /feed/accounts` | Returns `configured` and `connected` flags for `google` and `x`. No live provider check. |
| `GET /youtube/choices` | Optional `cursor` requests one subscription page using the Google read grant. Returns `subscriptions` with `channel_id` and `title`, plus the next `cursor` or null. |
| `POST /youtube/choices` | Accepts `{"text":"..."}` for a [Takeout preview](sources.md#public-accounts). Returns the same shape with a null cursor. Neither preview persists choices. |
| `POST /feed/inbox` | Accepts only `{"url":"https://..."}` for a supported direct post. Returns `count` of 1 for an insert or 0 for an existing card. |
| `POST /feed/x` | Requires `{"use_api_credits":true}` and an authorized X connection. Returns the number of eligible posts as `count`. |
| `GET /feed/revision` | Returns the current candidate insertion marker as `revision`. Changes to existing rows alone leave it unchanged. |

## Boundary rules

- timestamps must carry a timezone;
- required strings must be non-empty;
- topic lists contain strings;
- policy weights and affinity values are finite numbers, including signed and zero values;
- unknown interaction kinds are rejected;
- interactions cannot reference an unknown candidate;
- malformed public input returns a client error rather than leaking persistence details.
