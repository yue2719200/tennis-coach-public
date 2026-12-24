import {
  $, $$, BATCH_SCENE_OPTIONS, BATCH_STROKE_OPTIONS, MAX_BATCH_FILES,
  SCENE_LABELS, STAGE_LABELS, STEP_BY_STAGE, STROKE_LABELS, state,
} from "./state.js";
import { api, esc, fileDate, fileSizeText, fmtNum, fmtTime, toast } from "./utils.js";
import { bindRoiCanvas, paintRoiCanvas, sizeRoiCanvas } from "./roi.js";

let hooks = { loadSessions: async () => {}, openDetail: async () => {}, showView: () => {} };

export function configureBatchHooks(next) {
  hooks = { ...hooks, ...next };
}

export function stopJobPolling() {
  if (state.jobTimer) clearTimeout(state.jobTimer);
  state.jobTimer = null;
  state.liveProbeInFlight = false;
}

export function resetDraftUI() {
  stopJobPolling();
  state.draft = null;
  state.roi = null;
  state.roiDraft = null;
  state.batch = null;
  state.batchRoiDraft = null;
  state.jobId = null;
  state.liveSeq = -1;
  $("#setupPanel").classList.add("hidden");
  if ($("#batchPanel")) $("#batchPanel").classList.add("hidden");
  if ($("#batchResultPanel")) $("#batchResultPanel").classList.add("hidden");
  if ($("#batchRunStrip")) $("#batchRunStrip").classList.add("hidden");
  $("#analysisPanel").classList.add("hidden");
  $("#jobErrorPanel").classList.add("hidden");
  $("#uploadProgress").classList.add("hidden");
  $("#uploadSection").classList.remove("hidden");
  $("#dropzone").classList.remove("hidden");
  $("#fileInput").value = "";
  $("#roiHint").classList.remove("hidden");
  $("#roiLabel").textContent = "未框选 · 分析全画面";
  if ($("#setupVideoMeta")) $("#setupVideoMeta").textContent = "";
}

export function cancelUpload() {
  state.uploadCancelled = true;
  if (state.uploadXhr) {
    try { state.uploadXhr.abort(); } catch (_) { /* ignore */ }
    state.uploadXhr = null;
  }
}

export async function cancelRunningJob() {
  const jobId = state.jobId;
  if (state.batch && state.batch.running) {
    state.batch.cancelled = true;
  }
  stopJobPolling();
  if (jobId) {
    try { await api(`/api/jobs/${encodeURIComponent(jobId)}/cancel`, { method: "POST", body: {} }); } catch (_) { /* ignore */ }
  }
  toast("已取消当前分析任务。");
  resetDraftUI();
  await hooks.loadSessions();
}

export async function cancelDraft() {
  const draft = state.draft;
  if (draft) {
    try { await api(`/api/drafts/${draft.id}/cancel`, { method: "POST", body: {} }); } catch (_) { /* ignore */ }
  }
  resetDraftUI();
  hooks.showView("dashboard");
}

export async function cancelBatch() {
  const batch = state.batch;
  if (batch) {
    for (const item of batch.items) {
      if (item.status === "done") continue;
      try { await api(`/api/drafts/${item.draft.id}/cancel`, { method: "POST", body: {} }); } catch (_) { /* ignore */ }
    }
  }
  resetDraftUI();
  hooks.showView("dashboard");
}

function uploadVideo(file, progressLabel = "") {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    state.uploadXhr = xhr;
    xhr.open("POST", `/api/upload?name=${encodeURIComponent(file.name)}`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) {
        const percent = Math.round((event.loaded / event.total) * 100);
        $("#uploadBar").style.width = `${percent}%`;
        $("#uploadPercent").textContent = `${percent}%`;
        $("#uploadFileMeta").textContent = `${progressLabel || "正在导入视频"} · ${(event.loaded / 1024 / 1024).toFixed(1)} / ${(event.total / 1024 / 1024).toFixed(1)} MB`;
      }
    };
    xhr.onload = () => {
      if (state.uploadXhr === xhr) state.uploadXhr = null;
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch (_) { /* ignore */ }
      if (xhr.status >= 200 && xhr.status < 300 && data && data.ok) resolve(data);
      else reject(new Error((data && data.error) || `上传失败（${xhr.status}）`));
    };
    xhr.onerror = () => {
      if (state.uploadXhr === xhr) state.uploadXhr = null;
      reject(new Error("视频上传失败，请确认本地工作台仍在运行。"));
    };
    xhr.onabort = () => {
      if (state.uploadXhr === xhr) state.uploadXhr = null;
      reject(new Error("上传已取消。"));
    };
    xhr.send(file);
  });
}

