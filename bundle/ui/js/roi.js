export function paintRoiCanvas(canvas, hint, draft, roi) {
  if (!canvas || !canvas.width || !canvas.height) return;
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  const value = draft || roi;
  if (!value) {
    if (hint) hint.classList.remove("hidden");
    return;
  }
  if (hint) hint.classList.add("hidden");
  const [left, top, right, bottom] = Array.isArray(value) ? value : [value.x1, value.y1, value.x2, value.y2];
  const x1 = Math.min(left, right) * w;
  const y1 = Math.min(top, bottom) * h;
  const x2 = Math.max(left, right) * w;
  const y2 = Math.max(top, bottom) * h;
  ctx.fillStyle = "rgba(3, 12, 9, .58)";
  ctx.fillRect(0, 0, w, y1);
  ctx.fillRect(0, y2, w, h - y2);
  ctx.fillRect(0, y1, x1, y2 - y1);
  ctx.fillRect(x2, y1, w - x2, y2 - y1);
  ctx.strokeStyle = "#d7ff64";
  ctx.lineWidth = Math.max(2, Math.min(w, h) / 240);
  ctx.strokeRect(x1, y1, x2 - x1, y2 - y1);
  const corner = Math.max(8, Math.min(w, h) / 60);
  ctx.lineWidth = Math.max(3, Math.min(w, h) / 180);
  ctx.beginPath();
  // Corner L-brackets (clearly visual selection frame, not fake resize handles)
  ctx.moveTo(x1, y1 + corner); ctx.lineTo(x1, y1); ctx.lineTo(x1 + corner, y1);
  ctx.moveTo(x2 - corner, y1); ctx.lineTo(x2, y1); ctx.lineTo(x2, y1 + corner);
  ctx.moveTo(x1, y2 - corner); ctx.lineTo(x1, y2); ctx.lineTo(x1 + corner, y2);
  ctx.moveTo(x2 - corner, y2); ctx.lineTo(x2, y2); ctx.lineTo(x2, y2 - corner);
  ctx.stroke();
}

export function sizeRoiCanvas(img, canvas) {
  if (!img || !canvas) return;
  const rect = img.getBoundingClientRect();
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  const w = rect.width > 0 ? Math.round(rect.width * dpr) : Math.min(img.naturalWidth || 960, 1280);
  const h = rect.height > 0 ? Math.round(rect.height * dpr) : Math.min(img.naturalHeight || 540, 1280);
  if (w > 0 && h > 0) {
    canvas.width = w;
    canvas.height = h;
  }
}

export function bindRoiCanvas(canvas, { canDraw, getDraft, setDraft, onCommit, onPaint }) {
  if (!canvas) return;
  const point = (event) => {
    const rect = canvas.getBoundingClientRect();
    if (!rect.width || !rect.height) return null;
    return {
      x: Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)),
      y: Math.max(0, Math.min(1, (event.clientY - rect.top) / rect.height)),
    };
  };
  canvas.addEventListener("pointerdown", (event) => {
    if (!canDraw()) return;
    const p = point(event);
    if (!p) return;
    setDraft({ x1: p.x, y1: p.y, x2: p.x, y2: p.y });
    try { canvas.setPointerCapture(event.pointerId); } catch (_) { /* ignore */ }
    onPaint();
  });
  canvas.addEventListener("pointermove", (event) => {
    const draft = getDraft();
    if (!draft) return;
    const p = point(event);
    if (!p) return;
    draft.x2 = p.x;
    draft.y2 = p.y;
    onPaint();
  });
  const finish = (event) => {
    const draft = getDraft();
    if (!draft) return;
    setDraft(null);
    const x1 = Math.min(draft.x1, draft.x2);
    const y1 = Math.min(draft.y1, draft.y2);
    const x2 = Math.max(draft.x1, draft.x2);
    const y2 = Math.max(draft.y1, draft.y2);
    const roi = (x2 - x1 >= 0.03 && y2 - y1 >= 0.03)
      ? [Number(x1.toFixed(4)), Number(y1.toFixed(4)), Number(x2.toFixed(4)), Number(y2.toFixed(4))]
      : null;
    onCommit(roi);
    try { canvas.releasePointerCapture(event.pointerId); } catch (_) { /* ignore */ }
    onPaint();
  };
  canvas.addEventListener("pointerup", finish);
  canvas.addEventListener("pointercancel", finish);
}
