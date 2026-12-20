const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const state = {
  view: "dashboard",
  settings: null,
  sessions: [],
  draft: null,
  roi: null,
  roiDraft: null,
  jobId: null,
  jobTimer: null,
  jobHand: "right",
  jobErrors: 0,
  detail: null,
  tracking: null,
  overlayRaf: null,
  insights: null,
  insightShotKind: "return",
  insightRequest: 0,
  insightTrendTone: "all",
  insightTrendPoints: [],
  detailBack: "history",
  cloudTimer: null,
  batch: null,
  batchRoiDraft: null,
  deleteTarget: null,
  gptPrompt: "",
};

const BONES = [
  [11, 12], [11, 13], [13, 15], [12, 14], [14, 16],
  [11, 23], [12, 24], [23, 24], [23, 25], [25, 27],
  [24, 26], [26, 28], [27, 31], [28, 32], [27, 29], [28, 30],
];

const STAGE_LABELS = {
  starting: "正在准备分析环境",
  scan: "正在逐帧扫描人体姿态",
  detect: "正在识别挥拍候选",
  detail: "正在精细分析关键挥拍",
  metrics: "正在计算动作指标",
  report: "正在生成建议与复盘",
  done: "分析完成",
};

const STEP_BY_STAGE = { starting: 0, scan: 0, detect: 1, detail: 2, metrics: 2, report: 3, done: 3 };

const STATUS_LABELS = { good: "表现较稳", watch: "建议关注", info: "节奏提示", unknown: "数据不足" };
const SEVERITY_LABELS = { high: "优先", medium: "关注", low: "提示" };
const TREND_TONE_OPTIONS = [
  ["all", "全部"], ["forehand", "正手"], ["backhand", "反手"], ["serve", "发球"], ["random", "随机混合"], ["other", "其他"],
];
const CLOUD_STATUS_LABELS = {
  not_sent: "未发送", queued: "排队等待", working: "云端处理中", done: "结果待导入", failed: "云端失败", imported: "已导入",
};
const CLOUD_STAGE_LABELS = {
  queued: "等待 Worker 领取", claimed: "Worker 已领取", pose: "姿态重算", report: "生成复盘报告",
  footwork: "跑动与步法估算", ai_coach: "AI 教练复盘", packaging: "打包结果", done: "处理完成", failed: "处理失败",
};
const SCENE_LABELS = { ball_machine: "发球机", court: "网球场", unspecified: "未分类" };
const STROKE_LABELS = { auto: "自动识别", forehand: "正手", backhand: "反手", serve: "发球", random: "随机混合" };
const BATCH_SCENE_OPTIONS = [["", "请选择场景"], ["ball_machine", "发球机"], ["court", "网球场"]];
const BATCH_STROKE_OPTIONS = [["auto", "自动识别"], ["forehand", "正手"], ["backhand", "反手"], ["serve", "发球"], ["random", "随机混合"]];
const MAX_BATCH_FILES = 12;

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

function fmtNum(value, digits = 1) {
  if (value === null || value === undefined || value === "" || Number.isNaN(Number(value))) return "—";
  return Number(value).toFixed(digits);
}

function fmtTime(seconds) {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) return "--:--";
  const total = Math.max(0, Number(seconds));
  const minutes = Math.floor(total / 60);
  const secs = Math.floor(total % 60);
  return `${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

function strokeTone(stroke) {
  return ["forehand", "backhand", "serve", "random"].find((key) => String(stroke || "").startsWith(key)) || "other";
}

function prefersReducedMotion() {
  return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

function animateCount(element, target, format = (value) => String(Math.round(value)), duration = 850) {
  if (!element) return;
  if (element._countFrame) cancelAnimationFrame(element._countFrame);
  const value = Number(target);
  if (!Number.isFinite(value)) {
    element.textContent = "—";
    return;
  }
  if (prefersReducedMotion()) {
    element.textContent = format(value);
    return;
  }
  const from = Number(element.dataset.countValue || 0);
  const started = performance.now();
  const tick = (now) => {
    const progress = Math.min(1, (now - started) / duration);
    const eased = 1 - Math.pow(1 - progress, 3);
    element.textContent = format(from + (value - from) * eased);
    if (progress < 1) element._countFrame = requestAnimationFrame(tick);
    else {
      element.textContent = format(value);
      element.dataset.countValue = String(value);
      element._countFrame = null;
    }
  };
  element._countFrame = requestAnimationFrame(tick);
}

function formatDate(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(iso).slice(0, 16).replace("T", " ");
  return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
}

function toast(message, type = "info") {
  const node = $("#toast");
  if (!node) return;
  node.textContent = message;
  node.className = `toast show ${type === "error" ? "error" : ""}`;
  clearTimeout(node._timer);
  node._timer = setTimeout(() => { node.className = "toast"; }, 4200);
}

async function api(path, options = {}) {
  const opts = { ...options, headers: { ...(options.headers || {}) } };
  if (opts.body && typeof opts.body === "object" && !(opts.body instanceof FormData)) {
    opts.body = JSON.stringify(opts.body);
    opts.headers["Content-Type"] = "application/json";
  }
  const response = await fetch(path, opts);
  let data = null;
  try { data = await response.json(); } catch (_) { /* non-JSON error */ }
  if (!response.ok || (data && data.ok === false)) {
    throw new Error((data && data.error) || `请求失败（${response.status}）`);
  }
  return data || {};
}

function showView(name) {
  if (name !== "detail") $("#detailVideo").pause();
  if (name !== "detail") clearCloudPoll();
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
  return `<article class="session-card stroke-${strokeTone(session.stroke)}" data-session-id="${esc(session.id)}" style="--i:${index}">
    <button class="session-card-open" type="button" data-open-session="${esc(session.id)}" aria-label="打开 ${esc(session.video_name || "训练视频")} 的复盘">
      ${session.thumbnail ? `<img alt="" class="cover" loading="lazy" src="${fileUrl(session.id,"strip_s01.jpg")}">` : ""}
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
  const days = new Set(state.sessions.map(s=>s.training_date));
  const count = state.sessions.reduce((sum,s)=>sum+Number(s.valid_swings||0),0);
  const minutes = Math.round(state.sessions.reduce((sum,s)=>sum+Number(s.duration_s||0),0) / 60);
  $("#archiveStats").textContent = days.size ? days.size+" 天训练 · "+count+" 次有效挥拍" : "开始第一次复盘";
  $("#recentNote").textContent = days.size ? "最近一次  "+state.sessions[0].training_date+"   /   "+state.sessions[0].stroke_label : "导入录像，框选球员，逐球查看动作与建议。";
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
  } else {
    empty.classList.add("hidden");
    const date = $("#filterDate").value;
    const stroke = $("#filterStroke").value;
    const scene = $("#filterScene") ? $("#filterScene").value : "";
    const groups = new Map();
    let total = 0;
    for (const item of state.sessions) {
      const kind = ["forehand","backhand","serve","random"].find(k=>item.stroke?.startsWith(k)) || "other";
      const itemScene = SCENE_LABELS[item.scene] ? item.scene : "unspecified";
      if ((date && item.training_date !== date) || (stroke && kind !== stroke) || (scene && itemScene !== scene)) continue;
      const label = item.training_date+"  ·  "+SCENE_LABELS[itemScene]+"  ·  "+item.stroke_label;
      if (!groups.has(label)) groups.set(label, []);
      groups.get(label).push(item);
      total++;
    }
    count.textContent = "已显示 "+total+" / "+state.sessions.length+" 条记录";
    grid.innerHTML = Array.from(groups,([label,rows])=>`<h3 class="day-title">${esc(label)} <small>× ${rows.length}</small></h3><div class="session-grid">${rows.map((session,index)=>renderSessionCard(session,index)).join("")}</div>`).join("") || "此条件下没有记录，请清除筛选。";
  }
}

async function loadSessions() {
  try {
    const data = await api("/api/sessions");
    state.sessions = data.sessions || [];
    renderRecent();
    renderHistory();
  } catch (error) {
    toast(`读取训练记录失败：${error.message}`, "error");
  }
}

function insightEmpty(title, text) {
  return `<div class="insight-empty"><span aria-hidden="true">◎</span><b>${esc(title)}</b><p>${esc(text)}</p></div>`;
}

function renderInsightKpis(data) {
  const totals = data.totals || {};
  const latest = data.latest || null;
  const counts = totals.stroke_counts || {};
  const breakdown = [["正手", counts.forehand], ["反手", counts.backhand], ["发球", counts.serve], ["其他", counts.other]]
    .filter(([, count]) => Number(count) > 0).map(([label, count]) => `${label} ${count}`).join(" · ");
  const items = [
    { label: "累计训练", value: Number(totals.days || 0), unit: "天", note: `${totals.sessions || 0} 次复盘 · ${totals.days || 0} 个训练日`, tone: "lime" },
    { label: "有效挥拍", value: Number(totals.valid_swings || 0), unit: "球", note: breakdown || `其中 ${totals.detailed_swings || 0} 球完成精细分析`, tone: "mint" },
    { label: "确认落点", value: Number(totals.confirmed_shots || 0), unit: "球", note: totals.confirmed_hit_rate === null ? "等待在球路实验室确认" : `目标命中 ${totals.confirmed_hit_rate}% · 已人工确认`, tone: "blue" },
    { label: "最近初筛", value: latest && latest.score !== null && latest.score !== undefined ? Number(latest.score) : null, unit: "/100", note: latest ? `${latest.training_date} · ${latest.stroke_label || "待确认"}` : "完成首次分析后生成", tone: "amber" },
  ];
  const root = $("#insightKpis");
  root.innerHTML = items.map((item, index) => `<article class="insight-kpi tone-${item.tone}" style="--i:${index}">
    <div class="kpi-head"><span>${esc(item.label)}</span><i></i></div>
    <div class="kpi-value">${item.value === null ? "<b>—</b>" : `<b data-kpi-value="${item.value}">0</b>`}<small>${esc(item.unit)}</small></div>
    <p>${esc(item.note)}</p>
  </article>`).join("");
  $$("[data-kpi-value]", root).forEach((node, index) => {
    animateCount(node, Number(node.dataset.kpiValue), undefined, 820 + index * 70);
  });
}

function renderLatestSummary(data) {
  const latest = data.latest;
  const meta = $("#latestSummaryMeta");
  const button = $("#latestSummaryBtn");
  const pill = $("#latestConsistency");
  const note = $("#latestSummaryNote");
  if (!latest) {
    meta.textContent = "还没有训练记录";
    pill.textContent = "同场一致性 —";
    pill.classList.add("muted-pill");
    button.disabled = true;
    delete button.dataset.sessionId;
    $("#latestMetrics").innerHTML = insightEmpty("还没有本场总结", "上传第一段定点练习并完成分析后，这里会汇总总击球数、正反手分类、有效样本、确认落点与初筛分。");
    note.textContent = "";
    return;
  }
  const counts = latest.stroke_counts || {};
  const valid = Number(latest.valid_swings || 0);
  const share = (value) => valid ? `${Math.round(100 * Number(value || 0) / valid)}%` : "—";
  const shots = latest.shots || {};
  const returnShot = shots.return || {};
  const feedShot = shots.feed || {};
  const confirmed = Number(returnShot.count || 0) + Number(feedShot.count || 0);
  const inCourt = Number(returnShot.in_court || 0) + Number(feedShot.in_court || 0);
  const hits = Number(returnShot.hits || 0) + Number(feedShot.hits || 0);
  const inCourtRate = confirmed ? Math.round(100 * inCourt / confirmed) : null;
  const hitRate = confirmed ? Math.round(100 * hits / confirmed) : null;
  const delta = data.comparison && data.comparison.latest_id === latest.id ? Number(data.comparison.delta) : null;
  const show = (value, digits = 0) => value === null || value === undefined || value === "" || Number.isNaN(Number(value)) ? "—" : fmtNum(value, digits);
  const extraStrokes = [["发球", counts.serve], ["其他", counts.other]].filter(([, count]) => Number(count) > 0)
    .map(([label, count]) => `${label} ${count}`).join(" · ");
  const deltaNote = delta === null || Number.isNaN(delta)
    ? "暂无同类型对比"
    : delta === 0 ? "与上次同类型持平"
      : `较上次同类型 ${delta > 0 ? "+" : ""}${fmtNum(delta, 1)} 分`;
  const metrics = [
    { label: "总击球数", value: show(valid), unit: "球", note: `精细分析 ${latest.detailed_swings ?? 0} · 候选 ${latest.total_swings ?? 0}`, tone: "lime" },
    { label: "正手", value: show(counts.forehand ?? 0), unit: "球", note: `占有效样本 ${share(counts.forehand)}`, tone: "lime" },
    { label: "反手", value: show(counts.backhand ?? 0), unit: "球", note: `占有效样本 ${share(counts.backhand)}${extraStrokes ? ` · ${extraStrokes}` : ""}`, tone: "mint" },
    { label: "有效样本率", value: show(latest.valid_rate), unit: "%", note: `有效 ${latest.valid_swings ?? 0} / 精细分析 ${latest.detailed_swings ?? 0}`, tone: "blue" },
    { label: "场内成功率", value: show(inCourtRate), unit: "%", note: confirmed ? `已确认 ${inCourt} / ${confirmed} 球` : "需在球路实验室确认落点", tone: "mint" },
    { label: "目标区域命中率", value: show(hitRate), unit: "%", note: confirmed ? `命中 ${hits} / ${confirmed} 球` : "确认落点后生成", tone: "amber" },
    { label: "平均回球速度", value: returnShot.count ? show(returnShot.average_speed, 1) : "—", unit: "km/h", note: returnShot.count ? `个人回球 ${returnShot.count} 球 · 单机位估算` : "尚无确认回球", tone: "blue" },
    { label: "规则初筛分", value: show(latest.score), unit: "/100", note: deltaNote, tone: "amber" },
  ];
  meta.textContent = `${latest.training_date || "—"} · ${latest.stroke_label || "待确认"} · ${latest.video_name || "训练视频"} · ${valid} 个有效样本`;
  if (latest.consistency && latest.consistency.score !== null && latest.consistency.score !== undefined) {
    pill.textContent = `同场一致性 ${latest.consistency.score}/100 · ${latest.consistency.sample_swings} 球`;
    pill.classList.remove("muted-pill");
  } else {
    pill.textContent = "同场一致性：需同场 ≥ 3 个有效球";
    pill.classList.add("muted-pill");
  }
  button.disabled = !latest.id;
  if (latest.id) button.dataset.sessionId = latest.id;
  else delete button.dataset.sessionId;
  $("#latestMetrics").innerHTML = metrics.map((item, index) => `<article class="session-metric tone-${item.tone}" style="--i:${index}">
      <span class="metric-label">${esc(item.label)}</span>
      <div class="metric-value"><b>${esc(item.value)}</b><small>${esc(item.unit)}</small></div>
      <p>${esc(item.note)}</p>
    </article>`).join("");
  note.textContent = "总击球数按有效姿态样本统计。场内成功率与目标命中率只统计人工确认的落点；同场一致性仅在同场至少 3 个有效球时计算，用于观察多球动作波动。";
}

