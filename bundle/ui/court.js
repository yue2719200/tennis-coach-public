import { $, state } from "./js/state.js";
import { api, fileUrl, toast } from "./js/utils.js";
import { drawOverlay, getVideoContentRect } from "./js/video-overlay.js";
import { renderFootwork } from "./js/cloud.js";

const ZONES = ["深左", "深中", "深右", "浅左", "浅中", "浅右"];
const CORNER_LABELS = ["1 远左", "2 远右", "3 近右", "4 近左"];
const CORNER_SHORT = ["远左", "远右", "近右", "近左"];

let courtState = null;
let courtPresets = [];
let playbackTimer = null;
let playbackToken = 0;

function getPlayer() {
  return $("#detailVideo");
}

function getOverlay() {
  return $("#detailCanvas");
}

/** 2D 透视单应映射：把单位正方形 [0,1]^2 映射到标定的球场四角 [远左,远右,近右,近左]。 */
function solveUnitQuadHomography(corners) {
  if (!Array.isArray(corners) || corners.length !== 4) return null;
  const [[x0, y0], [x1, y1], [x2, y2], [x3, y3]] = corners;
  const dx1 = x1 - x2;
  const dx2 = x3 - x2;
  const dx3 = x0 - x1 + x2 - x3;
  const dy1 = y1 - y2;
  const dy2 = y3 - y2;
  const dy3 = y0 - y1 + y2 - y3;
  const det = dx1 * dy2 - dx2 * dy1;
  if (!Number.isFinite(det) || Math.abs(det) < 1e-8) return null;
  const g = (dx3 * dy2 - dx2 * dy3) / det;
  const h = (dx1 * dy3 - dx3 * dy1) / det;
  const a = x1 - x0 + g * x1;
  const b = x3 - x0 + h * x3;
  const c = x0;
  const d = y1 - y0 + g * y1;
  const e = y3 - y0 + h * y3;
  const f = y0;
  return (u, v) => {
    const w = g * u + h * v + 1;
    if (Math.abs(w) < 1e-6) return null;
    return [(a * u + b * v + c) / w, (d * u + e * v + f) / w];
  };
}

async function mediaTask(data, action, resume, onProgress) {
  const url = `/api/sessions/${encodeURIComponent(data.summary.id)}/${action}`;
  let job = await api(url, resume ? {} : { method: "POST", body: {} });
  while (job.status === "running" && state.view === "detail" && state.detail === data) {
    onProgress(job.percent || 0);
    await new Promise((resolve) => setTimeout(resolve, 750));
    if (state.view !== "detail" || state.detail !== data) return job;
    job = await api(url);
  }
  if (state.view !== "detail" || state.detail !== data) return job;
  if (job.status !== "done") throw new Error(job.error || "任务中断，请重试");
  return job;
}

export function cleanupCourt() {
  playbackToken += 1;
  if (playbackTimer) {
    clearTimeout(playbackTimer);
    playbackTimer = null;
  }
  const player = getPlayer();
  if (player) {
    player.onerror = null;
    player.onloadeddata = null;
  }
  const overlay = getOverlay();
  if (overlay) {
    overlay.style.pointerEvents = "none";
    overlay.style.cursor = "";
  }
  if (courtState) courtState.mode = "";
}

