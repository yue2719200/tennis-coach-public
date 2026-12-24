"""Local Tennis Coach Studio: a private browser UI and analysis job runner."""

import argparse
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from logging.handlers import RotatingFileHandler
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
import webbrowser

import cv2

import app_version
import coach_report
import image_files
import court
import playback
import ball_scan
import coaching
import footwork
import insights
import cloud_queue
import gpt_coach
import lan_upload

HERE = Path(__file__).resolve().parent
APP_DIR = HERE.parent
UI_DIR = APP_DIR / "ui"
APP_VERSION = app_version.APP_VERSION
VIDEO_SUFFIXES = (".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm")
DATA_HOME = Path(os.environ.get("TENNIS_COACH_HOME") or (Path(os.environ.get("LOCALAPPDATA") or str(Path.home())) / "TennisCoach"))
CONFIG_PATH = DATA_HOME / "config.json"
DELETED_RECORDS_PATH = DATA_HOME / "deleted_records.json"
COACH_PROFILE_PATH = DATA_HOME / "coach_profile.json"
COURT_PRESETS_PATH = DATA_HOME / "court_presets.json"
DEFAULT_RECORDS_DIR = DATA_HOME / "Results"
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
LOG = logging.getLogger("tennis_coach")

CONFIG_LOCK = threading.RLock()
JOBS_LOCK = threading.RLock()
SESSION_LOCKS_GUARD = threading.Lock()
SESSION_LOCKS = {}
ACTIVE_WRITES_LOCK = threading.Lock()
ACTIVE_WRITES = 0
SESSION_CACHE_LOCK = threading.RLock()
SESSION_CACHE = {}
JOBS = {}
DRAFTS = {}


def _session_lock(session_id):
    with SESSION_LOCKS_GUARD:
        lock = SESSION_LOCKS.get(session_id)
        if lock is None:
            lock = threading.RLock()
            SESSION_LOCKS[session_id] = lock
        return lock


def _invalidate_session_cache(session_dir=None):
    with SESSION_CACHE_LOCK:
        if session_dir is None:
            SESSION_CACHE.clear()
        else:
            SESSION_CACHE.pop(str(Path(session_dir).resolve()), None)


def training_date(value):
    if not value:
        return datetime.now().date().isoformat()
    return datetime.strptime(value, "%Y-%m-%d").date().isoformat()


def archive_info(row, folder):
    row["id"] = folder.name
    fallback = str(row.get("created_at") or "")[:10]
    try:
        fallback = datetime.strptime(folder.name[:15], "%Y%m%d-%H%M%S").date().isoformat()
    except ValueError:
        pass
    if not row.get("training_date") or not (folder / "session_meta.json").exists():
        row["training_date"] = fallback
    if row.get("scene") not in coaching.SCENE_LABELS:
        row["scene"] = "unspecified"
        row["scene_label"] = coaching.SCENE_LABELS["unspecified"]
    first_strip = next((p.name for p in sorted(folder.glob("strip_s*.jpg"))), None)
    row["thumbnail"] = bool(first_strip)
    row["thumbnail_file"] = first_strip
    return row



def _read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def _write_json(path, data):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def _atomic_json(path, data):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def _is_within(child, parent):
    try:
        Path(child).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


def _records_dir():
    with CONFIG_LOCK:
        config = _read_json(CONFIG_PATH, {}) or {}
        raw = config.get("records_dir") or str(DEFAULT_RECORDS_DIR)
        path = Path(os.path.expandvars(str(raw))).expanduser()
        if not path.is_absolute():
            path = DEFAULT_RECORDS_DIR
        return path


def _update_config(updates):
    with CONFIG_LOCK:
        DATA_HOME.mkdir(parents=True, exist_ok=True)
        config = _read_json(CONFIG_PATH, {}) or {}
        config.update(updates)
        config["updated_at"] = datetime.now().isoformat(timespec="seconds")
        _atomic_json(CONFIG_PATH, config)


def _save_records_dir(path):
    _update_config({"records_dir": str(path)})


def _deleted_records():
    with CONFIG_LOCK:
        data = _read_json(DELETED_RECORDS_PATH, {}) or {}
        return data if isinstance(data, dict) else {}


def _mark_record_deleted(session_id):
    with CONFIG_LOCK:
        data = _deleted_records()
        data[session_id] = datetime.now().isoformat(timespec="seconds")
        DATA_HOME.mkdir(parents=True, exist_ok=True)
        _atomic_json(DELETED_RECORDS_PATH, data)


def _cloud_dir():
    with CONFIG_LOCK:
        config = _read_json(CONFIG_PATH, {}) or {}
        raw = config.get("cloud_dir")
        if not raw:
            return None
        path = Path(os.path.expandvars(str(raw))).expanduser()
        return path if path.is_absolute() else None


def _save_cloud_dir(path):
    _update_config({"cloud_dir": str(path) if path else ""})


def _ensure_records_dir():
    path = _records_dir()
    path.mkdir(parents=True, exist_ok=True)
    return path


def _validate_records_dir(raw):
    raw = str(raw or "").strip().strip('"')
    if not raw:
        raise ValueError("请输入记录文件夹路径。")
    path = Path(os.path.expandvars(raw)).expanduser()
    if not path.is_absolute():
        raise ValueError("请输入绝对路径，例如 D:\\TennisCoach\\Records。")
    if path == Path(path.anchor):
        raise ValueError("请选择磁盘下的具体文件夹，不要直接使用磁盘根目录。")
    if path.exists() and not path.is_dir():
        raise ValueError("这个路径是一个文件，请选择文件夹。")
    resolved = path.resolve()
    if _is_within(resolved, APP_DIR):
        raise ValueError("记录目录不能放在程序安装目录里，请选择其他文件夹或另一个磁盘。")
    try:
        resolved.mkdir(parents=True, exist_ok=True)
        probe = resolved / f".tc-write-{uuid.uuid4().hex}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        raise ValueError(f"这个文件夹无法写入：{exc}") from exc
    return resolved


def _validate_cloud_dir(raw):
    raw = str(raw or "").strip().strip('"')
    if not raw:
        return None
    path = Path(os.path.expandvars(raw)).expanduser()
    if not path.is_absolute():
        raise ValueError("请输入云端队列文件夹的绝对路径。")
    if path == Path(path.anchor):
        raise ValueError("请选择具体的同步文件夹，不要直接使用磁盘根目录。")
    if path.exists() and not path.is_dir():
        raise ValueError("这个路径是一个文件，请选择文件夹。")
    resolved = path.resolve()
    if _is_within(resolved, APP_DIR):
        raise ValueError("云端队列目录不能放在程序安装目录里。")
    records = _ensure_records_dir().resolve()
    if _is_within(resolved, records) or _is_within(records, resolved):
        raise ValueError("云端队列目录不能和训练记录目录重叠。")
    try:
        resolved.mkdir(parents=True, exist_ok=True)
        entries = {
            child.name for child in resolved.iterdir()
            if child.name not in ("desktop.ini",) and not child.name.startswith(".")
        }
        if entries and not entries.issubset({"inbox", "outbox", "working", "failed", "runtime"}):
            raise ValueError("请选择空文件夹或专用的 TennisCoach 队列文件夹，避免和同步盘其他文件混放。")
        probe = resolved / f".tc-write-{uuid.uuid4().hex}.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except ValueError:
        raise
    except OSError as exc:
        raise ValueError(f"这个云端文件夹无法写入：{exc}") from exc
    cloud_queue.ensure_layout(resolved)
    return resolved


def _disk_free_gb(path):
    try:
        return round(shutil.disk_usage(str(path)).free / (1024 ** 3), 1)
    except OSError:
        return None


def _check_disk_space(target_dir, needed_bytes):
    """Ensure sufficient disk headroom (at least 2x incoming file or 200 MB) before writing."""
    try:
        free = shutil.disk_usage(str(target_dir)).free
    except OSError:
        return
    required = max(int(needed_bytes) * 2, 200 * 1024 * 1024)
    if free < required:
        free_mb = round(free / (1024 * 1024))
        req_mb = round(required / (1024 * 1024))
        raise ValueError(f"当前记录磁盘剩余空间不足（约 {free_mb} MB，建议至少预留 {req_mb} MB），请清理空间或在设置中更换目录。")