function smoothPath(points) {
  if (!points.length) return "";
  if (points.length === 1) return `M ${points[0].x} ${points[0].y} L ${points[0].x + 0.1} ${points[0].y}`;
  let path = `M ${points[0].x} ${points[0].y}`;
  for (let index = 0; index < points.length - 1; index++) {
    const before = points[Math.max(0, index - 1)];
    const start = points[index];
    const end = points[index + 1];
    const after = points[Math.min(points.length - 1, index + 2)];
    const controlA = { x: start.x + (end.x - before.x) / 6, y: start.y + (end.y - before.y) / 6 };
    const controlB = { x: end.x - (after.x - start.x) / 6, y: end.y - (after.y - start.y) / 6 };
    path += ` C ${controlA.x.toFixed(2)} ${controlA.y.toFixed(2)}, ${controlB.x.toFixed(2)} ${controlB.y.toFixed(2)}, ${end.x.toFixed(2)} ${end.y.toFixed(2)}`;
  }
  return path;
}

function renderTrendInspector(index) {
  const data = state.insights;
  const points = state.insightTrendPoints || [];
  const point = points[index];
  if (!point) return;
  $$("#scoreTrend [data-trend-index]").forEach((node) => node.classList.toggle("active", Number(node.dataset.trendIndex) === index));
  const previous = index > 0 ? points[index - 1] : null;
  const change = previous ? point.score - previous.score : null;
  const detection = point.pose_detection_rate === null || point.pose_detection_rate === undefined
    ? "—" : `${Math.round(point.pose_detection_rate * 100)}%`;
  $("#trendInspector").innerHTML = `<div class="inspector-score"><span>${esc(point.date)} · ${esc(point.stroke_label)}</span><b>${esc(point.score)}<small>/ 100</small></b></div>
    <div class="inspector-meta"><span>有效挥拍 ${esc(point.valid_swings)} 球</span><span>姿态检出 ${esc(detection)}</span>${change === null ? "" : `<span class="${change >= 0 ? "up" : "down"}">较前一条 ${change > 0 ? "+" : ""}${fmtNum(change, 1)} 分</span>`}</div>
    ${point.id ? `<button class="ghost-btn" type="button" data-session-id="${esc(point.id)}">查看这场复盘 <span>→</span></button>` : ""}`;
}

function renderScoreTrend(data) {
  const byStroke = data.trend_by_stroke || {};
  const available = TREND_TONE_OPTIONS.filter(([key]) => key === "all" ? (data.trend || []).length : (byStroke[key] || []).length);
  if (!available.some(([key]) => key === state.insightTrendTone)) state.insightTrendTone = "all";
  const tone = state.insightTrendTone;
  const points = tone === "all" ? (data.trend || []) : (byStroke[tone] || []);
  state.insightTrendPoints = points;
  const filters = $("#trendFilters");
  if (filters) {
    filters.innerHTML = available.length > 1 ? available.map(([key, label]) => `<button type="button" data-trend-tone="${key}" aria-pressed="${key === tone}">${label}<small>${key === "all" ? (data.trend || []).length : byStroke[key].length}</small></button>`).join("") : "";
    filters.classList.toggle("hidden", available.length <= 1);
  }
  const activeLabel = (TREND_TONE_OPTIONS.find(([key]) => key === tone) || ["all", "全部"])[1];
  $("#trendRangePill").textContent = tone === "all" ? `最近 ${points.length} 次` : `${activeLabel} · 最近 ${points.length} 次`;
  if (!points.length) {
    $("#scoreTrend").innerHTML = insightEmpty("还没有评分趋势", "完成带有效挥拍的分析后，这里会画出你的同类型规则初筛分变化。");
    $("#trendInspector").innerHTML = "";
    return;
  }
  const narrow = ($("#scoreTrend").clientWidth || 760) < 560;
  const W = narrow ? 400 : 760, H = narrow ? 250 : 260;
  const PAD = narrow ? { left: 32, right: 18, top: 30, bottom: 38 } : { left: 45, right: 30, top: 34, bottom: 40 };
  const width = W - PAD.left - PAD.right;
  const height = H - PAD.top - PAD.bottom;
  const scores = points.map((point) => point.score);
  let low = Math.max(0, Math.floor((Math.min(...scores) - 8) / 10) * 10);
  let high = Math.min(100, Math.ceil((Math.max(...scores) + 8) / 10) * 10);
  if (high - low < 20) {
    const center = (high + low) / 2;
    low = Math.max(0, Math.floor((center - 10) / 10) * 10);
    high = Math.min(100, low + 20);
  }
  const xAt = (index) => PAD.left + (points.length === 1 ? width / 2 : width * index / (points.length - 1));
  const yAt = (score) => PAD.top + (high - score) / (high - low) * height;
  const plotted = points.map((point, index) => ({ ...point, x: xAt(index), y: yAt(point.score) }));
  const line = smoothPath(plotted);
  const area = `${line} L ${plotted.at(-1).x.toFixed(2)} ${H - PAD.bottom} L ${plotted[0].x.toFixed(2)} ${H - PAD.bottom} Z`;
  const ticks = [high, (high + low) / 2, low];
  const labelEvery = Math.max(1, Math.ceil(points.length / (narrow ? 4 : 6)));
  const grid = ticks.map((tick) => `<line x1="${PAD.left}" x2="${W - PAD.right}" y1="${yAt(tick).toFixed(2)}" y2="${yAt(tick).toFixed(2)}"/><text x="${PAD.left - 12}" y="${(yAt(tick) + 4).toFixed(2)}" text-anchor="end">${Math.round(tick)}</text>`).join("");
  const labels = plotted.map((point, index) => (index % labelEvery === 0 || index === plotted.length - 1)
    ? `<text class="trend-date" x="${point.x.toFixed(2)}" y="${H - 14}" text-anchor="middle">${esc(String(point.date || "").slice(5).replace("-", "."))}</text>` : "").join("");
  const dots = plotted.map((point, index) => `<g class="trend-point" data-trend-index="${index}" tabindex="0" role="button" aria-label="${esc(point.date)}，${esc(point.score)} 分，${esc(point.stroke_label)}" style="--i:${index}">
      <circle class="trend-halo" cx="${point.x.toFixed(2)}" cy="${point.y.toFixed(2)}" r="12"/>
      <circle class="trend-dot" cx="${point.x.toFixed(2)}" cy="${point.y.toFixed(2)}" r="5"/>
      ${points.length <= (narrow ? 5 : 8) || index === points.length - 1 ? `<text class="trend-score" x="${point.x.toFixed(2)}" y="${(point.y - 15).toFixed(2)}" text-anchor="middle">${esc(point.score)}</text>` : ""}
    </g>`).join("");
  $("#scoreTrend").innerHTML = `<svg class="trend-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="最近 ${points.length} 次训练规则初筛分趋势">
    <defs><linearGradient id="trendFillV5" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#d7ff64" stop-opacity=".3"/><stop offset="1" stop-color="#d7ff64" stop-opacity="0"/></linearGradient></defs>
    <g class="trend-grid">${grid}</g><path class="trend-area" d="${area}" fill="url(#trendFillV5)"/>
    <path class="trend-line" d="${line}" pathLength="1"/><g class="trend-points">${dots}</g><g class="trend-dates">${labels}</g>
  </svg>`;
  renderTrendInspector(points.length - 1);
}

function renderInsightObservations(data) {
  const totals = data.totals || {};
  const latest = data.latest || null;
  const observations = [];
  if (data.comparison) {
    const diff = Number(data.comparison.delta || 0);
    const label = diff > 0 ? "高于" : diff < 0 ? "低于" : "持平";
    observations.push({
      title: diff === 0 ? "与上次同类型训练持平" : `较上次同类型训练${label} ${Math.abs(diff)} 分`,
      text: `${data.comparison.label || "同类型"}：${data.comparison.previous_date} ${fmtNum(data.comparison.previous_score, 0)} 分 → ${data.comparison.latest_date} ${fmtNum(data.comparison.latest_score, 0)} 分。仅作同类型规则初筛趋势参考。`,
    });
  } else if (latest && latest.score !== null && latest.score !== undefined) {
    observations.push({ title: "已建立第一笔评分基线", text: `${latest.training_date} 的${latest.stroke_label || "本次训练"}记录为 ${latest.score} 分；积累同类型复盘后可观察变化。` });
  }
  if (data.strongest) {
    observations.push({
      title: `动作较稳：${data.strongest.label}`,
      text: `历史复盘中 ${data.strongest.good} 次被评为表现较稳，稳定占比 ${data.strongest.stability_rate}%；这里只统计已观察样本。`,
    });
  }
  if (data.focus && data.focus.length) {
    observations.push({
      title: `近期主要关注：${data.focus[0].title}`,
      text: `在 ${data.focus[0].count} 次复盘中被列为优先关注项。先按当前建议做短组定点练习，再在相近机位复测。`,
    });
  }
  if (totals.confirmed_shots) {
    observations.push({
      title: `已人工确认 ${totals.confirmed_shots} 个落点`,
      text: `发球机来球 ${data.shots.feed.count} 球、个人回球 ${data.shots.return.count} 球。命中率与均速只统计人工确认的球，不包含自动候选。`,
    });
  }
  if (!observations.length) {
    observations.push({ title: "从第一段训练开始积累", text: "完成一次视频分析后，这里会出现规则初筛趋势、动作状态与球路分布。" });
    if (!totals.sessions) observations[0].text = "还没有训练记录。先在训练工作台上传一段 8–10 球的定点练习，之后的洞察会从这次开始累积。";
  }
  $("#insightObservations").innerHTML = observations.slice(0, 4).map((item, index) => `<article class="insight-observation" style="--i:${index}"><span class="obs-index">${String(index + 1).padStart(2, "0")}</span><div><h4>${esc(item.title)}</h4><p>${esc(item.text)}</p></div></article>`).join("");
}

