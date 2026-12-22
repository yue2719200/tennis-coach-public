import { $, state } from "./state.js";
import { api, toast } from "./utils.js";

export async function loadSettings() {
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

export async function pickFolder() {
  const button = $("#pickFolderBtn");
  button.disabled = true;
  button.textContent = "请选择…";
  try {
    const data = await api("/api/pick-folder", { method: "POST", body: { title: "选择网球训练记录保存目录" } });
    if (data.path) $("#recordsDir").value = data.path;
  } catch (error) {
    toast(`无法打开文件夹选择器：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = "浏览…";
  }
}

export async function saveSettings(onReloadSessions) {
  const button = $("#saveSettingsBtn");
  const path = $("#recordsDir").value.trim();
  if (!path) { toast("请填写记录文件夹路径。", "error"); return; }
  button.disabled = true;
  button.textContent = "正在保存…";
  try {
    const data = await api("/api/settings", { method: "POST", body: { records_dir: path, migrate: $("#migrateRecords").checked } });
    await loadSettings();
    await onReloadSessions();
    $("#resetFilter").click();
    $("#migrateRecords").checked = false;
    $("#libraryResult").textContent = "当前库识别到 " + state.sessions.length + " 条记录。" + (state.sessions.length ? "打开训练记录查看。" : "请核对每个子文件夹是否有 analysis.json 或 session.json。");
    toast(data.migrated > 0 ? `设置已保存，并复制了 ${data.migrated} 条旧记录。` : "设置已保存，之后的分析会保存到新目录。");
  } catch (error) {
    toast(error.message, "error");
  } finally {
    button.disabled = false;
    button.textContent = "保存并扫描记录";
  }
}

export async function pickCloudFolder() {
  const button = $("#pickCloudFolderBtn");
  button.disabled = true;
  button.textContent = "请选择…";
  try {
    const data = await api("/api/pick-folder", { method: "POST", body: { title: "选择云端 GPU 队列同步文件夹（如 TennisCoach）" } });
    if (data.path) $("#cloudDir").value = data.path;
  } catch (error) {
    toast(`无法打开文件夹选择器：${error.message}`, "error");
  } finally {
    button.disabled = false;
    button.textContent = "浏览…";
  }
}

export async function saveCloudSettings() {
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

export async function openCloudFolder() {
  try {
    await api("/api/open-cloud-folder", { method: "POST", body: {} });
    toast("已打开云端队列目录。");
  } catch (error) {
    toast(`无法打开云端目录：${error.message}`, "error");
  }
}

export async function openRecordsFolder() {
  try {
    await api("/api/open-folder", { method: "POST", body: {} });
    toast("已打开当前记录目录。");
  } catch (error) {
    toast(`无法打开目录：${error.message}`, "error");
  }
}

export function updateUninstallButton() {
  const deleteRecords = $("#uninstallDeleteRecords").checked;
  $("#confirmUninstallBtn").textContent = deleteRecords ? "彻底卸载并删除记录" : "确认卸载";
}

export function openUninstallModal() {
  $("#uninstallDeleteRecords").checked = false;
  const current = (state.settings && state.settings.records_dir) || $("#currentRecordsPath").textContent || "—";
  $("#uninstallRecordsPath").textContent = current;
  $("#confirmUninstallBtn").disabled = false;
  updateUninstallButton();
  $("#uninstallModal").classList.remove("hidden");
  $("#uninstallCancelBtn").focus();
}

export function closeUninstallModal() {
  if ($("#confirmUninstallBtn").disabled) return;
  $("#uninstallModal").classList.add("hidden");
}

export async function confirmUninstall() {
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
