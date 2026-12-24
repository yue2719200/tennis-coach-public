import { $, $$, SCENE_LABELS, SEVERITY_LABELS, STATUS_LABELS, state } from "./js/state.js";
import { animateCount, api, esc, fileUrl, fmtNum, strokeTone, toast, writeClipboardText } from "./js/utils.js";
import { loadInsights, renderInsightShots, renderScoreTrend, renderTrendInspector } from "./js/insights.js";
import {
  closeUninstallModal, confirmUninstall, loadSettings, openCloudFolder, openRecordsFolder,
  openUninstallModal, pickCloudFolder, pickFolder, saveCloudSettings, saveSettings, updateUninstallButton,
} from "./js/settings.js";
import {
  drawOverlay, registerCourtDraw, seekTo, setupVideoOverlay, stepVideoFrame, stopVideoOverlay,
} from "./js/video-overlay.js";
import {
  clearCloudPoll, importCloudResult, renderCloudEnhancements, retryCloudJob, sendSessionToCloud,
} from "./js/cloud.js";
import {
  buildGptPack, copyGptPrompt, importGptReview, loadGptImportFile, renderDeepCoach, saveCoachProfile,
} from "./js/deep-coach.js";
import {
  applyActiveRoiToAll, applyBatchTags, batchItem, bindAllRoiEvents, cancelBatch, cancelDraft,
  cancelRunningJob, cancelUpload, clearBatchRoi, clearRoi, configureBatchHooks, dismissBatchResult,
  handleFiles, importPreparedDrafts, removeBatchItem, resetDraftUI, startAnalysis, startBatch,
  startPollingExistingJob, stopJobPolling, switchBatchActive, syncBatchActiveFields, updateBatchHint,
} from "./js/batch.js";
import { bindCompareEvents, renderCompare } from "./js/compare.js";
import { bindLanEvents, closeLanModal, configureLanHooks } from "./js/lan.js";
import { bindCourtEvents, cleanupCourt, drawCourt, initPlayback, loadCourt } from "./court.js";

// Expose shared state on window for browser automation smoke tests (e.g. ui-smoke.cjs)
window.state = state;
registerCourtDraw(drawCourt);

function showView(name) {
  if (name !== "detail") {
    const video = $("#detailVideo");
    if (video) video.pause();
    stopVideoOverlay();
    clearCloudPoll();
    cleanupCourt();
  }
  state.view = name;
  document.documentElement.dataset.view = name;
  const titles = { dashboard: "训练工作台", insights: "训练洞察", history: "训练记录", settings: "设置", detail: "训练复盘" };
  const eyebrows = {
    dashboard: "TENNIS COACH · 个人训练空间",
    insights: "TRAINING INTELLIGENCE · 趋势与洞察",
    history: "YOUR LIBRARY · 训练档案",
    settings: "WORKSPACE · 本地配置",
    detail: "SESSION REVIEW · 动作复盘",
  };
  $("#pageTitle").textContent = titles[name] || "训练工作台";
  $("#pageEyebrow").textContent = eyebrows[name] || "";
  $$(".view").forEach((view) => view.classList.toggle("active", view.id === `view-${name}`));
  $$(".nav-item").forEach((item) => item.classList.toggle("active", item.dataset.nav === name));
  if (name === "dashboard" || name === "history") loadSessions();
  if (name === "insights") loadInsights();
  if (name === "settings") loadSettings();
  window.scrollTo({ top: 0, behavior: "smooth" });
}

function jumpToSettingsSection(sectionId) {
  const target = document.getElementById(sectionId);
  if (!target) return;
  const behavior = matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth";
  if (state.view !== "settings") {
    showView("settings");
    setTimeout(() => document.getElementById(sectionId)?.scrollIntoView({ behavior, block: "start" }), 140);
  } else {
    target.scrollIntoView({ behavior, block: "start" });
  }
}

function renderSessionCard(session, index = 0) {
  const score = session.score === null || session.score === undefined ? "—" : session.score;
  const summary = session.summary || "等待生成动作建议";
  const issue = session.top_issue || "等待复盘";
  const scene = SCENE_LABELS[session.scene] ? session.scene : "unspecified";
  const sceneText = session.scene_label || SCENE_LABELS[scene];
  const thumbFile = session.thumbnail_file || "strip_s00.jpg";
  return `<article class="session-card stroke-${strokeTone(session.stroke)}" data-session-id="${esc(session.id)}" style="--i:${index}">
    <button class="session-card-open" type="button" data-open-session="${esc(session.id)}" aria-label="打开 ${esc(session.video_name || "训练视频")} 的复盘">
      ${session.thumbnail ? `<img alt="" class="cover" loading="lazy" src="${fileUrl(session.id, thumbFile)}">` : ""}
      <div class="session-top"><span class="session-date">${esc(session.training_date)}</span><span class="session-tags"><span class="scene-badge scene-${esc(scene)}">${esc(sceneText)}</span><span class="stroke-badge">${esc(session.stroke_label || "待确认")}</span></span></div>
      <h3>${esc(session.video_name || "训练视频")}</h3>
      <p>${esc(summary)}</p>
      <div class="session-stats"><b>${esc(score)}</b><span class="stat-label">初筛分 / 100</span><span>有效 ${esc(session.valid_swings ?? 0)}/${esc(session.total_swings ?? 0)} 球</span><span>${esc(issue)}</span></div>
    </button>
    <button class="session-delete-btn" type="button" data-delete-session="${esc(session.id)}" aria-label="删除这条训练记录" title="删除这条训练记录">
      <svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M5 7h14M9 7V4.8h6V7M7.2 7l.8 12h8l.8-12M10 10.5v5M14 10.5v5"/></svg>
      <span>删除</span>
    </button>
  </article>`;
}

