# Private application composition

`personal_algorithm.application.create_private_app` is the composition root for the
hosted single-owner instance. Source capabilities described here do not establish
that a selected deployment is running this revision or has working credentials.

The application shares SQLite state, connections, bootstrap checkpoints and the raw
archive inbox between its protected API and server-rendered UI. GitHub authorization
and its credential store are constructed only when that optional provider is configured.
The landing page, health endpoint and explicitly published share pages remain
separate from owner-only routes. See the [feed walkthrough](ui.md).

## Environment and archive-only startup

`TPA_OWNER_OBJECT_ID` is required. `TPA_DATABASE` defaults to
`data/personal-algorithm.sqlite3`. `TPA_ARCHIVE_DIR` defaults to `data/archives`, and
`TPA_ARCHIVE_MAX_BYTES` defaults to 50 GiB per upload. Production should mount raw
archive storage separately from the live SQLite snapshot.

When `TPA_DATABASE_SNAPSHOT` is configured, commits copy a local SQLite backup
to a uniquely named temporary file next to the snapshot, then replace the
snapshot. Each operation removes only its own temporary file. This avoids a
shared staging filename but does not fence concurrent revisions or close the
window between a local commit and snapshot publication. A failed snapshot can
leave the local database newer than the persistent copy; do not infer safe
scale-to-zero or recovery solely from this staging behavior.

The recovery candidate checks SQLite integrity before restoring a snapshot.
When a local database already exists, startup compares both databases through
read-only connections. A difference stops startup and preserves both copies.
For a missing local database, the candidate verifies a temporary local copy
before publishing it with an atomic link in the same directory. A local database
created during staging takes precedence and must match before startup continues.

