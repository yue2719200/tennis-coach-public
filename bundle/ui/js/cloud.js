import { $, CLOUD_STAGE_LABELS, CLOUD_STATUS_LABELS, state } from "./state.js";
import { api, esc, fmtNum, toast } from "./utils.js";

export function clearCloudPoll() {
  if (state.cloudTimer) clearTimeout(state.cloudTimer);
  state.cloudTimer = null;
}

export function renderCloudJob(data) {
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
  importBtn.disabled = false;
  importBtn.textContent = "导入云端结果";
  retry.classList.toggle("hidden", status !== "failed");
  retry.disabled = false;
  retry.textContent = "重新排队";
  const notes = [];
  if (cloud.job_id) notes.push(`任务 ${cloud.job_id}`);
  if (!data.has_video) notes.push("这条记录没有原视频，无法发送云端。");
  else if (!configured) notes.push("本地分析与本地步法不受影响。");
  if (cloud.created_at) notes.push(`创建于 ${String(cloud.created_at).replace("T", " ")}`);
  if (status === "done" && cloud.ai_coach === false && cloud.error) notes.push(`AI 教练未生成：${cloud.error}`);
  if (status === "done" && cloud.footwork === false) notes.push("云端结果未包含跑动指标，通常是因为发送前还没有标定球场四角。");
  $("#cloudJobNote").textContent = notes.join(" · ");
}

export function renderCloudCoach(coach) {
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

export function renderFootwork(footwork) {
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
    ["跑动距离", fmtNum(footwork.distance_m, 1), "米", "已过滤站立微抖动的脚踝投影轨迹"],
    ["移动均速", fmtNum(footwork.average_speed_kmh, 1), "km/h", `移动时间 ${fmtNum(footwork.moving_time_s, 1)} 秒`],
    ["峰值估算", fmtNum(footwork.peak_speed_kmh, 1), "km/h", "0.35s 窗口平滑峰值，受遮挡与步伐幅度影响"],
    ["回中时间", returnText, "秒", "边路击球后回到中线附近的时间估算"],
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

export function scheduleCloudPoll(sessionId, delay = 3000) {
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
      if (state.view === "detail" && state.currentSessionId === sessionId) {
        scheduleCloudPoll(sessionId, 5000);
      }
    }
  }, delay);
}

export function renderCloudEnhancements(data) {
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

export async function sendSessionToCloud(button) {
  const id = state.currentSessionId;
  if (!id) return;
  const old = button.textContent;
  button.disabled = true;
  button.textContent = "正在写入云端队列…";
  try {
    const data = await api(`/api/sessions/${encodeURIComponent(id)}/cloud`, { method: "POST", body: {} });
    if (state.currentSessionId !== id || !state.detail) return;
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

export async function importCloudResult(button, onReloadDetail) {
  const id = state.currentSessionId;
  if (!id) return;
  const old = button.textContent;
  button.disabled = true;
  button.textContent = "正在导入…";
  try {
    await api(`/api/sessions/${encodeURIComponent(id)}/cloud/import`, { method: "POST", body: {} });
    toast("云端结果已导入本地记录。");
    if (state.currentSessionId === id && state.view === "detail") {
      await onReloadDetail(id);
    }
  } catch (error) {
    toast(`导入云端结果失败：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = old || "导入云端结果";
  }
}

export async function retryCloudJob(button) {
  const id = state.currentSessionId;
  if (!id) return;
  const old = button.textContent;
  button.disabled = true;
  button.textContent = "正在重新排队…";
  try {
    const data = await api(`/api/sessions/${encodeURIComponent(id)}/cloud/retry`, { method: "POST", body: {} });
    if (state.currentSessionId !== id || !state.detail) return;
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