function renderRecent() {
  const days = new Set(state.sessions.map((s) => s.training_date));
  const count = state.sessions.reduce((sum, s) => sum + Number(s.valid_swings || 0), 0);
  const minutes = Math.round(state.sessions.reduce((sum, s) => sum + Number(s.duration_s || 0), 0) / 60);
  $("#archiveStats").textContent = days.size ? `${days.size} 天训练 · ${count} 次有效挥拍` : "开始第一次复盘";
  $("#recentNote").textContent = days.size
    ? `最近一次  ${state.sessions[0].training_date}   /   ${state.sessions[0].stroke_label}`
    : "导入录像，框选球员，逐球查看动作与建议。";
  animateCount($("#heroDays"), days.size);
  animateCount($("#heroSwings"), count);
  animateCount($("#heroMinutes"), minutes);
  const grid = $("#recentGrid");
  if (!grid) return;
  if (!state.sessions.length) {
    grid.innerHTML = '<div class="session-empty">还没有训练记录。上传第一段视频，开始你的第一次动作复盘。</div>';
    return;
  }
  grid.innerHTML = state.sessions.slice(0, 3).map((session, index) => renderSessionCard(session, index)).join("");
}

function renderHistory() {
  const grid = $("#historyGrid");
  const empty = $("#historyEmpty");
  const count = $("#historyCount");
  if (!grid || !empty || !count) return;
  count.textContent = state.sessions.length ? `共 ${state.sessions.length} 条训练记录 · 数据保存在本地` : "还没有训练记录";
  if (!state.sessions.length) {
    grid.innerHTML = "";
    empty.classList.remove("hidden");
    return;
  }
  empty.classList.add("hidden");
  const date = $("#filterDate").value;
  const stroke = $("#filterStroke").value;
  const scene = $("#filterScene") ? $("#filterScene").value : "";
  const groups = new Map();
  let total = 0;
  for (const item of state.sessions) {
    const kind = ["forehand", "backhand", "serve", "random"].find((k) => item.stroke?.startsWith(k)) || "other";
    const itemScene = SCENE_LABELS[item.scene] ? item.scene : "unspecified";
    if ((date && item.training_date !== date) || (stroke && kind !== stroke) || (scene && itemScene !== scene)) continue;
    const label = `${item.training_date}  ·  ${SCENE_LABELS[itemScene]}  ·  ${item.stroke_label}`;
    if (!groups.has(label)) groups.set(label, []);
    groups.get(label).push(item);
    total += 1;
  }
  count.textContent = `已显示 ${total} / ${state.sessions.length} 条记录`;
  grid.innerHTML = Array.from(groups, ([label, rows]) => `<h3 class="day-title">${esc(label)} <small>× ${rows.length}</small></h3><div class="session-grid">${rows.map((session, index) => renderSessionCard(session, index)).join("")}</div>`).join("") || "此条件下没有记录，请清除筛选。";
}

async function loadSessions() {
  const req = ++state.sessionsRequest;
  try {
    const data = await api("/api/sessions");
    if (req !== state.sessionsRequest) return;
    state.sessions = data.sessions || [];
    renderRecent();
    renderHistory();
  } catch (error) {
    if (req !== state.sessionsRequest) return;
    toast(`读取训练记录失败：${error.message}`, "error");
  }
}

function renderIssue(issue, coaching, hasVideo) {
  const severity = issue.severity || "low";
  const jumps = (issue.swings || []).map((id) => {
    const swing = (coaching.swings || []).find((item) => item.id === id);
    if (!swing) return "";
    const exact = Number(swing.time_s || 0);
    return `<button type="button" data-seek="${exact.toFixed(2)}" ${hasVideo ? "" : "disabled"}>第 ${esc(id)} 球 · ${exact.toFixed(1)}s</button>`;
  }).join("");
  return `<article class="issue-card ${esc(severity)}">
    <div class="issue-title-row"><span class="issue-dot"></span><h4>${esc(issue.title)}</h4><span class="issue-level">${esc(SEVERITY_LABELS[severity] || severity)}</span></div>
    <p class="issue-evidence">${esc(issue.evidence)}</p>
    <p class="issue-why">${esc(issue.why)}</p>
    <div class="issue-drill"><b>怎么练</b><p>${esc(issue.drill)}</p><em class="issue-cue">动作提示：${esc(issue.cue)}</em></div>
    <p class="issue-target">复测看什么：${esc(issue.target)}</p>
    ${jumps ? `<div class="issue-jumps">${jumps}</div>` : ""}
  </article>`;
}

