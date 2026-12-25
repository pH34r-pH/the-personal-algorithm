"use strict";

// This isolated script runs only on the local feed. Never accept window messages.
chrome.runtime.onMessage.addListener((message, sender, reply) => {
  if (sender.id !== chrome.runtime.id || sender.tab || location.href !== "http://127.0.0.1:8000/app/") return;
  fetch("/feed/inbox", {
    method:"POST", mode:"same-origin", redirect:"error",
    headers:{"Content-Type":"application/json"}, body:JSON.stringify({url:message.url})
  }).then(response => response.ok ? response.json() : null)
    .then(data => reply({count:data?.count}))
    .catch(() => reply({}));
  return true;
});

// Cross the isolated-world boundary only for a real click on the private page.
// Send counts and per-source status to the UI. The page never supplies a target URL.
const home = "http://127.0.0.1:8000/app/";
const trigger = document.getElementById("buildViews");
const reload = document.getElementById("refresh");
const sources = ["youtube","tiktok","instagram","twitter"];
let reading = false;
const update = value => trigger.dispatchEvent(new CustomEvent("tpa-result", {detail:JSON.stringify(value)}));
function summarizeViewResults(selected, results) {
  const states = {}, pages = {};
  for (const key of selected) {
    const result = results[key];
    states[key] = result?.state || "unavailable";
    if (result?.state === "ready" && result.items.length) {
      pages[key] = result.items;
      states[key] = result.items.length;
    }
  }
  return {states, pages};
}

function canTriggerViews(event) {
  if (!event.isTrusted || reading || location.href !== home || document.hidden) return false;
  return !(event.currentTarget === reload && reload.dataset.mode !== "views");
}

async function saveViewPages(pages) {
  return fetch("/feed/views", {
    method:"POST", mode:"same-origin", redirect:"error",
    headers:{"Content-Type":"application/json"}, body:JSON.stringify({sources:pages})
  });
}

async function buildViews(event) {
  if (!canTriggerViews(event)) return;
  const selected = sources.filter(key => document.getElementById("view-" + key)?.checked);
  if (!selected.length) return update({error:"selection"});
  reading = true;
  try {
    const request = chrome.runtime.sendMessage({type:"tpa-views", sources:selected});
    update({pending:true});
    const data = await request;
    if (!data?.results) return update({error:data?.error || "unavailable"});
    const {states, pages} = summarizeViewResults(selected, data.results);
    if (!Object.keys(pages).length) return update({states, count:0});
    if (!trigger.isConnected || location.href !== home) return;
    const response = await saveViewPages(pages);
    if (!response.ok) return update({error:"save"});
    update({states, count:(await response.json()).count});
  } catch { update({error:"unavailable"}); }
  finally { reading = false; }
}
if (trigger && reload && window === window.top && location.href === home) {
  trigger.addEventListener("click", buildViews);
  reload.addEventListener("click", buildViews);
  trigger.dataset.attached = "true";
  trigger.dispatchEvent(new Event("tpa-ready"));
}