If startup requests recovery, stop writers and preserve both copies and their
sidecars before inspection. Record the deployed revision and recovery reason.
Check integrity and compare read-only copies in an isolated environment, then
have the operator choose the authoritative copy. Keep the originals available
through the restore and rollback exercise. The hosting work in
[issue #94](https://github.com/pH34r-pH/the-personal-algorithm/issues/94) owns
cross-revision fencing, remote durability, Azure Files semantics, and recovery
timing before a configuration change.

GitHub additionally requires all of:

```text
TPA_KEY_VAULT_URL
TPA_GITHUB_CLIENT_ID
TPA_GITHUB_CLIENT_SECRET
```

Missing or partial GitHub configuration disables its connection route with HTTP 503;
it does not prevent owner-authenticated archive intake. Tests can supply a credential
store explicitly instead of Key Vault. A complete configuration is not evidence that
Key Vault permissions, provider grants, callback routing or tokens currently work.
The GitHub client secret must be injected through private deployment secret references,
never committed or copied from another application's connector.

For hosted Google/YouTube, X and Spotify, configure Key Vault and each provider's
own client ID, secret and registered HTTPS callback. Use `TPA_GOOGLE_CLIENT_ID`,
`TPA_GOOGLE_CLIENT_SECRET`, `TPA_GOOGLE_REDIRECT_URI`, or the corresponding
`TPA_X_*` and `TPA_SPOTIFY_*` variables. The callback path is
`/connections/{provider}/callback` with `google`, `x` or `spotify`. Spotify
requests recently played access but does not fetch a live feed. The
[local launcher](#local-social-connections) has separate credential handling.

The private report at `/app/onboarding/readiness` lists configured providers, implemented
parsers and unimplemented capabilities. Live access remains `not_verified`. Optional
`TPA_SOURCE_REVISION` and platform `CONTAINER_APP_REVISION` values are diagnostic labels,
not an independently verified attestation of running code. No secret values are returned.

## Available intake routes

| Source | Current behavior | Important boundary |
| --- | --- | --- |
| GitHub | Optional OAuth; browser-driven repository metadata import | Not complete issue/PR/commit history or continuous sync |
| Spotify | Extended Streaming History parsing after archive upload | Other files remain retained, not normalized |
| Reddit | ZIP or standalone `comments.csv` / `posts.csv` parsing | Posts/comments snapshots only; other tables remain retained |
| Messages | Structured device JSONL with the `messages` provider hint | Explicitly sent text only; no live phone sync or recipient/attachment import |
| Google | My Activity and YouTube history JSON/HTML, and YouTube subscriptions CSV in ZIP archives | Other formats and products are retained without parsing |
| X | Optional authorized following timeline, selected post imports and raw archive retention | The full archive has no semantic parser |
| LinkedIn, Meta and other archives | Raw retention | Selected Instagram and Facebook post files use the separate [link importer](sources.md#selected-links) |

The Google importer reads selected JSON, HTML, and subscriptions CSV files directly from
ZIPs with per-member and aggregate decompression limits. HTML timestamps with unrecognized
time zones remain unknown. It does not parse arbitrary Google products or media. ZIPs with
no supported files remain stored, without being marked imported.
The upload still retains the entire original ZIP, including unparsed media and other
personal data; selecting parser inputs does not filter the retained archive.
Successful import records snapshots and provenance, not learned ranking preferences;
as with the Reddit importer, a late invalid row can leave previously committed batches.
The `events_written` count includes upserts; matching activity in multiple files is
deduplicated in storage, so it is not a count of distinct new events.

## YouTube discovery

**Sources → Connections** offers a channel ID, parsed Takeout subscriptions,
a standalone CSV preview or the authorized owner's
[YouTube subscriptions](https://developers.google.com/youtube/data/reference/rest/v3/subscriptions/list).
Listing choices does not follow channels. Following saves the selected IDs
and fetches the public uploads feed for ranking.

Both launchers default to a read-only YouTube grant. To offer the
optional [YouTube rating action](https://developers.google.com/youtube/data/reference/rest/v3/videos/rate),
set `TPA_YOUTUBE_LIKES=1`, restart and reconnect Google in **Connections**.
Review the broader `youtube.force-ssl` write grant before consenting. The
heart asks before sending a like for an eligible video. The API skips forwarding
for current [account views](ui.md#my-feeds) and cards with account-view
provenance. Local dislikes,
cleared ratings and gestures do not call Google. An unconfirmed remote write
leaves the local rating intact. Refresh an expired grant in **Connections**.
Disabling the flag stops forwarding after restart. Revoke existing grants
separately in Google account settings.

The owner-only `/youtube/` page lists imported subscription references. After Google
OAuth is configured and connected, choosing a channel fetches up to ten recent uploads
on demand through the YouTube Data API. Video links and optional embedded playback point
to YouTube. Results are transient: they are not stored as candidates or scored, and no
automatic syncing or external account interactions occur. A token that has expired must
be refreshed through the existing connection endpoint before use. The player may not
support every video, in which case the canonical YouTube link remains available.

Review YouTube's [developer policies](https://developers.google.com/youtube/terms/developer-policies)
before changing how API results are stored or ranked.

## Archive processing

The UI uses the same parser registry as the import API. Supported uploads can be parsed
immediately through the browser's subsequent import request. This is not a durable
background worker: leaving before the request is made can leave an archive retained but
not parsed. Retained supported archives have an explicit import/retry action.

Provider bootstrap also remains browser-driven. Its UI reports the actual terminal
status rather than treating every stopped job as successful. Keep the page open during
that operation. Background execution and cross-device setup recovery remain follow-up work.

## Reddit exports

[Reddit's export guidance][reddit-help] says delivery normally arrives in the Reddit
inbox, with email used in some circumstances; preparation may take up to 30 days.
Check that inbox before assuming a missing email means the export is still pending.

Upload the original ZIP, or a named supported CSV, through the private onboarding page.
The parser uses standard-library streaming CSV/ZIP readers, never extracts members to
the filesystem and never calls Reddit. It rejects unsafe member paths, links, encrypted
CSV members and selected decompressed data exceeding its safety limits (128 MiB per
CSV, 512 MiB total). These limits are independent of the raw upload limit.

Multiline Unicode text and row provenance are retained. Invalid or timezone-free dates
remain unknown instead of receiving fabricated timestamps. Identical rows have stable
snapshot identities across exports; edited rows remain distinct observations. The
existing store's upsert updates the event's provenance to the most recently imported
copy, while the original archives remain available. Import summaries count event
upserts, not necessarily newly created rows. A valid empty table can contain zero events.

Malformed data is reported as failed with a sanitized message; raw data is retained.
Previously committed batches may remain after a late failure, and a retry safely upserts
those rows. The importer has synthetic regression coverage; real account exports still
require private validation. Do not upload personal archives or account results to GitHub.

[reddit-help]: https://support.reddithelp.com/hc/en-us/articles/360043048352-How-do-I-request-a-copy-of-my-Reddit-data-and-information

## Local Social connections

The local feed works without provider credentials. For experimental
[account views](sources.md#account-views), follow the [Edge setup](ui.md#my-feeds)
instead of registering an OAuth client. To enable the separate API connections,
register a web client with each desired provider, register its exact callback
below, then set the matching environment variables privately before starting
the server. Enable the YouTube Data API for the Google project.

| Provider | Environment variables | Local callback |
| --- | --- | --- |
| [Google OAuth](https://developers.google.com/identity/protocols/oauth2/web-server) | `TPA_GOOGLE_CLIENT_ID`, `TPA_GOOGLE_CLIENT_SECRET` | `http://127.0.0.1:8000/connections/google/callback` |
| [X OAuth with PKCE](https://docs.x.com/fundamentals/authentication/oauth-2-0/authorization-code) | `TPA_X_CLIENT_ID`, `TPA_X_CLIENT_SECRET` | `http://127.0.0.1:8000/connections/x/callback` |

From **Sources → Connections**, choose **Connect Google** or **Connect X**,
approve access and return to the [connections panel](ui.md#connections). Check
[X API pricing](https://docs.x.com/x-api/getting-started/pricing) before
connecting or reading. Live account sign-ins have not been verified by the
mocked integration tests.

Local callbacks are fixed. The launcher keeps provider tokens, connection
records and pending OAuth state in memory without Key Vault. Restarting the
process requires reconnecting. Channel follows, imported cards, X progress
and ratings remain in the application database. Closing a tab stops its
optional refresh timers. It does not revoke provider grants.

## Start and verification

Run `python -m personal_algorithm.local` for the feed at
[the private home](http://127.0.0.1:8000/app/). Use a trusted single-user machine.
The launcher binds to loopback, trusts local clients and omits remote snapshot
configuration. Keep it off public networks and reverse proxies.

Set `TPA_CONFIG` to an optional trusted JSON config path to load configured sources
and policy at startup. The local launcher defaults to the database in this file.
`TPA_DATABASE` overrides it. Hosted storage always uses the application database.
Use the same private path for CLI ingestion and feed access when sharing state.
Never run a separate writer against a fenced or snapshot-managed database.

Use the following loopback development entrypoint for the standalone in-memory API.
The package commands `personal-algorithm-demo` and `personal-algorithm-ingest` run
the demo and configured ingestion, respectively. Neither starts an HTTP server.

```sh
uvicorn personal_algorithm.api:app --host 127.0.0.1 --reload
```

The container starts the owner-protected application with the following command.
Set `TPA_TRUSTED_HOST_AUTH=azure-container-apps-easy-auth` only for a configured
deployment that meets the [instance authentication](instance-auth.md) contract.

```sh
uvicorn personal_algorithm.application:app_from_env --factory --host 0.0.0.0 --port 8000 --no-access-log
```

The landing page, `/s/{slug}` preview and health probe are public. For public
shortlinks, serve those GET routes anonymously on the intended HTTPS origin.
Keep `/shares`, `/feed`, `/app` and all other private routes behind owner checks.
The UI copies links using its current origin. The hosted app disables the interactive
API docs and schema routes. The container disables Uvicorn access logs because OAuth
callback query strings contain short-lived codes and state. Configure any upstream
request logging to omit those query strings as well.

CI builds the container from source without publishing it. Published container workflow
artifacts contain image identifiers. The test report workflows upload generated mutation
and structural-quality reports. Private archives, state databases, and credential material
belong outside the build context and report paths.

Before a real connection session, privately verify the deployed revision, owner sign-in,
origin protection, persistent storage, backup behavior and the configured provider's
callback and credential access. A passing health probe is not a completed onboarding
preflight. New OAuth grants and export requests still require the owner's provider session.
