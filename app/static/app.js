/* LowPoly Continuum — local UI */
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fmt = (n, d = 1) => (Number.isFinite(Number(n)) ? Number(n).toFixed(d) : "—");
const fmtTime = (iso) => {
  if (!iso) return "";
  const d = new Date(iso);
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
};
const clamp = (n, a, b) => Math.max(a, Math.min(b, n));

const SAMPLE_SCRIPT = `# title: The Last Signal
# style: A rain-soaked relay station on a dead moon, cables in the mud, a broken antenna against a violet sky.
# character MARA: rate=1; pitch=2
# character ORIN: rate=-1; pitch=-2

MARA: The relay is still warm. Someone was here.
ORIN: Then we should leave before they come back.
MARA: No. Listen. It's speaking in my mother's voice.
ORIN: That isn't her. That's the thing wearing her signal.
MARA: I know. I still need to hear the rest.
ORIN: If you answer it, we both stay on this moon.`;

const S = {
  config: null,
  models: { video: [], tts: [], lipsync: [] },
  voices: [],
  downloads: {},
  projects: [],
  project: null,
  selectedId: null,
  consoleOpen: false,
  tab: "console",
  previewSegment: null,
  previewUrl: "",
  poll: null,
  busy: false,
  modalMode: "new",
  cast: {},
  hardware: {},
  settings: {},
  endpoints: { active: "auto", endpoints: [] },
  logsAutoScroll: true,
};

/* ------------------------------------------------------------------ API */
async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  let data = {};
  try { data = await res.json(); } catch { /* ignore */ }
  if (!res.ok || data.ok === false) {
    throw new Error(data.error || `${res.status} ${res.statusText}`);
  }
  return data;
}

function toast(message, kind = "") {
  const node = document.createElement("div");
  node.className = `toast ${kind}`;
  node.textContent = message;
  $("#toastStack").appendChild(node);
  setTimeout(() => { node.style.opacity = "0"; node.style.transform = "translateY(5px)"; }, 4200);
  setTimeout(() => node.remove(), 4700);
}

function setBusy(value, label = "") {
  S.busy = value;
  const btn = $("#runBtn");
  btn.disabled = value || !S.project;
  if (label) btn.textContent = label;
}

/* ------------------------------------------------------------------ init */
document.addEventListener("DOMContentLoaded", () => {
  bindStatic();
  boot();
});

async function boot() {
  try {
    const [cfg, models, voices, projects, usage, endpointState] = await Promise.all([
      api("/api/config"),
      api("/api/models"),
      api("/api/voices"),
      api("/api/projects"),
      api("/api/usage"),
      api("/api/endpoints"),
    ]);
    S.config = cfg;
    S.models = models.models;
    S.voices = voices.voices || [];
    S.projects = projects.projects || [];
    S.endpoints = endpointState;
    S.hardware = { ...(cfg.hardware || {}) };
    if (S.hardware.profile === "auto" && !S.hardware.vram_gb && cfg.detected_gpu?.vram_gb) {
      S.hardware.vram_gb = cfg.detected_gpu.vram_gb;
    }
    S.settings = { ...(cfg.models_settings || {}) };
    hydrateSelects();
    renderHardwareOptions();
    renderProjects();
    renderUsageMini(usage.usage);
    renderModelsConsole(usage.model_pool || models.models);
    showEmpty();
    if (S.projects.length) toast("Local studio ready. Pick a scene or start a new one.", "ok");
  } catch (err) {
    toast(`Startup failed: ${err.message}`, "error");
    console.error(err);
  }
}

/* ------------------------------------------------------------------ static bindings */
function bindStatic() {
  $("#newBtn").onclick = () => openProjectModal("new");
  $("#emptyNewBtn").onclick = () => openProjectModal("new");
  $("#refreshBtn").onclick = () => refreshAll();
  $("#settingsBtn").onclick = () => openSettings();
  $("#addEndpointBtn").onclick = () => addEndpoint();
  $("#consoleBtn").onclick = () => toggleConsole();
  $("#closeConsole").onclick = () => toggleConsole(false);
  $("#runBtn").onclick = () => runProject();
  $("#cancelBtn").onclick = () => cancelProject();
  $("#openVoiceBtn").onclick = () => openCastModal();
  $("#editProjectBtn").onclick = () => openProjectModal("edit");
  $("#scriptBtn").onclick = () => openScriptModal();
  $("#reviewSwitch").onclick = () => toggleReview();
  ["#modalReviewVoice", "#modalReviewSegments"].forEach((sel) => {
    $(sel).onclick = () => setSwitch($(sel), !$(sel).classList.contains("on"));
  });
  $$(".tab").forEach((tab) => {
    tab.onclick = () => setConsoleTab(tab.dataset.tab);
  });
  $$("[data-close]").forEach((btn) => {
    btn.onclick = () => closeModal(btn.dataset.close);
  });
  $("#projectModal").onclick = (e) => { if (e.target.id === "projectModal") closeModal("projectModal"); };
  $("#settingsModal").onclick = (e) => { if (e.target.id === "settingsModal") closeModal("settingsModal"); };
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { closeModal("projectModal"); closeModal("settingsModal"); closeCastModal(); }
  });

  // New project modal controls
  $("#scriptInput").addEventListener("input", () => { scheduleEstimate(); });
  ["#styleInput", "#negativeInput", "#sceneInput"].forEach((sel) => {
    $(sel).addEventListener("input", scheduleEstimate);
  });
  $("#hwProfile").onchange = () => {
    const p = (S.config.hardware_profiles || []).find((x) => x.id === $("#hwProfile").value);
    if (p) {
      $("#vramRange").value = p.vram_gb;
      $("#vramValue").textContent = `${p.vram_gb} GB`;
      $("#qualitySelect").value = p.quality || "balanced";
    }
    updateModalHardware();
    scheduleEstimate();
  };
  $("#vramRange").oninput = () => {
    $("#vramValue").textContent = `${$("#vramRange").value} GB`;
    updateModalHardware();
    scheduleEstimate();
  };
  ["#qualitySelect", "#aspectSelect", "#targetSelect"].forEach((sel) => $(sel).addEventListener("change", () => { updateModalHardware(); scheduleEstimate(); }));
  ["#customWidth", "#customHeight", "#customFps", "#customSegment"].forEach((sel) => $(sel).addEventListener("input", () => { updateModalHardware(); scheduleEstimate(); }));
  $("#refreshVoices").onclick = async () => {
    try {
      const data = await api("/api/voices");
      S.voices = data.voices || [];
      renderCastEditor($("#scriptInput").value);
      toast("Voice list refreshed.", "ok");
    } catch (err) { toast(err.message, "error"); }
  };
  $("#createRunBtn").onclick = () => createProject(true);
  $("#createDraftBtn").onclick = () => createProject(false);

  // Settings
  $("#saveSettingsBtn").onclick = saveSettings;
  $("#detectGpuBtn").onclick = detectGpu;
  $("#settingsHwProfile").onchange = updateSettingsEffective;
  $("#settingsVram").oninput = updateSettingsEffective;

  // Modal model switches
  ["#modalVideoModel", "#modalTtsModel", "#modalLipsyncModel"].forEach((sel) => $(sel).addEventListener("change", scheduleEstimate));

  // Live project controls
  ["#videoModel", "#ttsModel", "#lipsyncModel"].forEach((sel) => $(sel).addEventListener("change", onProjectModelChange));
}

/* ------------------------------------------------------------------ model selects */
function hydrateSelects() {
  const fill = (select, kind, selected) => {
    const list = S.models[kind] || [];
    const auto = `<option value="auto">Auto · best available</option>`;
    select.innerHTML = auto + list.map((m) => `<option value="${esc(m.id)}">${esc(m.label)}</option>`).join("");
    select.value = selected && (selected === "auto" || list.some((m) => m.id === selected)) ? selected : "auto";
  };
  fill($("#videoModel"), "video", S.project?.config?.video_model);
  fill($("#ttsModel"), "tts", S.project?.config?.tts_model);
  fill($("#lipsyncModel"), "lipsync", S.project?.config?.lipsync_model);
  fill($("#modalVideoModel"), "video", S.config?.model_defaults?.video || "auto");
  fill($("#modalTtsModel"), "tts", S.config?.model_defaults?.tts || "auto");
  fill($("#modalLipsyncModel"), "lipsync", S.config?.model_defaults?.lipsync || "auto");
  updateModelNotes();
}