function renderInsightShots() {
  const data = state.insights;
  if (!data) return;
  const labels = { return: "个人回球", feed: "发球机来球" };
  const zones = ["深左", "深中", "深右", "浅左", "浅中", "浅右"];
  const kind = state.insightShotKind;
  const shot = data.shots[kind] || { count: 0, hits: 0, hit_rate: null, average_speed: null, speed_change: null, zones: [0, 0, 0, 0, 0, 0], outside: 0 };
  $("#insightShotKinds").innerHTML = ["return", "feed"].map((key) => `<button type="button" data-shot-kind="${key}" aria-pressed="${key === kind}">${labels[key]}<small>${data.shots[key].count}</small></button>`).join("");
  const rate = shot.hit_rate === null ? null : Math.max(0, Math.min(100, Number(shot.hit_rate)));
  const speedChange = shot.speed_change === null || shot.speed_change === undefined ? "—" : `${shot.speed_change > 0 ? "+" : ""}${fmtNum(shot.speed_change, 1)}`;
  $("#insightShotSummary").innerHTML = `<div class="shot-rate">
      <div class="shot-donut" id="shotDonut" role="img" aria-label="${labels[kind]}目标命中率${rate === null ? "暂无" : " " + rate + "%"}" style="--rate:0"><div><b>${rate === null ? "—" : rate}</b>${rate === null ? "" : "<small>%</small>"}</div></div>
      <div class="shot-rate-copy"><span>目标命中率</span><strong>${shot.hits} / ${shot.count} 球</strong><small>仅统计人工确认的首落点</small></div>
    </div>
    <div class="shot-mini-stats">
      <div><span>确认落点</span><b>${shot.count}</b><small>球</small></div>
      <div><span>水平均速估算</span><b>${shot.average_speed === null ? "—" : fmtNum(shot.average_speed, 1)}</b><small>km/h</small></div>
      <div><span>速度趋势</span><b>${speedChange}</b><small>${shot.speed_change === null || shot.speed_change === undefined ? "满 6 球" : "km/h"}</small></div>
    </div>`;
  const donut = $("#shotDonut");
  if (donut) {
    if (prefersReducedMotion()) donut.style.setProperty("--rate", String(rate || 0));
    else requestAnimationFrame(() => requestAnimationFrame(() => donut.style.setProperty("--rate", String(rate || 0))));
  }
  const order = kind === "feed" ? [3, 4, 5, 0, 1, 2] : [0, 1, 2, 3, 4, 5];
  const max = Math.max(1, ...shot.zones);
  const cells = order.map((index) => {
    const count = Number(shot.zones[index] || 0);
    const alpha = (0.055 + 0.58 * count / max).toFixed(3);
    return `<div class="heat-zone" style="--heat:${alpha}" title="${zones[index]}：${count} 球"><b>${count}</b><span>${zones[index]}</span></div>`;
  }).join("");
  const topLabel = kind === "feed" ? "球网侧 · 浅区" : "底线侧 · 深区";
  const bottomLabel = kind === "feed" ? "底线侧 · 深区" : "球网侧 · 浅区";
  $("#shotCourtMap").innerHTML = `<div class="shot-map-frame">
      <div class="shot-map-edge"><i></i><span>${topLabel}</span></div>
      <div class="heat-court" role="img" aria-label="${labels[kind]}六区落点分布">${cells}</div>
      <div class="shot-map-edge bottom"><span>${bottomLabel}</span><i></i></div>
    </div>
    <div class="heat-legend"><span>稀疏</span><i></i><span>密集</span><small>${shot.outside ? `半场外/未命中 ${shot.outside} 球` : "全部落在单打界内"}</small></div>`;
  $("#insightShotNote").textContent = shot.count
    ? `${labels[kind]}共确认 ${shot.count} 球。颜色越亮代表该区落点越多；水平均速是由地面投影和时间差得到的估算。`
    : `还没有确认的${labels[kind]}落点。打开一场训练，在「球路实验室」里点候选或手动标出球与首次落地，确认后才会进入这里。`;
}

function renderDimensionBalance(data) {
  const rows = data.dimensions || [];
  if (!rows.length) {
    $("#dimensionBalance").innerHTML = insightEmpty("还没有六维状态", "完成至少一次规则初筛后，这里会展示各维度在历史复盘中的表现较稳、建议关注和提示次数。");
    return;
  }
  $("#dimensionBalance").innerHTML = rows.map((row, index) => {
    const total = row.good + row.watch + row.info + row.unknown;
    const part = (value) => total ? `${(100 * value / total).toFixed(2)}%` : "0%";
    const label = `${row.label}：较稳 ${row.good}，关注 ${row.watch}，提示 ${row.info}${row.unknown ? `，数据不足 ${row.unknown}` : ""}`;
    return `<div class="dim-row" style="--i:${index}" title="${esc(label)}">
      <div class="dim-row-head"><b>${esc(row.label)}</b><small>较稳 ${row.good} · 关注 ${row.watch} · 提示 ${row.info}${row.unknown ? ` · 不足 ${row.unknown}` : ""}</small></div>
      <div class="dim-track" role="img" aria-label="${esc(label)}">
        ${row.good ? `<i class="good" style="width:${part(row.good)}"></i>` : ""}${row.watch ? `<i class="watch" style="width:${part(row.watch)}"></i>` : ""}${row.info ? `<i class="info" style="width:${part(row.info)}"></i>` : ""}${row.unknown ? `<i class="unknown" style="width:${part(row.unknown)}"></i>` : ""}
      </div>
    </div>`;
  }).join("");
}

function renderStrokeMix(data) {
  const rows = data.stroke_mix || [];
  if (!rows.length) {
    $("#strokeMix").innerHTML = insightEmpty("还没有训练构成", "分析第一段视频后，这里会按正手、反手、发球、随机混合等分类显示训练比重。");
    return;
  }
  const total = rows.reduce((sum, row) => sum + Number(row.sessions || 0), 0) || 1;
  $("#strokeMix").innerHTML = rows.map((row, index) => {
    const share = Math.round(100 * Number(row.sessions || 0) / total);
    return `<div class="mix-row stroke-${esc(row.key)}" style="--i:${index};--share:${share}%">
      <div class="mix-label"><span class="mix-dot"></span><b>${esc(row.label)}</b><small>${row.sessions} 次训练 · ${row.valid_swings} 次有效挥拍</small></div>
      <div class="mix-bar"><i></i></div>
      <div class="mix-value"><b>${share}%</b><small>${row.average_score === null ? "暂无评分" : `均分 ${fmtNum(row.average_score, 0)}`}</small></div>
    </div>`;
  }).join("");
}

function renderInsights(data) {
  if (!data) return;
  const totals = data.totals || {};
  const latest = data.latest;
  const button = $("#insightLatestBtn");
  if (latest) {
    button.disabled = false;
    button.dataset.sessionId = latest.id;
    button.innerHTML = "打开最近复盘 <span>→</span>";
    $("#insightLead").textContent = `已整理 ${totals.days} 个训练日、${totals.sessions} 次复盘。最近一次是 ${latest.training_date} 的${latest.stroke_label || "训练"}，包含 ${latest.valid_swings || 0} 个有效样本。`;
  } else {
    button.disabled = true;
    delete button.dataset.sessionId;
    button.textContent = "暂无复盘记录";
    $("#insightLead").textContent = "还没有训练记录。先上传一段 8–10 球的定点练习，评分趋势、动作状态和落点分布会从这次开始累积。";
  }
  renderInsightKpis(data);
  renderLatestSummary(data);
  renderScoreTrend(data);
  renderInsightObservations(data);
  renderInsightShots();
  renderDimensionBalance(data);
  renderStrokeMix(data);
}

async function loadInsights() {
  const request = ++state.insightRequest;
  try {
    const data = await api("/api/insights");
    if (request !== state.insightRequest || state.view !== "insights") return;
    state.insights = data;
    if (!data.shots[state.insightShotKind].count && data.shots[state.insightShotKind === "return" ? "feed" : "return"].count) {
      state.insightShotKind = state.insightShotKind === "return" ? "feed" : "return";
    }
    renderInsights(data);
  } catch (error) {
    if (request !== state.insightRequest || state.view !== "insights") return;
    const root = $("#insightKpis");
    if (root) root.innerHTML = `<div class="insight-error">${insightEmpty("洞察读取失败", error.message)}</div>`;
    toast(`读取训练洞察失败：${error.message}`, "error");
  }
}

function resetDraftUI() {
  state.draft = null;
  state.roi = null;
  state.roiDraft = null;
  state.batch = null;
  state.batchRoiDraft = null;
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
}

async function cancelDraft() {
  const draft = state.draft;
  if (draft) {
    try { await api(`/api/drafts/${draft.id}/cancel`, { method: "POST", body: {} }); } catch (_) { /* ignore */ }
  }
  resetDraftUI();
  showView("dashboard");
}

async function cancelBatch() {
  const batch = state.batch;
  if (batch) {
    for (const item of batch.items) {
      if (item.status === "done") continue;
      try { await api(`/api/drafts/${item.draft.id}/cancel`, { method: "POST", body: {} }); } catch (_) { /* ignore */ }
    }
  }
  resetDraftUI();
  showView("dashboard");
}

function fileDate(file) {
  const modified = new Date(file.lastModified || Date.now());
  return new Date(modified - modified.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

function fileSizeText(bytes) {
  return `${(Number(bytes || 0) / 1024 / 1024).toFixed(1)} MB`;
}

function uploadVideo(file, progressLabel = "") {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `/api/upload?name=${encodeURIComponent(file.name)}`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable) {
        const percent = Math.round((event.loaded / event.total) * 100);
        $("#uploadBar").style.width = `${percent}%`;
        $("#uploadPercent").textContent = `${percent}%`;
        $("#uploadFileMeta").textContent = `${progressLabel || "正在导入视频…"} · ${(event.loaded / 1024 / 1024).toFixed(1)} / ${(event.total / 1024 / 1024).toFixed(1)} MB`;
      }
    };
    xhr.onload = () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText); } catch (_) { /* ignore */ }
      if (xhr.status >= 200 && xhr.status < 300 && data && data.ok) resolve(data);
      else reject(new Error((data && data.error) || `上传失败（${xhr.status}）`));
    };
    xhr.onerror = () => reject(new Error("视频上传失败，请确认本地工作台仍在运行。"));
    xhr.onabort = () => reject(new Error("上传已取消。"));
    xhr.send(file);
  });
}

async function openSingleSetup(data, file) {
  state.draft = data;
  state.roi = null;
  state.roiDraft = null;
  $("#uploadProgress").classList.add("hidden");
  $("#uploadSection").classList.add("hidden");
  $("#batchPanel").classList.add("hidden");
  $("#setupPanel").classList.remove("hidden");
  $("#trainingDate").value = fileDate(file);
  $("#sceneSelect").value = "";
  $("#strokeSelect").value = "auto";
  $("#handSelect").value = "auto";
  $("#startSec").value = "";
  $("#endSec").value = "";
  $("#maxSwings").value = "24";
  $("#roiLabel").textContent = "未框选 · 分析全画面";
  $("#roiHint").classList.remove("hidden");
  const img = $("#framePreview");
  img.onload = () => {
    const canvas = $("#roiCanvas");
    canvas.width = img.naturalWidth;
    canvas.height = img.naturalHeight;
    drawRoi();
  };
  img.src = `${data.frame_url}?t=${Date.now()}`;
  $("#setupPanel").scrollIntoView({ behavior: "smooth", block: "start" });
}

async function handleFile(file) {
  if (!file) return;
  if (!/\.(mp4|mov|avi|mkv|m4v|webm)$/i.test(file.name)) {
    toast("请选择 MP4、MOV、AVI、MKV、M4V 或 WEBM 视频。", "error");
    return;
  }
  resetDraftUI();
  $("#dropzone").classList.add("hidden");
  $("#uploadProgress").classList.remove("hidden");
  $("#uploadFileName").textContent = file.name;
  $("#uploadFileMeta").textContent = `准备导入 · ${(file.size / 1024 / 1024).toFixed(1)} MB`;
  $("#uploadPercent").textContent = "0%";
  $("#uploadBar").style.width = "0%";
  try {
    const data = await uploadVideo(file);
    await openSingleSetup(data, file);
  } catch (error) {
    resetDraftUI();
    toast(error.message, "error");
  }
}