export function initPlayback(data) {
  const player = getPlayer();
  const button = $("#repairVideo");
  const status = $("#repairStatus");
  if (!player || !button || !status) return;
  if (playbackTimer) {
    clearTimeout(playbackTimer);
    playbackTimer = null;
  }
  const token = ++playbackToken;
  $("#repairBar").hidden = false;
  button.disabled = false;
  let busy = false;
  let attempted = Boolean(data.compatible);

  const isActive = () => token === playbackToken && state.view === "detail" && state.detail === data;

  function load(time, rate, play) {
    if (!isActive()) return;
    if (playbackTimer) {
      clearTimeout(playbackTimer);
      playbackTimer = null;
    }
    const url = data.compatible ? fileUrl(data.summary.id, "playback.mp4") : data.video_url;
    status.textContent = data.compatible ? "正在加载兼容副本…" : "正在读取原片…";
    button.textContent = data.compatible ? "重新生成兼容副本" : "修复黑屏";

    function failure() {
      if (!isActive() || busy) return;
      if (!attempted) repair(false);
      else status.textContent = "未能显示画面，请重试修复或检查原片。";
    }

    player.onerror = failure;
    player.onloadeddata = () => {
      if (!isActive() || busy) return;
      if (playbackTimer) {
        clearTimeout(playbackTimer);
        playbackTimer = null;
      }
      if (!player.videoWidth) return failure();
      status.textContent = `${data.compatible ? "兼容回放" : "原片回放"} · ${player.videoWidth} × ${player.videoHeight}`;
      drawOverlay(true);
    };
    player.addEventListener("loadedmetadata", function ready() {
      if (!isActive() || busy) return;
      if (!player.videoWidth) return failure();
      player.currentTime = Math.min(time, player.duration || time);
      player.playbackRate = rate;
      if (play) player.play().catch(() => {});
      drawOverlay(true);
    }, { once: true });

    player.src = `${url}?t=${Date.now()}`;
    player.load();
    player.playbackRate = rate;
    playbackTimer = setTimeout(() => {
      if (isActive() && player.readyState < 2 && !document.hidden) failure();
    }, 15000);
  }

  async function repair(resume) {
    if (busy || !isActive()) return;
    busy = attempted = button.disabled = true;
    if (playbackTimer) {
      clearTimeout(playbackTimer);
      playbackTimer = null;
    }
    const play = !player.paused;
    player.pause();
    const time = player.currentTime;
    const rate = player.playbackRate;
    status.textContent = "正在准备本地兼容回放…";
    if (data.compatible) {
      player.removeAttribute("src");
      player.load();
    }
    try {
      await mediaTask(data, "repair", resume, (p) => {
        if (isActive()) status.textContent = `正在生成兼容副本 · ${p}% · 原片和分析已保留`;
      });
      if (!isActive()) return;
      data.compatible = true;
      load(time, rate, play);
    } catch (error) {
      if (isActive()) status.textContent = error.message;
    } finally {
      busy = false;
      if (isActive()) button.disabled = false;
    }
  }

  button.onclick = () => repair(false);
  if (data.repair && data.repair.status === "running") repair(true);
  else load(0, 1, false);
}

function renderCandidates() {
  const current = courtState;
  const turnsEl = $("#turns");
  const statusEl = $("#scanStatus");
  if (!current || !turnsEl || !statusEl) return;
  const events = current.events;
  turnsEl.replaceChildren();
  if (!current.scanning) {
    statusEl.textContent = !events
      ? "固定机位 · 本地扫描"
      : events.length
        ? `${events.length} 个疑似落点 · 强弱表示轨迹清晰度`
        : "未找到连续转折，可手动点球追踪";
  }
  const player = getPlayer();
  for (const event of events || []) {
    const button = document.createElement("button");
    button.type = "button";
    const saved = current.rows.some((row) => Math.abs(row.t1 - event.t) < 0.08);
    button.textContent = `${saved ? "✓ " : ""}${event.t.toFixed(2)} s · ${event.quality}`;
    button.setAttribute("aria-pressed", String(current.active === event));
    button.onclick = () => {
      if (player) {
        player.pause();
        player.currentTime = event.t;
        player.scrollIntoView({ block: "center" });
      }
      current.active = event;
      current.points = Array.isArray(event.points) ? event.points : [];
      current.start = null;
      current.candidate = event.t;
      current.bounce = { xy: event.xy, t: event.t };
      selectTool("");
      renderCandidates();
      toast("已预填疑似落点，请核对接地位置，再回退标出球点");
    };
    turnsEl.append(button);
  }
}

function syncCourtToolButtons() {
  if (!courtState) return;
  const mode = courtState.mode;
  const map = [
    ["#calibrate", "corner"],
    ["#seed", "seed"],
    ["#startMark", "start"],
    ["#endMark", "bounce"],
  ];
  for (const [selector, key] of map) {
    const btn = $(selector);
    if (btn) btn.setAttribute("aria-pressed", String(mode === key));
  }
  const undoCorner = $("#undoCornerBtn");
  if (undoCorner) undoCorner.disabled = !courtState.corners.length || Boolean(courtState.busy);
  const saveCal = $("#saveCalibrateBtn");
  if (saveCal) saveCal.disabled = courtState.corners.length !== 4 || Boolean(courtState.busy);
  const savePreset = $("#saveCourtPresetBtn");
  if (savePreset) savePreset.disabled = courtState.corners.length !== 4 || Boolean(courtState.busy);
  const presetSel = $("#courtPresetSelect");
  const hasSel = Boolean(presetSel && presetSel.value);
  const applyPreset = $("#applyCourtPresetBtn");
  if (applyPreset) applyPreset.disabled = !hasSel || Boolean(courtState.busy);
  const delPreset = $("#deleteCourtPresetBtn");
  if (delPreset) delPreset.disabled = !hasSel || Boolean(courtState.busy);
}

