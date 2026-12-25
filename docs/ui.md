# Mobile feed and public sharing

Open `/app/` on the [local or hosted application](application.md#start-and-verification).
The feed starts empty on a new database. The local Edge extension adds
experimental account views to the regular feed.

## My feeds

1. Check [site permissions and limitations](sources.md#account-views). Use
   this feature only where you have permission for automated access.
2. In the signed-in Edge profile on your TPA computer,
   [load the extension unpacked](https://learn.microsoft.com/en-us/microsoft-edge/extensions/getting-started/extension-sideloading)
   from the repository's [edge folder](../edge/). Reload
   [the local feed](http://127.0.0.1:8000/app/) at this exact address.
3. Choose **My feeds**. Select permitted sites and tap **Build my feed**.
   Edge asks for access to each selected host on first use. The choices
   persist in this browser. TPA stays open while temporary, muted tabs load.
4. Browse **For You**. Each check can return up to 20 recognized posts per
   home page. **Home #** shows the order among the recognized posts from
   that source. **Why this?** shows how TPA adjusted the score.

**Tune → Hide from For You** accepts comma-separated text to match against
creators, titles, summaries and topics. Filters persist in this browser.
**Open media as I swipe** opts this tab into loading the current post or
player on a new build and when you move between For You cards. Players
can start with sound and register activity with the provider. Reloading TPA
turns the option off.

Tap **Refresh** in **For You** to check the selected sites again. TPA keeps
the current card playing and updates the queue ahead. Check **My feeds** for
per-site results. Sign-in or verification may require your attention. If no
site returns usable posts, the previous selection stays available.

Uncheck a site to skip it next time. Revoke its permission in Edge extension
settings to remove access. Earlier cards remain in private storage. **Mix**
and the **Feed** footer show the broader pool. Before the first successful
build, **Social** groups existing YouTube, TikTok, Instagram and X cards.

## Connections

For other sources, choose **Sources → Connections** or **My feeds →
Subscriptions & official connections**. The
[optional account connections](application.md#local-social-connections)
use separate provider grants.

- **YouTube** — Enter a channel ID, preview a Takeout `subscriptions.csv`, or
  connect Google and choose **Load subscriptions**. Search the loaded channels
  or request the next 50. **Follow selected** fetches public uploads and saves
  the channel IDs locally. Your subscriptions on YouTube stay unchanged.
- **X / Twitter** — Connect X and choose **Read latest 25** to check the
  [following timeline](sources.md#x-following-timeline). Connecting and reading
  can use API credits. You can also add links or import likes and bookmarks.

Outside **For You**, **Refresh** checks public follows and configured sources.
**Sources → Add links** supports [selected links and exports](sources.md#selected-links).
YouTube uploads and X reads have separate, optional 15-minute checks.
Each timer runs only in the visible tab, stops on error and resets on
reload. Enable X checks in one tab to avoid paying for repeated requests.
New arrivals can join Mix without interrupting the current card.
Saved stays fixed until reopened.

### Send a post from Edge

The [extension](#my-feeds) also offers an optional single-post shortcut.
Keep the local feed open in that Edge profile. Right-click a supported
post page or direct link and choose **Send post to Personal Algorithm**.
Only the cleaned post URL goes to your private feed.
The badge shows `+1` for a new card, `0` for a duplicate or `!` if delivery
could not be confirmed. This action never publishes a share.

## Browse and steer

| Control | Effect |
| --- | --- |
| Mix, Comedy, Politics, Science, Tech | Filter the current pool. English keywords, URL paths and tags may place a card in several feeds. Assign a feed during intake for unlabeled links. |
| Swipe up or down | Go forward or back. The mouse wheel and up/down arrows work too. |
| Swipe right or left | Show more or less similar material over the next eight forward steps. The arrow buttons and keys work too. |
| Heart or Dislike | Rate across feeds and restarts. Tap again to clear locally. These votes influence similar recommendations. |
| Save | Keep a private bookmark in Saved. |
| Why this? | Compare the base and TPA scores, rating evidence, provider position and swipe effects. |
| Tune | Adjust the default source weights and rerank. Configured or approved policies take precedence. |

The app [selects and mixes up to 500 cards](contracts.md#feed-presentation-and-publication)
across sources. Each impression records only the card shown. The default
policy scores recency up to one point and source preference from −0.5 to +0.5.
TPA then applies your ratings to posts by the same creator or on similar
topics and channels. A
fresh **For You** queue prioritizes unrated posts. Other feeds put likes
first. Dislikes go last. Swipe steering counts shared
tags, creator and channel matches, with a source fallback for unlabeled items.
The remaining queue favors or defers matches, preserving the original order on
ties. Switching feeds or reloading clears the temporary signals. Neither
ratings nor swipes modify the stored reference policy.

Account-view titles keep you in TPA. Other titles link to their original pages.
Thumbnails may load from YouTube or Bluesky when you view a card.
**Play** and **View post** contact the provider. Availability, login and player
restrictions vary.
When a frame consumes a gesture, use the arrows below it or close the frame.

Ratings on account-view cards stay in TPA. A page visit or playback
can still influence a provider's recommendations. The separate
[YouTube like option](application.md#youtube-discovery) requires a write
grant and confirmation on eligible cards. Dislikes and clearing a rating
are always local.

## Share and pin

1. Choose **Share** on a card or **Share link** for any supported HTTP(S) URL.
2. Check the full destination and edit the public title and note. Remove sensitive
   parameters. The private summary stays private.
3. Optionally select a Top 8 slot and confirm replacement of an existing pin.
4. Choose **Create public shortlink**. Copy the resulting `/s/{slug}` URL or use
   the system share sheet where supported. Anyone with the URL can open the page
   on a reachable instance. A local URL only works on the same machine.
5. In **My page**, set a display name, introduction and color theme. Move or
   unpin a share without breaking its link. **Revoke** removes the page and any
   pin. Third-party caches and copies may remain.

The public homepage lists only current pins. An identical URL, title and note
reuse the existing link and preserve any existing pin unless a new slot is chosen.
The preview uses the owner-approved text, domain and supported provider media.
The server does not fetch arbitrary destinations or scrape their metadata.

## Data-first onboarding

**Sources** links to the private onboarding and connections pages. The library
at `/app/library` shows retained archives and normalized event counts. The browser
drives GitHub bootstrap one checkpoint at a time. Keep that page open while importing.

The onboarding page explicitly optimizes for data yield per owner action:

- one OAuth connection when it unlocks useful current/ongoing data;
- one provider archive request when the export is richer than the API;
- zero-login uploads for data already present on the owner's devices.

Raw archives are content-addressed and retained outside the SQLite snapshot. The page can accept multiple files from split exports and records provider hints plus archive manifests before provider-specific parsers exist.

GitHub authorization now constructs its callback URL from the current request and returns directly to onboarding, which automatically starts the finite GitHub history bootstrap after successful authorization.