async function handleFiles(fileList) {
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
  $("#dropzone").classList.add("hidden");
  $("#uploadProgress").classList.remove("hidden");
  const items = [];
  const failures = [];
  for (let index = 0; index < valid.length; index++) {
    const file = valid[index];
    const label = `正在导入 ${index + 1} / ${valid.length} · ${file.name}`;
    $("#uploadFileName").textContent = label;
    $("#uploadFileMeta").textContent = `准备导入 · ${fileSizeText(file.size)}`;
    $("#uploadPercent").textContent = "0%";
    $("#uploadBar").style.width = "0%";
    try {
      const data = await uploadVideo(file, label);
      items.push({
        draft: data, file, name: file.name, size: file.size, date: fileDate(file),
        scene: "", stroke: "auto", hand: "auto", start: 0, end: 0, maxSwings: 24,
        roi: null, status: "pending", sessionId: null, error: null,
      });
    } catch (error) {
      failures.push(`${file.name}：${error.message}`);
    }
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
  state.batch = { items, activeId: items[0].draft.id, running: false, results: [] };
  state.batchRoiDraft = null;
  $("#uploadProgress").classList.add("hidden");
  $("#uploadSection").classList.add("hidden");
  $("#setupPanel").classList.add("hidden");
  $("#batchPanel").classList.remove("hidden");
  renderBatchPanel();
  $("#batchPanel").scrollIntoView({ behavior: "smooth", block: "start" });
  if (failures.length) toast(`已导入 ${items.length} 个视频，${failures.length} 个失败：${failures[0]}`, "error");
}

function batchItem(id) {
  return state.batch ? state.batch.items.find((item) => item.draft.id === id) : null;
}

function optionsHtml(pairs, current) {
  return pairs.map(([value, label]) => `<option value="${esc(value)}" ${value === current ? "selected" : ""}>${esc(label)}</option>`).join("");
}

function updateBatchHint() {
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

function renderBatchList() {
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

function syncBatchActiveFields() {
  const batch = state.batch;
  if (!batch) return;
  const item = batchItem(batch.activeId);
  if (!item) return;
  if ($("#batchHandSelect")) item.hand = $("#batchHandSelect").value;
  if ($("#batchStartSec")) item.start = Number($("#batchStartSec").value || 0);
  if ($("#batchEndSec")) item.end = Number($("#batchEndSec").value || 0);
  if ($("#batchMaxSwings")) item.maxSwings = Math.max(1, Math.min(60, Number($("#batchMaxSwings").value || 24)));
}

function renderBatchSide() {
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
  img.onload = () => {
    const canvas = $("#batchRoiCanvas");
    canvas.width = img.naturalWidth;
    canvas.height = img.naturalHeight;
    drawBatchRoi();
  };
  img.src = `${item.draft.frame_url}?t=${Date.now()}`;
}

function renderBatchPanel() {
  if (!state.batch) return;
  renderBatchList();
  renderBatchSide();
}

function switchBatchActive(id) {
  if (!state.batch || state.batch.activeId === id || !batchItem(id)) return;
  syncBatchActiveFields();
  state.batch.activeId = id;
  state.batchRoiDraft = null;
  renderBatchList();
  renderBatchSide();
}

async function removeBatchItem(id) {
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

function applyBatchTags() {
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

function paintRoiCanvas(canvas, hint, draft, roi) {
  if (!canvas || !canvas.width) return;
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  const value = draft || roi;
  if (!value) {
    if (hint) hint.classList.remove("hidden");
    return;
  }
  if (hint) hint.classList.add("hidden");
  const [left, top, right, bottom] = Array.isArray(value) ? value : [value.x1, value.y1, value.x2, value.y2];
  const x1 = Math.min(left, right) * w;
  const y1 = Math.min(top, bottom) * h;
  const x2 = Math.max(left, right) * w;
  const y2 = Math.max(top, bottom) * h;
  ctx.fillStyle = "rgba(3, 12, 9, .58)";
  ctx.fillRect(0, 0, w, y1);
  ctx.fillRect(0, y2, w, h - y2);
  ctx.fillRect(0, y1, x1, y2 - y1);
  ctx.fillRect(x2, y1, w - x2, y2 - y1);
  ctx.strokeStyle = "#d7ff64";
  ctx.lineWidth = Math.max(2, w / 360);
  ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
  const handle = Math.max(5, w / 150);
  ctx.fillStyle = "#d7ff64";
  [[x1, y1], [x2, y1], [x1, y2], [x2, y2]].forEach(([x, y]) => ctx.fillRect(x - handle / 2, y - handle / 2, handle, handle));
}

function drawBatchRoi() {
  const item = state.batch ? batchItem(state.batch.activeId) : null;
  paintRoiCanvas($("#batchRoiCanvas"), $("#batchRoiHint"), state.batchRoiDraft, item ? item.roi : null);
}

function bindBatchRoiEvents() {
  const canvas = $("#batchRoiCanvas");
  if (!canvas) return;
  const point = (event) => {
    const rect = canvas.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)),
      y: Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height)),
    };
  };
  canvas.addEventListener("pointerdown", (event) => {
    if (!state.batch) return;
    const p = point(event);
    state.batchRoiDraft = { x1: p.x, y1: p.y, x2: p.x, y2: p.y };
    canvas.setPointerCapture(event.pointerId);
    drawBatchRoi();
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!state.batchRoiDraft) return;
    const p = point(event);
    state.batchRoiDraft.x2 = p.x;
    state.batchRoiDraft.y2 = p.y;
    drawBatchRoi();
  });
  const finish = (event) => {
    if (!state.batchRoiDraft || !state.batch) return;
    const draft = state.batchRoiDraft;
    state.batchRoiDraft = null;
    const x1 = Math.min(draft.x1, draft.x2);
    const y1 = Math.min(draft.y1, draft.y2);
    const x2 = Math.max(draft.x1, draft.x2);
    const y2 = Math.max(draft.y1, draft.y2);
    const item = batchItem(state.batch.activeId);
    if (item) {
      if (x2 - x1 >= 0.03 && y2 - y1 >= 0.03) {
        item.roi = [Number(x1.toFixed(4)), Number(y1.toFixed(4)), Number(x2.toFixed(4)), Number(y2.toFixed(4))];
        $("#batchRoiLabel").textContent = "已框选 · 只分析框内区域";
      } else {
        item.roi = null;
        $("#batchRoiLabel").textContent = "未框选 · 分析全画面";
      }
    }
    try { canvas.releasePointerCapture(event.pointerId); } catch (_) { /* ignore */ }
    drawBatchRoi();
  };
  canvas.addEventListener("pointerup", finish);
  canvas.addEventListener("pointercancel", finish);
}

function clearBatchRoi() {
  if (!state.batch) return;
  const item = batchItem(state.batch.activeId);
  if (item) item.roi = null;
  state.batchRoiDraft = null;
  $("#batchRoiLabel").textContent = "未框选 · 分析全画面";
  drawBatchRoi();
}

function renderBatchRunStrip() {
  const batch = state.batch;
  const root = $("#batchRunStrip");
  if (!batch || !root) return;
  const labels = { pending: "等待", running: "分析中", done: "已完成", failed: "失败" };
  root.innerHTML = batch.items.map((item, index) => `<span class="batch-run-pill status-${esc(item.status)}"><i></i>${index + 1}. ${esc(item.name)} · ${labels[item.status] || "等待"}</span>`).join("");
}

function waitJobCompletion(jobId) {
  return new Promise((resolve, reject) => {
    let errors = 0;
    const tick = async () => {
      try {
        const data = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
        errors = 0;
        updateLive(data.live || {});
        if (data.status === "done") {
          updatePipeline("done");
          $("#liveBar").style.width = "100%";
          resolve(data);
          return;
        }
        if (data.status === "error") {
          reject(new Error(data.error || "分析失败，请查看日志后重试。"));
          return;
        }
        setTimeout(tick, 500);
      } catch (error) {
        errors += 1;
        if (errors >= 5) reject(new Error(`无法读取分析进度：${error.message}`));
        else setTimeout(tick, 1200);
      }
    };
    tick();
  });
}

async function startBatch() {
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
      const started = await api(`/api/drafts/${item.draft.id}/start`, { method: "POST", body });
      state.jobId = started.job_id;
      const result = await waitJobCompletion(started.job_id);
      item.sessionId = result.session_id || started.session_id;
      item.status = "done";
    } catch (error) {
      item.status = "failed";
      item.error = error.message || "分析失败";
    }
    batch.results.push(item);
    renderBatchRunStrip();
    await loadSessions();
  }
  batch.running = false;
  await loadSessions();
  $("#analysisPanel").classList.add("hidden");
  $("#batchRunStrip").classList.add("hidden");
  renderBatchResults();
  $("#batchResultPanel").classList.remove("hidden");
  $("#batchResultPanel").scrollIntoView({ behavior: "smooth", block: "start" });
  $("#uploadSection").classList.remove("hidden");
  $("#dropzone").classList.remove("hidden");
}

function renderBatchResults() {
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
        <button class="primary-btn" type="button" data-open-session="${esc(item.sessionId)}">查看复盘 →</button>
      </article>`;
    }
    return `<article class="batch-result-item failed">
      <span class="batch-result-num">${String(index + 1).padStart(2, "0")}</span>
      <div><h4>${esc(item.name)}</h4><p>${esc(item.error || "分析没有完成")}</p></div>
      <span class="pill">未完成</span>
    </article>`;
  }).join("");
}

function dismissBatchResult() {
  resetDraftUI();
  $("#uploadSection").classList.remove("hidden");
  $("#dropzone").classList.remove("hidden");
}

function drawRoi() {
  paintRoiCanvas($("#roiCanvas"), $("#roiHint"), state.roiDraft, state.roi);
}

function bindRoiEvents() {
  const canvas = $("#roiCanvas");
  if (!canvas) return;
  const point = (event) => {
    const rect = canvas.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)),
      y: Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height)),
    };
  };
  canvas.addEventListener("pointerdown", (event) => {
    if (!state.draft) return;
    const p = point(event);
    state.roiDraft = { x1: p.x, y1: p.y, x2: p.x, y2: p.y };
    canvas.setPointerCapture(event.pointerId);
    drawRoi();
  });
  canvas.addEventListener("pointermove", (event) => {
    if (!state.roiDraft) return;
    const p = point(event);
    state.roiDraft.x2 = p.x;
    state.roiDraft.y2 = p.y;
    drawRoi();
  });
  const finish = (event) => {
    if (!state.roiDraft) return;
    const draft = state.roiDraft;
    state.roiDraft = null;
    const x1 = Math.min(draft.x1, draft.x2);
    const y1 = Math.min(draft.y1, draft.y2);
    const x2 = Math.max(draft.x1, draft.x2);
    const y2 = Math.max(draft.y1, draft.y2);
    if (x2 - x1 >= 0.03 && y2 - y1 >= 0.03) {
      state.roi = [Number(x1.toFixed(4)), Number(y1.toFixed(4)), Number(x2.toFixed(4)), Number(y2.toFixed(4))];
      $("#roiLabel").textContent = "已框选 · 只分析框内区域";
    } else {
      state.roi = null;
      $("#roiLabel").textContent = "未框选 · 分析全画面";
    }
    try { canvas.releasePointerCapture(event.pointerId); } catch (_) { /* ignore */ }
    drawRoi();
  };
  canvas.addEventListener("pointerup", finish);
  canvas.addEventListener("pointercancel", finish);
}

function clearRoi() {
  state.roi = null;
  state.roiDraft = null;
  $("#roiLabel").textContent = "未框选 · 分析全画面";
  drawRoi();
}

function resetLiveUI() {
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
  img.onerror = () => { /* keep the last visible frame or placeholder */ };
}

async function startAnalysis() {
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

function updatePipeline(stage) {
  const current = STEP_BY_STAGE[stage] ?? 0;
  $$("#pipeline li").forEach((item, index) => {
    item.classList.toggle("active", index === current && stage !== "done");
    item.classList.toggle("done", index < current || stage === "done");
  });
}

function updateLive(live) {
  if (!live) return;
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
  if (["scan", "detect", "detail", "metrics", "report"].includes(stage)) {
    const img = $("#liveImage");
    const next = `/api/jobs/${encodeURIComponent(state.jobId)}/live.jpg?t=${Date.now()}`;
    const probe = new Image();
    probe.onload = () => { img.src = next; $("#livePlaceholder").classList.add("hidden"); };
    probe.src = next;
  }
}

async function pollJob(jobId) {
  if (state.jobId !== jobId) return;
  try {
    const data = await api(`/api/jobs/${encodeURIComponent(jobId)}`);
    state.jobErrors = 0;
    updateLive(data.live || {});
    if (data.status === "done") {
      updatePipeline("done");
      $("#liveBar").style.width = "100%";
      toast("分析完成，正在打开你的复盘报告。");
      await loadSessions();
      resetDraftUI();
      await openDetail(jobId);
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

function fileUrl(sessionId, relative) {
  return `/api/sessions/${encodeURIComponent(sessionId)}/file/${String(relative).split("/").map(encodeURIComponent).join("/")}`;
}

function renderIssue(issue, coaching, hasVideo) {
  const severity = issue.severity || "low";
  const jumps = (issue.swings || []).map((id) => {
    const swing = (coaching.swings || []).find((item) => item.id === id);
    if (!swing) return "";
    const time = Number(swing.time_s || 0).toFixed(1);
    return `<button type="button" data-seek="${time}" ${hasVideo ? "" : "disabled"}>第 ${esc(id)} 球 · ${time}s</button>`;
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
  const contactPct = Math.max(0, Math.min(100, (0 - range[0]) / span * 100));
  const statusLabel = { good: "顺序较顺", watch: "建议关注", info: "观察提示" }[pc.status] || "代理指标";
  const segments = Array.isArray(pc.segments) ? pc.segments : [];
  const lanes = segments.map((seg, index) => {
    const peakTime = seg.peak_time_s === null || seg.peak_time_s === undefined ? null : Number(seg.peak_time_s);
    const pct = peakTime === null || Number.isNaN(peakTime) ? 0 : Math.max(0, Math.min(100, (peakTime - range[0]) / span * 100));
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
    <div class="pc-axis"><span>${Math.round(range[0] * 1000)} ms</span><span>估计触球 0 ms</span><span>+${Math.round(range[1] * 1000)} ms</span></div>
    <div class="pc-lanes">${lanes || '<div class="session-empty">没有可展示的环节峰值。</div>'}</div>
    <div class="pc-cue"><b>动作提示</b><span>${esc(pc.cue || "")}</span></div>
    <p class="pc-disclaimer">${esc(pc.note || "")}</p>`;
}