export function drawRoi() {
  paintRoiCanvas($("#roiCanvas"), $("#roiHint"), state.roiDraft, state.roi);
}

export function clearRoi() {
  state.roi = null;
  state.roiDraft = null;
  $("#roiLabel").textContent = "未框选 · 分析全画面";
  drawRoi();
}

export async function openSingleSetup(data, file) {
  state.draft = data;
  state.roi = null;
  state.roiDraft = null;
  $("#uploadProgress").classList.add("hidden");
  $("#uploadSection").classList.add("hidden");
  $("#batchPanel").classList.add("hidden");
  $("#setupPanel").classList.remove("hidden");
  $("#trainingDate").value = (file ? fileDate(file) : (data.date || new Date().toISOString().slice(0, 10)));
  $("#sceneSelect").value = data.scene || "";
  $("#strokeSelect").value = data.stroke || "auto";
  $("#handSelect").value = "auto";
  $("#startSec").value = "";
  $("#endSec").value = "";
  $("#maxSwings").value = "24";
  $("#roiLabel").textContent = "未框选 · 分析全画面";
  $("#roiHint").classList.remove("hidden");
  if ($("#setupVideoMeta")) {
    const zeroTag = data.zero_copy ? " · 零拷贝秒载" : "";
    $("#setupVideoMeta").textContent = `${data.name || (file && file.name) || "训练视频"} · ${fmtNum(data.duration_s, 1)} 秒 · ${fmtNum(data.width, 0)}×${fmtNum(data.height, 0)} · ${fileSizeText(data.size || (file && file.size))}${zeroTag}`;
  }
  const img = $("#framePreview");
  const canvas = $("#roiCanvas");
  if (canvas) canvas.getContext("2d").clearRect(0, 0, canvas.width, canvas.height);
  img.onload = () => {
    sizeRoiCanvas(img, canvas);
    drawRoi();
  };
  img.src = `${data.frame_url}?t=${Date.now()}`;
  $("#setupPanel").scrollIntoView({ behavior: "smooth", block: "start" });
}

export async function importPreparedDrafts(drafts) {
  const list = Array.isArray(drafts) ? drafts.filter((d) => d && d.id) : [];
  if (!list.length) return;
  resetDraftUI();
  hooks.showView("dashboard");
  if (list.length === 1) {
    await openSingleSetup(list[0], null);
    return;
  }
  const today = new Date().toISOString().slice(0, 10);
  const items = list.slice(0, MAX_BATCH_FILES).map((d) => ({
    draft: d,
    file: null,
    name: d.name || "训练视频",
    size: d.size || 0,
    date: d.date || today,
    scene: d.scene || "",
    stroke: d.stroke || "auto",
    hand: "auto",
    start: 0,
    end: 0,
    maxSwings: 24,
    roi: null,
    status: "pending",
    sessionId: null,
    error: null,
  }));
  state.batch = { items, activeId: items[0].draft.id, running: false, cancelled: false, results: [] };
  state.batchRoiDraft = null;
  $("#uploadProgress").classList.add("hidden");
  $("#uploadSection").classList.add("hidden");
  $("#setupPanel").classList.add("hidden");
  $("#batchPanel").classList.remove("hidden");
  renderBatchPanel();
  $("#batchPanel").scrollIntoView({ behavior: "smooth", block: "start" });
}

export function startPollingExistingJob(jobId, hand = "right", title = "正在重新分析动作（保留球场标定）…") {
  stopJobPolling();
  hooks.showView("dashboard");
  state.draft = null;
  state.batch = null;
  state.jobId = jobId;
  state.jobHand = hand === "auto" ? "right" : hand;
  state.jobErrors = 0;
  $("#uploadSection").classList.add("hidden");
  $("#setupPanel").classList.add("hidden");
  if ($("#batchPanel")) $("#batchPanel").classList.add("hidden");
  $("#jobErrorPanel").classList.add("hidden");
  $("#analysisPanel").classList.remove("hidden");
  if ($("#liveTitle")) $("#liveTitle").textContent = title;
  resetLiveUI();
  $("#analysisPanel").scrollIntoView({ behavior: "smooth", block: "start" });
  pollJob(jobId);
}

