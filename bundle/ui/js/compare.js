import { $, state } from "./state.js";
import { api, esc, fileUrl, fmtNum, toast } from "./utils.js";

const sessionCache = new Map();
let compareState = {
  sessionId: null,
  leftSwingId: null,
  rightSourceId: "current",
  rightSwingId: null,
  rightDetail: null,
  loading: false,
};

const METRIC_ROWS = [
  { key: "elbow_angle_contact", label: "触球肘角", unit: "°", digits: 0 },
  { key: "knee_min_hitting_side", label: "持拍侧最小膝角", unit: "°", digits: 0 },
  { key: "hip_shoulder_separation_max", label: "髋肩最大分离", unit: "°", digits: 0 },
  { key: "shoulder_rotation_range", label: "肩线转动范围", unit: "°", digits: 0 },
  { key: "contact_body_distance", label: "触球离身距离", unit: "倍肩宽", digits: 2, fallbackKey: "contact_side_reach" },
  { key: "contact_height", label: "击球相对肩高", unit: "", digits: 2 },
  { key: "trophy_prep_height", label: "发球抛球手准备高", unit: "", digits: 2, optional: true },
  { key: "finish_height", label: "随挥高度", unit: "", digits: 2 },
  { key: "trunk_lean_deg", label: "躯干倾角", unit: "°", digits: 0 },
  { key: "head_movement", label: "头部移动", unit: "躯干长", digits: 2 },
  { key: "backswing_to_contact_s", label: "引拍到触球", unit: "s", digits: 2 },
];

function validSwings(detail) {
  return Array.isArray(detail?.analysis?.swings) ? detail.analysis.swings : [];
}

function metricValue(swing, row) {
  const m = swing?.metrics || {};
  const raw = m[row.key] !== undefined && m[row.key] !== null
    ? m[row.key]
    : (row.fallbackKey ? m[row.fallbackKey] : null);
  const num = Number(raw);
  return raw === null || raw === undefined || !Number.isFinite(num) ? null : num;
}

function pickDefaultPair(detail) {
  const swings = validSwings(detail);
  if (!swings.length) return [null, null];
  const issueIds = new Set();
  for (const issue of (detail?.coaching?.issues || [])) {
    for (const sid of (issue.swings || [])) issueIds.add(sid);
  }
  const clean = swings.filter((s) => !issueIds.has(s.id) && s.metrics);
  const pool = clean.length ? clean : swings;
  const best = pool.slice().sort((a, b) => Number(b.pose_quality || 0) - Number(a.pose_quality || 0))[0] || swings[0];
  const watch = swings.find((s) => issueIds.has(s.id) && s.id !== best.id)
    || swings.find((s) => s.id !== best.id)
    || best;
  return [best.id, watch.id];
}

function populateSwingSelect(select, swings, selectedId) {
  if (!select) return;
  select.innerHTML = swings.map((swing) => {
    const t = Number(swing.time_s || 0).toFixed(1);
    const q = fmtNum(swing.pose_quality, 2);
    return `<option value="${esc(swing.id)}" ${String(swing.id) === String(selectedId) ? "selected" : ""}>第 ${esc(swing.id)} 球 · ${t}s（质量 ${q}）</option>`;
  }).join("");
}