function renderCourtPresets(presets) {
  courtPresets = Array.isArray(presets) ? presets : [];
  const select = $("#courtPresetSelect");
  if (!select) return;
  const prev = select.value;
  if (!courtPresets.length) {
    select.innerHTML = '<option value="">暂无已保存机位模板</option>';
    select.value = "";
  } else {
    select.innerHTML = '<option value="">选择常用机位模板…</option>'
      + courtPresets.map((p) => {
        const opt = document.createElement("option");
        opt.value = p.id;
        opt.textContent = p.name;
        return opt.outerHTML;
      }).join("");
    if (courtPresets.some((p) => p.id === prev)) select.value = prev;
  }
  syncCourtToolButtons();
}

async function loadCourtPresets() {
  try {
    const data = await api("/api/court-presets");
    renderCourtPresets(data.presets || []);
  } catch (_) {
    renderCourtPresets([]);
  }
}

export function selectTool(mode) {
  if (!courtState) return;
  const player = getPlayer();
  const overlay = getOverlay();
  courtState.mode = mode;
  if (overlay) {
    overlay.style.pointerEvents = mode ? "auto" : "none";
    overlay.style.cursor = mode ? "crosshair" : "";
  }
  if (mode && player) {
    player.pause();
    player.scrollIntoView({ block: "center" });
  }
  const cornerIdx = courtState.corners.length;
  const corner = CORNER_SHORT[cornerIdx];
  const prompt = {
    corner: corner ? `请点选球场第 ${cornerIdx + 1}/4 角：${corner}` : "四角已标定",
    seed: "请点选当前帧的黄绿色网球",
    start: "点击出球位置正下方的地面",
    bounce: "点击首次落地位置",
  };
  const statusEl = $("#courtStatus");
  if (statusEl) {
    statusEl.textContent = prompt[mode] || (corner ? `还需标定 · ${corner}（已标 ${cornerIdx}/4）` : "四角已标定 · 可直接计算本地步法或继续标球");
  }
  const marksEl = $("#marks");
  if (marksEl) {
    marksEl.textContent = ["start", "bounce"]
      .map((k, i) => `${["出球 ", "落地 "][i]}${courtState[k] ? `${courtState[k].t.toFixed(3)} s` : "待标记"}`)
      .join("    /    ");
  }
  if (mode && statusEl) toast(`${statusEl.textContent} · Esc 取消`);
  const candBtn = $("#candidate");
  if (candBtn) candBtn.disabled = !courtState.candidate;
  syncCourtToolButtons();
  drawOverlay(true);
}

export function loadCourt(data) {
  const rows = Array.isArray(data.court) ? data.court : [];
  const savedCorners = Array.isArray(data.calibration_corners) && data.calibration_corners.length === 4
    ? data.calibration_corners
    : (rows.at(-1)?.corners || []);
  courtState = {
    events: data.candidates,
    id: data.summary.id,
    rows,
    corners: savedCorners.map((pt) => [Number(pt[0]), Number(pt[1])]),
    mode: "",
    target: 1,
    points: [],
    start: null,
    bounce: null,
    candidate: null,
    active: null,
    scanning: false,
    busy: false,
    fps: Number(data.meta?.source_fps || data.analysis?.video?.fps || 30),
  };
  const current = courtState;
  const scanButton = $("#scanBall");
  if (scanButton) {
    scanButton.disabled = false;
    const scan = async (resume) => {
      current.scanning = scanButton.disabled = true;
      $("#scanStatus").textContent = "正在读取原片…";
      try {
        const job = await mediaTask(data, "scan", resume, (p) => {
          if (current === courtState) $("#scanStatus").textContent = `扫描中 · ${p}%`;
        });
        if (current !== courtState || state.detail !== data) return;
        current.events = job.candidates || [];
        current.scanning = false;
        renderCandidates();
      } catch (error) {
        if (current === courtState) $("#scanStatus").textContent = error.message;
      } finally {
        current.scanning = false;
        if (current === courtState) scanButton.disabled = false;
      }
    };
    scanButton.onclick = () => scan(false);
    if (data.scan && data.scan.status === "running") scan(true);
  }
  const panel = $("#courtPanel");
  if (panel) {
    panel.hidden = !data.has_video;
    panel.open = false;
    panel.ontoggle = () => {
      selectTool("");
      drawOverlay(true);
    };
  }
  selectTool("");
  showShots();
  loadCourtPresets();
}