export async function handleFile(file) {
  if (!file) return;
  if (!/\.(mp4|mov|avi|mkv|m4v|webm)$/i.test(file.name)) {
    toast("请选择 MP4、MOV、AVI、MKV、M4V 或 WEBM 视频。", "error");
    return;
  }
  resetDraftUI();
  state.uploadCancelled = false;
  $("#dropzone").classList.add("hidden");
  $("#uploadProgress").classList.remove("hidden");
  $("#uploadFileName").textContent = file.name;
  $("#uploadFileMeta").textContent = `准备导入 · ${fileSizeText(file.size)}`;
  $("#uploadPercent").textContent = "0%";
  $("#uploadBar").style.width = "0%";
  try {
    const data = await uploadVideo(file, "正在导入");
    await openSingleSetup(data, file);
  } catch (error) {
    resetDraftUI();
    toast(error.message, state.uploadCancelled ? "info" : "error");
  }
}

export async function handleFiles(fileList) {
  const candidates = Array.from(fileList || []);
  if (!candidates.length) return;
  const valid = [];
  for (const file of candidates) {
    if (/\.(mp4|mov|avi|mkv|m4v|webm)$/i.test(file.name)) valid.push(file);
    else toast(`已跳过不支持的视频：${file.name}`, "error");
  }
  if (!valid.length) return;
  if (valid.length > MAX_BATCH_FILES) {
    toast(`一次最多导入 ${MAX_BATCH_FILES} 个视频，已保留前 ${MAX_BATCH_FILES} 个。`, "error");
    valid.length = MAX_BATCH_FILES;
  }
  if (valid.length === 1) { await handleFile(valid[0]); return; }

  resetDraftUI();
  state.uploadCancelled = false;
  $("#dropzone").classList.add("hidden");
  $("#uploadProgress").classList.remove("hidden");
  const items = [];
  const failures = [];
  for (let index = 0; index < valid.length; index++) {
    if (state.uploadCancelled) break;
    const file = valid[index];
    $("#uploadFileName").textContent = `正在导入 ${index + 1} / ${valid.length} · ${file.name}`;
    $("#uploadFileMeta").textContent = `准备导入 · ${fileSizeText(file.size)}`;
    $("#uploadPercent").textContent = "0%";
    $("#uploadBar").style.width = "0%";
    try {
      const data = await uploadVideo(file, `第 ${index + 1}/${valid.length} 个`);
      items.push({
        draft: data, file, name: file.name, size: file.size, date: fileDate(file),
        scene: "", stroke: "auto", hand: "auto", start: 0, end: 0, maxSwings: 24,
        roi: null, status: "pending", sessionId: null, error: null,
      });
    } catch (error) {
      if (state.uploadCancelled) break;
      failures.push(`${file.name}：${error.message}`);
    }
  }
  if (state.uploadCancelled) {
    for (const item of items) {
      try { await api(`/api/drafts/${item.draft.id}/cancel`, { method: "POST", body: {} }); } catch (_) { /* ignore */ }
    }
    resetDraftUI();
    toast("已取消批量上传。");
    return;
  }
  if (!items.length) {
    resetDraftUI();
    toast(`批量导入失败：${failures[0] || "请检查视频文件"}`, "error");
    return;
  }
  if (items.length === 1) {
    await openSingleSetup(items[0].draft, items[0].file);
    if (failures.length) toast(`部分视频导入失败：${failures[0]}`, "error");
    return;
  }
  state.batch = { items, activeId: items[0].draft.id, running: false, cancelled: false, results: [] };
  state.batchRoiDraft = null;
  $("#uploadProgress").classList.add("hidden");
  $("#uploadSection").classList.add("hidden");
  $("#setupPanel").classList.add("hidden");
  $("#batchPanel").classList.remove("hidden");
  renderBatchPanel();
  $("#batchPanel").scrollIntoView({ behavior: "smooth", block: "start" });
  if (failures.length) toast(`已导入 ${items.length} 个视频，${failures.length} 个失败：${failures[0]}`, "error");
}

export function batchItem(id) {
  return state.batch ? state.batch.items.find((item) => item.draft.id === id) : null;
}

function optionsHtml(pairs, current) {
  return pairs.map(([value, label]) => `<option value="${esc(value)}" ${value === current ? "selected" : ""}>${esc(label)}</option>`).join("");
}

