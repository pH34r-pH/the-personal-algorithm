"""Exercise the Edge worker's ownership and authorization checks without network access."""

from pathlib import Path

import pytest

playwright = pytest.importorskip("playwright.sync_api")
WORKER = Path(__file__).resolve().parents[1] / "edge" / "views.js"

# Run the worker in a function with a synthetic chrome object. Model activation
# and subsequent deactivation during an in-flight read, which is hard to time
# reliably with real desktop tabs.
HARNESS = """
async scenario => {
  const app = "http://127.0.0.1:8000/app/";
  const log = {permissions:[], visits:[], reads:[], removed:[], handlers:0};
  const original = {id:7, windowId:3, url:app, active:true, incognito:false};
  const sender = {id:"test", frameId:0, url:app, tab:original};
  const message = {type:"tpa-views", sources:["twitter"]};
  let temp;
  const event = () => {
    const listeners = new Set();
    return {
      addListener(fn) {listeners.add(fn); log.handlers++;},
      removeListener(fn) {if (listeners.delete(fn)) log.handlers--;},
      emit(...args) {for (const fn of listeners) fn(...args);}
    };
  };
  const tabs = {
    onActivated:event(), onUpdated:event(), onMoved:event(), onDetached:event(),
    async get(id) {return {...(id === original.id ? original : temp)};},
    async create(opts) {
      if (opts.windowId !== 3 || opts.active || opts.url !== "about:blank") throw Error("bad tab");
      temp = {...opts, id:70};
      return temp;
    },
    async update(id, opts) {
      if (id !== temp.id) throw Error("unexpected tab");
      if (opts.muted) temp.mutedInfo = {muted:true};
      if (opts.url) {
        if (!temp.mutedInfo?.muted) throw Error("audio enabled");
        log.visits.push(opts.url);
        temp.url = opts.url;
        if (scenario === "login") temp.url = "https://x.com/i/flow/login?return_to=home";
        if (scenario === "other") temp.url = "https://x.com/messages";
        tabs.onUpdated.emit(id, {url:temp.url});
      }
      return temp;
    },
    async remove(id) {log.removed.push(id);}
  };
  let receive;
  const chrome = {
    tabs,
    runtime:{id:"test", onMessage:{addListener(fn) {receive = fn;}}},
    permissions:{async request({origins}) {
      log.permissions.push(...origins);
      return scenario !== "denied";
    }},
    scripting:{async executeScript(opts) {
      log.reads.push(opts.args[0]);
      if (opts.target.tabId !== 70 || opts.target.frameIds.join() !== "0" ||
          opts.world !== "ISOLATED" || opts.func !== readViewCards) throw Error("bad target");
      if (scenario === "activate") tabs.onActivated.emit({tabId:70});
      if (scenario === "move") tabs.onMoved.emit(70);
      if (scenario === "error") throw Error("synthetic failure");
      return [{frameId:0, result:{state:"ready", items:[{url:"https://x.com/u/status/1"}]}}];
    }}
  };
  function readViewCards() {}
  /* worker */
  if (scenario === "subframe") sender.frameId = 2;
  if (scenario === "private") sender.tab.incognito = true;
  if (scenario === "wrong-page") sender.url += "other";
  if (scenario === "other-extension") sender.id = "other";
  if (scenario === "duplicate") message.sources.push("twitter");
  if (scenario === "unknown") message.sources.push("constructor");
  if (scenario === "override") message.url = "https://example.invalid/";
  log.response = await new Promise(resolve => {
    if (!receive(message, sender, resolve)) resolve(null);
    else receive(message, sender, result => {log.concurrent = result;});
  });
  return log;
}
"""


@pytest.fixture(scope="module")
def simulate():
    with playwright.sync_playwright() as pw:
        if not Path(pw.chromium.executable_path).exists():
            pytest.skip("Install Chromium with playwright install chromium")
        browser = pw.chromium.launch()
        page = browser.new_page()
        script = HARNESS.replace("/* worker */", WORKER.read_text(encoding="utf-8"))
        yield lambda scenario: page.evaluate(script, scenario)
        browser.close()


@pytest.mark.parametrize("scenario", [
    "subframe", "private", "wrong-page", "other-extension", "duplicate", "unknown", "override",
])
def test_rejects_untrusted_sources_before_permissions(simulate, scenario):
    log = simulate(scenario)
    assert log["permissions"] == log["visits"] == log["reads"] == log["removed"] == []
    assert log["response"] in (None, {"error":"unavailable"})


def test_denied_permission_opens_nothing(simulate):
    log = simulate("denied")
    assert log["response"] == {"error":"permission"}
    assert log["permissions"] == ["https://x.com/*"]
    assert log["visits"] == log["reads"] == log["removed"] == []


@pytest.mark.parametrize(("scenario", "state", "reads", "removed"), [
    ("ready", "ready", 2, [70]),
    ("error", "unavailable", 1, [70]),
    ("activate", "unavailable", 1, []),
    ("move", "unavailable", 1, []),
    ("other", "unavailable", 0, []),
    ("login", "sign-in", 0, [70]),
])
def test_uses_only_owned_home_tabs(simulate, scenario, state, reads, removed):
    log = simulate(scenario)
    assert log["concurrent"] == {"error":"busy"}
    assert log["permissions"] == ["https://x.com/*"]
    assert log["visits"] == ["https://x.com/home"]
    assert log["reads"] == ["twitter"] * reads
    assert log["removed"] == removed and log["handlers"] == 0
    result = log["response"]["results"]["twitter"]
    assert result["state"] == state
    assert bool(result["items"]) == (state == "ready")
