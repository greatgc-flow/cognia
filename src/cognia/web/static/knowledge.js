"use strict";

const form = document.querySelector("form");
const result = document.querySelector("#result");
const message = document.querySelector("#status");
let generation = 0;

function clearResult() {
  generation++;
  result.textContent = "";
  message.textContent = "";
}

function add(parent, tag, text) {
  const node = document.createElement(tag);
  node.textContent = String(text);
  parent.appendChild(node);
  return node;
}

// Where a text comes from: the file and lines when the service names them, else the byte range.
function where(anchor) {
  const origin = anchor && anchor.origin;
  if (origin) return `${origin.relative_path} · lines ${origin.line_start}-${origin.line_end}`;
  return anchor ? `bytes ${anchor.start_byte}-${anchor.end_byte}` : "";
}

function entry(list, text, anchor) {
  const li = add(list, "li", "");
  add(li, "pre", text);
  add(li, "small", where(anchor));
}

// A search hit names its passage but carries no text, so the text is read on request.
function hitEntry(list, hit) {
  const li = add(list, "li", "");
  add(li, "small", where(hit.anchors[0]));
  const button = add(li, "button", "Show text");
  button.type = "button";
  button.addEventListener("click", async () => {
    button.disabled = true;
    const read = await load("/api/knowledge/passage?" + new URLSearchParams(
      {id: hit.target.id, revision: hit.target.revision}));
    button.disabled = false;
    if (!read) return;
    button.remove();
    add(li, "pre", read.data.text);
  });
}

function render(view, data, warnings) {
  const entries = {
    search: (list) => data.hits.forEach((hit) => hitEntry(list, hit)),
    context: (list) => data.groups.forEach((group) => entry(list, group.text, group.evidence[0])),
    passage: (list) => entry(list, data.text, data.anchors[0]),
  }[view];
  if (!data || !entries) {
    add(result, "pre", "").textContent = JSON.stringify(data, null, 2);
  } else {
    const list = add(result, "ul", "");
    entries(list);
    if (!list.childElementCount) add(result, "p", "Nothing found.");
  }
  for (const warning of warnings || []) add(result, "p", warning.code);
}

function requestUrl(view) {
  if (view === "search") {
    return `/api/knowledge/search?${new URLSearchParams({q: document.querySelector("#query").value})}`;
  }
  if (view === "context") {
    const query = new URLSearchParams({q: document.querySelector("#query").value, max_tokens: "2000"});
    return `/api/knowledge/context?${query}`;
  }
  if (view === "capabilities") return "/api/knowledge/capabilities";
  const query = new URLSearchParams({
    id: document.querySelector("#item").value,
    revision: document.querySelector("#revision").value,
  });
  return `/api/knowledge/${view}?${query}`;
}

form.addEventListener("input", clearResult);
window.addEventListener("pagehide", clearResult);
// One read: the outcome, or null when it failed or the form changed meanwhile.
async function load(url) {
  const current = generation;
  message.textContent = "Loading…";
  try {
    const response = await fetch(url, {cache: "no-store"});
    const outcome = await response.json();
    if (current !== generation) return null;
    const failed = !response.ok || outcome.error;
    message.textContent = failed ? "This item is unavailable." : outcome.status;
    return failed ? null : outcome;
  } catch {
    if (current === generation) message.textContent = "Unable to load this item.";
    return null;
  }
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearResult();
  const view = document.querySelector("#view").value;
  const outcome = await load(requestUrl(view));
  if (outcome) render(view, outcome.data, outcome.warnings);
});