export function updateBatchHint() {
  const batch = state.batch;
  const hint = $("#batchHint");
  if (!batch || !hint) return;
  const missing = batch.items.filter((item) => !item.scene).length;
  const auto = batch.items.filter((item) => item.stroke === "auto").length;
  hint.textContent = `共 ${batch.items.length} 个视频 · `
    + (missing ? `还有 ${missing} 个未选择训练场景` : "场景标签已全部填写")
    + (auto ? ` · ${auto} 个动作仍为自动识别` : " · 动作分类已确认")
    + " · 分析按顺序逐条在本机执行";
  const button = $("#startBatchBtn");
  if (button && !batch.running) button.textContent = `开始分析全部 ${batch.items.length} 个视频 →`;
}

export function renderBatchList() {
  const batch = state.batch;
  const root = $("#batchList");
  if (!batch || !root) return;
  root.innerHTML = batch.items.map((item, index) => {
    const active = item.draft.id === batch.activeId;
    const statusText = { pending: "待分析", running: "分析中", done: "已完成", failed: "失败" }[item.status] || "待分析";
    return `<article class="batch-item ${active ? "active" : ""} status-${esc(item.status)}" data-batch-id="${esc(item.draft.id)}">
      <button class="batch-thumb" type="button" data-batch-select="${esc(item.draft.id)}" aria-label="切换到 ${esc(item.name)}">
        <img src="${esc(item.draft.frame_url)}" alt="" loading="lazy"><span>${String(index + 1).padStart(2, "0")}</span>
      </button>
      <div class="batch-item-main">
        <div class="batch-item-head"><h4 title="${esc(item.name)}">${esc(item.name)}</h4><span class="batch-item-state">${statusText}</span></div>
        <p class="batch-item-meta">${fmtNum(item.draft.duration_s, 1)} 秒 · ${fmtNum(item.draft.width, 0)}×${fmtNum(item.draft.height, 0)} · ${fileSizeText(item.size)}</p>
        <div class="batch-tag-row">
          <label class="${item.scene ? "" : "tag-missing"}">场景<select data-tag="scene">${optionsHtml(BATCH_SCENE_OPTIONS, item.scene)}</select></label>
          <label>日期<input type="date" data-tag="date" value="${esc(item.date)}"></label>
          <label>动作<select data-tag="stroke">${optionsHtml(BATCH_STROKE_OPTIONS, item.stroke)}</select></label>
        </div>
        ${item.status === "failed" && item.error ? `<p class="batch-item-error">${esc(item.error)}</p>` : ""}
      </div>
      <div class="batch-item-actions">
        <button class="small-btn" type="button" data-batch-select="${esc(item.draft.id)}">${active ? "当前设置" : "设置范围"}</button>
        <button class="text-btn danger-text" type="button" data-batch-remove="${esc(item.draft.id)}">移除</button>
      </div>
    </article>`;
  }).join("");
  updateBatchHint();
}

export function syncBatchActiveFields() {
  const batch = state.batch;
  if (!batch) return;
  const item = batchItem(batch.activeId);
  if (!item) return;
  if ($("#batchHandSelect")) item.hand = $("#batchHandSelect").value;
  if ($("#batchStartSec")) item.start = Number($("#batchStartSec").value || 0);
  if ($("#batchEndSec")) item.end = Number($("#batchEndSec").value || 0);
  if ($("#batchMaxSwings")) item.maxSwings = Math.max(1, Math.min(60, Number($("#batchMaxSwings").value || 24)));
}

export function drawBatchRoi() {
  const item = state.batch ? batchItem(state.batch.activeId) : null;
  paintRoiCanvas($("#batchRoiCanvas"), $("#batchRoiHint"), state.batchRoiDraft, item ? item.roi : null);
}

export function renderBatchSide() {
  const batch = state.batch;
  if (!batch) return;
  const item = batchItem(batch.activeId);
  if (!item) return;
  $("#batchActiveName").textContent = item.name;
  $("#batchActiveMeta").textContent = `${fmtNum(item.draft.duration_s, 1)} 秒 · ${fmtNum(item.draft.width, 0)}×${fmtNum(item.draft.height, 0)} · ${fileSizeText(item.size)}`;
  $("#batchHandSelect").value = item.hand || "auto";
  $("#batchStartSec").value = item.start ? item.start : "";
  $("#batchEndSec").value = item.end ? item.end : "";
  $("#batchMaxSwings").value = item.maxSwings || 24;
  $("#batchRoiLabel").textContent = item.roi ? "已框选 · 只分析框内区域" : "未框选 · 分析全画面";
  $("#batchRoiHint").classList.toggle("hidden", Boolean(item.roi));
  const img = $("#batchFramePreview");
  const canvas = $("#batchRoiCanvas");
  // Immediately clear stale ROI box from previous video before new image loads
  if (canvas) canvas.getContext("2d").clearRect(0, 0, canvas.width, canvas.height);
  img.onload = () => {
    sizeRoiCanvas(img, canvas);
    drawBatchRoi();
  };
  img.src = `${item.draft.frame_url}?t=${Date.now()}`;
}

