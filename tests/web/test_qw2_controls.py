"""Drive the shipped comparison script in a simulated DOM, without a browser or server."""

import json
import subprocess
from html.parser import HTMLParser
from pathlib import Path


_STATIC = Path(__file__).resolve().parents[2] / "src/cognia/web/static"


class _Page(HTMLParser):
    """Keep nesting, labels and actual initial hidden/disabled attributes."""

    def __init__(self):
        super().__init__()
        self.tree = []
        self.stack = [self.tree]

    def handle_starttag(self, tag, attrs):
        children = []
        self.stack[-1].append([tag, dict(attrs), children])
        if tag not in {"input", "link", "meta", "br", "hr"}:
            self.stack.append(children)

    def handle_endtag(self, tag):
        self.stack.pop()

    def handle_data(self, data):
        self.stack[-1].append(data)


def _drive(scenario):
    page = _Page()
    page.feed((_STATIC / "compare.html").read_text(encoding="utf-8"))
    page.close()
    script = (_STATIC / "compare.js").read_text(encoding="utf-8")
    source = f"const tree = {json.dumps(page.tree)}, script = {json.dumps(script)};\n"
    result = subprocess.run(
        ["node", "-"], input=source + _HARNESS + scenario, encoding="utf-8",
        capture_output=True, timeout=15, check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "done", "The simulated interaction did not finish"


_HARNESS = r"""
const assert = require("node:assert/strict");
const vm = require("node:vm");
const arms = ["lexical", "e5-small", "e5-large", "llm-extract"];
const api = "/api/compare/";
const settle = () => new Promise(resolve => setImmediate(resolve));
const raw = Buffer.from(' { "sample": "한글", "seed": 7 }\r\n');
const hostile = '<img src=x onerror=alert(1)> C:\\example\\private\\model https://evil.invalid/';

class Element {
  children = [];
  listeners = {};
  parentNode = null;
  detachments = 0;
  focusLosses = 0;
  constructor(tag, attrs = {}, children = []) {
    this.tag = tag;
    this.attrs = attrs;
    this.id = attrs.id;
    this.type = attrs.type;
    this.hidden = "hidden" in attrs;
    this.disabled = "disabled" in attrs;
    this.tabIndex = Number(attrs.tabindex ?? 0);
    this.value = attrs.value ?? "";
    this.href = attrs.href;
    this.append(...children.map(x => typeof x === "string" ? x : new Element(...x)));
  }
  getRootNode() { return this.parentNode ? this.parentNode.getRootNode() : this; }
  focus() {
    const root = this.getRootNode();
    if (root.tag === "document" && !this.disabled) root.activeElement = this;
  }
  append(...items) {
    for (const item of items) {
      if (item instanceof Element) {
        item.remove();
        item.parentNode = this;
      }
      this.children.push(item);
    }
  }
  appendChild(item) { this.append(item); return item; }
  add(item) { this.append(item); }
  removeChild(item) {
    assert.equal(item.parentNode, this);
    item.remove();
    return item;
  }
  remove() {
    if (!this.parentNode) return;
    const root = this.getRootNode();
    if (root.tag === "document") {
      for (const node of this.nodes()) {
        node.detachments++;
        if (root.activeElement === node) {
          node.focusLosses++;
          root.activeElement = null;
        }
      }
    }
    const siblings = this.parentNode.children;
    siblings.splice(siblings.indexOf(this), 1);
    this.parentNode = null;
  }
  replaceChildren(...items) {
    for (const child of [...this.children]) {
      if (child instanceof Element) child.remove();
    }
    this.children = [];
    this.append(...items);
  }
  set textContent(value) { this.replaceChildren(String(value)); }
  get textContent() { return this.children.map(x => x.textContent ?? x).join(""); }
  set innerHTML(value) { throw Error("Unexpected HTML insertion"); }
  setAttribute(key, value) { this.attrs[key] = String(value); }
  addEventListener(name, fn) { (this.listeners[name] ??= []).push(fn); }
  fire(name) {
    for (const fn of this.listeners[name] ?? []) fn({target:this, preventDefault() {}});
  }
  click() { if (!this.disabled) this.fire("click"); }
  nodes(visible = false) {
    if (visible && this.hidden) return [];
    return [this, ...this.children.flatMap(x => x instanceof Element ? x.nodes(visible) : [])];
  }
}

function receipt(state, states, id = "parent") {
  const slots = arms.map((arm_id, i) => ({
    arm_id, job_id: states[i] ? "child-" + i : null, state: states[i], error:null,
    completed: states[i] === "SUCCEEDED" ? 20 : 0
  }));
  const completed = slots.reduce((n, slot) => n + slot.completed, 0);
  return {job_id:id, state, arm_ids:arms, arms:slots, partial:completed !== 80,
          coverage:{completed, total:80, completed_arms:completed/20, unavailable:80-completed}};
}
const active = receipt("RUNNING", ["SUCCEEDED", "RUNNING", null, null]);
const partial = receipt("SUCCEEDED", ["SUCCEEDED", "CANCELLED", "SUCCEEDED", "SUCCEEDED"]);
const complete = receipt("SUCCEEDED", arms.map(() => "SUCCEEDED"));
const json = (data, status = 200) => Response.json(data, {status});
const failure = (message = "The service rejected the request.", status = 400) =>
  json({error:{message, code:"BAD_REQUEST"}}, status);

async function openPage(initial, extra = {}) {
  const root = new Element("document", {}, tree);
  const byId = id => root.nodes().find(x => x.id === id);
  const visible = () => root.nodes(true);
  const name = x => x.attrs["aria-label"] || x.ariaLabel ||
    visible().find(y => y.tag === "label" && y.attrs.for === x.id)?.textContent || x.textContent;
  const buttons = re => visible().filter(x => x.tag === "button" && !x.disabled && re.test(name(x)));
  const button = re => {
    const matches = buttons(re);
    assert.equal(matches.length, 1, "Expected one enabled labeled button matching " + re);
    assert.ok(matches[0].tabIndex >= 0);
    return matches[0];
  };
  const calls = [], downloads = [], timers = new Set(), blobs = new Map();
  const location = {hash:"#run=parent", pathname:"/compare", search:""};
  const page = {byId, visible, name, buttons, button, calls, downloads, location, status:initial,
                requests:route => calls.filter(c => c.route === route)};
  Object.assign(page, extra);
  page.pendingPolls = () => timers.size;
  const document = {
    getElementById:byId, body:root.nodes().find(x => x.tag === "body"),
    get activeElement() { return root.activeElement ?? this.body; },
    createTextNode:text => text,
    createElement(tag) {
      const el = new Element(tag);
      if (tag === "a") {
        el.click = () => downloads.push({blob:blobs.get(el.href), filename:el.download});
      }
      return el;
    }
  };
  page.focused = () => document.activeElement;
  const fetch = async (path, options = {}) => {
    const route = path.startsWith(api) ? path.slice(api.length) : path;
    calls.push({route, ...options});
    if (route === "/api/session") return json({csrf:"session-token"});
    if (route === "history") return json({runs:[page.status]});
    if (route === "history?job_id=parent") return json({cases:page.cases ?? [], partial:initial.partial});
    if (route === "rankings/parent") return json(page.rankings ?? {arms:[]});
    if (route.startsWith("evidence/parent?")) return json(page.evidence ?? {text:"", outputs:{}});
    if (route === "status/" + page.status.job_id) {
      if (page.hold) return new Promise(resolve => page.release = resolve);
      if (page.statusUnavailable) return json({}, 503);
      if (page.statusUnauthorized) return json({error:{message:"Missing or invalid session."}}, 401);
      return json(page.status);
    }
    if (page.fail === route) return failure(page.failMessage, page.failStatus);
    if (route === "cancel") {
      return json({job_id:JSON.parse(options.body).job_id, state:"CANCEL_REQUESTED"});
    }
    if (route === "manifest/parent") return new Response(raw);
    if (route === "replay") {
      page.status = {...active, job_id:"new-parent"};
      return json({job_id:"new-parent", state:"QUEUED", arm_ids:arms, url:hostile});
    }
    throw Error("Unexpected route " + route);
  };
  vm.runInNewContext(script, {
    document, fetch, location, URLSearchParams, TextEncoder, TextDecoder, Blob, Headers,
    Option:class extends Element {
      constructor(text, value) { super("option", {value}, [text]); }
    },
    URL:{
      createObjectURL(blob) { blobs.set("blob:local", blob); return "blob:local"; },
      revokeObjectURL(url) { blobs.delete(url); }
    },
    history:{replaceState(_, title, hash) { location.hash = hash; }},
    setTimeout(fn) { timers.add(fn); return fn; },
    clearTimeout(fn) { timers.delete(fn); }
  });
  page.tick = async () => {
    assert.equal(timers.size, 1, "Expected one pending parent poll");
    const [fn] = timers;
    timers.delete(fn);
    fn();
    await settle();
  };
  page.check = () => {
    assert.doesNotMatch(root.textContent, /private|evil\.invalid/);
    assert.ok(!visible().some(x => x.href && /private|evil\.invalid/.test(x.href)));
    for (const call of calls) {
      assert.equal(call.credentials, "same-origin");
      assert.equal(call.mode, "same-origin");
      assert.match(call.route, /^(\/api\/session|history(\?job_id=parent)?|rankings\/parent|evidence\/parent\?case_id=[\w.-]+|status\/(new-)?parent|manifest\/parent|cancel|replay)$/);
      if (["cancel", "replay"].includes(call.route)) {
        assert.equal(call.method, "POST");
        const headers = new Headers(call.headers);
        assert.equal(headers.get("X-CSRF-Token"), "session-token");
        assert.equal(headers.get("Content-Type"), "application/json");
      } else assert.equal(call.method ?? "GET", "GET");
    }
  };
  await settle();
  assert.equal(byId("error").textContent, "");
  assert.match(byId("run-state").textContent, /parent/);
  return page;
}
"""


def test_ui10_status_session_loss_disables_cancellation():
    _drive(r"""
(async () => {
  const p = await openPage(receipt("RUNNING", ["RUNNING", "QUEUED", null, null]));
  const parent = p.button(/cancel run/i);
  const children = p.buttons(/cancel.*(lexical|e5-small)/i);
  assert.equal(children.length, 2);
  const before = p.requests("status/parent").length;
  p.statusUnauthorized = true;
  await p.tick();
  assert.equal(p.requests("status/parent").length, before + 1);
  assert.equal(parent.disabled, true);
  assert.equal(children.every(button => button.disabled), true);
  parent.click();
  children.forEach(button => button.click());
  await settle();
  assert.equal(p.requests("cancel").length, 0);
  assert.equal(p.pendingPolls(), 0);
  assert.equal(p.byId("error").textContent, "Missing or invalid session. Status checks stopped. Reload to reconnect.");
  p.check();
})().then(() => console.log("done"));
""")


def test_ui10_arm_cancel():
    _drive(r"""
(async () => {
  const p = await openPage(active);
  const child = p.button(/cancel.*e5-small/i);
  assert.equal(p.buttons(/cancel/i).length, 2);
  const status = () => p.requests("status/parent").length;
  // An older in-flight poll must not restore the cancelled child.
  p.hold = true;
  await p.tick();
  p.hold = false;
  p.status = receipt("RUNNING", ["SUCCEEDED", "CANCELLED", "QUEUED", null]);
  const before = status();
  child.click();
  child.click();
  await settle();
  p.release(json(active));
  await settle();
  assert.deepEqual(p.requests("cancel").map(c => JSON.parse(c.body)), [{job_id:"child-1"}]);
  assert.ok(status() > before, "Child cancellation must refresh the parent");
  assert.equal(p.buttons(/cancel.*e5-small/i).length, 0);
  p.button(/cancel.*e5-large/i);
  assert.equal(p.location.hash, "#run=parent");
  p.status = partial;
  await p.tick();
  assert.match(p.byId("run-state").textContent, /SUCCEEDED/);
  const text = p.visible().map(x => x.children.filter(c => typeof c === "string").join("")).join(" ");
  assert.match(text, /partial/i);
  assert.match(text, /60\s*\/\s*80/);
  assert.equal(p.buttons(/cancel/i).length, 0);
  assert.equal(p.byId("export").href, "/api/compare/export/parent");
  p.check();

  const recovering = await openPage(active);
  recovering.statusUnavailable = true;
  for (let attempt = 0; attempt < 5; attempt++) await recovering.tick();
  assert.equal(recovering.pendingPolls(), 0);
  assert.match(recovering.byId("error").textContent, /status checks stopped/i);
  recovering.statusUnavailable = false;
  recovering.status = receipt("RUNNING", ["SUCCEEDED", "CANCELLED", "QUEUED", null]);
  const beforeRecovery = recovering.requests("status/parent").length;
  recovering.button(/cancel.*e5-small/i).click();
  await settle();
  assert.deepEqual(recovering.requests("cancel").map(c => JSON.parse(c.body)), [{job_id:"child-1"}]);
  assert.equal(recovering.requests("status/parent").length, beforeRecovery + 1,
               "Child cancellation must refresh the parent after status checks stop");
  assert.equal(recovering.byId("error").textContent, "");
  assert.equal(recovering.buttons(/cancel.*e5-small/i).length, 0);
  recovering.button(/cancel.*e5-large/i);
  recovering.status = partial;
  await recovering.tick();
  assert.equal(recovering.requests("status/parent").length, beforeRecovery + 2);
  assert.match(recovering.byId("run-state").textContent, /SUCCEEDED/);
  recovering.check();

  const other = await openPage(receipt("RUNNING", ["SUCCEEDED","PLANNED",null,null]));
  other.button(/cancel.*e5-small/i);
  other.button(/cancel run/i).click();
  await settle();
  assert.deepEqual(other.requests("cancel").map(c => JSON.parse(c.body)), [{job_id:"parent"}]);
  other.check();
})().then(() => console.log("done"));
""")


def test_ui10_arm_focus():
    _drive(r"""
(async () => {
  const p = await openPage(receipt("RUNNING", ["RUNNING", "RUNNING", null, null]));
  const controls = p.byId("arm-actions");
  const survivor = p.button(/cancel.*e5-small/i);
  const stale = p.button(/cancel.*lexical/i);
  assert.equal(controls.children.length, 2);
  survivor.focus();
  assert.equal(p.focused(), survivor);

  const checkPoll = count => {
    assert.equal(controls.children.length, count);
    assert.equal(survivor.detachments, 0, "An active arm button must stay attached across polls");
    assert.equal(survivor.focusLosses, 0, "Polls must not blur the focused arm button");
    assert.equal(p.button(/cancel.*e5-small/i), survivor);
    assert.equal(p.focused(), survivor);
  };

  p.status = receipt("RUNNING", ["SUCCEEDED", "RUNNING", null, null]);
  await p.tick();
  checkPoll(1);
  assert.equal(stale.parentNode, null);

  p.status = receipt("RUNNING", ["SUCCEEDED", "RUNNING", "QUEUED", null]);
  await p.tick();
  checkPoll(2);
  p.button(/cancel.*e5-large/i);

  const before = p.requests("status/parent").length;
  survivor.click();
  await settle();
  const cancels = () => p.requests("cancel").map(call => JSON.parse(call.body));
  assert.deepEqual(cancels(), [{job_id:"child-1"}]);
  assert.equal(p.requests("status/parent").length, before + 1);

  // Invoke the retained control's handler even if removal disabled the button.
  stale.fire("click");
  await settle();
  assert.deepEqual(cancels(), [{job_id:"child-1"}]);
  p.check();
})().then(() => console.log("done"));
""")


def test_ui13_manifest_controls():
    _drive(r"""
(async () => {
  const download = /download.*manifest/i;
  const p = await openPage(complete);
  const save = p.button(download);
  save.click();
  save.click();
  await settle();
  assert.equal(p.requests("manifest/parent").length, 1);
  assert.equal(p.downloads.length, 1);
  assert.match(p.downloads[0].filename, /^[\w.-]+\.json$/);
  assert.deepEqual(Buffer.from(await p.downloads[0].blob.arrayBuffer()), raw);
  assert.equal(p.byId("export").href, "/api/compare/export/parent");
  for (const state of [partial, {...complete, state:"FAILED"}, active]) {
    const blocked = await openPage(state);
    assert.equal(blocked.buttons(download).length, 0);
    assert.equal(blocked.requests("manifest/parent").length, 0);
    blocked.check();
  }

  function select(page, bytes) {
    const input = page.visible().find(x => x.tag === "input" && x.type === "file");
    assert.ok(input && !input.disabled && input.tabIndex >= 0);
    assert.match(page.name(input), /manifest/i);
    input.files = [new File([bytes], "selected.json", {type:"application/json"})];
    input.fire("change");
  }
  const replay = /replay/i;
  select(p, Buffer.alloc(1048577, 32));
  p.buttons(replay)[0]?.click();
  await settle();
  assert.equal(p.requests("replay").length, 0);
  assert.ok(p.byId("error").textContent.trim());
  const boundary = Buffer.concat([raw, Buffer.alloc(1048576 - raw.length, 32)]);
  select(p, boundary);
  const run = p.button(replay);
  run.click();
  run.click();
  await settle();
  assert.equal(p.requests("replay").length, 1);
  const body = p.requests("replay")[0].body;
  assert.deepEqual(Buffer.from(body instanceof Blob ? await body.arrayBuffer() : body), boundary);
  assert.equal(p.location.hash, "#run=new-parent");
  await p.tick();
  assert.ok(p.requests("status/new-parent").length);
  assert.match(p.byId("run-state").textContent, /new-parent.*RUNNING/);
  p.check();

  for (const route of ["manifest/parent", "replay"]) {
    const bad = await openPage(complete);
    bad.fail = route;
    if (route === "replay") select(bad, raw);
    bad.button(route === "replay" ? replay : download).click();
    await settle();
    assert.equal(bad.requests(route).length, 1);
    assert.equal(bad.downloads.length, 0);
    assert.equal(bad.location.hash, "#run=parent");
    assert.ok(bad.visible().some(x => x.attrs.role === "alert" && x.textContent.trim()));
    bad.check();
  }
})().then(() => console.log("done"));
""")
