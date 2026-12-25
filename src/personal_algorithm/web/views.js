// The Edge extension observes trusted clicks only. It does not accept page messages.
const viewAttached = () => $("buildViews").dataset.attached === "true";
const selectedViews = () => socialSources.filter(key => $("view-" + key).checked);
let viewPending = false;
const viewErrors = {
  permission:"Site access was declined or blocked. Check the TPA extension permissions in Edge.",
  selection:"Choose at least one home page.",
  save:"TPA couldn’t save this page. Your previous feed is still available.",
  busy:"A check is already running in another tab.",
  unavailable:"The account viewer is unavailable. Reload TPA in your Edge profile."
};
const viewStates = {"sign-in":"Sign-in needed", empty:"No readable posts", unavailable:"Unavailable"};
function updateViewControls() {
  const ready = viewAttached();
  const local = location.href === "http://127.0.0.1:8000/app/";
  $("viewSetup").hidden = ready || !local;
  $("buildViews").hidden = !ready;
  $("inlineChoice").hidden = !ready;
  $("buildViews").disabled = !ready || viewPending || !selectedViews().length;
  $("buildViews").textContent = viewPending ? "Reading home pages…" : "Build my feed";
  $("viewChoices").hidden = !local;
  $("viewNotice").hidden = !local;
  if (!local) {
    $("viewStatus").textContent = "Account views run in Edge at http://127.0.0.1:8000/app/ on the same computer as TPA.";
  } else if (!ready) {
    $("viewStatus").textContent = "The TPA extension isn’t attached to this tab.";
  } else if (!viewPending && !$("viewStatus").dataset.result) {
    $("viewStatus").textContent = run?.view_updated ?
      "Last checked " + new Date(run.view_updated).toLocaleString() : "Ready in this Edge profile.";
  }
  for (const key of socialSources) $("view-" + key).disabled = viewPending || !ready;
}
for (const key of socialSources) {
  const input = $("view-" + key);
  try { input.checked = localStorage.getItem("tpa-view-" + key) === "1"; } catch {}
  input.onchange = () => {
    try { localStorage.setItem("tpa-view-" + key, input.checked ? "1" : "0"); } catch {}
    delete $("viewStatus").dataset.result;
    updateViewControls();
  };
}
$("reloadApp").onclick = () => location.reload();
$("buildViews").addEventListener("tpa-ready", updateViewControls);
function renderPendingViews(status) {
  for (const key of socialSources) {
    $("result-" + key).textContent = selectedViews().includes(key) ? "Checking…" : "";
  }
  status.textContent = "Checking " + selectedViews().map(k => names[k]).join(", ") + "…";
  if (!$("viewsPanel").open) notify("Checking your account views…");
}
function collectViewFailures(states) {
  const failed = [];
  for (const key of socialSources) {
    const state = states?.[key];
    $("result-" + key).textContent = Number.isInteger(state) ?
      state + (state === 1 ? " post" : " posts") : viewStates[state] || "";
    if (viewStates[state]) failed.push(names[key] + " · " + viewStates[state]);
  }
  return failed;
}
async function applyViewResult(result, failed, status) {
  try {
    const resume = channel === "social" && run?.view_updated && !saved && current();
    if (resume) await checkInbox(true);
    else await load(false, "social");
    if ($("viewsPanel").open) closePanel();
    if (!resume) openCurrentMedia();
    const message = result.count + (result.count === 1 ? " recommendation" : " recommendations");
    status.textContent = message + " · " + new Date().toLocaleTimeString();
    notify(message + (failed.length ? " · " + failed.join(" · ") : " · Ranked by TPA"),
      failed.length ? 4000 : 1800);
  } catch {
    status.textContent = "Posts saved locally. Reload TPA to open your queue.";
    notify(status.textContent);
  }
}
$("buildViews").addEventListener("tpa-result", async event => {
  const result = JSON.parse(event.detail);
  viewPending = !!result.pending;
  const status = $("viewStatus");
  status.dataset.result = "true";
  updateViewControls();
  if (viewPending) return renderPendingViews(status);
  const failed = collectViewFailures(result.states);
  if (!result.count) {
    status.textContent = viewErrors[result.error] || "No readable posts this time. Your last queue is unchanged.";
    if (!$("viewsPanel").open) notify(status.textContent);
    return;
  }
  await applyViewResult(result, failed, status);
});
updateViewControls();

function openCurrentMedia() {
  if (document.hidden || saved || channel !== "social" || !current()?.provider_position ||
      !$("inlinePosts").checked || document.querySelector("dialog[open]")) return;
  $("media").querySelector("button.play")?.click();
}

function muted(item) {
  const text = [item.author, item.title, item.summary, ...item.topics].join(" ").toLowerCase();
  return mutedWords.some(term => text.includes(term));
}
const splitWords = value => value.toLowerCase().split(",").map(s => s.trim()).filter(Boolean);
$("inlinePosts").checked = false;
let mutedWords = [];
try { mutedWords = splitWords(localStorage.getItem("tpa-muted") || ""); } catch {}
$("muteForm").onsubmit = handle(() => {
  mutedWords = splitWords($("mutedTerms").value);
  let stored = true;
  try { localStorage.setItem("tpa-muted", mutedWords.join(", ")); } catch { stored = false; }
  closePanel();
  if (!saved && channel === "social" && run.view_updated) selectFeed("social");
  notify(stored ? "For You filters updated" : "Filters apply to this tab only");
});