export function renderBatchPanel() {
  if (!state.batch) return;
  renderBatchList();
  renderBatchSide();
}

export function switchBatchActive(id) {
  if (!state.batch || state.batch.activeId === id || !batchItem(id)) return;
  syncBatchActiveFields();
  state.batch.activeId = id;
  state.batchRoiDraft = null;
  // Toggle active classes in place instead of rebuilding the entire batch DOM list
  $$("#batchList .batch-item").forEach((card) => {
    const isActive = card.dataset.batchId === id;
    card.classList.toggle("active", isActive);
    const btn = card.querySelector(".batch-item-actions [data-batch-select]");
    if (btn) btn.textContent = isActive ? "当前设置" : "设置范围";
  });
  renderBatchSide();
}

export async function removeBatchItem(id) {
  const batch = state.batch;
  if (!batch) return;
  const index = batch.items.findIndex((item) => item.draft.id === id);
  if (index < 0) return;
  const wasActive = batch.activeId === id;
  if (wasActive) syncBatchActiveFields();
  batch.items.splice(index, 1);
  try { await api(`/api/drafts/${id}/cancel`, { method: "POST", body: {} }); } catch (_) { /* ignore */ }
  if (!batch.items.length) { resetDraftUI(); return; }
  if (wasActive) {
    batch.activeId = batch.items[Math.min(index, batch.items.length - 1)].draft.id;
    state.batchRoiDraft = null;
    renderBatchPanel();
  } else {
    renderBatchList();
  }
}

export function applyBatchTags() {
  if (!state.batch) return;
  const scene = $("#batchSceneAll").value;
  const date = $("#batchDateAll").value;
  const stroke = $("#batchStrokeAll").value;
  if (!scene && !date && !stroke) { toast("请先选择要统一应用的场景、日期或动作。", "error"); return; }
  for (const item of state.batch.items) {
    if (scene) item.scene = scene;
    if (date) item.date = date;
    if (stroke) item.stroke = stroke;
  }
  renderBatchList();
  const parts = [];
  if (scene) parts.push(`场景 ${SCENE_LABELS[scene]}`);
  if (date) parts.push(`日期 ${date}`);
  if (stroke) parts.push(`动作 ${STROKE_LABELS[stroke] || $("#batchStrokeAll").selectedOptions[0].textContent}`);
  toast(`已应用到全部 ${state.batch.items.length} 个视频：${parts.join("、")}。`);
}

export function applyActiveRoiToAll() {
  if (!state.batch) return;
  syncBatchActiveFields();
  const active = batchItem(state.batch.activeId);
  if (!active) return;
  for (const item of state.batch.items) {
    item.roi = active.roi ? [...active.roi] : null;
    item.hand = active.hand;
    item.maxSwings = active.maxSwings;
  }
  toast(`已将当前框选范围与持拍手设置应用到全部 ${state.batch.items.length} 个视频。`);
}

export function clearBatchRoi() {
  if (!state.batch) return;
  const item = batchItem(state.batch.activeId);
  if (item) item.roi = null;
  state.batchRoiDraft = null;
  $("#batchRoiLabel").textContent = "未框选 · 分析全画面";
  drawBatchRoi();
}

export function bindAllRoiEvents() {
  bindRoiCanvas($("#roiCanvas"), {
    canDraw: () => Boolean(state.draft),
    getDraft: () => state.roiDraft,
    setDraft: (d) => { state.roiDraft = d; },
    onCommit: (roi) => {
      state.roi = roi;
      $("#roiLabel").textContent = roi ? "已框选 · 只分析框内区域" : "未框选 · 分析全画面";
    },
    onPaint: drawRoi,
  });
  bindRoiCanvas($("#batchRoiCanvas"), {
    canDraw: () => Boolean(state.batch),
    getDraft: () => state.batchRoiDraft,
    setDraft: (d) => { state.batchRoiDraft = d; },
    onCommit: (roi) => {
      const item = state.batch ? batchItem(state.batch.activeId) : null;
      if (item) item.roi = roi;
      $("#batchRoiLabel").textContent = roi ? "已框选 · 只分析框内区域" : "未框选 · 分析全画面";
    },
    onPaint: drawBatchRoi,
  });
}