function renderDetail() {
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

  $("#dimensionsGrid").innerHTML = (c.dimensions || []).map((dim) => `<div class="dimension-card ${esc(dim.status)}">
    <div class="dimension-top"><span>${esc(dim.label)}</span><b>${esc(STATUS_LABELS[dim.status] || dim.status)}</b></div>
    <div class="dimension-value">${esc(dim.value ?? "—")}<small>${esc(dim.unit || "")}</small></div>
    <p>${esc(dim.evidence)}</p><span class="dim-target">${esc(dim.target)}</span>
  </div>`).join("");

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
    return `<article class="swing-card">
      <div class="swing-card-head"><h4>第 ${esc(swing.id)} 球 · ${time.toFixed(1)}s</h4><span>${esc(info.label || swing.guess || "待确认")} · 姿态质量 ${fmtNum(swing.pose_quality, 2)}</span></div>
      <img class="swing-seek" data-seek="${time.toFixed(2)}" src="${fileUrl(id, strip)}" alt="第 ${esc(swing.id)} 球动作分解">
      <div class="swing-metrics"><span>肘角 ${esc(metrics.elbow_angle_contact ?? "—")}°</span><span>持拍侧膝角 ${esc(metrics.knee_min_hitting_side ?? "—")}°</span><span>髋肩分离 ${esc(metrics.hip_shoulder_separation_max ?? "—")}°</span><span>击球伸展 ${esc(metrics.contact_side_reach ?? "—")}</span><span>随挥高度 ${esc(metrics.finish_height ?? "—")}</span>${chain ? `<span class="swing-power-chip">发力峰值 ${esc(chain.order_label || "")}</span>` : ""}</div>
    </article>`;
  }).join("") : '<div class="session-empty">本次没有生成动作分解图。请调整拍摄距离、光线或框选范围后重新分析。</div>';

  const timeline = coachingSwings.map((swing) => `<button type="button" data-seek="${Number(swing.time_s || 0).toFixed(1)}">${esc(swing.id)} · ${Number(swing.time_s || 0).toFixed(1)}s</button>`).join("");
  $("#swingTimeline").innerHTML = timeline;
  $("#detailDisclaimer").textContent = c.disclaimer || "";

  const video = $("#detailVideo");
  const empty = $("#videoEmpty");
  if (data.has_video && data.video_url) {
    video.classList.remove("hidden");
    empty.classList.add("hidden");
    initPlayback(data);
    $("#videoHint").textContent = state.tracking && (state.tracking.samples || []).length
      ? "拖动进度条或点击下方时间点，查看每一球的骨骼与动作。"
      : "这条记录没有全片骨骼数据；仍可播放原视频并查看动作分解图。";
    $("#trackingHint").textContent = state.tracking && (state.tracking.samples || []).length ? `骨骼样本 ${state.tracking.samples.length} 帧` : "仅原片回放";
  } else {
    video.pause();
    video.removeAttribute("src");
    video.load();
    $("#repairBar").hidden = true;
    video.classList.add("hidden");
    empty.classList.remove("hidden");
    empty.innerHTML = data.legacy
      ? "这条旧记录没有保存原视频和全片骨骼数据。<br>重新分析一次即可查看骨骼回放。"
      : "这条记录没有可播放的原视频。仍可查看动作分解图和建议。";
    $("#videoHint").textContent = "动作分解图仍可查看；新记录会保存原片和全片骨骼回放。";
    $("#trackingHint").textContent = "";
  }
  setupVideoOverlay();
  loadCourt(data);
  renderCloudEnhancements(data);
  renderDeepCoach(data, { syncProfile: true });
}

function nearestSample(samples, time) {
  if (!samples || !samples.length) return null;
  let low = 0;
  let high = samples.length - 1;
  while (low < high) {
    const mid = (low + high) >> 1;
    if (samples[mid].t < time) low = mid + 1;
    else high = mid;
  }
  if (low > 0 && Math.abs(samples[low - 1].t - time) < Math.abs(samples[low].t - time)) low -= 1;
  return samples[low];
}

function drawOverlay() {
  const video = $("#detailVideo");
  const canvas = $("#detailCanvas");
  if (!video || !canvas) return;
  const ctx = canvas.getContext("2d");
  const width = video.videoWidth;
  const height = video.videoHeight;
  if (!width || !height) {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    return;
  }
  if (canvas.width !== width || canvas.height !== height) {
    canvas.width = width;
    canvas.height = height;
  }
  ctx.clearRect(0, 0, width, height);
  drawCourt(ctx, width, height, video.currentTime);
  if (!$("#showSkeleton").checked) return;
  const samples = (state.tracking && state.tracking.samples) || [];
  const sample = nearestSample(samples, video.currentTime);
  if (!sample || Math.abs(sample.t-video.currentTime)>.12 || !sample.pose) return;
  const pose = sample.pose;
  const hand = (state.detail && state.detail.coaching && state.detail.coaching.racket_hand) || "right";
  const dominant = hand === "left" ? [11, 13, 15] : [12, 14, 16];
  ctx.lineCap = "round";
  ctx.lineWidth = Math.max(2, width / 330);
  BONES.forEach(([a, b]) => {
    if (pose[a][2] < 0.3 || pose[b][2] < 0.3) return;
    const active = dominant.includes(a) && dominant.includes(b);
    ctx.strokeStyle = active ? "#d7ff64" : "#72e4c1";
    ctx.beginPath();
    ctx.moveTo(pose[a][0] * width, pose[a][1] * height);
    ctx.lineTo(pose[b][0] * width, pose[b][1] * height);
    ctx.stroke();
  });
  pose.forEach((point) => {
    if (point[2] < 0.3) return;
    ctx.fillStyle = "#ffffff";
    ctx.beginPath();
    ctx.arc(point[0] * width, point[1] * height, Math.max(3, width / 180), 0, Math.PI * 2);
    ctx.fill();
  });
}

function setupVideoOverlay() {
  const video = $("#detailVideo");
  if (!video) return;
  if (state.overlayRaf) {
    cancelAnimationFrame(state.overlayRaf);
    state.overlayRaf = null;
  }
  const loop = () => {
    drawOverlay();
    if (!video.paused && !video.ended) state.overlayRaf = requestAnimationFrame(loop);
  };
  video.onplay = () => { if (state.overlayRaf) cancelAnimationFrame(state.overlayRaf); loop(); };
  video.onpause = () => { if (state.overlayRaf) cancelAnimationFrame(state.overlayRaf); state.overlayRaf = null; drawOverlay(); };
  video.onseeked = drawOverlay;
  video.ontimeupdate = drawOverlay;
  video.onloadedmetadata = drawOverlay;
  $("#showSkeleton").onchange = drawOverlay;
  $$(".speed-btn").forEach((button) => {
    button.classList.toggle("active", Number(button.dataset.speed) === video.playbackRate);
    button.onclick = () => {
      video.playbackRate = Number(button.dataset.speed);
      $$(".speed-btn").forEach((item) => item.classList.toggle("active", item === button));
    };
  });
  drawOverlay();
}

function seekTo(seconds) {
  const video = $("#detailVideo");
  if (!video || !state.detail || !state.detail.has_video) return;
  video.currentTime = Math.max(0, Number(seconds) || 0);
  video.play().catch(() => {});
  video.scrollIntoView({ behavior: "smooth", block: "center" });
}

async function openDetail(sessionId) {
  $("#saveEdit").disabled = true;
  clearCloudPoll();
  if (state.view !== "detail") state.detailBack = state.view === "insights" ? "insights" : "history";
  state.currentSessionId = sessionId;
  state.detail = null;
  state.tracking = null;
  state.gptPrompt = "";
  const gptImportText = $("#gptImportText");
  if (gptImportText) gptImportText.value = "";
  const gptImportStatus = $("#gptImportStatus");
  if (gptImportStatus) gptImportStatus.textContent = "";
  showView("detail");
  $("#detailTitle").textContent = "正在读取训练记录…";
  $("#detailSummary").textContent = "请稍候…";
  try {
    const data = await api(`/api/sessions/${encodeURIComponent(sessionId)}`);
    if (state.currentSessionId !== sessionId) return;
    if (data.tracking_url) {
      try {
        const tracking = await api(data.tracking_url);
        if (state.currentSessionId !== sessionId) return;
        state.tracking = tracking;
      } catch (_) { if (state.currentSessionId === sessionId) state.tracking = null; }
    }
    if (state.currentSessionId !== sessionId) return;
    $("#saveEdit").disabled = false;
    state.detail = data;
    renderDetail();
  } catch (error) {
    toast(`读取记录失败：${error.message}`, "error");
    showView("history");
  }
}

