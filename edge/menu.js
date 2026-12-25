"use strict";
importScripts("view-cards.js", "views.js");

const feed = "http://127.0.0.1:8000/app/";
const targets = [
  "https://*.youtube.com/watch?*", "https://*.youtube.com/shorts/*",
  "https://*.youtube.com/live/*", "https://youtu.be/*",
  "https://*.tiktok.com/@*/video/*", "https://*.tiktok.com/@*/photo/*",
  "https://*.instagram.com/p/*", "https://*.instagram.com/reel*/*",
  "https://*.instagram.com/*/p/*", "https://*.instagram.com/*/reel*/*",
  "https://*.x.com/*/status/*", "https://*.twitter.com/*/status/*"
];

chrome.runtime.onInstalled.addListener(() => {
  const title = "Send post to Personal Algorithm";
  chrome.contextMenus.create({id:"post-link", title, contexts:["link"], targetUrlPatterns:targets});
  chrome.contextMenus.create({id:"post-page", title, contexts:["page"], documentUrlPatterns:targets});
});

// Rebuild just the public permalink, dropping tracking, fragments and playlist context.
function permalink(raw) {
  if (!URL.canParse(raw)) return null;
  const url = new URL(raw);
  if (url.protocol !== "https:" || url.port || url.username || url.password) return null;
  const host = url.hostname.replace(/^www\./, "");
  const path = url.pathname;
  if (["youtube.com", "m.youtube.com", "youtu.be"].includes(host)) {
    const id = host === "youtu.be" ? path.match(/^\/([\w-]+)\/?$/)?.[1]
      : path === "/watch" ? url.searchParams.get("v")
      : path.match(/^\/(?:shorts|live)\/([\w-]+)\/?$/)?.[1];
    if (id && /^[\w-]{11}$/.test(id)) return "https://www.youtube.com/watch?v=" + id;
  } else if (host === "tiktok.com") {
    const post = path.match(/^\/(@[\w.]{1,32}\/(?:video|photo)\/\d{10,22})\/?$/);
    if (post) return "https://www.tiktok.com/" + post[1];
  } else if (host === "instagram.com") {
    const post = path.match(/^\/(?:(?!share\/)\w[\w.]{0,29}\/)?(p|reels?)\/([\w-]{1,32})\/?$/);
    if (post) return "https://www.instagram.com/" + (post[1] === "p" ? "p" : "reel") + "/" + post[2] + "/";
  } else if (["x.com", "twitter.com", "mobile.twitter.com", "mobile.x.com"].includes(host)) {
    const post = path.match(/^\/(\w{1,15}|i\/web)\/status\/(\d{1,20})(?:\/(?:photo|video)\/[1-4])?\/?$/);
    if (post) return "https://x.com/" + (post[1] === "i/web" ? "i" : post[1]) + "/status/" + post[2];
  }
  return null;
}

async function sendPost(info, tab) {
  const url = permalink(info.menuItemId === "post-link" ? info.linkUrl : info.pageUrl);
  const tabId = tab.id;
  const show = (text, title) => Promise.all([
    chrome.action.setBadgeText({tabId, text}), chrome.action.setTitle({tabId, title})
  ]);
  if (!url) return show("!", "Choose a direct video or post link.");
  try {
    const tabs = await chrome.tabs.query({url:feed});
    const target = tabs.find(t => t.url === feed);
    if (!target) return show("!", "Open " + feed + " in this profile first.");
    const result = await chrome.tabs.sendMessage(target.id, {url}, {frameId:0});
    if (result?.count === 1) return show("+1", "Added to your private feed.");
    if (result?.count === 0) return show("0", "Already in your private feed.");
  } catch {
    // A feed tab opened before installation needs a reload to receive messages.
  }
  return show("!", "Could not confirm delivery. Reload " + feed + " and retry.");
}

chrome.contextMenus.onClicked.addListener(sendPost);