function updatePipeline(stage) {
  const current = STEP_BY_STAGE[stage] ?? 0;
  $$("#pipeline li").forEach((item, index) => {
    item.classList.toggle("active", index === current && stage !== "done");
    item.classList.toggle("done", index < current || stage === "done");
  });
}

function resetLiveUI() {
  state.liveSeq = -1;
  state.liveProbeInFlight = false;
  $("#liveImage").removeAttribute("src");
  $("#livePlaceholder").classList.remove("hidden");
  $("#livePlaceholder").textContent = "准备姿态模型…";
  $("#liveBar").style.width = "2%";
  $("#liveStageText").textContent = STAGE_LABELS.starting;
  $("#liveTimeText").textContent = "00:00 / --:--";
  $("#liveElbow").textContent = "—";
  $("#liveKnee").textContent = "—";
  $("#liveTrunk").textContent = "—";
  $("#liveDetect").textContent = "—";
  $$("#pipeline li").forEach((item, index) => { item.classList.toggle("active", index === 0); item.classList.remove("done"); });
  const img = $("#liveImage");
  img.onload = () => $("#livePlaceholder").classList.add("hidden");
  img.onerror = () => { /* keep last visible frame */ };
}

function updateLive(live, jobId) {
  if (!live || state.jobId !== jobId) return;
  const stage = live.stage || "starting";
  $("#liveStageText").textContent = STAGE_LABELS[stage] || "正在分析";
  const progress = Math.max(2, Math.min(100, Math.round(Number(live.progress || 0.02) * 100)));
  $("#liveBar").style.width = `${progress}%`;
  if (live.time_s !== undefined) {
    $("#liveTimeText").textContent = `${fmtTime(live.time_s)} / ${fmtTime(live.duration_s || 0)}`;
  }
  const angles = live.angles || {};
  const side = state.jobHand === "left" ? "left" : "right";
  const elbow = angles[`elbow_${side}`];
  const knee = angles[`knee_${side}`];
  $("#liveElbow").textContent = elbow === null || elbow === undefined ? "—" : `${Math.round(elbow)}°`;
  $("#liveKnee").textContent = knee === null || knee === undefined ? "—" : `${Math.round(knee)}°`;
  $("#liveTrunk").textContent = angles.trunk_lean === null || angles.trunk_lean === undefined ? "—" : `${Math.round(angles.trunk_lean)}°`;
  $("#liveDetect").textContent = live.detection_rate === null || live.detection_rate === undefined ? "—" : `${Math.round(Number(live.detection_rate) * 100)}%`;
  updatePipeline(stage);
  const seq = typeof live.live_seq === "number" ? live.live_seq : null;
  const shouldFetch = ["scan", "detect", "detail"].includes(stage) && !state.liveProbeInFlight && (seq === null || seq !== state.liveSeq);
  if (shouldFetch) {
    if (seq !== null) state.liveSeq = seq;
    state.liveProbeInFlight = true;
    const img = $("#liveImage");
    const next = `/api/jobs/${encodeURIComponent(jobId)}/live.jpg?t=${Date.now()}`;
    const probe = new Image();
    probe.onload = () => {
      state.liveProbeInFlight = false;
      if (state.jobId !== jobId) return;
      img.src = next;
      $("#livePlaceholder").classList.add("hidden");
    };
    probe.onerror = () => { state.liveProbeInFlight = false; };
    probe.src = next;
  }
}

async function pollJob(jobId) {
  if (state.jobId !== jobId) return;
  try {
    const data = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
    if (state.jobId !== jobId) return;
    state.jobErrors = 0;
    updateLive(data.live || {}, jobId);
    if (data.status === "done") {
      updatePipeline("done");
      $("#liveBar").style.width = "100%";
      toast("分析完成，正在打开你的复盘报告。");
      await hooks.loadSessions();
      resetDraftUI();
      await hooks.openDetail(jobId);
      return;
    }
    if (data.status === "cancelled") {
      resetDraftUI();
      return;
    }
    if (data.status === "error") {
      $("#analysisPanel").classList.add("hidden");
      $("#jobErrorPanel").classList.remove("hidden");
      $("#jobErrorText").textContent = data.error || "分析失败，请查看日志后重试。";
      $("#jobErrorPanel").scrollIntoView({ behavior: "smooth", block: "center" });
      return;
    }
    state.jobTimer = setTimeout(() => pollJob(jobId), 500);
  } catch (error) {
    if (state.jobId !== jobId) return;
    state.jobErrors += 1;
    if (state.jobErrors >= 5) {
      $("#analysisPanel").classList.add("hidden");
      $("#jobErrorPanel").classList.remove("hidden");
      $("#jobErrorText").textContent = `无法读取分析进度：${error.message}`;
    } else {
      state.jobTimer = setTimeout(() => pollJob(jobId), 1200);
    }
  }
}

