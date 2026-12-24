"""On-demand, PIN-protected LAN mobile upload receiver with offline SVG QR code.

Security model:
- Disabled by default; the main studio stays strictly bound to 127.0.0.1.
- Starts a separate temporary HTTP server on an ephemeral port ONLY when the user clicks enable.
- Auto-expires after DEFAULT_TTL_SECONDS (15 minutes) of inactivity or immediately on stop().
- Exposes ONLY `/m` (mobile uploader HTML) and `/api/lan/upload` (PIN-gated video upload).
  Never exposes training history, settings, files, or delete endpoints over LAN.
"""

from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import threading
import time
import urllib.parse
import uuid


VIDEO_SUFFIXES = (".mp4", ".mov", ".avi", ".mkv", ".m4v", ".webm")
DEFAULT_TTL_SECONDS = 15 * 60


# ----------------------------------------------------------------------------- Pure-Python ISO 18004 QR Code (V1-V5, ECC-L, Byte Mode)
_QR_SPECS = (
    # (version, size, total_codewords, ecc_codewords, data_capacity_bytes, align_pos)
    (1, 21, 26, 7, 17, ()),
    (2, 25, 44, 10, 32, (6, 18)),
    (3, 29, 70, 15, 53, (6, 22)),
    (4, 33, 100, 20, 78, (6, 26)),
    (5, 37, 134, 26, 106, (6, 30)),
)


def _gf_tables():
    exp = [0] * 512
    log = [0] * 256
    x = 1
    for i in range(255):
        exp[i] = x
        log[x] = i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    return exp, log


_GF_EXP, _GF_LOG = _gf_tables()


def _gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return _GF_EXP[_GF_LOG[a] + _GF_LOG[b]]


def _rs_generator(degree):
    poly = [1]
    for i in range(degree):
        nxt = [0] * (len(poly) + 1)
        factor = _GF_EXP[i]
        for j, coeff in enumerate(poly):
            nxt[j] ^= coeff
            nxt[j + 1] ^= _gf_mul(coeff, factor)
        poly = nxt
    return poly


def _rs_remainder(data, ecc_len):
    gen = _rs_generator(ecc_len)
    rem = list(data) + [0] * ecc_len
    for i in range(len(data)):
        coef = rem[i]
        if coef != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data):]


def _qr_format_bits(mask_id):
    # ECC-L = 01 (binary) -> 5-bit data = (0b01 << 3) | mask_id
    data = (0b01 << 3) | (mask_id & 7)
    rem = data << 10
    gen = 0b10100110111
    for shift in range(4, -1, -1):
        if rem & (1 << (shift + 10)):
            rem ^= gen << shift
    return ((data << 10) | rem) ^ 0b101010000010010


def _mask_fn(mask_id, r, c):
    if mask_id == 0:
        return (r + c) % 2 == 0
    if mask_id == 1:
        return r % 2 == 0
    if mask_id == 2:
        return c % 3 == 0
    if mask_id == 3:
        return (r + c) % 3 == 0
    if mask_id == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask_id == 5:
        return ((r * c) % 2) + ((r * c) % 3) == 0
    if mask_id == 6:
        return (((r * c) % 2) + ((r * c) % 3)) % 2 == 0
    return (((r + c) % 2) + ((r * c) % 3)) % 2 == 0


def _penalty_score(mat):
    n = len(mat)
    score = 0
    # Rule 1: runs of 5+ identical modules in rows/cols
    for is_col in (False, True):
        for i in range(n):
            run_val = None
            run_len = 0
            for j in range(n):
                v = mat[j][i] if is_col else mat[i][j]
                if v == run_val:
                    run_len += 1
                else:
                    if run_len >= 5:
                        score += 3 + (run_len - 5)
                    run_val = v
                    run_len = 1
            if run_len >= 5:
                score += 3 + (run_len - 5)
    # Rule 2: 2x2 blocks
    for r in range(n - 1):
        for c in range(n - 1):
            v = mat[r][c]
            if v == mat[r][c + 1] == mat[r + 1][c] == mat[r + 1][c + 1]:
                score += 3
    # Rule 4: balance of dark modules
    dark = sum(sum(row) for row in mat)
    pct = abs(dark * 100 - 50 * n * n) // (5 * n * n)
    score += pct * 10
    return score