def _load_court_presets():
    with CONFIG_LOCK:
        raw = _read_json(COURT_PRESETS_PATH, [])
        if not isinstance(raw, list):
            return []
        out = []
        for item in raw:
            if isinstance(item, dict) and item.get("id") and item.get("name") and isinstance(item.get("corners"), list) and len(item["corners"]) == 4:
                out.append(item)
        return out


def _save_court_preset(name, corners, scene="unspecified"):
    title = str(name or "").strip()[:48]
    if not title:
        raise ValueError("请输入机位模板名称（例如：固定底线后方机位）。")
    valid_corners = court.validate_corners(corners).tolist()
    if scene not in coaching.SCENE_LABELS:
        scene = "unspecified"
    now = datetime.now().isoformat(timespec="seconds")
    with CONFIG_LOCK:
        presets = _load_court_presets()
        existing = next((p for p in presets if p["name"] == title), None)
        if existing:
            existing["corners"] = valid_corners
            existing["scene"] = scene
            existing["updated_at"] = now
            saved = existing
        else:
            if len(presets) >= 24:
                raise ValueError("最多保存 24 个机位模板，请先删除不需要的模板。")
            saved = {
                "id": uuid.uuid4().hex[:12],
                "name": title,
                "scene": scene,
                "corners": valid_corners,
                "created_at": now,
                "updated_at": now,
            }
            presets.insert(0, saved)
        DATA_HOME.mkdir(parents=True, exist_ok=True)
        _atomic_json(COURT_PRESETS_PATH, presets)
        return saved, presets


def _delete_court_preset(preset_id):
    pid = str(preset_id or "").strip()
    if not pid:
        raise ValueError("缺少模板编号。")
    with CONFIG_LOCK:
        presets = [p for p in _load_court_presets() if p.get("id") != pid]
        DATA_HOME.mkdir(parents=True, exist_ok=True)
        _atomic_json(COURT_PRESETS_PATH, presets)
        return presets


def _pick_videos_dialog(title=""):
    output = DATA_HOME / f"pick-videos-{uuid.uuid4().hex}.json"
    picker = Path(sys.executable).with_name("pythonw.exe")
    if not picker.exists():
        picker = Path(sys.executable)
    cmd = [str(picker), "-B", "-X", "utf8", str(HERE / "pick_video.py"), str(output)]
    if title:
        cmd.append(str(title))
    try:
        subprocess.run(cmd, creationflags=CREATE_NO_WINDOW, timeout=300, check=False)
        if not output.is_file():
            return []
        data = _read_json(output, [])
        return [str(p) for p in data] if isinstance(data, list) else []
    finally:
        try:
            output.unlink()
        except OSError:
            pass


def _import_local_video_to_draft(raw_path):
    """Import a local video into .inbox as a draft (hardlink on same volume for zero-copy speed)."""
    src = Path(raw_path)
    if not src.is_file():
        raise ValueError(f"找不到视频文件：{src.name}")
    suffix = src.suffix.lower()
    if suffix not in VIDEO_SUFFIXES:
        raise ValueError(f"不支持的视频格式：{src.name}")
    inbox = _ensure_records_dir() / ".inbox"
    inbox.mkdir(parents=True, exist_ok=True)
    size = src.stat().st_size
    temp = inbox / f"local-{uuid.uuid4().hex}{suffix}"
    linked = False
    try:
        os.link(str(src), str(temp))
        linked = True
    except OSError:
        _check_disk_space(inbox, size)
        shutil.copy2(str(src), str(temp))
    try:
        draft = _create_draft(src.name, temp)
        try:
            mtime_day = datetime.fromtimestamp(src.stat().st_mtime).date().isoformat()
        except OSError:
            mtime_day = datetime.now().date().isoformat()
        draft["date"] = mtime_day
        draft["frame_url"] = f"/api/drafts/{draft['id']}/frame"
        draft["zero_copy"] = linked
        return draft
    except Exception:
        temp.unlink(missing_ok=True)
        raise


def _update_records_shortcut(records_dir):
    if os.name != "nt" or os.environ.get("TENNIS_COACH_NO_SHORTCUT") == "1":
        return
    script = (
        "$ErrorActionPreference='SilentlyContinue';"
        "$desktop=[Environment]::GetFolderPath('DesktopDirectory');"
        "$shell=New-Object -ComObject WScript.Shell;"
        "$link=$shell.CreateShortcut((Join-Path $desktop '网球复盘记录.lnk'));"
        "$link.TargetPath=$env:TC_RECORDS_DIR;"
        "$link.WorkingDirectory=$env:TC_RECORDS_DIR;"
        "$link.Save()"
    )
    try:
        env = dict(os.environ, TC_RECORDS_DIR=str(records_dir))
        subprocess.run(["powershell.exe", "-NoProfile", "-Command", script], env=env,
                       creationflags=CREATE_NO_WINDOW, timeout=15, check=False)
    except Exception:
        LOG.exception("Could not update records shortcut")


def _copy_old_records(old, new):
    copied = 0
    deleted = _deleted_records()
    if old.resolve() == new.resolve() or not old.exists():
        return copied
    for child in old.iterdir():
        if not child.is_dir() or child.name.startswith(".") or child.is_junction() or child.is_symlink():
            continue
        if child.name in deleted:
            continue
        if not ((child / "session.json").is_file() or (child / "analysis.json").is_file()):
            continue
        destination = new / child.name
        if destination.exists():
            continue
        if _is_within(new, child):
            raise ValueError("新目录不能位于旧记录内部。")
        staging = new / (".copy-" + uuid.uuid4().hex)
        try:
            shutil.copytree(child, staging)
            staging.rename(destination)
            copied += 1
        except OSError as error:
            shutil.rmtree(staging, ignore_errors=True)
            raise ValueError(f"复制 {child.name} 失败，请检查空间并重试。") from error
    return copied


def _pick_folder_dialog(title=""):
    output = DATA_HOME / f"picker-{uuid.uuid4().hex}.txt"
    picker = Path(sys.executable).with_name("pythonw.exe")
    if not picker.exists():
        picker = Path(sys.executable)
    cmd = [str(picker), "-B", "-X", "utf8", str(HERE / "pick_folder.py"), str(output)]
    if title:
        cmd.append(str(title))
    try:
        subprocess.run(cmd, creationflags=CREATE_NO_WINDOW, timeout=300, check=False)
        return output.read_text(encoding="utf-8").strip() if output.is_file() else ""
    finally:
        try:
            output.unlink()
        except OSError:
            pass


def _compute_local_footwork(session_dir):
    """Run fast local footwork projection whenever corners and tracking.json are present."""
    session_dir = Path(session_dir)
    if not (session_dir / "tracking.json").is_file():
        return None
    if not footwork.load_corners(session_dir):
        return None
    result = footwork.analyze_session(session_dir)
    _atomic_json(session_dir / "footwork.json", result)
    return result


def _cleanup_stale_inbox(max_age_seconds=86400):
    """Remove abandoned upload drafts older than max_age_seconds on startup."""
    try:
        inbox = _records_dir() / ".inbox"
        if not inbox.is_dir() or inbox.is_symlink() or inbox.is_junction():
            return
        now = time.time()
        for child in inbox.iterdir():
            try:
                if child.is_symlink() or child.is_junction():
                    continue
                age = now - child.stat().st_mtime
                if age < max_age_seconds:
                    continue
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                elif child.is_file() and child.name.startswith("upload-"):
                    child.unlink(missing_ok=True)
            except OSError:
                continue
    except Exception:
        LOG.debug("Inbox cleanup skipped", exc_info=True)


def _legacy_payload(session_dir):
    payload = coach_report.build_session_payload(session_dir)
    payload["summary"]["legacy"] = True
    return payload