function modelById(kind, id) {
  return (S.models[kind] || []).find((m) => m.id === id);
}
function modelNote(kind, id) {
  const selected = id && id !== "auto" ? modelById(kind, id) : null;
  if (!selected) {
    const auto = (S.models[kind] || []).find((m) => m.available);
    return auto ? `Auto selects ${auto.label}.` : `No ${kind} model available.`;
  }
  return selected.available ? selected.description : `Unavailable: ${selected.detail}`;
}
function updateModelNotes() {
  $("#videoModelNote").textContent = modelNote("video", $("#videoModel").value);
  $("#ttsModelNote").textContent = modelNote("tts", $("#ttsModel").value);
  $("#lipsyncModelNote").textContent = modelNote("lipsync", $("#lipsyncModel").value);
  [`#videoModelNote`, `#ttsModelNote`, `#lipsyncModelNote`].forEach((sel) => {
    const id = $(sel.replace("Note", "")).value;
    const kind = sel.includes("video") ? "video" : sel.includes("tts") ? "tts" : "lipsync";
    const m = id !== "auto" ? modelById(kind, id) : null;
    $(sel).classList.toggle("bad", !!m && !m.available);
  });
}
function onProjectModelChange() {
  if (!S.project) return;
  const patch = {
    config: {
      video_model: $("#videoModel").value,
      tts_model: $("#ttsModel").value,
      lipsync_model: $("#lipsyncModel").value,
    },
  };
  updateModelNotes();
  api(`/api/projects/${S.project.id}`, { method: "PATCH", body: patch })
    .then(() => { toast("Model choice saved for the next run.", "ok"); refreshProject(); })
    .catch((err) => toast(err.message, "error"));
}

/* ------------------------------------------------------------------ hardware */
function renderHardwareOptions() {
  const profiles = S.config?.hardware_profiles || [];
  const options = `<option value="auto">Auto detect / safe</option>` + profiles.map((p) => `<option value="${p.id}">${esc(p.label)} — ${p.width}×${p.height}</option>`).join("");
  $("#hwProfile").innerHTML = options;
  $("#settingsHwProfile").innerHTML = options;
  const hw = S.hardware || {};
  $("#hwProfile").value = hw.profile || "auto";
  const vram = Number(hw.vram_gb || S.config?.detected_gpu?.vram_gb || 6);
  $("#vramRange").value = clamp(vram, 2, 24);
  $("#vramValue").textContent = `${$("#vramRange").value} GB`;
  $("#qualitySelect").value = hw.quality || "balanced";
  $("#aspectSelect").value = hw.aspect || "16:9";
  $("#customWidth").value = hw.width || "";
  $("#customHeight").value = hw.height || "";
  $("#customFps").value = hw.fps || "";
  $("#customSegment").value = hw.segment_seconds || "";
  $("#detectedGpu").textContent = S.config?.detected_gpu?.name
    ? `${S.config.detected_gpu.name}${S.config.detected_gpu.vram_gb ? " · " + S.config.detected_gpu.vram_gb + " GB" : ""}`
    : "GPU not detected";
  const d = S.config?.detected_gpu;
  $("#hwNote").textContent = d?.warning || (S.config?.detected_gpu?.name ? `Detected: ${S.config.detected_gpu.name}. Override if Windows reports a capped value.` : "Pick a preset manually.");
  updateModalHardware();
  // Settings values
  $("#settingsHwProfile").value = hw.profile || "auto";
  $("#settingsVram").value = clamp(vram, 2, 24);
  $("#settingsQuality").value = hw.quality || "balanced";
  updateSettingsEffective();
}

function modalHardware() {
  const hw = {
    profile: $("#hwProfile").value,
    vram_gb: Number($("#vramRange").value),
    quality: $("#qualitySelect").value,
    aspect: $("#aspectSelect").value,
    low_vram: true,
  };
  for (const [key, sel] of [
    ["width", "#customWidth"],
    ["height", "#customHeight"],
    ["fps", "#customFps"],
    ["segment_seconds", "#customSegment"],
  ]) {
    const value = Number($(sel).value);
    if (Number.isFinite(value) && value > 0) hw[key] = value;
  }
  return hw;
}
function computeEffective(hw) {
  const p = (S.config?.hardware_profiles || []).find((x) => x.id === hw.profile);
  const base = p || { width: 640, height: 360, fps: 16, segment_seconds: 5, label: "auto" };
  const q = hw.quality === "low" ? 0.78 : hw.quality === "high" ? 1.18 : 1;
  const round8 = (v) => Math.max(64, Math.round(v / 8) * 8);
  const ar = hw.aspect === "4:3" ? [4, 3] : hw.aspect === "1:1" ? [1, 1] : hw.aspect === "9:16" ? [9, 16] : [16, 9];
  let w, h;
  if (ar[0] >= ar[1]) {
    w = round8(Number(hw.width) || base.width * q);
    h = round8(w * ar[1] / ar[0]);
  } else {
    h = round8(Number(hw.height) || base.height * q);
    w = round8(h * ar[0] / ar[1]);
  }
  const fps = clamp(Number(hw.fps) || base.fps, 8, 30);
  const maxSegment = Number(hw.max_segment_seconds) || base.max_segment_seconds || 10;
  const segment = clamp(Number(hw.segment_seconds) || base.segment_seconds, 2, maxSegment);
  return { ...base, width: w, height: h, fps, segment_seconds: segment, quality: hw.quality };
}
function updateModalHardware() {
  const hw = modalHardware();
  const eff = computeEffective(hw);
  $("#effectiveRender").textContent = `Scaled render: ${eff.width}×${eff.height} · ${eff.fps} fps · ${eff.segment_seconds}s segments · ${eff.label || "auto"}.`;
}
function updateSettingsEffective() {
  const hw = {
    profile: $("#settingsHwProfile").value,
    vram_gb: Number($("#settingsVram").value),
    quality: $("#settingsQuality").value,
    aspect: S.config?.hardware?.aspect || "16:9",
    low_vram: true,
  };
  const eff = computeEffective(hw);
  $("#settingsEffective").textContent = `Effective: ${eff.width}×${eff.height}, ${eff.fps} fps, ${eff.segment_seconds}s segments, ${hw.vram_gb} GB VRAM target.`;
}

/* ------------------------------------------------------------------ project modal */
function openProjectModal(mode = "new") {
  S.modalMode = mode;
  const cfg = S.config || {};
  $("#projectModal").classList.remove("hidden");
  $("#modalEyebrow").textContent = mode === "edit" ? "EDIT SETUP" : "NEW SCENE";
  $("#modalTitle").textContent = mode === "edit" ? "Tune this scene" : "Set up a continuation scene";
  $("#createRunBtn").textContent = mode === "edit" ? "Duplicate & run →" : "Create & run →";
  $("#createDraftBtn").textContent = mode === "edit" ? "Save changes" : "Save as draft";
  const p = S.project;
  $("#scriptInput").value = mode === "edit" && p ? p.config.script : SAMPLE_SCRIPT;
  $("#styleInput").value = mode === "edit" && p ? p.config.style.positive : cfg.style?.positive || "";
  $("#negativeInput").value = mode === "edit" && p ? p.config.style.negative : cfg.style?.negative || "";
  $("#sceneInput").value = mode === "edit" && p ? p.config.style.scene || "" : "";
  $("#seedInput").value = mode === "edit" && p ? p.config.seed : 42;
  $("#targetSelect").value = mode === "edit" && p ? String(Math.round(p.config.target_seconds || 26)) : "26";
  if (mode === "edit" && p) {
    S.hardware = { ...(p.config.hardware || S.hardware) };
    renderHardwareOptions();
    const rv = p.config.review || {};
    setSwitch($("#modalReviewVoice"), rv.voice !== false);
    setSwitch($("#modalReviewSegments"), rv.segments !== false);
    $("#modalVideoModel").value = p.config.video_model || "auto";
    $("#modalTtsModel").value = p.config.tts_model || "auto";
    $("#modalLipsyncModel").value = p.config.lipsync_model || "auto";
  } else {
    S.hardware = { ...(cfg.hardware || S.hardware) };
    renderHardwareOptions();
    setSwitch($("#modalReviewVoice"), true);
    setSwitch($("#modalReviewSegments"), true);
  }
  renderCastEditor($("#scriptInput").value);
  scheduleEstimate();
}

function closeModal(id) {
  if (id) $(`#${id}`)?.classList.add("hidden");
}
function setSwitch(btn, on) {
  btn.classList.toggle("on", !!on);
}

