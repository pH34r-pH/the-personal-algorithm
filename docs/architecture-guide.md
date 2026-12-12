# The Personal Algorithm · Explain and replay a ranking

Why would a three-day-old article appear above one published today? Rank
two synthetic articles, inspect each contribution and change one policy
to see the order reverse. This uses the actual reference ranker and an
in-memory SQLite store. No feed, account, model or service is involved.

## Rank two articles offline

Use Python 3.11 or later with SQLite support. From the repository root,
start Python inside `src` so it can import the package directly. This
exercise uses only the standard library and the checked-out source.

```sh
cd src
python
```

Paste the following into the Python prompt. Keep this session open for
the second policy.

```python
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from personal_algorithm.models import Candidate, Policy
from personal_algorithm.ranking_runs import create_ranking_run, replay_ranking_run
from personal_algorithm.store import Store

now = datetime(2026, 1, 4, tzinfo=UTC)
old = Candidate("a", "demo", "a", "https://example.invalid/a", "Garden notes",
                now - timedelta(hours=72), "article", topics=("gardening",))
new = Candidate("b", "demo", "b", "https://example.invalid/b", "Weather",
                now, "article", topics=("weather",))
policy = Policy("v1", {"topic_affinity": 0.6, "recency": 0.4}, {"gardening": 1})
run = create_ranking_run([old, new], policy, now=now)
db = Store()
db.put_ranking_run(run)
rows = replay_ranking_run(db.get_ranking_run(run.id))
print([(r.candidate.id, round(r.score, 2)) for r in rows])
print([(c.feature, c.contribution) for c in rows[0].explanation.contributions])
```

Expect these two lines.

```text
[('a', 0.8), ('b', 0.4)]
[('topic_affinity', 0.6), ('source_affinity', 0.0), ('recency', 0.2)]
```

The [reference ranker](../src/personal_algorithm/ranking.py) multiplies each
feature by its weight and adds the contributions. With no publication time,
it measures age from discovery. Recency halves every 72 hours.

| Article | Best matching topic | Source | Recency | Score |
| --- | --- | --- | --- | --- |
| Garden notes | 1 × 0.6 | 0 | 0.5 × 0.4 | 0.8 |
| Weather | 0 × 0.6 | 0 | 1 × 0.4 | 0.4 |

## Give recency all the weight

```python
recent = replace(policy, version="v2", weights={"recency": 1})
trial = create_ranking_run([old, new], recent, now=now)
print([(r.candidate.id, round(r.score, 2)) for r in replay_ranking_run(trial)])
db.connection.close()
```

You should see `[('b', 1.0), ('a', 0.5)]`. Missing weights contribute zero.
The trial leaves the stored run unchanged. Closing the connection discards
this in-memory database. Enter `exit()` and run `cd ..` to return to the root.

If importing `personal_algorithm` fails, check that you started Python in
the directory containing [the package](../src/personal_algorithm/). If the
scores differ, use the same timezone-aware `now` for both runs and compare
the exact topic names. The [ranking specification](../spec/features/reference-ranking/index.md)
covers missing weights, ties between topic matches and time handling.

## Where a run fits

```mermaid
flowchart TD
    Feeds["Configured feed adapters"] --> Ingest["Ingest and deduplicate by candidate ID"]
    Ingest --> Run["Freeze candidates, policy and evaluation time"]
    Example["Two synthetic articles and a policy"] --> Run
    Run --> Rank["Score and explain each candidate"]
    Rank --> Ordered["Order by score, then candidate ID"]
    Ordered --> Store["SQLite ranking run"]
    Store --> Replay["Replay and compare explanations"]
    Store -->|If presentation is recorded| Impression["Impression"]
    Impression -->|Optional link| Feedback["Interaction"]
```

- [Ingestion](../src/personal_algorithm/ingest.py) collects candidates.
  The exercise supplies them directly. [Ranking runs](../src/personal_algorithm/ranking_runs.py)
  freeze the inputs, call the ranker, sort by descending score and break ties
  by ascending candidate ID. Replay checks the full ordered results.
- The [store](../src/personal_algorithm/store.py) keeps the inputs and
  explanations together. A generated ranking alone says nothing about
  what someone saw. An [impression](contracts.md#rankingrun-and-impression)
  records presented items. Linked feedback must concern one of those items.
  [Preference replay](preference-replay.md) evaluates a proposed change
  separately from [policy promotion](policy-promotion.md).
- For [real feeds](getting-started.md), the [ingestion CLI](../src/personal_algorithm/cli.py)
  opens the configured database file. The [development API](../src/personal_algorithm/api.py)
  starts with its own in-memory store by default. Restarting that API will
  not load an earlier CLI run. Keep the development server on loopback.
- The [single-owner application](../src/personal_algorithm/application.py)
  separately composes the protected UI, provider connections and archive
  imports. Raw archives stay outside the event tables. The offline exercise
  tests neither those integrations nor deployment. See the
  [architecture and implementation status](architecture.md) for their scope.
