# Architecture

[Work through a ranking and replay it in memory](architecture-guide.md)

## Boundary

The Personal Algorithm is a single-user recommendation control plane. It discovers candidate objects from independently implemented sources, ranks them under an explicit user-owned policy, presents an explanation with every ranking, and records semantically meaningful feedback.

## Core contracts

### Candidate

Minimum portable representation of something the algorithm may recommend.

```text
id
source
source_id
canonical_url
title
author?
summary?
published_at?
discovered_at
content_type
topics[]
metadata{}
provenance{}
```

Adapters may retain source-specific metadata, but core ranking must not require every source to implement every optional field.

### RankedCandidate

```text
candidate
score
ranker
policy_version
explanation
ranked_at
```

### Explanation

An ordered set of signed score contributions plus human-readable evidence.

```text
final_score
contributions[]:
  feature
  value
  weight
  contribution
  reason
```

A ranker that cannot explain its output may exist experimentally, but it should not become the reference ranker.

### Interaction

Explicit feedback is richer than a click.

Initial vocabulary:

```text
opened
skimmed
finished
saved
cited
shared
learned
already_knew
disagreed
misleading
irrelevant
more_like_this
less_like_this
```

Implicit telemetry should be separately identified rather than masquerading as explicit preference.

## Components

### Sources

A source adapter emits Candidates. Sources include RSS/Atom, arXiv, GitHub,
public YouTube and Bluesky feeds, authorized [X timeline reads](sources.md#x-following-timeline),
owner-selected links and experimental local [account views](sources.md#account-views).
A Google grant lets the owner choose channels to follow.
The public uploads adapter fetches their videos independently of that grant.

### Store

Single-user deployments should begin with SQLite. Raw source payloads may optionally be retained separately. Every transformed record retains provenance.

### Ranker

The deterministic reference ranker combines recency, topic affinity and source
affinity using the active policy. It persists the final score and each contribution.

### Policy

Policy is versioned configuration. A natural-language interface may propose a patch, but the resolved patch must be inspectable before application.

### Learner

The [offline preference replay](preference-replay.md) reduces frozen explicit
feedback into a candidate policy and compares two reference rankings.

## Implementation status

| Surface | Current code and qualification |
| --- | --- |
| Reference ranking and explanations | Generated runs and explanations are stored and replayed from exact candidate and policy snapshots. See [the ranking contracts](contracts.md#rankingrun-and-impression). |
| Feedback storage | The private API can record a feedback event linked to a confirmed impression. See [Interaction](contracts.md#interaction). |
| Preference replay | The local command checks frozen inputs and verifies checkpoints before comparing candidate and baseline rankings. Synthetic tests cover the reducer and local file lifecycle. |
| Archive and provider lifecycle | The [application runbook](application.md) covers private archive bootstrap and provider connection state. |
| Policy promotion and rollback | [Local policy promotion](policy-promotion.md) checks the operator approval, reproduced evaluation and source permissions before switching local ingestion. Hosted behavior has its own qualification. |
| Deployment | [Instance authentication](instance-auth.md) describes the hosted owner boundary and its release and runtime evidence. |

### Presentation

After storing the reference run, the [mobile feed](ui.md) applies a
[personal score](contracts.md#feed-presentation-and-publication) using owner
ratings and available home-page order. It rotates comparable cards across
sources separately for the full pool and the latest account views.
The browser filters by topic or platform, applies
global ratings and steers the remaining queue with swipes. When new cards
arrive, it can replace the unseen portion from a later run. Each shown card
keeps its original run ID. Public pins point to independently published
snapshots. Public pages read only profile and share records.

## Privacy boundary

The repository may contain example profiles but never requires users to commit:

- OAuth/API credentials
- browsing or consumption history
- interaction logs
- private embeddings
- personal profile text
- imported platform archives

## Extension boundary

Source adapters and rankers should eventually be discoverable plugins. Core should remain useful with no model API and no GPU.

## Deferred questions

- embedding model and representation
- policy DSL
- ranking evaluation protocol
- source plugin packaging
- historical HPI/Dogsheep bridge
- authentication for public-host/private-use deployments
- federation / recommendation exchange
