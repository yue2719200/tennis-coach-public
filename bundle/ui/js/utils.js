import { $ } from "./state.js";

export function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (ch) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[ch]));
}

export function fmtNum(value, digits = 1) {
  if (value === null || value === undefined || value === "" || Number.isNaN(Number(value))) return "—";
  return Number(value).toFixed(digits);
}

export function fmtTime(seconds) {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) return "--:--";
  const total = Math.max(0, Number(seconds));
  const minutes = Math.floor(total / 60);
  const secs = Math.floor(total % 60);
  return `${String(minutes).padStart(2, "0")}:${String(secs).padStart(2, "0")}`;
}

export function fmtTimePrecise(seconds) {
  if (seconds === null || seconds === undefined || Number.isNaN(Number(seconds))) return "00:00.00";
  const total = Math.max(0, Number(seconds));
  const minutes = Math.floor(total / 60);
  const rem = total - minutes * 60;
  return `${String(minutes).padStart(2, "0")}:${rem.toFixed(2).padStart(5, "0")}`;
}

export function strokeTone(stroke) {
  return ["forehand", "backhand", "serve", "random"].find((key) => String(stroke || "").startsWith(key)) || "other";
}

export function prefersReducedMotion() {
  return window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

export function animateCount(element, target, format = (value) => String(Math.round(value)), duration = 850) {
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

export function formatDate(iso) {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return String(iso).slice(0, 16).replace("T", " ");
  return date.toLocaleString("zh-CN", { month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hour12: false });
}

export function toast(message, type = "info") {
  const node = $("#toast");
  if (!node) return;
  node.textContent = message;
  node.className = `toast show ${type === "error" ? "error" : ""}`;
  clearTimeout(node._timer);
  node._timer = setTimeout(() => { node.className = "toast"; }, 4200);
}

export async function api(path, options = {}) {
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

export function fileUrl(sessionId, relative) {
  return `/api/sessions/${encodeURIComponent(sessionId)}/file/${String(relative).split("/").map(encodeURIComponent).join("/")}`;
}

export function fileDate(file) {
  const modified = new Date(file.lastModified || Date.now());
  return new Date(modified - modified.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

export function fileSizeText(bytes) {
  return `${(Number(bytes || 0) / 1024 / 1024).toFixed(1)} MB`;
}

export async function writeClipboardText(text) {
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