async function scheduleEstimate() {
  clearTimeout(scheduleEstimate._t);
  scheduleEstimate._t = setTimeout(estimateNow, 280);
}
async function estimateNow() {
  const script = $("#scriptInput").value;
  if (!script.trim()) {
    $("#estimateGrid").innerHTML = `<div class="est-item"><div class="k">lines</div><div class="v">0</div></div>`;
    return;
  }
  try {
    const data = await api("/api/estimate", {
      method: "POST",
      body: {
        script,
        hardware: modalHardware(),
        target_seconds: Number($("#targetSelect").value),
      },
    });
    S.estimate = data;
    renderEstimate(data);
    renderCastEditor(script, data.characters || []);
  } catch (err) {
    $("#estimateWarn").textContent = err.message;
    $("#estimateWarn").classList.remove("hidden");
  }
}
function renderEstimate(data) {
  const total = data.estimated_seconds || 0;
  $("#estimatePill").textContent = total >= 23 && total <= 30 ? "target ok" : total > 30 ? "over" : "short";
  $("#estimatePill").className = "pill " + (total >= 23 && total <= 30 ? "good" : total > 30 ? "bad" : "warn");
  $("#estimateGrid").innerHTML = `
    <div class="est-item"><div class="k">lines</div><div class="v">${data.lines}</div></div>
    <div class="est-item"><div class="k">holds</div><div class="v">${data.holds}</div></div>
    <div class="est-item"><div class="k">dialogue</div><div class="v">${fmt(data.dialogue_seconds)}s</div></div>
    <div class="est-item"><div class="k">estimated</div><div class="v">${fmt(total)}s</div></div>
    <div class="est-item"><div class="k">tokens est.</div><div class="v">${data.tokens_estimated}</div></div>
    <div class="est-item"><div class="k">words</div><div class="v">${data.words}</div></div>`;
  const warn = $("#estimateWarn");
  if (total > 30.6) {
    warn.textContent = "This script is over the 30s target. Shorten lines or lower the target; the renderer will warn and keep the full audio.";
    warn.classList.remove("hidden");
  } else if (total < 22.9) {
    warn.textContent = "The plan is under 23s; the app will add silent hold segments to reach the target.";
    warn.classList.remove("hidden");
  } else {
    warn.classList.add("hidden");
  }
}

function voiceOptionsHtml(selected = "", compact = false) {
  if (!S.voices.length) return `<option value="">Default voice</option>`;
  const groups = [
    ["kokoro", "Kokoro · offline neural"],
    ["edge", "Edge · online neural"],
    ["windows", "Windows · offline"],
  ];
  let html = `<option value="">Auto voice</option>`;
  const seen = new Set();
  for (const [provider, label] of groups) {
    const rows = S.voices.filter((v) => (v.provider || "windows") === provider);
    if (!rows.length) continue;
    html += `<optgroup label="${esc(label)}">`;
    for (const v of rows) {
      const id = v.id || v.name;
      if (seen.has(id)) continue;
      seen.add(id);
      const text = v.label || `${v.name}${v.gender ? " · " + v.gender : ""}`;
      html += `<option value="${esc(id)}" ${id === selected ? "selected" : ""}>${esc(compact ? v.name : text)}</option>`;
    }
    html += `</optgroup>`;
  }
  return html;
}

function renderCastEditor(script, estimateCharacters = null) {
  const chars = estimateCharacters || S.estimate?.characters || [];
  if (!chars.length) {
    $("#castEditor").innerHTML = `<div class="tiny muted">Add a line like <code>MARA: We should go.</code> to create a character.</div>`;
    return;
  }
  $("#castEditor").innerHTML = chars.map((c) => {
    const old = S.cast[c.name] || {};
    const voice = old.voice ?? c.voice ?? "";
    const rate = old.rate ?? c.rate ?? 0;
    const pitch = old.pitch ?? c.pitch ?? 0;
    return `<div class="cast-row" data-char="${esc(c.name)}">
      <div class="c-name"><span class="c-dot" style="background:${esc(c.color || "#7ee787")}"></span>${esc(c.name)}</div>
      <div><label class="label">voice</label><select class="cast-voice">${voiceOptionsHtml(voice)}</select></div>
      <div><label class="label">rate</label><input class="text-input cast-rate" type="number" min="-10" max="10" value="${rate}" /></div>
      <div><label class="label">pitch</label><input class="text-input cast-pitch" type="number" min="-10" max="10" value="${pitch}" /></div>
      <button class="btn small-btn cast-preview">Preview</button>
    </div>`;
  }).join("");
  $$("#castEditor .cast-row").forEach((row) => {
    const name = row.dataset.char;
    const voice = $(".cast-voice", row);
    const chosen = S.cast[name]?.voice ?? chars.find((c) => c.name === name)?.voice ?? "";
    if (voice) voice.value = chosen || voice.value;
    voice?.addEventListener("change", () => updateCast(name, { voice: voice.value }));
    $(".cast-rate", row)?.addEventListener("input", (e) => updateCast(name, { rate: Number(e.target.value) }));
    $(".cast-pitch", row)?.addEventListener("input", (e) => updateCast(name, { pitch: Number(e.target.value) }));
    $(".cast-preview", row)?.addEventListener("click", () => previewVoice(name, "This is how this character will sound."));
  });
}
function updateCast(name, patch) {
  S.cast[name] = { ...(S.cast[name] || {}), ...patch };
}

async function previewVoice(character, text = "") {
  const row = $$("#castEditor .cast-row").find((r) => r.dataset.char === character);
  const voice = row ? $(".cast-voice", row)?.value : S.cast[character]?.voice;
  const rate = row ? Number($(".cast-rate", row)?.value || 0) : S.cast[character]?.rate || 0;
  const pitch = row ? Number($(".cast-pitch", row)?.value || 0) : S.cast[character]?.pitch || 0;
  try {
    const data = await api("/api/tts/preview", {
      method: "POST",
      body: {
        project_id: S.project?.id || null,
        tts_model: $("#modalTtsModel")?.value || $("#ttsModel")?.value || "auto",
        character,
        voice,
        rate,
        pitch,
        text: text || "This is how this character will sound.",
      },
    });
    const audio = new Audio(data.url);
    audio.play().catch(() => {});
    toast("Voice preview playing.", "ok");
  } catch (err) { toast(err.message, "error"); }
}

async function createProject(runNow) {
  const script = $("#scriptInput").value.trim();
  if (!script) { toast("Add a script first.", "error"); return; }
  const hardware = modalHardware();
  const characters = $$("#castEditor .cast-row").map((row) => ({
    name: row.dataset.char,
    voice: $(".cast-voice", row)?.value || "",
    rate: Number($(".cast-rate", row)?.value || 0),
    pitch: Number($(".cast-pitch", row)?.value || 0),
  }));
  const body = {
    script,
    name: S.estimate?.title || "Untitled Scene",
    target_seconds: Number($("#targetSelect").value),
    seed: Number($("#seedInput").value || 42),
    hardware,
    characters,
    style_positive: $("#styleInput").value,
    style_negative: $("#negativeInput").value,
    scene: $("#sceneInput").value,
    video_model: $("#modalVideoModel").value,
    tts_model: $("#modalTtsModel").value,
    lipsync_model: $("#modalLipsyncModel").value,
    review: {
      voice: $("#modalReviewVoice").classList.contains("on"),
      segments: $("#modalReviewSegments").classList.contains("on"),
    },
  };
  setBusy(true, "Creating…");
  try {
    if (S.modalMode === "edit" && S.project && !runNow) {
      await api(`/api/projects/${S.project.id}`, {
        method: "PATCH",
        body: {
          config: {
            script,
            target_seconds: body.target_seconds,
            seed: body.seed,
            hardware,
            video_model: body.video_model,
            tts_model: body.tts_model,
            lipsync_model: body.lipsync_model,
            review: body.review,
            style: { positive: body.style_positive, negative: body.style_negative, scene: body.scene },
          },
        },
      });
      toast("Setup saved.", "ok");
      closeModal("projectModal");
      refreshProject();
      return;
    }
    const created = await api("/api/projects", { method: "POST", body });
    closeModal("projectModal");
    S.projects = (await api("/api/projects")).projects || [];
    renderProjects();
    await selectProject(created.project.id);
    if (runNow) await runProject();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    setBusy(false, "▶ Run");
  }
}

