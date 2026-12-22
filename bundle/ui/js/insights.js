import { $, $$, state, TREND_TONE_OPTIONS } from "./state.js";
import { api, animateCount, esc, fmtNum, prefersReducedMotion, toast } from "./utils.js";

export function insightEmpty(title, text) {
  return `<div class="insight-empty"><span aria-hidden="true">◎</span><b>${esc(title)}</b><p>${esc(text)}</p></div>`;
}

export function renderInsightKpis(data) {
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

export function renderLatestSummary(data) {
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
    pill.textContent = "同场一致性：需同动作 ≥ 3 个有效球";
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
  note.textContent = "总击球数按有效姿态样本统计。场内成功率与目标命中率只统计人工确认的落点；同场一致性按同动作分组以无偏标准差估算（单动作 ≥ 3 球）。";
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

export function renderTrendInspector(index) {
  const points = state.insightTrendPoints || [];
  const point = points[index];
  if (!point) return;
  $$("#scoreTrend [data-trend-index]").forEach((node) => node.classList.toggle("active", Number(node.dataset.trendIndex) === index));
  const previous = index > 0 ? points[index - 1] : null;
  const change = previous ? point.score - previous.score : null;
  const detection = point.pose_detection_rate === null || point.pose_detection_rate === undefined
    ? "—" : `${Math.round(point.pose_detection_rate * 100)}%`;
  const lowBadge = point.low_sample ? '<span class="down">样本偏少</span>' : "";
  $("#trendInspector").innerHTML = `<div class="inspector-score"><span>${esc(point.date)} · ${esc(point.stroke_label)}</span><b>${esc(point.score)}<small>/ 100</small></b></div>
    <div class="inspector-meta"><span>有效挥拍 ${esc(point.valid_swings)} 球</span><span>姿态检出 ${esc(detection)}</span>${lowBadge}${change === null ? "" : `<span class="${change >= 0 ? "up" : "down"}">较前一条 ${change > 0 ? "+" : ""}${fmtNum(change, 1)} 分</span>`}</div>
    ${point.id ? `<button class="ghost-btn" type="button" data-session-id="${esc(point.id)}">查看这场复盘 <span>→</span></button>` : ""}`;
}

export function renderScoreTrend(data) {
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
  const dots = plotted.map((point, index) => `<g class="trend-point${point.low_sample ? " is-low-sample" : ""}" data-trend-index="${index}" tabindex="0" role="button" aria-label="${esc(point.date)}，${esc(point.score)} 分，${esc(point.stroke_label)}" style="--i:${index}">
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

export function renderInsightObservations(data) {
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

export function renderInsightShots() {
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

export function renderDimensionBalance(data) {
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

export function renderStrokeMix(data) {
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

export function renderInsights(data) {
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

export async function loadInsights() {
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
    const errorHtml = `<div class="insight-error">${insightEmpty("洞察读取失败", error.message)}<button class="ghost-btn" type="button" id="retryInsightsBtn">重新加载</button></div>`;
    if ($("#insightKpis")) $("#insightKpis").innerHTML = errorHtml;
    if ($("#latestMetrics")) $("#latestMetrics").innerHTML = insightEmpty("未能读取本场总结", "请点击上方“重新加载”或刷新页面。");
    if ($("#scoreTrend")) $("#scoreTrend").innerHTML = insightEmpty("未能读取评分趋势", error.message);
    if ($("#latestSummaryMeta")) $("#latestSummaryMeta").textContent = "读取失败";
    const retry = $("#retryInsightsBtn");
    if (retry) retry.onclick = () => loadInsights();
    toast(`读取训练洞察失败：${error.message}`, "error");
  }
}
