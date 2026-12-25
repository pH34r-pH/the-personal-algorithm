// Account controls are private. Timers are per tab and never survive a reload.
const choices = new Map(), selected = new Set(), followed = new Set();
let nextChoices = null;
const syncMessage = text => $("syncStatus").textContent = text;
$("localSetup").hidden = !["127.0.0.1:8000","localhost:8000"].includes(location.host);
$("manualChannel").onclick = handle(async () => {
  $("suggestions").value = "";
  $("follow").elements.kind.value = "youtube";
  $("follow").elements.identifier.value = "";
  accountHint();
  await openPanel("sourcePanel");
  $("follow").elements.identifier.focus();
});
$("viewSocial").onclick = handle(async () => {
  closePanel();
  await load(false, "social");
});

function showChoices() {
  const search = $("searchChoices").value.trim().toLowerCase();
  const list = $("choices");
  list.replaceChildren();
  $("picker").hidden = !choices.size && !nextChoices;
  $("moreChoices").hidden = !nextChoices;
  const update = () => {
    $("followChoices").textContent = selected.size ? "Follow " + selected.size + " selected" : "Follow selected";
  };
  update();
  let shown = 0;
  for (const [id, title] of choices) {
    if (!(title + " " + id).toLowerCase().includes(search)) continue;
    if (++shown > 100) {
      list.append(node("p","Showing 100 results. Refine your search to see more."));
      break;
    }
    const row = node("label", title + (followed.has(id) ? " · following" : ""));
    row.className = "check";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.disabled = followed.has(id);
    box.checked = box.disabled || selected.has(id);
    box.onchange = () => {
      if (box.checked) selected.add(id);
      else selected.delete(id);
      update();
    };
    row.prepend(box);
    list.append(row);
  }
  if (!shown) list.append(node("p","No matching channels loaded."));
}
function addChoices(data) {
  nextChoices = data.cursor;
  for (const item of data.subscriptions) choices.set(item.channel_id, item.title);
  showChoices();
}
async function showAccounts() {
  const [auth, sources, imported] = await Promise.all([
    api("/feed/accounts"), api("/feed/sources"), api("/youtube/subscriptions")
  ]);
  followed.clear();
  for (const source of sources.following) {
    if (source.kind === "youtube") {
      followed.add(source.identifier);
      selected.delete(source.identifier);
    }
  }
  for (const item of imported.subscriptions) choices.set(item.channel_id, item.title);
  showChoices();
  const google = auth.google.connected ? "Google connected" : auth.google.configured ? "Connect Google" : "Takeout or channel ID";
  $("youtubeStatus").textContent = followed.size + " followed · " + google;
  $("autoUploads").hidden = !followed.size && !sources.configured;
  if ($("autoUploads").hidden) $("watchUploads").checked = false;
  $("connectGoogle").hidden = !auth.google.configured || auth.google.connected;
  $("getChoices").hidden = !auth.google.connected;
  $("xStatus").textContent = auth.x.connected ? "Connected" : auth.x.configured ? "Ready to connect" : "No API connection";
  $("xInfo").textContent = auth.x.configured ?
    "Only public posts from your following timeline enter Social. Connecting and reading can use X API credits." :
    "The X following timeline needs a developer client. For the Home page use My feeds.";
  $("connectX").hidden = !auth.x.configured || auth.x.connected;
  $("pullX").hidden = $("autoX").hidden = !auth.x.connected;
  if (!auth.x.connected) $("watchX").checked = false;
}
$("searchChoices").oninput = showChoices;
$("getChoices").onclick = handle(async () => addChoices(await api("/youtube/choices")));
$("moreChoices").onclick = handle(async () => {
  if (nextChoices) addChoices(await api("/youtube/choices?cursor=" + encodeURIComponent(nextChoices)));
});
$("previewCsv").onclick = handle(async () => {
  const file = $("takeoutCsv").files[0];
  if (!file || file.size > 2097152) throw Error("Choose a subscriptions.csv file up to 2 MiB.");
  const data = await api("/youtube/choices", {text:await file.text()});
  $("takeoutCsv").value = "";
  $("takeout").open = false;
  addChoices(data);
  notify(data.subscriptions.length + " subscription choices loaded.");
});
$("followChoices").onclick = handle(async () => {
  const ids = [...selected];
  if (!ids.length) throw Error("Choose a channel first.");
  let failed = 0;
  for (const [i, id] of ids.entries()) {
    $("followChoices").textContent = `Fetching channel ${i+1} of ${ids.length}…`;
    try {
      await api("/feed/sources", {kind:"youtube", identifier:id});
      selected.delete(id);
    } catch { failed++; }
  }
  await showAccounts();
  await checkInbox();
  notify(`Following ${ids.length-failed} more channels.` + (failed ? ` ${failed} failed. Retry the checked channels.` : ""));
});
async function readX() {
  const result = await api("/feed/x", {use_api_credits:true});
  await checkInbox(result.count > 0);
  syncMessage(`Checked X at ${new Date().toLocaleTimeString()} · ${result.count} public posts received.`);
}
$("pullX").onclick = handle(async () => {
  await readX();
  notify($("syncStatus").textContent);
});
function watch(id, refresh) {
  const toggle = $(id);
  toggle.checked = false;
  const interval = 15 * 60 * 1000;
  let last, busy = false;
  const tick = async () => {
    if (busy || document.hidden || !toggle.checked || Date.now()-last < interval) return;
    busy = true;
    last = Date.now();
    try { await refresh(); }
    catch (error) {
      toggle.checked = false;
      syncMessage("Auto-refresh paused. " + error.message);
      notify($("syncStatus").textContent);
    } finally { busy = false; }
  };
  toggle.onchange = () => {
    if (toggle.checked) {
      last = Date.now();
      notify("Next check in 15 minutes. Reloading this tab stops checks.");
    }
  };
  setInterval(tick, 30000);
  document.addEventListener("visibilitychange", tick);
}
watch("watchX", readX);
watch("watchUploads", async () => {
  const result = await api("/feed/refresh?youtube_only=true", {});
  await checkInbox();
  if (result.failed.length) throw Error("Check your YouTube channels under Sources.");
  syncMessage("Checked YouTube uploads at " + new Date().toLocaleTimeString() + ".");
});
