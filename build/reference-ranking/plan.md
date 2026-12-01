---
artifact: implementation-plan
revision: 1
acceptance: candidate-review
---

# Reference ranking implementation plan

This plan owns the technical choices for the reference ranker and the core value objects. Behavior and acceptance live in the feature specification; requirements are referenced by ID. `src/AGENTS.md` and `docs/architecture.md` stay the authority for the module boundaries around them.

## Implementation targets and direct path

**Components and consumers.** `src/personal_algorithm/ranking.py` implements RR-FR-001 through RR-FR-008 as one class in a standard-library module, and `src/personal_algorithm/models.py` implements RR-FR-002 (the number validation) and RR-FR-009 as frozen dataclasses and one function. The real consumers are `src/personal_algorithm/ranking_runs.py`, which ranks every member of a frozen run and replays it with the same ranker; `src/personal_algorithm/serialization.py`, which converts policies and rankings to and from stored data; `src/personal_algorithm/demo.py`; and the existing tests `tests/test_ranking.py` and `tests/test_policy_promotion.py`.

**Current and target implementation.** The implementation is Python 3.11 or later using `dataclasses`, `datetime`, `enum` and `math` from the standard library. This is the accepted implementation decision; no port is planned.

**Reuse.** `math.exp` and `math.isfinite` provide the decay and the finiteness checks, and `dataclasses` with `frozen=True, slots=True` provide the immutable records.

**Direct path and state.** `rank` takes a candidate, a policy and an optional time. It validates a copy of each of the three maps into floats, computes the three feature values, multiplies each by its weight, sums the contributions, checks the sum is finite and returns an immutable ranking with its explanation. It holds no state, reads the clock only when no time is given and never fetches or stores anything. The recency decay constant is `ln 2 / 72` per hour, written out as a literal.

**Layer dispositions.**

| Layer | Disposition | Duty |
| --- | --- | --- |
| Number validation | Retain | Finite, named numbers for every policy map (RR-FR-002). |
| Features and explanation | Retain | Topic, source and recency values, contributions and reasons (RR-FR-003 to RR-FR-007). |
| Value objects | Retain | Immutable records and the closed set of interaction kinds (RR-FR-009). |
| Ranking runs, serialization, storage, acquisition, API and UI | Preserve as an external boundary | Specified by their own modules, `src/AGENTS.md` and tests. |

**Objective and preserved acceptance.** Preserve every requirement. The ranker must stay inspectable and free of hidden state, network access and credentials, and a non-finite number must never reach a stored score; any doubt fails closed.

**Unresolved decisions and local discretion.** Local discretion covers helper names and the order of the independent feature calculations. Four observations are left to the owner and are recorded rather than changed. The explanation's reasons are fixed sentences rather than text derived from the policy, so they cannot say which topic matched. A candidate whose topics are all configured with negative affinity gets a negative topic value while an unmatched topic counts as zero, so a negative affinity only lowers a candidate that has no unmatched topic. The ranker reads the clock when no time is given, so an unstamped call is not reproducible. Weights may be negative and unbounded, so one feature can dominate the score.

## Public interface

Other code relies on these names and formats.

- **Classes and functions.** `ReferenceRanker` with the class attribute `name` and `rank(candidate, policy, *, now=None) -> RankedCandidate`; the records `Candidate`, `PersonalEvent`, `ScoreContribution`, `Explanation`, `RankedCandidate`, `Interaction`, `Impression` and `Policy` with its `weight(feature)` method; the enumeration `InteractionKind`; and `finite_number_map(value, name) -> dict[str, float]`.
- **Feature names.** `topic_affinity`, `source_affinity` and `recency` are the keys a policy's weights use and the names the explanation reports; other keys are accepted and ignored.
- **Error text.** `<map name> must map names to finite numbers` as a type error or a value error, `ranking evaluation and candidate timestamps must include a timezone` and `reference ranker produced a non-finite score`. Callers and tests match them by substring.
- **Change gate.** The `test` job of `.github/workflows/ci.yml` runs `pytest -q`, which includes the specification cases, and a step in the same job checks the specification layout and onboarding record.

## Prior-art decisions

A linear score over a few named, weighted features with an explanation per feature is the simplest ranker a person can audit, and exponential decay with a stated half-life is a standard recency feature. No code is copied.
