import { $, $$, BONES, state } from "./state.js";
import { fmtTimePrecise } from "./utils.js";

let courtDrawHook = null;

export function registerCourtDraw(fn) {
  courtDrawHook = fn;
}

export function getVideoContentRect(video) {
  const rect = video.getBoundingClientRect();
  const vw = video.videoWidth;
  const vh = video.videoHeight;
  if (!rect.width || !rect.height || !vw || !vh) return null;
  const scale = Math.min(rect.width / vw, rect.height / vh);
  const rw = vw * scale;
  const rh = vh * scale;
  return {
    cw: rect.width,
    ch: rect.height,
    ox: (rect.width - rw) / 2,
    oy: (rect.height - rh) / 2,
    rw,
    rh,
    vw,
    vh,
  };
}

function samplePoseAt(samples, time) {
  if (!samples || !samples.length) return null;
  let low = 0;
  let high = samples.length - 1;
  while (low < high) {
    const mid = (low + high) >> 1;
    if (samples[mid].t < time) low = mid + 1;
    else high = mid;
  }
  const b = samples[low];
  const a = low > 0 ? samples[low - 1] : null;
  if (a && b && a.pose && b.pose && a.t <= time && time <= b.t) {
    const dt = b.t - a.t;
    if (dt > 1e-4 && dt <= 0.14) {
      const alpha = (time - a.t) / dt;
      const len = Math.min(a.pose.length, b.pose.length);
      const interp = new Array(len);
      for (let i = 0; i < len; i += 1) {
        const pa = a.pose[i];
        const pb = b.pose[i];
        if (pa && pb && pa[2] >= 0.3 && pb[2] >= 0.3) {
          interp[i] = [
            pa[0] + (pb[0] - pa[0]) * alpha,
            pa[1] + (pb[1] - pa[1]) * alpha,
            Math.min(pa[2], pb[2]),
          ];
        } else {
          interp[i] = alpha < 0.5 ? pa : pb;
        }
      }
      return { t: time, pose: interp, id: `${a.t}:${b.t}:${Math.round(alpha * 10)}` };
    }
  }
  const best = (a && Math.abs(a.t - time) < Math.abs(b.t - time)) ? a : b;
  if (!best || Math.abs(best.t - time) > 0.12 || !best.pose) return null;
  return { t: best.t, pose: best.pose, id: String(best.t) };
}

export function updateTimecodeAndTimeline() {
  const video = $("#detailVideo");
  if (!video) return;
  const t = Number(video.currentTime || 0);
  const dur = Number(video.duration || 0);
  const code = $("#videoTimecode");
  if (code) code.textContent = `${fmtTimePrecise(t)} / ${dur > 0 ? fmtTimePrecise(dur) : "--:--.--"}`;
  const buttons = $$("#swingTimeline button[data-seek]");
  if (!buttons.length) return;
  let activeBtn = null;
  let bestDist = 0.6;
  for (const btn of buttons) {
    const target = Number(btn.dataset.seek);
    const dist = Math.abs(target - t);
    if (dist < bestDist) {
      bestDist = dist;
      activeBtn = btn;
    }
  }
  for (const btn of buttons) {
    btn.classList.toggle("active", btn === activeBtn);
  }
}

