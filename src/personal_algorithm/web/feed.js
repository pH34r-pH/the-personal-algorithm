"use strict";
const $ = id => document.getElementById(id);
const node = (tag, text) => {
  const el = document.createElement(tag);
  el.textContent = text;
  return el;
};
const names = {youtube:"YouTube", tiktok:"TikTok", instagram:"Instagram", facebook:"Facebook",
  reddit:"Reddit", twitter:"X / Twitter", bluesky:"Bluesky", web:"Web", rss:"RSS", arxiv:"arXiv", github:"GitHub"};
let run, index = 0, saved = false, impression, shares = [], toastTimer;
const current = () => run?.items[index];
const formData = form => Object.fromEntries(new FormData(form));

function notify(message, duration = 3200) {
  clearTimeout(toastTimer);
  const bar = $("status");
  (document.querySelector("dialog[open]") || document.body).append(bar);
  bar.textContent = message;
  bar.hidden = false;
  toastTimer = setTimeout(() => bar.hidden = true, duration);
}
function handle(fn) {
  return async event => {
    event.preventDefault();
    const control = event.submitter || event.currentTarget;
    control.disabled = true;
    try { await fn(event); }
    catch (err) { notify(err.message); }
    finally { control.disabled = false; }
  };
}
async function api(path, data, method = data === undefined ? "GET" : "POST") {
  const response = await fetch(path, {method, cache:"no-store", headers:{"Content-Type":"application/json"},
    body:JSON.stringify(data)});
  if (response.status === 204) return;
  const result = await response.json().catch(() => ({}));
  if (!response.ok) throw Error(typeof result.detail === "string" ? result.detail : "Request failed. Check the input and sign-in.");
  return result;
}
function closePanel() {
  document.querySelector("dialog[open]")?.close();
}
async function openPanel(id) {
  closePanel();
  $("status").hidden = true;
  $(id).showModal();
  for (const select of $(id).querySelectorAll('select[name="channel"]')) select.value = channel === "social" ? "" : channel;
  if (id === "managePanel") await manage();
  if (id === "sourcePanel") await listSources();
  if (id === "accountsPanel") await showAccounts();
  if (id === "viewsPanel") updateViewControls();
  if (id === "tunePanel") tune();
}
for (const panel of document.querySelectorAll("dialog")) {
  const close = node("button", "×");
  close.setAttribute("aria-label", "Close");
  close.className = "close";
  close.onclick = closePanel;
  panel.prepend(close);
}
for (const button of document.querySelectorAll("[data-open]")) {
  button.onclick = handle(() => openPanel(button.dataset.open));
}
for (const id of ["add","sources","tune","manage"]) {
  $(id).onclick = handle(() => openPanel(id === "sources" ? "sourcePanel" : id + "Panel"));
}

let channel = "", pool = [], signals = [], generation = 0;
const socialSources = ["youtube","tiktok","instagram","twitter"];
const starters = {comedy:"theonion.com", politics:"politico.com", science:"science.org", tech:"arstechnica.com"};
const category = key => key.charAt(0).toUpperCase() + key.slice(1);
for (const id of ["newLink","batch","follow"]) {
  const form = $(id);
  const label = node("label", "Feed");
  const select = document.createElement("select");
  select.name = "channel";
  select.add(new Option("Detect from content", ""));
  for (const key of Object.keys(starters)) select.add(new Option(category(key), key));
  label.append(select);
  form.querySelector("button").before(label);
}