function renderCompareBody() {
  const root = $("#compareBody");
  if (!root || !state.detail) return;
  const leftDetail = state.detail;
  const rightDetail = compareState.rightSourceId === "current" ? leftDetail : compareState.rightDetail;
  const leftSwings = validSwings(leftDetail);
  const rightSwings = validSwings(rightDetail);
  if (!leftSwings.length) {
    root.innerHTML = '<div class="session-empty">当前记录还没有逐球分解图，暂无法并排对比。</div>';
    return;
  }
  if (compareState.loading) {
    root.innerHTML = '<div class="session-empty">正在读取对比场次数据…</div>';
    return;
  }
  const left = leftSwings.find((s) => String(s.id) === String(compareState.leftSwingId)) || leftSwings[0];
  const right = rightSwings.find((s) => String(s.id) === String(compareState.rightSwingId)) || rightSwings[0];
  if (!right) {
    root.innerHTML = '<div class="session-empty">所选对比场次没有可用的逐球分解图，请切换其他场次。</div>';
    return;
  }
  const leftSid = leftDetail.summary?.id || state.currentSessionId;
  const rightSid = rightDetail?.summary?.id || leftSid;
  const leftStrip = left.strip || `strip_s${String(left.id).padStart(2, "0")}.jpg`;
  const rightStrip = right.strip || `strip_s${String(right.id).padStart(2, "0")}.jpg`;
  const leftTime = Number(left.time_s || 0);
  const rightTime = Number(right.time_s || 0);
  const rightSessionTag = compareState.rightSourceId === "current"
    ? "本场"
    : `${rightDetail.summary?.training_date || ""} · ${rightDetail.summary?.video_name || "历史场次"}`;

  const rowsHtml = METRIC_ROWS.map((row) => {
    const a = metricValue(left, row);
    const b = metricValue(right, row);
    if (row.optional && a === null && b === null) return "";
    const diff = a !== null && b !== null ? b - a : null;
    const diffText = diff === null
      ? "—"
      : `${diff > 0 ? "+" : ""}${diff.toFixed(row.digits)}${row.unit}`;
    const diffClass = diff === null ? "" : (Math.abs(diff) < (row.digits === 0 ? 3 : 0.05) ? "delta-flat" : (diff > 0 ? "delta-up" : "delta-down"));
    return `<tr>
      <td>${esc(row.label)}</td>
      <td><b>${a === null ? "—" : `${a.toFixed(row.digits)}${row.unit}`}</b></td>
      <td><b>${b === null ? "—" : `${b.toFixed(row.digits)}${row.unit}`}</b></td>
      <td class="${diffClass}">${esc(diffText)}</td>
    </tr>`;
  }).join("");

  const pcA = left.power_chain?.available ? left.power_chain.order_label : "暂无";
  const pcB = right.power_chain?.available ? right.power_chain.order_label : "暂无";

  root.innerHTML = `<div class="compare-strips">
      <article class="compare-slot">
        <div class="compare-slot-head"><span class="compare-badge a">基准球 A</span><b>第 ${esc(left.id)} 球 · ${leftTime.toFixed(1)}s</b><small>姿态质量 ${fmtNum(left.pose_quality, 2)}</small></div>
        <img class="swing-seek" data-seek="${leftTime.toFixed(2)}" src="${fileUrl(leftSid, leftStrip)}" alt="基准球第 ${esc(left.id)} 球分解图">
        <div class="compare-slot-foot"><span>动力链：${esc(pcA)}</span>${leftDetail.has_video ? `<button class="small-btn" type="button" data-seek="${leftTime.toFixed(2)}">跳播本球</button>` : ""}</div>
      </article>
      <article class="compare-slot">
        <div class="compare-slot-head"><span class="compare-badge b">对比球 B</span><b>${esc(rightSessionTag)} · 第 ${esc(right.id)} 球 · ${rightTime.toFixed(1)}s</b><small>姿态质量 ${fmtNum(right.pose_quality, 2)}</small></div>
        <img ${compareState.rightSourceId === "current" ? `class="swing-seek" data-seek="${rightTime.toFixed(2)}"` : ""} src="${fileUrl(rightSid, rightStrip)}" alt="对比球第 ${esc(right.id)} 球分解图">
        <div class="compare-slot-foot"><span>动力链：${esc(pcB)}</span>${compareState.rightSourceId === "current" && leftDetail.has_video ? `<button class="small-btn" type="button" data-seek="${rightTime.toFixed(2)}">跳播本球</button>` : ""}</div>
      </article>
    </div>
    <div class="compare-table-wrap">
      <table class="compare-table">
        <thead><tr><th>动作指标</th><th>基准球 A（#${esc(left.id)}）</th><th>对比球 B（#${esc(right.id)}）</th><th>差值（B − A）</th></tr></thead>
        <tbody>${rowsHtml}</tbody>
      </table>
    </div>`;
}