/* ------------------------------------------------------------------ projects */
async function refreshAll() {
  try {
    const [models, projects, usage, cfg] = await Promise.all([
      api("/api/models"),
      api("/api/projects"),
      api("/api/usage"),
      api("/api/config"),
    ]);
    S.models = models.models;
    S.projects = projects.projects || [];
    S.config = cfg;
    renderProjects();
    renderUsageMini(usage.usage);
    renderModelsConsole(usage.model_pool || models.models);
    hydrateSelects();
    updateModelNotes();
    if (S.project) await refreshProject();
    toast("Workspace refreshed.", "ok");
  } catch (err) { toast(err.message, "error"); }
}

async function loadProjects() {
  const data = await api("/api/projects");
  S.projects = data.projects || [];
  renderProjects();
}
function renderProjects() {
  const root = $("#projectList");
  if (!S.projects.length) {
    root.innerHTML = `<div class="empty-mini">No scenes yet.</div>`;
    return;
  }
  root.innerHTML = S.projects.map((p) => `
    <button class="project-item ${p.id === S.selectedId ? "active" : ""}" data-id="${esc(p.id)}">
      <span class="pi-name">${esc(p.name || "Untitled")}</span>
      <span class="pi-meta"><span>${esc(statusLabel(p.status))}</span><span>${p.duration ? fmt(p.duration) + "s" : "draft"}</span></span>
    </button>`).join("");
  $$(".project-item", root).forEach((btn) => btn.onclick = () => selectProject(btn.dataset.id));
}
function statusLabel(status) {
  return ({ draft: "draft", running: "running", waiting_review: "review", completed: "complete", failed: "failed", cancelled: "stopped" })[status] || status || "draft";
}

async function selectProject(id) {
  S.selectedId = id;
  S.previewSegment = null;
  S.previewUrl = "";
  renderProjects();
  await refreshProject();
  startPolling();
}
async function refreshProject() {
  if (!S.selectedId) return;
  try {
    const data = await api(`/api/projects/${S.selectedId}`);
    S.project = data.project;
    if (data.active === false && S.project.status === "running") {
      // The thread has exited; a status refresh will settle on completed/failed.
    }
    renderProject();
    const list = await api("/api/projects");
    S.projects = list.projects || [];
    renderProjects();
  } catch (err) {
    // Ignore transient fetch failures; polling resumes automatically.
  }
}
function startPolling() {
  clearInterval(S.poll);
  S.poll = setInterval(async () => {
    if (!S.selectedId) return;
    const active = S.project && ["running", "waiting_review"].includes(S.project.status);
    if (!active && S.project?.status) return;
    try {
      await refreshProject();
      const usage = await api("/api/usage");
      renderUsageMini(usage.usage);
      renderUsageConsole(usage.usage, S.project);
    } catch (err) {
      // A poll can race a server restart or navigation; the next tick retries.
    }
  }, 1400);
}

async function runProject() {
  if (!S.project) return;
  setBusy(true, "Starting…");
  try {
    await api(`/api/projects/${S.project.id}/run`, { method: "POST", body: {} });
    $("#runBtn").classList.add("hidden");
    $("#cancelBtn").classList.remove("hidden");
    toast("Run started. Review pauses are enabled where configured.", "ok");
    await refreshProject();
    startPolling();
  } catch (err) {
    toast(err.message, "error");
  } finally {
    setBusy(false, "▶ Run");
  }
}
async function cancelProject() {
  if (!S.project) return;
  try {
    await api(`/api/projects/${S.project.id}/cancel`, { method: "POST", body: {} });
    toast("Stopping after the current step…", "ok");
    setTimeout(refreshProject, 900);
  } catch (err) { toast(err.message, "error"); }
}

/* ------------------------------------------------------------------ render project */
function showEmpty() {
  $("#emptyStage").classList.remove("hidden");
  $("#projectView").classList.add("hidden");
  $("#runBtn").disabled = true;
  $("#cancelBtn").classList.add("hidden");
  $("#runBtn").classList.remove("hidden");
  $("#crumbName").textContent = "New scene";
}
function renderProject() {
  if (!S.project) return showEmpty();
  $("#emptyStage").classList.add("hidden");
  $("#projectView").classList.remove("hidden");
  $("#crumbName").textContent = S.project.name;
  $("#projectTitle").textContent = S.project.name;
  $("#projectEyebrow").textContent = (S.project.status || "draft").replace("_", " ").toUpperCase();
  $("#runBtn").classList.toggle("hidden", ["running", "waiting_review"].includes(S.project.status));
  $("#cancelBtn").classList.toggle("hidden", !["running", "waiting_review"].includes(S.project.status));
  $("#runBtn").disabled = S.busy || ["running", "waiting_review"].includes(S.project.status);
  renderMeta();
  renderStepper();
  renderModelsForProject();
  renderCastList();
  renderReview();
  renderPreview();
  renderTimeline();
  renderLogs();
  renderUsageMini(usageFromProject());
  renderUsageConsole(globalUsageCache || null, S.project);
  renderContinuity();
  const reviewOn = S.project.config?.review || {};
  setSwitch($("#reviewSwitch"), reviewOn.segments !== false || reviewOn.voice !== false);
}
function renderMeta() {
  const p = S.project;
  const eff = p.config?.effective || S.config?.effective_render || {};
  const final = p.final || {};
  const total = final.duration || (p.segments || []).reduce((a, s) => a + (s.duration || 0), 0);
  const chips = [
    `<span class="meta-chip">${esc(statusLabel(p.status))}</span>`,
    `<span class="meta-chip"><b>${fmt(total)}s</b> / ${fmt(p.config?.target_seconds || 26, 0)}s target</span>`,
    `<span class="meta-chip">${esc(eff.width || "—")}×${esc(eff.height || "—")} · ${esc(eff.fps || "—")} fps</span>`,
    `<span class="meta-chip">${esc(eff.profile_label || "custom")}</span>`,
    `<span class="meta-chip">${(p.segments || []).length} segments</span>`,
  ];
  if (final.file) chips.push(`<span class="meta-chip" style="color:var(--accent)">export ready</span>`);
  $("#projectMeta").innerHTML = chips.join("");
}
function renderStepper() {
  const steps = S.project.steps || [];
  const order = ["plan", "voice", "render", "stitch", "export"];
  $("#stepper").innerHTML = order.map((id, i) => {
    const s = steps.find((x) => x.id === id) || { status: "pending", label: id, detail: "", progress: 0 };
    return `<div class="step ${esc(s.status || "pending")}">
      <div class="step-top"><span class="step-num">${s.status === "done" ? "✓" : i + 1}</span><span class="step-label">${esc(s.label)}</span></div>
      <div class="step-detail">${esc(s.detail || "")}</div>
      <div class="step-bar"><span style="width:${Number(s.progress || (s.status === "done" ? 100 : 0))}%"></span></div>
    </div>`;
  }).join("");
}
function renderModelsForProject() {
  const c = S.project.config || {};
  if ($("#videoModel").value !== (c.video_model || "auto")) $("#videoModel").value = c.video_model || "auto";
  if ($("#ttsModel").value !== (c.tts_model || "auto")) $("#ttsModel").value = c.tts_model || "auto";
  if ($("#lipsyncModel").value !== (c.lipsync_model || "auto")) $("#lipsyncModel").value = c.lipsync_model || "auto";
  updateModelNotes();
  $("#modePill").textContent = c.resolved_video ? c.resolved_video : "auto";
  $("#modePill").className = "pill " + (c.resolved_video && c.resolved_video !== "procedural" ? "good" : "blue");
}
function renderCastList() {
  const chars = S.project.characters || [];
  $("#castList").innerHTML = chars.map((c) => `
    <div class="cast-chip"><span class="c-dot" style="background:${esc(c.color || "#7ee787")}"></span>
      <span class="c-name">${esc(c.name)}</span>
      <span class="c-voice">${esc(c.voice || "auto voice")}</span>
    </div>`).join("") || `<div class="tiny muted">No cast yet.</div>`;
}
function renderContinuity() {
  const scores = (S.project.segments || []).map((s) => s.boundary_score).filter((x) => x !== null && x !== undefined);
  const avg = scores.length ? scores.reduce((a, b) => a + b, 0) / scores.length : 0;
  $("#continuityBar").style.width = `${Math.round(avg * 100)}%`;
  $("#continuityText").textContent = scores.length
    ? `Boundary similarity ${(avg * 100).toFixed(0)}% · ${scores.length} join(s) checked.`
    : "Boundary QA starts after the first clip.";
}