export async function startAnalysis() {
  if (!state.draft) return;
  if (!$("#trainingDate").reportValidity()) return;
  const scene = $("#sceneSelect").value;
  if (!scene) {
    toast("请选择训练场景：发球机或网球场。", "error");
    $("#sceneSelect").focus();
    return;
  }
  const start = Number($("#startSec").value || 0);
  const end = Number($("#endSec").value || 0);
  if (end > 0 && end <= start) {
    toast("结束时间必须晚于开始时间。", "error");
    return;
  }
  const hand = $("#handSelect").value;
  const body = {
    hand,
    training_date: $("#trainingDate").value,
    stroke_hint: $("#strokeSelect").value,
    scene,
    roi: state.roi,
    start,
    end,
    max_swings: Number($("#maxSwings").value || 24),
  };
  const button = $("#startAnalysisBtn");
  button.disabled = true;
  button.textContent = "正在启动分析…";
  try {
    stopJobPolling();
    const data = await api(`/api/drafts/${state.draft.id}/start`, { method: "POST", body });
    state.jobId = data.job_id;
    state.jobHand = hand === "auto" ? "right" : hand;
    state.jobErrors = 0;
    $("#setupPanel").classList.add("hidden");
    $("#jobErrorPanel").classList.add("hidden");
    $("#analysisPanel").classList.remove("hidden");
    resetLiveUI();
    $("#analysisPanel").scrollIntoView({ behavior: "smooth", block: "start" });
    pollJob(data.job_id);
  } catch (error) {
    toast(error.message, "error");
  } finally {
    button.disabled = false;
    button.innerHTML = "开始分析 <span>→</span>";
  }
}

function renderBatchRunStrip() {
  const batch = state.batch;
  const root = $("#batchRunStrip");
  if (!batch || !root) return;
  const labels = { pending: "等待", running: "分析中", done: "已完成", failed: "失败", cancelled: "已取消" };
  root.innerHTML = batch.items.map((item, index) => `<span class="batch-run-pill status-${esc(item.status)}"><i></i>${index + 1}. ${esc(item.name)} · ${labels[item.status] || "等待"}</span>`).join("");
}

function waitJobCompletion(jobId) {
  return new Promise((resolve, reject) => {
    let errors = 0;
    const tick = async () => {
      if (state.jobId !== jobId) {
        reject(new Error("任务已取消"));
        return;
      }
      try {
        const data = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
        if (state.jobId !== jobId) {
          reject(new Error("任务已取消"));
          return;
        }
        errors = 0;
        updateLive(data.live || {}, jobId);
        if (data.status === "done") {
          updatePipeline("done");
          $("#liveBar").style.width = "100%";
          resolve(data);
          return;
        }
        if (data.status === "cancelled") {
          reject(new Error("分析已取消"));
          return;
        }
        if (data.status === "error") {
          reject(new Error(data.error || "分析失败，请查看日志后重试。"));
          return;
        }
        state.jobTimer = setTimeout(tick, 500);
      } catch (error) {
        errors += 1;
        if (errors >= 5) reject(new Error(`无法读取分析进度：${error.message}`));
        else state.jobTimer = setTimeout(tick, 1200);
      }
    };
    tick();
  });
}