async function loadRightSource(sourceId) {
  compareState.rightSourceId = sourceId;
  if (sourceId === "current") {
    compareState.rightDetail = state.detail;
    const swings = validSwings(state.detail);
    const [, defaultRight] = pickDefaultPair(state.detail);
    compareState.rightSwingId = swings.find((s) => s.id !== compareState.leftSwingId)?.id ?? defaultRight;
    populateSwingSelect($("#compareRightSwing"), swings, compareState.rightSwingId);
    renderCompareBody();
    return;
  }
  if (sessionCache.has(sourceId)) {
    compareState.rightDetail = sessionCache.get(sourceId);
    const swings = validSwings(compareState.rightDetail);
    compareState.rightSwingId = swings[0]?.id ?? null;
    populateSwingSelect($("#compareRightSwing"), swings, compareState.rightSwingId);
    renderCompareBody();
    return;
  }
  compareState.loading = true;
  renderCompareBody();
  try {
    const detail = await api(`/api/sessions/${encodeURIComponent(sourceId)}`);
    sessionCache.set(sourceId, detail);
    if (compareState.rightSourceId !== sourceId) return;
    compareState.rightDetail = detail;
    const swings = validSwings(detail);
    compareState.rightSwingId = swings[0]?.id ?? null;
    populateSwingSelect($("#compareRightSwing"), swings, compareState.rightSwingId);
  } catch (error) {
    toast(`读取对比场次失败：${error.message}`, "error");
    compareState.rightSourceId = "current";
    compareState.rightDetail = state.detail;
    if ($("#compareSourceSelect")) $("#compareSourceSelect").value = "current";
  } finally {
    compareState.loading = false;
    renderCompareBody();
  }
}

export function renderCompare(detail) {
  const section = $("#compareSection");
  if (!section) return;
  const swings = validSwings(detail);
  const currentId = detail?.summary?.id || state.currentSessionId;
  const otherSessions = (state.sessions || [])
    .filter((item) => item.id !== currentId && Number(item.detailed_swings || item.valid_swings || 0) > 0)
    .slice(0, 12);
  if (swings.length < 2 && !otherSessions.length) {
    section.classList.add("hidden");
    return;
  }
  section.classList.remove("hidden");
  const [leftId, rightId] = pickDefaultPair(detail);
  compareState = {
    sessionId: currentId,
    leftSwingId: leftId,
    rightSourceId: "current",
    rightSwingId: rightId,
    rightDetail: detail,
    loading: false,
  };
  populateSwingSelect($("#compareLeftSwing"), swings, leftId);
  const sourceSelect = $("#compareSourceSelect");
  if (sourceSelect) {
    sourceSelect.innerHTML = `<option value="current">本场其他挥拍（较稳 vs 关注）</option>`
      + otherSessions.map((item) => `<option value="${esc(item.id)}">${esc(item.training_date)} · ${esc(item.stroke_label || "待确认")} · ${esc(item.video_name || item.id)}</option>`).join("");
    sourceSelect.value = "current";
  }
  populateSwingSelect($("#compareRightSwing"), swings, rightId);
  renderCompareBody();
}

export function bindCompareEvents() {
  const leftSelect = $("#compareLeftSwing");
  const sourceSelect = $("#compareSourceSelect");
  const rightSelect = $("#compareRightSwing");
  if (leftSelect) {
    leftSelect.addEventListener("change", () => {
      compareState.leftSwingId = Number(leftSelect.value);
      renderCompareBody();
    });
  }
  if (sourceSelect) {
    sourceSelect.addEventListener("change", () => {
      loadRightSource(sourceSelect.value);
    });
  }
  if (rightSelect) {
    rightSelect.addEventListener("change", () => {
      compareState.rightSwingId = Number(rightSelect.value);
      renderCompareBody();
    });
  }
}
