---
schema_version: 1
document_id: the-personal-algorithm/overview
role: overview
revision: 1
target_status: mature-complete-product
approval_status: proposed
artifact_acceptance: unspecified
delivery_status: designed-only
delivery_evidence: []
qualifiers: [living-spec-paradigm]
---

# The Personal Algorithm

The Personal Algorithm is a local-first, single-owner recommendation application: source acquisition, a deterministic and inspectable ranker, personal-event import with raw archives kept apart from the live tables, governed ranking replay and policy promotion, and a private API and UI behind hosted authentication. Its contracts live in `docs/`, the code under `src/personal_algorithm/` and its tests, and `AGENTS.md` maps them.

This living specification is onboarded one area at a time. The [reference ranker and core value objects](features/reference-ranking/index.md) are the first specified area. Every other area, including ranking runs and replay, preference replay and policy promotion, serialization, storage, acquisition, provider import and OAuth, archives, the API and UI, snapshots and deployment, is explicitly unspecified here until it is onboarded; its authority remains its existing documentation, code and tests.