function renderPowerChain(powerChain) {
  const panel = $("#powerChainPanel");
  if (!panel) return;
  const pc = powerChain || {};
  if (!pc.available) {
    panel.innerHTML = `<div class="power-chain-empty">
      <span class="pc-empty-mark" aria-hidden="true">⌁</span>
      <div><b>${esc(pc.headline || "暂无动力链时序")}</b><p>${esc(pc.reason || "这条记录没有可用的动力链时序数据。")}</p><small>${esc(pc.note || "")}</small></div>
    </div>`;
    return;
  }
  const range = Array.isArray(pc.window_s) && pc.window_s.length === 2 ? pc.window_s.map(Number) : [-0.55, 0.20];
  const span = Math.max(range[1] - range[0], 0.001);
  const contactPct = Math.max(0, Math.min(100, ((0 - range[0]) / span) * 100));
  const statusLabel = { good: "顺序较顺", watch: "建议关注", info: "观察提示" }[pc.status] || "代理指标";
  const segments = Array.isArray(pc.segments) ? pc.segments : [];
  const lanes = segments.map((seg, index) => {
    const peakTime = seg.peak_time_s === null || seg.peak_time_s === undefined ? null : Number(seg.peak_time_s);
    const pct = peakTime === null || Number.isNaN(peakTime) ? 0 : Math.max(0, Math.min(100, ((peakTime - range[0]) / span) * 100));
    const relative = seg.relative_ms === null || seg.relative_ms === undefined ? "—" : `${Number(seg.relative_ms) >= 0 ? "+" : ""}${seg.relative_ms} ms`;
    const peak = Number(seg.peak);
    const peakText = Number.isFinite(peak) ? peak.toFixed(Math.abs(peak) >= 100 ? 0 : 1) : "—";
    return `<div class="pc-lane" style="--i:${index}">
      <div class="pc-lane-name"><span class="pc-key pc-key-${esc(seg.key)}">${esc(seg.short)}</span><div><b>${esc(seg.label)}</b><small>${esc(relative)}</small></div></div>
      <div class="pc-rail"><i class="pc-contact" style="left:${contactPct.toFixed(1)}%"></i><i class="pc-dot" style="left:${pct.toFixed(1)}%"></i></div>
      <div class="pc-peak"><b>${esc(peakText)}</b><small>${esc(seg.unit || "")}</small></div>
    </div>`;
  }).join("");
  panel.innerHTML = `<div class="power-chain-head">
      <div><span class="pc-status-pill pc-status-${esc(pc.status || "info")}">${esc(statusLabel)}</span><h4>${esc(pc.headline || "动力链时序")}</h4><p>${esc(pc.evidence || "")}</p>${pc.order_label ? `<div class="pc-order"><span>发力峰值顺序</span><b>${esc(pc.order_label)}</b></div>` : ""}</div>
      <div class="pc-match"><b>${esc(pc.matched ?? "—")}/${esc(pc.pair_total ?? 4)}</b><small>环节顺接</small></div>
    </div>
    <div class="pc-axis"><div></div><div class="pc-axis-rail"><span>${Math.round(range[0] * 1000)} ms</span><span class="pc-axis-zero" style="left:${contactPct.toFixed(1)}%">估计触球 0 ms</span><span>+${Math.round(range[1] * 1000)} ms</span></div><div></div></div>
    <div class="pc-lanes">${lanes || '<div class="session-empty">没有可展示的环节峰值。</div>'}</div>
    <div class="pc-cue"><b>动作提示</b><span>${esc(pc.cue || "")}</span></div>
    <p class="pc-disclaimer">${esc(pc.note || "")}</p>`;
}

function updateTrackingHints(loading = false) {
  const data = state.detail;
  if (!data || !data.has_video) return;
  const count = (state.tracking && state.tracking.samples && state.tracking.samples.length) || 0;
  if (loading) {
    $("#videoHint").textContent = "视频已就绪，正在后台载入骨骼轨迹…";
    $("#trackingHint").textContent = "正在载入骨骼数据…";
  } else if (count > 0) {
    $("#videoHint").textContent = "拖动进度条、按空格/左右方向键或点击下方时间点，逐帧查看每一球。";
    $("#trackingHint").textContent = `骨骼样本 ${count} 帧`;
  } else {
    $("#videoHint").textContent = "这条记录没有全片骨骼数据；仍可播放原视频并查看动作分解图。";
    $("#trackingHint").textContent = "仅原片回放";
  }
}

