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

// Source of an item: the path and line numbers when present, else the byte range.
function where(anchor, item) {
  const parts = [];
  const path = (item && (item.path || item.source_path)) || (anchor && anchor.path);
  if (path) parts.push(path);
  const first = (item && (item.line_start ?? item.start_line)) ?? (anchor && anchor.line_start);
  const last = (item && (item.line_end ?? item.end_line)) ?? (anchor && anchor.line_end);
  if (first !== undefined && first !== null) {
    parts.push(last !== undefined && last !== null ? `lines ${first}-${last}` : `line ${first}`);
  } else if (anchor && anchor.start_byte !== undefined) {
    parts.push(`bytes ${anchor.start_byte}-${anchor.end_byte}`);
  }
  return parts.join(" · ");
}

function entry(list, text, anchor, item) {
  const li = add(list, "li", "");
  if (text) add(li, "pre", text);
  const source = where(anchor, item);
  if (source) add(li, "small", source);
}

function render(view, data, warnings) {
  result.textContent = "";
  if (view === "capabilities" || !data) {
    result.textContent = JSON.stringify(data, null, 2);
    return;
  }
  const list = document.createElement("ul");
  if (view === "passage") {
    entry(list, data.text, (data.anchors || [])[0], data);
  } else if (view === "search") {
    for (const hit of data.hits || []) {
      const anchor = hit.anchor || (hit.anchors || [])[0];
      entry(list, hit.snippet || hit.text || (hit.target && hit.target.id) || "", anchor, hit);
    }
  } else if (view === "context") {
    for (const group of data.groups || []) {
      entry(list, group.text, (group.evidence || [])[0], group);
    }
  } else {
    result.textContent = JSON.stringify(data, null, 2);
    return;
  }
  result.appendChild(list);
  for (const warning of warnings || []) {
    add(result, "p", typeof warning === "string" ? warning : (warning.code || JSON.stringify(warning)));
  }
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
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearResult();
  const current = generation;
  const view = document.querySelector("#view").value;
  message.textContent = "Loading…";
  try {
    const response = await fetch(requestUrl(view), {cache: "no-store"});
    const outcome = await response.json();
    if (current !== generation) return;
    if (!response.ok || outcome.error) {
      message.textContent = "This item is unavailable.";
      return;
    }
    message.textContent = outcome.status;
    render(view, outcome.data, outcome.warnings);
  } catch {
    if (current === generation) message.textContent = "Unable to load this item.";
  }
});