/* ------------------------------------------------------------------ review */
function renderReview() {
  const review = S.project?.review;
  const banner = $("#reviewBanner");
  if (!review) {
    banner.classList.add("hidden");
    return;
  }
  banner.classList.remove("hidden");
  $("#reviewMessage").innerHTML = `<div>${esc(review.message || "Waiting for your approval.")}</div>`;
  const actions = $("#reviewActions");
  actions.innerHTML = "";
  const addBtn = (label, cls, fn) => {
    const b = document.createElement("button");
    b.className = `btn ${cls}`;
    b.textContent = label;
    b.onclick = fn;
    actions.appendChild(b);
    return b;
  };
  if (review.stage === "voice") {
    $("#reviewMessage").innerHTML = `
      <div>${esc(review.message)}</div>
      <div class="voice-editor" style="margin-top:8px;max-height:240px;overflow:auto">
        ${(S.project.segments || []).map((seg) => voiceLineHtml(seg)).join("")}
      </div>`;
    bindVoiceLines();
    addBtn("Re-run all voices", "ghost amber", () => retryAllVoices());
    addBtn("Approve voice", "approve", () => submitReview("approve"));
    addBtn("Cancel", "danger", () => submitReview("cancel"));
  } else if (review.stage === "segment") {
    const seg = (S.project.segments || []).find((s) => s.index === review.segment);
    if (seg) {
      $("#reviewMessage").innerHTML = `
        <div>${esc(review.message)}</div>
        <div class="review-editor" data-seg="${seg.index}" style="margin-top:8px;display:grid;grid-template-columns:1fr 90px;gap:6px">
          <textarea id="reviewPrompt" class="small-input" style="min-height:58px" placeholder="Visual prompt for this segment">${esc(seg.prompt || "")}</textarea>
          <div><label class="label">Seed</label><input id="reviewSeed" class="text-input" type="number" value="${esc(seg.seed || 42)}" /></div>
        </div>`;
    }
    addBtn("Regenerate this clip", "ghost amber", () => retrySegment(review.segment));
    if (review.allow_approve !== false) addBtn("Approve & continue", "approve", () => submitReview("approve", review.segment));
    addBtn("Cancel", "danger", () => submitReview("cancel"));
  } else {
    addBtn("Continue", "approve", () => submitReview("approve"));
  }
}
function voiceLineHtml(seg) {
  const voices = `<option value="">auto</option>` + voiceOptionsHtml(seg.voice || "", true);
  return `<div class="voice-line" data-seg="${seg.index}">
    <div>
      <div class="vl-char">${esc(seg.character || (seg.is_hold ? "HOLD" : "NARRATOR"))} <span class="muted">· ${fmt(seg.duration)}s</span></div>
      <div class="vl-text">${esc(seg.is_hold ? "(silent hold)" : seg.text || "")}</div>
      ${seg.audio_url ? `<audio controls preload="none" src="${esc(seg.audio_url)}"></audio>` : ""}
    </div>
    <div class="vl-actions">
      <select class="seg-voice" style="width:190px">${voices}</select>
      <button class="btn small-btn seg-regen">Regenerate</button>
    </div>
  </div>`;
}
function bindVoiceLines() {
  $$("#reviewMessage .voice-line").forEach((row) => {
    const idx = Number(row.dataset.seg);
    const seg = (S.project.segments || []).find((s) => s.index === idx);
    $(".seg-regen", row)?.addEventListener("click", async () => {
      try {
        setBusy(true, "Voicing…");
        await api(`/api/projects/${S.project.id}/segments/${idx}/voice`, {
          method: "POST",
          body: { voice: $(".seg-voice", row)?.value || "", text: seg?.text || "" },
        });
        toast(`Line ${idx + 1} re-voiced.`, "ok");
        await refreshProject();
      } catch (err) { toast(err.message, "error"); }
      finally { setBusy(false, "▶ Run"); }
    });
  });
}
async function submitReview(action, segment = null) {
  const overrides = {};
  if (action === "retry" && segment !== null) {
    overrides.prompt = $("#reviewPrompt")?.value || "";
    overrides.seed = Number($("#reviewSeed")?.value || 42);
  }
  try {
    await api(`/api/projects/${S.project.id}/review`, { method: "POST", body: { action, overrides } });
    toast(action === "approve" ? "Approved. Continuing…" : action === "retry" ? "Regenerating with your edits…" : "Cancelling…", "ok");
    await refreshProject();
  } catch (err) { toast(err.message, "error"); }
}
async function retrySegment(index) {
  const prompt = $("#reviewPrompt")?.value;
  const seed = Number($("#reviewSeed")?.value || 42);
  try {
    await api(`/api/projects/${S.project.id}/review`, { method: "POST", body: { action: "retry", overrides: { prompt, seed } } });
    toast("Regenerating this segment with your prompt/seed.", "ok");
    await refreshProject();
  } catch (err) { toast(err.message, "error"); }
}
async function retryAllVoices() {
  try {
    await api(`/api/projects/${S.project.id}/voice/retry`, { method: "POST", body: {} });
    toast("Re-running all voices with the current cast.", "ok");
    await refreshProject();
  } catch (err) { toast(err.message, "error"); }
}

/* ------------------------------------------------------------------ preview */
function renderPreview() {
  const p = S.project;
  const segments = p.segments || [];
  const reviewSeg = p.review?.stage === "segment" ? p.review.segment : null;
  let seg = S.previewSegment !== null ? segments.find((s) => s.index === S.previewSegment) : null;
  if (!seg && reviewSeg !== null) seg = segments.find((s) => s.index === reviewSeg);
  if (!seg) seg = [...segments].reverse().find((s) => s.file_url) || segments[0];
  const useFinal = !S.previewSegment && p.final?.url;
  const url = useFinal ? p.final.url : seg?.file_url || p.config?.reference_url || "";
  const wrap = $("#videoWrap");
  if (url && url !== S.previewUrl) {
    S.previewUrl = url;
    if (url.endsWith(".wav")) {
      wrap.innerHTML = `<audio controls autoplay src="${esc(url)}" style="width:90%"></audio>`;
    } else if ((seg && !seg.file_url && p.config?.reference_url === url) || url.match(/\.(png|jpe?g|webp)(\?|$)/)) {
      wrap.innerHTML = `<img src="${esc(url)}" alt="reference frame" />`;
    } else {
      wrap.innerHTML = `<video controls autoplay playsinline src="${esc(url)}"></video>`;
    }
  }
  if (!url) {
    S.previewUrl = "";
    wrap.innerHTML = `<div class="video-empty">Render a segment to see it here.</div>`;
  }
  const switchBtns = [];
  if (p.final?.url) switchBtns.push(`<button data-final="1" class="${useFinal ? "active" : ""}">Final</button>`);
  segments.filter((s) => s.file_url).slice(0, 8).forEach((s) => {
    switchBtns.push(`<button data-seg="${s.index}" class="${!useFinal && seg?.index === s.index ? "active" : ""}">${s.index + 1}</button>`);
  });
  $("#previewSwitch").innerHTML = switchBtns.join("");
  $$("#previewSwitch button").forEach((b) => {
    b.onclick = () => {
      S.previewSegment = b.dataset.final ? null : Number(b.dataset.seg);
      S.previewUrl = "";
      renderPreview();
    };
  });
  const chips = [];
  if (seg) {
    chips.push(`<span class="meta-chip">${esc(seg.character || "HOLD")} · ${fmt(seg.duration)}s</span>`);
    if (seg.boundary_score !== null && seg.boundary_score !== undefined) chips.push(`<span class="meta-chip">join ${Math.round(seg.boundary_score * 100)}%</span>`);
    if (seg.luma !== null && seg.luma !== undefined) chips.push(`<span class="meta-chip">luma ${fmt(seg.luma, 0)}</span>`);
    if (seg.warnings?.length) chips.push(`<span class="meta-chip" style="color:var(--amber)">${seg.warnings.length} warning${seg.warnings.length > 1 ? "s" : ""}</span>`);
  }
  if (p.final?.duration) chips.push(`<span class="meta-chip" style="color:var(--accent)">${fmt(p.final.duration)}s final</span>`);
  $("#previewInfo").innerHTML = chips.join("");
}