export function drawOverlay(force = false) {
  const video = $("#detailVideo");
  const canvas = $("#detailCanvas");
  if (!video || !canvas) return;
  const ctx = canvas.getContext("2d");
  const box = getVideoContentRect(video);
  if (!box) {
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    state.overlayLastKey = "";
    return;
  }
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const bw = Math.max(1, Math.round(box.cw * dpr));
  const bh = Math.max(1, Math.round(box.ch * dpr));
  const resized = canvas.width !== bw || canvas.height !== bh;
  const showSkel = Boolean($("#showSkeleton") && $("#showSkeleton").checked);
  const samples = (state.tracking && state.tracking.samples) || [];
  const sample = showSkel ? samplePoseAt(samples, video.currentTime) : null;
  const courtOpen = Boolean($("#courtPanel") && $("#courtPanel").open);
  const drawKey = `${bw}x${bh}|${showSkel ? 1 : 0}|${sample ? sample.id : "none"}|${courtOpen ? Math.round(video.currentTime * 60) : 0}`;
  if (!force && !resized && drawKey === state.overlayLastKey) {
    updateTimecodeAndTimeline();
    return;
  }
  state.overlayLastKey = drawKey;
  if (resized) {
    canvas.width = bw;
    canvas.height = bh;
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, box.cw, box.ch);
  ctx.save();
  ctx.translate(box.ox, box.oy);
  if (courtDrawHook) courtDrawHook(ctx, box.rw, box.rh, video.currentTime);
  if (showSkel && sample && Array.isArray(sample.pose)) {
    const pose = sample.pose;
    const hand = (state.detail && state.detail.coaching && state.detail.coaching.racket_hand) || "right";
    const dominant = hand === "left" ? [11, 13, 15] : [12, 14, 16];
    const lw = Math.max(2, Math.min(box.rw, box.rh) / 180);
    ctx.lineCap = "round";
    for (const [a, b] of BONES) {
      if (!pose[a] || !pose[b] || pose[a][2] < 0.3 || pose[b][2] < 0.3) continue;
      const x1 = pose[a][0] * box.rw;
      const y1 = pose[a][1] * box.rh;
      const x2 = pose[b][0] * box.rw;
      const y2 = pose[b][1] * box.rh;
      // Dark outer halo improves legibility on bright outdoor courts and light clothing
      ctx.lineWidth = lw + 2.5;
      ctx.strokeStyle = "rgba(6, 16, 13, 0.68)";
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();
      const active = dominant.includes(a) && dominant.includes(b);
      ctx.lineWidth = lw;
      ctx.strokeStyle = active ? "#d7ff64" : "#72e4c1";
      ctx.beginPath();
      ctx.moveTo(x1, y1);
      ctx.lineTo(x2, y2);
      ctx.stroke();
    }
    const rad = Math.max(2.8, lw * 1.15);
    for (const point of pose) {
      if (!point || point[2] < 0.3) continue;
      const x = point[0] * box.rw;
      const y = point[1] * box.rh;
      ctx.fillStyle = "rgba(6, 16, 13, 0.72)";
      ctx.beginPath();
      ctx.arc(x, y, rad + 1.2, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#ffffff";
      ctx.beginPath();
      ctx.arc(x, y, rad, 0, Math.PI * 2);
      ctx.fill();
    }
  }
  ctx.restore();
  updateTimecodeAndTimeline();
}

export function stopVideoOverlay() {
  const video = $("#detailVideo");
  if (state.overlayRaf) {
    cancelAnimationFrame(state.overlayRaf);
    state.overlayRaf = null;
  }
  if (video && state.overlayVideoCb && typeof video.cancelVideoFrameCallback === "function") {
    try { video.cancelVideoFrameCallback(state.overlayVideoCb); } catch (_) { /* ignore */ }
    state.overlayVideoCb = null;
  }
}

export function stepVideoFrame(delta) {
  const video = $("#detailVideo");
  if (!video || !state.detail || !state.detail.has_video) return;
  video.pause();
  const fps = Number(state.detail.meta?.source_fps || state.detail.analysis?.video?.fps || 30);
  const step = 1 / Math.max(10, Math.min(240, fps));
  const duration = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : Infinity;
  const next = Math.max(0, Math.min(duration, video.currentTime + delta * step));
  video.currentTime = next;
  drawOverlay(true);
}

export function setupVideoOverlay() {
  const video = $("#detailVideo");
  if (!video) return;
  stopVideoOverlay();
  state.overlayLastKey = "";
  const scheduleNext = () => {
    if (video.paused || video.ended || state.view !== "detail") return;
    if (typeof video.requestVideoFrameCallback === "function") {
      state.overlayVideoCb = video.requestVideoFrameCallback(() => {
        state.overlayVideoCb = null;
        drawOverlay(false);
        scheduleNext();
      });
    } else {
      state.overlayRaf = requestAnimationFrame(() => {
        state.overlayRaf = null;
        drawOverlay(false);
        scheduleNext();
      });
    }
  };
  video.onplay = () => { stopVideoOverlay(); drawOverlay(true); scheduleNext(); };
  video.onpause = () => { stopVideoOverlay(); drawOverlay(true); };
  video.onended = () => { stopVideoOverlay(); drawOverlay(true); };
  video.onseeked = () => drawOverlay(true);
  video.ontimeupdate = () => {
    if (video.paused) drawOverlay(false);
    else updateTimecodeAndTimeline();
  };
  video.onloadedmetadata = () => drawOverlay(true);
  $$(".speed-btn[data-speed]").forEach((button) => {
    button.classList.toggle("active", Number(button.dataset.speed) === video.playbackRate);
    button.onclick = () => {
      video.playbackRate = Number(button.dataset.speed);
      $$(".speed-btn[data-speed]").forEach((item) => item.classList.toggle("active", item === button));
    };
  });
  drawOverlay(true);
}

export function seekTo(seconds, { play = false } = {}) {
  const video = $("#detailVideo");
  if (!video || !state.detail || !state.detail.has_video) return;
  const target = Math.max(0, Number(seconds) || 0);
  const duration = Number.isFinite(video.duration) && video.duration > 0 ? video.duration : target;
  video.currentTime = Math.min(target, duration);
  if (play) video.play().catch(() => {});
  else video.pause();
  drawOverlay(true);
  video.scrollIntoView({ behavior: "smooth", block: "center" });
}