def _folder_cache_sig(folder):
    sig = []
    for name in ("session.json", "analysis.json", "session_meta.json", "court.json", "gpt_review.json"):
        p = folder / name
        try:
            st = p.stat()
            sig.append((name, st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((name, 0, 0))
    first_strip = next((p.name for p in sorted(folder.glob("strip_s*.jpg"))), "")
    sig.append(("strip", first_strip))
    return tuple(sig)


def _load_cached_session_entry(child, include_shots=False):
    key = str(child.resolve())
    sig = _folder_cache_sig(child)
    with SESSION_CACHE_LOCK:
        cached = SESSION_CACHE.get(key)
        if cached and cached["sig"] == sig:
            if not include_shots or cached.get("shots_loaded"):
                return cached
    session_json = child / "session.json"
    analysis_json = child / "analysis.json"
    if session_json.is_file():
        payload = _read_json(session_json, {}) or {}
    elif analysis_json.is_file():
        payload = _legacy_payload(child)
    else:
        return None
    summary = payload.get("summary") or {}
    if not summary:
        return None
    summary = dict(summary)
    archive_info(summary, child)
    summary.setdefault("created_at", datetime.fromtimestamp(child.stat().st_mtime).isoformat(timespec="seconds"))
    shots = _read_json(child / "court.json", []) if (child / "court.json").is_file() else []
    entry = {
        "sig": sig,
        "summary": summary,
        "coaching": payload.get("coaching") or {},
        "shots": shots if isinstance(shots, list) else [],
        "shots_loaded": True,
    }
    with SESSION_CACHE_LOCK:
        SESSION_CACHE[key] = entry
    return entry


def _iter_session_entries(include_shots=False):
    root = _ensure_records_dir()
    deleted = _deleted_records()
    entries = []
    active_keys = set()
    for child in root.iterdir():
        if not child.is_dir() or child.name.startswith(".") or child.is_junction() or child.is_symlink():
            continue
        if child.name in deleted:
            continue
        if not ((child / "session.json").is_file() or (child / "analysis.json").is_file()):
            continue
        try:
            entry = _load_cached_session_entry(child, include_shots=include_shots)
        except Exception:
            LOG.exception("Could not read session %s", child)
            continue
        if entry:
            entries.append(entry)
            active_keys.add(str(child.resolve()))
    # Prune cache entries for removed sessions under this root
    root_prefix = str(root.resolve())
    with SESSION_CACHE_LOCK:
        for k in list(SESSION_CACHE):
            if k.startswith(root_prefix) and k not in active_keys:
                SESSION_CACHE.pop(k, None)
    return entries


def _list_sessions():
    rows = [dict(entry["summary"]) for entry in _iter_session_entries(include_shots=False)]
    rows.sort(key=lambda row: (row.get("training_date", ""), str(row.get("created_at") or "")), reverse=True)
    return rows


MEDIA_JOBS = {}


def media_status(folder, action):
    with JOBS_LOCK:
        return dict(MEDIA_JOBS.get((folder, action), {"status": "idle"}))


def media_busy():
    with JOBS_LOCK:
        return any(task["status"] == "running" for task in MEDIA_JOBS.values())


def start_media(folder, action, options=None):
    source = coach_report.find_video(folder)
    if not source or not source.is_file():
        raise ValueError("找不到原片，请检查训练记录文件夹。")
    key = (folder, action)
    with JOBS_LOCK:
        if media_status(*key)["status"] == "running":
            return media_status(*key)
        task = {"status": "running", "percent": 0}
        MEDIA_JOBS[key] = task

    def progress(fraction):
        task["percent"] = min(99, max(0, int(fraction * 100)))

    def worker():
        try:
            if action == "repair":
                playback.convert(source, progress)
                with _session_lock(folder.name):
                    for name in ("report.html", "preview.html"):
                        report = folder / name
                        if report.is_file() and not report.is_symlink():
                            html = report.read_text(encoding="utf8")
                            updated = re.sub(r'(<video\b[^>]*\bsrc=")[^"]+(")',
                                             r'\1playback.mp4\2', html, count=1)
                            if updated != html:
                                temp = folder / (uuid.uuid4().hex + ".tmp")
                                try:
                                    temp.write_text(updated, encoding="utf8")
                                    temp.replace(report)
                                finally:
                                    temp.unlink(missing_ok=True)
            elif action == "gpt_pack":
                max_clips = int((options or {}).get("max_clips") or gpt_coach.MAX_CLIPS)
                meta = gpt_coach.build_pack(
                    folder, _ensure_records_dir(), COACH_PROFILE_PATH,
                    max_clips=max_clips, progress=progress,
                )
                prompt_path = folder / gpt_coach.PACK_DIR / "gpt_prompt.txt"
                prompt = prompt_path.read_text(encoding="utf-8") if prompt_path.is_file() else ""
                meta = dict(meta)
                meta["zip_url"] = f"/api/sessions/{folder.name}/file/{gpt_coach.PACK_ZIP}"
                meta["prompt_url"] = f"/api/sessions/{folder.name}/file/{gpt_coach.PACK_DIR}/gpt_prompt.txt"
                task["pack"] = meta
                task["prompt"] = prompt
            else:
                events = ball_scan.scan(source, progress)
                _atomic_json(folder / "ball_candidates.json", events)
            task.update(status="done", percent=100)
        except Exception as exc:
            LOG.exception("Media task failed")
            task.update(status="failed", error=str(exc))

    threading.Thread(target=worker, name=action, daemon=True).start()
    return media_status(*key)


def _cloud_state(session_dir):
    configured = _cloud_dir()
    state = cloud_queue.cloud_state(session_dir, configured)
    state["configured"] = bool(configured)
    state["configured_cloud_dir"] = str(configured) if configured else ""
    return state


def _session_detail(session_id):
    root = _ensure_records_dir()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session_id or ""):
        raise FileNotFoundError("记录不存在")
    if session_id in _deleted_records():
        raise FileNotFoundError("记录不存在")
    session_dir = root / session_id
    if not session_dir.is_dir():
        raise FileNotFoundError("记录不存在")
    session_json = session_dir / "session.json"
    analysis_json = session_dir / "analysis.json"
    if session_json.is_file():
        payload = _read_json(session_json, {}) or {}
        legacy = False
    elif analysis_json.is_file():
        payload = _legacy_payload(session_dir)
        legacy = True
    else:
        raise FileNotFoundError("这条记录还没有分析结果")
    analysis = _read_json(analysis_json, {}) or {}
    video = coach_report.find_video(session_dir)
    report_file = "report.html" if (session_dir / "report.html").is_file() else ("preview.html" if (session_dir / "preview.html").is_file() else None)
    coaching_payload = payload.get("coaching") or {}
    if isinstance(coaching_payload, dict) and "power_chain" not in coaching_payload:
        coaching_payload = dict(coaching_payload)
        coaching_payload["power_chain"] = {
            "available": False,
            "reason": "这条记录由旧版本生成，没有动力链时序数据；重新分析后可生成。",
            "available_swings": 0,
            "total_valid": int(coaching_payload.get("valid_swings") or 0),
            "segments": [],
            "order": [],
            "order_label": "",
            "matched": 0,
            "pair_total": 4,
            "sequence_score": None,
            "pattern": "unavailable",
            "status": "unknown",
            "headline": "暂无动力链时序",
            "evidence": "",
            "cue": "重新分析这条记录后即可生成动力链时序。",
            "note": coaching.POWER_CHAIN_DISCLAIMER,
            "confidence": "low",
        }
    gpt_pack = _read_json(session_dir / gpt_coach.PACK_META)
    if isinstance(gpt_pack, dict):
        if (session_dir / gpt_coach.PACK_ZIP).is_file():
            gpt_pack["zip_url"] = f"/api/sessions/{session_id}/file/{gpt_coach.PACK_ZIP}"
        prompt_rel = f"{gpt_coach.PACK_DIR}/{gpt_pack.get('prompt_file') or 'gpt_prompt.txt'}"
        if (session_dir / prompt_rel).is_file():
            gpt_pack["prompt_url"] = f"/api/sessions/{session_id}/file/{urllib.parse.quote(prompt_rel)}"
    gpt_review = _read_json(session_dir / gpt_coach.REVIEW_FILE)
    return {
        "summary": archive_info(payload.get("summary") or {}, session_dir),
        "compatible": (session_dir / "playback.mp4").is_file(),
        "repair": media_status(session_dir, "repair"),
        "scan": media_status(session_dir, "scan"),
        "gpt_pack_job": media_status(session_dir, "gpt_pack"),
        "candidates": _read_json(session_dir / "ball_candidates.json"),
        "court": _read_json(session_dir / "court.json", []),
        "calibration_corners": footwork.load_corners(session_dir),
        "coaching": coaching_payload,
        "analysis": analysis,
        "meta": payload.get("meta") or {},
        "legacy": legacy,
        "has_video": bool(video),
        "video_url": f"/api/sessions/{session_id}/video" if video else None,
        "tracking_url": f"/api/sessions/{session_id}/tracking" if (session_dir / "tracking.json").is_file() else None,
        "report_url": f"/api/sessions/{session_id}/file/{report_file}" if report_file else None,
        "brief_url": f"/api/sessions/{session_id}/file/coach_brief.txt" if (session_dir / "coach_brief.txt").is_file() else None,
        "cloud": _cloud_state(session_dir),
        "footwork": _read_json(session_dir / "footwork.json"),
        "cloud_coach": _read_json(session_dir / "cloud_coach.json"),
        "gpt_pack": gpt_pack if isinstance(gpt_pack, dict) else None,
        "gpt_review": gpt_review if isinstance(gpt_review, dict) else None,
        "coach_profile": gpt_coach.load_profile(COACH_PROFILE_PATH),
    }


def _archive_session_video(session_id):
    """Delete only source video, playback proxy, and scan cache while preserving analysis & strips."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session_id or ""):
        raise FileNotFoundError("记录不存在")
    root = _ensure_records_dir().resolve()
    folder = root / session_id
    if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
        raise FileNotFoundError("记录不存在")
    if not (folder / "analysis.json").is_file():
        raise ValueError("这条记录还没有分析结果。")
    resolved_folder = folder.resolve()
    with JOBS_LOCK:
        if JOBS.get(session_id, {}).get("status") == "running":
            raise ValueError("这条记录正在分析，请等待结束后再清理原片。")
        for key, task in MEDIA_JOBS.items():
            try:
                same_folder = Path(key[0]).resolve() == resolved_folder
            except OSError:
                same_folder = False
            if same_folder and task.get("status") == "running":
                raise ValueError("这条记录正在转码、追球或打包，请等待结束后再清理原片。")
    targets = []
    for cand in sorted(folder.glob("source.*")):
        if cand.is_file() and cand.suffix.lower() in VIDEO_SUFFIXES:
            targets.append(cand)
    for extra_name in ("playback.mp4", "scan_cache.npz"):
        p = folder / extra_name
        if p.is_file():
            targets.append(p)
    if not targets:
        raise ValueError("这条记录已经没有可清理的原视频副本。")
    freed_bytes = 0
    with _session_lock(session_id):
        for p in targets:
            try:
                sz = p.stat().st_size
                p.unlink()
                freed_bytes += sz
            except OSError as exc:
                raise ValueError(f"无法删除 {p.name}，视频可能仍被占用，请暂停播放后重试。") from exc
        meta = _read_json(folder / "session_meta.json", {}) or {}
        meta["source_archived"] = True
        meta["source_archived_at"] = datetime.now().isoformat(timespec="seconds")
        meta["source_freed_mb"] = round(freed_bytes / (1024 * 1024), 1)
        _atomic_json(folder / "session_meta.json", meta)
        coach_report.generate_session(folder, meta)
        _invalidate_session_cache(folder)
    return {
        "ok": True,
        "session_id": session_id,
        "freed_bytes": freed_bytes,
        "freed_mb": round(freed_bytes / (1024 * 1024), 1),
    }


def _reanalyze_session(session_id, body):
    """Re-run analyze_video on an existing session while preserving court calibration & confirmed shots."""
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session_id or ""):
        raise FileNotFoundError("记录不存在")
    folder = _ensure_records_dir() / session_id
    if not folder.is_dir() or folder.is_symlink() or folder.is_junction():
        raise FileNotFoundError("记录不存在")
    video = coach_report.find_video(folder)
    if not video or not video.is_file():
        raise ValueError("这条记录的原视频已清理或不存在，无法重新分析。")
    with JOBS_LOCK:
        if JOBS.get(session_id, {}).get("status") == "running":
            raise ValueError("这条记录正在分析中。")
        resolved_folder = folder.resolve()
        for key, task in MEDIA_JOBS.items():
            try:
                same_folder = Path(key[0]).resolve() == resolved_folder
            except OSError:
                same_folder = False
            if same_folder and task.get("status") == "running":
                raise ValueError("请等待当前转码/追球/打包任务完成后再重新分析。")

    meta = _read_json(folder / "session_meta.json", {}) or {}
    hand = body.get("hand") if body.get("hand") in ("auto", "left", "right") else (meta.get("hand") or "auto")
    stroke_hint = (
        body.get("stroke_hint")
        if body.get("stroke_hint") in ("auto", "forehand", "backhand", "serve", "random")
        else (meta.get("stroke_hint") or "auto")
    )
    scene = body.get("scene") if body.get("scene") in coaching.SCENE_LABELS else (meta.get("scene") or "unspecified")
    if "roi" in body:
        roi = body.get("roi")
        if roi is not None:
            if not isinstance(roi, list) or len(roi) != 4:
                raise ValueError("框选范围格式不正确。")
            roi = [float(v) for v in roi]
            if not (0 <= roi[0] < roi[2] <= 1 and 0 <= roi[1] < roi[3] <= 1):
                raise ValueError("框选范围无效。")
    else:
        roi = meta.get("roi")
    start = max(0.0, float(body.get("start") if body.get("start") not in (None, "") else (meta.get("start") or 0)))
    end = max(0.0, float(body.get("end") if body.get("end") not in (None, "") else (meta.get("end") or 0)))
    if end > 0 and end <= start:
        raise ValueError("结束时间必须晚于开始时间。")
    max_swings = max(1, min(60, int(body.get("max_swings") or meta.get("max_swings") or 24)))
    if body.get("force_rescan"):
        (folder / "scan_cache.npz").unlink(missing_ok=True)
    meta.update({
        "source_file": video.name,
        "hand": hand,
        "stroke_hint": stroke_hint,
        "scene": scene,
        "roi": roi,
        "start": start,
        "end": end,
        "max_swings": max_swings,
        "reanalyzed_at": datetime.now().isoformat(timespec="seconds"),
    })
    with _session_lock(session_id):
        _atomic_json(folder / "session_meta.json", meta)
        _atomic_json(folder / "live.json", {"stage": "starting", "progress": 0.01})
        (folder / "job_state.json").unlink(missing_ok=True)
    options = {
        "source_file": video.name,
        "hand": hand,
        "stroke_hint": stroke_hint,
        "scene": scene,
        "roi": roi,
        "start": start,
        "end": end,
        "max_swings": max_swings,
    }
    _launch_job(session_id, folder, options)
    return {"ok": True, "job_id": session_id, "session_id": session_id}


LAN_MANAGER = lan_upload.LanUploadManager(
    get_inbox_dir=lambda: _ensure_records_dir() / ".inbox",
    create_draft_fn=lambda name, src: _create_draft(name, src),
    check_disk_fn=_check_disk_space,
)


def _delete_session(session_id):
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session_id or ""):
        raise FileNotFoundError("记录不存在")
    root = _ensure_records_dir().resolve()
    folder = root / session_id
    if not folder.is_dir():
        raise FileNotFoundError("记录不存在")
    if folder.is_symlink() or folder.is_junction():
        raise ValueError("拒绝删除符号链接或目录联接。")
    resolved_folder = folder.resolve()
    if resolved_folder.parent != root:
        raise ValueError("记录路径不在当前训练库内。")
    with JOBS_LOCK:
        job = JOBS.get(session_id)
        if job and job.get("status") == "running":
            raise ValueError("这条记录正在分析，请等待分析结束后再删除。")
        for key, task in MEDIA_JOBS.items():
            try:
                same_folder = Path(key[0]).resolve() == resolved_folder
            except OSError:
                same_folder = False
            if same_folder and task.get("status") == "running":
                raise ValueError("这条记录正在修复回放或扫描球路，请等待任务结束后再删除。")
    if not ((folder / "session.json").is_file() or (folder / "analysis.json").is_file()):
        raise ValueError("这个文件夹不是已识别的训练记录，未删除。")

    cloud_roots = set()
    configured = _cloud_dir()
    if configured:
        cloud_roots.add(str(configured))
    local_job = cloud_queue.read_local_job(folder) or {}
    if local_job.get("cloud_dir"):
        cloud_roots.add(str(local_job["cloud_dir"]))
    staging = root / f".deleting-{session_id}-{uuid.uuid4().hex}"
    try:
        folder.rename(staging)
    except OSError as exc:
        raise ValueError("删除失败，文件可能仍被占用，请关闭视频预览后重试。") from exc
    _mark_record_deleted(session_id)
    _invalidate_session_cache(folder)
    cleanup_pending = False
    try:
        shutil.rmtree(staging)
    except OSError as exc:
        cleanup_pending = True
        LOG.warning("Could not fully remove deleted session %s: %s", session_id, exc)
    for raw in cloud_roots:
        try:
            cloud_root = Path(raw).expanduser()
            if cloud_root.is_absolute() and cloud_root.is_dir():
                cloud_queue.remove_job(folder, cloud_root)
        except Exception:
            LOG.warning("Could not remove cloud job for %s", session_id, exc_info=True)
    with JOBS_LOCK:
        JOBS.pop(session_id, None)
        for key in list(MEDIA_JOBS):
            try:
                if Path(key[0]).resolve() == resolved_folder:
                    MEDIA_JOBS.pop(key, None)
            except OSError:
                pass
    return {"ok": True, "deleted_id": session_id, "cleanup_pending": cleanup_pending}


def _training_insights():
    records = [
        {"summary": entry["summary"], "coaching": entry["coaching"], "shots": entry["shots"]}
        for entry in _iter_session_entries(include_shots=True)
    ]
    return insights.build(records)


def _probe_video(path):
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise ValueError("无法读取这个视频，请尝试转换为 MP4 / H.264 格式。")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    ok, frame = cap.read()
    cap.release()
    if not ok or frame is None:
        raise ValueError("视频里没有可读取的画面。")
    height, width = frame.shape[:2]
    return {"fps": round(float(fps), 2), "duration_s": round(frames / fps, 1) if frames else None,
            "width": width, "height": height, "frame": frame}


def _draft_dir(draft_id):
    if not re.fullmatch(r"[0-9a-f]{32}", draft_id or ""):
        raise FileNotFoundError("上传任务不存在")
    path = _ensure_records_dir() / ".inbox" / draft_id
    if not path.is_dir():
        raise FileNotFoundError("上传任务不存在")
    return path


def _create_draft(name, source):
    draft_id = uuid.uuid4().hex
    folder = _ensure_records_dir() / ".inbox" / draft_id
    folder.mkdir(parents=True, exist_ok=True)
    suffix = Path(name).suffix.lower()
    target = folder / f"source{suffix}"
    os.replace(source, target)
    try:
        info = _probe_video(target)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    image_files.write_image(str(folder / "frame0.jpg"), info.pop("frame"), [cv2.IMWRITE_JPEG_QUALITY, 88])
    meta = {"id": draft_id, "name": Path(name).name, "source_file": target.name, **info, "size": target.stat().st_size}
    _write_json(folder / "draft.json", meta)
    with JOBS_LOCK:
        DRAFTS[draft_id] = meta
    return meta


def _launch_job(session_id, session_dir, options):
    python_exe = Path(sys.executable).with_name("python.exe")
    if not python_exe.exists():
        python_exe = Path(sys.executable)
    cmd = [str(python_exe), "-B", "-X", "utf8", str(HERE / "analyze_video.py"),
           str(session_dir / options["source_file"]), "--out", str(session_dir),
           "--live-dir", str(session_dir), "--hand", options["hand"],
           "--max-swings", str(options["max_swings"])]
    roi = options.get("roi")
    if roi:
        cmd += ["--roi", ",".join(f"{float(v):.6f}" for v in roi)]
    if options.get("start", 0) > 0:
        cmd += ["--start", str(options["start"])]
    if options.get("end", 0) > 0:
        cmd += ["--end", str(options["end"])]
    if options.get("stroke_hint") in {"forehand", "backhand", "serve", "random"}:
        cmd += ["--stroke-hint", options["stroke_hint"]]
    log_path = session_dir / "analysis.log"
    log_handle = open(log_path, "w", encoding="utf-8")
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    proc = subprocess.Popen(cmd, cwd=str(APP_DIR), stdout=log_handle, stderr=subprocess.STDOUT,
                            creationflags=CREATE_NO_WINDOW, env=env)
    job = {"id": session_id, "status": "running", "started": time.time(), "process": proc,
           "log_handle": log_handle, "log_path": str(log_path), "session_dir": str(session_dir), "error": None}
    with JOBS_LOCK:
        JOBS[session_id] = job
    threading.Thread(target=_monitor_job, args=(session_id,), daemon=True).start()
    return job


def _monitor_job(session_id):
    with JOBS_LOCK:
        job = JOBS.get(session_id)
    if not job:
        return
    proc = job["process"]
    try:
        returncode = proc.wait()
        job["log_handle"].close()
        session_dir = Path(job["session_dir"])
        if job.get("cancelled"):
            job["status"] = "cancelled"
            job["error"] = "分析已取消。"
        elif returncode != 0:
            tail = ""
            try:
                tail = (session_dir / "analysis.log").read_text(encoding="utf-8", errors="replace")[-1800:]
            except OSError:
                pass
            job["error"] = tail.strip() or f"分析进程退出码 {returncode}"
            job["status"] = "error"
        else:
            try:
                meta = _read_json(session_dir / "session_meta.json", {}) or {}
                _compute_local_footwork(session_dir)
                coach_report.generate_session(session_dir, meta)
                _invalidate_session_cache(session_dir)
                job["status"] = "done"
            except Exception as exc:
                LOG.exception("Report generation failed for %s", session_id)
                job["status"] = "error"
                job["error"] = f"分析完成，但生成报告失败：{exc}"
        _atomic_json(session_dir / "job_state.json", {"status": job["status"], "error": job.get("error")})
    except Exception as exc:
        LOG.exception("Job monitor failed for %s", session_id)
        job["status"] = "error"
        job["error"] = str(exc)


def _job_status(session_id):
    with JOBS_LOCK:
        job = JOBS.get(session_id)
    root = _ensure_records_dir()
    if not re.fullmatch(r"[A-Za-z0-9_-]+", session_id or ""):
        raise FileNotFoundError("分析任务不存在")
    session_dir = root / session_id
    if not session_dir.is_dir():
        raise FileNotFoundError("分析任务不存在")
    if job:
        status = job["status"]
        error = job.get("error")
        elapsed = round(time.time() - job["started"], 1) if status == "running" else None
    else:
        state = _read_json(session_dir / "job_state.json", {}) or {}
        if state.get("status"):
            status = state["status"]
        elif (session_dir / "session.json").is_file():
            status = "done"
        else:
            live_file = session_dir / "live.json"
            try:
                stale = not live_file.is_file() or (time.time() - live_file.stat().st_mtime > 120)
            except OSError:
                stale = True
            status = "error" if stale else "running"
        error = state.get("error") or ("上次分析已中断，请重新导入或删除此草稿。" if status == "error" and not state.get("status") else None)
        elapsed = None
    live = _read_json(session_dir / "live.json", {}) or {}
    return {"id": session_id, "status": status, "error": error, "elapsed": elapsed, "live": live}


def _cancel_job(session_id):
    with JOBS_LOCK:
        job = JOBS.get(session_id)
        if not job or job.get("status") != "running":
            return {"ok": True, "status": job["status"] if job else "idle"}
        job["cancelled"] = True
        proc = job.get("process")
    if proc and proc.poll() is None:
        try:
            proc.terminate()
            proc.wait(timeout=3)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    return {"ok": True, "status": "cancelled"}


class Handler(BaseHTTPRequestHandler):
    server_version = "TennisCoach/" + APP_VERSION

    def log_message(self, fmt, *args):
        LOG.debug("%s - %s", self.address_string(), fmt % args)

    def _send(self, status, body, content_type="application/json; charset=utf-8", extra=None):
        if isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if extra:
            for key, value in extra.items():
                self.send_header(key, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _json(self, data, status=200):
        self._send(status, json.dumps(data, ensure_ascii=False))

    def _error(self, message, status=400):
        self._json({"ok": False, "error": str(message)}, status)

    def _read_body(self, limit=20 * 1024 * 1024):
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0:
            return {}
        if length > limit:
            raise ValueError("请求内容过大")
        return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

    def _serve_file(self, path, cache=False):
        path = Path(path)
        if not path.is_file():
            self._error("文件不存在", 404)
            return
        size = path.stat().st_size
        start, end, status = 0, size - 1, 200
        range_header = self.headers.get("Range")
        if range_header:
            match = re.match(r"bytes=(\d*)-(\d*)", range_header)
            if match:
                first, last = match.groups()
                if first:
                    start = int(first)
                    end = int(last) if last else size - 1
                elif last:
                    start = max(0, size - int(last))
                if start > end or start >= size:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                end = min(end, size - 1)
                status = 206
        content_type = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if path.suffix.lower() == ".mp4":
            content_type = "video/mp4"
        if path.suffix.lower() in (".js", ".css", ".html", ".json", ".txt"):
            content_type += "; charset=utf-8"
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(end - start + 1))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "no-cache" if cache else "no-store")
        if status == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with open(path, "rb") as stream:
                stream.seek(start)
                remaining = end - start + 1
                while remaining > 0:
                    chunk = stream.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/":
                self._serve_file(UI_DIR / "index.html", cache=True)
            elif path in ("/app.js", "/styles.css", "/court.js"):
                self._serve_file(UI_DIR / path.lstrip("/"), cache=True)
            elif re.fullmatch(r"/js/[A-Za-z0-9_-]+\.js", path):
                target = (UI_DIR / path.lstrip("/")).resolve()
                if not _is_within(target, UI_DIR / "js"):
                    self._error("文件路径不允许", 403)
                else:
                    self._serve_file(target, cache=True)
            elif path == "/api/health":
                root = _ensure_records_dir()
                self._json({"ok": True, "version": APP_VERSION, "app_dir": str(APP_DIR.resolve()),
                            "records_dir": str(root), "disk_free_gb": _disk_free_gb(root)})
            elif path == "/api/settings":
                root = _records_dir()
                cloud_root = _cloud_dir()
                self._json({"records_dir": str(root), "default_records_dir": str(DEFAULT_RECORDS_DIR),
                            "cloud_dir": str(cloud_root) if cloud_root else "",
                            "cloud_configured": bool(cloud_root),
                            "cloud_protocol_version": cloud_queue.PROTOCOL_VERSION,
                            "deleted_record_count": len(_deleted_records()),
                            "disk_free_gb": _disk_free_gb(root), "version": APP_VERSION})
            elif path == "/api/sessions":
                self._json({"sessions": _list_sessions(), "records_dir": str(_ensure_records_dir())})
            elif path == "/api/insights":
                self._json(_training_insights())
            elif path == "/api/court-presets":
                self._json({"presets": _load_court_presets()})
            elif path == "/api/lan/status":
                self._json(LAN_MANAGER.status())
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+", path):
                session_id = path.rsplit("/", 1)[-1]
                self._json(_session_detail(session_id))
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/cloud", path):
                session_id = path.split("/")[3]
                folder = _ensure_records_dir() / session_id
                if not folder.is_dir():
                    raise FileNotFoundError("训练记录不存在。")
                self._json({"cloud": _cloud_state(folder)})
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/(repair|scan|gpt_pack)", path):
                session_id, action = path.split("/")[3:]
                folder = _ensure_records_dir() / session_id
                result = media_status(folder, action)
                if action == "scan" and result["status"] == "done":
                    result["candidates"] = _read_json(folder / "ball_candidates.json", [])
                self._json(result)
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/video", path):
                session_id = path.split("/")[3]
                session_dir = _ensure_records_dir() / session_id
                video = coach_report.find_video(session_dir) if session_dir.is_dir() else None
                if not video:
                    self._error("这条记录没有保存原视频", 404)
                else:
                    self._serve_file(video)
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/tracking", path):
                session_id = path.split("/")[3]
                self._serve_file(_ensure_records_dir() / session_id / "tracking.json")
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/file/.+", path):
                parts = path.split("/file/", 1)
                session_id = parts[0].split("/")[3]
                relative = urllib.parse.unquote(parts[1])
                session_dir = (_ensure_records_dir() / session_id).resolve()
                target = (session_dir / relative).resolve()
                if not _is_within(target, session_dir):
                    self._error("文件路径不允许", 403)
                else:
                    self._serve_file(target)
            elif re.fullmatch(r"/api/drafts/[0-9a-f]{32}/frame", path):
                draft_id = path.split("/")[3]
                self._serve_file(_draft_dir(draft_id) / "frame0.jpg")
            elif re.fullmatch(r"/api/jobs/[A-Za-z0-9_-]+/live\.jpg", path):
                session_id = path.split("/")[3]
                self._serve_file(_ensure_records_dir() / session_id / "live.jpg")
            elif re.fullmatch(r"/api/jobs/[A-Za-z0-9_-]+", path):
                session_id = path.rsplit("/", 1)[-1]
                self._json(_job_status(session_id))
            else:
                self._error("接口不存在", 404)
        except FileNotFoundError as exc:
            self._error(str(exc), 404)
        except Exception as exc:
            LOG.exception("GET %s failed", path)
            self._error(str(exc), 500)

    def do_POST(self):
        global ACTIVE_WRITES
        port = self.server.server_port
        allowed_hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        req_host = self.headers.get("Host") or ""
        req_origin = self.headers.get("Origin")
        if req_host not in allowed_hosts or (req_origin is not None and req_origin not in {f"http://{h}" for h in allowed_hosts}):
            return self._error("只接受本机工作台请求", 403)
        with ACTIVE_WRITES_LOCK:
            ACTIVE_WRITES += 1
        try:
            self.handle_post()
        finally:
            with ACTIVE_WRITES_LOCK:
                ACTIVE_WRITES = max(0, ACTIVE_WRITES - 1)

    def handle_post(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/settings":
                body = self._read_body()
                if media_busy() or any(job["status"] == "running" for job in JOBS.values()):
                    raise ValueError("分析完成后可切换训练库。")
                old = _records_dir()
                new = _validate_records_dir(body.get("records_dir"))
                if (new / "analysis.json").is_file() or (new / "session.json").is_file():
                    raise ValueError("选中了单次训练，请选择上一级记录文件夹。")
                migrated = _copy_old_records(old, new) if body.get("migrate") else 0
                _save_records_dir(new)
                _invalidate_session_cache()
                _update_records_shortcut(new)
                self._json({"ok": True, "records_dir": str(new), "migrated": migrated,
                            "disk_free_gb": _disk_free_gb(new)})
            elif path == "/api/cloud/settings":
                body = self._read_body()
                cloud_root = _validate_cloud_dir(body.get("cloud_dir"))
                _save_cloud_dir(cloud_root)
                self._json({
                    "ok": True,
                    "cloud_dir": str(cloud_root) if cloud_root else "",
                    "cloud_configured": bool(cloud_root),
                    "disk_free_gb": _disk_free_gb(cloud_root) if cloud_root else None,
                })
            elif path == "/api/pick-folder":
                body = self._read_body()
                chosen = _pick_folder_dialog(body.get("title") or "")
                self._json({"path": chosen})
            elif path == "/api/pick-videos":
                body = self._read_body()
                paths = _pick_videos_dialog(body.get("title") or "")[:12]
                drafts, errors = [], []
                for raw in paths:
                    try:
                        drafts.append(_import_local_video_to_draft(raw))
                    except Exception as exc:
                        errors.append(f"{Path(raw).name}：{exc}")
                self._json({"ok": True, "drafts": drafts, "errors": errors})
            elif path == "/api/court-presets":
                body = self._read_body()
                preset, presets = _save_court_preset(
                    body.get("name"), body.get("corners"), body.get("scene") or "unspecified"
                )
                self._json({"ok": True, "preset": preset, "presets": presets})
            elif path == "/api/court-presets/delete":
                body = self._read_body()
                presets = _delete_court_preset(body.get("id"))
                self._json({"ok": True, "presets": presets})
            elif path == "/api/lan/start":
                self._json({"ok": True, **LAN_MANAGER.start()})
            elif path == "/api/lan/stop":
                self._json({"ok": True, **LAN_MANAGER.stop()})
            elif path == "/api/lan/consume":
                items = LAN_MANAGER.consume_received()
                self._json({"ok": True, "drafts": items, **LAN_MANAGER.status()})
            elif path == "/api/open-folder":
                root = _ensure_records_dir()
                if os.name == "nt":
                    os.startfile(str(root))
                else:
                    subprocess.Popen(["xdg-open", str(root)])
                self._json({"ok": True, "records_dir": str(root)})
            elif path == "/api/open-cloud-folder":
                cloud_root = _cloud_dir()
                if not cloud_root or not cloud_root.is_dir():
                    raise ValueError("请先设置云端队列目录。")
                if os.name == "nt":
                    os.startfile(str(cloud_root))
                else:
                    subprocess.Popen(["xdg-open", str(cloud_root)])
                self._json({"ok": True, "cloud_dir": str(cloud_root)})
            elif path == "/api/uninstall":
                body = self._read_body()
                with JOBS_LOCK:
                    if media_busy() or any(job.get("status") == "running" for job in JOBS.values()):
                        raise ValueError("当前有分析任务正在运行，请等待完成后再卸载。")
                if not (APP_DIR / "installed.ok").is_file():
                    raise ValueError("请从已安装的家用版启动卸载。")
                args = [str(APP_DIR / "pythonw.exe"), "-B", "-X", "utf8", str(HERE / "uninstall_dialog.py")]
                if body.get("delete_records") is True:
                    args.append("--purge")
                subprocess.Popen(args, cwd=APP_DIR, creationflags=CREATE_NO_WINDOW)
                self._json({"ok": True})
            elif re.fullmatch(r"/api/jobs/[A-Za-z0-9_-]+/cancel", path):
                session_id = path.split("/")[3]
                self._json(_cancel_job(session_id))
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/(edit|track|court|undo|scan|repair|calibrate)", path):
                session_id, action = path.split("/")[3:]
                folder = _ensure_records_dir() / session_id
                if folder.is_junction() or folder.is_symlink() or not (folder / "analysis.json").is_file():
                    raise ValueError("请先恢复有效的训练记录。")
                if JOBS.get(session_id, {}).get("status") == "running":
                    raise ValueError("分析完成后可编辑。")
                body = self._read_body()
                if action in ("scan", "repair"):
                    self._json(start_media(folder, action))
                elif action == "edit":
                    with _session_lock(session_id):
                        detail = _session_detail(session_id)
                        meta = detail["meta"]
                        hint = body.get("stroke_hint")
                        scene = body.get("scene") or meta.get("scene") or "unspecified"
                        if hint not in coaching.STROKE_HINTS | {"auto"} or not body.get("training_date"):
                            raise ValueError("请选择训练日期和动作。")
                        if scene not in coaching.SCENE_LABELS:
                            raise ValueError("请选择有效的训练场景。")
                        meta.update(training_date=training_date(body["training_date"]), stroke_hint=hint, scene=scene)
                        _atomic_json(folder / "session_meta.json", meta)
                        coach_report.generate_session(folder, meta)
                        _invalidate_session_cache(folder)
                    self._json({"ok": True})
                elif action == "calibrate":
                    corners = court.validate_corners(body.get("corners")).tolist()
                    with _session_lock(session_id):
                        _atomic_json(folder / footwork.CALIBRATION_FILE, {
                            "corners": corners,
                            "updated_at": datetime.now().isoformat(timespec="seconds"),
                        })
                        foot = _compute_local_footwork(folder)
                        if foot is None:
                            foot = footwork.analyze_session(folder)
                        coach_report.generate_session(folder)
                        _invalidate_session_cache(folder)
                    self._json({"ok": True, "corners": corners, "footwork": foot})
                elif action == "track":
                    video = coach_report.find_video(folder)
                    if not video:
                        raise ValueError("需要原片。")
                    self._json(court.track(video, body))
                else:
                    with _session_lock(session_id):
                        file = folder / "court.json"
                        rows = _read_json(file, []) if not file.exists() else json.loads(file.read_text(encoding="utf8"))
                        if action == "court":
                            row = court.measure(body)
                            if any(r["kind"] == row["kind"] and abs(r["t1"] - row["t1"]) < .08 for r in rows):
                                raise ValueError("该落点已记录，请检查时间或先撤销末球。")
                            rows.append(row)
                            _atomic_json(folder / footwork.CALIBRATION_FILE, {
                                "corners": row["corners"],
                                "updated_at": datetime.now().isoformat(timespec="seconds"),
                            })
                        elif rows:
                            rows.pop()
                        _atomic_json(file, rows)
                        foot = _compute_local_footwork(folder)
                        coach_report.generate_session(folder)
                        _invalidate_session_cache(folder)
                    self._json({"rows": rows, "footwork": foot})
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/delete", path):
                session_id = path.split("/")[3]
                self._json(_delete_session(session_id))
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/archive-video", path):
                session_id = path.split("/")[3]
                self._json(_archive_session_video(session_id))
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/reanalyze", path):
                session_id = path.split("/")[3]
                body = self._read_body()
                self._json(_reanalyze_session(session_id, body))
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/cloud(?:/(import|retry))?", path):
                parts = path.strip("/").split("/")
                session_id = parts[2]
                action = parts[4] if len(parts) > 4 else "send"
                folder = _ensure_records_dir() / session_id
                if folder.is_junction() or folder.is_symlink() or not folder.is_dir():
                    raise FileNotFoundError("训练记录不存在。")
                if not ((folder / "analysis.json").is_file() or (folder / "session.json").is_file()):
                    raise ValueError("这条记录还没有完成本地分析。")
                if JOBS.get(session_id, {}).get("status") == "running":
                    raise ValueError("本地分析完成后才能操作云端任务。")
                cloud_root = _cloud_dir()
                if not cloud_root:
                    raise ValueError("请先在设置页配置云端队列文件夹。")
                if action == "import":
                    with _session_lock(session_id):
                        result = cloud_queue.import_result(folder, cloud_root)
                        _invalidate_session_cache(folder)
                elif action == "retry":
                    result = cloud_queue.retry_job(folder, cloud_root)
                else:
                    result = cloud_queue.create_job(folder, cloud_root, APP_DIR)
                self._json({"ok": True, "result": result, "cloud": _cloud_state(folder)})
            elif path == "/api/coach-profile":
                body = self._read_body()
                notes = body.get("notes")
                if notes is None:
                    notes = ""
                if not isinstance(notes, str):
                    raise ValueError("个人技术档案备注必须是文字。")
                profile = gpt_coach.save_profile(COACH_PROFILE_PATH, notes)
                self._json({"ok": True, "profile": profile})
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/ai-coach/(pack|import)", path):
                parts = path.strip("/").split("/")
                session_id = parts[2]
                action = parts[4]
                folder = _ensure_records_dir() / session_id
                if folder.is_junction() or folder.is_symlink() or not folder.is_dir():
                    raise FileNotFoundError("训练记录不存在。")
                if not (folder / "analysis.json").is_file():
                    raise ValueError("这条记录还没有完成本地分析。")
                if JOBS.get(session_id, {}).get("status") == "running":
                    raise ValueError("本地分析完成后才能生成或导入 GPT 复盘。")
                body = self._read_body()
                if action == "pack":
                    max_clips = body.get("max_clips") or gpt_coach.MAX_CLIPS
                    try:
                        max_clips = int(max_clips)
                    except (TypeError, ValueError):
                        max_clips = gpt_coach.MAX_CLIPS
                    if body.get("async"):
                        self._json({"ok": True, **start_media(folder, "gpt_pack", {"max_clips": max_clips})})
                    else:
                        with _session_lock(session_id):
                            meta = gpt_coach.build_pack(
                                folder, _ensure_records_dir(), COACH_PROFILE_PATH, max_clips=max_clips
                            )
                        prompt_path = folder / gpt_coach.PACK_DIR / "gpt_prompt.txt"
                        prompt = prompt_path.read_text(encoding="utf-8") if prompt_path.is_file() else ""
                        meta = dict(meta)
                        meta["zip_url"] = f"/api/sessions/{session_id}/file/{gpt_coach.PACK_ZIP}"
                        meta["prompt_url"] = f"/api/sessions/{session_id}/file/{gpt_coach.PACK_DIR}/gpt_prompt.txt"
                        self._json({"ok": True, "pack": meta, "prompt": prompt})
                else:
                    with _session_lock(session_id):
                        review = gpt_coach.import_review(
                            folder, body.get("text") or "", model=body.get("model") or ""
                        )
                        coach_report.generate_session(folder)
                        _invalidate_session_cache(folder)
                    self._json({"ok": True, "review": review})
            elif path == "/api/upload":
                query = urllib.parse.parse_qs(parsed.query)
                name = (query.get("name") or [""])[0]
                suffix = Path(name).suffix.lower()
                if suffix not in VIDEO_SUFFIXES:
                    raise ValueError("支持 MP4、MOV、AVI、MKV、M4V、WEBM 视频。")
                length = int(self.headers.get("Content-Length") or 0)
                if length <= 0:
                    raise ValueError("没有收到视频内容。")
                root = _ensure_records_dir()
                inbox = root / ".inbox"
                inbox.mkdir(parents=True, exist_ok=True)
                _check_disk_space(inbox, length)
                temp = inbox / f"upload-{uuid.uuid4().hex}{suffix}"
                remaining = length
                try:
                    with open(temp, "wb") as stream:
                        while remaining > 0:
                            chunk = self.rfile.read(min(1024 * 1024, remaining))
                            if not chunk:
                                break
                            stream.write(chunk)
                            remaining -= len(chunk)
                    if remaining:
                        raise ValueError("视频上传中断，请重试。")
                    draft = _create_draft(name, temp)
                finally:
                    try:
                        temp.unlink()
                    except OSError:
                        pass
                self._json({"ok": True, **draft,
                            "frame_url": f"/api/drafts/{draft['id']}/frame"})
            elif re.fullmatch(r"/api/drafts/[0-9a-f]{32}/start", path):
                draft_id = path.split("/")[3]
                body = self._read_body()
                folder = _draft_dir(draft_id)
                meta = _read_json(folder / "draft.json", {}) or {}
                hand = body.get("hand") if body.get("hand") in ("auto", "left", "right") else "auto"
                stroke_hint = body.get("stroke_hint") if body.get("stroke_hint") in ("auto", "forehand", "backhand", "serve", "random") else "auto"
                scene = body.get("scene")
                if scene not in coaching.SCENES:
                    raise ValueError("请选择训练场景：发球机或网球场。")
                day = training_date(body.get("training_date"))
                roi = body.get("roi")
                if roi is not None:
                    if not isinstance(roi, list) or len(roi) != 4:
                        raise ValueError("框选范围格式不正确。")
                    roi = [float(v) for v in roi]
                    if not (0 <= roi[0] < roi[2] <= 1 and 0 <= roi[1] < roi[3] <= 1):
                        raise ValueError("框选范围无效，请重新框选。")
                    if (roi[2] - roi[0]) < 0.03 or (roi[3] - roi[1]) < 0.03:
                        raise ValueError("框选范围太小，请包含完整活动区域。")
                start = max(0.0, float(body.get("start") or 0))
                end = max(0.0, float(body.get("end") or 0))
                if end > 0 and end <= start:
                    raise ValueError("结束时间必须晚于开始时间。")
                max_swings = max(1, min(60, int(body.get("max_swings") or 24)))
                root = _ensure_records_dir()
                session_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:6]
                session_dir = root / session_id
                session_dir.mkdir(parents=True)
                source_name = meta["source_file"]
                shutil.move(str(folder / source_name), str(session_dir / source_name))
                shutil.rmtree(folder, ignore_errors=True)
                with JOBS_LOCK:
                    DRAFTS.pop(draft_id, None)
                options = {"source_file": source_name, "hand": hand, "stroke_hint": stroke_hint,
                           "scene": scene, "roi": roi, "start": start, "end": end, "max_swings": max_swings}
                session_meta = {"training_date": day, "created_at": datetime.now().isoformat(timespec="seconds"),
                                "video_name": meta.get("name") or source_name, "source_file": source_name,
                                "stroke_hint": stroke_hint, "scene": scene, "hand": hand, "roi": roi,
                                "start": start, "end": end, "max_swings": max_swings,
                                "source_fps": meta.get("fps"), "source_duration_s": meta.get("duration_s"),
                                "source_size": [meta.get("width"), meta.get("height")]}
                _write_json(session_dir / "session_meta.json", session_meta)
                _write_json(session_dir / "live.json", {"stage": "starting", "progress": 0.01})
                _launch_job(session_id, session_dir, options)
                self._json({"ok": True, "job_id": session_id, "session_id": session_id})
            elif re.fullmatch(r"/api/drafts/[0-9a-f]{32}/cancel", path):
                draft_id = path.split("/")[3]
                folder = _draft_dir(draft_id)
                shutil.rmtree(folder, ignore_errors=True)
                with JOBS_LOCK:
                    DRAFTS.pop(draft_id, None)
                self._json({"ok": True})
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/export", path):
                session_id = path.split("/")[3]
                body = self._read_body()
                session_dir = _ensure_records_dir() / session_id
                if not (session_dir / "analysis.json").is_file():
                    raise FileNotFoundError("这条记录还没有分析结果")
                target = coach_report.export_package(session_dir, bool(body.get("include_video")))
                self._json({"ok": True, "filename": target.name,
                            "url": f"/api/sessions/{session_id}/file/{urllib.parse.quote(target.name)}"})
            elif re.fullmatch(r"/api/sessions/[A-Za-z0-9_-]+/open-folder", path):
                session_id = path.split("/")[3]
                session_dir = _ensure_records_dir() / session_id
                if not session_dir.is_dir():
                    raise FileNotFoundError("记录不存在")
                if os.name == "nt":
                    os.startfile(str(session_dir))
                else:
                    subprocess.Popen(["xdg-open", str(session_dir)])
                self._json({"ok": True})
            else:
                self._error("接口不存在", 404)
        except FileNotFoundError as exc:
            self._error(str(exc), 404)
        except (ValueError, json.JSONDecodeError) as exc:
            self._error(str(exc), 400)
        except Exception as exc:
            LOG.exception("POST %s failed", path)
            self._error(str(exc), 500)


def _studio_health(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=0.4) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception:
        return None
    return data if data.get("ok") and data.get("version") else None


def _handoff_default_port(port, no_browser):
    """Reuse the exact same installed build, or ask an older/different-dir instance to free the default port."""
    if port != 8765:
        return False
    running = []
    current_dir = str(APP_DIR.resolve()).lower()
    for candidate in range(port, port + 20):
        health = _studio_health(candidate)
        if health:
            running.append((candidate, health.get("version"), str(health.get("app_dir") or "").lower()))
    same = next(
        (candidate for candidate, version, app_dir in running
         if version == APP_VERSION and (not app_dir or app_dir == current_dir)),
        None,
    )
    if same:
        if not no_browser:
            webbrowser.open(f"http://127.0.0.1:{same}/")
        return True
    older = [
        candidate for candidate, version, app_dir in running
        if version != APP_VERSION or (app_dir and app_dir != current_dir)
    ]
    if not older:
        return False
    request = DATA_HOME / "close-studio.request"
    request.write_text("replace", encoding="utf-8")
    deadline = time.time() + 4.0
    while time.time() < deadline:
        if all(_studio_health(candidate) is None for candidate in older):
            break
        time.sleep(0.15)
    try:
        request.unlink()
    except FileNotFoundError:
        pass
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    DATA_HOME.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(str(DATA_HOME / "studio.log"), maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    _cleanup_stale_inbox()
    if _handoff_default_port(args.port, args.no_browser):
        return
    server = None
    port = args.port
    for candidate in range(args.port, args.port + 20):
        try:
            server = ThreadingHTTPServer(("127.0.0.1", candidate), Handler)
            port = candidate
            break
        except OSError:
            continue
    if server is None:
        raise RuntimeError("无法启动本地服务：端口被占用。")
    url = f"http://127.0.0.1:{port}/"
    LOG.info("Tennis Coach Studio %s listening on %s", APP_VERSION, url)
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        request = DATA_HOME / "close-studio.request"
        server.timeout = .25
        closing_requested = False
        while True:
            server.handle_request()
            try:
                closing = time.time() - request.stat().st_mtime < 12
            except FileNotFoundError:
                closing = False
            if closing:
                closing_requested = True
            if closing_requested:
                with ACTIVE_WRITES_LOCK:
                    writing = ACTIVE_WRITES > 0
                with JOBS_LOCK:
                    busy = media_busy() or any(job["status"] == "running" for job in JOBS.values())
                if not writing and not busy:
                    break
    except KeyboardInterrupt:
        pass
    finally:
        LAN_MANAGER.stop()
        server.server_close()


if __name__ == "__main__":
    try:
        main()
    except Exception:
        LOG.exception("Studio failed to start")
        if os.name == "nt":
            try:
                import tkinter.messagebox
                tkinter.messagebox.showerror("Tennis Coach", "工作台启动失败，请查看 studio.log。")
            except Exception:
                pass
        raise