/* ------------------------------------------------------------------ timeline */
function renderTimeline() {
  const segments = S.project.segments || [];
  if (!segments.length) {
    $("#timeline").innerHTML = `<div class="tiny muted">The continuity map appears after planning.</div>`;
    return;
  }
  const reviewSeg = S.project.review?.stage === "segment" ? S.project.review.segment : null;
  $("#timeline").innerHTML = segments.map((s) => {
    const active = s.index === reviewSeg || s.index === S.previewSegment;
    const cls = [s.status || "pending", active ? "active" : ""].join(" ");
    const score = s.boundary_score ?? null;
    const scoreCls = score === null ? "" : score > 0.9 ? "good" : score > 0.8 ? "warn" : "bad";
    return `<button class="seg-card ${cls}" data-seg="${s.index}">
      <div class="seg-head"><span class="seg-num">SEG ${String(s.index + 1).padStart(2, "0")}</span><span class="pill" style="font-size:9px">${esc(s.status || "pending")}</span></div>
      <div class="seg-char"><span class="c-dot" style="width:7px;height:7px;border-radius:50%;background:${esc(charColor(s.character))};display:inline-block"></span>${esc(s.character || "HOLD")}</div>
      <div class="seg-thumb">${s.thumbnail_url ? `<img src="${esc(s.thumbnail_url)}" alt="" />` : `<span>${s.status === "rendering" ? "rendering…" : "no frame yet"}</span>`}</div>
      <div class="seg-line ${s.is_hold ? "hold" : ""}">${esc(s.is_hold ? "(silent hold)" : s.text || "")}</div>
      <div class="seg-foot">
        <span>${fmt(s.duration)}s</span>
        <span class="seg-scores">${score !== null ? `<span class="score ${scoreCls}">join ${Math.round(score * 100)}%</span>` : ""}${s.warnings?.length ? `<span class="score warn">⚠ ${s.warnings.length}</span>` : ""}</span>
      </div>
    </button>`;
  }).join("");
  $$("#timeline .seg-card").forEach((card) => {
    card.onclick = () => {
      const idx = Number(card.dataset.seg);
      S.previewSegment = idx;
      S.previewUrl = "";
      renderPreview();
      renderTimeline();
    };
  });
}
function charColor(name) {
  return (S.project?.characters || []).find((c) => c.name === name)?.color || "#7ee787";
}

