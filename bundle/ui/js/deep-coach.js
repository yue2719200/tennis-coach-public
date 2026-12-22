import { $, state } from "./state.js";
import { api, esc, toast, writeClipboardText } from "./utils.js";

export function renderGptReview(review) {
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

export function renderDeepCoach(data, options = {}) {
  const section = $("#deepCoachSection");
  if (!section) return;
  const sessionId = (data && data.summary && data.summary.id) || state.currentSessionId;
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
  const isBusy = Boolean(sessionId && state.gptPackBusy.has(sessionId));

  if (buildBtn) {
    buildBtn.disabled = !hasVideo || isBusy;
    buildBtn.textContent = isBusy ? "正在剪辑关键球…" : "生成 GPT 分析包";
  }
  if (packStatus && !isBusy) {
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

export async function saveCoachProfile({ silent = false } = {}) {
  const button = $("#saveCoachProfileBtn");
  const textarea = $("#coachProfileNotes");
  const status = $("#coachProfileStatus");
  if (!textarea) return;
  const oldText = button ? button.textContent : "";
  if (button && !silent) {
    button.disabled = true;
    button.textContent = "正在保存…";
  }
  try {
    const trimmed = textarea.value.trim();
    const result = await api("/api/coach-profile", { method: "POST", body: { notes: trimmed } });
    const profile = result.profile || { notes: trimmed, updated_at: "" };
    if (state.detail) state.detail.coach_profile = profile;
    if (status) {
      status.textContent = profile.updated_at
        ? `已保存到个人技术档案 · ${String(profile.updated_at).replace("T", " ")}`
        : "已保存到个人技术档案";
    }
    if (!silent) toast("个人技术档案已保存，下次生成分析包会自动带上。");
  } catch (error) {
    if (status) status.textContent = `保存失败：${error.message}`;
    if (!silent) toast(`保存个人技术档案失败：${error.message}`, "error");
  } finally {
    if (button && !silent) {
      button.disabled = false;
      button.textContent = oldText;
    }
  }
}

export async function buildGptPack() {
  const id = state.currentSessionId;
  const data = state.detail;
  const button = $("#buildGptPackBtn");
  if (!id || !data || !button || state.gptPackBusy.has(id)) return;
  if (!data.has_video) {
    toast("这条记录没有保存原视频，无法生成 GPT 分析包。", "error");
    return;
  }
  // Auto-save unsaved edits to personal profile notes before generating the pack
  const notesEl = $("#coachProfileNotes");
  const savedNotes = String((data.coach_profile && data.coach_profile.notes) || "").trim();
  if (notesEl && notesEl.value.trim() !== savedNotes) {
    await saveCoachProfile({ silent: true });
  }
  state.gptPackBusy.add(id);
  renderDeepCoach(data);
  const status = $("#gptPackStatus");
  if (status) status.textContent = "正在单步剪辑关键球（原速 + 0.5× 慢动作）与打包数据…";
  try {
    const result = await api(`/api/sessions/${encodeURIComponent(id)}/ai-coach/pack`, {
      method: "POST",
      body: { max_clips: 8, async: true },
    });
    let job = result;
    while (job.status === "running") {
      if (state.currentSessionId === id && $("#gptPackStatus")) {
        $("#gptPackStatus").textContent = `正在剪辑关键球与慢动作… ${job.percent || 0}%`;
      }
      await new Promise((resolve) => setTimeout(resolve, 600));
      job = await api(`/api/sessions/${encodeURIComponent(id)}/gpt_pack`);
    }
    if (job.status !== "done") {
      throw new Error(job.error || "生成 GPT 分析包失败");
    }
    if (state.currentSessionId !== id || !state.detail) return;
    state.detail.gpt_pack = job.pack || null;
    state.gptPrompt = job.prompt || "";
    state.gptPackBusy.delete(id);
    renderDeepCoach(state.detail);
    const pack = job.pack || {};
    const selected = (pack.selected_ball_ids || []).join("、");
    const size = pack.zip_bytes ? `${(Number(pack.zip_bytes) / 1024 / 1024).toFixed(1)} MB` : "";
    if ($("#gptPackStatus")) {
      $("#gptPackStatus").textContent = `分析包已生成：${pack.clip_count || 0} 个关键球${selected ? `（第 ${selected} 球）` : ""}${size ? ` · ${size}` : ""}。现在可以下载并上传给 GPT。`;
    }
    toast("GPT 分析包已生成，可下载后上传给 GPT。");
  } catch (error) {
    if (state.currentSessionId === id && $("#gptPackStatus")) {
      $("#gptPackStatus").textContent = `生成失败：${error.message}`;
    }
    toast(`生成 GPT 分析包失败：${error.message}`, "error");
  } finally {
    state.gptPackBusy.delete(id);
    if (state.currentSessionId === id && state.detail) {
      const btn = $("#buildGptPackBtn");
      if (btn) {
        btn.disabled = !state.detail.has_video;
        btn.textContent = "生成 GPT 分析包";
      }
    }
  }
}

export async function copyGptPrompt() {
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

export async function loadGptImportFile(file) {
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

export async function importGptReview() {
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
    $("#gptReviewPanel")?.scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (error) {
    if (state.currentSessionId === id && status) status.textContent = `导入失败：${error.message}`;
    toast(`导入 GPT 复盘失败：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = "导入复盘";
  }
}
