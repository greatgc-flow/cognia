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

form.addEventListener("input", clearResult);
window.addEventListener("pagehide", clearResult);
form.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearResult();
  const current = generation;
  const view = document.querySelector("#view").value;
  const query = new URLSearchParams({
    id: document.querySelector("#item").value,
    revision: document.querySelector("#revision").value,
  });
  message.textContent = "Loading…";
  try {
    const response = await fetch(`/api/knowledge/${view}?${query}`, {cache: "no-store"});
    const outcome = await response.json();
    if (current !== generation) return;
    if (!response.ok || outcome.error) {
      message.textContent = "This item is unavailable.";
      return;
    }
    message.textContent = outcome.status;
    result.textContent = JSON.stringify(outcome.data, null, 2);
  } catch {
    if (current === generation) message.textContent = "Unable to load this item.";
  }
});