function renderDetail({ trackingPending = false } = {}) {
  const data = state.detail;
  if (!data) return;
  const c = data.coaching || {};
  const s = data.summary || {};
  const analysis = data.analysis || {};
  const id = s.id || state.currentSessionId;
  const score = c.score;
  $("#editDate").value = s.training_date;
  $("#editStroke").value = data.meta?.stroke_hint || "auto";
  $("#editScene").value = data.meta?.scene || s.scene || "unspecified";
  const sceneKey = SCENE_LABELS[s.scene] ? s.scene : (SCENE_LABELS[c.scene] ? c.scene : "unspecified");
  const sceneText = s.scene_label || c.scene_label || SCENE_LABELS[sceneKey];
  const strokeSource = (c.stroke_source || s.stroke_source) === "user" ? "用户分类" : "自动识别";
  $("#detailTitle").textContent = c.video_name || s.video_name || "训练视频";
  $("#detailSub").textContent = `${s.training_date} · ${sceneText} · ${c.stroke_label || s.stroke_label || "待确认"}（${strokeSource}） · ${c.racket_hand_label || s.racket_hand_label || "自动判断"}持拍`;
  $("#detailBadges").innerHTML = [
    sceneText,
    c.stroke_label || s.stroke_label || "待确认",
    strokeSource,
    `${c.total_swings ?? s.total_swings ?? 0} 个候选挥拍`,
    `${c.detailed_swings ?? s.detailed_swings ?? 0} 个精细分析`,
    `${c.valid_swings ?? s.valid_swings ?? 0} 个有效样本`,
    `检出率 ${Math.round(Number(c.pose_detection_rate ?? s.pose_detection_rate ?? 0) * 100)}%`,
    data.legacy ? "旧版记录" : "本地记录",
  ].map((item) => `<span>${esc(item)}</span>`).join("");
  $("#detailSummary").textContent = c.summary || "暂无分析结论。";
  $("#detailConfidence").textContent = `规则初筛 · 置信度${c.confidence_label || "较低"}`;
  const strengths = (c.strengths || []).map((item) => `<span class="strength-chip">✓ ${esc(item.title)}：${esc(item.evidence)}</span>`).join("");
  $("#detailStrengths").innerHTML = strengths;
  $("#detailScore").textContent = score === null || score === undefined ? "—" : score;
  $("#detailScoreRing").style.setProperty("--score", score || 0);
  $("#detailScoreNote").textContent = `${c.score_label || "规则初筛分"} · 仅用于同一机位、同一击球类型的前后趋势对比`;
  $("#detailCoverage").textContent = `有效样本 ${c.valid_swings ?? 0} 个 · 覆盖率 ${Math.round(Number(c.coverage || 0) * 100)}%`;
  renderPowerChain(c.power_chain);

  const issues = c.issues || [];
  $("#issuesList").innerHTML = issues.length
    ? issues.map((issue) => renderIssue(issue, c, Boolean(data.has_video))).join("")
    : '<article class="issue-card good"><div class="issue-title-row"><span class="issue-dot"></span><h4>本次没有触发明显风险规则</h4></div><p class="issue-evidence">继续保持动作稳定，并在相同机位下积累 8–10 球样本，方便比较趋势。</p></article>';

  $("#dimensionsGrid").innerHTML = (c.dimensions || []).map((dim) => {
    const hasSub = typeof dim.subscore === "number" && Number.isFinite(dim.subscore);
    return `<div class="dimension-card ${esc(dim.status)}">
      <div class="dimension-top"><span>${esc(dim.label)}</span><b>${esc(STATUS_LABELS[dim.status] || dim.status)}${hasSub ? ` · ${Math.round(dim.subscore)}` : ""}</b></div>
      <div class="dimension-value">${esc(dim.value ?? "—")}<small>${esc(dim.unit || "")}</small></div>
      <p>${esc(dim.evidence)}</p><span class="dim-target">${esc(dim.target)}</span>
    </div>`;
  }).join("");

  $("#trainingPlan").innerHTML = (c.training_plan || []).map((item, index) => `<div class="plan-card"><span class="plan-num">${String(index + 1).padStart(2, "0")}</span><div><h4>${esc(item.title)}</h4><p>${esc(item.detail)}</p><small>${esc(item.dose)}</small></div></div>`).join("");

  const analysisSwings = analysis.swings || [];
  const coachingSwings = c.swings || [];
  const byId = new Map(coachingSwings.map((item) => [item.id, item]));
  $("#swingCountPill").textContent = `${analysisSwings.length} 个动作分解`;
  $("#swingCards").innerHTML = analysisSwings.length ? analysisSwings.map((swing) => {
    const info = byId.get(swing.id) || {};
    const metrics = swing.metrics || {};
    const chain = swing.power_chain && swing.power_chain.available ? swing.power_chain : null;
    const strip = swing.strip || `strip_s${String(swing.id).padStart(2, "0")}.jpg`;
    const time = Number(swing.time_s || 0);
    const contactVal = metrics.contact_body_distance ?? metrics.contact_side_reach ?? "—";
    const contactLabel = metrics.contact_body_distance !== null && metrics.contact_body_distance !== undefined ? "击球距离" : "击球伸展";
    return `<article class="swing-card">
      <div class="swing-card-head"><h4>第 ${esc(swing.id)} 球 · ${time.toFixed(1)}s</h4><span>${esc(info.label || swing.guess || "待确认")} · 姿态质量 ${fmtNum(swing.pose_quality, 2)}</span></div>
      <img class="swing-seek" data-seek="${time.toFixed(2)}" src="${fileUrl(id, strip)}" alt="第 ${esc(swing.id)} 球动作分解">
      <div class="swing-metrics"><span>肘角 ${esc(metrics.elbow_angle_contact ?? "—")}°</span><span>持拍侧膝角 ${esc(metrics.knee_min_hitting_side ?? "—")}°</span><span>髋肩分离 ${esc(metrics.hip_shoulder_separation_max ?? "—")}°</span><span>${contactLabel} ${esc(contactVal)}</span><span>随挥高度 ${esc(metrics.finish_height ?? "—")}</span>${chain ? `<span class="swing-power-chip">发力峰值 ${esc(chain.order_label || "")}</span>` : ""}</div>
    </article>`;
  }).join("") : '<div class="session-empty">本次没有生成动作分解图。请调整拍摄距离、光线或框选范围后重新分析。</div>';

  const timeline = coachingSwings.map((swing) => {
    const t = Number(swing.time_s || 0);
    return `<button type="button" data-seek="${t.toFixed(2)}">${esc(swing.id)} · ${t.toFixed(1)}s</button>`;
  }).join("");
  $("#swingTimeline").innerHTML = timeline;
  $("#detailDisclaimer").textContent = c.disclaimer || "";

  const video = $("#detailVideo");
  const empty = $("#videoEmpty");
  const prevBtn = $("#mainPrevFrame");
  const nextBtn = $("#mainNextFrame");
  const reanalyzeBtn = $("#reanalyzeBtn");
  const archiveBtn = $("#archiveVideoBtn");
  if (reanalyzeBtn) reanalyzeBtn.classList.toggle("hidden", !data.has_video);
  if (archiveBtn) archiveBtn.classList.toggle("hidden", !data.has_video);
  if (data.has_video && data.video_url) {
    video.classList.remove("hidden");
    empty.classList.add("hidden");
    if (prevBtn) prevBtn.disabled = false;
    if (nextBtn) nextBtn.disabled = false;
    initPlayback(data);
    updateTrackingHints(trackingPending);
  } else {
    video.pause();
    video.removeAttribute("src");
    video.load();
    $("#repairBar").hidden = true;
    video.classList.add("hidden");
    empty.classList.remove("hidden");
    if (prevBtn) prevBtn.disabled = true;
    if (nextBtn) nextBtn.disabled = true;
    if ($("#videoTimecode")) $("#videoTimecode").textContent = "00:00.00 / --:--.--";
    empty.innerHTML = s.source_archived
      ? "原视频已按你的选择清理以节省磁盘空间。<br>动作分解图、骨骼数据、跑动步法、落点记录和 GPT 复盘均已完整保留。"
      : (data.legacy
        ? "这条旧记录没有保存原视频和全片骨骼数据。<br>重新分析一次即可查看骨骼回放。"
        : "这条记录没有可播放的原视频。仍可查看动作分解图和建议。");
    $("#videoHint").textContent = s.source_archived
      ? "原片已归档清理 · 仍可进行双球并排对比与查看动作分解图。"
      : "动作分解图仍可查看；新记录会保存原片和全片骨骼回放。";
    $("#trackingHint").textContent = "";
  }
  setupVideoOverlay();
  loadCourt(data);
  renderCloudEnhancements(data);
  renderDeepCoach(data, { syncProfile: true });
  renderCompare(data);
}

