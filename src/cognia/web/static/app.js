/* Cognia local WebUI. Vanilla JS, no build step. All server/model/remote text is set via textContent. */
"use strict";
(function () {
  const I18N = {
    en: {
      skip: "Skip to content", locale: "Language", "nav.home": "Home", "nav.models": "Models", "nav.playground": "Playground",
      "home.ready": "Readiness", "home.jobs": "Current jobs", "home.add": "Add model", "home.nojobs": "No active jobs.",
      "home.ok": "This computer is ready.", "home.notready": "Some checks need attention.",
      "models.add": "Add a model", "models.ref": "Hugging Face URL or repo id", "models.inspect": "Inspect",
      "models.variants": "Choose a variant", "models.recommended": "recommended", "models.preview": "Preview download",
      "models.plan": "Download plan", "models.confirm": "Confirm and install", "models.dismiss": "Cancel (download nothing)",
      "models.installed": "Installed models", "models.none": "No models installed yet.", "models.load": "Load", "models.unload": "Unload",
      "models.remove": "Remove", "models.removeq": "Remove this model from disk?", "models.jobs": "Downloads",
      "models.stop": "Cancel download", "col.file": "File", "col.size": "Size", "col.role": "Role",
      "plan.total": "Total", "plan.cached": "Already cached", "plan.new": "To download", "plan.free": "Free disk",
      "plan.license": "License", "plan.revision": "Revision", "plan.gated": "Gated: access required", "plan.nofit": "Not enough free disk.",
      "plan.unknown": "unknown", "compat": "Compatibility", "stage": "Stage", "bytes": "bytes", "elapsed": "Elapsed",
      "pg.model": "Model", "pg.pick": "Select a model", "pg.msg": "Message", "pg.send": "Send", "pg.stop": "Stop", "pg.new": "New chat",
      "pg.adv": "Advanced", "pg.temp": "Temperature", "pg.topp": "Top-p", "pg.max": "Max output tokens", "pg.you": "You", "pg.model_": "Model",
      "pg.nomodel": "Install a model first (Models).", "pg.loaded": "Loaded", "pg.usage": "Usage", "retry": "Retry", "idle": "No jobs running",
      "jobs.running": "job(s) running", "err.network": "Cannot reach the local server.",
    },
    ko: {
      skip: "본문으로 건너뛰기", locale: "언어", "nav.home": "홈", "nav.models": "모델", "nav.playground": "플레이그라운드",
      "home.ready": "준비 상태", "home.jobs": "진행 중인 작업", "home.add": "모델 추가", "home.nojobs": "진행 중인 작업이 없습니다.",
      "home.ok": "이 컴퓨터는 준비되었습니다.", "home.notready": "확인이 필요한 항목이 있습니다.",
      "models.add": "모델 추가", "models.ref": "Hugging Face URL 또는 repo id", "models.inspect": "검사",
      "models.variants": "변형 선택", "models.recommended": "추천", "models.preview": "다운로드 미리보기",
      "models.plan": "다운로드 계획", "models.confirm": "확인 후 설치", "models.dismiss": "취소 (아무것도 받지 않음)",
      "models.installed": "설치된 모델", "models.none": "설치된 모델이 없습니다.", "models.load": "불러오기", "models.unload": "내리기",
      "models.remove": "삭제", "models.removeq": "이 모델을 디스크에서 삭제할까요?", "models.jobs": "다운로드",
      "models.stop": "다운로드 취소", "col.file": "파일", "col.size": "크기", "col.role": "역할",
      "plan.total": "전체", "plan.cached": "이미 캐시됨", "plan.new": "새로 받을 양", "plan.free": "남은 디스크",
      "plan.license": "라이선스", "plan.revision": "리비전", "plan.gated": "접근 제한: 권한 필요", "plan.nofit": "디스크 공간이 부족합니다.",
      "plan.unknown": "알 수 없음", "compat": "호환성", "stage": "단계", "bytes": "바이트", "elapsed": "경과",
      "pg.model": "모델", "pg.pick": "모델 선택", "pg.msg": "메시지", "pg.send": "보내기", "pg.stop": "중지", "pg.new": "새 대화",
      "pg.adv": "고급", "pg.temp": "온도", "pg.topp": "Top-p", "pg.max": "최대 출력 토큰", "pg.you": "나", "pg.model_": "모델",
      "pg.nomodel": "먼저 모델을 설치하세요 (모델).", "pg.loaded": "불러옴", "pg.usage": "사용량", "retry": "다시 시도", "idle": "실행 중인 작업 없음",
      "jobs.running": "개 작업 실행 중", "err.network": "로컬 서버에 연결할 수 없습니다.",
    },
  };
  const newChat = () => ({ source: null, jobId: null, busy: false, stopRequested: false, history: [], usage: null });
  const state = { locale: localStorage.getItem("cognia.locale") || ((navigator.language || "").startsWith("ko") ? "ko" : "en"),
    csrf: "", screen: "home", jobs: [], plan: null, planKey: null, inspect: null, chat: newChat(),
    startedAt: {} };

  const t = (k) => (I18N[state.locale] && I18N[state.locale][k]) || I18N.en[k] || k;
  function el(tag, props, ...kids) {
    const n = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (k === "class") n.className = v;
      else if (k === "text") n.textContent = v;
      else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
      else if (v === true) n.setAttribute(k, "");
      else if (v !== false && v != null) n.setAttribute(k, String(v));
    }
    for (const c of kids.flat()) if (c != null) n.append(c.nodeType ? c : document.createTextNode(String(c)));
    return n;
  }
  const $ = (id) => document.getElementById(id);
  const fmtBytes = (n) => (n == null ? t("plan.unknown") : n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(1) + " KiB" :
    n < 1073741824 ? (n / 1048576).toFixed(1) + " MiB" : (n / 1073741824).toFixed(2) + " GiB") + (n != null ? " (" + n.toLocaleString() + " " + t("bytes") + ")" : "");
  function toast(msg) { const x = $("toast"); x.textContent = msg; x.hidden = false; clearTimeout(toast.h); toast.h = setTimeout(() => (x.hidden = true), 8000); }
  function errText(e) { return e && e.message ? e.message + (e.action ? " — " + e.action : "") : t("err.network"); }

  async function api(path, method, body) {
    const opt = { method: method || "GET", headers: {}, credentials: "same-origin" };
    if (opt.method !== "GET") { opt.headers["X-CSRF-Token"] = state.csrf; opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(body || {}); }
    let r;
    try { r = await fetch(path, opt); } catch (_) { throw { message: t("err.network") }; }
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw data.error || { message: "HTTP " + r.status };
    return data;
  }
  const guarded = (fn) => async (...a) => { try { return await fn(...a); } catch (e) { toast(errText(e)); } };

  // ---- global chrome ---------------------------------------------------------------
  function applyLocale() {
    document.documentElement.lang = state.locale;
    document.querySelectorAll("[data-i18n]").forEach((n) => (n.textContent = t(n.dataset.i18n)));
    $("locale").value = state.locale;
    render();
  }
  function show(screen) {
    state.screen = screen;
    for (const s of ["home", "models", "playground"]) $("screen-" + s).hidden = s !== screen;
    document.querySelectorAll("#nav button").forEach((b) => (b.dataset.screen === screen ? b.setAttribute("aria-current", "page") : b.removeAttribute("aria-current")));
    history.replaceState(null, "", "#" + screen);
    render();
  }
  const active = (j) => !["SUCCEEDED", "FAILED", "CANCELLED"].includes(j.state);
  function progressView(j) {
    const known = j.total_bytes != null && j.total_bytes > 0 && j.progress_bytes != null;
    const wrap = el("span", { class: "row" });
    wrap.append(el("span", { text: j.state + (j.stage ? " · " + j.stage : "") }));
    if (active(j)) wrap.append(known ? el("progress", { max: j.total_bytes, value: j.progress_bytes, "aria-label": t("models.jobs") }) : el("progress", { "aria-label": t("models.jobs") }));
    if (j.progress_bytes != null) wrap.append(el("span", { class: "muted", text: fmtBytes(j.progress_bytes) + (known ? " / " + fmtBytes(j.total_bytes) : "") }));
    else if (active(j) && state.startedAt[j.job_id]) wrap.append(el("span", { class: "muted", text: t("elapsed") + " " + Math.round((Date.now() - state.startedAt[j.job_id]) / 1000) + " s" }));
    if (j.error) wrap.append(el("span", { class: "bad", text: errText(j.error) }));
    return wrap;
  }
  async function pollJobs() {
    try {
      const d = await api("/api/jobs");
      const prevActive = state.jobs.filter(active).length;
      state.jobs = d.jobs;
      for (const j of d.jobs) if (!state.startedAt[j.job_id]) state.startedAt[j.job_id] = Date.parse(j.created_at) || Date.now();
      const act = d.jobs.filter(active);
      const ind = $("job-indicator");
      ind.textContent = act.length ? act.length + " " + t("jobs.running") + (act[0].stage ? " (" + act[0].stage + ")" : "") : t("idle");
      if (prevActive !== act.length || act.length) refreshLive();
    } catch (_) { /* transient */ }
    setTimeout(pollJobs, state.jobs.some(active) ? 1000 : 4000);
  }
  function refreshLive() {
    if (state.screen === "home") renderJobsBox($("home-jobs"));
    if (state.screen === "models") {
      renderJobsBox($("models-jobs"));
      const done = state.jobs.filter((j) => j.state === "SUCCEEDED").length;
      if (done !== state.doneCount) { state.doneCount = done; loadInstalled(); }
    }
  }
  function renderJobsBox(box) {
    if (!box) return;
    box.replaceChildren();
    const rows = state.jobs.filter((j) => j.kind === "download").slice(-8).reverse();
    if (!rows.length) { box.append(el("p", { class: "muted", text: t("home.nojobs") })); return; }
    for (const j of rows) {
      const row = el("div", { class: "row" }, progressView(j));
      if (active(j) && j.state !== "CANCEL_REQUESTED") row.append(el("button", { type: "button", text: t("models.stop"), onclick: guarded(async () => { await api("/api/jobs/" + encodeURIComponent(j.job_id) + "/cancel", "POST"); pollJobs(); }) }));
      box.append(row);
    }
  }

  // ---- Home --------------------------------------------------------------------------
  async function renderHome() {
    const s = $("screen-home");
    s.replaceChildren(el("h1", { text: "Cognia" }),
      el("div", { class: "card" }, el("h2", { text: t("home.ready") }), el("div", { id: "home-ready" })),
      el("div", { class: "card" }, el("h2", { text: t("home.jobs") }), el("div", { id: "home-jobs" })),
      el("button", { type: "button", class: "primary", text: t("home.add"), onclick: () => show("models") }));
    renderJobsBox($("home-jobs"));
    try {
      const d = await api("/api/doctor");
      const box = $("home-ready");
      if (!box) return;
      box.replaceChildren(el("p", { class: d.ready ? "ok" : "bad", text: d.ready ? t("home.ok") : t("home.notready") }),
        el("ul", {}, d.checks.map((c) => el("li", {}, el("span", { class: c.ok ? "ok" : "bad", text: (c.ok ? "OK " : "! ") + c.id + ": " }), c.message, c.action ? el("div", { class: "muted", text: c.action }) : null))),
        el("p", { class: "muted", text: d.host.os + " · " + d.host.cpu_logical + " CPU · RAM " + fmtBytes(d.host.ram_free_bytes) + " · " + (d.host.gpus.length ? d.host.gpus.map((g) => g.name + " " + fmtBytes(g.vram_free_bytes)).join(", ") : "no GPU") }));
    } catch (e) { toast(errText(e)); }
  }

  // ---- Models ------------------------------------------------------------------------
  function renderModels() {
    const s = $("screen-models");
    if (s.dataset.built === state.locale) { renderJobsBox($("models-jobs")); return; }
    s.dataset.built = state.locale;
    const input = el("input", { type: "text", id: "ref", autocomplete: "off", spellcheck: "false", placeholder: "org/name", value: $("ref") ? $("ref").value : "" });
    const form = el("form", { class: "row", onsubmit: (ev) => { ev.preventDefault(); doInspect(input.value); } },
      el("label", { for: "ref", text: t("models.ref") }), input, el("button", { type: "submit", class: "primary", text: t("models.inspect") }));
    s.replaceChildren(el("h1", { text: t("models.add") }), el("div", { class: "card" }, form, el("div", { id: "inspect-out", "aria-live": "polite" })),
      el("div", { class: "card" }, el("h2", { text: t("models.jobs") }), el("div", { id: "models-jobs" })),
      el("div", { class: "card" }, el("h2", { text: t("models.installed") }), el("div", { id: "installed" })));
    renderJobsBox($("models-jobs"));
    if (state.inspect) renderInspect();
    loadInstalled();
  }
  const doInspect = guarded(async (ref) => {
    state.plan = null;
    state.inspect = await api("/api/inspect", "POST", { ref });
    state.inspect.refText = ref;
    renderInspect();
  });
  function renderInspect() {
    const out = $("inspect-out"), d = state.inspect;
    if (!out || !d) return;
    const rec = d.variants.find((v) => v.recommended);
    const radios = d.variants.map((v) => {
      const id = "var-" + v.variant_id;
      return el("div", {}, el("label", { for: id }, el("input", { type: "radio", name: "variant", id, value: v.variant_id, checked: rec ? v === rec : false, disabled: v.compatibility.status !== "SUPPORTED" }),
        v.label + " · " + fmtBytes(v.total_bytes) + " · " + v.compatibility.status + (v.recommended ? " · " + t("models.recommended") : "")),
        v.compatibility.reasons.length ? el("div", { class: "muted", text: v.compatibility.reasons.join("; ") }) : null);
    });
    out.replaceChildren(
      el("h3", { text: d.repo.repo_id }), el("p", { class: "muted", text: t("plan.revision") + ": " + d.repo.commit.slice(0, 12) + " · " + t("plan.license") + ": " + (d.card.license || t("plan.unknown")) }),
      d.card.description ? el("p", { text: d.card.description }) : null,
      el("p", { class: d.compatibility.status === "SUPPORTED" ? "ok" : "bad", text: t("compat") + ": " + d.compatibility.status + (d.compatibility.reasons.length ? " — " + d.compatibility.reasons.join("; ") : "") }),
      el("fieldset", {}, el("legend", { text: t("models.variants") }), radios),
      el("button", { type: "button", class: "primary", id: "btn-preview", text: t("models.preview"), disabled: !rec, onclick: () => doPlan() }), el("div", { id: "plan-out" }));
  }
  const doPlan = guarded(async () => {
    const sel = document.querySelector('input[name="variant"]:checked');
    const d = await api("/api/plan", "POST", { ref: state.inspect.refText, variant: sel ? sel.value : null });
    state.plan = d;
    state.planKey = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random());  // one key per previewed plan => double clicks share a receipt
    renderPlan();
  });
  function renderPlan() {
    const box = $("plan-out"), d = state.plan;
    if (!box || !d) return;
    const p = d.plan;
    const confirm = el("button", { type: "button", class: "primary", id: "btn-confirm", text: t("models.confirm"), disabled: !d.fits });
    confirm.addEventListener("click", guarded(async () => {
      confirm.disabled = true;
      try {
        const r = await api("/api/install", "POST", { plan_digest: p.plan_digest, consent_digest: p.plan_digest, idempotency_key: state.planKey });
        state.startedAt[r.job_id] = Date.now();
        state.plan = null; box.replaceChildren(); await pollJobsNow();
      } catch (e) { confirm.disabled = false; throw e; }
    }));
    box.replaceChildren(el("h3", { text: t("models.plan") }),
      el("table", {}, el("thead", {}, el("tr", {}, el("th", { text: t("col.file") }), el("th", { class: "num", text: t("col.size") }), el("th", { text: t("col.role") }))),
        el("tbody", {}, p.files.map((f) => el("tr", {}, el("td", { text: f.path }), el("td", { class: "num", text: fmtBytes(f.size) }), el("td", { text: f.role + (f.digest_source === "upstream" ? " ✓" : "") }))))),
      el("p", {}, t("plan.total") + ": " + fmtBytes(p.total_bytes), el("br"), t("plan.cached") + ": " + fmtBytes(p.cached_bytes), el("br"), t("plan.new") + ": " + fmtBytes(p.new_bytes), el("br"),
        t("plan.free") + ": " + fmtBytes(d.disk_free_bytes), el("br"), t("plan.license") + ": " + (p.license || t("plan.unknown")), el("br"), t("plan.revision") + ": " + p.repo.commit.slice(0, 12)),
      p.gated ? el("p", { class: "bad", text: t("plan.gated") }) : null, d.fits ? null : el("p", { class: "bad", text: t("plan.nofit") }),
      p.warnings.length ? el("ul", {}, p.warnings.map((w) => el("li", { text: w }))) : null,
      el("div", { class: "row" }, confirm, el("button", { type: "button", text: t("models.dismiss"), onclick: () => { state.plan = null; box.replaceChildren(); } })));
    confirm.focus();
  }
  async function pollJobsNow() { try { state.jobs = (await api("/api/jobs")).jobs; refreshLive(); $("job-indicator").textContent = state.jobs.filter(active).length + " " + t("jobs.running"); } catch (_) {} }
  const loadInstalled = guarded(async () => {
    const box = $("installed");
    if (!box) return;
    const d = await api("/api/models");
    state.models = d.models;
    if (!d.models.length) { box.replaceChildren(el("p", { class: "muted", text: t("models.none") })); return; }
    box.replaceChildren(...d.models.map((m) => el("div", { class: "row" },
      el("strong", { text: m.artifact.repo.repo_id }), el("span", { class: "muted", text: m.artifact.files.map((f) => f.path).filter((p) => p.endsWith(".gguf")).join(", ") + (m.loaded ? " · " + t("pg.loaded") : "") }),
      m.loaded ? el("button", { type: "button", text: t("models.unload"), onclick: guarded(async () => { await api("/api/models/unload", "POST"); loadInstalled(); }) })
        : el("button", { type: "button", text: t("models.load"), onclick: guarded(async () => { await api("/api/models/load", "POST", { artifact_id: m.artifact.artifact_id }); loadInstalled(); }) }),
      el("button", { type: "button", text: t("models.remove"), onclick: guarded(async () => { if (!confirm(t("models.removeq"))) return; await api("/api/models/" + encodeURIComponent(m.artifact.artifact_id), "DELETE"); loadInstalled(); }) }))));
  });

  // ---- Playground --------------------------------------------------------------------
  function drawChat() {
    const log = $("log");
    if (!log) return;
    const chat = state.chat;
    log.replaceChildren(...chat.history.map((h) => el("div", { class: "msg " + h.role },
      el("b", { text: h.role === "user" ? t("pg.you") : t("pg.model_") }), h.content)));
    log.scrollTop = log.scrollHeight;
    $("usage").textContent = chat.usage ? t("pg.usage") + ": " + Object.entries(chat.usage)
      .map(([key, value]) => key + "=" + (Math.round(value * 100) / 100)).join(", ") : "";
    $("btn-send").disabled = chat.busy;
    $("btn-stop").disabled = !chat.busy || chat.stopRequested;
  }
  const cancelChat = (jobId) => api("/api/jobs/" + encodeURIComponent(jobId) + "/cancel", "POST");
  const stopChat = guarded(async () => {
    const chat = state.chat;
    chat.stopRequested = true;
    drawChat();
    try {
      if (chat.jobId) await cancelChat(chat.jobId);
    } catch (e) {
      if (chat === state.chat) { chat.stopRequested = false; drawChat(); throw e; }
    }
  });

  async function renderPlayground() {
    const s = $("screen-playground");
    const prevMsg = $("msg") ? $("msg").value : "";
    const sel = el("select", { id: "model-pick" });
    const log = el("div", { id: "log", role: "log", "aria-live": "polite", tabindex: "0" });
    const msg = el("textarea", { id: "msg", rows: "3", value: prevMsg });
    msg.value = prevMsg;
    const send = el("button", { type: "button", class: "primary", id: "btn-send", text: t("pg.send") });
    const stop = el("button", { type: "button", id: "btn-stop", text: t("pg.stop"), disabled: true });
    const fresh = el("button", { type: "button", text: t("pg.new") });
    const adv = el("details", {}, el("summary", { text: t("pg.adv") }),
      el("label", { for: "p-temp", text: t("pg.temp") }), el("input", { id: "p-temp", type: "number", step: "0.1", min: "0", max: "2" }), " ",
      el("label", { for: "p-topp", text: t("pg.topp") }), el("input", { id: "p-topp", type: "number", step: "0.05", min: "0.05", max: "1" }), " ",
      el("label", { for: "p-max", text: t("pg.max") }), el("input", { id: "p-max", type: "number", min: "1", max: "32768" }));
    const usage = el("p", { class: "muted", id: "usage" });
    s.replaceChildren(el("h1", { text: t("nav.playground") }), el("div", { class: "row" }, el("label", { for: "model-pick", text: t("pg.model") }), sel), log, usage,
      el("label", { for: "msg", text: t("pg.msg") }), msg, el("div", { class: "row" }, send, stop, fresh), adv);
    drawChat();
    fresh.addEventListener("click", guarded(async () => {
      const old = state.chat;
      state.chat = newChat();
      if (old.source) old.source.close();
      msg.value = "";
      drawChat();
      msg.focus();
      if (old.jobId) await cancelChat(old.jobId);
    }));
    stop.addEventListener("click", stopChat);
    const submit = guarded(async () => {
      const text = msg.value.trim();
      const chat = state.chat, artifact = sel.value;
      if (!text || chat.busy || !artifact) { if (!artifact) toast(t("pg.pick")); return; }
      const p = {};
      for (const [id, key] of [["p-temp", "temperature"], ["p-topp", "top_p"], ["p-max", "max_tokens"]]) {
        if ($(id).value !== "") p[key] = Number($(id).value);
      }
      chat.busy = true;
      chat.stopRequested = false;
      drawChat();
      try {
        const profile = await api("/api/models/load", "POST", { artifact_id: artifact });
        if (chat !== state.chat) return;
        if (chat.stopRequested) { chat.busy = false; drawChat(); return; }
        const body = { profile_id: profile.profile_id, messages: [...chat.history, { role: "user", content: text }] };
        if (Object.keys(p).length) body.params = p;
        const r = await api("/api/chat", "POST", body);
        if (chat !== state.chat) { await cancelChat(r.job_id); return; }
        chat.history.push({ role: "user", content: text }, { role: "assistant", content: "" });
        const input = $("msg");
        if (input && input.value.trim() === text) input.value = "";
        chat.usage = null;
        stream(chat, r.job_id);
        drawChat();
      } catch (e) {
        if (chat === state.chat) { chat.busy = false; drawChat(); throw e; }
      }
    });
    send.addEventListener("click", submit);
    msg.addEventListener("keydown", (ev) => { if (ev.key === "Enter" && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); submit(); } });
    let models = [];
    try { models = (await api("/api/models")).models; } catch (e) { toast(errText(e)); }
    if ($("model-pick") !== sel) return;
    sel.append(el("option", { value: "", text: models.length ? t("pg.pick") : t("pg.nomodel") }));
    for (const m of models) sel.append(el("option", { value: m.artifact.artifact_id, text: m.artifact.repo.repo_id + (m.loaded ? " · " + t("pg.loaded") : ""), selected: m.loaded }));
  }
  function stream(chat, jobId) {
    chat.jobId = jobId;
    const es = new EventSource("/api/chat/" + encodeURIComponent(jobId) + "/events");  // browser resends Last-Event-ID on reconnect
    chat.source = es;
    const current = () => state.chat === chat && chat.source === es;
    const finish = () => {
      es.close();
      if (!current()) return;
      chat.source = null;
      chat.jobId = null;
      chat.busy = false;
      drawChat();
    };
    es.addEventListener("delta", (ev) => {
      if (!current()) return;
      chat.history[chat.history.length - 1].content += JSON.parse(ev.data).text;
      drawChat();
    });
    es.addEventListener("usage", (ev) => {
      if (!current()) return;
      chat.usage = JSON.parse(ev.data).usage;
      drawChat();
    });
    es.addEventListener("done", finish);
    es.addEventListener("error", (ev) => {
      if (!current()) return;
      if (ev.data) { const e = JSON.parse(ev.data).error; if (e && e.code !== "CANCELLED") toast(errText(e)); finish(); }
      else if (es.readyState === EventSource.CLOSED) finish();
    });
    if (chat.stopRequested) stopChat();
  }

  // ---- boot --------------------------------------------------------------------------
  function render() {
    if (state.screen === "home") renderHome();
    else if (state.screen === "models") { $("screen-models").dataset.built = ""; renderModels(); }
    else renderPlayground();
  }
  async function boot() {
    document.querySelectorAll("#nav button").forEach((b) => b.addEventListener("click", () => show(b.dataset.screen)));
    $("locale").addEventListener("change", (e) => { state.locale = e.target.value; localStorage.setItem("cognia.locale", state.locale); applyLocale(); });
    $("job-indicator").addEventListener("click", (e) => { e.preventDefault(); show("models"); });
    try { state.csrf = (await api("/api/session")).csrf; } catch (e) { toast(errText(e)); }
    const start = (location.hash || "#home").slice(1);
    state.screen = ["home", "models", "playground"].includes(start) ? start : "home";
    $("locale").value = state.locale;
    document.querySelectorAll("[data-i18n]").forEach((n) => (n.textContent = t(n.dataset.i18n)));
    show(state.screen);
    pollJobs();   // a refresh resumes job views from the durable store via /api/jobs
  }
  boot();
})();
