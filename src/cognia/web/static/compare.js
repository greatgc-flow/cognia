(() => {
  "use strict";

  const byId = (id) => document.getElementById(id);
  const api = "/api/compare";
  const defaultSettings = { seed: 7, prompt_version: "retrieval-v1", evaluator: "recall", max_output_tokens: 32 };
  const cancellable = new Set(["PLANNED", "QUEUED", "RUNNING"]);
  const statusInterval = 1500;
  const maxStatusInterval = 30000;
  const maxStatusFailures = 5;
  const datasetFields = ["dataset", "revision", "config", "split"].map(byId);
  const form = byId("compare-form");
  const mapping = byId("mapping");
  const oracle = byId("oracle");
  const error = byId("error");

  let csrf;
  let pending = false;
  let previewed = "";
  let statusError = "";
  let statusFailures = 0;
  let statusPending = false;
  let statusStopped = false;
  let receipt;
  let jobId = new URLSearchParams(location.hash.slice(1)).get("run");
  let timer;

  class RequestError extends Error {
    constructor(status, message) {
      super(message);
      this.status = status;
    }
  }

  async function request(path, body) {
    const options = { credentials: "same-origin", mode: "same-origin" };
    if (body !== undefined) {
      options.method = "POST";
      options.headers = { "Content-Type": "application/json", "X-CSRF-Token": csrf };
      options.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, options);
    } catch {
      throw new Error("Could not reach the comparison service.");
    }
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      throw new RequestError(response.status, data?.error?.message || "The comparison service could not complete the request.");
    }
    return data;
  }

  function datasetRequest() {
    return {
      repo: { kind: "dataset", repo_id: byId("dataset").value.trim(), revision: byId("revision").value.trim() },
      config: byId("config").value.trim() || null,
      split: byId("split").value.trim(),
    };
  }

  function renderControls() {
    const canMap = Boolean(previewed);
    mapping.disabled = oracle.disabled = !canMap;
    byId("preview").disabled = !csrf || pending;
    byId("start").disabled = !csrf || pending || Boolean(jobId) || !canMap || !mapping.value;
    byId("cancel").disabled = !csrf || pending || !cancellable.has(receipt?.state);
  }

  function resetPreview() {
    previewed = "";
    mapping.replaceChildren(new Option("Choose a column", ""));
    oracle.replaceChildren(new Option("None", ""));
    byId("preview-rows").textContent = "";
    byId("preview-rows").hidden = true;
    byId("preview-state").textContent = "";
    renderControls();
  }

  async function previewDataset() {
    if (!datasetFields.every((field) => field.reportValidity())) return;
    resetPreview();
    const body = datasetRequest();
    const selection = JSON.stringify(body);
    const data = await request(api + "/preview", body);
    if (selection !== JSON.stringify(datasetRequest())) return;
    if (!Array.isArray(data.columns) || !Array.isArray(data.rows)) {
      throw new Error("The dataset preview is unavailable.");
    }
    for (const column of data.columns) {
      mapping.add(new Option(column, column));
      oracle.add(new Option(column, column));
    }
    byId("preview-rows").textContent = JSON.stringify(data.rows, null, 2);
    byId("preview-rows").hidden = false;
    byId("preview-state").textContent = data.reason || (data.truncated ? "Preview truncated." : "");
    previewed = data.columns.length ? selection : "";
  }

  function advancedSettings() {
    return {
      seed: byId("seed").valueAsNumber,
      prompt_version: byId("prompt").value.trim(),
      evaluator: byId("evaluator").value.trim(),
      max_output_tokens: byId("tokens").valueAsNumber,
      budget_seconds: byId("budget").valueAsNumber || null,
      comparison_axis: byId("axis").value.trim() || null,
    };
  }

  async function startRun() {
    const dataset = datasetRequest();
    if (previewed !== JSON.stringify(dataset) || !mapping.value) {
      throw new Error("Preview the selected dataset and choose a query column.");
    }
    const mode = byId("mode").value;
    const settings = mode === "advanced" ? advancedSettings() : defaultSettings;
    const profiles = byId("profiles").value.split(",").map((profile) => profile.trim()).filter(Boolean);
    if (!profiles.length) throw new Error("Enter at least one profile ID.");
    const fieldMap = { query: mapping.value };
    if (oracle.value) fieldMap.oracle = oracle.value;
    const { sample } = await request(api + "/preview", { ...dataset, field_map: fieldMap, seed: settings.seed });
    if (!sample) throw new Error("The comparison service could not pin the selected sample.");
    const spec = { task: "retrieval", profiles, dataset: sample, network_policy: "offline", ...settings };
    showReceipt(await request(api + "/start", { mode, spec }));
  }

  function showReceipt(next) {
    if (typeof next.job_id !== "string" || !next.job_id || typeof next.state !== "string" ||
        (jobId && next.job_id !== jobId)) {
      throw new Error("The comparison service returned an invalid run receipt.");
    }
    receipt = next;
    jobId = cancellable.has(next.state) || next.state === "CANCEL_REQUESTED" ? next.job_id : null;
    const runHash = "#" + new URLSearchParams({ run: next.job_id });
    if (location.hash !== runHash) history.replaceState(null, "", runHash);
    const label = byId("run-state");
    const message = "Run " + next.job_id + " · " + next.state.replaceAll("_", " ");
    if (label.textContent !== message) label.textContent = message;
  }

  function scheduleStatus() {
    clearTimeout(timer);
    if (!jobId || pending || statusPending || statusStopped) return;
    const delay = Math.min(statusInterval * 2 ** Math.max(0, statusFailures - 1), maxStatusInterval);
    timer = setTimeout(refreshStatus, delay);
  }

  async function refreshStatus() {
    const id = jobId;
    if (!id || pending || statusPending || statusStopped) return;
    statusPending = true;
    const previous = receipt;
    try {
      const next = await request(api + "/status/" + encodeURIComponent(id));
      if (jobId === id && receipt === previous && !pending) {
        showReceipt(next);
        if (error.textContent === statusError) error.textContent = "";
        statusError = "";
        statusFailures = 0;
      }
    } catch (failure) {
      if (jobId === id && receipt === previous && !pending) {
        statusError = failure.message;
        if (failure.status === 404) {
          jobId = null;
          receipt = undefined;
          statusFailures = 0;
          byId("run-state").textContent = "";
          history.replaceState(null, "", location.pathname + location.search);
        } else {
          statusFailures += 1;
          statusStopped = failure.status === 401 || failure.status === 403 || statusFailures >= maxStatusFailures;
          if (statusStopped) statusError += " Status checks stopped. Reload to reconnect.";
        }
        error.textContent = statusError;
      }
    } finally {
      statusPending = false;
      renderControls();
      scheduleStatus();
    }
  }

  async function act(action) {
    if (!csrf || pending) return;
    pending = true;
    error.textContent = "";
    renderControls();
    try {
      await action();
    } catch (failure) {
      error.textContent = failure.message;
    } finally {
      pending = false;
      renderControls();
      scheduleStatus();
    }
  }

  for (const field of datasetFields) field.addEventListener("input", resetPreview);
  mapping.addEventListener("change", renderControls);
  byId("mode").addEventListener("change", (event) => {
    const basic = event.target.value === "basic";
    byId("advanced").hidden = byId("advanced").disabled = basic;
  });
  byId("preview").addEventListener("click", () => act(previewDataset));
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (!jobId) act(startRun);
  });
  byId("cancel").addEventListener("click", () => {
    if (jobId && cancellable.has(receipt?.state)) {
      act(async () => showReceipt(await request(api + "/cancel", { job_id: jobId })));
    }
  });

  request("/api/session").then((session) => {
    csrf = session.csrf;
    renderControls();
    if (jobId) refreshStatus();
  }).catch((failure) => {
    error.textContent = failure.message;
  });
})();