async function openDetail(sessionId) {
  if (state.detailAbort) {
    try { state.detailAbort.abort(); } catch (_) { /* ignore */ }
  }
  const controller = new AbortController();
  state.detailAbort = controller;
  const req = ++state.detailRequest;

  $("#saveEdit").disabled = true;
  clearCloudPoll();
  cleanupCourt();
  stopVideoOverlay();
  if (state.view !== "detail") state.detailBack = state.view === "insights" ? "insights" : "history";
  state.currentSessionId = sessionId;
  state.detail = null;
  state.tracking = null;
  state.gptPrompt = "";
  const gptImportText = $("#gptImportText");
  if (gptImportText) gptImportText.value = "";
  const gptImportStatus = $("#gptImportStatus");
  if (gptImportStatus) gptImportStatus.textContent = "";
  ["#cloudCoachSection", "#footworkSection", "#gptReviewPanel", "#compareSection"].forEach((sel) => {
    const el = $(sel);
    if (el) el.classList.add("hidden");
  });
  showView("detail");
  $("#detailTitle").textContent = "正在读取训练记录…";
  $("#detailSub").textContent = "—";
  $("#detailSummary").textContent = "请稍候…";
  $("#detailBadges").innerHTML = "";
  $("#detailStrengths").innerHTML = "";

  try {
    const data = await api(`/api/sessions/${encodeURIComponent(sessionId)}`, { signal: controller.signal });
    if (req !== state.detailRequest || state.currentSessionId !== sessionId) return;
    $("#saveEdit").disabled = false;
    state.detail = data;
    const hasTrackingUrl = Boolean(data.tracking_url);
    renderDetail({ trackingPending: hasTrackingUrl });

    // Load tracking.json in the background so detail view & video become interactive immediately
    if (hasTrackingUrl) {
      api(data.tracking_url, { signal: controller.signal })
        .then((tracking) => {
          if (req !== state.detailRequest || state.detail !== data) return;
          state.tracking = tracking;
          updateTrackingHints(false);
          drawOverlay(true);
        })
        .catch((err) => {
          if (err && err.name === "AbortError") return;
          if (req !== state.detailRequest || state.detail !== data) return;
          state.tracking = null;
          updateTrackingHints(false);
        });
    }
  } catch (error) {
    if (error && error.name === "AbortError") return;
    if (req !== state.detailRequest) return;
    toast(`读取记录失败：${error.message}`, "error");
    showView("history");
  }
}

async function copyBrief() {
  const text = state.detail && state.detail.coaching && state.detail.coaching.ai_brief;
  if (!text) { toast("还没有可复制的摘要。", "error"); return; }
  const copied = await writeClipboardText(text);
  if (copied) toast("AI 复盘摘要已复制，可直接发给 AI 教练。");
  else toast("浏览器未允许写入剪贴板，请手动复制。", "error");
}

