import { $ } from "./state.js";
import { api, esc, fileSizeText, fmtNum, toast } from "./utils.js";

let pollTimer = null;
let onImportDrafts = async () => {};

export function configureLanHooks({ importPreparedDrafts }) {
  if (typeof importPreparedDrafts === "function") onImportDrafts = importPreparedDrafts;
}

function stopPoll() {
  if (pollTimer) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function formatCountdown(sec) {
  const s = Math.max(0, Number(sec || 0));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
}

function renderLanState(data) {
  const qrBox = $("#lanQrBox");
  const pinEl = $("#lanPinCode");
  const urlEl = $("#lanUrlText");
  const timerEl = $("#lanCountdown");
  const toggleBtn = $("#lanToggleBtn");
  const listEl = $("#lanReceivedList");
  const importBtn = $("#lanImportBtn");
  if (!qrBox || !pinEl || !urlEl) return;

  const active = Boolean(data?.active);
  const received = Array.isArray(data?.received) ? data.received : [];
  if (active) {
    qrBox.innerHTML = data.qr_svg || "";
    pinEl.textContent = data.pin || "——————";
    urlEl.textContent = data.url || "";
    if (timerEl) timerEl.textContent = `剩余自动关闭：${formatCountdown(data.expires_in_s)}`;
    if (toggleBtn) {
      toggleBtn.textContent = "立即关闭接收";
      toggleBtn.dataset.active = "1";
    }
  } else {
    qrBox.innerHTML = '<div class="lan-qr-placeholder">点击下方「开启接收」生成临时二维码</div>';
    pinEl.textContent = "未开启";
    urlEl.textContent = "默认仅限 127.0.0.1 本机访问，开启后才临时监听局域网传片端口。";
    if (timerEl) timerEl.textContent = "已关闭 · 零端口暴露";
    if (toggleBtn) {
      toggleBtn.textContent = "开启局域网接收";
      toggleBtn.dataset.active = "0";
    }
  }

  if (listEl) {
    if (!received.length) {
      listEl.innerHTML = '<p class="muted small">还没有收到手机传来的视频。扫码后在手机选择视频发送，这里会自动刷新。</p>';
    } else {
      listEl.innerHTML = received.map((item, idx) => `<div class="lan-received-item">
        <span>${String(idx + 1).padStart(2, "0")}</span>
        <div><b>${esc(item.name || "视频")}</b><small>${fmtNum(item.duration_s, 1)} 秒 · ${fileSizeText(item.size)} · ${esc(item.received_at?.slice(11) || "")}</small></div>
      </div>`).join("");
    }
  }
  if (importBtn) {
    importBtn.disabled = !received.length;
    importBtn.textContent = received.length ? `导入 ${received.length} 个视频到分析队列 →` : "暂无可导入视频";
  }
}

async function pollLan() {
  const modal = $("#lanModal");
  if (!modal || modal.classList.contains("hidden")) {
    stopPoll();
    return;
  }
  try {
    const data = await api("/api/lan/status");
    renderLanState(data);
    if (data.active) {
      pollTimer = setTimeout(pollLan, 2000);
    } else {
      stopPoll();
    }
  } catch (_) {
    stopPoll();
  }
}

export async function openLanModal() {
  const modal = $("#lanModal");
  if (!modal) return;
  modal.classList.remove("hidden");
  try {
    let data = await api("/api/lan/status");
    if (!data.active) {
      data = await api("/api/lan/start", { method: "POST", body: {} });
    }
    renderLanState(data);
    stopPoll();
    pollTimer = setTimeout(pollLan, 2000);
  } catch (error) {
    toast(`无法开启手机传片：${error.message}`, "error");
    renderLanState({ active: false, received: [] });
  }
}

export function closeLanModal() {
  stopPoll();
  const modal = $("#lanModal");
  if (modal) modal.classList.add("hidden");
}

export async function toggleLanServer() {
  const btn = $("#lanToggleBtn");
  if (!btn) return;
  const active = btn.dataset.active === "1";
  btn.disabled = true;
  try {
    const data = await api(active ? "/api/lan/stop" : "/api/lan/start", { method: "POST", body: {} });
    renderLanState(data);
    stopPoll();
    if (data.active) {
      pollTimer = setTimeout(pollLan, 2000);
      toast("已开启局域网手机传片（15 分钟无操作自动关闭）。");
    } else {
      toast("已关闭局域网接收端口。");
    }
  } catch (error) {
    toast(error.message, "error");
  } finally {
    btn.disabled = false;
  }
}

export async function importLanDrafts() {
  const btn = $("#lanImportBtn");
  if (!btn) return;
  btn.disabled = true;
  try {
    const data = await api("/api/lan/consume", { method: "POST", body: {} });
    const drafts = Array.isArray(data.drafts) ? data.drafts : [];
    renderLanState(data);
    if (!drafts.length) {
      toast("还没有可导入的手机视频。", "error");
      return;
    }
    closeLanModal();
    await onImportDrafts(drafts);
    toast(`已导入 ${drafts.length} 个手机视频，请确认场景与框选范围后开始分析。`);
  } catch (error) {
    toast(`导入失败：${error.message}`, "error");
  } finally {
    btn.disabled = false;
  }
}

export function bindLanEvents() {
  const openBtn = $("#openLanUploadBtn");
  if (openBtn) {
    openBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      openLanModal();
    });
  }
  const closeBtn = $("#lanCloseBtn");
  if (closeBtn) closeBtn.addEventListener("click", closeLanModal);
  const toggleBtn = $("#lanToggleBtn");
  if (toggleBtn) toggleBtn.addEventListener("click", toggleLanServer);
  const importBtn = $("#lanImportBtn");
  if (importBtn) importBtn.addEventListener("click", importLanDrafts);
  const modal = $("#lanModal");
  if (modal) {
    modal.addEventListener("click", (event) => {
      if (event.target === modal) closeLanModal();
    });
  }
}