function cover(item) {
  const box = $("media");
  const art = node("div", "");
  art.className = "art " + item.platform;
  art.append(node("strong", item.platform === "web" ? item.host : names[item.platform]));
  box.replaceChildren(art);
  if (item.poster) {
    const image = new Image();
    image.alt = "";
    image.referrerPolicy = "no-referrer";
    image.onload = () => {
      if (image.naturalWidth > image.naturalHeight * 0.85 && image.isConnected) {
        image.className = "wide";
        const backdrop = image.cloneNode();
        backdrop.className = "backdrop";
        image.before(backdrop);
      }
    };
    image.onerror = () => image.remove();
    image.src = item.poster;
    box.append(image);
  }
  if (item.player || item.embed) {
    const play = node("button", item.player ? "▶  Play" : "View post");
    play.className = "play";
    play.onclick = () => {
      const frame = node("iframe", "");
      frame.title = item.title;
      frame.src = item.player || item.embed;
      frame.allow = "autoplay; encrypted-media; fullscreen; picture-in-picture";
      const stop = node("button", "×");
      stop.setAttribute("aria-label", "Close player");
      stop.className = "stop";
      stop.onclick = () => cover(item);
      box.replaceChildren(frame, stop);
    };
    box.append(play);
  }
}
function showRating(item) {
  $("like").setAttribute("aria-pressed", String(item.rating === 1));
  $("dislike").setAttribute("aria-pressed", String(item.rating === -1));
  $("likeLabel").textContent = item.rating === 1 ? "Liked" : "Like";
}
function drawEmpty() {
  if (channel === "social") {
    if (run.view_order?.length) {
      $("emptyTitle").textContent = "All posts filtered.";
      $("invitation").textContent = "Change your filters or check My feeds for new posts.";
      $("starter").textContent = "Edit filters";
      return;
    }
    $("emptyTitle").textContent = "Start your Social feed.";
    $("invitation").textContent = "Bring your YouTube, TikTok, Instagram and X home pages together.";
    $("starter").textContent = "Choose my feeds";
    return;
  }
  $("emptyTitle").textContent = channel ? `Start your ${category(channel)} feed.` : "Start with a favorite.";
  $("starter").textContent = channel ? `Follow @${starters[channel]} on Bluesky` : "Follow NASA on YouTube & @bsky.app on Bluesky";
  $("invitation").textContent = channel ? "Choose a source or tag your own links for this feed."
    : "Follow a public source or add links from your apps. Try a topic above for a suggested account.";
}
function draw() {
  const item = current();
  $("media").replaceChildren();
  $("deck").hidden = !item;
  $("empty").hidden = !!item || saved;
  $("noSaved").hidden = !!item || !saved;
  for (const tab of document.querySelectorAll("[data-channel]")) {
    tab.setAttribute("aria-pressed", String(!saved && channel === tab.dataset.channel));
  }
  $("homeFeed").setAttribute("aria-pressed", String(!saved));
  $("saved").setAttribute("aria-pressed", String(saved));
  $("social").textContent = run.view_updated ? "For You" : "Social";
  const fromViews = !saved && channel === "social" && !!run.view_updated;
  $("refresh").dataset.mode = fromViews ? "views" : "public";
  $("refresh").title = fromViews ? "Check the home pages selected in My feeds" : "Refresh public feeds";
  $("refresh").setAttribute("aria-label", $("refresh").title);
  if (!item) return drawEmpty();
  $("position").textContent = `${index+1} / ${run.items.length}`;
  $("source").textContent = `${names[item.source] || item.source} · ${item.provider_position ? "Home #" + item.provider_position : item.type}`;
  $("author").textContent = `${item.author || item.host} · ${new Date(item.date).toLocaleDateString()}`;
  $("original").textContent = item.title + (item.read_only ? "" : "\u00a0↗");
  if (item.read_only) $("original").removeAttribute("href");
  else $("original").href = item.url;
  $("summary").textContent = item.summary || (item.title.length > 90 ? "Read more…" : "");
  $("prev").disabled = index === 0;
  $("next").disabled = index === run.items.length-1;
  showRating(item);
  cover(item);
  impression = null;
  seen();
}
$("summary").onclick = () => {
  $("readTitle").textContent = current().title;
  $("readText").textContent = current().summary;
  $("readLink").href = current().url;
  $("readLink").hidden = current().read_only;
  openPanel("readPanel");
};
function seen() {
  if (!current() || impression || document.hidden || $("deck").hidden || document.querySelector("dialog[open]")) return;
  impression = api("/feed/seen", {candidate_id:current().id, run_id:current().runId})
    .catch(() => {notify("Could not record this view."); return null;});
}
document.addEventListener("visibilitychange", seen);
for (const dialog of document.querySelectorAll("dialog")) dialog.addEventListener("close", seen);