async function exportPackage(includeVideo, button) {
  if (!state.detail) return;
  const id = state.currentSessionId;
  const oldText = button.textContent;
  button.disabled = true;
  button.textContent = includeVideo ? "正在打包原片…" : "正在打包…";
  try {
    const data = await api(`/api/sessions/${encodeURIComponent(id)}/export`, { method: "POST", body: { include_video: includeVideo } });
    const anchor = document.createElement("a");
    anchor.href = data.url;
    anchor.download = data.filename || "ai_review_package.zip";
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    toast(includeVideo ? "完整包已生成并开始下载（含原视频）。" : "轻量 AI 复盘包已生成并开始下载。");
  } catch (error) {
    toast(`导出失败：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = oldText;
  }
}

function findSessionSummary(sessionId) {
  const fromList = state.sessions.find((item) => item.id === sessionId);
  if (fromList) return fromList;
  if (state.detail && state.detail.summary && state.detail.summary.id === sessionId) return state.detail.summary;
  return null;
}

function openDeleteModal(sessionId) {
  if (!sessionId) return;
  const session = findSessionSummary(sessionId) || {};
  state.deleteTarget = sessionId;
  const name = session.video_name || sessionId;
  const date = session.training_date ? ` · ${session.training_date}` : "";
  $("#deleteSessionName").textContent = `${name}${date}`;
  const confirm = $("#confirmDeleteSession");
  confirm.disabled = false;
  confirm.textContent = "确认永久删除";
  $("#deleteSessionModal").classList.remove("hidden");
  $("#deleteSessionCancel").focus();
}

function closeDeleteModal() {
  if ($("#confirmDeleteSession").disabled) return;
  state.deleteTarget = null;
  $("#deleteSessionModal").classList.add("hidden");
}

async function confirmDeleteSession() {
  const sessionId = state.deleteTarget;
  if (!sessionId) return;
  const button = $("#confirmDeleteSession");
  button.disabled = true;
  button.textContent = "正在删除…";
  const wasCurrentDetail = state.view === "detail" && state.currentSessionId === sessionId;
  if (wasCurrentDetail) {
    clearCloudPoll();
    cleanupCourt();
    stopVideoOverlay();
    const video = $("#detailVideo");
    video.pause();
    video.removeAttribute("src");
    video.load();
    await new Promise((resolve) => setTimeout(resolve, 180));
  }
  try {
    await api(`/api/sessions/${encodeURIComponent(sessionId)}/delete`, { method: "POST", body: {} });
    $("#deleteSessionModal").classList.add("hidden");
    state.deleteTarget = null;
    if (wasCurrentDetail) {
      state.currentSessionId = null;
      state.detail = null;
      state.tracking = null;
      showView(state.detailBack === "insights" ? "insights" : "history");
    } else {
      await loadSessions();
      if (state.view === "insights") loadInsights();
    }
    toast("已永久删除这条训练记录。");
  } catch (error) {
    button.disabled = false;
    button.textContent = "确认永久删除";
    toast(`删除失败：${error.message}`, "error");
    if (wasCurrentDetail) {
      $("#deleteSessionModal").classList.add("hidden");
      state.deleteTarget = null;
      openDetail(sessionId);
    }
  }
}

function openReanalyzeModal() {
  if (!state.detail || !state.detail.has_video) return;
  const meta = state.detail.meta || {};
  if ($("#reanalyzeStroke")) $("#reanalyzeStroke").value = meta.stroke_hint || "auto";
  if ($("#reanalyzeHand")) $("#reanalyzeHand").value = meta.hand || "auto";
  if ($("#reanalyzeStart")) $("#reanalyzeStart").value = meta.start ? meta.start : "";
  if ($("#reanalyzeEnd")) $("#reanalyzeEnd").value = meta.end ? meta.end : "";
  if ($("#reanalyzeMaxSwings")) $("#reanalyzeMaxSwings").value = meta.max_swings || 24;
  if ($("#reanalyzeForceRescan")) $("#reanalyzeForceRescan").checked = false;
  $("#reanalyzeModal").classList.remove("hidden");
}

function closeReanalyzeModal() {
  $("#reanalyzeModal")?.classList.add("hidden");
}

async function confirmReanalyze() {
  const sessionId = state.currentSessionId;
  if (!sessionId) return;
  const start = Number($("#reanalyzeStart")?.value || 0);
  const end = Number($("#reanalyzeEnd")?.value || 0);
  if (end > 0 && end <= start) {
    toast("结束时间必须晚于开始时间。", "error");
    return;
  }
  const btn = $("#confirmReanalyzeBtn");
  btn.disabled = true;
  btn.textContent = "正在启动…";
  try {
    const hand = $("#reanalyzeHand")?.value || "auto";
    await api(`/api/sessions/${encodeURIComponent(sessionId)}/reanalyze`, {
      method: "POST",
      body: {
        stroke_hint: $("#reanalyzeStroke")?.value || "auto",
        hand,
        start,
        end,
        max_swings: Number($("#reanalyzeMaxSwings")?.value || 24),
        force_rescan: Boolean($("#reanalyzeForceRescan")?.checked),
      },
    });
    closeReanalyzeModal();
    startPollingExistingJob(sessionId, hand, "正在保留标定重新分析…");
    toast("已保留球场标定并启动重新分析。");
  } catch (error) {
    toast(`重新分析失败：${error.message}`, "error");
  } finally {
    btn.disabled = false;
    btn.textContent = "开始重新分析 →";
  }
}

function openArchiveVideoModal() {
  if (!state.detail || !state.detail.has_video) return;
  const btn = $("#confirmArchiveVideoBtn");
  if (btn) {
    btn.disabled = false;
    btn.textContent = "确认清理原片";
  }
  $("#archiveVideoModal")?.classList.remove("hidden");
}

function closeArchiveVideoModal() {
  if ($("#confirmArchiveVideoBtn")?.disabled) return;
  $("#archiveVideoModal")?.classList.add("hidden");
}

async function confirmArchiveVideo() {
  const sessionId = state.currentSessionId;
  if (!sessionId) return;
  const btn = $("#confirmArchiveVideoBtn");
  btn.disabled = true;
  btn.textContent = "正在清理…";
  const video = $("#detailVideo");
  if (video) {
    video.pause();
    video.removeAttribute("src");
    video.load();
  }
  await new Promise((resolve) => setTimeout(resolve, 180));
  try {
    const res = await api(`/api/sessions/${encodeURIComponent(sessionId)}/archive-video`, { method: "POST", body: {} });
    $("#archiveVideoModal")?.classList.add("hidden");
    await loadSessions();
    await openDetail(sessionId);
    toast(`已清理原视频，释放约 ${res.freed_mb ?? 0} MB，动作分解图与复盘结论已完整保留。`);
  } catch (error) {
    btn.disabled = false;
    btn.textContent = "确认清理原片";
    toast(`清理失败：${error.message}`, "error");
  }
}

async function pickLocalVideos(button) {
  const old = button.textContent;
  button.disabled = true;
  button.textContent = "等待选择文件…";
  try {
    const data = await api("/api/pick-videos", { method: "POST", body: {} });
    const drafts = Array.isArray(data.drafts) ? data.drafts : [];
    const errors = Array.isArray(data.errors) ? data.errors : [];
    if (drafts.length) {
      await importPreparedDrafts(drafts);
      const zeroCount = drafts.filter((d) => d.zero_copy).length;
      toast(
        zeroCount
          ? `已零拷贝直载 ${drafts.length} 个本地视频，请确认场景后开始分析。`
          : `已导入 ${drafts.length} 个本地视频，请确认场景后开始分析。`
      );
    }
    if (errors.length) toast(`部分视频导入失败：${errors[0]}`, "error");
  } catch (error) {
    toast(`本机直选失败：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = old;
  }
}

function bindEvents() {
  document.addEventListener("click", (event) => {
    const nav = event.target.closest("[data-nav]");
    if (nav) {
      event.preventDefault();
      showView(nav.dataset.nav);
      return;
    }
    const settingsJump = event.target.closest("[data-settings-jump]");
    if (settingsJump) {
      event.preventDefault();
      jumpToSettingsSection(settingsJump.dataset.settingsJump);
      return;
    }
    const deleteSession = event.target.closest("[data-delete-session]");
    if (deleteSession) {
      event.preventDefault();
      event.stopPropagation();
      openDeleteModal(deleteSession.dataset.deleteSession);
      return;
    }
    const openSession = event.target.closest("[data-open-session]");
    if (openSession) {
      const sessionId = openSession.dataset.openSession;
      if (openSession.dataset.fromBatch === "1") resetDraftUI();
      openDetail(sessionId);
      return;
    }
    const sessionCard = event.target.closest("[data-session-id]");
    if (sessionCard) {
      openDetail(sessionCard.dataset.sessionId);
      return;
    }
    const seek = event.target.closest("[data-seek]");
    if (seek) {
      event.preventDefault();
      seekTo(seek.dataset.seek, { play: false });
    }
  });

  const dropzone = $("#dropzone");
  const fileInput = $("#fileInput");
  dropzone.addEventListener("click", (event) => {
    if (event.target.closest("#chooseBtn, #pickLocalVideoBtn, #openLanUploadBtn")) return;
    fileInput.click();
  });
  dropzone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") { event.preventDefault(); fileInput.click(); }
  });
  $("#chooseBtn").addEventListener("click", (event) => { event.stopPropagation(); fileInput.click(); });
  const pickLocalBtn = $("#pickLocalVideoBtn");
  if (pickLocalBtn) {
    pickLocalBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      pickLocalVideos(pickLocalBtn);
    });
  }
  fileInput.addEventListener("change", () => handleFiles(fileInput.files));
  ["dragenter", "dragover"].forEach((name) => dropzone.addEventListener(name, (event) => {
    event.preventDefault();
    dropzone.classList.add("dragover");
  }));
  ["dragleave", "drop"].forEach((name) => dropzone.addEventListener(name, (event) => {
    event.preventDefault();
    dropzone.classList.remove("dragover");
  }));
  dropzone.addEventListener("drop", (event) => {
    const files = event.dataTransfer.files;
    if (files && files.length) handleFiles(files);
  });

  const bindClick = (selector, handler) => {
    const element = $(selector);
    if (element) element.addEventListener("click", (event) => handler(event.currentTarget, event));
  };

  bindClick("#cancelUploadBtn", cancelUpload);
  bindClick("#cancelJobBtn", cancelRunningJob);
  bindClick("#cancelDraftBtn", cancelDraft);
  bindClick("#cancelBatchBtn", cancelBatch);
  bindClick("#applyBatchTagsBtn", applyBatchTags);
  bindClick("#applyBatchRoiBtn", applyActiveRoiToAll);
  bindClick("#batchClearRoiBtn", clearBatchRoi);
  bindClick("#startBatchBtn", startBatch);
  bindClick("#batchResultDismissBtn", dismissBatchResult);

  const batchList = $("#batchList");
  batchList.addEventListener("click", (event) => {
    const select = event.target.closest("[data-batch-select]");
    if (select) { switchBatchActive(select.dataset.batchSelect); return; }
    const remove = event.target.closest("[data-batch-remove]");
    if (remove) removeBatchItem(remove.dataset.batchRemove);
  });
  batchList.addEventListener("change", (event) => {
    const field = event.target.closest("[data-tag]");
    if (!field || !state.batch) return;
    const row = field.closest(".batch-item");
    const item = batchItem(row ? row.dataset.batchId : "");
    if (!item) return;
    const tag = field.dataset.tag;
    if (tag === "scene") {
      item.scene = field.value;
      field.closest("label").classList.toggle("tag-missing", !item.scene);
    } else if (tag === "date") {
      item.date = field.value;
    } else if (tag === "stroke") {
      item.stroke = field.value;
    }
    updateBatchHint();
  });
  ["#batchHandSelect", "#batchStartSec", "#batchEndSec", "#batchMaxSwings"].forEach((selector) => {
    const element = $(selector);
    if (element) element.addEventListener("change", syncBatchActiveFields);
  });

  bindClick("#errorBackBtn", cancelDraft);
  bindClick("#clearRoiBtn", clearRoi);
  bindClick("#redrawRoiBtn", () => {
    clearRoi();
    toast("已清除旧框选，请在画面上重新拖动框选球员活动范围。");
  });
  bindAllRoiEvents();
  bindCourtEvents();
  bindCompareEvents();
  bindLanEvents();

  bindClick("#reanalyzeBtn", openReanalyzeModal);
  bindClick("#reanalyzeCancelBtn", closeReanalyzeModal);
  bindClick("#confirmReanalyzeBtn", confirmReanalyze);
  const reanalyzeModal = $("#reanalyzeModal");
  if (reanalyzeModal) {
    reanalyzeModal.addEventListener("click", (event) => {
      if (event.target === reanalyzeModal) closeReanalyzeModal();
    });
  }
  bindClick("#archiveVideoBtn", openArchiveVideoModal);
  bindClick("#archiveVideoCancelBtn", closeArchiveVideoModal);
  bindClick("#confirmArchiveVideoBtn", confirmArchiveVideo);
  const archiveModal = $("#archiveVideoModal");
  if (archiveModal) {
    archiveModal.addEventListener("click", (event) => {
      if (event.target === archiveModal) closeArchiveVideoModal();
    });
  }

  bindClick("#startAnalysisBtn", startAnalysis);
  bindClick("#openRecordsTop", openRecordsFolder);
  bindClick("#openRecordsBtn", openRecordsFolder);
  bindClick("#pickFolderBtn", pickFolder);
  bindClick("#saveSettingsBtn", () => saveSettings(loadSessions));
  bindClick("#pickCloudFolderBtn", pickCloudFolder);
  bindClick("#saveCloudBtn", saveCloudSettings);
  bindClick("#openCloudBtn", openCloudFolder);
  bindClick("#configureCloudBtn", () => jumpToSettingsSection("settings-cloud"));
  bindClick("#sendCloudBtn", (btn) => sendSessionToCloud(btn));
  bindClick("#importCloudBtn", (btn) => importCloudResult(btn, openDetail));
  bindClick("#retryCloudBtn", (btn) => retryCloudJob(btn));
  bindClick("#buildGptPackBtn", buildGptPack);
  bindClick("#copyGptPromptBtn", copyGptPrompt);
  bindClick("#importGptReviewBtn", importGptReview);
  bindClick("#clearGptImportBtn", () => {
    const text = $("#gptImportText");
    const status = $("#gptImportStatus");
    if (text) text.value = "";
    if (status) status.textContent = "";
  });
  bindClick("#saveCoachProfileBtn", () => saveCoachProfile());

  const gptImportFile = $("#gptImportFile");
  if (gptImportFile) {
    gptImportFile.addEventListener("change", () => {
      const file = gptImportFile.files && gptImportFile.files[0];
      if (file) loadGptImportFile(file);
      gptImportFile.value = "";
    });
  }

  bindClick("#openUninstallBtn", openUninstallModal);
  bindClick("#uninstallCancelBtn", closeUninstallModal);
  $("#uninstallDeleteRecords").addEventListener("change", updateUninstallButton);
  bindClick("#confirmUninstallBtn", confirmUninstall);
  $("#uninstallModal").addEventListener("click", (event) => {
    if (event.target === event.currentTarget) closeUninstallModal();
  });

  bindClick("#deleteSessionBtn", () => openDeleteModal(state.currentSessionId));
  bindClick("#deleteSessionCancel", closeDeleteModal);
  bindClick("#confirmDeleteSession", confirmDeleteSession);
  const deleteModal = $("#deleteSessionModal");
  if (deleteModal) {
    deleteModal.addEventListener("click", (event) => {
      if (event.target === event.currentTarget) closeDeleteModal();
    });
  }

  bindClick("#mainPrevFrame", () => stepVideoFrame(-1));
  bindClick("#mainNextFrame", () => stepVideoFrame(1));

  document.addEventListener("keydown", (event) => {
    const anyModalOpen = ["#deleteSessionModal", "#uninstallModal", "#lanModal", "#reanalyzeModal", "#archiveVideoModal"]
      .some((sel) => $(sel) && !$(sel).classList.contains("hidden"));
    if (event.key === "Escape") {
      if ($("#lanModal") && !$("#lanModal").classList.contains("hidden")) closeLanModal();
      else if ($("#reanalyzeModal") && !$("#reanalyzeModal").classList.contains("hidden")) closeReanalyzeModal();
      else if ($("#archiveVideoModal") && !$("#archiveVideoModal").classList.contains("hidden")) closeArchiveVideoModal();
      else if (!$("#deleteSessionModal").classList.contains("hidden")) closeDeleteModal();
      else if (!$("#uninstallModal").classList.contains("hidden")) closeUninstallModal();
      return;
    }
    if (state.view !== "detail" || !state.detail || !state.detail.has_video) return;
    if (anyModalOpen) return;
    const active = document.activeElement;
    const tag = active ? active.tagName : "";
    if (["INPUT", "TEXTAREA", "SELECT", "BUTTON", "A", "SUMMARY"].includes(tag) || active?.isContentEditable) return;
    if (event.key === " ") {
      event.preventDefault();
      const video = $("#detailVideo");
      if (video) {
        if (video.paused) video.play().catch(() => {});
        else video.pause();
      }
    } else if (event.key === "ArrowLeft") {
      event.preventDefault();
      stepVideoFrame(-1);
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      stepVideoFrame(1);
    }
  });

  bindClick("#refreshHistoryBtn", loadSessions);
  bindClick("#detailBackBtn", () => showView(state.detailBack || "history"));
  bindClick("#openReportBtn", () => {
    if (state.detail && state.detail.report_url) window.open(state.detail.report_url, "_blank");
    else toast("这条记录没有 HTML 报告。", "error");
  });
  bindClick("#copyBriefBtn", copyBrief);
  bindClick("#openSessionFolderBtn", async () => {
    if (!state.currentSessionId) return;
    try { await api(`/api/sessions/${encodeURIComponent(state.currentSessionId)}/open-folder`, { method: "POST", body: {} }); }
    catch (error) { toast(error.message, "error"); }
  });
  bindClick("#exportLightBtn", (btn) => exportPackage(false, btn));
  bindClick("#exportFullBtn", (btn) => exportPackage(true, btn));
  $("#showSkeleton").addEventListener("change", () => drawOverlay(true));

  const shotKinds = $("#insightShotKinds");
  if (shotKinds) {
    shotKinds.addEventListener("click", (event) => {
      const button = event.target.closest("[data-shot-kind]");
      if (!button || button.dataset.shotKind === state.insightShotKind) return;
      state.insightShotKind = button.dataset.shotKind;
      renderInsightShots();
    });
  }
  const trend = $("#scoreTrend");
  if (trend) {
    const inspect = (event) => {
      const point = event.target.closest("[data-trend-index]");
      if (point) renderTrendInspector(Number(point.dataset.trendIndex));
    };
    trend.addEventListener("pointerover", inspect);
    trend.addEventListener("focusin", inspect);
    trend.addEventListener("click", inspect);
    trend.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      const point = event.target.closest("[data-trend-index]");
      if (!point) return;
      event.preventDefault();
      renderTrendInspector(Number(point.dataset.trendIndex));
    });
  }
  const trendFilters = $("#trendFilters");
  if (trendFilters) {
    trendFilters.addEventListener("click", (event) => {
      const button = event.target.closest("[data-trend-tone]");
      if (!button || button.dataset.trendTone === state.insightTrendTone) return;
      state.insightTrendTone = button.dataset.trendTone;
      if (state.insights) renderScoreTrend(state.insights);
    });
  }
  let resizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => {
      if (state.view === "insights" && state.insights) renderScoreTrend(state.insights);
      if (state.view === "detail" && state.detail?.has_video) drawOverlay(true);
    }, 180);
  });
  window.addEventListener("beforeunload", () => {
    stopJobPolling();
    clearCloudPoll();
    cleanupCourt();
  });
}

