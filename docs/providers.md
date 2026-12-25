# Provider and bootstrap model

Typed sources answer **where can candidates be acquired?** Provider connections answer a different question: **what private account has this instance been authorized to access?**

The Personal Algorithm keeps those concepts separate.

Public feeds and [selected links](sources.md#selected-links) work without a
provider connection. The Google picker requests `openid` and `youtube.readonly`.
Optional [YouTube like forwarding](application.md#youtube-discovery) requires
a separately enabled write grant. Other ratings stay local.

The [X following timeline](sources.md#x-following-timeline) uses `tweet.read`,
`users.read` and `offline.access`. A requested read can refresh an expired
token. TikTok and Instagram have no OAuth connector here.

The local [account view reader](sources.md#account-views) uses the signed-in
Edge profile on demand. It needs site-specific permission and creates no
provider connection or token. The extension sends no account reactions.

## Four boundaries

### Instance authentication

Controls access to the private Personal Algorithm website. It does not imply authorization to any third-party provider.

### Provider connection

A revocable authorization grant to a third-party account. A Connection stores only an opaque `credential_ref`; token material belongs behind the CredentialStore boundary.

### Bootstrap job

A finite, explicit historical import. Bootstrap is resumable through checkpoints and should be idempotent at the imported-record boundary.

### Live source

An optional ongoing acquisition path. Completing a bootstrap must not silently enable continuous synchronization.

## Capability discovery

Providers advertise capabilities from a common vocabulary:

- sign in
- candidate discovery
- history import
- archive request
- archive import
- continuous sync

The eventual Connections UI should render these descriptors rather than contain a separate hard-coded workflow for every provider.

## Credentials

Provider passwords are never accepted.

OAuth/App tokens must not be written into:

- instance source configuration;
- candidate metadata/provenance;
- interaction/ranking databases;
- logs;
- repository files;
- portable Personal Algorithm exports.

Hosted OAuth uses [Azure Key Vault](azure-key-vault.md) for token material and
keeps opaque references in SQLite. The [local Google and X launcher](application.md#local-social-connections)
keeps credentials and connection records in memory. A connection flag reflects
stored consent. Only a provider request can confirm current access.

## Bootstrap and ranking policy

Historical imports may produce evidence for proposed interests. They must not silently mutate ranking policy. Any inferred policy change should be inspectable and explicitly accepted by the user.
