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
  const file = byId("manifest-file");
  const downloadButton = byId("manifest-download");
  const historyRuns = new Map();
  const armButtons = new Map();

  let csrf;
  let pending = false;
  let previewed = "";
  let statusError = "";
  let statusFailures = 0;
  let statusPending;
  let cancellingArm;
  let statusStopped = false;
  let sessionLost = false;
  let receipt;
  let jobId = new URLSearchParams(location.hash.slice(1)).get("run");
  let timer;
  let historyRequest = 0;
  let viewedRun;
  let viewedCase;

  class RequestError extends Error {
    constructor(status, message) {
      super(message);
      this.status = status;
    }
  }

  async function request(path, body, { download = false } = {}) {
    const options = { credentials: "same-origin", mode: "same-origin" };
    if (body !== undefined) {
      options.method = "POST";
      options.headers = { "Content-Type": "application/json", "X-CSRF-Token": csrf };
      options.body = body instanceof Blob ? body : JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, options);
    } catch {
      throw new Error("Could not reach the comparison service.");
    }
    if (download && response.ok) return response.blob();
    const data = await response.json().catch(() => null);
    if (!response.ok || !data) {
      throw new RequestError(response.status, data?.error?.message || "The comparison service could not complete the request.");
    }
    return data;
  }

  // Show the server's own message when it sent one; otherwise the generic text.
  function serverFailure(failure, generic) {
    return failure instanceof RequestError && failure.message ? failure : new Error(generic);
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
    byId("cancel").disabled = !csrf || pending || sessionLost || !cancellable.has(receipt?.state);
    file.disabled = !csrf || pending || Boolean(jobId);
    byId("replay").disabled = file.disabled || !file.files?.length;
    downloadButton.hidden = !canDownload();
    downloadButton.disabled = pending || downloadButton.hidden;
    renderArms();
  }

  function canDownload() {
    const id = viewedRun?.id;
    const run = receipt?.job_id === id ? receipt : historyRuns.get(id);
    const coverage = run?.coverage;
    return run?.state === "SUCCEEDED" && run.partial === false &&
      coverage?.total === 80 && coverage.completed === coverage.total;
  }

  async function downloadManifest() {
    const run = viewedRun;
    try {
      const path = api + "/manifest/" + encodeURIComponent(run.id);
      const blob = await request(path, undefined, { download: true });
      if (viewedRun !== run || !canDownload()) return;
      const link = document.createElement("a");
      link.download = "comparison-manifest.json";
      link.href = URL.createObjectURL(blob);
      try {
        link.click();
      } finally {
        URL.revokeObjectURL(link.href);
      }
    } catch (failure) {
      if (viewedRun === run) throw serverFailure(failure, "Could not download the comparison manifest.");
    }
  }

  async function replayManifest() {
    const selected = file.files[0];
    if (selected.size > 1048576) throw new Error("Choose a manifest no larger than 1 MiB.");
    try {
      const next = await request(api + "/replay", selected);
      viewedRun = viewedCase = undefined;
      byId("results").hidden = true;
      showReceipt(next);
    } catch (failure) {
      throw serverFailure(failure, "Could not replay the selected manifest.");
    }
  }

  async function cancelArm(id, button) {
    if (pending || button.disabled || armButtons.get(id) !== button) return;
    await act(async () => {
      try {
        await request(api + "/cancel", { job_id: id });
        cancellingArm = id;
        statusStopped = false;
        statusFailures = 0;
      } catch (failure) {
        throw serverFailure(failure, "Could not cancel the selected arm.");
      }
    });
    // Invalidate any pre-cancel poll before requesting a fresh parent snapshot.
    statusPending = undefined;
    await refreshStatus();
  }

  function renderArms() {
    const slots = cancellable.has(receipt?.state) ? receipt.arms ?? [] : [];
    const active = slots.filter(arm => typeof arm.job_id === "string" && arm.job_id &&
      arm.job_id !== cancellingArm &&
      arm.job_id !== receipt.job_id && cancellable.has(arm.state));
    const activeIds = new Set(active.map(arm => arm.job_id));
    // Keep the focused button attached across polls while its child is active.
    for (const [id, button] of armButtons) {
      if (!activeIds.has(id)) {
        button.remove();
        armButtons.delete(id);
      }
    }
    const container = byId("arm-actions");
    const disabled = pending || !csrf || sessionLost;
    for (const arm of active) {
      const existing = armButtons.get(arm.job_id);
      if (existing) {
        existing.disabled = disabled;
        continue;
      }
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = "Cancel " + arm.arm_id;
      button.disabled = disabled;
      armButtons.set(arm.job_id, button);
      button.addEventListener("click", () => cancelArm(arm.job_id, button));
      container.append(button);
    }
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
    const changed = next.job_id !== receipt?.job_id || next.state !== receipt?.state;
    receipt = next;
    if (!next.arms?.some(arm => arm.job_id === cancellingArm && cancellable.has(arm.state))) {
      cancellingArm = undefined;
    }
    jobId = cancellable.has(next.state) || next.state === "CANCEL_REQUESTED" ? next.job_id : null;
    const runHash = "#" + new URLSearchParams({ run: next.job_id });
    if (location.hash !== runHash) history.replaceState(null, "", runHash);
    const label = byId("run-state");
    let message = "Run " + next.job_id + " · " + next.state.replaceAll("_", " ");
    if (next.coverage) {
      message += (next.partial ? " · Partial " : " · ") + next.coverage.completed + "/" + next.coverage.total;
    }
    if (label.textContent !== message) label.textContent = message;
    if (changed && !jobId) {
      if (!viewedRun?.fromHistory) {
        loadResults(next.job_id, viewedRun?.fromHistory);
      }
      loadHistory();
    }
  }

  async function loadHistory() {
    const revision = ++historyRequest;
    const select = byId("history");
    const notice = byId("history-state");
    try {
      const { runs } = await request(api + "/history");
      if (revision !== historyRequest) return;
      select.replaceChildren(new Option("Choose a run", ""));
      historyRuns.clear();
      for (const run of runs) {
        historyRuns.set(run.job_id, run);
        select.add(new Option(run.job_id + " · " + run.state, run.job_id));
      }
      if (viewedRun && runs.some((run) => run.job_id === viewedRun.id)) select.value = viewedRun.id;
      select.disabled = runs.length === 0;
      renderControls();
      notice.textContent = runs.length ? "" : "No runs yet.";
    } catch (failure) {
      if (revision === historyRequest) notice.textContent = failure.message;
    }
  }

  // Short text of one stored output; extraction outputs without finish_reason are tagged "unverified".
  function previewOutput(output) {
    if (output == null) return "";
    const extraction = typeof output === "object" && typeof output.extraction === "string";
    let text = extraction ? output.extraction : JSON.stringify(output);
    if (text.length > 120) text = text.slice(0, 120) + "…";
    return extraction && !("finish_reason" in output) ? text + " (unverified)" : text;
  }

  function renderRankings(arms) {
    const panels = byId("rankings");
    for (const arm of arms) {
      const panel = document.createElement("article");
      const heading = document.createElement("h4");
      heading.textContent = arm.arm_id;
      const list = document.createElement("ol");
      for (const row of arm.rows) {
        const item = document.createElement("li");
        const metrics = Object.entries(row.metrics ?? {}).map(([key, value]) => key + "=" + value).join(" ");
        const details = [row.case_id, row.status, row.reason, metrics, previewOutput(row.output)];
        item.textContent = details.filter(Boolean).join(" · ");
        list.append(item);
      }
      panel.append(heading, list);
      panels.append(panel);
    }
  }

  function renderCases(run, cases) {
    const list = byId("cases");
    for (const row of cases) {
      const item = document.createElement("li");
      const evidence = document.createElement("button");
      evidence.type = "button";
      evidence.textContent = [row.case_id, row.profile_id, row.status].filter(Boolean).join(" · ");
      evidence.addEventListener("click", () => loadEvidence(run, row.case_id));
      item.append(evidence);
      if (row.reason) item.append(document.createTextNode(" " + row.reason));
      list.append(item);
    }
  }

  async function loadResults(id, fromHistory = false) {
    const run = { id, fromHistory };
    viewedRun = run;
    renderControls();
    viewedCase = undefined;
    byId("results").hidden = false;
    byId("evidence-panel").hidden = true;
    byId("result-run").textContent = id;
    byId("result-state").textContent = "Loading results…";
    byId("rankings").replaceChildren();
    byId("cases").replaceChildren();
    const download = byId("export");
    download.hidden = true;
    const pathId = encodeURIComponent(id);
    const query = new URLSearchParams({ job_id: id });
    const [history, rankings] = await Promise.allSettled([
      request(api + "/history?" + query), request(api + "/rankings/" + pathId),
    ]);
    if (viewedRun !== run) return;
    const messages = [];
    if (history.status === "fulfilled" && Array.isArray(history.value.cases)) {
      renderCases(run, history.value.cases);
      if (history.value.partial === true) messages.push("Partial run.");
      download.href = api + "/export/" + pathId;
      download.hidden = false;
    } else {
      messages.push("Case history is unavailable.");
    }
    if (rankings.status === "fulfilled" && Array.isArray(rankings.value.arms)) {
      renderRankings(rankings.value.arms);
    } else {
      messages.push("Rankings are unavailable.");
    }
    byId("result-state").textContent = messages.join(" ");
  }

  function renderEvidence({ text, outputs }) {
    const lines = Object.entries(outputs ?? {}).map(([arm, output]) => arm + ": " + previewOutput(output));
    byId("evidence").textContent = [text ?? "", ...lines].join("\n");
  }

  async function loadEvidence(run, caseId) {
    const selection = { run, caseId };
    viewedCase = selection;
    byId("evidence-panel").hidden = false;
    byId("evidence-heading").textContent = "Source evidence · " + caseId;
    byId("evidence-state").textContent = "Loading evidence…";
    byId("evidence").textContent = "";
    byId("feedback-state").textContent = "";
    byId("feedback-submit").disabled = false;
    byId("feedback-form").hidden = false;
    try {
      const query = new URLSearchParams({ case_id: caseId });
      const data = await request(api + "/evidence/" + encodeURIComponent(run.id) + "?" + query);
      if (viewedCase !== selection) return;
      renderEvidence(data);
      byId("evidence-state").textContent = data.reason ?? "";
    } catch (failure) {
      if (viewedCase === selection) byId("evidence-state").textContent = failure.message;
    }
  }

  async function submitFeedback(event) {
    event.preventDefault();
    const selected = viewedCase;
    const button = byId("feedback-submit");
    const notice = byId("feedback-state");
    if (!csrf || !selected || button.disabled) return;
    button.disabled = true;
    notice.textContent = "";
    try {
      await request(api + "/feedback", {
        run_id: selected.run.id, case_id: selected.caseId, vote: byId("vote").value,
      });
      if (viewedCase === selected) notice.textContent = "Feedback appended.";
    } catch (failure) {
      if (viewedCase === selected) notice.textContent = failure.message;
    } finally {
      if (viewedCase === selected) button.disabled = false;
    }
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
    const poll = {};
    statusPending = poll;
    const previous = receipt;
    const isCurrent = () => statusPending === poll && jobId === id && receipt === previous && !pending;
    try {
      const next = await request(api + "/status/" + encodeURIComponent(id));
      if (isCurrent()) {
        showReceipt(next);
        if (error.textContent === statusError) error.textContent = "";
        statusError = "";
        statusFailures = 0;
      }
    } catch (failure) {
      if (isCurrent()) {
        statusError = failure.message;
        if (failure.status === 404) {
          jobId = null;
          receipt = undefined;
          statusFailures = 0;
          byId("run-state").textContent = "";
          history.replaceState(null, "", location.pathname + location.search);
        } else {
          statusFailures += 1;
          sessionLost = failure.status === 401 || failure.status === 403;
          statusStopped = sessionLost || statusFailures >= maxStatusFailures;
          if (statusStopped) statusError += " Status checks stopped. Reload to reconnect.";
        }
        error.textContent = statusError;
      }
    } finally {
      if (statusPending === poll) {
        statusPending = undefined;
        renderControls();
        scheduleStatus();
      }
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
  file.addEventListener("change", renderControls);
  byId("replay").addEventListener("click", () => {
    if (!jobId && file.files.length) act(replayManifest);
  });
  downloadButton.addEventListener("click", () => {
    if (canDownload()) act(downloadManifest);
  });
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
  byId("history").addEventListener("change", (event) => {
    if (event.target.value) loadResults(event.target.value, true);
    else if (receipt) loadResults(receipt.job_id);
  });
  byId("feedback-form").addEventListener("submit", submitFeedback);

  request("/api/session").then((session) => {
    csrf = session.csrf;
    renderControls();
    if (jobId) refreshStatus();
    loadHistory();
  }).catch((failure) => {
    error.textContent = failure.message;
  });
})();