async function copyBrief() {
  const text = state.detail && state.detail.coaching && state.detail.coaching.ai_brief;
  if (!text) { toast("还没有可复制的摘要。", "error"); return; }
  try {
    await navigator.clipboard.writeText(text);
    toast("AI 复盘摘要已复制，可直接发给 AI 教练。");
  } catch (_) {
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    document.execCommand("copy");
    area.remove();
    toast("AI 复盘摘要已复制。");
  }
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

function clearCloudPoll() {
  if (state.cloudTimer) clearTimeout(state.cloudTimer);
  state.cloudTimer = null;
}

function renderCloudJob(data) {
  if (!data || !$("#cloudJobPanel")) return;
  const cloud = data.cloud || {};
  const status = cloud.status || "not_sent";
  const configured = Boolean(cloud.configured);
  const stage = CLOUD_STAGE_LABELS[cloud.stage] || cloud.stage || "";
  const pill = $("#cloudStatusPill");
  pill.textContent = CLOUD_STATUS_LABELS[status] || status;
  pill.className = `pill cloud-status status-${status}`;
  const texts = {
    not_sent: configured ? "把这一场发送到云端 GPU 队列，Worker 会重算姿态、生成跑动指标，并在配置了接口时生成 AI 教练复盘。" : "还没有配置云端队列目录。先到设置页选择 Google Drive 同步目录下的 TennisCoach 文件夹。",
    queued: "任务已经写入云端队列，等待 Colab 或 GPU 服务器上的 Worker 领取。",
    working: `云端处理中${stage ? ` · ${stage}` : ""}${cloud.progress ? ` · ${Math.round(cloud.progress * 100)}%` : ""}`,
    done: "云端结果已经生成，点击「导入云端结果」把跑动指标和 AI 复盘合并到本地记录。",
    failed: `云端处理失败：${cloud.error || "请查看云端 Worker 日志后重试。"}`,
    imported: "云端增强结果已导入本地。需要重新计算时可以再次发送，云端副本会在导入成功后清理。",
  };
  $("#cloudJobText").textContent = texts[status] || texts.not_sent;
  const busy = status === "queued" || status === "working";
  const send = $("#sendCloudBtn");
  const importBtn = $("#importCloudBtn");
  const retry = $("#retryCloudBtn");
  const configure = $("#configureCloudBtn");
  send.classList.toggle("hidden", busy || status === "done");
  send.disabled = !configured || !data.has_video;
  if (configure) configure.classList.toggle("hidden", configured);
  importBtn.classList.toggle("hidden", status !== "done");
  retry.classList.toggle("hidden", status !== "failed");
  const notes = [];
  if (cloud.job_id) notes.push(`任务 ${cloud.job_id}`);
  if (!data.has_video) notes.push("这条记录没有原视频，无法发送云端。");
  else if (!configured) notes.push("本地分析不受影响。");
  if (cloud.created_at) notes.push(`创建于 ${String(cloud.created_at).replace("T", " ")}`);
  if (status === "done" && cloud.ai_coach === false && cloud.error) notes.push(`AI 教练未生成：${cloud.error}`);
  if (status === "done" && cloud.footwork === false) notes.push("云端结果未包含跑动指标，通常是因为发送前还没有标定球场四角。");
  $("#cloudJobNote").textContent = notes.join(" · ");
}

function renderCloudCoach(coach) {
  const section = $("#cloudCoachSection");
  if (!section) return;
  if (!coach || !coach.available) {
    section.classList.add("hidden");
    return;
  }
  section.classList.remove("hidden");
  const confidence = { low: "置信度低", medium: "置信度中", high: "置信度高" }[coach.confidence] || "置信度低";
  $("#cloudCoachConfidence").textContent = `${coach.model || "云端模型"} · ${confidence}`;
  const strengths = (coach.strengths || []).map((item) => `<span class="strength-chip">✓ ${esc(item)}</span>`).join("");
  const priorities = (coach.priorities || []).map((item, index) => `<article class="cloud-coach-priority">
    <span class="plan-num">${String(index + 1).padStart(2, "0")}</span>
    <div><h4>${esc(item.title)}</h4>${item.evidence ? `<p class="issue-evidence">${esc(item.evidence)}</p>` : ""}${item.why ? `<p>${esc(item.why)}</p>` : ""}${item.drill ? `<div class="issue-drill"><b>怎么练</b><p>${esc(item.drill)}</p>${item.cue ? `<em class="issue-cue">动作提示：${esc(item.cue)}</em>` : ""}</div>` : ""}</div>
  </article>`).join("");
  const plan = (coach.training_plan || []).map((item, index) => `<div class="plan-card"><span class="plan-num">${String(index + 1).padStart(2, "0")}</span><div><h4>${esc(item.title)}</h4><p>${esc(item.detail)}</p><small>${esc(item.dose || "")}</small></div></div>`).join("");
  const checks = (coach.checkpoints || []).map((item) => `<li>${esc(item)}</li>`).join("");
  $("#cloudCoachBody").innerHTML = `<p class="cloud-coach-summary">${esc(coach.summary || "")}</p>
    ${strengths ? `<div class="summary-strengths">${strengths}</div>` : ""}
    ${priorities ? `<div class="cloud-coach-priorities">${priorities}</div>` : ""}
    ${plan ? `<h4 class="cloud-subhead">建议训练</h4><div class="training-plan">${plan}</div>` : ""}
    ${checks ? `<h4 class="cloud-subhead">下次复测</h4><ul class="cloud-checkpoints">${checks}</ul>` : ""}
    <p class="cloud-coach-disclaimer">${esc(coach.disclaimer || "")}</p>`;
}

function renderFootwork(footwork) {
  const section = $("#footworkSection");
  if (!section) return;
  if (!footwork) {
    section.classList.add("hidden");
    return;
  }
  section.classList.remove("hidden");
  const cards = $("#footworkCards");
  const heat = $("#footworkHeatmap");
  const note = $("#footworkNote");
  if (!footwork.available) {
    cards.innerHTML = `<div class="session-empty">${esc(footwork.reason || "跑动数据不可用。")}</div>`;
    heat.innerHTML = "";
    note.textContent = "";
    return;
  }
  const returnText = footwork.center_return_time_s === null || footwork.center_return_time_s === undefined ? "—" : Number(footwork.center_return_time_s).toFixed(2);
  const metrics = [
    ["跑动距离", fmtNum(footwork.distance_m, 1), "米", "仅累加连续有效的脚踝投影轨迹"],
    ["移动均速", fmtNum(footwork.average_speed_kmh, 1), "km/h", `移动时间 ${fmtNum(footwork.moving_time_s, 1)} 秒`],
    ["峰值估算", fmtNum(footwork.peak_speed_kmh, 1), "km/h", "移动段最高平滑速度，受遮挡与步伐幅度影响"],
    ["回中时间", returnText, "秒", "击球后回到中线附近的时间估算"],
    ["姿态覆盖", fmtNum(Number(footwork.coverage || 0) * 100, 0), "%", `${footwork.valid_samples || 0} / ${footwork.total_samples || 0} 个样本`],
  ];
  cards.innerHTML = metrics.map((item, index) => `<article class="footwork-card" style="--i:${index}">
    <span>${esc(item[0])}</span><b>${esc(item[1])}<small>${esc(item[2])}</small></b><p>${esc(item[3])}</p>
  </article>`).join("");
  const labels = ["底线后", "后场", "中场", "前场"];
  const rows = Array.isArray(footwork.heatmap) ? footwork.heatmap : [];
  heat.innerHTML = `<div class="heat-head"><span></span><span>左</span><span>中</span><span>右</span></div>` + labels.map((label, rowIndex) => {
    const row = Array.isArray(rows[rowIndex]) ? rows[rowIndex] : [0, 0, 0];
    return `<div class="heat-row"><span class="heat-row-label">${esc(label)}</span>${row.map((value) => `<span class="heat-cell" style="--heat:${Math.max(0, Math.min(100, Number(value) || 0))}" title="${fmtNum(value, 0)}%">${Number(value) >= 8 ? `${fmtNum(value, 0)}%` : ""}</span>`).join("")}</div>`;
  }).join("");
  note.textContent = footwork.note || "";
}

function renderCloudEnhancements(data) {
  renderCloudJob(data);
  renderCloudCoach(data.cloud_coach);
  renderFootwork(data.footwork);
  const status = data.cloud && data.cloud.status;
  if ((status === "queued" || status === "working") && data.summary && data.summary.id) {
    scheduleCloudPoll(data.summary.id);
  } else {
    clearCloudPoll();
  }
}

function renderDeepCoach(data, options = {}) {
  const section = $("#deepCoachSection");
  if (!section) return;
  const pack = data && data.gpt_pack ? data.gpt_pack : null;
  const review = data && data.gpt_review && data.gpt_review.available ? data.gpt_review : null;
  const profile = (data && data.coach_profile) || {};
  const hasVideo = Boolean(data && data.has_video);
  const buildBtn = $("#buildGptPackBtn");
  const downloadBtn = $("#downloadGptPackBtn");
  const copyBtn = $("#copyGptPromptBtn");
  const packStatus = $("#gptPackStatus");
  const pill = $("#deepCoachPill");
  const notes = $("#coachProfileNotes");
  const profileStatus = $("#coachProfileStatus");

  if (buildBtn) buildBtn.disabled = !hasVideo || Boolean(buildBtn.dataset.busy);
  if (packStatus) {
    if (pack) {
      const generated = String(pack.generated_at || "").replace("T", " ");
      const parts = [];
      if (pack.clip_count) parts.push(`已选 ${pack.clip_count} 个关键球`);
      if (pack.total_swings) parts.push(`共 ${pack.total_swings} 个候选`);
      if (pack.zip_bytes) parts.push(`${(Number(pack.zip_bytes) / 1024 / 1024).toFixed(1)} MB`);
      if (generated) parts.push(`生成于 ${generated}`);
      packStatus.textContent = parts.join(" · ") || "GPT 分析包已生成。";
    } else if (!hasVideo) {
      packStatus.textContent = "这条记录没有保存原视频，无法生成 GPT 分析包。重新分析并保留原片后即可使用。";
    } else {
      packStatus.textContent = "还没有生成分析包。点击后会剪辑关键球，并生成原速、0.5× 慢动作视频和 GPT 所需数据。";
    }
  }
  if (downloadBtn) {
    if (pack && pack.zip_url) {
      downloadBtn.href = pack.zip_url;
      downloadBtn.classList.remove("hidden");
    } else {
      downloadBtn.classList.add("hidden");
      downloadBtn.removeAttribute("href");
    }
  }
  if (copyBtn) copyBtn.classList.toggle("hidden", !(pack && pack.prompt_url));
  if (pill) {
    pill.textContent = review ? "已导入 GPT 复盘" : pack ? "分析包已生成" : "本地测量 + 视频精选";
  }
  if (options.syncProfile) {
    if (notes) notes.value = profile.notes || "";
    if (profileStatus) {
      profileStatus.textContent = profile.updated_at
        ? `档案更新于 ${String(profile.updated_at).replace("T", " ")}`
        : "尚未填写个人技术档案";
    }
  }
  renderGptReview(review);
}

function renderGptReview(review) {
  const panel = $("#gptReviewPanel");
  if (!panel) return;
  if (!review || !review.available) {
    panel.classList.add("hidden");
    panel.innerHTML = "";
    return;
  }
  const detail = state.detail || {};
  const hasVideo = Boolean(detail.has_video);
  const toFiniteNumber = (value) => {
    if (value === null || value === undefined || value === "") return null;
    const number = Number(value);
    return Number.isFinite(number) ? number : null;
  };
  const swingTimes = new Map();
  [...(detail.coaching && detail.coaching.swings ? detail.coaching.swings : []),
   ...(detail.analysis && detail.analysis.swings ? detail.analysis.swings : [])].forEach((swing) => {
    const id = toFiniteNumber(swing && swing.id);
    const time = toFiniteNumber(swing && swing.time_s);
    if (id !== null && time !== null && !swingTimes.has(id)) swingTimes.set(id, time);
  });
  const seekButton = (time, label) => {
    const value = toFiniteNumber(time);
    if (value === null) return "";
    return `<button type="button" class="gpt-seek-btn" data-seek="${value.toFixed(2)}" ${hasVideo ? "" : "disabled"}>${esc(label)}</button>`;
  };

  const confidenceMap = { low: "置信度低", medium: "置信度中", high: "置信度高" };
  const confidence = confidenceMap[review.confidence] || "置信度低";
  const numericScore = typeof review.overall_score === "number" && Number.isFinite(review.overall_score)
    ? review.overall_score
    : null;
  const scoreText = numericScore === null ? "—" : `${numericScore.toFixed(numericScore % 1 ? 1 : 0)}`;
  const strengths = (review.strengths || []).map((item) => `<span class="gpt-chip good">✓ ${esc(item)}</span>`).join("");
  const imported = review.imported_at ? `导入于 ${String(review.imported_at).replace("T", " ")}` : "";

  const statusLabels = { good: "表现较稳", watch: "建议关注", info: "观察提示", unknown: "数据不足" };
  const dims = (review.dimensions || []).map((dim) => {
    if (!dim || typeof dim !== "object") return "";
    const status = ["good", "watch", "info", "unknown"].includes(dim.status) ? dim.status : "unknown";
    const dimScore = typeof dim.score === "number" && Number.isFinite(dim.score)
      ? dim.score.toFixed(dim.score % 1 ? 1 : 0)
      : "—";
    return `<article class="gpt-dim-card ${status}">
      <div class="gpt-dim-head"><span>${esc(dim.name || "未命名维度")}</span><b>${esc(statusLabels[status] || status)}</b></div>
      <div class="gpt-dim-score">${esc(dimScore)}<small>/ 100</small></div>
      ${dim.evidence ? `<p>${esc(dim.evidence)}</p>` : ""}
    </article>`;
  }).join("");

  const severityLabels = { high: "优先", medium: "关注", low: "提示" };
  const priorities = (review.priorities || []).map((item, index) => {
    if (!item || typeof item !== "object") return "";
    const severity = ["high", "medium", "low"].includes(item.severity) ? item.severity : "medium";
    const meta = [];
    (item.ball_ids || []).forEach((rawId) => {
      const ballId = toFiniteNumber(rawId);
      if (ballId === null) return;
      const time = swingTimes.get(ballId);
      meta.push(time === undefined
        ? `<span class="gpt-meta-chip">第 ${esc(ballId)} 球</span>`
        : seekButton(time, `第 ${ballId} 球 · ${time.toFixed(1)}s`));
    });
    (item.timestamps || []).forEach((rawTime) => {
      const time = toFiniteNumber(rawTime);
      if (time !== null) meta.push(seekButton(time, `跳到 ${time.toFixed(1)}s`));
    });
    return `<article class="gpt-priority-card ${severity}">
      <div class="gpt-priority-head">
        <span class="gpt-priority-index">${String(index + 1).padStart(2, "0")}</span>
        <h5>${esc(item.title || "优先纠正项")}</h5>
        <span class="gpt-severity ${severity}">${esc(severityLabels[severity] || severity)}</span>
      </div>
      ${meta.length ? `<div class="gpt-priority-meta">${meta.join("")}</div>` : ""}
      ${item.evidence ? `<p class="gpt-priority-evidence">${esc(item.evidence)}</p>` : ""}
      ${item.why ? `<p><strong>可能原因：</strong>${esc(item.why)}</p>` : ""}
      ${item.drill ? `<div class="gpt-drill"><strong>怎么练</strong><p>${esc(item.drill)}</p>${item.cue ? `<em>动作提示：${esc(item.cue)}</em>` : ""}</div>` : ""}
      ${item.target ? `<p class="gpt-priority-target"><strong>复测看什么：</strong>${esc(item.target)}</p>` : ""}
    </article>`;
  }).join("");

  const swingNotes = (review.swing_notes || []).map((item) => {
    if (!item || typeof item !== "object") return "";
    const ballId = toFiniteNumber(item.ball_id);
    const time = toFiniteNumber(item.time_s);
    const jumpedTime = time !== null ? time : (ballId !== null ? swingTimes.get(ballId) : undefined);
    const title = [];
    if (ballId !== null) title.push(`第 ${ballId} 球`);
    if (jumpedTime !== undefined && jumpedTime !== null) title.push(`${jumpedTime.toFixed(1)}s`);
    const body = [item.observation, item.suggestion].filter(Boolean).map(esc).join(" ");
    if (!title.length && !body) return "";
    return `<div class="gpt-swing-note">
      <div class="gpt-swing-note-head"><b>${esc(title.join(" · ") || "逐球观察")}</b>${jumpedTime !== undefined && jumpedTime !== null ? seekButton(jumpedTime, "跳到这一球") : ""}</div>
      ${body ? `<p>${body}</p>` : ""}
    </div>`;
  }).join("");

  const plan = (review.training_plan || []).map((item, index) => {
    if (!item || typeof item !== "object") return "";
    return `<article class="gpt-plan-card">
      <span class="gpt-plan-num">${String(index + 1).padStart(2, "0")}</span>
      <div><h5>${esc(item.title || "训练项")}</h5>${item.detail ? `<p>${esc(item.detail)}</p>` : ""}${item.dose ? `<small>${esc(item.dose)}</small>` : ""}</div>
    </article>`;
  }).join("");

  const checkpoints = (review.checkpoints || []).map((item) => `<li>${esc(item)}</li>`).join("");
  const limitations = (review.limitations || []).map((item) => `<li>${esc(item)}</li>`).join("");

  panel.innerHTML = `<div class="gpt-review-head">
      <div>
        <span class="kicker">IMPORTED REVIEW</span>
        <h4>GPT 深度复盘</h4>
        <p>${esc(review.model || "GPT 深度复盘")} · ${esc(confidence)}${imported ? ` · ${esc(imported)}` : ""}</p>
      </div>
      <div class="gpt-review-score"><b>${esc(scoreText)}</b><small>AI 综合评分 / 100</small></div>
    </div>
    <p class="gpt-review-summary">${esc(review.summary || "GPT 未填写总体结论。")}</p>
    ${(strengths || imported) ? `<div class="gpt-review-chips">${strengths}${imported ? `<span class="gpt-chip">${esc(imported)}</span>` : ""}</div>` : ""}
    ${dims ? `<section class="gpt-review-block"><h5 class="gpt-review-subhead">维度评分</h5><div class="gpt-dim-grid">${dims}</div></section>` : ""}
    ${priorities ? `<section class="gpt-review-block"><h5 class="gpt-review-subhead">优先纠正项</h5><div class="gpt-priority-list">${priorities}</div></section>` : ""}
    ${swingNotes ? `<section class="gpt-review-block"><h5 class="gpt-review-subhead">逐球观察</h5><div class="gpt-swing-note-list">${swingNotes}</div></section>` : ""}
    ${plan ? `<section class="gpt-review-block"><h5 class="gpt-review-subhead">GPT 训练计划</h5><div class="gpt-plan-grid">${plan}</div></section>` : ""}
    ${checkpoints ? `<section class="gpt-review-block"><h5 class="gpt-review-subhead">下次复测</h5><ul class="gpt-check-list">${checkpoints}</ul></section>` : ""}
    ${limitations ? `<section class="gpt-review-block"><h5 class="gpt-review-subhead">局限与待确认</h5><ul class="gpt-check-list gpt-limit-list">${limitations}</ul></section>` : ""}
    <p class="gpt-review-disclaimer">${esc(review.disclaimer || "")}</p>`;
  panel.classList.remove("hidden");
}

async function writeClipboardText(text) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch (_) {
    const area = document.createElement("textarea");
    area.value = text;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.appendChild(area);
    area.select();
    const copied = document.execCommand("copy");
    area.remove();
    return copied;
  }
}