def encode_qr_matrix(text):
    """Return a 2D boolean matrix (True = dark) for a standard ISO 18004 QR code (V1-V5, ECC-L)."""
    raw = str(text).encode("utf-8")
    spec = None
    for candidate in _QR_SPECS:
        if len(raw) <= candidate[4]:
            spec = candidate
            break
    if spec is None:
        raise ValueError("URL 过长，超出本地二维码容量（最大 106 字节）。")
    version, size, total_cw, ecc_cw, _, align_pos = spec
    data_cw = total_cw - ecc_cw

    bits = []

    def push_bits(val, length):
        for shift in range(length - 1, -1, -1):
            bits.append((val >> shift) & 1)

    # Byte mode indicator 0100 + 8-bit character count (valid for V1-V9)
    push_bits(0b0100, 4)
    push_bits(len(raw), 8)
    for b in raw:
        push_bits(b, 8)
    max_bits = data_cw * 8
    term = min(4, max_bits - len(bits))
    push_bits(0, term)
    while len(bits) % 8:
        bits.append(0)
    codewords = []
    for i in range(0, len(bits), 8):
        val = 0
        for b in bits[i:i + 8]:
            val = (val << 1) | b
        codewords.append(val)
    pad_bytes = (0xEC, 0x11)
    pi = 0
    while len(codewords) < data_cw:
        codewords.append(pad_bytes[pi & 1])
        pi += 1
    ecc = _rs_remainder(codewords, ecc_cw)
    all_cw = codewords + ecc
    bitstream = []
    for cw in all_cw:
        for shift in range(7, -1, -1):
            bitstream.append((cw >> shift) & 1)

    base = [[0] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def set_fn(r, c, dark):
        if 0 <= r < size and 0 <= c < size:
            base[r][c] = 1 if dark else 0
            reserved[r][c] = True

    def place_finder(r0, c0):
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if dr in (-1, 7) or dc in (-1, 7):
                    set_fn(r, c, False)
                elif dr in (0, 6) or dc in (0, 6):
                    set_fn(r, c, True)
                elif 2 <= dr <= 4 and 2 <= dc <= 4:
                    set_fn(r, c, True)
                else:
                    set_fn(r, c, False)

    place_finder(0, 0)
    place_finder(0, size - 7)
    place_finder(size - 7, 0)

    # Timing patterns
    for i in range(8, size - 8):
        set_fn(6, i, i % 2 == 0)
        set_fn(i, 6, i % 2 == 0)

    # Alignment patterns (V2-V5)
    if align_pos:
        for ar in align_pos:
            for ac in align_pos:
                if reserved[ar][ac]:
                    continue
                for dr in range(-2, 3):
                    for dc in range(-2, 3):
                        dark = max(abs(dr), abs(dc)) != 1
                        set_fn(ar + dr, ac + dc, dark)

    # Dark module & reserve format info areas
    set_fn(4 * version + 9, 8, True)
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        reserved[size - 1 - i][8] = True

    # Place data bits in standard zigzag
    bi = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    base[r][c] = bitstream[bi] if bi < len(bitstream) else 0
                    bi += 1
        col -= 2
        upward = not upward

    def apply_format(mat, mask_id):
        fmt = _qr_format_bits(mask_id)
        # ISO 18004: bit 14 (MSB) -> bit 0 (LSB)
        bits15 = [(fmt >> (14 - i)) & 1 for i in range(15)]
        # Top-left around finder: row 8 (cols 0..5, 7, 8), then col 8 (rows 7, 5..0)
        tl_coords = [
            (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
            (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
        ]
        # Bottom-left col 8 (rows size-1..size-7) + top-right row 8 (cols size-8..size-1)
        br_coords = [(size - 1 - i, 8) for i in range(7)] + [(8, size - 8 + i) for i in range(8)]
        for idx_b, (r, c) in enumerate(tl_coords):
            mat[r][c] = bits15[idx_b]
        for idx_b, (r, c) in enumerate(br_coords):
            mat[r][c] = bits15[idx_b]

    best_mat = None
    best_score = 10 ** 9
    for mask_id in range(8):
        cand = [row[:] for row in base]
        for r in range(size):
            for c in range(size):
                if not reserved[r][c] and _mask_fn(mask_id, r, c):
                    cand[r][c] ^= 1
        apply_format(cand, mask_id)
        sc = _penalty_score(cand)
        if sc < best_score:
            best_score = sc
            best_mat = cand
    return [[bool(cell) for cell in row] for row in best_mat]


def render_qr_svg(text, box=6, border=4):
    """Render a crisp offline inline SVG QR code with white quiet zone."""
    mat = encode_qr_matrix(text)
    n = len(mat)
    dim = (n + 2 * border) * box
    rects = []
    for r, row in enumerate(mat):
        c = 0
        while c < n:
            if row[c]:
                start = c
                while c < n and row[c]:
                    c += 1
                x = (start + border) * box
                y = (r + border) * box
                w = (c - start) * box
                rects.append(f'<rect x="{x}" y="{y}" width="{w}" height="{box}"/>')
            else:
                c += 1
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" role="img" aria-label="局域网传片二维码">'
        f'<rect width="{dim}" height="{dim}" fill="#ffffff"/>'
        f'<g fill="#0a1210">{"".join(rects)}</g></svg>'
    )


def detect_lan_ip():
    """Find the preferred local LAN IPv4 address without sending external traffic."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("10.255.255.255", 1))
        ip = sock.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    finally:
        sock.close()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith(("127.", "169.254.")):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


MOBILE_PAGE_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<meta name="theme-color" content="#0a1210">
<title>Tennis Coach · 手机局域网传片</title>
<style>
*{box-sizing:border-box}
body{margin:0;min-height:100vh;background:#0a1210;color:#f1f7ef;font:15px/1.6 -apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;padding:20px 16px 40px}
.wrap{max-width:460px;margin:0 auto}
.kicker{font-size:11px;letter-spacing:.16em;color:#d7ff64;font-weight:700}
h1{margin:6px 0 6px;font-size:24px;line-height:1.25}
.sub{margin:0 0 18px;color:#9bb3aa;font-size:13px}
.card{background:#12241f;border:1px solid #28453b;border-radius:18px;padding:18px;margin-bottom:14px}
label{display:block;font-size:12px;color:#9bb3aa;margin-bottom:10px}
input,select{width:100%;margin-top:5px;padding:11px 12px;border-radius:11px;border:1px solid #35584b;background:#0a1713;color:#f1f7ef;font-size:15px}
.row{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.pick{display:block;text-align:center;padding:24px 14px;border:1.5px dashed #4a7663;border-radius:14px;background:#0c1b17;cursor:pointer;margin-bottom:12px}
.pick b{display:block;color:#d7ff64;font-size:16px;margin-bottom:4px}
.pick small{color:#9bb3aa;font-size:12px}
.btn{width:100%;padding:13px 16px;border:0;border-radius:12px;background:#d7ff64;color:#0a1813;font-size:15px;font-weight:700;cursor:pointer}
.btn:disabled{opacity:.5;cursor:not-allowed}
.list{display:grid;gap:8px;margin:10px 0 14px}
.item{background:#0b1915;border:1px solid #264137;border-radius:10px;padding:9px 11px;font-size:13px}
.item-top{display:flex;justify-content:space-between;gap:8px;align-items:center}
.item-name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1}
.item-state{font-size:12px;color:#72e4c1;white-space:nowrap}
.item-state.err{color:#ff9977}
.track{height:6px;border-radius:999px;background:#19312a;margin-top:7px;overflow:hidden}
.fill{height:100%;background:#d7ff64;width:0%;transition:width .15s}
.note{font-size:12px;color:#8aa49b;line-height:1.65;margin-top:8px}
</style>
</head>
<body>
<div class="wrap">
  <div class="kicker">TENNIS COACH · LAN DROP</div>
  <h1>手机传片到电脑</h1>
  <p class="sub">仅限同一局域网点对点直传，视频直接落盘到你的电脑，不经过云端。</p>
  <div class="card">
    <label>6 位配对码<input id="pin" inputmode="numeric" maxlength="6" placeholder="请输入电脑屏幕上的 6 位数字"></label>
    <div class="row">
      <label>训练场景
        <select id="scene">
          <option value="">稍后在电脑选择</option>
          <option value="ball_machine">发球机</option>
          <option value="court">网球场</option>
        </select>
      </label>
      <label>动作分类
        <select id="stroke">
          <option value="auto">自动识别</option>
          <option value="forehand">正手</option>
          <option value="backhand">反手</option>
          <option value="serve">发球</option>
          <option value="random">随机混合</option>
        </select>
      </label>
    </div>
    <label class="pick">
      <input id="files" type="file" hidden multiple accept="video/*,.mp4,.mov,.avi,.mkv,.m4v,.webm">
      <b>点击选择手机里的训练视频</b>
      <small>支持一次多选 MP4 / MOV 等格式，原画质直传</small>
    </label>
    <div id="list" class="list"></div>
    <button id="sendBtn" class="btn" type="button" disabled>开始发送到电脑</button>
    <p id="status" class="note">选择视频后点击发送。上传完成后在电脑页面点击「导入到分析队列」即可。</p>
  </div>
</div>
<script>
const qs = new URLSearchParams(location.search);
const pinEl = document.getElementById('pin');
if (qs.get('pin')) pinEl.value = qs.get('pin').replace(/\\D/g, '').slice(0, 6);
const filesEl = document.getElementById('files');
const listEl = document.getElementById('list');
const sendBtn = document.getElementById('sendBtn');
const statusEl = document.getElementById('status');
let selected = [];

function renderList() {
  listEl.innerHTML = selected.map((f, i) => `
    <div class="item" id="row-${i}">
      <div class="item-top"><span class="item-name">${f.name.replace(/[<>&"]/g, '')}</span><span class="item-state" id="st-${i}">${(f.size/1048576).toFixed(1)} MB</span></div>
      <div class="track"><div class="fill" id="bar-${i}"></div></div>
    </div>`).join('');
  sendBtn.disabled = !selected.length;
}
filesEl.addEventListener('change', () => {
  selected = Array.from(filesEl.files || []);
  renderList();
  statusEl.textContent = selected.length ? `已选 ${selected.length} 个视频，点击发送。` : '请选择视频。';
});
function uploadOne(file, idx, pin, scene, stroke) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    const d = file.lastModified ? new Date(file.lastModified).toISOString().slice(0, 10) : '';
    const u = `/api/lan/upload?pin=${encodeURIComponent(pin)}&name=${encodeURIComponent(file.name)}&scene=${encodeURIComponent(scene)}&stroke=${encodeURIComponent(stroke)}&date=${encodeURIComponent(d)}`;
    xhr.open('POST', u);
    const st = document.getElementById(`st-${idx}`);
    const bar = document.getElementById(`bar-${idx}`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) {
        const p = Math.round(e.loaded * 100 / e.total);
        bar.style.width = p + '%';
        st.textContent = p + '%';
      }
    };
    xhr.onload = () => {
      let data = {};
      try { data = JSON.parse(xhr.responseText || '{}'); } catch (_) {}
      if (xhr.status >= 200 && xhr.status < 300 && data.ok) {
        bar.style.width = '100%';
        st.textContent = '已送达';
        resolve(data);
      } else {
        st.textContent = data.error || ('失败 ' + xhr.status);
        st.classList.add('err');
        reject(new Error(data.error || ('失败 ' + xhr.status)));
      }
    };
    xhr.onerror = () => { st.textContent = '网络中断'; st.classList.add('err'); reject(new Error('网络中断')); };
    xhr.send(file);
  });
}
sendBtn.addEventListener('click', async () => {
  const pin = pinEl.value.trim();
  if (!/^\\d{6}$/.test(pin)) { statusEl.textContent = '请输入 6 位数字配对码。'; pinEl.focus(); return; }
  sendBtn.disabled = true;
  filesEl.disabled = true;
  let okCount = 0;
  for (let i = 0; i < selected.length; i++) {
    try {
      await uploadOne(selected[i], i, pin, document.getElementById('scene').value, document.getElementById('stroke').value);
      okCount++;
    } catch (err) {
      statusEl.textContent = err.message;
    }
  }
  statusEl.textContent = okCount === selected.length
    ? `全部 ${okCount} 个视频已传到电脑！请回到电脑工作台导入分析。`
    : `已成功 ${okCount} / ${selected.length} 个视频。`;
  filesEl.disabled = false;
  sendBtn.disabled = false;
});
</script>
</body>
</html>"""


class LanUploadManager:
    """Manages an opt-in, auto-expiring LAN upload server strictly isolated from Studio APIs."""

    def __init__(self, get_inbox_dir, create_draft_fn, check_disk_fn=None, ttl_seconds=DEFAULT_TTL_SECONDS):
        self._get_inbox_dir = get_inbox_dir
        self._create_draft = create_draft_fn
        self._check_disk = check_disk_fn
        self._ttl = max(60, int(ttl_seconds))
        self._lock = threading.RLock()
        self._server = None
        self._thread = None
        self._pin = ""
        self._url = ""
        self._qr_svg = ""
        self._expires_at = 0.0
        self._received = []
        self._timer = None

    def _schedule_expiry(self):
        if self._timer:
            self._timer.cancel()
        delay = max(1.0, self._expires_at - time.time())
        t = threading.Timer(delay, self._check_expire)
        t.daemon = True
        self._timer = t
        t.start()

    def _check_expire(self):
        with self._lock:
            if self._server is not None and time.time() >= self._expires_at:
                self.stop()

    def start(self, bind_host="0.0.0.0"):
        with self._lock:
            if self._server is not None:
                self._expires_at = time.time() + self._ttl
                self._schedule_expiry()
                return self.status()
            manager = self
            pin = f"{secrets.randbelow(1_000_000):06d}"

            class LanHandler(BaseHTTPRequestHandler):
                server_version = "TennisCoachLanDrop/1.0"

                def log_message(self, fmt, *args):
                    return

                def _send(self, code, body, ctype="application/json; charset=utf-8"):
                    if isinstance(body, str):
                        body = body.encode("utf-8")
                    self.send_response(code)
                    self.send_header("Content-Type", ctype)
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    try:
                        self.wfile.write(body)
                    except OSError:
                        pass

                def do_GET(self):
                    parsed = urllib.parse.urlparse(self.path)
                    if parsed.path in ("/", "/m"):
                        self._send(200, MOBILE_PAGE_HTML, "text/html; charset=utf-8")
                    else:
                        self._send(404, json.dumps({"ok": False, "error": "页面不存在"}, ensure_ascii=False))

                def do_POST(self):
                    parsed = urllib.parse.urlparse(self.path)
                    if parsed.path != "/api/lan/upload":
                        self._send(404, json.dumps({"ok": False, "error": "接口不存在"}, ensure_ascii=False))
                        return
                    query = urllib.parse.parse_qs(parsed.query)
                    req_pin = (query.get("pin") or [self.headers.get("X-Pin") or ""])[0].strip()
                    with manager._lock:
                        cur_pin = manager._pin
                        expired = manager._server is None or time.time() >= manager._expires_at
                    if expired or not cur_pin or not hmac.compare_digest(req_pin, cur_pin):
                        self._send(403, json.dumps({"ok": False, "error": "配对码不正确或已过期"}, ensure_ascii=False))
                        return
                    name = (query.get("name") or ["mobile_video.mp4"])[0]
                    suffix = Path(name).suffix.lower()
                    if suffix not in VIDEO_SUFFIXES:
                        self._send(400, json.dumps({"ok": False, "error": "仅支持 MP4/MOV/AVI/MKV/M4V/WEBM 视频"}, ensure_ascii=False))
                        return
                    length = int(self.headers.get("Content-Length") or 0)
                    if length <= 0:
                        self._send(400, json.dumps({"ok": False, "error": "没有收到视频内容"}, ensure_ascii=False))
                        return
                    inbox = Path(manager._get_inbox_dir())
                    inbox.mkdir(parents=True, exist_ok=True)
                    if manager._check_disk:
                        try:
                            manager._check_disk(inbox, length)
                        except ValueError as exc:
                            self._send(400, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
                            return
                    temp = inbox / f"lan-upload-{uuid.uuid4().hex}{suffix}"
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
                            raise ValueError("上传中断，请重试。")
                        draft = manager._create_draft(name, temp)
                    except Exception as exc:
                        try:
                            temp.unlink(missing_ok=True)
                        except OSError:
                            pass
                        self._send(400, json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False))
                        return
                    scene = (query.get("scene") or [""])[0]
                    if scene not in ("ball_machine", "court"):
                        scene = ""
                    stroke = (query.get("stroke") or ["auto"])[0]
                    if stroke not in ("auto", "forehand", "backhand", "serve", "random"):
                        stroke = "auto"
                    date_val = (query.get("date") or [""])[0]
                    if len(date_val) != 10:
                        date_val = datetime.now().date().isoformat()
                    entry = {
                        **draft,
                        "frame_url": f"/api/drafts/{draft['id']}/frame",
                        "scene": scene,
                        "stroke": stroke,
                        "date": date_val,
                        "received_at": datetime.now().isoformat(timespec="seconds"),
                    }
                    with manager._lock:
                        manager._received.append(entry)
                        manager._expires_at = time.time() + manager._ttl
                        manager._schedule_expiry()
                    self._send(200, json.dumps({"ok": True, "id": draft["id"], "name": draft["name"]}, ensure_ascii=False))

            server = ThreadingHTTPServer((bind_host, 0), LanHandler)
            server.daemon_threads = True
            port = server.server_port
            host_ip = detect_lan_ip()
            url = f"http://{host_ip}:{port}/m?pin={pin}"
            qr_svg = render_qr_svg(url)
            self._server = server
            self._pin = pin
            self._url = url
            self._qr_svg = qr_svg
            self._expires_at = time.time() + self._ttl
            self._thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.25}, name="lan-upload", daemon=True)
            self._thread.start()
            self._schedule_expiry()
            return self.status()

    def stop(self):
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            srv = self._server
            self._server = None
            self._pin = ""
            self._url = ""
            self._qr_svg = ""
            self._expires_at = 0.0
        if srv is not None:
            try:
                srv.shutdown()
            except Exception:
                pass
            try:
                srv.server_close()
            except Exception:
                pass
        return self.status()

    def status(self):
        with self._lock:
            active = self._server is not None
            rem = max(0, int(round(self._expires_at - time.time()))) if active else 0
            return {
                "active": active,
                "url": self._url if active else "",
                "pin": self._pin if active else "",
                "expires_in_s": rem,
                "qr_svg": self._qr_svg if active else "",
                "received": list(self._received),
            }

    def consume_received(self):
        with self._lock:
            items = list(self._received)
            self._received.clear()
            return items