/* ------------------------------------------------------------------ console */
function toggleConsole(force) {
  S.consoleOpen = force === undefined ? !S.consoleOpen : !!force;
  $("#consolePanel").classList.toggle("hidden", !S.consoleOpen);
}
function setConsoleTab(tab) {
  S.tab = tab;
  $$(".console-tabs .tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === tab));
  $("#consoleConsole").classList.toggle("hidden", tab !== "console");
  $("#consoleUsage").classList.toggle("hidden", tab !== "usage");
  $("#consoleModels").classList.toggle("hidden", tab !== "models");
  if (tab === "usage") renderUsageConsole(globalUsageCache, S.project);
  if (tab === "models") {
    renderModelsConsole(S.models);
    pollDownloads();
  }
}
function renderLogs() {
  const logs = S.project?.logs || [];
  const root = $("#consoleConsole");
  if (!logs.length) {
    root.innerHTML = `<div class="console-empty">Pipeline events will stream here.</div>`;
    return;
  }
  root.innerHTML = logs.slice(-300).map((l) => `<div class="log-line ${esc(l.level || "info")}"><span class="log-time">${fmtTime(l.t)}</span><span class="log-msg">${esc(l.message)}</span></div>`).join("");
  if (S.logsAutoScroll) root.scrollTop = root.scrollHeight;
}
function usageFromProject() {
  return S.project?.usage || {};
}
function renderUsageMini(usage) {
  if (!usage) return;
  $("#usageMini").innerHTML = `
    <div class="um-row"><span>tokens est.</span><b>${Number(usage.tokens_estimated || 0).toLocaleString()}</b></div>
    <div class="um-row"><span>compute units</span><b>${fmt(usage.compute_units, 0)}</b></div>
    <div class="um-row"><span>video</span><b>${fmt(usage.video_seconds, 1)}s</b></div>`;
}
function renderUsageConsole(usage, project) {
  const u = usage || project?.usage || {};
  const models = Object.entries(u.by_model || {});
  const endpoints = Object.entries(u.by_endpoint || {});
  const endpointLabel = (id) => (S.endpoints?.endpoints || []).find((ep) => ep.id === id)?.label || id;
  $("#consoleUsage").innerHTML = `
    <div class="usage-block">
      <h4>Session counter</h4>
      <div class="usage-total">${Number(u.tokens_estimated || 0).toLocaleString()}<span>token-equivalent</span></div>
      <div class="usage-row"><span>compute units</span><b>${fmt(u.compute_units, 0)}</b></div>
      <div class="usage-row"><span>video generated</span><b>${fmt(u.video_seconds, 1)}s</b></div>
      <div class="usage-row"><span>video frames</span><b>${Number(u.video_frames || 0).toLocaleString()}</b></div>
      <div class="usage-row"><span>lip-sync</span><b>${fmt(u.lipsync_seconds, 1)}s</b></div>
      <div class="usage-row"><span>TTS characters</span><b>${Number(u.tts_characters || 0).toLocaleString()}</b></div>
      <div class="usage-row"><span>local compute</span><b>${fmt(u.gpu_seconds, 1)}s</b></div>
    </div>
    <div class="usage-block"><h4>By model</h4>${models.length ? models.map(([key, v]) => `
      <div class="usage-row"><span>${esc(key)}</span><b>${v.requests || 0} req · ${fmt((v.compute_units || 0), 0)} u</b></div>`).join("") : `<div class="tiny muted">No usage yet.</div>`}</div>
    ${endpoints.length ? `<div class="usage-block"><h4>Remote GPU hours</h4>${endpoints.map(([id, v]) => `
      <div class="usage-row"><span>${esc(endpointLabel(id))}</span><b>${fmt((v.week_seconds || 0) / 3600, 2)}h this week · ${fmt((v.seconds || 0) / 3600, 2)}h total</b></div>`).join("")}</div>` : ""}
    <div class="tiny muted">Local models don't bill tokens. This counter mirrors an LLM usage view: token-equivalents for text, real compute units for audio/video. GPU hours track render time only; free tiers also count model loading and idle session time.</div>`;
}
async function pollDownloads() {
  clearTimeout(S.dlTimer);
  try {
    const data = await api("/api/models/downloads");
    S.downloads = data.downloads || {};
    renderModelsConsole(S.models);
    const working = Object.values(S.downloads).some((d) => d.state === "working");
    if (working) {
      S.dlTimer = setTimeout(pollDownloads, 1200);
      return;
    }
    const had = Object.keys(S.downloads || {}).length > 0;
    S.downloading = false;
    const fresh = await api("/api/models");
    S.models = fresh.models;
    hydrateSelects();
    renderModelsConsole(S.models);
    try {
      const v = await api("/api/voices");
      S.voices = v.voices || [];
    } catch (err) { /* voices refresh is best-effort */ }
    if (had) toast("Model pool updated.", "ok");
  } catch (err) {
    S.downloading = false;
  }
}

function renderModelsConsole(models) {
  const data = models?.video ? models : (models || S.models);
  const kinds = [["video", "Video"], ["tts", "Voice"], ["lipsync", "Lip-sync"]];
  const html = endpointChipsHtml() + `<div class="console-actions"><button class="btn small-btn" id="refreshModelsBtn">Refresh availability</button></div>` +
    kinds.map(([kind, label]) => `<div class="tiny muted" style="margin:10px 0 5px;text-transform:uppercase;letter-spacing:1px">${label}</div>` +
      (data[kind] || []).map((m) => {
        const q = m.quota_state;
        const dl = S.downloads[m.id] || {};
        const canDownload = !m.available && m.download && (!dl.state || dl.state === "error");
        const working = dl.state === "working";
        const pct = Math.max(0, Math.min(100, Number(dl.percent || 0)));
        return `<div class="model-card ${m.available ? "" : "off"}">
          <div class="mc-head"><span class="mc-name">${esc(m.label)}</span><span class="pill ${m.available ? "good" : "bad"}">${m.available ? "ready" : "offline"}</span></div>
          <div class="mc-desc">${esc(m.description || "")}</div>
          <div class="mc-detail">${esc(m.detail || "")}</div>
          ${q ? `<div class="quota-bar"><span style="width:${Math.min(100, q.limit ? (q.used / q.limit) * 100 : 0)}%"></span></div><div class="mc-detail">${q.used}/${q.limit} ${esc(q.field)}</div>` : ""}
          ${working ? `<div class="quota-bar"><span style="width:${pct}%"></span></div><div class="mc-detail">${esc(dl.detail || "Downloading…")} ${pct ? `· ${pct}%` : ""}</div>` : ""}
          ${dl.state === "done" ? `<div class="mc-detail" style="color:var(--green)">Installed. Press Refresh availability.</div>` : ""}
          ${dl.state === "error" ? `<div class="mc-detail" style="color:var(--red)">${esc(dl.detail || "Download failed.")}</div>` : ""}
          ${!m.available && !working ? `<div class="mc-detail" style="color:var(--amber)">${esc(m.install || "")}</div>` : ""}
          ${canDownload ? `<div class="mc-actions"><button class="btn small-btn download-model" data-id="${esc(m.id)}">Download${m.download.size_mb ? ` · ${m.download.size_mb} MB` : ""}</button></div>` : ""}
        </div>`;
      }).join("")).join("");
  const root = $("#consoleModels");
  root.innerHTML = html;
  $$(".download-model", root).forEach((btn) => {
    btn.onclick = async () => {
      if (S.downloading) return;
      S.downloading = true;
      btn.disabled = true;
      btn.textContent = "Starting…";
      try {
        await api("/api/models/download", { method: "POST", body: { id: btn.dataset.id } });
        toast("Download started. Progress appears here.", "ok");
        pollDownloads();
      } catch (err) {
        toast(err.message, "error");
        btn.disabled = false;
        S.downloading = false;
      }
    };
  });
  $$(".gpu-chip", root).forEach((btn) => {
    btn.onclick = () => activateEndpoint(btn.dataset.gpu);
  });
  const gpuRefresh = $("#consoleRefreshGpus", root);
  if (gpuRefresh) gpuRefresh.onclick = () => refreshEndpoints(true);
  if (Object.values(S.downloads).some((d) => d.state === "working")) pollDownloads();
  $("#refreshModelsBtn").onclick = async () => {
    try {
      const data = await api("/api/models");
      S.models = data.models;
      hydrateSelects();
      renderModelsConsole(data.models);
      toast("Model availability refreshed.", "ok");
    } catch (err) { toast(err.message, "error"); }
  };
}

/* ------------------------------------------------------------------ voice cast modal */
function openCastModal() {
  closeCastModal();
  const chars = S.project?.characters || [];
  const modal = document.createElement("div");
  modal.className = "modal-backdrop";
  modal.id = "castModal";
  modal.innerHTML = `<div class="modal"><div class="modal-head"><div><div class="eyebrow">VOICE CAST</div><h2>Character voices</h2></div><button class="icon-btn" id="castClose">×</button></div>
    <div class="modal-body">
      <div class="tiny muted" style="margin-bottom:10px">Changes apply to the next voice pass. Use Preview to hear a line without rendering video.</div>
      <div class="voice-editor">${chars.map((c) => `<div class="voice-line" data-char="${esc(c.name)}">
        <div><div class="vl-char"><span class="c-dot" style="width:7px;height:7px;background:${esc(c.color || "#7ee787")};display:inline-block;border-radius:50%"></span> ${esc(c.name)}</div>
        <div style="display:flex;gap:5px;margin-top:5px"><select class="cast-voice" style="max-width:240px">${voiceOptionsHtml(c.voice || "")}</select><input class="text-input cast-rate" style="width:62px" type="number" min="-10" max="10" value="${c.rate || 0}" title="rate" /><input class="text-input cast-pitch" style="width:62px" type="number" min="-10" max="10" value="${c.pitch || 0}" title="pitch" /></div></div>
        <div class="vl-actions"><button class="btn small-btn cast-edit-preview">Preview</button></div>
      </div>`).join("")}</div>
      <div class="modal-foot"><button class="btn ghost" id="castCancel">Cancel</button><button class="btn primary" id="castSave">Save cast</button></div>
    </div></div>`;
  document.body.appendChild(modal);
  modal.addEventListener("click", (e) => { if (e.target === modal) closeCastModal(); });
  $("#castClose").onclick = closeCastModal;
  $("#castCancel").onclick = closeCastModal;
  $$(".voice-line", modal).forEach((row) => {
    const name = row.dataset.char;
    const c = chars.find((x) => x.name === name);
    $(".cast-voice", row).value = c?.voice || "";
    $(".cast-edit-preview", row).onclick = () => previewCastFromModal(row, name);
  });
  $("#castSave").onclick = async () => {
    try {
      for (const row of $$(".voice-line", modal)) {
        await api(`/api/projects/${S.project.id}/characters/${encodeURIComponent(row.dataset.char)}`, {
          method: "PATCH",
          body: {
            voice: $(".cast-voice", row).value,
            rate: Number($(".cast-rate", row).value || 0),
            pitch: Number($(".cast-pitch", row).value || 0),
          },
        });
      }
      toast("Cast saved. Re-run voices to hear the changes.", "ok");
      closeCastModal();
      await refreshProject();
    } catch (err) { toast(err.message, "error"); }
  };
}
function closeCastModal() { $("#castModal")?.remove(); }
async function previewCastFromModal(row, name) {
  try {
    const data = await api("/api/tts/preview", {
      method: "POST",
      body: {
        project_id: S.project?.id,
        character: name,
        voice: $(".cast-voice", row).value,
        rate: Number($(".cast-rate", row).value || 0),
        pitch: Number($(".cast-pitch", row).value || 0),
        text: "This is how this character will sound.",
      },
    });
    new Audio(data.url).play().catch(() => {});
    toast("Preview playing.", "ok");
  } catch (err) { toast(err.message, "error"); }
}

/* ------------------------------------------------------------------ script modal */
function openScriptModal() {
  const p = S.project;
  if (!p) return;
  const modal = document.createElement("div");
  modal.className = "modal-backdrop";
  modal.id = "scriptModal";
  modal.innerHTML = `<div class="modal wide-modal"><div class="modal-head"><div><div class="eyebrow">SCRIPT</div><h2>Edit the scene script</h2></div><button class="icon-btn" id="scriptClose">×</button></div>
    <div class="modal-body">
      <div class="tiny muted" style="margin-bottom:8px">Saving rewrites the dialogue plan. Use "Duplicate & run" from Edit setup to render a fresh version.</div>
      <textarea id="scriptEdit" class="script-input" style="min-height:320px">${esc(p.config.script || "")}</textarea>
      <div class="modal-foot"><button class="btn ghost" id="scriptCancel">Cancel</button><button class="btn primary" id="scriptSave">Save script</button></div>
    </div></div>`;
  document.body.appendChild(modal);
  modal.addEventListener("click", (e) => { if (e.target === modal) modal.remove(); });
  $("#scriptClose").onclick = () => modal.remove();
  $("#scriptCancel").onclick = () => modal.remove();
  $("#scriptSave").onclick = async () => {
    try {
      await api(`/api/projects/${p.id}`, { method: "PATCH", body: { config: { script: $("#scriptEdit").value } } });
      toast("Script saved. It will be used the next time this scene runs.", "ok");
      modal.remove();
      await refreshProject();
    } catch (err) { toast(err.message, "error"); }
  };
}

/* ------------------------------------------------------------------ settings */
function openSettings() {
  $("#settingsModal").classList.remove("hidden");
  const hw = S.hardware || {};
  $("#settingsHwProfile").value = hw.profile || "auto";
  $("#settingsVram").value = clamp(Number(hw.vram_gb || S.config?.detected_gpu?.vram_gb || 6), 2, 24);
  $("#settingsQuality").value = hw.quality || "balanced";
  const ms = S.config?.models_settings || {};
  $("#setComfyWorkflow").value = ms.comfyui_workflow || "";
  $("#setVideoCommand").value = ms.video_command || "";
  $("#endpointLabel").value = "";
  $("#endpointUrl").value = "";
  $("#endpointHours").value = "";
  renderSettingsEndpoints();
  refreshEndpoints();
  $("#setPiperBin").value = ms.piper_bin || "";
  $("#setPiperModel").value = ms.piper_model || "";
  $("#setWav2lipDir").value = ms.wav2lip_dir || "";
  $("#setWav2lipCkpt").value = ms.wav2lip_checkpoint || "";
  $("#setLipsyncCommand").value = ms.lipsync_command || "";
  updateSettingsEffective();
}
async function saveSettings() {
  try {
    const hw = {
      profile: $("#settingsHwProfile").value,
      vram_gb: Number($("#settingsVram").value),
      quality: $("#settingsQuality").value,
      aspect: S.hardware.aspect || "16:9",
      low_vram: true,
    };
    await api("/api/settings/hardware", { method: "POST", body: hw });
    const models = {
      comfyui_workflow: $("#setComfyWorkflow").value,
      video_command: $("#setVideoCommand").value,
      piper_bin: $("#setPiperBin").value,
      piper_model: $("#setPiperModel").value,
      wav2lip_dir: $("#setWav2lipDir").value,
      wav2lip_checkpoint: $("#setWav2lipCkpt").value,
      lipsync_command: $("#setLipsyncCommand").value,
    };
    const data = await api("/api/settings/models", { method: "POST", body: models });
    S.models = data.models;
    S.hardware = hw;
    closeModal("settingsModal");
    hydrateSelects();
    toast("Settings saved.", "ok");
    if (S.project) await refreshProject();
  } catch (err) { toast(err.message, "error"); }
}
async function detectGpu() {
  try {
    const data = await api("/api/hardware");
    S.config.detected_gpu = data.detected;
    const detected = data.detected;
    if (detected.vram_gb) {
      $("#settingsVram").value = detected.vram_gb;
      $("#settingsHwProfile").value = detected.detected_profile || "auto";
      $("#detectedGpu").textContent = `${detected.name} · ${detected.vram_gb} GB`;
    }
    updateSettingsEffective();
    toast(`Detected: ${detected.name}${detected.vram_gb ? " · " + detected.vram_gb + " GB" : ""}`, "ok");
  } catch (err) { toast(err.message, "error"); }
}

/* ------------------------------------------------------------------ remote GPU pool */
function endpointChipsHtml() {
  const list = S.endpoints?.endpoints || [];
  if (!list.length) return "";
  const auto = S.endpoints.active === "auto";
  return `<div class="endpoint-strip">
    <span class="ep-strip-label">GPU</span>
    <button class="gpu-chip ${auto ? "active" : ""}" data-gpu="auto" title="Prefer the GPU with the most weekly budget left">Auto</button>
    ${list.map((ep) => `<button class="gpu-chip ${ep.active ? "active" : ""}" data-gpu="${esc(ep.id)}" title="${esc(ep.detail || "")}"><span class="gpu-dot ${ep.online ? "on" : ""}"></span>${esc(ep.label)}</button>`).join("")}
    <button class="link" id="consoleRefreshGpus" title="Test GPU endpoints">↻</button>
  </div>`;
}

function applyEndpointState(data) {
  if (!data) return;
  S.endpoints = data;
  if (S.config) {
    S.config.comfyui_endpoints = data.endpoints || [];
    S.config.comfyui_active = data.active;
  }
  renderSettingsEndpoints();
  renderModelsConsole(S.models);
  renderUsageConsole(globalUsageCache, S.project);
}

async function refreshEndpoints(notify = false) {
  const root = $("#endpointList");
  if (root && !(S.endpoints?.endpoints || []).length) {
    root.innerHTML = `<div class="tiny muted">Checking GPU endpoints…</div>`;
  }
  try {
    const data = await api("/api/endpoints");
    applyEndpointState(data);
    if (notify) toast(`${data.online || 0} GPU endpoint(s) online.`, "ok");
    return data;
  } catch (err) {
    if (notify) toast(err.message, "error");
  }
}

function renderSettingsEndpoints() {
  const root = $("#endpointList");
  if (!root) return;
  const data = S.endpoints || {};
  const list = data.endpoints || [];
  if (!list.length) {
    root.innerHTML = `<div class="tiny muted">No GPU endpoints yet. Add a Colab or Kaggle tunnel below.</div>`;
    return;
  }
  const auto = data.active === "auto";
  root.innerHTML = `<div class="endpoint-auto">
      <button class="btn small-btn ${auto ? "primary" : "ghost"}" id="autoEndpointBtn">Auto pick</button>
      <span class="tiny muted">prefer the endpoint with the most weekly budget left</span>
    </div>` +
    list.map((ep) => {
      const limit = Number(ep.weekly_hours || 0);
      const used = Number(ep.used_hours || 0);
      const pct = limit > 0 ? Math.min(100, (used / limit) * 100) : 0;
      const active = data.active === ep.id;
      const autoPick = auto && data.preferred === ep.id;
      const status = ep.online ? "online" : "offline";
      return `<div class="endpoint-row ${active ? "active" : ""}">
        <div class="ep-main">
          <div class="ep-title"><span class="gpu-dot ${ep.online ? "on" : ""}"></span>${esc(ep.label)}
            <span class="pill ${ep.online ? "good" : "bad"}">${status}</span>
            ${active ? `<span class="pill blue">active</span>` : ""}
            ${autoPick ? `<span class="pill warn">auto pick</span>` : ""}
          </div>
          <div class="ep-url">${esc(ep.url)}</div>
          <div class="ep-detail">${esc(ep.detail || "")}</div>
          <div class="ep-meter"><span style="width:${pct}%"></span></div>
          <div class="ep-detail">${limit > 0 ? `${fmt(used, 1)} / ${fmt(limit, 0)} h this week` : `${fmt(used, 1)} h tracked`}${ep.usage?.errors ? ` · ${ep.usage.errors} error(s)` : ""}</div>
        </div>
        <div class="ep-actions">
          ${active ? "" : `<button class="btn small-btn ep-activate" data-id="${esc(ep.id)}">Use</button>`}
          <button class="btn small-btn ep-test" data-id="${esc(ep.id)}">Test</button>
          <button class="btn small-btn ep-delete" data-id="${esc(ep.id)}">Remove</button>
        </div>
      </div>`;
    }).join("");
  const autoBtn = $("#autoEndpointBtn", root);
  if (autoBtn) autoBtn.onclick = () => activateEndpoint("auto");
  $$(".ep-activate", root).forEach((btn) => { btn.onclick = () => activateEndpoint(btn.dataset.id); });
  $$(".ep-test", root).forEach((btn) => { btn.onclick = () => testEndpoint(btn.dataset.id); });
  $$(".ep-delete", root).forEach((btn) => { btn.onclick = () => deleteEndpoint(btn.dataset.id); });
}

async function addEndpoint() {
  const url = $("#endpointUrl").value.trim();
  if (!url) { toast("Paste the GPU tunnel URL first.", "error"); return; }
  const btn = $("#addEndpointBtn");
  btn.disabled = true;
  btn.textContent = "Adding…";
  try {
    const data = await api("/api/endpoints", {
      method: "POST",
      body: {
        label: $("#endpointLabel").value.trim(),
        url,
        weekly_hours: Number($("#endpointHours").value || 0),
      },
    });
    applyEndpointState(data);
    $("#endpointLabel").value = "";
    $("#endpointUrl").value = "";
    $("#endpointHours").value = "";
    toast("GPU endpoint added.", "ok");
  } catch (err) {
    toast(err.message, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "Add GPU";
  }
}

async function activateEndpoint(id) {
  try {
    const data = await api(`/api/endpoints/${encodeURIComponent(id)}/activate`, { method: "POST" });
    applyEndpointState(data);
    toast(id === "auto" ? "Auto GPU selection enabled." : "Active GPU switched.", "ok");
  } catch (err) { toast(err.message, "error"); }
}

async function testEndpoint(id) {
  try {
    const data = await api(`/api/endpoints/${encodeURIComponent(id)}/test`, { method: "POST" });
    applyEndpointState(data);
    const row = (data.endpoints || []).find((ep) => ep.id === id);
    toast(row?.online ? `${row.label} is online.` : `${row?.label || "GPU"} is offline. ${row?.detail || ""}`, row?.online ? "ok" : "error");
  } catch (err) { toast(err.message, "error"); }
}

async function deleteEndpoint(id) {
  if (!window.confirm("Remove this GPU endpoint?")) return;
  try {
    const data = await api(`/api/endpoints/${encodeURIComponent(id)}`, { method: "DELETE" });
    applyEndpointState(data);
    toast("GPU endpoint removed.", "ok");
  } catch (err) { toast(err.message, "error"); }
}

/* ------------------------------------------------------------------ review toggle */
async function toggleReview() {
  if (!S.project) return;
  const cur = S.project.config.review || {};
  const on = !(cur.segments !== false && cur.voice !== false);
  const next = { voice: on, segments: on };
  try {
    await api(`/api/projects/${S.project.id}`, { method: "PATCH", body: { config: { review: next } } });
    S.project.config.review = next;
    setSwitch($("#reviewSwitch"), on);
    toast(on ? "Review pauses enabled." : "Auto mode: no review pauses.", "ok");
  } catch (err) { toast(err.message, "error"); }
}

/* ------------------------------------------------------------------ usage cache */
let globalUsageCache = null;
async function loadGlobalUsage() {
  try {
    const data = await api("/api/usage");
    globalUsageCache = data.usage;
    renderUsageMini(globalUsageCache);
    renderUsageConsole(globalUsageCache, S.project);
  } catch { /* ignore */ }
}
setInterval(loadGlobalUsage, 8000);