function filtered(key) {
  const personal = key === "social" && run.view_order?.length;
  const byId = new Map(pool.map(item => [item.id, item]));
  const items = personal ? run.view_order.map(id => byId.get(id)).filter(item => !muted(item)) :
    pool.filter(item => key === "social" ? socialSources.includes(item.source) :
      !key || item.channels.includes(key));
  // This is a presentation preference. Preserve the frozen score and tie order.
  // Already-liked recommendations remain in Mix and Saved. Surface new ones first here.
  if (personal) items.sort((a,b) => (a.rating !== 0) - (b.rating !== 0) || b.rating - a.rating);
  else items.sort((a,b) => b.rating - a.rating);
  items.forEach((item, i) => { item.base = i; item.boost = 0; });
  return items;
}
function selectFeed(key) {
  channel = key;
  signals = [];
  index = 0;
  run.items = filtered(key);
  draw();
}
function setPool(result) {
  run = result;
  pool = result.items;
  for (const item of pool) {
    item.runId = result.run_id;
    item.policyVersion = result.policy.version;
  }
}
async function load(showSaved = false, key = channel) {
  const ticket = ++generation;
  const result = await api("/feed/run?saved=" + showSaved, {});
  if (ticket !== generation) return;
  setPool(result);
  saved = showSaved;
  if (key === null) key = pool.some(item => socialSources.includes(item.source)) ? "social" : "";
  selectFeed(saved ? "" : key);
}
// Refresh just the unseen tail. A playing frame and its impression stay mounted.
let checking = null;
async function checkInbox(force = false) {
  if (checking && !force) return;
  while (checking) await checking;
  if (document.hidden || saved || !run) return;
  checking = refreshTail(force);
  try { await checking; } finally { checking = null; }
}
async function refreshTail(force) {
  const ticket = generation;
  if (!force && (await api("/feed/revision")).revision === run.revision) return;
  if (ticket !== generation) return;
  const result = await api("/feed/run", {});
  if (ticket !== generation || saved) return;
  const watched = current() ? run.items.slice(0,index+1) : [];
  const ids = new Set(watched.map(i => i.id));
  const oldIds = new Set(run.items.map(i => i.id));
  const firstView = !run.view_updated && result.view_updated && channel === "social";
  setPool(result);
  if (firstView) return selectFeed("social");
  const fresh = filtered(channel).filter(item => !ids.has(item.id));
  const added = fresh.filter(item => !oldIds.has(item.id)).length;
  run.items = watched.concat(fresh);
  if (!watched.length) draw();
  else {
    reorderRemaining();
    $("position").textContent = `${index+1} / ${run.items.length}`;
    $("next").disabled = !fresh.length;
  }
  if (added && !document.querySelector("dialog[open]")) notify(`${added} new in your queue`);
}
const checkVisible = () => checkInbox().catch(() => $("syncStatus").textContent = "Waiting for the local feed.");
document.addEventListener("visibilitychange", checkVisible);
window.addEventListener("focus", checkVisible);
setInterval(checkVisible, 12000);
for (const tab of document.querySelectorAll("[data-channel]")) {
  tab.onclick = handle(() => {
    if (saved || !run) return load(false, tab.dataset.channel);
    selectFeed(tab.dataset.channel);
  });
}
$("homeFeed").onclick = handle(() => load(false, ""));
$("saved").onclick = handle(() => load(true));