async function buildGptPack() {
  const id = state.currentSessionId;
  const data = state.detail;
  const button = $("#buildGptPackBtn");
  if (!id || !data || !button) return;
  if (!data.has_video) {
    toast("这条记录没有保存原视频，无法生成 GPT 分析包。", "error");
    return;
  }
  const status = $("#gptPackStatus");
  button.dataset.busy = "1";
  button.disabled = true;
  button.textContent = "正在剪辑关键球…";
  if (status) status.textContent = "正在自动挑选代表球，并生成原速与 0.5× 慢动作视频，请稍候…";
  try {
    const result = await api(`/api/sessions/${encodeURIComponent(id)}/ai-coach/pack`, {
      method: "POST",
      body: { max_clips: 8 },
    });
    if (state.currentSessionId !== id || !state.detail) return;
    state.detail.gpt_pack = result.pack || null;
    state.gptPrompt = result.prompt || "";
    renderDeepCoach(state.detail);
    const pack = result.pack || {};
    const selected = (pack.selected_ball_ids || []).join("、");
    const size = pack.zip_bytes ? `${(Number(pack.zip_bytes) / 1024 / 1024).toFixed(1)} MB` : "";
    const packStatus = $("#gptPackStatus");
    if (packStatus) {
      packStatus.textContent = `分析包已生成：${pack.clip_count || 0} 个关键球${selected ? `（第 ${selected} 球）` : ""}${size ? ` · ${size}` : ""}。现在可以下载并上传给 GPT。`;
    }
    toast("GPT 分析包已生成，可下载后上传给 GPT。");
  } catch (error) {
    if (status) status.textContent = `生成失败：${error.message}`;
    toast(`生成 GPT 分析包失败：${error.message}`, "error");
  } finally {
    delete button.dataset.busy;
    if (state.currentSessionId === id) button.disabled = !(state.detail && state.detail.has_video);
    button.textContent = "生成 GPT 分析包";
  }
}

async function copyGptPrompt() {
  const pack = state.detail && state.detail.gpt_pack;
  const button = $("#copyGptPromptBtn");
  if (!pack || !pack.prompt_url) {
    toast("还没有可复制的 GPT 指令，请先生成分析包。", "error");
    return;
  }
  const oldText = button ? button.textContent : "";
  if (button) {
    button.disabled = true;
    button.textContent = "正在读取指令…";
  }
  try {
    let prompt = state.gptPrompt;
    if (!prompt) {
      const response = await fetch(pack.prompt_url);
      if (!response.ok) throw new Error(`读取 GPT 指令失败（${response.status}）`);
      prompt = (await response.text()).trim();
    }
    if (!prompt) throw new Error("GPT 指令文件为空。");
    state.gptPrompt = prompt;
    const copied = await writeClipboardText(prompt);
    if (!copied) throw new Error("浏览器未允许写入剪贴板，请打开 gpt_prompt.txt 手动复制。");
    toast("GPT 指令已复制，可直接粘贴到对话中。");
  } catch (error) {
    toast(`复制 GPT 指令失败：${error.message}`, "error");
  } finally {
    if (button) {
      button.disabled = false;
      button.textContent = oldText || "复制 GPT 指令";
    }
  }
}

async function loadGptImportFile(file) {
  const status = $("#gptImportStatus");
  const textarea = $("#gptImportText");
  if (!file || !textarea) return;
  if (file.size > 2_000_000) {
    if (status) status.textContent = "文件超过 2 MB。请只选择 GPT 最终返回的 JSON 文件。";
    toast("JSON 文件过大，请只保留最终复盘结果。", "error");
    return;
  }
  try {
    const text = await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("读取文件失败"));
      reader.readAsText(file, "utf-8");
    });
    textarea.value = text;
    if (status) status.textContent = `已载入 ${file.name}（${(file.size / 1024).toFixed(1)} KB），请点击“导入复盘”。`;
  } catch (error) {
    if (status) status.textContent = `读取文件失败：${error.message}`;
    toast(`读取 GPT 复盘文件失败：${error.message}`, "error");
  }
}