export function drawCourt(ctx, w, h, time) {
  const panel = $("#courtPanel");
  if (!courtState || !panel || !panel.open) return;

  const baseLw = Math.max(2, Math.min(w, h) / 280);
  const corners = courtState.corners || [];

  // Draw calibrated singles court outline & perspective 6-zone grid
  if (corners.length >= 2) {
    ctx.save();
    ctx.beginPath();
    ctx.lineWidth = baseLw;
    ctx.strokeStyle = "#63ebff";
    corners.forEach(([x, y], i) => {
      if (i === 0) ctx.moveTo(x * w, y * h);
      else ctx.lineTo(x * w, y * h);
    });
    if (corners.length === 4) ctx.closePath();
    ctx.stroke();

    if (corners.length === 4) {
      const mapPt = solveUnitQuadHomography(corners);
      if (mapPt) {
        ctx.save();
        ctx.strokeStyle = "rgba(99, 235, 255, 0.45)";
        ctx.lineWidth = Math.max(1.2, baseLw * 0.6);
        ctx.setLineDash([6, 5]);
        const segments = [
          [[1 / 3, 0], [1 / 3, 1]],
          [[2 / 3, 0], [2 / 3, 1]],
          [[0, 0.5], [1, 0.5]],
        ];
        for (const [[u1, v1], [u2, v2]] of segments) {
          const p1 = mapPt(u1, v1);
          const p2 = mapPt(u2, v2);
          if (!p1 || !p2) continue;
          ctx.beginPath();
          ctx.moveTo(p1[0] * w, p1[1] * h);
          ctx.lineTo(p2[0] * w, p2[1] * h);
          ctx.stroke();
        }
        ctx.restore();
      }
    }
    ctx.restore();
  }

  // Numbered corner markers (1远左 2远右 3近右 4近左)
  const cornerRadius = Math.max(5, Math.min(w, h) / 110);
  corners.forEach(([x, y], index) => {
    const px = x * w;
    const py = y * h;
    ctx.save();
    ctx.fillStyle = "rgba(6, 16, 13, 0.86)";
    ctx.beginPath();
    ctx.arc(px, py, cornerRadius + 2, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#63ebff";
    ctx.beginPath();
    ctx.arc(px, py, cornerRadius, 0, Math.PI * 2);
    ctx.fill();
    ctx.font = `700 ${Math.max(10, Math.round(cornerRadius * 1.5))}px "Segoe UI", sans-serif`;
    ctx.fillStyle = "#081410";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    ctx.fillText(String(index + 1), px, py + 0.5);
    ctx.fillStyle = "rgba(6, 16, 13, 0.78)";
    const tag = CORNER_LABELS[index] || String(index + 1);
    const tw = ctx.measureText(tag).width + 10;
    const tx = Math.min(Math.max(px + 9, 4), Math.max(4, w - tw - 4));
    const ty = Math.min(Math.max(py - 10, 14), h - 8);
    ctx.fillRect(tx, ty - 11, tw, 16);
    ctx.fillStyle = "#b9f8ff";
    ctx.textAlign = "left";
    ctx.fillText(tag, tx + 5, ty - 2.5);
    ctx.restore();
  });

  // Ball trajectory tail
  const tail = (courtState.points || []).filter((p) => p[0] <= time + 0.01 && p[0] > time - 0.45);
  if (tail.length) {
    ctx.save();
    ctx.beginPath();
    ctx.lineWidth = Math.max(2, baseLw);
    ctx.strokeStyle = "#edff45";
    tail.forEach((p, idx) => {
      const px = p[1] * w;
      const py = p[2] * h;
      if (idx === 0) ctx.moveTo(px, py);
      else ctx.lineTo(px, py);
    });
    ctx.stroke();
    ctx.fillStyle = "#edff45";
    const ptR = Math.max(2.5, Math.min(w, h) / 220);
    for (const p of tail) {
      ctx.beginPath();
      ctx.arc(p[1] * w, p[2] * h, ptR, 0, Math.PI * 2);
      ctx.fill();
    }
    ctx.restore();
  }

  // Distinct start (出球) vs bounce (落地) markers
  const drawPointMark = (mark, color, label) => {
    if (!mark || !Array.isArray(mark.xy)) return;
    const px = mark.xy[0] * w;
    const py = mark.xy[1] * h;
    const r = Math.max(6, Math.min(w, h) / 95);
    ctx.save();
    ctx.strokeStyle = "rgba(6, 16, 13, 0.85)";
    ctx.lineWidth = 4;
    ctx.beginPath();
    ctx.arc(px, py, r, 0, Math.PI * 2);
    ctx.stroke();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2.2;
    ctx.beginPath();
    ctx.arc(px, py, r, 0, Math.PI * 2);
    ctx.moveTo(px - r - 4, py);
    ctx.lineTo(px + r + 4, py);
    ctx.moveTo(px, py - r - 4);
    ctx.lineTo(px, py + r + 4);
    ctx.stroke();
    ctx.font = `700 ${Math.max(11, Math.round(r * 1.45))}px "Segoe UI", sans-serif`;
    const tw = ctx.measureText(label).width + 10;
    const tx = Math.min(Math.max(px + r + 6, 4), Math.max(4, w - tw - 4));
    const ty = Math.min(Math.max(py - 8, 16), h - 6);
    ctx.fillStyle = "rgba(6, 16, 13, 0.82)";
    ctx.fillRect(tx, ty - 12, tw, 17);
    ctx.fillStyle = color;
    ctx.textAlign = "left";
    ctx.textBaseline = "middle";
    ctx.fillText(label, tx + 5, ty - 3);
    ctx.restore();
  };
  drawPointMark(courtState.start, "#54f0a8", "出球");
  drawPointMark(courtState.bounce, "#ff8965", "落地");
}

function updateTargetButtonsInPlace() {
  if (!courtState) return;
  const buttons = $("#targets")?.querySelectorAll("button[data-target-zone]") || [];
  buttons.forEach((btn) => {
    btn.setAttribute("aria-pressed", String(Number(btn.dataset.targetZone) === courtState.target));
  });
}

export function showShots() {
  const stateNow = courtState;
  if (!stateNow) return;
  const rows = stateNow.rows;
  const kind = $("#direction").value;
  renderCandidates();
  $("#comparison").textContent = ["feed", "return"].map((key) => {
    const group = rows.filter((r) => r.kind === key);
    const label = key === "feed" ? "发球机来球" : "个人回球";
    return `${label} · ${group.length} 球${group.length ? ` · 命中 ${Math.round(100 * group.filter((r) => r.hit).length / group.length)}%` : ""}`;
  }).join("　｜　");
  const selected = rows.filter((r) => r.kind === kind).sort((a, b) => a.t1 - b.t1);
  const hits = selected.filter((r) => r.hit).length;
  const targetsEl = $("#targets");
  targetsEl.style.flexDirection = kind === "feed" ? "column-reverse" : "column";
  targetsEl.replaceChildren();
  for (const base of [0, 3]) {
    const row = document.createElement("div");
    for (let i = base; i < base + 3; i += 1) {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.dataset.targetZone = String(i);
      btn.textContent = `${ZONES[i]} · ${selected.filter((r) => r.zone === i).length}`;
      btn.setAttribute("aria-pressed", String(i === stateNow.target));
      btn.onclick = () => {
        stateNow.target = i;
        updateTargetButtonsInPlace();
      };
      row.append(btn);
    }
    targetsEl.append(row);
  }
  $("#shotStats").textContent = selected.length
    ? `各球目标命中 ${hits} / ${selected.length}（${Math.round(100 * hits / selected.length)}%） · 水平均速估算 ${(selected.reduce((s, r) => s + r.speed, 0) / selected.length).toFixed(1)} km/h`
    : "数字为确认落点次数。深区靠近底线，浅区靠近球网。";
  if (selected.length >= 6) {
    const mean = (items) => items.reduce((sum, row) => sum + row.speed, 0) / items.length;
    const diff = mean(selected.slice(-3)) - mean(selected.slice(0, 3));
    $("#shotStats").textContent += ` · 末 3 球较前 3 球 ${diff > 0 ? "+" : ""}${diff.toFixed(1)} km/h`;
  }
  const player = getPlayer();
  const logEl = $("#shotLog");
  logEl.replaceChildren();
  for (const r of selected.slice().reverse()) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.textContent = `${r.t1.toFixed(2)} s   ${ZONES[r.target]} → ${ZONES[r.zone] || "目标半场外"}   ${r.speed} km/h`;
    btn.onclick = () => {
      if (player) {
        player.pause();
        player.currentTime = r.t1;
      }
    };
    logEl.append(btn);
  }
  const undoBtn = $("#undoShot");
  if (undoBtn) {
    undoBtn.disabled = !rows.length || Boolean(stateNow.busy);
    undoBtn.textContent = rows.length ? `撤销末球 · ${rows.at(-1).kind === "feed" ? "来球" : "回球"}` : "撤销末球";
  }
  syncCourtToolButtons();
}

