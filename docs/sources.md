# Source adapters

A source adapter's job is intentionally narrow: acquire or parse source-native material and emit the shared `Candidate` contract with provenance.

## Account views

[My feeds](ui.md#my-feeds) is an experimental local reader. Use it only
where the service permits automated access. Browser sign-in and an Edge
site grant alone do not establish that permission. For example,
[YouTube restricts automated access](https://www.youtube.com/static?template=terms)
and [X restricts scraping](https://x.com/en/tos). Check the applicable terms
and obtain any required written permission before selecting a site.

At your request the [extension](../edge/views.js) opens one temporary,
muted tab per selected home page in your current Edge profile. It targets
YouTube Home, TikTok For You, Instagram Home and X Home. It takes the
rendered order the page provides, without switching provider tabs or
scrolling. Site defaults, session state and layout changes can affect the
results. A page can return public recommendations or no readable posts.
Synthetic tests do not verify current layouts or any real account.

The [reader](../edge/view-cards.js) looks for direct post links in rendered
feed cards. It sends up to 20 recognized previews per site to local TPA.
The [normalizer](../src/personal_algorithm/sources/account_views.py)
keeps a clean permalink, bounded title and creator, detected hashtags,
source position and discovery time. Treat this as private data. The
browser session can expose posts with limited visibility. Review any title
and link before sharing. Loading a page or playing media may register
activity at the provider, even when TPA sends no reaction.

## Public accounts

Use **Sources** in the [feed](ui.md) or add entries to the private configuration
file's `sources` array. Each refresh requests recent public content. Following
here leaves your subscriptions on the original platform unchanged.

```json
[
  {"type": "youtube", "channel_id": "UCAAAAAAAAAAAAAAAAAAAAAA"},
  {"type": "bluesky", "handle": "author.example", "max_results": 25}
]
```

Replace these synthetic identifiers with a channel ID or handle. The adapters
accept a requested maximum of 1–100 and default to 25. YouTube uses the channel
Atom feed. Bluesky uses the public author feed, including reposts and excluding
replies. Each response is limited to 4 MiB. The UI sends identifiers only to
fixed provider origins. Keep custom RSS URLs in trusted configuration.

The [YouTube picker](ui.md#connections) can preview an English Takeout
`subscriptions.csv` containing `Channel Id,Channel Url,Channel Title`. The
preview accepts up to 2 MiB and 10,000 rows. It checks each channel ID against
its YouTube URL and keeps the first title per ID. The standalone preview
does not retain the file. Uploading a full archive follows the separate
[archive retention rules](application.md#available-intake-routes).

## X following timeline

A connected owner can request one page of up to 25 recent posts from the
[reverse chronological timeline](https://docs.x.com/x-api/users/get-timeline).
The adapter keeps only posts with a confirmed public author and skips withheld
posts and accounts. The card stores the post ID, author, link, bounded text,
hashtags and publication time under source `twitter`.

After storing cards, the instance remembers the newest accepted post ID per
account and requests newer posts next time. It does not page backwards.
More than 25 arrivals between checks can leave gaps. Requests can consume
[X API credits](https://docs.x.com/x-api/getting-started/pricing), including
when filtering leaves few usable cards.

## Selected links

**Sources → Add links** accepts YouTube, TikTok, Instagram, Facebook, Reddit, Twitter/X,
Bluesky and other HTTP(S) links. For batches choose a UTF-8 file or paste up
to 500 records and 2 MiB. Use one link per line, a CSV with `url,title,summary`,
or a JSON array of links or equivalent objects. A malformed record rejects
the batch. Repeated candidate IDs update the same private card.

Direct YouTube videos, TikTok videos or photos, Instagram posts or reels and
X statuses use provider IDs so alternate links point to the same card.
The [Edge menu](ui.md#send-a-post-from-edge) sends a cleaned HTTPS permalink
for one of these posts. It does not read page content, cookies or browsing
history. Short redirects and profile pages are outside this menu's scope.

The importer also recognizes these selected record shapes.

| Source | Input |
| --- | --- |
| YouTube | Playlist CSV with a Video ID column |
| TikTok | Like List and Favorite Videos JSON lists with links |
| Instagram | Saved media and media likes with href fields |
| Facebook | Saved items with external links |
| Reddit | CSV permalinks, including relative post paths |
| Twitter/X | Like or bookmark records with tweet IDs, including supported YTD wrappers |
| Bluesky | Post URIs and like records with a subject URI |

Export formats vary. Select the relevant file, not a complete ZIP. No script is
executed. Raw archive retention and ingestion of selected links are separate.
Private messages, searches and historical events do not automatically enter the feed.

## RSS / Atom

RSS and Atom are the first M1 source because they are open publishing protocols, broadly deployed, low-friction for self-hosters, and do not require a platform account.

The adapter:

- supports RSS and Atom through one contract;
- generates stable local IDs from feed URL + source-native entry ID;
- preserves the canonical entry URL;
- maps categories/tags into candidate topics;
- preserves feed URL and detected format as provenance;
- separates parsing from network fetching so tests are hermetic;
- follows ordinary HTTP redirects and fails closed on HTTP/parser errors.

The adapter does not mirror linked page contents. It ranks feed metadata and points consumption back to the canonical source.

Future source adapters should preserve this boundary wherever practical.

For proposed platform discovery, owner-controlled ranking, and observational experiments,
see [Platform discovery and user-owned ranking](platform-discovery-strategy.md). That
document describes research and proposed work, not currently deployed functionality.