export function renderBatchResults() {
  const batch = state.batch;
  if (!batch) return;
  const done = batch.items.filter((item) => item.status === "done");
  const failed = batch.items.filter((item) => item.status !== "done");
  $("#batchResultTitle").textContent = failed.length
    ? `批量分析完成 · ${done.length} 个成功 / ${failed.length} 个失败`
    : `批量分析完成 · ${done.length} 个视频`;
  $("#batchResultSummary").textContent = done.length
    ? "每个视频的训练场景、日期和动作分类已保存到本地记录。点击任意一条打开逐球复盘。"
    : "这一批没有生成可用记录，请查看失败原因后重新导入。";
  $("#batchResultList").innerHTML = batch.items.map((item, index) => {
    if (item.status === "done") {
      return `<article class="batch-result-item done">
        <span class="batch-result-num">${String(index + 1).padStart(2, "0")}</span>
        <div><h4>${esc(item.name)}</h4><p>${esc(SCENE_LABELS[item.scene] || "未分类")} · ${esc(item.date)} · ${esc(STROKE_LABELS[item.stroke] || item.stroke)}</p></div>
        <button class="primary-btn" type="button" data-open-session="${esc(item.sessionId)}" data-from-batch="1">查看复盘 →</button>
      </article>`;
    }
    return `<article class="batch-result-item failed">
      <span class="batch-result-num">${String(index + 1).padStart(2, "0")}</span>
      <div><h4>${esc(item.name)}</h4><p>${esc(item.error || "分析没有完成")}</p></div>
      <span class="pill">未完成</span>
    </article>`;
  }).join("");
}

export async function startBatch() {
  const batch = state.batch;
  if (!batch || batch.running || !batch.items.length) return;
  syncBatchActiveFields();
  for (let index = 0; index < batch.items.length; index++) {
    const item = batch.items[index];
    if (!item.scene) {
      toast(`请为第 ${index + 1} 个视频选择训练场景（发球机 / 网球场）。`, "error");
      switchBatchActive(item.draft.id);
      const select = document.querySelector(`.batch-item[data-batch-id="${item.draft.id}"] [data-tag="scene"]`);
      if (select) select.focus();
      return;
    }
    if (!item.date) {
      toast(`请为第 ${index + 1} 个视频选择训练日期。`, "error");
      switchBatchActive(item.draft.id);
      return;
    }
    if (Number(item.end) > 0 && Number(item.end) <= Number(item.start)) {
      toast(`第 ${index + 1} 个视频的结束时间必须晚于开始时间。`, "error");
      switchBatchActive(item.draft.id);
      return;
    }
  }
  batch.running = true;
  batch.cancelled = false;
  batch.results = [];
  $("#batchPanel").classList.add("hidden");
  $("#setupPanel").classList.add("hidden");
  $("#jobErrorPanel").classList.add("hidden");
  $("#batchResultPanel").classList.add("hidden");
  $("#analysisPanel").classList.remove("hidden");
  $("#batchRunStrip").classList.remove("hidden");
  renderBatchRunStrip();
  $("#analysisPanel").scrollIntoView({ behavior: "smooth", block: "start" });

  for (let index = 0; index < batch.items.length; index++) {
    if (batch.cancelled || state.batch !== batch) break;
    const item = batch.items[index];
    $("#liveTitle").textContent = `正在分析 ${index + 1} / ${batch.items.length} · ${item.name}`;
    resetLiveUI();
    state.jobHand = item.hand === "auto" ? "right" : item.hand;
    state.jobErrors = 0;
    item.status = "running";
    item.error = null;
    renderBatchRunStrip();
    const body = {
      hand: item.hand, training_date: item.date, stroke_hint: item.stroke, scene: item.scene,
      roi: item.roi, start: Number(item.start || 0), end: Number(item.end || 0),
      max_swings: Number(item.maxSwings || 24),
    };
    try {
      stopJobPolling();
      const started = await api(`/api/drafts/${item.draft.id}/start`, { method: "POST", body });
      state.jobId = started.job_id;
      const result = await waitJobCompletion(started.job_id);
      item.sessionId = result.session_id || started.session_id;
      item.status = "done";
    } catch (error) {
      item.status = batch.cancelled ? "cancelled" : "failed";
      item.error = error.message || "分析失败";
    }
    batch.results.push(item);
    renderBatchRunStrip();
    await hooks.loadSessions();
  }
  batch.running = false;
  if (state.batch !== batch) return;
  await hooks.loadSessions();
  $("#analysisPanel").classList.add("hidden");
  $("#batchRunStrip").classList.add("hidden");
  renderBatchResults();
  $("#batchResultPanel").classList.remove("hidden");
  $("#batchResultPanel").scrollIntoView({ behavior: "smooth", block: "start" });
  $("#uploadSection").classList.remove("hidden");
  $("#dropzone").classList.remove("hidden");
}

export function dismissBatchResult() {
  resetDraftUI();
  $("#uploadSection").classList.remove("hidden");
  $("#dropzone").classList.remove("hidden");
}