function reorderRemaining() {
  const tail = run.items.splice(index+1);
  for (const item of tail) {
    item.boost = signals.reduce((sum,s) => {
      const overlap = s.keys.filter(key => item.steering.includes(key)).length;
      return sum + s.direction * overlap;
    }, 0);
  }
  tail.sort((a,b) => b.boost - a.boost || a.base - b.base);
  run.items.push(...tail);
}
function step(delta) {
  if (!run?.items[index+delta]) return;
  if (delta > 0 && signals.length) {
    signals = signals.filter(s => --s.left > 0);
    reorderRemaining();
  }
  index += delta;
  draw();
  openCurrentMedia();
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
    $("card").animate([{transform:`translateY(${delta*42}%)`,opacity:.5},{transform:"none",opacity:1}],
      {duration:210,easing:"ease-out"});
  }
}
function steer(direction) {
  if (!current()) return;
  if (!run.items[index+1]) return notify("End of feed. Refresh for new cards.");
  signals.push({keys:current().steering, direction, left:9});
  step(1);
  notify((direction > 0 ? "More" : "Less") + " like this · next 8 cards");
}
$("prev").onclick = () => step(-1);
$("next").onclick = () => step(1);
$("less").onclick = () => steer(-1);
$("more").onclick = () => steer(1);
document.addEventListener("keydown", e => {
  if (document.querySelector("dialog[open]") || e.altKey || e.ctrlKey || e.metaKey) return;
  const action = {ArrowDown:"next", ArrowUp:"prev", ArrowLeft:"less", ArrowRight:"more"}[e.key];
  if (action) { e.preventDefault(); $(action).click(); }
});
let wheelTime = 0;
$("deck").addEventListener("wheel", event => {
  if (event.ctrlKey || Math.abs(event.deltaY)<8) return;
  event.preventDefault();
  if (Date.now()-wheelTime > 320) step(Math.sign(event.deltaY));
  wheelTime = Date.now();
}, {passive:false});
let start;
const card = $("card");
card.addEventListener("touchstart", e => {
  start = e.touches.length === 1 ? e.touches[0] : null;
}, {passive:true});
card.addEventListener("touchmove", e => {
  if (!start) return;
  const dx = e.touches[0].clientX - start.clientX;
  const dy = e.touches[0].clientY - start.clientY;
  if (e.cancelable && Math.max(Math.abs(dx), Math.abs(dy)) > 10) e.preventDefault();
  const vertical = Math.abs(dy) > Math.abs(dx);
  $("gesture").hidden = vertical || Math.abs(dx) < 25;
  $("gesture").textContent = dx > 0 ? "More like this →" : "← Less like this";
  card.style.transform = vertical ? `translateY(${dy*.45}px)` : `translateX(${dx*.17}px)`;
}, {passive:false});
function release() {
  start = null;
  card.style.transform = "";
  $("gesture").hidden = true;
}
card.addEventListener("touchcancel", release);
card.addEventListener("touchend", e => {
  if (!start) return;
  const dx = e.changedTouches[0].clientX - start.clientX;
  const dy = e.changedTouches[0].clientY - start.clientY;
  release();
  if (Math.max(Math.abs(dx), Math.abs(dy)) < 48) return;
  if (e.cancelable) e.preventDefault();
  if (Math.abs(dy) > Math.abs(dx)) step(-Math.sign(dy));
  else steer(Math.sign(dx));
}, {passive:false});

function shouldSendYoutubeLike(item, rating) {
  if (item.read_only || rating !== 1 || !run.youtube_likes || item.platform !== "youtube" || !item.player) return false;
  return confirm("Also like this video on your connected YouTube account? Cancel keeps the rating here only.");
}
function ratingMessage(rating, pass, sent) {
  if (sent) return "Liked here and on YouTube.";
  if (pass) return "Liked here. YouTube did not confirm the like.";
  return !rating ? "Local rating cleared." : rating > 0 ? "Liked in TPA" : "Disliked across feeds · TPA only";
}
async function rate(value) {
  const item = current();
  const view = await impression;
  if (!view) throw Error("Refresh to record this card first.");
  const rating = item.rating === value ? 0 : value;
  const pass = shouldSendYoutubeLike(item, rating);
  const result = await api("/feed/rating", {candidate_id:item.id, impression_id:view.id,
    rating, send_to_youtube:pass});
  // A live merge retains the playing card, while other feeds use its newer copy.
  for (const card of [item, ...pool, ...run.items]) {
    if (card.id === item.id) card.rating = result.rating;
  }
  if (current()?.id === item.id) showRating(current());
  notify(ratingMessage(rating, pass, result.sent));
  if (!result.sent && !pass && run.view_updated && !saved) await checkInbox(true);
}
$("like").onclick = handle(() => rate(1));
$("dislike").onclick = handle(() => rate(-1));
for (const button of document.querySelectorAll("[data-kind]")) {
  button.onclick = handle(async () => {
    const item = current();
    const view = await impression;
    if (!view) throw Error("Refresh to record this card first.");
    const kind = button.dataset.kind;
    await api("/feed/feedback", {kind, candidate_id:item.id, impression_id:view.id});
    notify(kind === "saved" ? "Saved privately." : "Feedback recorded for review.");
  });
}