configureBatchHooks({ loadSessions, openDetail, showView });
configureLanHooks({ importPreparedDrafts });

document.addEventListener("DOMContentLoaded", () => {
  bindEvents();
  $("#editStroke").innerHTML = $("#strokeSelect").innerHTML;
  $("#filterDate").onchange = $("#filterStroke").onchange = $("#filterScene").onchange = renderHistory;
  $("#resetFilter").onclick = () => {
    $("#filterDate").value = $("#filterStroke").value = $("#filterScene").value = "";
    renderHistory();
  };
  $("#saveEdit").onclick = async () => {
    const id = state.currentSessionId;
    if (!id) return;
    $("#saveEdit").disabled = true;
    try {
      await api(`/api/sessions/${encodeURIComponent(id)}/edit`, {
        method: "POST",
        body: {
          training_date: $("#editDate").value,
          stroke_hint: $("#editStroke").value,
          scene: $("#editScene").value,
        },
      });
      await loadSessions();
      if (state.view === "detail" && state.currentSessionId === id) await openDetail(id);
      toast("已更新训练日期、分类，并按新动作重算建议、训练计划和报告。");
    } catch (error) {
      toast(error.message, "error");
    } finally {
      if (state.currentSessionId === id) $("#saveEdit").disabled = false;
    }
  };
  loadSettings();
  loadSessions();
});