async function importGptReview() {
  const id = state.currentSessionId;
  const textarea = $("#gptImportText");
  const status = $("#gptImportStatus");
  const button = $("#importGptReviewBtn");
  if (!id || !state.detail || !textarea || !button) return;
  const text = textarea.value.trim();
  if (!text) {
    if (status) status.textContent = "请先粘贴 GPT 返回的 JSON，或选择 JSON / 文本文件。";
    textarea.focus();
    toast("请先粘贴 GPT 返回的 JSON。", "error");
    return;
  }
  button.disabled = true;
  button.textContent = "正在导入并更新报告…";
  if (status) status.textContent = "正在解析 GPT JSON、写入复盘并更新 HTML 报告…";
  try {
    const result = await api(`/api/sessions/${encodeURIComponent(id)}/ai-coach/import`, {
      method: "POST",
      body: { text },
    });
    if (state.currentSessionId !== id || !state.detail) return;
    state.detail.gpt_review = result.review || null;
    renderDeepCoach(state.detail);
    const importStatus = $("#gptImportStatus");
    if (importStatus) {
      const review = result.review || {};
      const score = typeof review.overall_score === "number" ? ` · AI 评分 ${review.overall_score}` : "";
      importStatus.textContent = `已导入并更新 HTML 报告${score}。`;
    }
    toast("GPT 复盘已导入，页面和 HTML 报告已更新。");
  } catch (error) {
    if (status) status.textContent = `导入失败：${error.message}`;
    toast(`导入 GPT 复盘失败：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = "导入复盘";
  }
}

async function saveCoachProfile() {
  const button = $("#saveCoachProfileBtn");
  const textarea = $("#coachProfileNotes");
  const status = $("#coachProfileStatus");
  if (!button || !textarea) return;
  const oldText = button.textContent;
  button.disabled = true;
  button.textContent = "正在保存…";
  try {
    const result = await api("/api/coach-profile", {
      method: "POST",
      body: { notes: textarea.value.trim() },
    });
    const profile = result.profile || { notes: textarea.value.trim(), updated_at: "" };
    if (state.detail) state.detail.coach_profile = profile;
    if (status) {
      status.textContent = profile.updated_at
        ? `已保存到个人技术档案 · ${String(profile.updated_at).replace("T", " ")}`
        : "已保存到个人技术档案";
    }
    toast("个人技术档案已保存，下次生成分析包会自动带上。");
  } catch (error) {
    if (status) status.textContent = `保存失败：${error.message}`;
    toast(`保存个人技术档案失败：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = oldText;
  }
}

function scheduleCloudPoll(sessionId, delay = 3000) {
  clearCloudPoll();
  state.cloudTimer = setTimeout(async () => {
    if (state.view !== "detail" || state.currentSessionId !== sessionId || !state.detail) return;
    const before = state.detail.cloud && state.detail.cloud.status;
    try {
      const data = await api(`/api/sessions/${encodeURIComponent(sessionId)}/cloud`);
      if (state.view !== "detail" || state.currentSessionId !== sessionId || !state.detail) return;
      state.detail.cloud = data.cloud || {};
      renderCloudJob(state.detail);
      const after = state.detail.cloud.status;
      if (after === "queued" || after === "working") {
        scheduleCloudPoll(sessionId, 3000);
      } else if (after === "done" && before !== "done") {
        toast("云端结果已生成，可以导入到本地记录。");
      } else if (after === "failed" && before !== "failed") {
        toast("云端处理失败，可查看原因后重新排队。");
      }
    } catch (_) {
      scheduleCloudPoll(sessionId, 5000);
    }
  }, delay);
}

async function sendSessionToCloud(button) {
  const id = state.currentSessionId;
  if (!id) return;
  const old = button.textContent;
  button.disabled = true;
  button.textContent = "正在写入云端队列…";
  try {
    const data = await api(`/api/sessions/${encodeURIComponent(id)}/cloud`, { method: "POST", body: {} });
    state.detail.cloud = data.cloud || {};
    renderCloudJob(state.detail);
    scheduleCloudPoll(id, 1500);
    toast("任务已发送到云端队列。打开 Google Drive 同步后，在 Colab 运行 Worker 笔记本即可领取。");
  } catch (error) {
    toast(`发送云端失败：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = old;
  }
}

async function importCloudResult(button) {
  const id = state.currentSessionId;
  if (!id) return;
  const old = button.textContent;
  button.disabled = true;
  button.textContent = "正在导入…";
  try {
    await api(`/api/sessions/${encodeURIComponent(id)}/cloud/import`, { method: "POST", body: {} });
    toast("云端结果已导入本地记录。");
    await openDetail(id);
  } catch (error) {
    toast(`导入云端结果失败：${error.message}`, "error");
    button.disabled = false;
    button.textContent = old;
  }
}

async function retryCloudJob(button) {
  const id = state.currentSessionId;
  if (!id) return;
  const old = button.textContent;
  button.disabled = true;
  button.textContent = "正在重新排队…";
  try {
    const data = await api(`/api/sessions/${encodeURIComponent(id)}/cloud/retry`, { method: "POST", body: {} });
    state.detail.cloud = data.cloud || {};
    renderCloudJob(state.detail);
    scheduleCloudPoll(id, 1500);
    toast("任务已重新进入云端队列。");
  } catch (error) {
    toast(`重新排队失败：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = old;
  }
}

async function loadSettings() {
  try {
    const data = await api("/api/settings");
    state.settings = data;
    $("#recordsDir").value = data.records_dir || "";
    $("#currentRecordsPath").textContent = data.records_dir || "—";
    $("#uninstallRecordsPath").textContent = data.records_dir || "—";
    $("#diskFree").textContent = data.disk_free_gb === null || data.disk_free_gb === undefined ? "磁盘空间未知" : `可用 ${data.disk_free_gb} GB`;
    $("#cloudDir").value = data.cloud_dir || "";
    $("#currentCloudPath").textContent = data.cloud_dir || "未配置";
    $("#cloudConfigPill").textContent = data.cloud_configured ? "已配置" : "未配置";
    $("#cloudConfigPill").className = `pill ${data.cloud_configured ? "cloud-ready" : "muted-pill"}`;
    $("#cloudQueueBadge").textContent = data.cloud_configured ? "云端队列可用" : "未配置";
    const cloudBadge = $("#settingsCloudBadge");
    if (cloudBadge) cloudBadge.textContent = data.cloud_configured ? "已配置 · 打开队列" : "未配置 · 点击查看";
    const recordsBadge = $("#settingsRecordsBadge");
    if (recordsBadge) {
      recordsBadge.textContent = data.disk_free_gb === null || data.disk_free_gb === undefined
        ? "本地记录目录"
        : `本地记录 · 可用 ${data.disk_free_gb} GB`;
    }
  } catch (error) {
    toast(`读取设置失败：${error.message}`, "error");
  }
}

async function pickFolder() {
  const button = $("#pickFolderBtn");
  button.disabled = true;
  button.textContent = "请选择…";
  try {
    const data = await api("/api/pick-folder", { method: "POST", body: {} });
    if (data.path) $("#recordsDir").value = data.path;
  } catch (error) {
    toast(`无法打开文件夹选择器：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = "浏览…";
  }
}

async function saveSettings() {
  const button = $("#saveSettingsBtn");
  const path = $("#recordsDir").value.trim();
  if (!path) { toast("请填写记录文件夹路径。", "error"); return; }
  button.disabled = true;
  button.textContent = "正在保存…";
  try {
    const data = await api("/api/settings", { method: "POST", body: { records_dir: path, migrate: $("#migrateRecords").checked } });
    await loadSettings();
    await loadSessions();
    $("#resetFilter").click();
    $("#migrateRecords").checked = false;
    $("#libraryResult").textContent = "当前库识别到 "+state.sessions.length+" 条记录。"+(state.sessions.length ? "打开训练记录查看。" : "请核对每个子文件夹是否有 analysis.json 或 session.json。");
    toast(data.migrated > 0 ? `设置已保存，并复制了 ${data.migrated} 条旧记录。` : "设置已保存，之后的分析会保存到新目录。");
  } catch (error) {
    toast(error.message, "error");
  } finally {
    button.disabled = false;
    button.textContent = "保存并扫描记录";
  }
}

async function pickCloudFolder() {
  const button = $("#pickCloudFolderBtn");
  button.disabled = true;
  button.textContent = "请选择…";
  try {
    const data = await api("/api/pick-folder", { method: "POST", body: {} });
    if (data.path) $("#cloudDir").value = data.path;
  } catch (error) {
    toast(`无法打开文件夹选择器：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = "浏览…";
  }
}

async function saveCloudSettings() {
  const button = $("#saveCloudBtn");
  const path = $("#cloudDir").value.trim();
  button.disabled = true;
  button.textContent = "正在保存…";
  try {
    const data = await api("/api/cloud/settings", { method: "POST", body: { cloud_dir: path } });
    await loadSettings();
    $("#cloudSettingsResult").textContent = data.cloud_configured
      ? "云端队列目录已就绪。发送任务前请确认 Google Drive 已完成同步。"
      : "已关闭云端队列，本地分析继续可用。";
    toast(data.cloud_configured ? "云端队列设置已保存。" : "已清除云端队列设置。");
  } catch (error) {
    toast(`保存云端设置失败：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = "保存云端设置";
  }
}

async function openCloudFolder() {
  try {
    await api("/api/open-cloud-folder", { method: "POST", body: {} });
    toast("已打开云端队列目录。");
  } catch (error) {
    toast(`无法打开云端目录：${error.message}`, "error");
  }
}

async function openRecordsFolder() {
  try {
    await api("/api/open-folder", { method: "POST", body: {} });
    toast("已打开当前记录目录。");
  } catch (error) {
    toast(`无法打开目录：${error.message}`, "error");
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

function updateUninstallButton() {
  const deleteRecords = $("#uninstallDeleteRecords").checked;
  $("#confirmUninstallBtn").textContent = deleteRecords ? "彻底卸载并删除记录" : "确认卸载";
}

function openUninstallModal() {
  $("#uninstallDeleteRecords").checked = false;
  const current = (state.settings && state.settings.records_dir) || $("#currentRecordsPath").textContent || "—";
  $("#uninstallRecordsPath").textContent = current;
  $("#confirmUninstallBtn").disabled = false;
  updateUninstallButton();
  $("#uninstallModal").classList.remove("hidden");
  $("#uninstallCancelBtn").focus();
}

function closeUninstallModal() {
  if ($("#confirmUninstallBtn").disabled) return;
  $("#uninstallModal").classList.add("hidden");
}

async function confirmUninstall() {
  const deleteRecords = $("#uninstallDeleteRecords").checked;
  const button = $("#confirmUninstallBtn");
  button.disabled = true;
  button.textContent = "正在启动卸载…";
  try {
    await api("/api/uninstall", { method: "POST", body: { delete_records: deleteRecords } });
    $("#uninstallModal").classList.add("hidden");
    toast("请在桌面卸载窗口完成确认。");
  } catch (error) {
    button.disabled = false;
    updateUninstallButton();
    closeUninstallModal();
    toast(`卸载失败：${error.message}`, "error");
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
      resetDraftUI();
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
      seekTo(seek.dataset.seek);
    }
  });

  const dropzone = $("#dropzone");
  const fileInput = $("#fileInput");
  dropzone.addEventListener("click", (event) => {
    if (event.target.closest("#chooseBtn")) return;
    fileInput.click();
  });
  dropzone.addEventListener("keydown", (event) => {
    if (event.key === "Enter" || event.key === " ") { event.preventDefault(); fileInput.click(); }
  });
  $("#chooseBtn").addEventListener("click", (event) => { event.stopPropagation(); fileInput.click(); });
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

  $("#cancelDraftBtn").addEventListener("click", cancelDraft);
  $("#cancelBatchBtn").addEventListener("click", cancelBatch);
  $("#applyBatchTagsBtn").addEventListener("click", applyBatchTags);
  $("#batchClearRoiBtn").addEventListener("click", clearBatchRoi);
  $("#startBatchBtn").addEventListener("click", startBatch);
  $("#batchResultDismissBtn").addEventListener("click", dismissBatchResult);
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
  $("#errorBackBtn").addEventListener("click", cancelDraft);
  $("#clearRoiBtn").addEventListener("click", clearRoi);
  $("#redrawRoiBtn").addEventListener("click", clearRoi);
  bindRoiEvents();
  bindBatchRoiEvents();
  $("#startAnalysisBtn").addEventListener("click", startAnalysis);
  $("#openRecordsTop").addEventListener("click", openRecordsFolder);
  $("#openRecordsBtn").addEventListener("click", openRecordsFolder);
  $("#pickFolderBtn").addEventListener("click", pickFolder);
  $("#saveSettingsBtn").addEventListener("click", saveSettings);
  const bindClick = (selector, handler) => {
    const element = $(selector);
    if (element) element.addEventListener("click", (event) => handler(event.currentTarget));
  };
  bindClick("#pickCloudFolderBtn", pickCloudFolder);
  bindClick("#saveCloudBtn", saveCloudSettings);
  bindClick("#openCloudBtn", openCloudFolder);
  bindClick("#configureCloudBtn", () => jumpToSettingsSection("settings-cloud"));
  bindClick("#sendCloudBtn", sendSessionToCloud);
  bindClick("#importCloudBtn", importCloudResult);
  bindClick("#retryCloudBtn", retryCloudJob);
  bindClick("#buildGptPackBtn", buildGptPack);
  bindClick("#copyGptPromptBtn", copyGptPrompt);
  bindClick("#importGptReviewBtn", importGptReview);
  bindClick("#saveCoachProfileBtn", saveCoachProfile);
  const gptImportFile = $("#gptImportFile");
  if (gptImportFile) {
    gptImportFile.addEventListener("change", () => {
      const file = gptImportFile.files && gptImportFile.files[0];
      if (file) loadGptImportFile(file);
      gptImportFile.value = "";
    });
  }
  $("#openUninstallBtn").addEventListener("click", openUninstallModal);
  $("#uninstallCancelBtn").addEventListener("click", closeUninstallModal);
  $("#uninstallDeleteRecords").addEventListener("change", updateUninstallButton);
  $("#confirmUninstallBtn").addEventListener("click", confirmUninstall);
  $("#uninstallModal").addEventListener("click", (event) => {
    if (event.target === event.currentTarget) closeUninstallModal();
  });
  const deleteBtn = $("#deleteSessionBtn");
  if (deleteBtn) deleteBtn.addEventListener("click", () => openDeleteModal(state.currentSessionId));
  const deleteCancel = $("#deleteSessionCancel");
  if (deleteCancel) deleteCancel.addEventListener("click", closeDeleteModal);
  const deleteConfirm = $("#confirmDeleteSession");
  if (deleteConfirm) deleteConfirm.addEventListener("click", confirmDeleteSession);
  const deleteModal = $("#deleteSessionModal");
  if (deleteModal) deleteModal.addEventListener("click", (event) => {
    if (event.target === event.currentTarget) closeDeleteModal();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    if (!$("#deleteSessionModal").classList.contains("hidden")) closeDeleteModal();
    else if (!$("#uninstallModal").classList.contains("hidden")) closeUninstallModal();
  });
  $("#refreshHistoryBtn").addEventListener("click", loadSessions);
  $("#detailBackBtn").addEventListener("click", () => showView(state.detailBack || "history"));
  $("#openReportBtn").addEventListener("click", () => {
    if (state.detail && state.detail.report_url) window.open(state.detail.report_url, "_blank");
    else toast("这条记录没有 HTML 报告。", "error");
  });
  $("#copyBriefBtn").addEventListener("click", copyBrief);
  $("#openSessionFolderBtn").addEventListener("click", async () => {
    if (!state.currentSessionId) return;
    try { await api(`/api/sessions/${encodeURIComponent(state.currentSessionId)}/open-folder`, { method: "POST", body: {} }); }
    catch (error) { toast(error.message, "error"); }
  });
  $("#exportLightBtn").addEventListener("click", (event) => exportPackage(false, event.currentTarget));
  $("#exportFullBtn").addEventListener("click", (event) => exportPackage(true, event.currentTarget));
  $("#showSkeleton").addEventListener("change", drawOverlay);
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
  let insightResizeTimer = null;
  window.addEventListener("resize", () => {
    clearTimeout(insightResizeTimer);
    insightResizeTimer = setTimeout(() => {
      if (state.view === "insights" && state.insights) renderScoreTrend(state.insights);
    }, 180);
  });
  window.addEventListener("beforeunload", () => {
    if (state.jobTimer) clearTimeout(state.jobTimer);
    clearCloudPoll();
  });
}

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
    $("#saveEdit").disabled = true;
    try {
      await api("/api/sessions/"+id+"/edit",{method:"POST",body:{
        training_date:$("#editDate").value, stroke_hint:$("#editStroke").value, scene:$("#editScene").value
      }});
      await loadSessions();
      $("#resetFilter").click();
      if (state.view==="detail" && state.currentSessionId===id) await openDetail(id);
      toast("已更新训练日期、分类，并按新动作重算建议、训练计划和报告。");
    } catch(error) { toast(error.message,"error"); }
    finally { $("#saveEdit").disabled = false; }
  };
  loadSettings();
  loadSessions();
});