$("why").onclick = handle(() => {
  const item = current();
  const {final_score, contributions} = item.explanation;
  $("reason").textContent = `TPA score ${item.personal_score.toFixed(3)} · Base ${final_score.toFixed(3)} · ${item.policyVersion} · Original rank ${item.reference_position}`;
  $("topics").textContent = item.topics.length ? "Topics · " + item.topics.join(", ") : "";
  $("order").textContent = (item.provider_position ? "From the latest home view. TPA ratings stay local. " : "")
    + "Feeds · " + (item.channels.map(category).join(", ") || "Mix")
    + ". Similar scores rotate between sources, avoiding repeated creators when possible."
    + " Your rating applies across feeds. Horizontal swipes steer the next eight cards by topic, creator or source."
    + (item.boost ? " A recent swipe moved this card " + (item.boost > 0 ? "up." : "down.") : "");
  $("math").replaceChildren(...contributions.map(c =>
    node("p", `${c.feature.replaceAll("_"," ")} · ${c.value.toFixed(3)} × ${c.weight} = ${c.contribution.toFixed(3)}`)));
  for (const reason of item.personal_reasons) $("math").append(node("p", reason));
  return openPanel("whyPanel");
});
function tune() {
  if (!run) throw Error("Load a feed first.");
  $("mutedTerms").value = mutedWords.join(", ");
  const policy = run.policy;
  $("preferences").hidden = !run.editable;
  $("weights").textContent = run.editable
    ? "Recent cards score up to 1 point. Give each source a boost or penalty of up to half a point."
    : `Your configured or reviewed policy (${policy.version}) controls this feed. Edit it through the instance settings.`;
  $("sliders").replaceChildren(...run.sources.map(key => {
    const label = node("label", names[key]);
    const slider = document.createElement("input");
    slider.type = "range";
    slider.name = key;
    slider.min = -1;
    slider.max = 1;
    slider.step = 0.1;
    slider.value = policy.source_affinity[key] ?? 0;
    const output = node("span", "");
    slider.oninput = () => output.textContent = (slider.value * 0.5).toFixed(2);
    slider.oninput();
    label.append(slider, output);
    return label;
  }));
}
$("preferences").onsubmit = handle(async () => {
  await api("/feed/affinity", formData($("preferences")), "PUT");
  closePanel();
  await load(saved);
});
function report(count) {
  notify(`${count} ${count === 1 ? "card" : "cards"} added or updated.`);
}
for (const id of ["newLink","batch","follow"]) {
  const form = $(id);
  form.onsubmit = handle(async () => {
    const data = formData(form);
    const file = $("file").files[0];
    if (id === "batch" && file) {
      if (file.size > 2097152) throw Error("Choose a file up to 2 MiB.");
      data.text = await file.text();
    }
    const path = {batch:"import", newLink:"link", follow:"sources"}[id];
    const {count} = await api("/feed/" + path, data);
    form.reset();
    accountHint();
    closePanel();
    await load(false, data.channel || (channel === "social" ? "social" : ""));
    report(count);
  });
}
function accountHint() {
  const youtube = $("follow").elements.kind.value === "youtube";
  $("accountLabel").textContent = youtube ? "Channel ID or imported subscription" : "Bluesky handle";
  $("follow").elements.identifier.placeholder = youtube ? "UC… (24 characters)" : "name.bsky.social";
  $("follow").elements.identifier.setAttribute("list", youtube ? "accounts" : "");
}
accountHint();
$("follow").elements.kind.onchange = accountHint;
for (const [key, handle] of Object.entries(starters)) {
  $("suggestions").add(new Option(category(key) + " · @" + handle, key));
}
$("suggestions").onchange = () => {
  const key = $("suggestions").value;
  const fields = $("follow").elements;
  fields.kind.value = "bluesky";
  fields.identifier.value = starters[key] || "";
  fields.channel.value = key;
  accountHint();
};
async function listSources() {
  const {following, configured} = await api("/feed/sources");
  $("following").replaceChildren(node("p", `${following.length} followed · ${configured} from configuration`));
  for (const source of following) {
    const row = node("div", `${names[source.kind]} · ${source.identifier} ${category(source.channel)}`);
    row.className = "row";
    const remove = node("button", "Remove");
    remove.onclick = handle(async () => {
      await api("/feed/sources", source, "DELETE");
      await listSources();
    });
    row.append(remove);
    $("following").append(row);
  }
  const {subscriptions} = await api("/youtube/subscriptions");
  $("accounts").replaceChildren(...subscriptions.map(s => new Option(s.title, s.channel_id)));
}
$("refresh").onclick = handle(async () => {
  if ($("refresh").dataset.mode === "views") {
    if (!viewAttached() || !selectedViews().length) return openPanel("viewsPanel");
    return;
  }
  notify("Checking sources…");
  const {count, failed} = await api("/feed/refresh", {});
  await checkInbox(true);
  if (failed.length) notify("Could not refresh " + failed.join(", ") + ". Previous cards kept.");
  else report(count);
});
$("starter").onclick = handle(async () => {
  if (channel === "social" && run.view_order?.length) return openPanel("tunePanel");
  if (channel === "social") return openPanel("viewsPanel");
  notify("Fetching public posts and videos…");
  const failed = [];
  const choices = channel ? [{kind:"bluesky", identifier:starters[channel], channel}]
    : [{kind:"youtube", identifier:"UCLA_DiR1FfKNvjuUpBHmylQ", channel:"science"},
       {kind:"bluesky", identifier:"bsky.app", channel:"tech"}];
  for (const source of choices) {
    try { await api("/feed/sources", source); }
    catch { failed.push(names[source.kind]); }
  }
  await load();
  notify(failed.length ? "Could not follow " + failed.join(" and ") : "Source list updated.");
});