async function courtRequest(action, body) {
  const current = courtState;
  if (!current || current.busy) return;
  current.busy = true;
  syncCourtToolButtons();
  const undoBtn = $("#undoShot");
  const saveBtn = $("#saveShot");
  if (undoBtn) undoBtn.disabled = true;
  if (saveBtn) saveBtn.disabled = true;
  try {
    const result = await api(`/api/sessions/${encodeURIComponent(current.id)}/${action}`, { method: "POST", body });
    if (current !== courtState) return;
    if (action === "track") {
      const pts = Array.isArray(result.points) ? result.points : [];
      current.points = pts;
      current.candidate = result.candidate ?? null;
      selectTool("");
      if (pts.length < 3) {
        $("#courtStatus").textContent = "追踪不足，请换帧重选或手动标记。";
      } else {
        $("#courtStatus").textContent = `追踪 ${pts.length} 帧 · ${result.candidate ? "请复核疑似落点" : "请手动确认落点"}`;
        const player = getPlayer();
        if (player && Array.isArray(pts[0]) && Number.isFinite(Number(pts[0][0]))) {
          player.currentTime = Number(pts[0][0]);
          const slowBtn = $('[data-speed="0.25"]');
          if (slowBtn) slowBtn.click();
          player.play().catch(() => {});
        }
      }
      drawOverlay(true);
    } else if (action === "calibrate") {
      if (Array.isArray(result.corners)) {
        current.corners = result.corners.map((pt) => [Number(pt[0]), Number(pt[1])]);
        if (state.detail && state.detail.summary?.id === current.id) {
          state.detail.calibration_corners = result.corners;
        }
      }
      if (result.footwork && state.detail && state.detail.summary?.id === current.id) {
        state.detail.footwork = result.footwork;
        renderFootwork(result.footwork);
      }
      selectTool("");
      toast(result.footwork && result.footwork.available
        ? "球场四角已保存，本地跑动与步法估算已更新。"
        : "球场四角已保存。");
    } else {
      current.active = null;
      current.rows = Array.isArray(result.rows) ? result.rows : [];
      current.start = current.bounce = current.candidate = null;
      current.points = [];
      if (state.detail && state.detail.summary?.id === current.id) {
        state.detail.court = current.rows;
        if (current.corners.length === 4) {
          state.detail.calibration_corners = current.corners.map((pt) => [...pt]);
        }
        if (result.footwork) {
          state.detail.footwork = result.footwork;
          renderFootwork(result.footwork);
        }
      }
      selectTool("");
      showShots();
    }
  } catch (error) {
    toast(error.message, "error");
  } finally {
    if (current === courtState) current.busy = false;
    if (saveBtn) saveBtn.disabled = false;
    if (undoBtn && courtState) undoBtn.disabled = !courtState.rows.length;
    syncCourtToolButtons();
  }
}

