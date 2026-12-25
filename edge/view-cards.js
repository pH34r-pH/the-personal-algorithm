// Passed by value to the isolated world. Keep this function synchronous and self-contained.
function readViewCards(source) {
  const homes = {
    youtube: ["https://www.youtube.com/"],
    tiktok: ["https://www.tiktok.com/", "https://www.tiktok.com/foryou"],
    instagram: ["https://www.instagram.com/"],
    twitter: ["https://x.com/home"]
  };
  if (window !== window.top || !Object.hasOwn(homes, source) || !homes[source].includes(location.href)) {
    return {state:"unavailable", items:[]};
  }

  const rendered = el => el.checkVisibility({opacityProperty:true, visibilityProperty:true,
    contentVisibilityAuto:true}) && !el.closest('[hidden], [aria-hidden="true"], [inert]');
  const login = {
    youtube: ':is(ytd-masthead, header) a[href^="https://accounts.google.com/"]',
    tiktok: '[data-e2e="top-login-button"], [data-e2e="nav-login-button"]',
    instagram: 'a[href^="/accounts/login"], form[action^="/accounts/login"]',
    twitter: '[data-testid="loginButton"], a[href="/login"], a[href="/i/flow/login"]'
  };
  if (Array.from(document.querySelectorAll(login[source])).some(rendered)) {
    return {state:"sign-in", items:[]};
  }

  const feed = 'main, [role="main"], [role="feed"], [data-testid="primaryColumn"]';
  const article = 'article, [role="article"]';
  const cards = {
    youtube: 'ytd-rich-item-renderer, ytd-rich-grid-media, yt-lockup-view-model, ' +
      'ytd-reel-item-renderer, yt-shorts-lockup-view-model, ytd-video-renderer',
    tiktok: '[data-e2e="recommend-list-item-container"], [data-e2e="recommend-list-item"]',
    instagram: "article",
    twitter: 'article[data-testid="tweet"]'
  };
  const skip = [
    "nav", "aside", "dialog", "blockquote", '[role="navigation"]', '[role="dialog"]', '[role="complementary"]',
    '[data-testid="sidebarColumn"]', '[data-testid="suggestions"]', '[data-testid="UserCell"]',
    '[data-e2e*="comment" i]', '[data-testid*="comment" i]', '[aria-label="Comments" i]',
    '[aria-label="Messages" i]', '[data-testid="DMDrawer"]', '[data-testid="sidebar"]',
    '[data-testid="card.wrapper"]', '[data-testid="placementTracking"]',
    '[data-e2e="feed-ad"]', "[data-ad]", "ytd-ad-slot-renderer"
  ].join(",");
  const headings = {
    youtube: '#video-title, #video-title-link, h3 a, .yt-lockup-metadata-view-model__title, h3',
    tiktok: '[data-e2e="video-desc"], [data-e2e="browse-video-desc"], [data-e2e="feed-video-desc"]',
    instagram: '[data-testid="post-caption"], h1',
    twitter: '[data-testid="tweetText"]'
  };
  function text(el, limit) {
    if (!el || !rendered(el)) return "";
    // innerText alone can include transparent or aria-hidden descendants.
    const nodes = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
    let value = "";
    while (value.length < limit * 4 && nodes.nextNode()) {
      const parent = nodes.currentNode.parentElement;
      if (rendered(parent) && !parent.closest(skip)) value += nodes.currentNode.data.slice(0, limit * 4);
    }
    return value.replace(/\s+/gu, " ").replace(/[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]/gu, "")
      .trim().slice(0, limit).replace(/[\ud800-\udfff]/gu, "");
  }
  function post(link) {
    if (!URL.canParse(link.href)) return null;
    const url = new URL(link.href);
    if (url.origin !== location.origin || url.username || url.password) return null;
    const path = url.pathname;
    if (source === "youtube") {
      const id = path === "/watch" ? url.searchParams.get("v")
        : path.match(/^\/(?:shorts|live)\/([\w-]{11})\/?$/)?.[1];
      if (id && /^[\w-]{11}$/.test(id)) return [id, "/watch?v=" + id, ""];
    } else if (source === "tiktok") {
      const m = path.match(/^\/(@[\w.]{1,32})\/(video|photo)\/(\d{1,22})\/?$/);
      if (m) return [m[3], "/" + m[1] + "/" + m[2] + "/" + m[3], m[1]];
    } else if (source === "instagram") {
      const m = path.match(/^\/(?:(?!share\/)(\w[\w.]{0,29})\/)?(p|reels?)\/([\w-]{1,32})\/?$/);
      if (m) return [m[3], (m[2] === "p" ? "/p/" : "/reel/") + m[3] + "/", m[1] ? "@" + m[1] : ""];
    } else if (source === "twitter") {
      const m = path.match(/^\/(\w{1,15}|i\/web)\/status\/(\d{1,20})(?:\/(?:photo|video)\/[1-4])?\/?$/);
      if (m) {
        const user = m[1] === "i/web" ? "i" : m[1];
        return [m[2], "/" + user + "/status/" + m[2], user === "i" ? "" : "@" + user];
      }
    }
    return null;
  }

  const items = [], seen = new Set();
  const selector = cards[source] + ", " + article;
  for (const card of document.querySelectorAll(selector)) {
    if (!card.closest(feed) && !card.closest('ytd-rich-grid-renderer, [data-e2e="recommend-list"]')) continue;
    if (!rendered(card) || card.closest(skip) || card.parentElement?.closest(article)) continue;
    if (card.querySelector('ytd-ad-slot-renderer, ytd-display-ad-renderer, [data-ad], [data-e2e="feed-ad"]')) continue;
    const belongs = el => rendered(el) && !el.closest(skip) &&
      (!el.closest(article) || el.closest(article) === card);
    if (Array.from(card.querySelectorAll("span, small, label")).some(el =>
      /^(?:sponsored|promoted|ad|suggested for you)$/i.test(text(el, 32)))) continue;
    // Prefer the timestamp permalink over links in a caption or a quote.
    const links = Array.from(card.querySelectorAll("a[href]")).filter(link => belongs(link) &&
      !link.closest('[data-testid="tweetText"], [data-e2e="video-desc"], [data-testid="post-caption"]'));
    const timestamp = links.find(link => link.querySelector("time"));
    const identity = (timestamp && post(timestamp)) || links.map(post).find(Boolean);
    if (!identity || seen.has(identity[0])) continue;
    const [id, path, handle] = identity;
    const first = css => Array.from(card.querySelectorAll(css)).find(belongs);
    const title = text(first(headings[source]), 220);
    let author = handle;
    if (source === "youtube") {
      author = text(first('ytd-channel-name a, #channel-name a, a[href^="/@"], a[href^="/channel/"]'), 100);
    } else if (source === "instagram" && !handle) {
      const profile = links.find(link => link.closest("header") && link.origin === location.origin &&
        /^\/\w[\w.]{0,29}\/?$/.test(link.pathname));
      const name = text(profile, 100);
      if (name && name === profile.pathname.split("/")[1]) author = "@" + name;
    }
    seen.add(id);
    items.push({url:location.origin + path, title, author});
    if (items.length === 20) break;
  }
  return {state:items.length ? "ready" : "empty", items};
}
