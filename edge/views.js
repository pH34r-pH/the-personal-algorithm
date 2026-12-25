"use strict";

// Session access starts at one click in the local TPA tab. The page can select
// sources, but cannot supply destination URLs, tab IDs or code to run.
const viewHomes = Object.freeze({
  youtube:"https://www.youtube.com/",
  tiktok:"https://www.tiktok.com/foryou",
  instagram:"https://www.instagram.com/",
  twitter:"https://x.com/home"
});
const viewApp = "http://127.0.0.1:8000/app/";
const viewFailure = state => ({state, items:[]});
let viewsBusy = false;

function isViewHome(source, url) {
  return url === viewHomes[source] || (source === "tiktok" && url === "https://www.tiktok.com/");
}

function isViewLogin(source, url) {
  if (!url) return false;
  const page = new URL(url);
  return page.origin === new URL(viewHomes[source]).origin &&
    /^\/(?:accounts\/login|i\/flow\/login|login|signin)(?:\/|$)/.test(page.pathname);
}

async function collectView(source, windowId) {
  const unavailable = viewFailure("unavailable");
  if (!Object.hasOwn(viewHomes, source)) return unavailable;
  let tabId, abandoned = false;
  const giveUp = id => { if (id === tabId) abandoned = true; };
  const activated = event => giveUp(event.tabId);
  const changed = (id, change) => {
    if (id !== tabId) return;
    if ("pinned" in change || "groupId" in change || change.mutedInfo?.muted === false ||
        (change.url && change.url !== "about:blank" && !isViewHome(source, change.url)
         && !isViewLogin(source, change.url))) giveUp(id);
  };
  const managed = tab => !abandoned && !tab.active && !tab.pinned && !tab.incognito &&
    tab.windowId === windowId && tab.mutedInfo?.muted;
  const events = [
    [chrome.tabs.onActivated, activated], [chrome.tabs.onUpdated, changed],
    [chrome.tabs.onDetached, giveUp], [chrome.tabs.onMoved, giveUp]
  ];
  try {
    const blank = await chrome.tabs.create({windowId, active:false, url:"about:blank"});
    if (blank.active || blank.incognito || blank.windowId !== windowId || !Number.isInteger(blank.id)) {
      return unavailable;
    }
    tabId = blank.id;
    for (const [event, listener] of events) event.addListener(listener);
    // Muting this one blank tab before navigation prevents unexpected audio.
    const muted = await chrome.tabs.update(tabId, {muted:true});
    if (!managed(muted)) return unavailable;
    await chrome.tabs.update(tabId, {url:viewHomes[source]});

    let last = unavailable;
    const end = Date.now() + 12000;
    while (!abandoned && Date.now() < end) {
      await new Promise(resolve => setTimeout(resolve, 400));
      const tab = await chrome.tabs.get(tabId);
      if (!managed(tab)) return unavailable;
      if (tab.pendingUrl || !tab.url || tab.url === "about:blank") continue;
      if (isViewLogin(source, tab.url)) return viewFailure("sign-in");
      if (!isViewHome(source, tab.url)) return unavailable;
      // Only inspect the main, isolated document. The adapter independently
      // checks its URL again in case a navigation raced this check.
      let timeout;
      const [frame] = await Promise.race([
        chrome.scripting.executeScript({
          target:{tabId, frameIds:[0]}, world:"ISOLATED", injectImmediately:true,
          func:readViewCards, args:[source]
        }),
        new Promise(resolve => { timeout = setTimeout(() => resolve([]), end - Date.now()); })
      ]).finally(() => clearTimeout(timeout));
      if (abandoned || frame?.frameId !== 0 || !frame.result) return unavailable;
      const result = frame.result;
      // Wait for two comparable renders during hydration. No scrolling, clicks
      // or refreshes are performed by this worker or by the reading function.
      if (result.state === "sign-in" && last.state === "sign-in") return result;
      if (result.state === "ready" && last.state === "ready" &&
          result.items.length === last.items.length) return result;
      last = result;
    }
    return abandoned ? unavailable : last;
  } catch {
    return unavailable;
  } finally {
    if (tabId !== undefined) {
      try {
        const tab = await chrome.tabs.get(tabId);
        if (!abandoned && !tab.active && !tab.pinned && tab.windowId === windowId &&
            (!tab.pendingUrl || isViewHome(source, tab.pendingUrl) || isViewLogin(source, tab.pendingUrl))) {
          await chrome.tabs.remove(tabId);
        }
      } catch { /* The user may already have closed this tab. */ }
      for (const [event, listener] of events) event.removeListener(listener);
    }
  }
}

async function readViews(sources, tab) {
  const origins = sources.map(source => new URL(viewHomes[source]).origin + "/*");
  try {
    // This is the first async call, while the trusted click is still active.
    if (!await chrome.permissions.request({origins})) return {error:"permission"};
  } catch {
    // Some versions reject request() without forwarding the gesture from a
    // content script. Already-granted sites can still be read in that case.
    if (!await chrome.permissions.contains({origins})) return {error:"permission"};
  }
  const current = await chrome.tabs.get(tab.id);
  if (!current.active || current.url !== viewApp || current.windowId !== tab.windowId ||
      current.incognito || current.pendingUrl) return {error:"unavailable"};
  const entries = await Promise.all(sources.map(async source =>
    [source, await collectView(source, current.windowId)]));
  return {results:Object.fromEntries(entries)};
}

function requestViews(message, sender, reply) {
  if (message?.type !== "tpa-views" || sender.id !== chrome.runtime.id ||
      sender.frameId !== 0 || sender.url !== viewApp || sender.tab?.url !== viewApp ||
      !sender.tab.active || sender.tab.incognito || !Number.isInteger(sender.tab.id) ||
      !Number.isInteger(sender.tab.windowId)) return;
  const sources = message.sources;
  if (Object.keys(message).length !== 2 || !Array.isArray(sources) || !sources.length ||
      sources.length > 4 || new Set(sources).size !== sources.length ||
      !sources.every(source => typeof source === "string" && Object.hasOwn(viewHomes, source))) {
    reply({error:"unavailable"});
    return;
  }
  if (viewsBusy) {
    reply({error:"busy"});
    return;
  }
  viewsBusy = true;
  readViews(sources, sender.tab)
    .catch(() => ({error:"unavailable"}))
    .finally(() => { viewsBusy = false; })
    .then(reply);
  return true;
}
chrome.runtime.onMessage.addListener(requestViews);