export function bindCourtEvents() {
  const overlay = getOverlay();
  const player = getPlayer();
  if (overlay && player) {
    overlay.addEventListener("click", (event) => {
      if (!courtState || !courtState.mode || courtState.busy) return;
      const rect = overlay.getBoundingClientRect();
      if (!rect.width || !rect.height) return;
      const box = getVideoContentRect(player);
      let nx;
      let ny;
      if (box && box.rw > 0 && box.rh > 0) {
        nx = (event.clientX - rect.left - box.ox) / box.rw;
        ny = (event.clientY - rect.top - box.oy) / box.rh;
      } else {
        nx = (event.clientX - rect.left) / rect.width;
        ny = (event.clientY - rect.top) / rect.height;
      }
      const xy = [Math.max(0, Math.min(1, nx)), Math.max(0, Math.min(1, ny))];
      const mode = courtState.mode;
      const t = player.currentTime;
      if (mode === "corner") {
        if (courtState.corners.length >= 4) courtState.corners = [];
        courtState.corners.push(xy);
        selectTool(courtState.corners.length < 4 ? "corner" : "");
      } else if (mode === "seed") {
        selectTool("");
        courtRequest("track", { seed: xy, time: t });
      } else {
        courtState[mode] = { xy, t };
        selectTool("");
      }
    });
  }

  const on = (selector, handler) => {
    const el = $(selector);
    if (el) el.addEventListener("click", handler);
  };
  on("#calibrate", () => {
    if (!courtState) return;
    courtState.corners = [];
    selectTool("corner");
  });
  on("#undoCornerBtn", () => {
    if (!courtState || !courtState.corners.length) return;
    courtState.corners.pop();
    selectTool("corner");
  });
  on("#saveCalibrateBtn", () => {
    if (!courtState || courtState.corners.length !== 4) {
      toast("请先完成球场四个角点标定。", "error");
      return;
    }
    courtRequest("calibrate", { corners: courtState.corners });
  });
  const presetSel = $("#courtPresetSelect");
  if (presetSel) presetSel.addEventListener("change", syncCourtToolButtons);
  on("#applyCourtPresetBtn", () => {
    if (!courtState || !presetSel || !presetSel.value) return;
    const preset = courtPresets.find((p) => p.id === presetSel.value);
    if (!preset || !Array.isArray(preset.corners) || preset.corners.length !== 4) return;
    courtState.corners = preset.corners.map((pt) => [Number(pt[0]), Number(pt[1])]);
    drawOverlay(true);
    courtRequest("calibrate", { corners: courtState.corners });
  });
  on("#saveCourtPresetBtn", async () => {
    if (!courtState || courtState.corners.length !== 4) {
      toast("请先标定球场四角后再保存为模板。", "error");
      return;
    }
    const input = $("#courtPresetName");
    const name = (input ? input.value : "").trim() || `常用机位 ${new Date().toISOString().slice(0, 10)}`;
    try {
      const data = await api("/api/court-presets", {
        method: "POST",
        body: { name, corners: courtState.corners, scene: state.detail?.summary?.scene || "unspecified" },
      });
      renderCourtPresets(data.presets || []);
      if (presetSel && data.preset?.id) presetSel.value = data.preset.id;
      if (input) input.value = "";
      syncCourtToolButtons();
      toast(`已保存机位模板「${data.preset?.name || name}」，下次同机位可一键套用。`);
    } catch (error) {
      toast(error.message, "error");
    }
  });
  on("#deleteCourtPresetBtn", async () => {
    if (!presetSel || !presetSel.value) return;
    try {
      const data = await api("/api/court-presets/delete", { method: "POST", body: { id: presetSel.value } });
      renderCourtPresets(data.presets || []);
      toast("已删除选中的机位模板。");
    } catch (error) {
      toast(error.message, "error");
    }
  });
  on("#startMark", () => selectTool("start"));
  on("#endMark", () => selectTool("bounce"));
  on("#seed", () => selectTool("seed"));
  const dir = $("#direction");
  if (dir) dir.addEventListener("change", showShots);
  on("#candidate", () => {
    if (!courtState || courtState.candidate === null || !player) return;
    player.pause();
    player.currentTime = courtState.candidate;
    drawOverlay(true);
  });
  for (const step of [-1, 1]) {
    on(step < 0 ? "#prevFrame" : "#nextFrame", () => {
      if (!courtState || !player) return;
      player.pause();
      const duration = Number.isFinite(player.duration) && player.duration > 0 ? player.duration : Infinity;
      player.currentTime = Math.max(0, Math.min(duration, player.currentTime + step / courtState.fps));
      drawOverlay(true);
    });
  }
  on("#saveShot", () => {
    if (!courtState) return;
    const { corners, start, bounce, target } = courtState;
    if (corners.length !== 4 || !start || !bounce) {
      toast("请完成四角、出球和落地标记。", "error");
      return;
    }
    courtRequest("court", {
      corners,
      start: start.xy,
      bounce: bounce.xy,
      t0: start.t,
      t1: bounce.t,
      target,
      kind: $("#direction").value,
    });
  });
  on("#undoShot", () => courtRequest("undo", {}));
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && courtState && courtState.mode) {
      selectTool("");
    }
  });
}