function slots(select, selected) {
  select.replaceChildren(new Option(select.id === "slot" ? "No new pin (keep any existing pin)" : "Unlisted", ""));
  for (let n=1; n<=8; n++) {
    const old = shares.find(s => s.slot === n);
    select.add(new Option(`#${n}` + (old && selected !== n ? ` · replace ${old.title.slice(0,35)}` : ""), n));
  }
  select.value = selected || "";
}
async function compose(item = {}) {
  const form = $("publish");
  form.reset();
  form.hidden = false;
  $("receipt").hidden = true;
  $("localNotice").hidden = !["localhost", "127.0.0.1"].includes(location.hostname);
  form.elements.url.value = item.url || "";
  form.elements.title.value = item.title || "";
  shares = (await api("/shares")).shares;
  slots($("slot"), null);
  await openPanel("sharePanel");
}
$("wrap").onclick = $("newShare").onclick = handle(() => compose());
$("share").onclick = handle(() => compose(current()));
$("addShare").onclick = handle(() => compose(formData($("newLink"))));
function confirmPin(slot, slug) {
  const old = shares.find(s => s.slot === slot && s.slug !== slug);
  return !slot || !old || confirm(`Replace "${old.title}" in slot ${slot}? Its shortlink will stay live.`);
}
$("publish").onsubmit = handle(async () => {
  const data = formData($("publish"));
  data.slot = Number(data.slot) || null;
  if (!confirmPin(data.slot)) return;
  const {path} = await api("/shares", data);
  $("publish").hidden = true;
  $("receipt").hidden = false;
  $("short").href = $("short").textContent = location.origin + path;
  $("send").hidden = !navigator.share;
});
async function copy(url) {
  try { await navigator.clipboard.writeText(url); notify("Shortlink copied."); }
  catch { prompt("Copy this shortlink", url); }
}
$("copy").onclick = () => copy($("short").href);
$("send").onclick = handle(() => navigator.share({url:$("short").href}));
$("profile").onsubmit = handle(async () => {
  await api("/shares/profile", formData($("profile")), "PUT");
  notify("Public profile updated.");
});
async function manage() {
  const data = await api("/shares");
  for (const [key, value] of Object.entries(data.profile)) $("profile").elements[key].value = value;
  shares = data.shares;
  $("shares").replaceChildren();
  if (!shares.length) $("shares").append(node("p", "No shortlinks yet."));
  for (const share of shares) {
    const row = node("div", "");
    row.className = "entry";
    const url = location.origin + "/s/" + share.slug;
    const link = node("a", share.title + " ↗");
    link.href = url;
    link.target = "_blank";
    link.rel = "noopener";
    const select = document.createElement("select");
    select.setAttribute("aria-label","Pin " + share.title);
    slots(select, share.slot);
    select.onchange = handle(async () => {
      const slot = Number(select.value) || null;
      if (confirmPin(slot, share.slug)) await api(`/shares/${share.slug}/pin`, {slot}, "PUT");
      await manage();
    });
    const copyButton = node("button", "Copy");
    copyButton.onclick = () => copy(url);
    const revoke = node("button", "Revoke");
    revoke.onclick = handle(async () => {
      if (!confirm("Remove this page and invalidate the shortlink?")) return;
      await api("/shares/" + share.slug, {}, "DELETE");
      await manage();
    });
    row.append(link, select, copyButton, revoke);
    $("shares").append(row);
  }
}
load(false, null).catch(err => notify(err.message));
